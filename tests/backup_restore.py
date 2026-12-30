#!/usr/bin/env python3
"""Bloque D: backups autenticados, restauracion segura, HMAC 606,
programacion/alertas y retencion (Etapa 1 PR D).

Sobre una copia temporal del arbol (nunca bases reales):

- Ciclo v2: backup AES-256-GCM -> verify -> restore con filas/uploads
  conservados; clave incorrecta, tag/nonce/cabecera manipulados, truncado,
  vacio, sin secreto y parametros KDF fuera de limites se rechazan sin
  tocar el destino.
- Compatibilidad CBC: sin confirmacion explicita no se lee; con ella se
  restaura marcado legacy/no-autenticado; manifiesto alterado se rechaza.
- Restauracion hostil: path traversal, symlink, duplicados y limites de
  tamano se rechazan; fallo a mitad de la sustitucion revierte al estado
  anterior (rollback desde el pre-backup).
- Impuestos 606 fail-closed: sin secreto no hay exportacion firmada;
  firma manipulada o sin secreto disponible rechaza sin escribir; legacy
  sin firma exige confirm_legacy y queda marcado.
- Programacion: webhook de exito/fallo/ausencia/concurrencia, lock
  antisimultaneidad, rotacion que nunca borra el mas reciente.
- Retencion: events 90d / audit_events 365d por lotes desde la central,
  guardas anti-cero, y audit_outbox de los tenants siempre intacto.

Uso:  python3 tests/backup_restore.py
Sale con codigo 0 si todo pasa.
"""
import fcntl
import io
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PORT = 18141
BASE = "http://127.0.0.1:%d/erp" % PORT
PASS = "clave-de-prueba-backup-2026"
fails = []


def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else " :: " + str(extra)[:300]))
    if not cond:
        fails.append(name)


class _Jar(dict):
    pass


def req(jar, method, path, body=None, raw=False):
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(BASE + path, data=data, method=method)
    if data:
        r.add_header("Content-Type", "application/json")
    if method not in ("GET", "HEAD"):
        r.add_header("X-ERP-Request", "1")
    if jar:
        r.add_header("Cookie", "; ".join("%s=%s" % (k, v) for k, v in jar.items()))
    try:
        with urllib.request.urlopen(r) as resp:
            txt = resp.read().decode("utf-8", "replace")
            for h in resp.headers.get_all("Set-Cookie") or []:
                kv = h.split(";")[0]
                if "=" in kv:
                    k, v = kv.split("=", 1)
                    jar[k.strip()] = v.strip()
            return resp.status, (txt if raw else json.loads(txt or "{}"))
    except urllib.error.HTTPError as e:
        txt = e.read().decode("utf-8", "replace")
        try:
            j = json.loads(txt or "{}")
        except Exception:
            j = txt
        return e.code, j


def run_backup_cli(work, args, env_extra=None, expect_pass=True):
    env = dict(os.environ)
    env.pop("ERP_BACKUP_PASSPHRASE", None)
    env.pop("ERP_BACKUP_HMAC_KEY", None)
    env.pop("ERP_SECRET_KEY", None)
    if expect_pass:
        env["ERP_BACKUP_PASSPHRASE"] = PASS
    for k, v in (env_extra or {}).items():
        if v is None:
            env.pop(k, None)
        else:
            env[k] = v
    p = subprocess.run([sys.executable, os.path.join(work, "scripts", "backup.py")] + args,
                       cwd=work, env=env, capture_output=True, text=True, timeout=300)
    return p


def last_json(stdout):
    for line in reversed(stdout.strip().splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                return json.loads(line)
            except Exception:
                continue
    return None


def db_scalar(path, sql, params=()):
    c = sqlite3.connect(path)
    try:
        r = c.execute(sql, params).fetchone()
        return r[0] if r else None
    finally:
        c.close()


def main():
    tmp = tempfile.mkdtemp(prefix="erp-bk-")
    work = os.path.join(tmp, "erp")
    shutil.copytree(ROOT, work, ignore=shutil.ignore_patterns(
        ".git", "erp.db*", "uploads", "__pycache__", "*.pyc", "backups"))
    bdir = os.path.join(tmp, "backups")
    os.makedirs(bdir)
    webhook_posts = []

    class Hook(BaseHTTPRequestHandler):
        def do_POST(self):
            n = int(self.headers.get("Content-Length") or 0)
            try:
                webhook_posts.append(json.loads(self.rfile.read(n) or b"{}"))
            except Exception:
                webhook_posts.append({})
            self.send_response(200); self.end_headers()

        def log_message(self, *a):
            pass

    hook_srv = ThreadingHTTPServer(("127.0.0.1", 0), Hook)
    hook_port = hook_srv.server_address[1]
    threading.Thread(target=hook_srv.serve_forever, daemon=True).start()
    webhook_url = "http://127.0.0.1:%d/hook" % hook_port

    # ---------- servidor HTTP para fixtures reales (schema completo) ----------
    env = dict(os.environ, PORT=str(PORT))
    env.pop("ERP_BACKUP_HMAC_KEY", None)
    env.pop("ERP_SECRET_KEY", None)
    proc = subprocess.Popen([sys.executable, "server.py"], cwd=work, env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    admin, anon = {}, {}
    try:
        for _ in range(80):
            try:
                s, _ = req(anon, "GET", "/api/health")
                if s == 200:
                    break
            except Exception:
                pass
            time.sleep(0.15)
        else:
            check("arranque", False, "sin respuesta")
            return 1
        s, j = req(admin, "POST", "/api/setup", {"name": "Admin", "username": "admin@bk.com",
                                                 "password": "admin12345", "company": "BkTest SRL"})
        check("setup empresa 1", s == 201, (s, j))
        co1 = j["user"]["company_id"]
        s, j = req(admin, "POST", "/api/companies", {"name": "BkOtra SRL"})
        check("setup empresa 2 (super)", s == 201, (s, j))
        co2 = j["company"]["id"]

        # Datos marcadores (filas conocidas + uploads)
        t1 = os.path.join(work, "tenants", co1 + ".db")
        c = sqlite3.connect(t1)
        c.execute("INSERT INTO pay_employees (id,nombre,salario_cents,created_at,updated_at) "
                  "VALUES ('emp_bk','Bk Marker',100000,'2026-01-01T00:00:00','2026-01-01T00:00:00')")
        c.commit(); c.close()
        os.makedirs(os.path.join(work, "uploads", co1), exist_ok=True)
        with open(os.path.join(work, "uploads", co1, "marker.txt"), "w") as fh:
            fh.write("contenido-marker")

        # ---------- backup v2 ----------
        p = run_backup_cli(work, ["backup", "--dir", bdir])
        check("backup v2: exit 0", p.returncode == 0, (p.returncode, p.stderr[-200:]))
        aes = [f for f in os.listdir(bdir) if f.endswith(".tar.gz.aesgcm")]
        plains = [f for f in os.listdir(bdir) if f.endswith(".tar.gz") and not f.endswith(".tar.gz.aesgcm")]
        tmps = [f for f in os.listdir(bdir) if f.startswith(".tmp-")]
        check("backup v2: un .aesgcm y ningun tar en claro residual", len(aes) == 1 and not plains and not tmps, (aes, plains, tmps))
        bk = os.path.join(bdir, aes[0]) if aes else None
        with open(bk, "rb") as fh:
            blob = fh.read()
        check("backup v2: magic ERPBK2", blob.startswith(b"ERPBK2\n"), blob[:8])

        p = run_backup_cli(work, ["verify", bk])
        v = last_json(p.stdout) or {}
        check("verify v2: ok autenticado con bases", p.returncode == 0 and v.get("authenticated") is True
              and "erp.db" in (v.get("databases") or []) and ("tenants/%s.db" % co1) in (v.get("databases") or []), (p.returncode, v))

        p = run_backup_cli(work, ["verify", bk], {"ERP_BACKUP_PASSPHRASE": "incorrecta"})
        check("verify: clave incorrecta rechazada", p.returncode != 0, p.returncode)
        p = run_backup_cli(work, ["--dir", bdir], expect_pass=False)
        check("backup: sin secreto falla explicitamente", p.returncode != 0
              and "ERP_BACKUP_PASSPHRASE" in p.stderr, (p.returncode, p.stderr[-200:]))

        def tampered(name, mutate):
            data = bytearray(blob)
            mutate(data)
            path = os.path.join(tmp, name)
            with open(path, "wb") as fh:
                fh.write(bytes(data))
            pr = run_backup_cli(work, ["verify", path])
            return pr

        p = tampered("catamper.tar.gz.aesgcm", lambda d: d.__setitem__(slice(len(d) - 3, len(d) - 2), b"\xff"))
        check("tamper: tag/cifrado alterado rechazado", p.returncode != 0, p.returncode)
        p = tampered("trunc.tar.gz.aesgcm", lambda d: d.__delitem__(slice(len(d) // 2, None)))
        check("tamper: archivo truncado rechazado", p.returncode != 0, p.returncode)
        empty = os.path.join(tmp, "empty.aesgcm")
        open(empty, "wb").close()
        p = run_backup_cli(work, ["verify", empty])
        check("tamper: archivo vacio rechazado", p.returncode != 0, p.returncode)

        # Cabecera: nonce alterado (mismo largo) e iterations fuera de limites.
        hlen = int.from_bytes(blob[7:11], "big")
        header = json.loads(blob[11:11 + hlen])
        ct = blob[11 + hlen:]

        def rebuild(hdr, name):
            hb = json.dumps(hdr, sort_keys=True, separators=(",", ":")).encode()
            path = os.path.join(tmp, name)
            with open(path, "wb") as fh:
                fh.write(b"ERPBK2\n" + len(hb).to_bytes(4, "big") + hb + ct)
            return run_backup_cli(work, ["verify", path])

        h2 = dict(header); h2["nonce"] = ("A" if header["nonce"][0] != "A" else "B") + header["nonce"][1:]
        p = rebuild(h2, "nonce.tar.gz.aesgcm")
        check("tamper: nonce de cabecera alterado rechazado", p.returncode != 0, p.returncode)
        h3 = dict(header); h3["iterations"] = 10
        p = rebuild(h3, "kdf.tar.gz.aesgcm")
        check("tamper: iterations KDF fuera de limites rechazado", p.returncode != 0, p.returncode)
        h4 = dict(header); h4["iterations"] = 600001
        p = rebuild(h4, "hdr.tar.gz.aesgcm")
        check("tamper: cabecera alterada (AAD) rechazada", p.returncode != 0, p.returncode)

        # ---------- restore v2 ----------
        target = os.path.join(tmp, "target1")
        os.makedirs(target)
        p = run_backup_cli(work, ["restore", bk, "--target", target, "--admin", "test-admin"])
        r = last_json(p.stdout) or {}
        check("restore v2: exit 0 autenticado", p.returncode == 0 and r.get("authenticated") is True
              and r.get("result") == "ok" and r.get("admin") == "test-admin", (p.returncode, r))
        check("restore v2: fila marcador en tenant restaurado",
              db_scalar(os.path.join(target, "tenants", co1 + ".db"),
                        "SELECT nombre FROM pay_employees WHERE id='emp_bk'") == "Bk Marker")
        check("restore v2: uploads restaurados",
              open(os.path.join(target, "uploads", co1, "marker.txt")).read() == "contenido-marker")
        check("restore v2: tenant 2 restaurado",
              os.path.isfile(os.path.join(target, "tenants", co2 + ".db")))

        # Restore con clave incorrecta sobre destino sembrado: no toca nada.
        target2 = os.path.join(tmp, "target2")
        os.makedirs(os.path.join(target2, "tenants"))
        _c = sqlite3.connect(os.path.join(target2, "erp.db"))
        _c.execute("CREATE TABLE sentinel (v TEXT)"); _c.execute("INSERT INTO sentinel VALUES ('intacto')"); _c.commit(); _c.close()
        p = run_backup_cli(work, ["restore", bk, "--target", target2], {"ERP_BACKUP_PASSPHRASE": "incorrecta"})
        check("restore: clave incorrecta no modifica el destino",
              p.returncode != 0 and db_scalar(os.path.join(target2, "erp.db"), "SELECT v FROM sentinel") == "intacto",
              (p.returncode, p.stderr[-160:]))

        # ---------- compatibilidad CBC ----------
        check("openssl disponible para fixture CBC", shutil.which("openssl") is not None)
        pdir = os.path.join(tmp, "plainbackups")
        p = run_backup_cli(work, ["backup", "--no-encrypt", "--dir", pdir])
        plain_tar = os.path.join(pdir, [f for f in os.listdir(pdir) if f.endswith(".tar.gz")][0])
        cbc_path = os.path.join(tmp, "legacy.tar.gz.enc")
        env_c = dict(os.environ, ERP_BACKUP_PASSPHRASE=PASS)
        subprocess.run(["openssl", "enc", "-aes-256-cbc", "-pbkdf2", "-salt", "-pass", "env:ERP_BACKUP_PASSPHRASE",
                        "-in", plain_tar, "-out", cbc_path], check=True, env=env_c)
        p = run_backup_cli(work, ["verify", cbc_path])
        check("CBC: sin confirmacion explicita no se lee", p.returncode != 0 and "allow-legacy-cbc" in p.stderr, (p.returncode, p.stderr[-160:]))
        p = run_backup_cli(work, ["verify", "--allow-legacy-cbc", cbc_path])
        v = last_json(p.stdout) or {}
        check("CBC: con confirmacion verifica como legacy no autenticado",
              p.returncode == 0 and v.get("legacy") is True and v.get("authenticated") is False, (p.returncode, v))
        target3 = os.path.join(tmp, "target3"); os.makedirs(target3)
        p = run_backup_cli(work, ["restore", "--allow-legacy-cbc", cbc_path, "--target", target3])
        r = last_json(p.stdout) or {}
        check("CBC: restore legacy marcado en resultado",
              p.returncode == 0 and r.get("legacy") is True and r.get("authenticated") is False, (p.returncode, r))
        # Manifiesto CBC alterado (sha falso) -> rechazado aunque la clave sea buena.
        _stage = tempfile.mkdtemp(prefix="cbcbad-")
        with tarfile.open(plain_tar, "r:gz") as tf:
            tf.extractall(_stage)
        _mf = os.path.join(_stage, "manifest.json")
        _m = json.loads(open(_mf).read())
        if _m.get("files"):
            _m["files"][0]["sha256"] = "0" * 64
        open(_mf, "w").write(json.dumps(_m))
        _bad_tar = os.path.join(tmp, "badmanifest.tar.gz")
        with tarfile.open(_bad_tar, "w:gz") as tf:
            for n in sorted(os.listdir(_stage)):
                tf.add(os.path.join(_stage, n), arcname=n)
        _bad_cbc = os.path.join(tmp, "badmanifest.tar.gz.enc")
        subprocess.run(["openssl", "enc", "-aes-256-cbc", "-pbkdf2", "-salt", "-pass", "env:ERP_BACKUP_PASSPHRASE",
                        "-in", _bad_tar, "-out", _bad_cbc], check=True, env=env_c)
        p = run_backup_cli(work, ["verify", "--allow-legacy-cbc", _bad_cbc])
        check("CBC: manifiesto alterado (sha256) rechazado", p.returncode != 0, (p.returncode, p.stderr[-160:]))
        shutil.rmtree(_stage, ignore_errors=True)
        # Formato desconocido
        unk = os.path.join(tmp, "unk.bin")
        open(unk, "wb").write(b"esto no es un respaldo" * 10)
        p = run_backup_cli(work, ["verify", unk])
        check("formato desconocido rechazado sin downgrade", p.returncode != 0 and "desconocido" in p.stderr, (p.returncode, p.stderr[-160:]))

        # ---------- restauracion hostil ----------
        def craft_tar(path, members):
            with tarfile.open(path, "w:gz") as tf:
                for name, data in members:
                    ti = tarfile.TarInfo(name)
                    ti.size = len(data)
                    tf.addfile(ti, io.BytesIO(data))
            return path

        evil = craft_tar(os.path.join(tmp, "evil.tar.gz"), [("../evil.txt", b"x"), ("manifest.json", b"{}")])
        target4 = os.path.join(tmp, "target4"); os.makedirs(target4)
        p = run_backup_cli(work, ["restore", "--allow-plain", evil, "--target", target4])
        check("hostil: path traversal rechazado y nada escrito fuera", p.returncode != 0
              and not os.path.exists(os.path.join(tmp, "evil.txt")), (p.returncode, p.stderr[-160:]))
        link_tar = os.path.join(tmp, "link.tar.gz")
        with tarfile.open(link_tar, "w:gz") as tf:
            ti = tarfile.TarInfo("erp.db"); ti.size = 3
            tf.addfile(ti, io.BytesIO(b"abc"))
            lt = tarfile.TarInfo("enlace"); lt.type = tarfile.SYMTYPE; lt.linkname = "/etc/passwd"
            tf.addfile(lt)
        p = run_backup_cli(work, ["restore", "--allow-plain", link_tar, "--target", target4])
        check("hostil: symlink rechazado", p.returncode != 0, (p.returncode, p.stderr[-160:]))
        dup = craft_tar(os.path.join(tmp, "dup.tar.gz"), [("erp.db", b"a"), ("erp.db", b"b")])
        p = run_backup_cli(work, ["restore", "--allow-plain", dup, "--target", target4])
        check("hostil: ruta duplicada rechazada", p.returncode != 0, (p.returncode, p.stderr[-160:]))
        p = run_backup_cli(work, ["restore", bk, "--target", target4, "--max-file-bytes", "10"])
        check("hostil: limite de tamano por archivo aplicado", p.returncode != 0, (p.returncode, p.stderr[-160:]))

        # Tipo incompatible en destino: aborta sin tocar lo existente.
        target5 = os.path.join(tmp, "target5")
        os.makedirs(os.path.join(target5, "modules", "gastos"))
        with open(os.path.join(target5, "modules", "gastos", "uploads"), "w") as fh:
            fh.write("soy un archivo, no un directorio")
        os.makedirs(os.path.join(target5, "tenants"))
        _c = sqlite3.connect(os.path.join(target5, "erp.db"))
        _c.execute("CREATE TABLE sentinel (v TEXT)"); _c.execute("INSERT INTO sentinel VALUES ('original')"); _c.commit(); _c.close()
        with open(os.path.join(target5, "tenants", co1 + ".db"), "wb") as fh:
            fh.write(b"sentinel-tenant")
        os.makedirs(os.path.join(work, "modules", "gastos", "uploads"), exist_ok=True)
        with open(os.path.join(work, "modules", "gastos", "uploads", "foto.txt"), "w") as fh:
            fh.write("foto")
        p = run_backup_cli(work, ["backup", "--dir", bdir])
        bk2 = sorted([f for f in os.listdir(bdir) if f.endswith(".tar.gz.aesgcm")],
                     key=lambda f: os.path.getmtime(os.path.join(bdir, f)))[-1]
        p = run_backup_cli(work, ["restore", os.path.join(bdir, bk2), "--target", target5])
        _ok_pre = (p.returncode != 0
                   and db_scalar(os.path.join(target5, "erp.db"), "SELECT v FROM sentinel") == "original"
                   and open(os.path.join(target5, "tenants", co1 + ".db"), "rb").read() == b"sentinel-tenant"
                   and open(os.path.join(target5, "modules", "gastos", "uploads")).read() == "soy un archivo, no un directorio")
        check("restore: tipo incompatible en destino aborta sin tocar nada", _ok_pre,
              (p.returncode, p.stderr[-200:]))

        # Rollback real: fallo inyectado al instalar la SEGUNDA unidad; la
        # primera (erp.db, ya sustituida) debe volver a su contenido previo.
        import importlib.util as _ilu
        _spec = _ilu.spec_from_file_location("bkmod", os.path.join(work, "scripts", "backup.py"))
        bkmod = _ilu.module_from_spec(_spec); _spec.loader.exec_module(bkmod)
        _stage = os.path.join(tmp, "rb-stage"); _tgt = os.path.join(tmp, "rb-target")
        os.makedirs(os.path.join(_stage, "tenants")); os.makedirs(os.path.join(_tgt, "tenants"))
        open(os.path.join(_stage, "erp.db"), "wb").write(b"nueva-central")
        open(os.path.join(_stage, "tenants", "co_x.db"), "wb").write(b"nuevo-tenant")
        open(os.path.join(_tgt, "erp.db"), "wb").write(b"central-original")
        open(os.path.join(_tgt, "tenants", "co_x.db"), "wb").write(b"tenant-original")
        _orig_move = bkmod._move_path
        _state = {"failed": False}

        def _flaky(src, dst):
            if src == os.path.join(_stage, "tenants") and not _state["failed"]:
                _state["failed"] = True
                raise OSError("fallo inyectado de prueba")
            return _orig_move(src, dst)

        bkmod._move_path = _flaky
        _rb_err = None
        try:
            bkmod.install_staging(_stage, _tgt)
        except Exception as e:
            _rb_err = e
        finally:
            bkmod._move_path = _orig_move
        check("rollback: fallo a mitad restaura lo ya sustituido",
              _rb_err is not None
              and open(os.path.join(_tgt, "erp.db"), "rb").read() == b"central-original"
              and open(os.path.join(_tgt, "tenants", "co_x.db"), "rb").read() == b"tenant-original",
              str(_rb_err)[:200])

        # ---------- retencion events/audit_events ----------
        central = os.path.join(work, "erp.db")
        _c = sqlite3.connect(central)
        _now = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime())
        _old = "2020-01-01T00:00:00"
        _mid = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(time.time() - 100 * 86400))
        for i in range(5):
            _c.execute("INSERT INTO events (id,kind,created_at) VALUES (?,?,?)", ("ev_old%d" % i, "visit", _old))
        _c.execute("INSERT INTO events (id,kind,created_at) VALUES ('ev_new','visit',?)", (_now,))
        for i, (aid, ts) in enumerate([("au_400d", _old), ("au_100d", _mid), ("au_new", _now)]):
            _c.execute("INSERT INTO audit_events (id,company_id,action,created_at) VALUES (?,?,?,?)",
                       (aid, co1, "test.retention", ts))
        _c.commit(); _c.close()
        _t = sqlite3.connect(t1)
        _t.execute("INSERT INTO audit_outbox (id,company_id,user_id,actor,action,resource,detail,ip,created_at,attempts,last_error) "
                   "VALUES ('au_ob_keep',?,?,?,?,?,?,?,?,?,?)",
                   (co1, "u1", "a@b.c", "test.pending", "", "{}", "127.0.0.1", _old, 3, "error previo"))
        _t.commit(); _t.close()
        p = run_backup_cli(work, ["retention"], {"ERP_AUDIT_RETENTION_DAYS": "0"})
        rj = last_json(p.stdout) or {}
        check("retencion: corre con guardas (regla)", p.returncode == 0, (p.returncode, p.stderr[-160:]))
        check("retencion: events viejos fuera, recientes dentro",
              db_scalar(central, "SELECT COUNT(*) FROM events WHERE id LIKE 'ev_old%'") == 0
              and db_scalar(central, "SELECT COUNT(*) FROM events WHERE id='ev_new'") == 1)
        check("retencion: audit 365d borra 400d pero guarda anti-cero conserva 100d",
              db_scalar(central, "SELECT COUNT(*) FROM audit_events WHERE id='au_400d'") == 0
              and db_scalar(central, "SELECT COUNT(*) FROM audit_events WHERE id='au_100d'") == 1
              and db_scalar(central, "SELECT COUNT(*) FROM audit_events WHERE id='au_new'") == 1)
        p = run_backup_cli(work, ["retention"], {"ERP_AUDIT_RETENTION_DAYS": "30"})
        check("retencion: con 30d configurado el de 100d sale",
              db_scalar(central, "SELECT COUNT(*) FROM audit_events WHERE id='au_100d'") == 0)
        # Lotes grandes + reanudacion (idempotente: correr dos veces).
        _c = sqlite3.connect(central)
        _c.executemany("INSERT INTO events (id,kind,created_at) VALUES (?,?,?)",
                       [("ev_bulk%d" % i, "visit", _old) for i in range(2500)])
        _c.commit(); _c.close()
        run_backup_cli(work, ["retention"])
        p = run_backup_cli(work, ["retention"])
        check("retencion: lotes grandes completos e idempotente",
              p.returncode == 0 and db_scalar(central, "SELECT COUNT(*) FROM events WHERE id LIKE 'ev_bulk%'") == 0)
        _t = sqlite3.connect(t1)
        _ob = _t.execute("SELECT COUNT(*) FROM audit_outbox WHERE id='au_ob_keep'").fetchone()[0]
        _t.close()
        check("retencion: audit_outbox pendiente JAMAS se elimina", _ob == 1, _ob)

        # ---------- programacion, alertas, rotacion ----------
        sdir = os.path.join(tmp, "scheduled")
        os.makedirs(sdir)
        webhook_posts.clear()
        p = run_backup_cli(work, ["scheduled", "--dir", sdir], {"ERP_BACKUP_WEBHOOK_URL": webhook_url})
        kinds = [x.get("kind") for x in webhook_posts]
        check("scheduled: exit 0 con webhook success+missed inicial",
              p.returncode == 0 and "success" in kinds, (p.returncode, kinds, p.stderr[-160:]))
        sched_files = [f for f in os.listdir(sdir) if f.endswith(".tar.gz.aesgcm")]
        check("scheduled: genero un respaldo", len(sched_files) == 1, sched_files)
        # Concurrencia: lock tomado -> exit 3 + alerta locked.
        webhook_posts.clear()
        _lf = open(os.path.join(sdir, ".erp-backup.lock"), "a+")
        fcntl.flock(_lf.fileno(), fcntl.LOCK_EX)
        try:
            p = run_backup_cli(work, ["scheduled", "--dir", sdir], {"ERP_BACKUP_WEBHOOK_URL": webhook_url})
        finally:
            fcntl.flock(_lf.fileno(), fcntl.LOCK_UN); _lf.close()
        kinds = [x.get("kind") for x in webhook_posts]
        check("scheduled: concurrencia sale 3 con alerta locked", p.returncode == 3 and "locked" in kinds, (p.returncode, kinds))
        # Fallo sin secreto -> alerta failure.
        webhook_posts.clear()
        p = run_backup_cli(work, ["scheduled", "--dir", sdir],
                           {"ERP_BACKUP_WEBHOOK_URL": webhook_url, "ERP_BACKUP_PASSPHRASE": None}, expect_pass=False)
        kinds = [x.get("kind") for x in webhook_posts]
        check("scheduled: sin secreto falla con alerta failure", p.returncode != 0 and "failure" in kinds, (p.returncode, kinds))
        # Ausencia esperada: envejecer el respaldo y correr de nuevo.
        webhook_posts.clear()
        newest = max((os.path.join(sdir, f) for f in os.listdir(sdir) if f.endswith(".tar.gz.aesgcm")),
                     key=os.path.getmtime)
        _old_t = time.time() - 3 * 86400
        os.utime(newest, (_old_t, _old_t))
        p = run_backup_cli(work, ["scheduled", "--dir", sdir], {"ERP_BACKUP_WEBHOOK_URL": webhook_url})
        kinds = [x.get("kind") for x in webhook_posts]
        check("scheduled: ausencia prolongada genera alerta missed", p.returncode == 0 and "missed" in kinds, (p.returncode, kinds))
        # Rotacion keep=2: nunca borra el mas reciente; conserva 2.
        for i, name in enumerate(["erp-20200101-000000.tar.gz.aesgcm", "erp-20200102-000000.tar.gz.aesgcm",
                                  "erp-20200103-000000.tar.gz.aesgcm"]):
            fp = os.path.join(sdir, name)
            with open(fp, "wb") as fh:
                fh.write(b"fake")
            _tstamp = time.time() - (10 - i) * 86400
            os.utime(fp, (_tstamp, _tstamp))
        p = run_backup_cli(work, ["scheduled", "--dir", sdir, "--keep", "2"],
                           {"ERP_BACKUP_WEBHOOK_URL": webhook_url})
        remaining = sorted(f for f in os.listdir(sdir) if f.endswith(".tar.gz.aesgcm"))
        check("rotacion: conserva los 2 mas recientes y nunca el ultimo",
              p.returncode == 0 and len(remaining) == 2, (p.returncode, remaining))

        # Notificaciones: webhook caido / HTTP 500 / sin canal -> exit 4
        # aunque el backup se haya generado bien (nunca exito silencioso).
        import socket as _sock
        _ts = _sock.socket(); _ts.bind(("127.0.0.1", 0)); _closed = _ts.getsockname()[1]; _ts.close()
        ndir = os.path.join(tmp, "notif-refused"); os.makedirs(ndir)
        p = run_backup_cli(work, ["scheduled", "--dir", ndir],
                           {"ERP_BACKUP_WEBHOOK_URL": "http://127.0.0.1:%d/hook" % _closed,
                            "ERP_BACKUP_SMTP_HOST": None, "ERP_BACKUP_SMTP_TO": None})
        _r = last_json(p.stdout) or {}
        check("scheduled: webhook caido -> exit 4, backup ok / notificacion fallida",
              p.returncode == 4 and _r.get("backup_success") is True
              and _r.get("notification_success") is False and _r.get("notifications") == "failed",
              (p.returncode, _r))
        check("scheduled: con webhook caido el backup igualmente se genero",
              len([f for f in os.listdir(ndir) if f.endswith(".tar.gz.aesgcm")]) >= 1)

        class Hook500(BaseHTTPRequestHandler):
            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                self.rfile.read(n)
                self.send_response(500); self.end_headers()

            def log_message(self, *a):
                pass

        srv500 = ThreadingHTTPServer(("127.0.0.1", 0), Hook500)
        threading.Thread(target=srv500.serve_forever, daemon=True).start()
        try:
            ndir2 = os.path.join(tmp, "notif-500"); os.makedirs(ndir2)
            p = run_backup_cli(work, ["scheduled", "--dir", ndir2],
                               {"ERP_BACKUP_WEBHOOK_URL": "http://127.0.0.1:%d/hook" % srv500.server_address[1],
                                "ERP_BACKUP_SMTP_HOST": None, "ERP_BACKUP_SMTP_TO": None})
            _r = last_json(p.stdout) or {}
            check("scheduled: webhook HTTP 500 -> exit 4 con backup_success",
                  p.returncode == 4 and _r.get("backup_success") is True
                  and _r.get("notification_success") is False and _r.get("notifications") == "failed",
                  (p.returncode, _r))
        finally:
            srv500.shutdown()

        ndir3 = os.path.join(tmp, "notif-none"); os.makedirs(ndir3)
        p = run_backup_cli(work, ["scheduled", "--dir", ndir3],
                           {"ERP_BACKUP_WEBHOOK_URL": None, "ERP_BACKUP_SMTP_HOST": None, "ERP_BACKUP_SMTP_TO": None})
        _r = last_json(p.stdout) or {}
        check("scheduled: sin canal configurado NO se presenta como operativo (exit 4)",
              p.returncode == 4 and _r.get("backup_success") is True
              and _r.get("notification_success") is False and _r.get("notifications") == "not_configured"
              and "NO estan operativas" in p.stderr,
              (p.returncode, _r, p.stderr[-200:]))

        # ---------- Impuestos 606: HMAC fail-closed ----------
        s, j = req(admin, "GET", "/api/modules/impuestos/606/backup")
        check("606: sin secreto configurado la exportacion falla explicita", s == 500, (s, str(j)[:160]))
        _t = sqlite3.connect(t1)
        _t.execute("INSERT OR REPLACE INTO settings VALUES ('impuestos_backup.hmac_secret','test-secret-606')")
        _t.commit(); _t.close()
        s, j = req(admin, "POST", "/api/modules/impuestos/606/reports", {"period": "202612", "name": "Bk606"})
        irep = (j.get("report") or j).get("id")
        s, j = req(admin, "POST", "/api/modules/impuestos/606/reports/%s/records" % irep,
                   {"encf": "B0100000901", "rnc_emisor": "10123456789", "fecha": "2026-12-15", "monto_total": 1180, "itbis": 180})
        s, backup = req(admin, "GET", "/api/modules/impuestos/606/backup")
        sig = ((backup.get("meta") or {}).get("hmac") or "") if isinstance(backup, dict) else ""
        check("606: con secreto exporta firmado", s == 200 and len(sig) == 64, (s, str(backup)[:160]))
        _before = db_scalar(t1, "SELECT COUNT(*) FROM f606_invoices")
        tampered = json.loads(json.dumps(backup))
        tampered["storage"]["dgii-reportes"]["reports"][0]["records"][0]["montoTotal"] = 999999
        s, j = req(admin, "POST", "/api/modules/impuestos/606/backup/import", tampered)
        check("606: firma manipulada rechazada sin escribir",
              s == 400 and db_scalar(t1, "SELECT COUNT(*) FROM f606_invoices") == _before, (s, str(j)[:160]))
        unsigned = json.loads(json.dumps(backup)); del unsigned["meta"]
        s, j = req(admin, "POST", "/api/modules/impuestos/606/backup/import", unsigned)
        check("606: legacy sin confirmacion rechazado sin escribir",
              s == 400 and db_scalar(t1, "SELECT COUNT(*) FROM f606_invoices") == _before, (s, str(j)[:160]))
        s, j = req(admin, "POST", "/api/modules/impuestos/606/backup/import", dict(unsigned, confirm_legacy=True))
        check("606: legacy con confirmacion administrativa importa marcado",
              s == 200 and j.get("legacy") is True and j.get("verified") is False, (s, str(j)[:160]))
        _t = sqlite3.connect(t1)
        _t.execute("DELETE FROM settings WHERE key='impuestos_backup.hmac_secret'")
        _t.commit(); _t.close()
        s, j = req(admin, "POST", "/api/modules/impuestos/606/backup/import", backup)
        check("606: firmado pero servidor sin secreto -> rechazo sin escribir",
              s == 400, (s, str(j)[:160]))

        print("FALLOS:", fails if fails else "ninguno")
        return 1 if fails else 0
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
        hook_srv.shutdown()


if __name__ == "__main__":
    raise SystemExit(main())
