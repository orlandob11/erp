#!/usr/bin/env python3
"""Respaldo cifrado del ERP (central + todos los tenants + uploads).

Uso:
    ERP_BACKUP_PASSPHRASE='...' python3 scripts/backup.py [--dir DIR] [--keep N] [--no-encrypt]

- Copia consistente de cada SQLite con la API de backup (también con WAL activo).
- Copia `uploads/` y `modules/*/uploads/` (logos y fotos por empresa).
- Genera `manifest.json` con sha256 y tamanos, comprime en .tar.gz y, salvo
  --no-encrypt, lo cifra con openssl AES-256-CBC + PBKDF2 usando la clave de
  entorno ERP_BACKUP_PASSPHRASE (nunca viaja en el repo).
- Rotacion: conserva los ultimos N respaldos en el directorio destino.

Restaurar:
    openssl enc -d -aes-256-cbc -pbkdf2 -pass env:ERP_BACKUP_PASSPHRASE \
        -in erp-YYYYMMDD-HHMMSS.tar.gz.enc | tar xzf - -C /ruta/destino
    # detener el contenedor, reemplazar erp.db*, tenants/, uploads/, modules/*/uploads
    # y arrancar de nuevo (docker compose up -d --build si cambio el Dockerfile).
"""
import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import time

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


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


def main():
    ap = argparse.ArgumentParser(description="Respaldo cifrado del ERP")
    ap.add_argument("--dir", default=os.environ.get("ERP_BACKUP_DIR") or os.path.join(BASE, "backups"),
                    help="directorio destino (por defecto <repo>/backups, ignorado por git)")
    ap.add_argument("--keep", type=int, default=7, help="respaldos a conservar (rotacion)")
    ap.add_argument("--no-encrypt", action="store_true", help="no cifrar (solo desarrollo/pruebas)")
    args = ap.parse_args()

    passphrase = os.environ.get("ERP_BACKUP_PASSPHRASE", "")
    if not args.no_encrypt and not passphrase:
        print("ERP_BACKUP_PASSPHRASE requerida (o usa --no-encrypt)", file=sys.stderr)
        return 2
    dest_root = os.path.abspath(args.dir)
    os.makedirs(dest_root, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
    staging = tempfile.mkdtemp(prefix="erp-backup-", dir=dest_root)
    manifest = {"created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "files": [], "databases": {}}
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
            conn = sqlite3.connect("file:%s?mode=ro" % dst, uri=True)
            try:
                manifest["databases"][rel] = count_tables(conn)
            finally:
                conn.close()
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
        with open(os.path.join(staging, "manifest.json"), "w", encoding="utf-8") as fh:
            json.dump(manifest, fh, ensure_ascii=False, indent=1)
        for root, _dirs, files in os.walk(staging):
            for fn in sorted(files):
                if fn == "manifest.json":
                    continue
                full = os.path.join(root, fn)
                rel = os.path.relpath(full, staging)
                manifest["files"].append({"path": rel, "sha256": sha256_file(full), "bytes": os.path.getsize(full)})
        with open(os.path.join(staging, "manifest.json"), "w", encoding="utf-8") as fh:
            json.dump(manifest, fh, ensure_ascii=False, indent=1)

        tar_path = os.path.join(dest_root, "erp-%s.tar.gz" % stamp)
        with tarfile.open(tar_path, "w:gz") as tf:
            for name in sorted(os.listdir(staging)):
                tf.add(os.path.join(staging, name), arcname=name)
        out_path = tar_path
        if not args.no_encrypt:
            out_path = tar_path + ".enc"
            env = dict(os.environ, ERP_BACKUP_PASSPHRASE=passphrase)
            subprocess.run(["openssl", "enc", "-aes-256-cbc", "-pbkdf2", "-salt",
                            "-pass", "env:ERP_BACKUP_PASSPHRASE", "-in", tar_path, "-out", out_path],
                           check=True, env=env)
            os.unlink(tar_path)
        # rotacion
        suffix = ".tar.gz.enc" if not args.no_encrypt else ".tar.gz"
        backs = sorted(f for f in os.listdir(dest_root) if f.startswith("erp-") and f.endswith(suffix))
        for old in backs[:max(0, len(backs) - args.keep)]:
            os.unlink(os.path.join(dest_root, old))
        print("respaldo creado: %s (%s bytes)" % (out_path, os.path.getsize(out_path)))
        print("databases: %s" % ", ".join("%s (%d tablas)" % (k, len(v)) for k, v in manifest["databases"].items()))
        return 0
    finally:
        shutil.rmtree(staging, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
