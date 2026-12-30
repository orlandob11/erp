#!/usr/bin/env python3
"""Respaldo y restauracion del ERP (central + tenants + uploads).

Formatos:
  - v2 (actual): AES-256-GCM, PBKDF2-HMAC-SHA256 (600k iteraciones por
    defecto), salt de 16 bytes y nonce de 12 bytes aleatorios por respaldo.
    La cabecera (formato, version, algoritmo, KDF y parametros, salt, nonce)
    viaja autenticada como AAD. Clave solo desde ERP_BACKUP_PASSPHRASE
    (entorno externo): si falta, el backup cifrado FALLA, nunca se inventa.
  - legacy CBC: archivos `openssl enc -aes-256-cbc -pbkdf2` antiguos
    (`Salted__`). Solo lectura, NUNCA se generan nuevos, no son autenticados:
    la restauracion/lectura exige `--allow-legacy-cbc` explicito y el
    resultado queda marcado legacy/no-autenticado. Sus sha256 del manifiesto
    se verifican si estan, pero NO prueban autenticidad (quien modifica el
    tar tambien puede rehacer el manifiesto).
  - plain: solo con `--no-encrypt` (desarrollo/pruebas); restaurar exige
    `--allow-plain`.

Comandos:
    backup     Respaldo nuevo (por defecto si no hay subcomando, compatible
               con la invocacion historica `--dir/--keep/--no-encrypt`).
    verify     Descifra en temporal y verifica manifiesto + SQLite sin tocar
               nada existente. Imprime JSON y sale 0/1.
    restore    Restaura tras verificar TODO en staging: pre-backup del estado
               actual, sustitucion por unidades con rollback ante fallo y
               verificacion final. Imprime el resultado como JSON.
    scheduled  Modo cron: lock antisimultaneidad, backup + verificacion del
               archivo generado, rotacion, retencion y alertas (webhook/SMTP).
    retention  Retencion de events/audit_events en la central (90d/365d por
               defecto, configurables por entorno; audit_outbox jamas).

La restauracion multi-archivo NO es atomica en sentido estricto: ante un
fallo a mitad de la sustitucion se revierte desde el pre-backup creado en
ese intento (la ruta queda en el resultado), y si el rollback tambien
fallara el pre-backup se conserva intacto para recuperacion manual.

Entorno: ERP_BACKUP_PASSPHRASE (obligatoria salvo --no-encrypt),
ERP_BACKUP_DIR, ERP_BACKUP_KEEP_DAYS, ERP_BACKUP_WEBHOOK_URL,
ERP_BACKUP_SMTP_HOST/PORT/FROM/TO, ERP_EVENTS_RETENTION_DAYS,
ERP_AUDIT_RETENTION_DAYS, ERP_BACKUP_MAX_AGE_HOURS, ERP_RESTORE_ADMIN.
"""
import argparse
import base64
import hashlib
import io
import json
import os
import shutil
import sqlite3
import sys
import tarfile
import tempfile
import time
import urllib.request

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

MAGIC = b"ERPBK2\n"
FORMAT_NAME = "erp-backup"
FORMAT_VERSION = 2
CIPHER_NAME = "AES-256-GCM"
KDF_NAME = "PBKDF2-HMAC-SHA256"
DEFAULT_ITERATIONS = 600_000
ITERATIONS_MIN = 100_000
ITERATIONS_MAX = 10_000_000
SALT_LEN = 16
NONCE_LEN = 12
KEY_LEN = 32
LEGACY_CBC_ITERATIONS = 10_000  # default historico de `openssl enc -pbkdf2`

DEFAULT_MAX_FILES = 10_000
DEFAULT_MAX_FILE_BYTES = 256 * 1024 * 1024
DEFAULT_MAX_TOTAL_BYTES = 1024 * 1024 * 1024


class BackupError(Exception):
    pass


def _crypto():
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
        from cryptography.hazmat.primitives import hashes
        return AESGCM, PBKDF2HMAC, hashes
    except ImportError as e:  # pragma: no cover - dependencia fijada en requirements.txt
        raise BackupError("falta la dependencia cryptography (pip install -r requirements.txt): %s" % e)


def passphrase_required():
    pw = (os.environ.get("ERP_BACKUP_PASSPHRASE") or "").strip()
    if not pw:
        raise BackupError("ERP_BACKUP_PASSPHRASE no esta definida: el backup cifrado no se genera sin secreto externo")
    return pw


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def backup_sqlite(src_path, dst_path):
    src = sqlite3.connect("file:%s?mode=ro" % src_path, uri=True)
    try:
        dst = sqlite3.connect(dst_path)
        try:
            src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()


def count_tables(conn):
    out = {}
    for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name").fetchall():
        if name.startswith("sqlite_"):
            continue
        out[name] = conn.execute('SELECT COUNT(*) FROM "%s"' % name).fetchone()[0]
    return out


def sqlite_checks(db_path):
    """integrity_check + foreign_key_check de una BD (solo lectura)."""
    conn = sqlite3.connect("file:%s?mode=ro" % db_path, uri=True)
    try:
        ic = conn.execute("PRAGMA integrity_check").fetchall()
        fk = conn.execute("PRAGMA foreign_key_check").fetchall()
        return {
            "integrity_ok": ic == [("ok",)],
            "integrity_detail": [str(r[0])[:120] for r in ic[:3]],
            "foreign_key_errors": len(fk),
            "tables": count_tables(conn),
        }
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Construccion del respaldo (staging -> tar.gz -> cifrado v2)
# ---------------------------------------------------------------------------

def build_staging(dest_root):
    stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
    staging = tempfile.mkdtemp(prefix="erp-backup-", dir=dest_root)
    manifest = {"created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "format_hint": "erp-backup-targz", "files": [], "databases": {}}
    try:
        dbs = [os.path.join(BASE, "erp.db")]
        tdir = os.path.join(BASE, "tenants")
        if os.path.isdir(tdir):
            dbs += [os.path.join(tdir, f) for f in sorted(os.listdir(tdir)) if f.endswith(".db")]
        for src in dbs:
            if not os.path.isfile(src):
                continue
            rel = os.path.relpath(src, BASE)
            dst = os.path.join(staging, rel)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            backup_sqlite(src, dst)
            chk = sqlite_checks(dst)
            if not chk["integrity_ok"] or chk["foreign_key_errors"]:
                raise BackupError("la copia de %s no supero integrity/foreign_key_check" % rel)
            manifest["databases"][rel] = chk["tables"]
        for sub in ["uploads"]:
            src_dir = os.path.join(BASE, sub)
            if os.path.isdir(src_dir):
                shutil.copytree(src_dir, os.path.join(staging, sub), dirs_exist_ok=True)
        mod_root = os.path.join(BASE, "modules")
        if os.path.isdir(mod_root):
            for mod in sorted(os.listdir(mod_root)):
                up = os.path.join(mod_root, mod, "uploads")
                if os.path.isdir(up):
                    shutil.copytree(up, os.path.join(staging, "modules", mod, "uploads"), dirs_exist_ok=True)
        for root, _dirs, files in os.walk(staging):
            for fn in sorted(files):
                full = os.path.join(root, fn)
                rel = os.path.relpath(full, staging)
                manifest["files"].append({"path": rel, "sha256": sha256_file(full),
                                          "bytes": os.path.getsize(full)})
        with open(os.path.join(staging, "manifest.json"), "w", encoding="utf-8") as fh:
            json.dump(manifest, fh, ensure_ascii=False, indent=1)
        return staging, stamp, manifest
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise


def tar_staging(staging, tar_path):
    with tarfile.open(tar_path, "w:gz") as tf:
        for name in sorted(os.listdir(staging)):
            tf.add(os.path.join(staging, name), arcname=name)


def encrypt_v2(plaintext, passphrase):
    AESGCM, PBKDF2HMAC, hashes = _crypto()
    salt = os.urandom(SALT_LEN)
    nonce = os.urandom(NONCE_LEN)
    header = {"format": FORMAT_NAME, "version": FORMAT_VERSION, "cipher": CIPHER_NAME,
              "kdf": KDF_NAME, "iterations": DEFAULT_ITERATIONS,
              "salt": base64.b64encode(salt).decode("ascii"),
              "nonce": base64.b64encode(nonce).decode("ascii")}
    header_bytes = json.dumps(header, sort_keys=True, separators=(",", ":")).encode("utf-8")
    kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=KEY_LEN, salt=salt, iterations=DEFAULT_ITERATIONS)
    key = kdf.derive(passphrase.encode("utf-8"))
    ct = AESGCM(key).encrypt(nonce, plaintext, header_bytes)
    return MAGIC + len(header_bytes).to_bytes(4, "big") + header_bytes + ct


def rotate_backups(dest_root, keep, keep_days=None):
    """Rotacion solo de respaldos v2 (.tar.gz.aesgcm). Nunca borra el mas
    reciente (aunque supere la antiguedad) y solo archivos del sistema."""
    files = [f for f in os.listdir(dest_root) if f.startswith("erp-") and f.endswith(".tar.gz.aesgcm")]
    files.sort(key=lambda f: os.path.getmtime(os.path.join(dest_root, f)), reverse=True)
    removed = []
    now = time.time()
    for i, fn in enumerate(files):
        if i == 0:
            continue  # el mas reciente jamas se rota
        path = os.path.join(dest_root, fn)
        by_count = keep is not None and i >= keep
        by_age = keep_days is not None and (now - os.path.getmtime(path)) > keep_days * 86400
        if by_count or by_age:
            os.unlink(path)
            removed.append(fn)
    return removed


def do_backup(dest_root, keep=7, keep_days=None, encrypt=True):
    dest_root = os.path.abspath(dest_root)
    os.makedirs(dest_root, exist_ok=True)
    pw = passphrase_required() if encrypt else None
    staging, stamp, manifest = build_staging(dest_root)
    tar_path = os.path.join(dest_root, ".tmp-erp-%s.tar.gz" % stamp)
    out_path = None
    try:
        tar_staging(staging, tar_path)
        if encrypt:
            with open(tar_path, "rb") as fh:
                plaintext = fh.read()
            blob = encrypt_v2(plaintext, pw)
            # Autoverificacion inmediata: lo que se escribe debe descifrar a
            # exactamente el mismo tar (clave y formato sanos antes de rotar).
            pt2, _info = decrypt_v2(blob, pw)
            if sha256_bytes(pt2) != sha256_bytes(plaintext):
                raise BackupError("la autoverificacion del respaldo cifrado no coincidio")
            out_path = os.path.join(dest_root, "erp-%s.tar.gz.aesgcm" % stamp)
            with open(out_path, "wb") as fh:
                fh.write(blob)
        else:
            out_path = os.path.join(dest_root, "erp-%s.tar.gz" % stamp)
            shutil.move(tar_path, out_path)
            tar_path = None
    finally:
        if tar_path and os.path.isfile(tar_path):
            os.unlink(tar_path)  # el tar en claro nunca queda si el cifrado falla
        shutil.rmtree(staging, ignore_errors=True)
    removed = rotate_backups(dest_root, keep, keep_days) if encrypt else []
    return {"path": out_path, "stamp": stamp, "manifest": manifest, "rotated": removed}


# ---------------------------------------------------------------------------
# Lectura de formatos (v2 / legacy CBC / plain)
# ---------------------------------------------------------------------------

def _derive_key(passphrase, salt, iterations):
    _AESGCM, PBKDF2HMAC, hashes = _crypto()
    kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=KEY_LEN, salt=salt, iterations=iterations)
    return kdf.derive(passphrase.encode("utf-8"))


def decrypt_v2(blob, passphrase):
    if len(blob) < len(MAGIC) + 4:
        raise BackupError("respaldo v2 truncado (cabecera incompleta)")
    hlen = int.from_bytes(blob[len(MAGIC):len(MAGIC) + 4], "big")
    if hlen <= 0 or hlen > 64 * 1024 or len(blob) < len(MAGIC) + 4 + hlen:
        raise BackupError("respaldo v2 con cabecera invalida o truncada")
    header_bytes = blob[len(MAGIC) + 4:len(MAGIC) + 4 + hlen]
    ct = blob[len(MAGIC) + 4 + hlen:]
    if len(ct) <= 16:
        raise BackupError("respaldo v2 truncado (sin datos cifrados)")
    try:
        header = json.loads(header_bytes.decode("utf-8"))
    except Exception:
        raise BackupError("cabecera del respaldo v2 ilegible")
    if header.get("format") != FORMAT_NAME or header.get("version") != FORMAT_VERSION:
        raise BackupError("formato de respaldo no soportado: %r v%r" % (header.get("format"), header.get("version")))
    if header.get("cipher") != CIPHER_NAME or header.get("kdf") != KDF_NAME:
        raise BackupError("algoritmo/KDF no soportado en respaldo v2: %r/%r" % (header.get("cipher"), header.get("kdf")))
    iterations = header.get("iterations")
    if not isinstance(iterations, int) or not (ITERATIONS_MIN <= iterations <= ITERATIONS_MAX):
        raise BackupError("parametros KDF fuera de limites (iterations=%r)" % (iterations,))
    try:
        salt = base64.b64decode(header.get("salt") or "", validate=True)
        nonce = base64.b64decode(header.get("nonce") or "", validate=True)
    except Exception:
        raise BackupError("salt/nonce de la cabecera invalidos")
    if not (8 <= len(salt) <= 64):
        raise BackupError("salt de la cabecera fuera de limites")
    if len(nonce) != NONCE_LEN:
        raise BackupError("nonce de la cabecera invalido (se esperaban %d bytes)" % NONCE_LEN)
    AESGCM, _PBKDF2HMAC, _hashes = _crypto()
    key = _derive_key(passphrase, salt, iterations)
    try:
        pt = AESGCM(key).decrypt(nonce, ct, header_bytes)
    except Exception:
        raise BackupError("autenticacion del respaldo FALLIDA (clave incorrecta o archivo manipulado/truncado)")
    return pt, {"format": FORMAT_NAME, "version": FORMAT_VERSION, "cipher": CIPHER_NAME,
                "kdf": KDF_NAME, "iterations": iterations, "authenticated": True, "legacy": False}


def decrypt_legacy_cbc(blob, passphrase):
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
    from cryptography.hazmat.primitives import hashes
    if len(blob) < 16 or (len(blob) - 16) % 16:
        raise BackupError("respaldo CBC legacy truncado o corrupto")
    salt = blob[8:16]
    kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=KEY_LEN + 16, salt=salt,
                     iterations=LEGACY_CBC_ITERATIONS)
    dk = kdf.derive(passphrase.encode("utf-8"))
    dec = Cipher(algorithms.AES(dk[:KEY_LEN]), modes.CBC(dk[KEY_LEN:])).decryptor()
    pt = dec.update(blob[16:]) + dec.finalize()
    pad = pt[-1]
    if pad < 1 or pad > 16 or pt[-pad:] != bytes([pad]) * pad:
        raise BackupError("respaldo CBC legacy ilegible (clave incorrecta o padding invalido)")
    return pt[:-pad], {"format": "openssl-cbc-legacy", "version": 1, "cipher": "AES-256-CBC",
                       "authenticated": False, "legacy": True}


def load_backup_bytes(path, passphrase, allow_legacy=False, allow_plain=False):
    """Devuelve (tar_bytes, info). CBC/plain exigen confirmacion explicita."""
    with open(path, "rb") as fh:
        blob = fh.read()
    if not blob:
        raise BackupError("archivo de respaldo vacio")
    if blob.startswith(MAGIC):
        if not passphrase:
            raise BackupError("ERP_BACKUP_PASSPHRASE requerida para leer el respaldo v2")
        return decrypt_v2(blob, passphrase)
    if blob.startswith(b"Salted__"):
        if not allow_legacy:
            raise BackupError("respaldo CBC legacy NO autenticado: usa --allow-legacy-cbc para confirmar su lectura")
        if not passphrase:
            raise BackupError("ERP_BACKUP_PASSPHRASE requerida para leer el respaldo CBC")
        return decrypt_legacy_cbc(blob, passphrase)
    if blob[:2] == b"\x1f\x8b":
        if not allow_plain:
            raise BackupError("respaldo en claro (sin cifrar): usa --allow-plain solo si confias en este archivo")
        return blob, {"format": "plain-tar-gz", "version": 0, "cipher": None,
                      "authenticated": False, "legacy": False, "plain": True}
    raise BackupError("formato de respaldo desconocido (magic no reconocido)")


# ---------------------------------------------------------------------------
# Extraccion segura y verificacion
# ---------------------------------------------------------------------------

def _safe_relpath(name):
    if not name or os.path.isabs(name):
        raise BackupError("ruta insegura en el respaldo: %r" % name)
    parts = [p for p in name.replace("\\", "/").split("/")]
    if any(p in ("..",) for p in parts):
        raise BackupError("path traversal detectado en el respaldo: %r" % name)
    clean = "/".join(p for p in parts if p not in ("", "."))
    if not clean or clean.startswith("/") or ":" in clean.split("/")[0]:
        raise BackupError("ruta insegura en el respaldo: %r" % name)
    return clean


def safe_extract_tar(tar_bytes, dest, max_files=DEFAULT_MAX_FILES,
                     max_file_bytes=DEFAULT_MAX_FILE_BYTES, max_total_bytes=DEFAULT_MAX_TOTAL_BYTES):
    dest = os.path.abspath(dest)
    os.makedirs(dest, exist_ok=True)
    seen = set()
    total = 0
    count = 0
    with tarfile.open(fileobj=io.BytesIO(tar_bytes), mode="r:gz") as tf:
        for member in tf:
            rel = _safe_relpath(member.name)
            if rel in seen:
                raise BackupError("ruta duplicada en el respaldo: %r" % rel)
            seen.add(rel)
            if member.issym() or member.islnk() or member.isdev() or member.isfifo():
                raise BackupError("tipo de archivo no permitido en el respaldo: %r" % rel)
            if member.isdir():
                continue
            if not member.isfile():
                raise BackupError("tipo de archivo no permitido en el respaldo: %r" % rel)
            count += 1
            if count > max_files:
                raise BackupError("el respaldo supera el limite de archivos (%d)" % max_files)
            if member.size > max_file_bytes:
                raise BackupError("archivo del respaldo demasiado grande: %r (%d bytes)" % (rel, member.size))
            total += member.size
            if total > max_total_bytes:
                raise BackupError("el respaldo supera el tamano total permitido (%d bytes)" % max_total_bytes)
            target = os.path.join(dest, rel)
            if os.path.commonpath([os.path.abspath(target), dest]) != dest:
                raise BackupError("ruta fuera del destino: %r" % rel)
            os.makedirs(os.path.dirname(target), exist_ok=True)
            src = tf.extractfile(member)
            if src is None:
                raise BackupError("no se pudo leer %r del respaldo" % rel)
            with open(target, "wb") as out:
                shutil.copyfileobj(src, out, 1024 * 1024)
    return dest


def verify_staging(staging):
    """Manifiesto (sha256 por archivo) + SQLite de cada BD. Espera que el
    staging contenga exactamente el manifiesto y los archivos declarados."""
    mpath = os.path.join(staging, "manifest.json")
    if not os.path.isfile(mpath):
        raise BackupError("respaldo sin manifest.json")
    with open(mpath, encoding="utf-8") as fh:
        manifest = json.load(fh)
    entries = manifest.get("files") or []
    declared = {}
    for e in entries:
        rel = _safe_relpath(e.get("path") or "")
        declared[rel] = e
    present = set()
    for root, _dirs, files in os.walk(staging):
        for fn in files:
            rel = os.path.relpath(os.path.join(root, fn), staging)
            if rel != "manifest.json":
                present.add(rel)
    if present != set(declared):
        raise BackupError("archivos del respaldo no coinciden con el manifiesto (faltan=%s sobran=%s)"
                          % (sorted(set(declared) - present)[:3], sorted(present - set(declared))[:3]))
    for rel, e in declared.items():
        full = os.path.join(staging, rel)
        if os.path.getsize(full) != e.get("bytes") or sha256_file(full) != e.get("sha256"):
            raise BackupError("sha256 no coincide para %s (manifiesto alterado o archivo corrupto)" % rel)
    databases = {}
    for rel in sorted(declared):
        base = os.path.basename(rel)
        if base == "erp.db" or (rel.startswith("tenants/") and base.endswith(".db")):
            if not (base == "erp.db" or rel.count("/") == 1):
                raise BackupError("base de datos en ruta inesperada: %s" % rel)
            chk = sqlite_checks(os.path.join(staging, rel))
            if not chk["integrity_ok"]:
                raise BackupError("integrity_check fallo en %s: %s" % (rel, chk["integrity_detail"]))
            if chk["foreign_key_errors"]:
                raise BackupError("foreign_key_check con %d errores en %s" % (chk["foreign_key_errors"], rel))
            expected = (manifest.get("databases") or {}).get(rel)
            if expected is not None and chk["tables"] != expected:
                raise BackupError("conteos de tablas no coinciden con el manifiesto en %s" % rel)
            databases[rel] = chk
    if "erp.db" not in databases:
        raise BackupError("el respaldo no contiene la base central erp.db")
    return {"manifest_files": len(declared), "databases": databases,
            "manifest_created_at": manifest.get("created_at")}


def stage_backup(path, passphrase, allow_legacy=False, allow_plain=False, limits=None):
    """Descifra + extrae + verifica en un temporal. Devuelve (staging, info, checks).
    El llamante es dueno de borrar el staging."""
    tar_bytes, info = load_backup_bytes(path, passphrase, allow_legacy, allow_plain)
    staging = tempfile.mkdtemp(prefix="erp-restore-stage-")
    try:
        safe_extract_tar(tar_bytes, staging, **(limits or {}))
        checks = verify_staging(staging)
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    return staging, info, checks


# ---------------------------------------------------------------------------
# Restauracion con pre-backup y rollback
# ---------------------------------------------------------------------------

def _move_path(src, dst):
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    try:
        os.rename(src, dst)
        return
    except OSError:
        pass
    if os.path.isdir(src):
        shutil.copytree(src, dst)
        shutil.rmtree(src)
    else:
        shutil.copy2(src, dst)
        os.unlink(src)


def restore_units(staging):
    """Unidades instalables: (relpath_en_staging, relpath_en_destino)."""
    units = []
    if os.path.isfile(os.path.join(staging, "erp.db")):
        units.append("erp.db")
    if os.path.isdir(os.path.join(staging, "tenants")):
        units.append("tenants")
    if os.path.isdir(os.path.join(staging, "uploads")):
        units.append("uploads")
    mods = os.path.join(staging, "modules")
    if os.path.isdir(mods):
        for mod in sorted(os.listdir(mods)):
            if os.path.isdir(os.path.join(mods, mod, "uploads")):
                units.append(os.path.join("modules", mod, "uploads"))
    return units


def install_staging(staging, target):
    """Sustituye las unidades en target con pre-backup y rollback.
    Devuelve (prebackup_dir, prebackup_borrado). Ante cualquier fallo deja
    el estado anterior restaurado y conserva el pre-backup para revision."""
    target = os.path.abspath(target)
    os.makedirs(target, exist_ok=True)
    units = restore_units(staging)
    # Preflight: un tipo incompatible en destino (p. ej. un archivo donde va
    # un directorio) aborta ANTES de tocar nada; nunca se aparta en silencio.
    for rel in units:
        dst = os.path.join(target, rel)
        src = os.path.join(staging, rel)
        if os.path.lexists(dst) and os.path.isdir(dst) != os.path.isdir(src):
            raise BackupError("tipo incompatible en destino para %s (esperado %s): no se toca nada"
                              % (rel, "directorio" if os.path.isdir(src) else "archivo"))
    prebackup = tempfile.mkdtemp(prefix=".pre-restore-", dir=os.path.dirname(target) or ".")
    done = []
    try:
        for rel in units:
            src = os.path.join(staging, rel)
            dst = os.path.join(target, rel)
            if os.path.lexists(dst):
                _move_path(dst, os.path.join(prebackup, rel))
            if rel == "erp.db":
                for extra in ("erp.db-wal", "erp.db-shm"):
                    p = os.path.join(target, extra)
                    if os.path.lexists(p):
                        _move_path(p, os.path.join(prebackup, extra))
            _move_path(src, dst)
            done.append(rel)
    except Exception as install_err:
        rb_errors = _rollback_units(target, prebackup, done + [u for u in units if u not in done])
        msg = "restauracion interrumpida durante la sustitucion y revertida: %s" % install_err
        if rb_errors:
            msg += " | rollback con errores: %s | pre-backup conservado en %s" % ("; ".join(rb_errors), prebackup)
        raise BackupError(msg)
    return prebackup, units


def _rollback_units(target, prebackup, units):
    """Quita lo instalado de cada unidad y devuelve el estado del pre-backup."""
    errors = []
    for rel in reversed(units):
        dst = os.path.join(target, rel)
        saved = os.path.join(prebackup, rel)
        try:
            if os.path.lexists(dst):
                if os.path.isdir(dst) and not os.path.islink(dst):
                    shutil.rmtree(dst)
                else:
                    os.unlink(dst)
            if rel == "erp.db":
                for extra in ("erp.db-wal", "erp.db-shm"):
                    p = os.path.join(target, extra)
                    if os.path.lexists(p):
                        os.unlink(p)
                    sp = os.path.join(prebackup, extra)
                    if os.path.lexists(sp):
                        _move_path(sp, p)
            if os.path.lexists(saved):
                _move_path(saved, dst)
        except Exception as e:
            errors.append("%s: %s" % (rel, e))
    return errors


def do_restore(path, target, passphrase, allow_legacy=False, allow_plain=False,
               confirm_stop=False, admin="", limits=None):
    target = os.path.abspath(target)
    if os.path.abspath(target) == os.path.abspath(BASE) and not confirm_stop:
        raise BackupError("restaurar sobre el ERP real exige --confirm-stop (servicio detenido) "
                          "y dejar primero el estado protegido por el pre-backup automatico")
    with open(path, "rb") as fh:
        backup_sha = sha256_bytes(fh.read())
    staging, info, checks = stage_backup(path, passphrase, allow_legacy, allow_plain, limits)
    prebackup = None
    try:
        prebackup, units = install_staging(staging, target)
        # Verificacion final sobre lo instalado.
        final_dbs = []
        for rel in sorted(checks["databases"]):
            chk = sqlite_checks(os.path.join(target, rel))
            if not chk["integrity_ok"] or chk["foreign_key_errors"]:
                raise BackupError("verificacion final fallo en %s tras instalar" % rel)
            final_dbs.append(rel)
        result = {
            "date": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "backup_id": os.path.basename(path),
            "backup_sha256": backup_sha,
            "format": info.get("format"), "version": info.get("version"),
            "cipher": info.get("cipher"), "authenticated": bool(info.get("authenticated")),
            "legacy": bool(info.get("legacy")), "plain": bool(info.get("plain")),
            "databases_restored": final_dbs,
            "checks": {"manifest_files": checks["manifest_files"],
                       "sqlite_integrity": "ok", "foreign_key_check": "ok",
                       "manifest_sha256": "ok"},
            "units_installed": units,
            "result": "ok",
            "admin": admin or (os.environ.get("ERP_RESTORE_ADMIN") or ""),
            "prebackup_dir": prebackup,
        }
        shutil.rmtree(prebackup, ignore_errors=True)
        result["prebackup_removed_after_success"] = True
        return result
    except Exception as e:
        # Fallo tras instalar (verificacion final): revertir al estado previo.
        if prebackup and os.path.isdir(prebackup):
            rb = _rollback_units(target, prebackup, units)
            if rb:
                raise BackupError("%s | rollback con errores: %s | pre-backup conservado en %s"
                                  % (e, "; ".join(rb), prebackup))
            shutil.rmtree(prebackup, ignore_errors=True)
        raise


# ---------------------------------------------------------------------------
# Alertas (webhook / SMTP por entorno; nunca secretos en el mensaje)
# ---------------------------------------------------------------------------

def send_alert(kind, message, fields=None):
    """Envia una alerta por los canales configurados (webhook y/o SMTP).

    Devuelve {"configured": bool, "ok": bool}: `configured` es False cuando
    no hay NINGUN canal en el entorno (eso nunca debe presentarse como
    notificaciones operativas); `ok` es True solo si hay canal configurado
    y TODOS los canales configurados aceptaron el envio. El llamante debe
    comprobar este resultado (ver cmd_scheduled)."""
    payload = {"kind": kind, "message": message, "fields": fields or {},
               "time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
               "host": os.uname().nodename if hasattr(os, "uname") else ""}
    ok = True
    url = (os.environ.get("ERP_BACKUP_WEBHOOK_URL") or "").strip()
    if url:
        try:
            req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"),
                                         headers={"Content-Type": "application/json"}, method="POST")
            with urllib.request.urlopen(req, timeout=10) as resp:
                resp.read(256)
        except Exception as e:
            ok = False
            print("ERP: ALERTA webhook fallo (%s): %s" % (kind, e), file=sys.stderr, flush=True)
    configured = bool(url)
    host = (os.environ.get("ERP_BACKUP_SMTP_HOST") or "").strip()
    to = (os.environ.get("ERP_BACKUP_SMTP_TO") or "").strip()
    if host and to:
        configured = True
        try:
            import smtplib
            port = int(os.environ.get("ERP_BACKUP_SMTP_PORT") or "25")
            frm = (os.environ.get("ERP_BACKUP_SMTP_FROM") or "erp-backup@localhost").strip()
            body = (json.dumps(payload, ensure_ascii=False, indent=1)).encode("utf-8")
            msg = ("From: %s\r\nTo: %s\r\nSubject: [ERP backup] %s\r\nContent-Type: text/plain; charset=utf-8\r\n\r\n" % (frm, to, kind)).encode("utf-8") + body
            with smtplib.SMTP(host, port, timeout=15) as smtp:
                smtp.sendmail(frm, [x.strip() for x in to.split(",")], msg)
        except Exception as e:
            ok = False
            print("ERP: ALERTA smtp fallo (%s): %s" % (kind, e), file=sys.stderr, flush=True)
    return {"configured": configured, "ok": bool(configured and ok)}


# ---------------------------------------------------------------------------
# Comandos
# ---------------------------------------------------------------------------

def _limits_from_args(args):
    return {"max_files": args.max_files, "max_file_bytes": args.max_file_bytes,
            "max_total_bytes": args.max_total_bytes}


def cmd_backup(args):
    keep_days = args.keep_days
    res = do_backup(args.dir, keep=args.keep, keep_days=keep_days, encrypt=not args.no_encrypt)
    print("respaldo creado: %s (%s bytes)" % (res["path"], os.path.getsize(res["path"])))
    print("databases: %s" % ", ".join("%s (%d tablas)" % (k, len(v)) for k, v in res["manifest"]["databases"].items()))
    if res["rotated"]:
        print("rotados (eliminados): %s" % ", ".join(res["rotated"]))
    return 0


def cmd_verify(args):
    pw = (os.environ.get("ERP_BACKUP_PASSPHRASE") or "").strip() or None
    staging = None
    try:
        staging, info, checks = stage_backup(args.file, pw, args.allow_legacy_cbc,
                                             args.allow_plain, _limits_from_args(args))
        out = {"file": os.path.basename(args.file), "format": info.get("format"),
               "version": info.get("version"), "cipher": info.get("cipher"),
               "authenticated": bool(info.get("authenticated")), "legacy": bool(info.get("legacy")),
               "plain": bool(info.get("plain")), "databases": sorted(checks["databases"]),
               "checks": {"manifest_files": checks["manifest_files"], "sqlite_integrity": "ok",
                          "foreign_key_check": "ok", "manifest_sha256": "ok"},
               "result": "ok"}
        if info.get("legacy"):
            print("AVISO: respaldo CBC legacy NO autenticado; los sha256 del manifiesto no prueban autenticidad", file=sys.stderr)
        print(json.dumps(out, ensure_ascii=False))
        return 0
    finally:
        if staging:
            shutil.rmtree(staging, ignore_errors=True)


def cmd_restore(args):
    pw = (os.environ.get("ERP_BACKUP_PASSPHRASE") or "").strip() or None
    result = do_restore(args.file, args.target, pw, args.allow_legacy_cbc,
                        args.allow_plain, args.confirm_stop, args.admin,
                        _limits_from_args(args))
    if result.get("legacy"):
        print("AVISO: respaldo CBC legacy restaurado como NO autenticado", file=sys.stderr)
    print(json.dumps(result, ensure_ascii=False))
    return 0


def _run_retention():
    """Retencion de events/audit_events via el nucleo (server.py)."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("_erp_server_retention", os.path.join(BASE, "server.py"))
    srv = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(srv)
    conn = srv.get_db()
    try:
        return srv._apply_retention(conn)
    finally:
        conn.close()


def cmd_retention(args):
    res = _run_retention()
    print(json.dumps({"retention": res, "result": "ok"}, ensure_ascii=False))
    return 0


def cmd_scheduled(args):
    """Modo cron. Codigos de salida: 0 backup y notificaciones OK; 1 fallo
    de backup; 3 ejecucion concurrente omitida; 4 backup correcto pero las
    notificaciones fallaron o no hay ningun canal configurado (jamas se
    presenta como exito silencioso). El resultado final se imprime como
    JSON con backup_success y notification_success distinguidos."""
    import fcntl
    dest = os.path.abspath(args.dir)
    os.makedirs(dest, exist_ok=True)
    notify = {"configured": None, "ok": True}

    def _note(res):
        notify["configured"] = bool(res.get("configured")) if notify["configured"] is None else notify["configured"]
        if not res.get("ok"):
            notify["ok"] = False
        return res

    def _result(backup_success, extra=None):
        configured = bool(notify["configured"])
        notif_ok = bool(configured and notify["ok"])
        status = "sent" if notif_ok else ("failed" if configured else "not_configured")
        out = {"backup_success": bool(backup_success), "notification_success": notif_ok,
               "notifications": status}
        if extra:
            out.update(extra)
        return out

    lock_path = os.path.join(dest, ".erp-backup.lock")
    lock_fh = open(lock_path, "a+")
    try:
        fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        _note(send_alert("locked", "Ya hay una ejecucion de backup en curso; esta se omite", {"dir": dest}))
        print("ERP: backup programado omitido: otra ejecucion en curso", file=sys.stderr, flush=True)
        print(json.dumps(_result(False, {"result": "locked"}), ensure_ascii=False))
        return 3
    started = time.time()
    print("ERP: backup programado inicio (%s)" % time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime()), flush=True)
    try:
        # Ausencia de ejecuciones esperadas: el respaldo mas reciente es viejo.
        max_age_h = float(os.environ.get("ERP_BACKUP_MAX_AGE_HOURS") or "36")
        existing = [os.path.join(dest, f) for f in os.listdir(dest)
                    if f.startswith("erp-") and f.endswith(".tar.gz.aesgcm")]
        if existing:
            newest = max(existing, key=os.path.getmtime)
            age_h = (time.time() - os.path.getmtime(newest)) / 3600.0
            if age_h > max_age_h:
                _note(send_alert("missed", "No se habia generado respaldo en las ultimas %.0f horas" % max_age_h,
                                 {"newest": os.path.basename(newest), "age_hours": round(age_h, 1)}))
        else:
            _note(send_alert("missed", "No existe ningun respaldo previo en el directorio destino", {"dir": dest}))
        res = do_backup(dest, keep=args.keep, keep_days=args.keep_days, encrypt=True)
        # Verificacion real del archivo generado (no basta con que no explote).
        pw = passphrase_required()
        vstaging = None
        try:
            vstaging, _info, _checks = stage_backup(res["path"], pw, False, False, _limits_from_args(args))
        finally:
            if vstaging:
                shutil.rmtree(vstaging, ignore_errors=True)
        duration = round(time.time() - started, 1)
        retention = _run_retention() if not args.no_retention else {}
        fields = {"file": os.path.basename(res["path"]), "bytes": os.path.getsize(res["path"]),
                  "duration_s": duration, "rotated": res["rotated"], "retention": retention}
        _note(send_alert("success", "Backup programado verificado y creado", fields))
        out = _result(True, dict(fields, result="ok"))
        print(json.dumps(out, ensure_ascii=False))
        if not out["notification_success"]:
            if out["notifications"] == "not_configured":
                print("ERP: ERROR backup OK pero SIN canal de alertas configurado: las notificaciones NO estan operativas "
                      "(configura ERP_BACKUP_WEBHOOK_URL y/o ERP_BACKUP_SMTP_*)", file=sys.stderr, flush=True)
            else:
                print("ERP: ERROR backup OK pero la notificacion FALLO: revisa el canal de alertas (webhook/SMTP)",
                      file=sys.stderr, flush=True)
            return 4
        print("ERP: backup programado OK %s (%s bytes, %.1fs)" % (res["path"], fields["bytes"], duration), flush=True)
        return 0
    except Exception as e:
        duration = round(time.time() - started, 1)
        _note(send_alert("failure", "Fallo el backup programado", {"error": str(e)[:300], "duration_s": duration}))
        print("ERP: ERROR backup programado fallo tras %.1fs: %s" % (duration, e), file=sys.stderr, flush=True)
        print(json.dumps(_result(False, {"result": "failure", "error": str(e)[:300],
                                         "duration_s": duration}), ensure_ascii=False))
        return 1
    finally:
        try:
            fcntl.flock(lock_fh.fileno(), fcntl.LOCK_UN)
        except Exception:
            pass
        lock_fh.close()


def _add_limit_args(ap):
    ap.add_argument("--max-files", type=int, default=DEFAULT_MAX_FILES)
    ap.add_argument("--max-file-bytes", type=int, default=DEFAULT_MAX_FILE_BYTES)
    ap.add_argument("--max-total-bytes", type=int, default=DEFAULT_MAX_TOTAL_BYTES)


def build_parser():
    ap = argparse.ArgumentParser(description="Respaldo/verificacion/restauracion del ERP")
    sub = ap.add_subparsers(dest="command")

    b = sub.add_parser("backup", help="crear un respaldo nuevo (v2 AES-256-GCM)")
    b.add_argument("--dir", default=os.environ.get("ERP_BACKUP_DIR") or os.path.join(BASE, "backups"))
    b.add_argument("--keep", type=int, default=7, help="respaldos v2 recientes a conservar")
    b.add_argument("--keep-days", type=int, default=None, help="eliminar v2 mas antiguos que N dias (nunca el mas reciente)")
    b.add_argument("--no-encrypt", action="store_true", help="solo desarrollo/pruebas: tar.gz en claro")
    b.set_defaults(fn=cmd_backup)

    v = sub.add_parser("verify", help="descifrar y verificar sin instalar nada")
    v.add_argument("file")
    v.add_argument("--allow-legacy-cbc", action="store_true")
    v.add_argument("--allow-plain", action="store_true")
    _add_limit_args(v)
    v.set_defaults(fn=cmd_verify)

    r = sub.add_parser("restore", help="restaurar tras verificar todo en staging")
    r.add_argument("file")
    r.add_argument("--target", default=BASE, help="raiz destino (por defecto el propio ERP)")
    r.add_argument("--allow-legacy-cbc", action="store_true", help="confirmar lectura de CBC no autenticado")
    r.add_argument("--allow-plain", action="store_true", help="confirmar restauracion en claro")
    r.add_argument("--confirm-stop", action="store_true", help="confirmo que el servicio esta detenido (obligatorio si target es el ERP real)")
    r.add_argument("--admin", default="", help="identidad del administrador que restaura")
    _add_limit_args(r)
    r.set_defaults(fn=cmd_restore)

    sch = sub.add_parser("scheduled", help="modo cron: lock + backup verificado + rotacion + retencion + alertas")
    sch.add_argument("--dir", default=os.environ.get("ERP_BACKUP_DIR") or os.path.join(BASE, "backups"))
    sch.add_argument("--keep", type=int, default=7)
    sch.add_argument("--keep-days", type=int, default=None)
    sch.add_argument("--no-retention", action="store_true")
    _add_limit_args(sch)
    sch.set_defaults(fn=cmd_scheduled)

    ret = sub.add_parser("retention", help="retencion de events/audit_events en la central")
    ret.set_defaults(fn=cmd_retention)
    return ap


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    commands = ("backup", "verify", "restore", "scheduled", "retention")
    if not argv or argv[0] not in commands:
        argv = ["backup"] + argv  # invocacion historica sin subcomando
    args = build_parser().parse_args(argv)
    try:
        return args.fn(args)
    except BackupError as e:
        print("ERP: %s" % e, file=sys.stderr, flush=True)
        send_alert("failure", "Operacion de backup fallida", {"error": str(e)[:300], "command": getattr(args, "command", "")})
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
