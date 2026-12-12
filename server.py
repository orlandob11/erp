"""ERP - nucleo.

El nucleo solo sabe de: cuentas/sesiones, ajustes, el Home (launcher de
apps) y el descubrimiento/activacion de modulos. Cada modulo vive en su
propia carpeta bajo modules/<id>/ con este contrato:

  modules/<id>/module.json   manifiesto (id, name, version, entry, app_dir, icon)
  modules/<id>/module.py     register(ctx) -> {init_db, routes, dashboard}
  modules/<id>/app/          pagina propia (index.html, script.js, style.css, icono)

Al arrancar, el nucleo escanea modules/* (ignora _* y .*), registra los
modulos nuevos en la tabla installed_modules (activados por defecto) y
monta sus rutas /api/modules/<id>/*. Un administrador puede
activar/desactivar un modulo desde Cuenta -> Modulos instalados, sin
reiniciar (estilo WordPress): desactivado, su API y su pagina responden
404 y desaparece del Home. Su carpeta y sus datos quedan intactos.

La sesion es compartida: la cookie del nucleo vale en las paginas de los
modulos (mismo origen), por eso /api/me funciona en cualquier modulo.
"""
import hashlib
import hmac
import importlib.util
import json
import os
import re
import secrets
import sqlite3
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

PORT = int(os.environ.get("PORT", "80"))
BASE = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE, "erp.db")
MODULES_DIR = os.path.join(BASE, "modules")
SESSION_DAYS = 30
PBKDF2_ITER = 200_000
COOKIE_SECURE = os.environ.get("COOKIE_SECURE", "") == "1"
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,30}$")
SETTING_DEFS = {"currency": "RD$", "company": ""}

MIME = {
    ".html": "text/html; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
    ".json": "application/json; charset=utf-8",
    ".webmanifest": "application/manifest+json; charset=utf-8",
}
STATIC_EXTS = frozenset(MIME)

# Registro en memoria: id -> {manifest, dir, app_dir, routes, dashboard, loaded, error}
REGISTRY = {}


_SCHEMA_LOCK = threading.Lock()
_SCHEMA_READY = False


def get_db():
    global _SCHEMA_READY
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=5000")
    if _SCHEMA_READY:
        return conn
    with _SCHEMA_LOCK:
        if _SCHEMA_READY:
            return conn
        _create_core_schema(conn)
        _SCHEMA_READY = True
    return conn


def _create_core_schema(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS users (
        id TEXT PRIMARY KEY, name TEXT NOT NULL, username TEXT NOT NULL UNIQUE,
        pw TEXT NOT NULL, role TEXT NOT NULL DEFAULT 'member',
        active INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS sessions (
        token TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id),
        created_at TEXT NOT NULL, expires_at REAL NOT NULL)""")
    conn.execute("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    conn.execute("""CREATE TABLE IF NOT EXISTS installed_modules (
        id TEXT PRIMARY KEY, version TEXT NOT NULL DEFAULT '',
        enabled INTEGER NOT NULL DEFAULT 1,
        discovered_at TEXT NOT NULL, updated_at TEXT NOT NULL)""")
    for k, v in SETTING_DEFS.items():
        conn.execute("INSERT OR IGNORE INTO settings(key, value) VALUES(?,?)", (k, v))
    conn.commit()
    return conn


def now_iso():
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime())


def new_id(prefix):
    return prefix + secrets.token_hex(8)


def clean_str(v, maxlen):
    return str(v or "").strip()[:maxlen]


def get_setting(conn, key, default=""):
    row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


def set_setting(conn, key, value):
    conn.execute("INSERT OR REPLACE INTO settings(key, value) VALUES(?,?)", (key, str(value)))


def hash_pw(password):
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ITER)
    return "pbkdf2$%d$%s$%s" % (PBKDF2_ITER, salt.hex(), dk.hex())


def check_pw(password, stored):
    try:
        _, iters, salt_h, dk_h = stored.split("$")
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt_h), int(iters))
        return hmac.compare_digest(dk.hex(), dk_h)
    except Exception:
        return False


def public_user(row):
    return {"id": row["id"], "name": row["name"], "username": row["username"],
            "role": row["role"], "active": bool(row["active"])}


USERNAME_RE = re.compile(r"^[a-z0-9_.\-]{3,30}$")


class Ctx:
    """Objetos que el nucleo entrega a cada modulo al registrarse."""

    def setting(self, conn, key, default=""):
        return get_setting(conn, key, default)

    def set_setting(self, conn, key, value):
        set_setting(conn, key, value)

    def now(self):
        return now_iso()

    def logo_bytes(self, conn):
        """Bytes JPEG del logo de la empresa (subido en Cuenta) o None."""
        fname = get_setting(conn, "company_logo", "")
        if not fname or fname != os.path.basename(fname):
            return None
        path = os.path.join(BASE, "uploads", fname)
        try:
            with open(path, "rb") as fh:
                return fh.read()
        except OSError:
            return None

    def logo_dataurl(self, conn):
        raw = self.logo_bytes(conn)
        if not raw:
            return ""
        import base64 as _b64
        return "data:image/jpeg;base64," + _b64.b64encode(raw).decode("ascii")


def module_enabled(module_id):
    conn = get_db()
    try:
        row = conn.execute("SELECT enabled FROM installed_modules WHERE id=?", (module_id,)).fetchone()
        return bool(row and row["enabled"])
    finally:
        conn.close()


def discover_modules(conn):
    """Escanea modules/*/module.json, registra faltantes y carga los validos."""
    REGISTRY.clear()
    if not os.path.isdir(MODULES_DIR):
        return
    for dirname in sorted(os.listdir(MODULES_DIR)):
        if dirname.startswith(("_", ".")):
            continue
        mdir = os.path.join(MODULES_DIR, dirname)
        mfile = os.path.join(mdir, "module.json")
        if not os.path.isdir(mdir) or not os.path.isfile(mfile):
            continue
        try:
            with open(mfile, "r", encoding="utf-8") as fh:
                manifest = json.load(fh)
        except Exception as e:
            print("ERP: manifiesto invalido en %s: %s" % (dirname, e), flush=True)
            continue
        mid = str(manifest.get("id") or "")
        if not SLUG_RE.match(mid) or mid != dirname:
            print("ERP: module.json de %s con id invalido o distinto de la carpeta (%r); se omite" % (dirname, mid), flush=True)
            continue
        entry = clean_str(manifest.get("entry", "module.py"), 80)
        app_dir_name = clean_str(manifest.get("app_dir", "app"), 80).strip("/")
        entry_path = os.path.join(mdir, entry)
        app_dir = os.path.join(mdir, app_dir_name)
        if not os.path.isfile(entry_path) or not os.path.isdir(app_dir):
            print("ERP: modulo %s sin entry/app_dir valido; se omite" % mid, flush=True)
            continue
        ts = now_iso()
        # Instalacion: fila nueva -> activado por defecto. Si ya existia, se
        # respeta su estado (activado/desactivado por el administrador).
        conn.execute("""INSERT INTO installed_modules (id, version, enabled, discovered_at, updated_at)
            VALUES (?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET version=excluded.version, updated_at=excluded.updated_at""",
                     (mid, clean_str(manifest.get("version"), 20), 1, ts, ts))
        conn.commit()
        entry_rec = {
            "manifest": manifest, "id": mid, "dir": mdir, "app_dir": app_dir,
            "name": clean_str(manifest.get("name"), 60) or mid,
            "description": clean_str(manifest.get("description"), 200),
            "version": clean_str(manifest.get("version"), 20),
            "order": manifest.get("order") if isinstance(manifest.get("order"), (int, float)) else 100,
            "icon": clean_str(manifest.get("icon", "icon-512.png"), 80),
            "page": "/modules/%s/" % mid,
            "loaded": False, "error": "", "routes": [], "dashboard": None,
        }
        try:
            spec = importlib.util.spec_from_file_location("erp_module_" + mid.replace("-", "_"), entry_path)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            reg = mod.register(Ctx()) or {}
            if callable(reg.get("init_db")):
                reg["init_db"](conn)
            for method, pattern, func in reg.get("routes") or []:
                entry_rec["routes"].append((str(method).upper(), re.compile(pattern), func))
            if callable(reg.get("dashboard")):
                entry_rec["dashboard"] = reg["dashboard"]
            entry_rec["loaded"] = True
            print("ERP: modulo %s v%s cargado (%d ruta(s))" % (mid, entry_rec["version"], len(entry_rec["routes"])), flush=True)
        except Exception as e:
            entry_rec["error"] = str(e)
            print("ERP: modulo %s fallo al cargar: %s" % (mid, e), flush=True)
        REGISTRY[mid] = entry_rec
    conn.commit()


def enabled_modules():
    out = [m for m in REGISTRY.values() if m["loaded"] and module_enabled(m["id"])]
    return sorted(out, key=lambda m: (m["order"], m["id"]))


def module_shortcuts(m):
    """Atajos declarados en el manifiesto (long-press en el Home).
    Solo se aceptan URLs dentro de la pagina del propio modulo."""
    out = []
    raw = m["manifest"].get("shortcuts") or []
    if not isinstance(raw, list):
        return out
    for s in raw[:8]:
        if not isinstance(s, dict):
            continue
        url = clean_str(s.get("url"), 200)
        if not url.startswith(m["page"]):
            continue
        out.append({
            "id": clean_str(s.get("id"), 40),
            "label": clean_str(s.get("label"), 60) or clean_str(s.get("id"), 40),
            "icon": clean_str(s.get("icon"), 8) or "•",
            "url": url,
        })
    return out


def module_public(m, conn=None):
    row = None
    if conn is not None:
        row = conn.execute("SELECT enabled FROM installed_modules WHERE id=?", (m["id"],)).fetchone()
    return {
        "id": m["id"], "name": m["name"], "version": m["version"],
        "description": m["description"], "order": m["order"],
        "icon": "/modules/%s/%s" % (m["id"], m["icon"].lstrip("/")),
        "url": m["page"], "loaded": m["loaded"], "error": m["error"],
        "enabled": bool(row["enabled"]) if row else module_enabled(m["id"]),
        "routes": len(m["routes"]),
        "shortcuts": module_shortcuts(m),
    }


class Handler(BaseHTTPRequestHandler):
    server_version = "ERP/1.0"
    protocol_version = "HTTP/1.1"  # keep-alive: el navegador reusa la conexion entre llamadas API
    timeout = 30  # segundos por socket (anti slow-loris basico)

    def log_message(self, fmt, *args):
        if os.environ.get("ERP_LOG") == "1":
            print("%s %s" % (time.strftime("%Y-%m-%dT%H:%M:%S"), fmt % args), flush=True)

    def _security_headers(self):
        csp = ("default-src 'self'; "
               "script-src 'self' https://cdn.jsdelivr.net https://unpkg.com https://cdn.sheetjs.com; "
               "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
               "font-src 'self' https://fonts.gstatic.com data:; "
               "img-src 'self' data: blob: https:; media-src 'self' blob:; "
               "frame-src 'self' blob:; worker-src 'self'; connect-src 'self'; "
               "object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'")
        extra = os.environ.get("ERP_CSP_EXTRA", "")
        if extra:
            csp += " " + extra
        return {
            "Content-Security-Policy": csp,
            "X-Content-Type-Options": "nosniff",
            "X-Frame-Options": "DENY",
            "Referrer-Policy": "same-origin",
            "Permissions-Policy": "camera=(self), microphone=(), geolocation=()",
        }

    def _origin_ok(self):
        """Anti-CSRF: en mutaciones, si el navegador manda Origin debe ser el nuestro."""
        origin = self.headers.get("Origin", "")
        if not origin:
            return True
        try:
            host = urlparse(origin).netloc
        except Exception:
            return False
        return bool(host) and host == (self.headers.get("Host") or "")

    # ---- helpers para el nucleo y para los modulos ----
    def db(self):
        return get_db()

    def json(self, obj, status=200, headers=None):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        for k, v in {**self._security_headers(), **(headers or {})}.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    # alias con el nombre historico
    _json = json

    def send_bytes(self, body, ctype, fname=None, status=200):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in self._security_headers().items():
            self.send_header(k, v)
        if fname:
            self.send_header("Content-Disposition", 'attachment; filename="%s"' % fname)
        self.end_headers()
        self.wfile.write(body)

    def serve_photo(self, fpath, ctype):
        with open(fpath, "rb") as fh:
            raw = fh.read()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(raw)))
        for k, v in self._security_headers().items():
            self.send_header(k, v)
        self.send_header("Cache-Control", "private, max-age=3600")
        self.end_headers()
        self.wfile.write(raw)

    def body(self, max_bytes=1024 * 1024):
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length <= 0 or length > max_bytes:
            return None
        try:
            data = json.loads(self.rfile.read(length).decode("utf-8"))
            return data if isinstance(data, dict) else None
        except Exception:
            return None

    _body = body

    def setting(self, conn, key, default=""):
        return get_setting(conn, key, default)

    def set_setting(self, conn, key, value):
        set_setting(conn, key, value)

    def _cookies(self):
        out = {}
        for part in (self.headers.get("Cookie") or "").split(";"):
            if "=" in part:
                k, v = part.strip().split("=", 1)
                out[k.strip()] = v.strip()
        return out

    def _session_cookie(self, token, max_age):
        cookie = "session=%s; HttpOnly; SameSite=Lax; Path=/; Max-Age=%d" % (token, max_age)
        if COOKIE_SECURE:
            cookie += "; Secure"
        return {"Set-Cookie": cookie}

    def session_user(self):
        token = self._cookies().get("session", "")
        if not token:
            return None
        conn = get_db()
        try:
            conn.execute("DELETE FROM sessions WHERE expires_at < ?", (time.time(),))
            srow = conn.execute("SELECT user_id FROM sessions WHERE token=?", (token,)).fetchone()
            if not srow:
                conn.commit()
                return None
            urow = conn.execute("SELECT * FROM users WHERE id=?", (srow["user_id"],)).fetchone()
            if not urow or not urow["active"]:
                conn.commit()
                return None
            conn.execute("UPDATE sessions SET expires_at=? WHERE token=?",
                         (time.time() + SESSION_DAYS * 86400, token))
            conn.commit()
            return public_user(urow)
        finally:
            conn.close()

    _session_user = session_user

    def require_auth(self):
        user = self.session_user()
        if not user:
            self.json({"error": "no autenticado"}, 401)
        return user

    _require_auth = require_auth

    def require_admin(self):
        user = self.require_auth()
        if not user:
            return None
        if user["role"] != "admin":
            self.json({"error": "solo administradores"}, 403)
            return None
        return user

    def _require_admin(self):
        return self.require_admin()

    def _new_session(self, user_id):
        token = secrets.token_hex(32)
        conn = get_db()
        try:
            conn.execute("INSERT INTO sessions (token, user_id, created_at, expires_at) VALUES (?,?,?,?)",
                         (token, user_id, now_iso(), time.time() + SESSION_DAYS * 86400))
            conn.commit()
        finally:
            conn.close()
        return token

    _login_fails = {}
    _login_lock = threading.Lock()

    def _login_blocked(self, key):
        now = time.time()
        with self._login_lock:
            hits = [t for t in self._login_fails.get(key, []) if now - t < 600]
            self._login_fails[key] = hits
            return len(hits) >= 10

    def _login_fail(self, key):
        with self._login_lock:
            self._login_fails.setdefault(key, []).append(time.time())

    # ---- despacho a modulos ----
    def _dispatch_module(self, method, path, query):
        """True si alguna ruta de modulo coincidio (y ya respondio)."""
        for mid, m in REGISTRY.items():
            for rmethod, regex, func in m["routes"]:
                if rmethod != method:
                    continue
                mm = regex.match(path)
                if not mm:
                    continue
                if not m["loaded"]:
                    self.json({"error": "modulo no disponible"}, 404)
                    return True
                if not module_enabled(mid):
                    self.json({"error": "modulo desactivado"}, 404)
                    return True
                try:
                    func(self, mm, query)
                except Exception as e:
                    print("ERP: error en modulo %s %s %s: %s" % (mid, method, path, e), flush=True)
                    try:
                        self.json({"error": "error interno del modulo"}, 500)
                    except Exception:
                        pass
                return True
        return False

    def _serve_static_file(self, fpath):
        if not os.path.isfile(fpath):
            self.json({"error": "no encontrado"}, 404)
            return
        with open(fpath, "rb") as fh:
            raw = fh.read()
        ext = os.path.splitext(fpath)[1]
        self.send_response(200)
        self.send_header("Content-Type", MIME.get(ext, "application/octet-stream"))
        self.send_header("Content-Length", str(len(raw)))
        for k, v in self._security_headers().items():
            self.send_header(k, v)
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(raw)

    def _serve_core_static(self, fname):
        self._serve_static_file(os.path.join(BASE, "app", fname))

    def _serve_module_page(self, mid, fname):
        m = REGISTRY.get(mid)
        if not m or not m["loaded"] or not module_enabled(mid):
            self.json({"error": "modulo no encontrado o desactivado"}, 404)
            return
        if os.path.splitext(fname)[1] not in STATIC_EXTS:
            self.json({"error": "no encontrado"}, 404)
            return
        self._serve_static_file(os.path.join(m["app_dir"], fname))

    # ---------- envoltorios: anti-crash + chequeo de Origin en mutaciones ----------
    def _guarded(self, fn, mutating=False):
        if mutating and not self._origin_ok():
            return self.json({"error": "origen no permitido"}, 403)
        try:
            fn()
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception:
            traceback.print_exc()
            try:
                self.json({"error": "error interno"}, 500)
            except Exception:
                pass

    def do_GET(self):
        self._guarded(self._do_GET)

    def do_POST(self):
        self._guarded(self._do_POST, mutating=True)

    def do_PATCH(self):
        self._guarded(self._do_PATCH, mutating=True)

    def do_DELETE(self):
        self._guarded(self._do_DELETE, mutating=True)

    # ---------- GET ----------
    def _do_GET(self):
        parsed = urlparse(self.path)
        path, q = parsed.path, parse_qs(parsed.query)

        if path == "/api/health":
            self.json({"ok": True, "app": "erp", "modules": [m["id"] for m in enabled_modules()]})
            return
        if path == "/api/setup-needed":
            conn = get_db()
            try:
                n = conn.execute("SELECT COUNT(*) c FROM users").fetchone()["c"]
            finally:
                conn.close()
            self.json({"needed": n == 0})
            return
        if path == "/api/me":
            user = self.session_user()
            if not user:
                self.json({"error": "no autenticado"}, 401)
                return
            conn = get_db()
            try:
                self.json({"user": user, "currency": get_setting(conn, "currency", "RD$"),
                           "company": get_setting(conn, "company", ""),
                           "logo_url": "/api/company-logo" if get_setting(conn, "company_logo", "") else ""})
            finally:
                conn.close()
            return
        if path == "/api/settings":
            if not self.require_auth():
                return
            conn = get_db()
            try:
                self.json({"currency": get_setting(conn, "currency", "RD$"),
                           "company": get_setting(conn, "company", ""),
                           "logo_url": "/api/company-logo" if get_setting(conn, "company_logo", "") else ""})
            finally:
                conn.close()
            return
        if path == "/api/company-logo":
            if not self.require_auth():
                return
            conn = get_db()
            try:
                fname = get_setting(conn, "company_logo", "")
            finally:
                conn.close()
            if not fname or fname != os.path.basename(fname):
                self.json({"error": "sin logo"}, 404)
                return
            fpath = os.path.join(BASE, "uploads", fname)
            if not os.path.isfile(fpath):
                self.json({"error": "sin logo"}, 404)
                return
            self.serve_photo(fpath, "image/jpeg")
            return
        if path == "/api/modules":
            if not self.require_auth():
                return
            conn = get_db()
            try:
                mods = [module_public(m, conn) for m in sorted(REGISTRY.values(), key=lambda x: (x["order"], x["id"]))]
                self.json({"modules": mods})
            finally:
                conn.close()
            return
        if path == "/api/dashboard":
            if not self.require_auth():
                return
            conn = get_db()
            try:
                tiles = []
                for m in enabled_modules():
                    tile = module_public(m, conn)
                    tile["badge"] = 0
                    tile["sub"] = ""
                    if m["dashboard"] is not None:
                        try:
                            d = m["dashboard"](conn, Ctx()) or {}
                            tile["badge"] = int(d.get("badge") or 0)
                            tile["sub"] = clean_str(d.get("sub"), 120)
                        except Exception as e:
                            print("ERP: dashboard del modulo %s fallo: %s" % (m["id"], e), flush=True)
                    tiles.append(tile)
                self.json({"company": get_setting(conn, "company", ""),
                           "currency": get_setting(conn, "currency", "RD$"),
                           "modules": tiles})
            finally:
                conn.close()
            return
        if path == "/api/users":
            if not self.require_admin():
                return
            conn = get_db()
            try:
                rows = conn.execute("SELECT * FROM users ORDER BY created_at, username").fetchall()
                self.json({"users": [public_user(r) for r in rows]})
            finally:
                conn.close()
            return

        if self._dispatch_module("GET", path, q):
            return

        # paginas de modulos: /modules/<id>/ y /modules/<id>/<archivo>
        m = re.match(r"^/modules/([a-z0-9_-]+)/?([A-Za-z0-9_.\-]*)$", path)
        if m:
            self._serve_module_page(m.group(1), m.group(2) or "index.html")
            return
        # estaticos del nucleo
        if path == "/sw.js":
            return self._serve_core_static("sw.js")
        if path in ("/", "/index.html"):
            return self._serve_core_static("index.html")
        m = re.match(r"^/app/([A-Za-z0-9_.\-]+)$", path)
        if m and os.path.splitext(m.group(1))[1] in STATIC_EXTS:
            return self._serve_core_static(m.group(1))
        self.json({"error": "no encontrado"}, 404)

    # ---------- POST ----------
    def _do_POST(self):
        parsed = urlparse(self.path)
        path, q = parsed.path, parse_qs(parsed.query)

        if path == "/api/setup":
            data = self.body()
            if data is None:
                return self.json({"error": "datos invalidos"}, 400)
            name = clean_str(data.get("name"), 80)
            username = clean_str(data.get("username"), 30).lower()
            password = str(data.get("password") or "")
            if not name or not USERNAME_RE.match(username) or len(password) < 8:
                return self.json({"error": "datos invalidos: nombre, usuario (min. 3) y clave (min. 8)"}, 400)
            conn = get_db()
            try:
                conn.execute("BEGIN IMMEDIATE")  # atomico: dos setups simultaneos no crean dos admins
                if conn.execute("SELECT COUNT(*) c FROM users").fetchone()["c"] > 0:
                    conn.rollback()
                    return self.json({"error": "la cuenta ya esta configurada"}, 409)
                uid = new_id("u_")
                conn.execute("INSERT INTO users (id,name,username,pw,role,active,created_at) VALUES (?,?,?,?,?,1,?)",
                             (uid, name, username, hash_pw(password), "admin", now_iso()))
                company = clean_str(data.get("company"), 80)
                if company:
                    set_setting(conn, "company", company)
                conn.commit()
                token = self._new_session(uid)
                row = conn.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
                self.json({"user": public_user(row)}, 201, self._session_cookie(token, SESSION_DAYS * 86400))
            finally:
                conn.close()
            return
        if path == "/api/login":
            data = self.body()
            if data is None:
                return self.json({"error": "datos invalidos"}, 400)
            username = clean_str(data.get("username"), 30).lower()
            password = str(data.get("password") or "")
            key = (self.client_address[0] if self.client_address else "?") + "|" + username
            if self._login_blocked(key):
                return self.json({"error": "demasiados intentos; espera unos minutos"}, 429)
            conn = get_db()
            try:
                row = conn.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
                if not row or not row["active"] or not check_pw(password, row["pw"]):
                    self._login_fail(key)
                    return self.json({"error": "usuario o clave incorrectos"}, 401)
                token = self._new_session(row["id"])
                self.json({"user": public_user(row)}, 200, self._session_cookie(token, SESSION_DAYS * 86400))
            finally:
                conn.close()
            return
        if path == "/api/logout":
            token = self._cookies().get("session", "")
            if token:
                conn = get_db()
                try:
                    conn.execute("DELETE FROM sessions WHERE token=?", (token,))
                    conn.commit()
                finally:
                    conn.close()
            self.json({"ok": True}, 200, self._session_cookie("", 0))
            return
        if path == "/api/change-password":
            user = self.require_auth()
            if not user:
                return
            data = self.body()
            if data is None:
                return self.json({"error": "datos invalidos"}, 400)
            new_pw = str(data.get("password") or data.get("new_password") or "")
            if len(new_pw) < 8:
                return self.json({"error": "la clave nueva debe tener al menos 8 caracteres"}, 400)
            conn = get_db()
            try:
                row = conn.execute("SELECT * FROM users WHERE id=?", (user["id"],)).fetchone()
                if not row or not check_pw(str(data.get("current") or data.get("current_password") or ""), row["pw"]):
                    return self.json({"error": "clave actual incorrecta"}, 400)
                conn.execute("UPDATE users SET pw=? WHERE id=?", (hash_pw(new_pw), user["id"]))
                token = self._cookies().get("session", "")
                conn.execute("DELETE FROM sessions WHERE user_id=? AND token<>?", (user["id"], token))
                conn.commit()
                self.json({"ok": True})
            finally:
                conn.close()
            return
        if path == "/api/settings":
            if not self.require_auth():
                return
            data = self.body()
            if data is None:
                return self.json({"error": "datos invalidos"}, 400)
            conn = get_db()
            try:
                if "currency" in data:
                    set_setting(conn, "currency", clean_str(data.get("currency"), 8) or "RD$")
                if "company" in data:
                    set_setting(conn, "company", clean_str(data.get("company"), 80))
                conn.commit()
                self.json({"ok": True})
            finally:
                conn.close()
            return
        if path == "/api/users":
            if not self.require_admin():
                return
            data = self.body()
            if data is None:
                return self.json({"error": "datos invalidos"}, 400)
            name = clean_str(data.get("name"), 80)
            username = clean_str(data.get("username"), 30).lower()
            password = str(data.get("password") or "")
            role = data.get("role") if data.get("role") in ("admin", "member") else "member"
            if not name or not USERNAME_RE.match(username) or len(password) < 8:
                return self.json({"error": "datos invalidos"}, 400)
            conn = get_db()
            try:
                if conn.execute("SELECT id FROM users WHERE username=?", (username,)).fetchone():
                    return self.json({"error": "ese usuario ya existe"}, 400)
                uid = new_id("u_")
                conn.execute("INSERT INTO users (id,name,username,pw,role,active,created_at) VALUES (?,?,?,?,?,1,?)",
                             (uid, name, username, hash_pw(password), role, now_iso()))
                conn.commit()
                row = conn.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
                self.json({"user": public_user(row)}, 201)
            finally:
                conn.close()
            return
        m = re.match(r"^/api/users/([A-Za-z0-9_]+)/password$", path)
        if m:
            if not self.require_admin():
                return
            data = self.body()
            if data is None:
                return self.json({"error": "datos invalidos"}, 400)
            pw = str(data.get("password") or "")
            if len(pw) < 8:
                return self.json({"error": "clave minimo 8 caracteres"}, 400)
            conn = get_db()
            try:
                conn.execute("UPDATE users SET pw=? WHERE id=?", (hash_pw(pw), m.group(1)))
                conn.execute("DELETE FROM sessions WHERE user_id=?", (m.group(1),))
                conn.commit()
                self.json({"ok": True})
            finally:
                conn.close()
            return
        m = re.match(r"^/api/modules/([a-z0-9_-]+)/toggle$", path)
        if m:
            if not self.require_admin():
                return
            mid = m.group(1)
            if mid not in REGISTRY:
                return self.json({"error": "modulo no encontrado"}, 404)
            data = self.body()
            if data is None or "enabled" not in data:
                return self.json({"error": "datos invalidos"}, 400)
            conn = get_db()
            try:
                conn.execute("UPDATE installed_modules SET enabled=?, updated_at=? WHERE id=?",
                             (1 if data["enabled"] else 0, now_iso(), mid))
                conn.commit()
                row = REGISTRY[mid]
                self.json({"module": module_public(row, conn)})
            finally:
                conn.close()
            return

        if path == "/api/company-logo":
            if not self.require_admin():
                return
            data = self.body(3 * 1024 * 1024)
            if data is None:
                return self.json({"error": "datos invalidos"}, 400)
            import base64 as _b64
            m = re.match(r"^data:image/jpeg;base64,(.*)$", str(data.get("data") or ""), re.S)
            if not m:
                return self.json({"error": "el logo debe ser una imagen JPEG (el navegador la convierte al elegirla)"}, 400)
            try:
                raw = _b64.b64decode(m.group(1), validate=True)
            except Exception:
                return self.json({"error": "logo invalido"}, 400)
            if not raw or len(raw) > 2 * 1024 * 1024 or raw[:3] != b"\xff\xd8\xff":
                return self.json({"error": "el logo debe ser un JPEG de menos de 2 MB"}, 400)
            updir = os.path.join(BASE, "uploads")
            os.makedirs(updir, exist_ok=True)
            tmp = os.path.join(updir, "company-logo.tmp.jpg")
            with open(tmp, "wb") as fh:
                fh.write(raw)
            os.replace(tmp, os.path.join(updir, "company-logo.jpg"))
            conn = get_db()
            try:
                set_setting(conn, "company_logo", "company-logo.jpg")
                conn.commit()
            finally:
                conn.close()
            self.json({"ok": True, "logo_url": "/api/company-logo"})
            return

        if self._dispatch_module("POST", path, q):
            return
        self.json({"error": "no encontrado"}, 404)

    # ---------- PATCH ----------
    def _do_PATCH(self):
        parsed = urlparse(self.path)
        path, q = parsed.path, parse_qs(parsed.query)
        m = re.match(r"^/api/users/([A-Za-z0-9_]+)$", path)
        if m:
            admin = self.require_admin()
            if not admin:
                return
            data = self.body()
            if data is None:
                return self.json({"error": "datos invalidos"}, 400)
            conn = get_db()
            try:
                row = conn.execute("SELECT * FROM users WHERE id=?", (m.group(1),)).fetchone()
                if not row:
                    return self.json({"error": "usuario no encontrado"}, 404)
                role = data.get("role", row["role"]) if data.get("role") in ("admin", "member") else row["role"]
                active = int(bool(data.get("active", row["active"])))
                if row["id"] == admin["id"] and not active:
                    return self.json({"error": "no puedes desactivar tu propia cuenta"}, 400)
                conn.execute("UPDATE users SET name=?, role=?, active=? WHERE id=?",
                             (clean_str(data.get("name", row["name"]), 80), role, active, row["id"]))
                if not active:
                    conn.execute("DELETE FROM sessions WHERE user_id=?", (row["id"],))
                conn.commit()
                r2 = conn.execute("SELECT * FROM users WHERE id=?", (row["id"],)).fetchone()
                self.json({"user": public_user(r2)})
            finally:
                conn.close()
            return
        if self._dispatch_module("PATCH", path, q):
            return
        self.json({"error": "no encontrado"}, 404)

    # ---------- DELETE ----------
    def _do_DELETE(self):
        parsed = urlparse(self.path)
        path, q = parsed.path, parse_qs(parsed.query)
        if path == "/api/company-logo":
            if not self.require_admin():
                return
            try:
                os.unlink(os.path.join(BASE, "uploads", "company-logo.jpg"))
            except OSError:
                pass
            conn = get_db()
            try:
                set_setting(conn, "company_logo", "")
                conn.commit()
            finally:
                conn.close()
            self.json({"ok": True})
            return
        if self._dispatch_module("DELETE", path, q):
            return
        self.json({"error": "no encontrado"}, 404)


if __name__ == "__main__":
    _conn = get_db()
    try:
        discover_modules(_conn)
    finally:
        _conn.close()
    srv = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    print("ERP (nucleo) escuchando en puerto %d - modulos: %s" % (PORT, ", ".join(sorted(REGISTRY)) or "(ninguno)"), flush=True)
    srv.serve_forever()
