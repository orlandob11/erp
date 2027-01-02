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
import gzip
import hashlib
import hmac
import importlib.util
import json
import os
import re
import secrets
import sqlite3
import stat
import threading
import time
import traceback
import warnings
from datetime import date as _date, datetime as _datetime, timezone as _timezone
from decimal import Decimal, InvalidOperation, localcontext, ROUND_HALF_UP
from fractions import Fraction
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from urllib.parse import urlparse, parse_qs
from PIL import Image as _PILImage, UnidentifiedImageError as _PILUnidentifiedImageError

PORT = int(os.environ.get("PORT", "80"))
BASE = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE, "erp.db")
APP_PREFIX = "/erp"  # el ERP vive bajo /erp/; la raiz (/) es la landing del SaaS
LANDING_DIR = os.path.join(BASE, "landing")
MODULES_DIR = os.path.join(BASE, "modules")
SESSION_DAYS = 30
PBKDF2_ITER = 600_000  # OWASP para PBKDF2-HMAC-SHA256; hashes viejos se rehashean al login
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

_GZIP_CACHE = {}


def _gzip_cached(fpath, mtime_ns, raw):
    key = (fpath, mtime_ns)
    hit = _GZIP_CACHE.get(key)
    if hit is None:
        hit = gzip.compress(raw, 6)
        if len(_GZIP_CACHE) > 64:
            _GZIP_CACHE.clear()
        _GZIP_CACHE[key] = hit
    return hit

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
    # Base central: empresas y cuentas (lo de cada empresa vive en su propia DB)
    conn.execute("""CREATE TABLE IF NOT EXISTS companies (
        id TEXT PRIMARY KEY, name TEXT NOT NULL DEFAULT '', slug TEXT NOT NULL UNIQUE DEFAULT '',
        active INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS users (
        id TEXT PRIMARY KEY, name TEXT NOT NULL, username TEXT NOT NULL UNIQUE,
        pw TEXT NOT NULL, role TEXT NOT NULL DEFAULT 'member',
        active INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL,
        company_id TEXT NOT NULL DEFAULT '', is_super INTEGER NOT NULL DEFAULT 0)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS sessions (
        token TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id),
        company_id TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL, expires_at REAL NOT NULL)""")
    _scols = {r["name"] for r in conn.execute("PRAGMA table_info(sessions)")}
    if "company_id" not in _scols:
        conn.execute("ALTER TABLE sessions ADD COLUMN company_id TEXT NOT NULL DEFAULT ''")
    conn.execute("""CREATE TABLE IF NOT EXISTS memberships (
        id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        company_id TEXT NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
        role TEXT NOT NULL DEFAULT 'member', active INTEGER NOT NULL DEFAULT 1,
        created_at TEXT NOT NULL, UNIQUE(user_id, company_id))""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_memberships_user ON memberships(user_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_memberships_company ON memberships(company_id)")
    # Migracion de bases viejas (una sola empresa): columnas nuevas si faltan
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(users)")}
    if "company_id" not in cols:
        conn.execute("ALTER TABLE users ADD COLUMN company_id TEXT NOT NULL DEFAULT ''")
    if "is_super" not in cols:
        conn.execute("ALTER TABLE users ADD COLUMN is_super INTEGER NOT NULL DEFAULT 0")
    # Backfill Fase 2: membresia desde la empresa/rol actuales de cada usuario (idempotente)
    for _u in conn.execute("SELECT id, company_id, role, created_at FROM users WHERE company_id<>''").fetchall():
        conn.execute("INSERT OR IGNORE INTO memberships (id,user_id,company_id,role,active,created_at) VALUES (?,?,?,?,1,?)",
                     (new_id("mb_"), _u["id"], _u["company_id"], _u["role"] or "member", _u["created_at"] or now_iso()))
    # Plataforma SaaS (panel /super/): planes, suscripciones y eventos de la landing
    conn.execute("""CREATE TABLE IF NOT EXISTS plans (
        id TEXT PRIMARY KEY, name TEXT NOT NULL, slug TEXT NOT NULL UNIQUE,
        price_cents INTEGER NOT NULL DEFAULT 0, currency TEXT NOT NULL DEFAULT 'RD$',
        max_users INTEGER NOT NULL DEFAULT 0, description TEXT NOT NULL DEFAULT '',
        active INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS subscriptions (
        id TEXT PRIMARY KEY, company_id TEXT NOT NULL REFERENCES companies(id),
        plan_id TEXT NOT NULL REFERENCES plans(id), status TEXT NOT NULL DEFAULT 'trial',
        trial_end TEXT NOT NULL DEFAULT '', period_end TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS events (
        id TEXT PRIMARY KEY, kind TEXT NOT NULL, path TEXT NOT NULL DEFAULT '',
        referrer TEXT NOT NULL DEFAULT '', ip TEXT NOT NULL DEFAULT '',
        company_id TEXT NOT NULL DEFAULT '', user_id TEXT NOT NULL DEFAULT '',
        meta TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL)""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_events_created ON events(created_at)")
    conn.execute("""CREATE TABLE IF NOT EXISTS audit_events (
        id TEXT PRIMARY KEY, company_id TEXT NOT NULL DEFAULT '', user_id TEXT NOT NULL DEFAULT '',
        actor TEXT NOT NULL DEFAULT '', action TEXT NOT NULL, resource TEXT NOT NULL DEFAULT '',
        detail TEXT NOT NULL DEFAULT '{}', ip TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL)""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_audit_company_created ON audit_events(company_id, created_at)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_audit_created ON audit_events(created_at)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_events_created ON events(created_at)")
    conn.execute("""CREATE TABLE IF NOT EXISTS login_attempts (
        key TEXT NOT NULL, ts REAL NOT NULL)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS user_prefs (
        user_id TEXT NOT NULL, company_id TEXT NOT NULL DEFAULT '', key TEXT NOT NULL,
        value TEXT NOT NULL DEFAULT '', updated_at TEXT NOT NULL,
        PRIMARY KEY(user_id, company_id, key))""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_login_attempts_key_ts ON login_attempts(key, ts)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_subs_company ON subscriptions(company_id)")
    _ts = now_iso()
    for pid, pname, pslug, price, maxu, desc in [
        ("pl_basico", "Básico", "basico", 0, 3, "Para empezar: hasta 3 usuarios."),
        ("pl_pro", "Pro", "pro", 200000, 25, "Para negocios en crecimiento: hasta 25 usuarios."),
        ("pl_empresa", "Empresa", "empresa", 500000, 0, "Sin limite de usuarios y soporte prioritario."),
    ]:
        conn.execute("INSERT OR IGNORE INTO plans (id,name,slug,price_cents,currency,max_users,description,active,created_at) VALUES (?,?,?,?,'RD$',?,?,1,?)",
                     (pid, pname, pslug, price, maxu, desc, _ts))
    # Solo la empresa legado migrada (slug default) sin suscripcion: plan Empresa activo, sin vencimiento.
    # Las demas nacen siempre con suscripcion (setup / create_company); sin ella quedan bloqueadas.
    for crow in conn.execute("SELECT id FROM companies WHERE slug='default'").fetchall():
        if not conn.execute("SELECT 1 FROM subscriptions WHERE company_id=? LIMIT 1", (crow["id"],)).fetchone():
            conn.execute("INSERT INTO subscriptions (id,company_id,plan_id,status,trial_end,period_end,created_at,updated_at) VALUES (?,?,?,'active','','',?,?)",
                         (new_id("sb_"), crow["id"], "pl_empresa", _ts, _ts))
    conn.commit()
    return conn


TENANTS_DIR = os.path.join(BASE, "tenants")
_LOCAL = threading.local()
_TENANT_LOCK = threading.Lock()
_TENANT_READY = set()


def _create_tenant_schema(conn):
    """Esquema propio de cada empresa: ajustes, modulos instalados e IA."""
    conn.execute("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    conn.execute("""CREATE TABLE IF NOT EXISTS installed_modules (
        id TEXT PRIMARY KEY, version TEXT NOT NULL DEFAULT '',
        enabled INTEGER NOT NULL DEFAULT 1,
        discovered_at TEXT NOT NULL, updated_at TEXT NOT NULL)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS ai_pending (
        token TEXT PRIMARY KEY, user_id TEXT NOT NULL, tool TEXT NOT NULL,
        args_json TEXT NOT NULL DEFAULT '{}', expires_at REAL NOT NULL)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS ai_chats (
        user_id TEXT PRIMARY KEY, messages_json TEXT NOT NULL DEFAULT '[]', updated_at TEXT NOT NULL)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS audit_outbox (
        id TEXT PRIMARY KEY, company_id TEXT NOT NULL DEFAULT '', user_id TEXT NOT NULL DEFAULT '',
        actor TEXT NOT NULL DEFAULT '', action TEXT NOT NULL, resource TEXT NOT NULL DEFAULT '',
        detail TEXT NOT NULL DEFAULT '{}', ip TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL,
        attempts INTEGER NOT NULL DEFAULT 0, last_error TEXT NOT NULL DEFAULT '')""")
    conn.execute("""CREATE TABLE IF NOT EXISTS ai_conversations (
        id TEXT PRIMARY KEY, user_id TEXT NOT NULL,
        title TEXT NOT NULL DEFAULT '', messages_json TEXT NOT NULL DEFAULT '[]',
        created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""")
    for k, v in SETTING_DEFS.items():
        conn.execute("INSERT OR IGNORE INTO settings(key, value) VALUES(?,?)", (k, v))
    conn.commit()


def tenant_path(cid):
    return os.path.join(TENANTS_DIR, cid + ".db")


TENANT_SCHEMA_VERSION = 1


def _schema_version(conn, scope):
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_versions'").fetchone():
        return 0
    row = conn.execute("SELECT MAX(version) v FROM schema_versions WHERE scope=?", (scope,)).fetchone()
    return (row["v"] or 0) if row else 0


def _record_schema_version(conn, scope, version):
    conn.execute("INSERT OR IGNORE INTO schema_versions (scope, version, applied_at) VALUES (?,?,?)",
                 (scope, version, now_iso()))


def _init_tenant(conn, cid):
    """Inicializa la BD del tenant SOLO si todo el esquema queda aplicado.

    Versiones en schema_versions (scope 'core' y por modulo): cada paso se
    registra al terminar. Si algo falla, la excepcion sale (el tenant NO se
    marca listo y el siguiente intento reintenta los pasos faltantes)."""
    conn.execute("""CREATE TABLE IF NOT EXISTS schema_versions (
        scope TEXT NOT NULL, version INTEGER NOT NULL, applied_at TEXT NOT NULL,
        PRIMARY KEY(scope, version))""")
    conn.commit()
    if _schema_version(conn, "core") < 1:
        _create_tenant_schema(conn)
        _record_schema_version(conn, "core", 1)
        conn.commit()
    if _schema_version(conn, "core") < 2:
        # v2: audit_outbox (CREATE IF NOT EXISTS en _create_tenant_schema).
        _create_tenant_schema(conn)
        _record_schema_version(conn, "core", 2)
        conn.commit()
    if _schema_version(conn, "core") < 3:
        # v3: fundacion organizacional (branches/warehouses/locations/accesos).
        # Paso controlado por el nucleo: BEGIN explicito (el DDL de SQLite en
        # modo legacy de sqlite3 no abre transaccion solo) para que un fallo
        # revierta el paso completo; sin commit() internos en la migracion.
        conn.execute("BEGIN")
        try:
            _migrate_core_v3(conn)
        except Exception as e:
            conn.rollback()
            print("ERP: migracion core v3 fallo en tenant %s: %s" % (cid, e), flush=True)
            raise RuntimeError("tenant %s no listo: migracion core v3 fallo: %s" % (cid, e)) from e
        _record_schema_version(conn, "core", 3)
        conn.commit()
    if _schema_version(conn, "core") < 4:
        # v4: contactos compartidos + perfil fiscal unico (Etapa 3), con la
        # misma disciplina transaccional del paso v3.
        conn.execute("BEGIN")
        try:
            _migrate_core_v4(conn)
        except Exception as e:
            conn.rollback()
            print("ERP: migracion core v4 fallo en tenant %s: %s" % (cid, e), flush=True)
            raise RuntimeError("tenant %s no listo: migracion core v4 fallo: %s" % (cid, e)) from e
        _record_schema_version(conn, "core", 4)
        conn.commit()
    if _schema_version(conn, "core") < 5:
        conn.execute("BEGIN")
        try:
            _migrate_core_v5(conn)
        except Exception as e:
            conn.rollback()
            print("ERP: migracion core v5 fallo en tenant %s: %s" % (cid, e), flush=True)
            raise RuntimeError("tenant %s no listo: migracion core v5 fallo: %s" % (cid, e)) from e
        _record_schema_version(conn, "core", 5)
        conn.commit()
    if _schema_version(conn, "core") < 6:
        conn.execute("BEGIN")
        try:
            _migrate_core_v6(conn)
        except Exception as e:
            conn.rollback()
            print("ERP: migracion core v6 fallo en tenant %s: %s" % (cid, e), flush=True)
            raise RuntimeError("tenant %s no listo: migracion core v6 fallo: %s" % (cid, e)) from e
        _record_schema_version(conn, "core", 6)
        conn.commit()
    if _schema_version(conn, "core") < 7:
        # v7: imagenes de producto (principal + galeria), con archivo por tenant
        # en uploads/<company_id>/products/ y metadatos/orden en la BD del tenant.
        conn.execute("BEGIN")
        try:
            _migrate_core_v7(conn)
        except Exception as e:
            conn.rollback()
            print("ERP: migracion core v7 fallo en tenant %s: %s" % (cid, e), flush=True)
            raise RuntimeError("tenant %s no listo: migracion core v7 fallo: %s" % (cid, e)) from e
        _record_schema_version(conn, "core", 7)
        conn.commit()
    if _schema_version(conn, "core") < 8:
        # v8: inventario centralizado por almacen (Etapa 5): movimientos
        # inmutables (fuente de verdad), saldos como proyeccion transaccional,
        # reservas, transferencias atomicas y conteos con lineas.
        conn.execute("BEGIN")
        try:
            _migrate_core_v8(conn)
        except Exception as e:
            conn.rollback()
            print("ERP: migracion core v8 fallo en tenant %s: %s" % (cid, e), flush=True)
            raise RuntimeError("tenant %s no listo: migracion core v8 fallo: %s" % (cid, e)) from e
        _record_schema_version(conn, "core", 8)
        conn.commit()
    if _schema_version(conn, "core") < 9:
        # v9: inventario por ubicacion real, integridad temporal de conteos,
        # transferencias con cabecera+lineas (borrador/confirmada/cancelada) y
        # politica configurable de inventario negativo (settings del tenant).
        conn.execute("BEGIN")
        try:
            _migrate_core_v9(conn)
        except Exception as e:
            conn.rollback()
            print("ERP: migracion core v9 fallo en tenant %s: %s" % (cid, e), flush=True)
            raise RuntimeError("tenant %s no listo: migracion core v9 fallo: %s" % (cid, e)) from e
        _record_schema_version(conn, "core", 9)
        conn.commit()
    if _schema_version(conn, "core") < 10:
        # v10: Ventas y facturacion (Etapa 6): cotizaciones, pedidos, facturas,
        # notas de credito, devoluciones, cobros/asignaciones, despachos y
        # secuencias fiscales; capa minima de integracion financiera
        # (payment_methods/financial_transactions) sin duplicar entidades.
        conn.execute("BEGIN")
        try:
            _migrate_core_v10(conn)
        except Exception as e:
            conn.rollback()
            print("ERP: migracion core v10 fallo en tenant %s: %s" % (cid, e), flush=True)
            raise RuntimeError("tenant %s no listo: migracion core v10 fallo: %s" % (cid, e)) from e
        _record_schema_version(conn, "core", 10)
        conn.commit()
    if _schema_version(conn, "core") < 11:
        # v11: separacion de dominios Ventas/Facturacion/Finanzas: estados
        # documental/fiscal/financiero independientes, snapshot historico de
        # representacion, facturacion desde entrega, descuento global
        # autorizado, cuentas financieras y permisos granulares aditivos.
        conn.execute("BEGIN")
        try:
            _migrate_core_v11(conn)
        except Exception as e:
            conn.rollback()
            print("ERP: migracion core v11 fallo en tenant %s: %s" % (cid, e), flush=True)
            raise RuntimeError("tenant %s no listo: migracion core v11 fallo: %s" % (cid, e)) from e
        _record_schema_version(conn, "core", 11)
        conn.commit()
    _ts = now_iso()
    for m in REGISTRY.values():
        conn.execute("""INSERT INTO installed_modules (id, version, enabled, discovered_at, updated_at)
            VALUES (?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET version=excluded.version, updated_at=excluded.updated_at""",
                     (m["id"], m.get("version", ""), 1, _ts, _ts))
    conn.commit()
    for m in REGISTRY.values():
        steps = {}
        if callable(m.get("init_db")):
            steps[1] = m["init_db"]
        for v, fn in (m.get("migrations") or {}).items():
            steps[int(v)] = fn
        if not steps:
            continue
        cur = _schema_version(conn, m["id"])
        for v in sorted(steps):
            if v <= cur:
                continue
            try:
                steps[v](conn)
            except Exception as e:
                conn.rollback()
                print("ERP: esquema del modulo %s fallo en tenant %s (v%d): %s" % (m["id"], cid, v, e), flush=True)
                raise RuntimeError("tenant %s no listo: el modulo '%s' fallo al inicializar (v%d): %s" % (cid, m["id"], v, e)) from e
            _record_schema_version(conn, m["id"], v)
            conn.commit()
            cur = v
    # Recuperacion de archivos huerfanos de imagenes de producto al inicializar
    # el tenant (p. ej. tras un reinicio): solo borra archivos no referenciados
    # en product_images dentro de uploads/<cid>/products/ y nunca cruza tenants.
    try:
        if _cat_products_dir(cid) and os.path.isdir(_cat_products_dir(cid)):
            _cat_cleanup_orphan_images(conn, cid)
    except Exception as e:
        print("ERP: limpieza de imagenes huerfanas fallo en tenant %s: %s" % (cid, e), flush=True)
    # Entrega de auditoria pendiente (outbox): reintenta lo que no llego a la
    # central; si la central sigue fallando queda registrado, nunca perdido.
    try:
        _flush_audit_outbox(conn, cid)
    except Exception as e:
        print("ERP: flush de audit_outbox fallo en tenant %s: %s" % (cid, e), flush=True)


def tenant_db(cid=None):
    cid = cid or getattr(_LOCAL, "company_id", None)
    if not cid or not re.match(r"^[A-Za-z0-9_-]+$", str(cid)):
        raise RuntimeError("sin empresa en contexto")
    os.makedirs(TENANTS_DIR, exist_ok=True)
    path = tenant_path(cid)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=5000")
    if path not in _TENANT_READY:
        try:
            with _TENANT_LOCK:
                if path not in _TENANT_READY:
                    _init_tenant(conn, cid)
                    _TENANT_READY.add(path)
        except Exception:
            conn.close()
            raise
    return conn


def create_company(core_conn, name, slug_hint="", plan_id="", trial_days=14):
    import unicodedata
    base_slug = re.sub(r"[^a-z0-9]+", "-", unicodedata.normalize("NFKD", name or "empresa").encode("ascii", "ignore").decode().lower()).strip("-") or "empresa"
    slug = (slug_hint or base_slug)[:40]
    cid = new_id("co_")
    n = 0
    while core_conn.execute("SELECT id FROM companies WHERE slug=?", (slug,)).fetchone():
        n += 1
        slug = ("%s-%d" % (base_slug, n))[:40]
    ts = now_iso()
    core_conn.execute("INSERT INTO companies (id, name, slug, active, created_at) VALUES (?,?,?,?,?)", (cid, clean_str(name, 80), slug, 1, ts))
    core_conn.commit()
    tenant_db(cid).close()
    plan = None
    if plan_id:
        plan = core_conn.execute("SELECT * FROM plans WHERE id=? AND active=1", (plan_id,)).fetchone()
    if not plan:
        plan = core_conn.execute("SELECT * FROM plans WHERE slug='pro'").fetchone() or core_conn.execute("SELECT * FROM plans WHERE active=1 ORDER BY price_cents LIMIT 1").fetchone()
    if plan:
        _create_subscription(core_conn, cid, plan["id"], "trial", trial_days=int(trial_days or 0))
    _record_event(core_conn, "company_created", meta=clean_str(name, 80), company_id=cid)
    core_conn.commit()
    return cid


def _iso_plus_days(days):
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(time.time() + int(days) * 86400))


def _iso_add_days(iso, days):
    import calendar as _cal
    try:
        t = time.strptime(iso, "%Y-%m-%dT%H:%M:%S")
    except Exception:
        return _iso_plus_days(days)
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(_cal.timegm(t) + int(days) * 86400))


def _record_event(conn, kind, path="", referrer="", ip="", company_id="", user_id="", meta=""):
    conn.execute("INSERT INTO events (id,kind,path,referrer,ip,company_id,user_id,meta,created_at) VALUES (?,?,?,?,?,?,?,?,?)",
                 (new_id("ev_"), kind, clean_str(path, 120), clean_str(referrer, 300), clean_str(ip, 45),
                  clean_str(company_id, 40), clean_str(user_id, 40), clean_str(meta, 200), now_iso()))


def _audit(conn, user, action, resource="", detail=None, ip="", company_id=None):
    """Registra un evento de auditoria en la central (sin datos sensibles)."""
    u = user or {}
    conn.execute("INSERT INTO audit_events (id,company_id,user_id,actor,action,resource,detail,ip,created_at) VALUES (?,?,?,?,?,?,?,?,?)",
                 (new_id("au_"), company_id if company_id is not None else (u.get("company_id") or ""),
                  u.get("id") or "", u.get("username") or "", action, clean_str(resource, 120),
                  json.dumps(detail or {}, ensure_ascii=False)[:500], clean_str(ip, 45), now_iso()))


def _audit_enqueue(conn, user, action, resource="", detail=None, company_id=None, ip=""):
    """Persiste el evento en el outbox del TENANT (txn propia, commit inmediato)
    y devuelve su id. Es el punto durable del patron outbox: a partir de aqui
    el evento no se pierde aunque la entrega a la central falle."""
    u = user or {}
    oid = new_id("au_ob_")
    conn.execute("INSERT INTO audit_outbox (id,company_id,user_id,actor,action,resource,detail,ip,created_at) "
                 "VALUES (?,?,?,?,?,?,?,?,?)",
                 (oid, company_id if company_id is not None else (u.get("company_id") or ""),
                  u.get("id") or "", u.get("username") or "", clean_str(action, 200),
                  clean_str(resource, 120), json.dumps(detail or {}, ensure_ascii=False)[:500],
                  clean_str(ip, 45), now_iso()))
    conn.commit()
    return oid


def _flush_audit_outbox(conn, company_id=None, limit=100):
    """Entrega filas pendientes del outbox a audit_events en la central.
    Idempotente: el id del outbox es la PK del evento central, asi que una
    reentrega tras un fallo parcial no duplica (conflicto = ya entregado).
    Si la central falla, las filas quedan con attempts/last_error para el
    siguiente intento y se deja log ruidoso; nunca se descartan en silencio.
    Devuelve cuantas filas se entregaron en esta pasada."""
    q = "SELECT * FROM audit_outbox"
    params = []
    if company_id:
        q += " WHERE company_id=?"
        params.append(company_id)
    q += " ORDER BY created_at, id LIMIT ?"
    params.append(limit)
    rows = conn.execute(q, params).fetchall()
    if not rows:
        return 0
    ids = [r["id"] for r in rows]
    central = sqlite3.connect(DB_PATH, timeout=2)
    central.row_factory = sqlite3.Row
    try:
        central.execute("PRAGMA busy_timeout=2000")
        for r in rows:
            try:
                central.execute("INSERT INTO audit_events (id,company_id,user_id,actor,action,resource,detail,ip,created_at) "
                                "VALUES (?,?,?,?,?,?,?,?,?)",
                                (r["id"], r["company_id"], r["user_id"], r["actor"], r["action"],
                                 r["resource"], r["detail"], r["ip"], r["created_at"]))
            except sqlite3.IntegrityError:
                pass  # ya entregado en un intento anterior: se limpia igual
        central.commit()
    except Exception as e:
        try:
            central.rollback()
        except Exception:
            pass
        central.close()
        for oid in ids:
            try:
                conn.execute("UPDATE audit_outbox SET attempts=attempts+1, last_error=? WHERE id=?",
                             (clean_str(str(e), 300), oid))
            except Exception:
                pass
        conn.commit()
        print("ERP: entrega de auditoria a la central PENDIENTE (%d evento(s), tenant=%s): %s"
              % (len(ids), company_id or "", e), flush=True)
        return 0
    central.close()
    conn.executemany("DELETE FROM audit_outbox WHERE id=?", [(i,) for i in ids])
    conn.commit()
    return len(ids)


def _retention_days(env_name, default, minimum):
    """Dias de retencion desde entorno, con guarda anti-accidente: un valor
    invalido o por debajo del minimo se ignora (queda el defecto) y se avisa
    en el log; jamas se borra todo por un cero accidental."""
    raw = (os.environ.get(env_name) or "").strip()
    if not raw:
        return default
    try:
        v = int(raw)
    except ValueError:
        print("ERP: %s=%r invalido; retencion usa el defecto (%dd)" % (env_name, raw, default), flush=True)
        return default
    if v < minimum:
        print("ERP: %s=%d bajo el minimo (%d); retencion usa el defecto (%dd)" % (env_name, v, minimum, default), flush=True)
        return default
    return v


def _apply_retention(conn):
    """Politica de retencion de la central (Etapa 1 PR D5): events 90 dias,
    audit_events 365 dias (ambos configurables por entorno). Borrado por
    lotes de 1000 con commit por lote; idempotente y reanudable. Solo toca
    events/audit_events: el audit_outbox de los tenants jamas se purga aqui
    (pertenece a las BDs tenant y guarda eventos por entregar)."""
    plan = (("events", _retention_days("ERP_EVENTS_RETENTION_DAYS", 90, 1)),
            ("audit_events", _retention_days("ERP_AUDIT_RETENTION_DAYS", 365, 30)))
    results = {}
    for table, days in plan:
        cutoff = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(time.time() - days * 86400))
        total = 0
        while True:
            cur = conn.execute("DELETE FROM %s WHERE rowid IN "
                               "(SELECT rowid FROM %s WHERE created_at >= '2000-01-01' AND created_at < ? LIMIT 1000)"
                               % (table, table), (cutoff,))
            conn.commit()
            total += cur.rowcount or 0
            if (cur.rowcount or 0) < 1000:
                break
        results[table] = total
        if total:
            print("ERP: retencion %s: %d fila(s) eliminadas (anteriores a %s)" % (table, total, cutoff), flush=True)
    return results


def _migrate_core_v3(conn):
    """Core v2 -> v3 (Etapa 2): estructura organizacional del tenant.

    Crea branches/warehouses/warehouse_locations y las tablas de acceso por
    usuario, con indices para FKs/codigos/autorizacion, y siembra de forma
    idempotente la sucursal y el almacen predeterminados. Sin commit()
    internos: la transaccion la cierra _init_tenant al registrar la version.
    Reintentable: todo es CREATE/INSERT OR IGNORE, sin reconstruir tablas."""
    ts = now_iso()
    conn.execute("""CREATE TABLE IF NOT EXISTS branches (
        id TEXT PRIMARY KEY, name TEXT NOT NULL DEFAULT '', code TEXT NOT NULL DEFAULT '',
        active INTEGER NOT NULL DEFAULT 1, is_default INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL, updated_at TEXT NOT NULL, UNIQUE(code))""")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_branches_one_default ON branches(is_default) WHERE is_default=1")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_branches_active ON branches(active)")
    conn.execute("""CREATE TABLE IF NOT EXISTS warehouses (
        id TEXT PRIMARY KEY, branch_id TEXT NOT NULL REFERENCES branches(id) ON DELETE RESTRICT,
        name TEXT NOT NULL DEFAULT '', code TEXT NOT NULL DEFAULT '',
        active INTEGER NOT NULL DEFAULT 1, is_default INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL, updated_at TEXT NOT NULL, UNIQUE(branch_id, code))""")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_warehouses_one_default ON warehouses(branch_id) WHERE is_default=1")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_warehouses_branch ON warehouses(branch_id)")
    conn.execute("""CREATE TABLE IF NOT EXISTS warehouse_locations (
        id TEXT PRIMARY KEY, warehouse_id TEXT NOT NULL REFERENCES warehouses(id) ON DELETE RESTRICT,
        name TEXT NOT NULL DEFAULT '', code TEXT NOT NULL DEFAULT '',
        active INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
        UNIQUE(warehouse_id, code))""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_locations_warehouse ON warehouse_locations(warehouse_id)")
    conn.execute("""CREATE TABLE IF NOT EXISTS user_branch_access (
        user_id TEXT NOT NULL, branch_id TEXT NOT NULL REFERENCES branches(id) ON DELETE CASCADE,
        created_at TEXT NOT NULL, created_by TEXT NOT NULL DEFAULT '',
        PRIMARY KEY(user_id, branch_id))""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_uba_branch ON user_branch_access(branch_id)")
    conn.execute("""CREATE TABLE IF NOT EXISTS user_warehouse_access (
        user_id TEXT NOT NULL, warehouse_id TEXT NOT NULL REFERENCES warehouses(id) ON DELETE CASCADE,
        created_at TEXT NOT NULL, created_by TEXT NOT NULL DEFAULT '',
        PRIMARY KEY(user_id, warehouse_id))""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_uwa_warehouse ON user_warehouse_access(warehouse_id)")
    conn.execute("INSERT OR IGNORE INTO branches (id,name,code,active,is_default,created_at,updated_at) "
                 "VALUES ('br_default','Casa Matriz','CM',1,1,?,?)", (ts, ts))
    conn.execute("INSERT OR IGNORE INTO warehouses (id,branch_id,name,code,active,is_default,created_at,updated_at) "
                 "VALUES ('wh_default','br_default','Almacén principal','AP',1,1,?,?)", (ts, ts))


def _org_is_bypass(user):
    return bool(user and (user.get("role") == "admin" or user.get("is_super")))


def _org_membership_ok(company_id, user_id):
    """El Core manda: usuario existente y activo con membresia activa en la
    empresa del contexto. Las filas de acceso del tenant por si solas nunca
    conceden nada si esto no se cumple (permisos residuales denegados)."""
    if not company_id or not user_id:
        return False
    conn = get_db()
    try:
        r = conn.execute("SELECT u.active AS ua, m.active AS ma FROM users u "
                         "JOIN memberships m ON m.user_id=u.id AND m.company_id=? WHERE u.id=?",
                         (company_id, user_id)).fetchone()
        return bool(r and r["ua"] == 1 and r["ma"] == 1)
    finally:
        conn.close()


def _org_branch_row(conn, branch_id):
    if not branch_id:
        return None
    return conn.execute("SELECT * FROM branches WHERE id=?", (branch_id,)).fetchone()


def _org_warehouse_row(conn, warehouse_id):
    if not warehouse_id:
        return None
    return conn.execute("SELECT * FROM warehouses WHERE id=?", (warehouse_id,)).fetchone()


def _org_location_row(conn, location_id):
    if not location_id:
        return None
    return conn.execute("SELECT * FROM warehouse_locations WHERE id=?", (location_id,)).fetchone()


def _org_can_branch(conn, user, branch_id):
    """Acceso OPERATIVO a una sucursal: debe existir, estar activa y
    (bypass admin/super o membresia activa + asignacion). Un recurso
    inactivo no es usable operativamente ni por administradores (estos
    pueden verlo/gestionarlo por las rutas administrativas)."""
    row = _org_branch_row(conn, branch_id)
    if row is None or not row["active"]:
        return False
    if _org_is_bypass(user):
        return True
    if not _org_membership_ok(user.get("company_id"), user.get("id")):
        return False
    return conn.execute("SELECT 1 FROM user_branch_access WHERE user_id=? AND branch_id=?",
                        (user["id"], branch_id)).fetchone() is not None


def _org_can_warehouse(conn, user, warehouse_id):
    wh = _org_warehouse_row(conn, warehouse_id)
    if wh is None or not wh["active"]:
        return False
    brow = _org_branch_row(conn, wh["branch_id"])
    if brow is None or not brow["active"]:
        return False
    if _org_is_bypass(user):
        return True
    if not _org_membership_ok(user.get("company_id"), user.get("id")):
        return False
    if conn.execute("SELECT 1 FROM user_branch_access WHERE user_id=? AND branch_id=?",
                    (user["id"], wh["branch_id"])).fetchone() is None:
        return False
    return conn.execute("SELECT 1 FROM user_warehouse_access WHERE user_id=? AND warehouse_id=?",
                        (user["id"], warehouse_id)).fetchone() is not None


def _org_can_location(conn, user, location_id):
    loc = _org_location_row(conn, location_id)
    if loc is None or not loc["active"]:
        return False
    return _org_can_warehouse(conn, user, loc["warehouse_id"])


def _org_bool(data, key, current=None):
    """Booleano estricto para campos de organizacion: solo se acepta un
    booleano JSON real (true/false). Texto "false", numeros 0/1 u otros
    tipos -> (False, None) para responder 400, nunca int(bool(x))."""
    if key not in data:
        return True, current
    v = data[key]
    if type(v) is bool:
        return True, int(v)
    return False, None


def _org_prune_access(conn, company_id):
    """Elimina filas de acceso cuyos usuarios ya no tienen membresia activa
    en el Core. Idempotente; devuelve (usuarios_purgados, filas_eliminadas).
    La denegacion en tiempo real no depende de esta limpieza (los helpers
    validan contra el Core en cada chequeo)."""
    central = get_db()
    try:
        valid = {r[0] for r in central.execute(
            "SELECT u.id FROM users u JOIN memberships m ON m.user_id=u.id AND m.company_id=? "
            "WHERE u.active=1 AND m.active=1", (company_id,)).fetchall()}
    finally:
        central.close()
    stale = set()
    for tbl in ("user_branch_access", "user_warehouse_access"):
        stale |= {r[0] for r in conn.execute("SELECT DISTINCT user_id FROM %s" % tbl).fetchall()}
    stale -= valid
    removed = 0
    for uid in stale:
        for tbl in ("user_branch_access", "user_warehouse_access"):
            cur = conn.execute("DELETE FROM %s WHERE user_id=?" % tbl, (uid,))
            removed += cur.rowcount or 0
    if removed:
        conn.commit()
    return len(stale), removed


def _branch_public(r):
    return {"id": r["id"], "name": r["name"], "code": r["code"], "active": bool(r["active"]),
            "is_default": bool(r["is_default"]), "created_at": r["created_at"], "updated_at": r["updated_at"]}


def _warehouse_public(r):
    d = _branch_public(r)
    d["branch_id"] = r["branch_id"]
    return d


def _location_public(r):
    return {"id": r["id"], "warehouse_id": r["warehouse_id"], "name": r["name"], "code": r["code"],
            "active": bool(r["active"]), "created_at": r["created_at"], "updated_at": r["updated_at"]}


def _contact_seed_id(key):
    return "ct_" + hashlib.sha256(key.encode("utf-8")).hexdigest()[:20]


def _migrate_core_v4(conn):
    """Core v3 -> v4 (Etapa 3): contactos compartidos y perfil fiscal unico.

    Crea contacts/contact_roles/contact_addresses/contact_persons/
    contact_tax_profiles y company_fiscal_profile (una fila). Siembra de
    forma idempotente desde los valores ya existentes (vendedores de Gastos
    y RNC de emisores/compradores del 606) SIN reescribir historicos: las
    tablas de modulos no se tocan. Sin commit() internos (transaccion del
    nucleo en _init_tenant); reintentable (CREATE/INSERT OR IGNORE)."""
    ts = now_iso()
    conn.execute("""CREATE TABLE IF NOT EXISTS contacts (
        id TEXT PRIMARY KEY, name TEXT NOT NULL DEFAULT '', legal_name TEXT NOT NULL DEFAULT '',
        doc_type TEXT NOT NULL DEFAULT '', doc_number TEXT NOT NULL DEFAULT '',
        email TEXT NOT NULL DEFAULT '', phone TEXT NOT NULL DEFAULT '', notes TEXT NOT NULL DEFAULT '',
        active INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_contacts_doc ON contacts(doc_number) WHERE doc_number<>''")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_contacts_name ON contacts(name)")
    conn.execute("""CREATE TABLE IF NOT EXISTS contact_roles (
        contact_id TEXT NOT NULL REFERENCES contacts(id) ON DELETE CASCADE,
        role TEXT NOT NULL CHECK(role IN ('cliente','proveedor','empleado','otro')),
        PRIMARY KEY(contact_id, role))""")
    conn.execute("""CREATE TABLE IF NOT EXISTS contact_addresses (
        id TEXT PRIMARY KEY, contact_id TEXT NOT NULL REFERENCES contacts(id) ON DELETE CASCADE,
        kind TEXT NOT NULL DEFAULT 'fiscal', label TEXT NOT NULL DEFAULT '',
        line1 TEXT NOT NULL DEFAULT '', line2 TEXT NOT NULL DEFAULT '', city TEXT NOT NULL DEFAULT '',
        state TEXT NOT NULL DEFAULT '', postal TEXT NOT NULL DEFAULT '', country TEXT NOT NULL DEFAULT 'DO',
        is_default INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_contact_addresses ON contact_addresses(contact_id)")
    conn.execute("""CREATE TABLE IF NOT EXISTS contact_persons (
        id TEXT PRIMARY KEY, contact_id TEXT NOT NULL REFERENCES contacts(id) ON DELETE CASCADE,
        name TEXT NOT NULL DEFAULT '', job_title TEXT NOT NULL DEFAULT '',
        phone TEXT NOT NULL DEFAULT '', email TEXT NOT NULL DEFAULT '', notes TEXT NOT NULL DEFAULT '',
        active INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_contact_persons ON contact_persons(contact_id)")
    conn.execute("""CREATE TABLE IF NOT EXISTS contact_tax_profiles (
        contact_id TEXT PRIMARY KEY REFERENCES contacts(id) ON DELETE CASCADE,
        taxpayer_type TEXT NOT NULL DEFAULT '', rnc_cedula TEXT NOT NULL DEFAULT '',
        regime TEXT NOT NULL DEFAULT '', withholding_agent INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS company_fiscal_profile (
        id TEXT PRIMARY KEY CHECK(id='default'), legal_name TEXT NOT NULL DEFAULT '',
        trade_name TEXT NOT NULL DEFAULT '', rnc TEXT NOT NULL DEFAULT '', regime TEXT NOT NULL DEFAULT '',
        taxpayer_type TEXT NOT NULL DEFAULT '', email TEXT NOT NULL DEFAULT '', phone TEXT NOT NULL DEFAULT '',
        address TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""")

    def _setting(key, default=""):
        row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return row[0] if row else default

    def _has_table(name):
        return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None

    legal = clean_str(_setting("company", ""), 160) if _has_table("settings") else ""
    own_rnc = re.sub(r"\D", "", _setting("f606_tax_id", "")) if _has_table("settings") else ""
    conn.execute("INSERT OR IGNORE INTO company_fiscal_profile (id,legal_name,trade_name,rnc,regime,taxpayer_type,email,phone,address,created_at,updated_at) "
                 "VALUES ('default',?,'',?,'','','','','',?,?)", (legal, own_rnc, ts, ts))
    # Siembra desde Gastos: cada vendor distinto ya usado -> contacto proveedor.
    if _has_table("exp_expenses"):
        for (vendor,) in conn.execute("SELECT DISTINCT vendor FROM exp_expenses WHERE vendor<>''").fetchall():
            nm = clean_str(vendor, 160)
            if not nm:
                continue
            cid = _contact_seed_id("name:" + nm.lower())
            conn.execute("INSERT OR IGNORE INTO contacts (id,name,active,created_at,updated_at) VALUES (?,?,'1',?,?)".replace("'1'", "1"),
                         (cid, nm, ts, ts))
            conn.execute("INSERT OR IGNORE INTO contact_roles (contact_id, role) VALUES (?, 'proveedor')", (cid,))
    # Siembra desde Impuestos 606: RNC de emisores (proveedores) y compradores
    # (clientes), sin reescribir facturas: solo nacen contactos/perfiles. El
    # RNC de la propia empresa nunca se siembra como contacto externo.
    if _has_table("f606_invoices"):
        def _seed_rnc(raw, role):
            d = re.sub(r"\D", "", raw or "")
            if not d or d == own_rnc:
                return
            cid = _contact_seed_id("rnc:" + d)
            dtype = "rnc" if len(d) == 9 else ("cedula" if len(d) == 11 else "otro")
            conn.execute("INSERT OR IGNORE INTO contacts (id,name,doc_type,doc_number,active,created_at,updated_at) "
                         "VALUES (?,?,?,?,'1',?,?)".replace("'1'", "1"), (cid, d, dtype, d, ts, ts))
            conn.execute("INSERT OR IGNORE INTO contact_roles (contact_id, role) VALUES (?,?)", (cid, role))
            conn.execute("INSERT OR IGNORE INTO contact_tax_profiles (contact_id,rnc_cedula,created_at,updated_at) "
                         "VALUES (?,?,?,?)", (cid, d, ts, ts))

        for (v,) in conn.execute("SELECT DISTINCT rnc_emisor FROM f606_invoices WHERE rnc_emisor<>''").fetchall():
            _seed_rnc(v, "proveedor")
        for (v,) in conn.execute("SELECT DISTINCT rnc_comprador FROM f606_invoices WHERE rnc_comprador<>''").fetchall():
            _seed_rnc(v, "cliente")


def _contact_public(r):
    return {"id": r["id"], "name": r["name"], "legal_name": r["legal_name"],
            "type": (r["type"] if "type" in r.keys() else ("person" if r["doc_type"] == "cedula" else "company")),
            "doc_type": r["doc_type"],
            "doc_number": r["doc_number"], "email": r["email"], "phone": r["phone"], "notes": r["notes"],
            "active": bool(r["active"]), "created_at": r["created_at"], "updated_at": r["updated_at"]}


def _contact_detail(conn, cid):
    row = conn.execute("SELECT * FROM contacts WHERE id=?", (cid,)).fetchone()
    if row is None:
        return None
    out = _contact_public(row)
    out["roles"] = [r[0] for r in conn.execute("SELECT role FROM contact_roles WHERE contact_id=? ORDER BY role", (cid,)).fetchall()]
    out["addresses"] = [{"id": a["id"], "kind": a["kind"], "label": a["label"], "line1": a["line1"],
                         "line2": a["line2"], "city": a["city"], "state": a["state"], "postal": a["postal"],
                         "country": a["country"], "is_default": bool(a["is_default"])}
                        for a in conn.execute("SELECT * FROM contact_addresses WHERE contact_id=? ORDER BY kind, label", (cid,)).fetchall()]
    out["persons"] = [{"id": p["id"], "name": p["name"], "job_title": p["job_title"], "phone": p["phone"],
                       "email": p["email"], "notes": p["notes"], "active": bool(p["active"]),
                       "is_primary": bool(p["is_primary"]) if "is_primary" in p.keys() else False}
                      for p in conn.execute("SELECT * FROM contact_persons WHERE contact_id=? ORDER BY name", (cid,)).fetchall()]
    tp = conn.execute("SELECT * FROM contact_tax_profiles WHERE contact_id=?", (cid,)).fetchone()
    out["tax_profile"] = None if tp is None else {
        "taxpayer_type": tp["taxpayer_type"], "rnc_cedula": tp["rnc_cedula"], "regime": tp["regime"],
        "withholding_agent": bool(tp["withholding_agent"])}
    return out


def _rnc_expected_digit(body8):
    weights = (7, 9, 8, 6, 5, 4, 3, 2)
    r = sum(int(d) * w for w, d in zip(weights, body8)) % 11
    return 2 if r == 0 else (1 if r == 1 else 11 - r)


def _cedula_expected_digit(body10):
    total = 0
    for i, ch in enumerate(body10):
        d = int(ch) * (2 if i % 2 else 1)
        total += d - 9 if d > 9 else d
    return (10 - (total % 10)) % 10


def _valid_doc_number(doc_type, doc_number):
    """Documento dominicano con digito verificador real (no solo longitud):
    RNC 9 digitos (modulo 11, pesos 7..2) y cedula 11 (Luhn). Se aceptan
    separadores -/espacios de formato; cualquier otro caracter no numerico
    en rnc/cedula invalida (sin conversion arbitraria de caracteres).
    Pasaporte: alfanumerico 5..20 sin chequeo dominicano. Otro/sin tipo:
    texto acotado tal cual. Devuelve el documento normalizado o None."""
    raw = str(doc_number or "")
    if doc_type == "rnc":
        d = re.sub(r"[\s\-]", "", raw)
        if len(d) != 9 or not d.isdigit():
            return None
        return d if _rnc_expected_digit(d[:8]) == int(d[8]) else None
    if doc_type == "cedula":
        d = re.sub(r"[\s\-]", "", raw)
        if len(d) != 11 or not d.isdigit():
            return None
        return d if _cedula_expected_digit(d[:10]) == int(d[10]) else None
    if doc_type == "pasaporte":
        v = re.sub(r"[\s\-]", "", raw).upper()
        return v if 5 <= len(v) <= 20 and v.isalnum() else None
    v = raw.strip()
    return v[:40] if len(v) <= 40 else None


def _valid_fiscal_doc(value):
    """RNC (9, checksum mod-11) o cedula (11, Luhn) segun longitud; '' -> ''.
    None si no cumple chequeo. Para campos fiscales sin tipo explicito."""
    d = re.sub(r"[\s\-]", "", str(value or ""))
    if d == "":
        return ""
    if len(d) == 9 and d.isdigit() and _rnc_expected_digit(d[:8]) == int(d[8]):
        return d
    if len(d) == 11 and d.isdigit() and _cedula_expected_digit(d[:10]) == int(d[10]):
        return d
    return None


def _fiscal_profile_row(conn):
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='company_fiscal_profile'").fetchone() is None:
        return None
    return conn.execute("SELECT * FROM company_fiscal_profile WHERE id='default'").fetchone()


def _fiscal_public(r):
    if r is None:
        return {"legal_name": "", "trade_name": "", "rnc": "", "regime": "", "taxpayer_type": "",
                "email": "", "phone": "", "address": ""}
    return {"legal_name": r["legal_name"], "trade_name": r["trade_name"], "rnc": r["rnc"],
            "regime": r["regime"], "taxpayer_type": r["taxpayer_type"], "email": r["email"],
            "phone": r["phone"], "address": r["address"]}


CONTACT_ROLES = ("cliente", "proveedor", "empleado", "otro")


def _migrate_core_v5(conn):
    """Core v4 -> v5 (cierre Etapa 3): contacts.type, persona principal
    unica por contacto e indice de direccion predeterminada por tipo.
    Aditiva e idempotente; no revalida documentos historicos (las claves
    viejas se conservan tal cual, la validacion con checksum aplica en la
    API de escritura). Sin commit() internos."""
    def _cols(table):
        return {r[1] for r in conn.execute("PRAGMA table_info(%s)" % table).fetchall()}
    if _cols("contacts") and "type" not in _cols("contacts"):
        conn.execute("ALTER TABLE contacts ADD COLUMN type TEXT NOT NULL DEFAULT 'company'")
    if _cols("contacts"):
        conn.execute("UPDATE contacts SET type='person' WHERE doc_type='cedula' AND (type='' OR type IS NULL) OR (doc_type='cedula' AND type='company' AND doc_number<>'')")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_contacts_type ON contacts(type)")
    if _cols("contact_persons") and "is_primary" not in _cols("contact_persons"):
        conn.execute("ALTER TABLE contact_persons ADD COLUMN is_primary INTEGER NOT NULL DEFAULT 0")
    if _cols("contact_persons"):
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_persons_one_primary ON contact_persons(contact_id) WHERE is_primary=1 AND active=1")
    if _cols("contact_addresses"):
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_addresses_one_default_kind ON contact_addresses(contact_id, kind) WHERE is_default=1")


def _migrate_core_v6(conn):
    """Core v5 -> v6 (Etapa 4): catalogo central de productos y servicios.

    Crea product_categories, units_of_measure, price_lists, products,
    product_variants y product_prices con sus FKs/indices/unicidades, y
    siembra de forma idempotente unidades base y la lista de precios
    predeterminada (Minorista). Aditiva y reintentable: solo CREATE/INSERT
    OR IGNORE, sin tocar datos existentes ni crear tablas de inventario.
    Sin commit() internos (transaccion del nucleo en _init_tenant)."""
    ts = now_iso()
    conn.execute("""CREATE TABLE IF NOT EXISTS product_categories (
        id TEXT PRIMARY KEY, name TEXT NOT NULL DEFAULT '', description TEXT NOT NULL DEFAULT '',
        parent_id TEXT REFERENCES product_categories(id) ON DELETE RESTRICT,
        active INTEGER NOT NULL DEFAULT 1, created_by TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_pcat_parent ON product_categories(parent_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_pcat_name ON product_categories(name)")
    conn.execute("""CREATE TABLE IF NOT EXISTS units_of_measure (
        id TEXT PRIMARY KEY, code TEXT NOT NULL UNIQUE, name TEXT NOT NULL DEFAULT '',
        dimension TEXT NOT NULL DEFAULT '', factor_to_base TEXT NOT NULL DEFAULT '1',
        active INTEGER NOT NULL DEFAULT 1, created_by TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_uom_dimension ON units_of_measure(dimension)")
    conn.execute("""CREATE TABLE IF NOT EXISTS price_lists (
        id TEXT PRIMARY KEY, name TEXT NOT NULL DEFAULT '', description TEXT NOT NULL DEFAULT '',
        active INTEGER NOT NULL DEFAULT 1, is_default INTEGER NOT NULL DEFAULT 0,
        created_by TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_pl_one_default ON price_lists(is_default) WHERE is_default=1")
    conn.execute("""CREATE TABLE IF NOT EXISTS products (
        id TEXT PRIMARY KEY, name TEXT NOT NULL DEFAULT '', description TEXT NOT NULL DEFAULT '',
        code TEXT NOT NULL DEFAULT '', type TEXT NOT NULL DEFAULT 'product'
        CHECK(type IN ('product','service')),
        category_id TEXT REFERENCES product_categories(id) ON DELETE RESTRICT,
        unit_id TEXT NOT NULL REFERENCES units_of_measure(id) ON DELETE RESTRICT,
        active INTEGER NOT NULL DEFAULT 1, created_by TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_products_code ON products(code) WHERE code<>''")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_products_name ON products(name)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_products_category ON products(category_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_products_unit ON products(unit_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_products_type ON products(type)")
    conn.execute("""CREATE TABLE IF NOT EXISTS product_variants (
        id TEXT PRIMARY KEY, product_id TEXT NOT NULL REFERENCES products(id) ON DELETE RESTRICT,
        name TEXT NOT NULL DEFAULT '', sku TEXT NOT NULL DEFAULT '', barcode TEXT NOT NULL DEFAULT '',
        attributes_json TEXT NOT NULL DEFAULT '{}', is_default INTEGER NOT NULL DEFAULT 0,
        active INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_pvar_sku ON product_variants(sku) WHERE sku<>''")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_pvar_barcode ON product_variants(barcode) WHERE barcode<>''")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_pvar_default ON product_variants(product_id) WHERE is_default=1")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_pvar_attrs ON product_variants(product_id, attributes_json)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_pvar_product ON product_variants(product_id)")
    conn.execute("""CREATE TABLE IF NOT EXISTS product_prices (
        id TEXT PRIMARY KEY, variant_id TEXT NOT NULL REFERENCES product_variants(id) ON DELETE RESTRICT,
        price_list_id TEXT NOT NULL REFERENCES price_lists(id) ON DELETE RESTRICT,
        price_cents INTEGER NOT NULL CHECK(price_cents >= 0),
        valid_from TEXT NOT NULL DEFAULT '', valid_to TEXT NOT NULL DEFAULT '',
        active INTEGER NOT NULL DEFAULT 1, created_by TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_pprice_variant_list ON product_prices(variant_id, price_list_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_pprice_list ON product_prices(price_list_id)")
    # Semillas idempotentes de unidades (dimension + factor exacto a la base).
    # factor_to_base = cuantas unidades base hay en 1 unidad de esta fila.
    _seed_units = [
        ("uom_und", "UND", "Unidad", "cantidad", "1"),
        ("uom_pz", "PZ", "Pieza", "cantidad", "1"),
        ("uom_cj", "CJ", "Caja", "empaque", "1"),
        ("uom_pq", "PQ", "Paquete", "empaque", "1"),
        ("uom_kg", "KG", "Kilogramo", "masa", "1000"),
        ("uom_g", "G", "Gramo", "masa", "1"),
        ("uom_l", "L", "Litro", "volumen", "1000"),
        ("uom_ml", "ML", "Mililitro", "volumen", "1"),
        ("uom_m", "M", "Metro", "longitud", "1"),
    ]
    for uid, code, name, dim, factor in _seed_units:
        conn.execute("INSERT OR IGNORE INTO units_of_measure (id,code,name,dimension,factor_to_base,active,created_by,created_at,updated_at) "
                     "VALUES (?,?,?,?,?,?,?,?,?)", (uid, code, name, dim, factor, 1, "system", ts, ts))
    conn.execute("INSERT OR IGNORE INTO price_lists (id,name,description,active,is_default,created_by,created_at,updated_at) "
                 "VALUES ('pl_default','Minorista','Lista de precios predeterminada',1,1,'system',?,?)", (ts, ts))


def _migrate_core_v7(conn):
    """Core v6 -> v7 (Etapa 4): imagen principal y galeria de productos.

    Crea product_images (FK RESTRICT al producto, unico archivo por tenant,
    una sola imagen principal activa por producto mediante indice parcial).
    Los archivos viven en uploads/<company_id>/products/ (respaldo incluye
    uploads); la BD guarda metadatos, orden y marca is_primary. Aditiva,
    idempotente y sin tocar datos existentes; sin commit() internos."""
    conn.execute("""CREATE TABLE IF NOT EXISTS product_images (
        id TEXT PRIMARY KEY,
        product_id TEXT NOT NULL REFERENCES products(id) ON DELETE RESTRICT,
        filename TEXT NOT NULL UNIQUE,
        mime TEXT NOT NULL CHECK(mime IN ('image/jpeg','image/png','image/webp')),
        size_bytes INTEGER NOT NULL CHECK(size_bytes > 0),
        original_name TEXT NOT NULL DEFAULT '',
        sort_order INTEGER NOT NULL DEFAULT 0,
        is_primary INTEGER NOT NULL DEFAULT 0 CHECK(is_primary IN (0,1)),
        created_by TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL)""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_pimg_product ON product_images(product_id, sort_order, created_at, id)")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_pimg_one_primary ON product_images(product_id) WHERE is_primary=1")


def _migrate_core_v8(conn):
    """Core v7 -> v8 (Etapa 5): inventario centralizado por almacen.

    Crea stock_movements (fuente de verdad inmutable), stock_balances
    (proyeccion por variante x almacen), stock_reservations, stock_transfers,
    stock_counts y stock_count_lines. Columnas lot_code/serial_code quedan
    preparadas para lotes/series. Sin tablas de documentos comerciales.
    Aditiva, idempotente y reintentable: CREATE/INDEX/TRIGGER IF NOT EXISTS,
    sin tocar datos existentes ni hacer commit() internos (la transaccion la
    controla _init_tenant). Triggers impiden UPDATE/DELETE de movimientos y
    transferencias: las correcciones son contramovimientos/transferencias
    inversas, nunca edicion de historial."""
    conn.execute("""CREATE TABLE IF NOT EXISTS stock_movements (
        id TEXT PRIMARY KEY,
        variant_id TEXT NOT NULL REFERENCES product_variants(id) ON DELETE RESTRICT,
        product_id TEXT NOT NULL REFERENCES products(id) ON DELETE RESTRICT,
        warehouse_id TEXT NOT NULL REFERENCES warehouses(id) ON DELETE RESTRICT,
        location_id TEXT REFERENCES warehouse_locations(id) ON DELETE RESTRICT,
        movement_type TEXT NOT NULL CHECK(movement_type IN
            ('in','out','adjustment','return','transfer_out','transfer_in','count_adjustment','reservation_out')),
        quantity TEXT NOT NULL CHECK(quantity<>'' AND quantity<>'0'),
        reason TEXT NOT NULL DEFAULT '',
        source_type TEXT NOT NULL DEFAULT '',
        source_id TEXT NOT NULL DEFAULT '',
        lot_code TEXT NOT NULL DEFAULT '',
        serial_code TEXT NOT NULL DEFAULT '',
        created_by TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL)""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_stmov_variant_wh ON stock_movements(variant_id, warehouse_id, created_at)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_stmov_wh_created ON stock_movements(warehouse_id, created_at)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_stmov_product ON stock_movements(product_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_stmov_source ON stock_movements(source_type, source_id)")
    conn.execute("""CREATE TABLE IF NOT EXISTS stock_balances (
        variant_id TEXT NOT NULL REFERENCES product_variants(id) ON DELETE RESTRICT,
        warehouse_id TEXT NOT NULL REFERENCES warehouses(id) ON DELETE RESTRICT,
        quantity TEXT NOT NULL DEFAULT '0',
        lot_code TEXT NOT NULL DEFAULT '',
        serial_code TEXT NOT NULL DEFAULT '',
        updated_at TEXT NOT NULL,
        PRIMARY KEY(variant_id, warehouse_id))""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_stbal_wh ON stock_balances(warehouse_id)")
    conn.execute("""CREATE TABLE IF NOT EXISTS stock_reservations (
        id TEXT PRIMARY KEY,
        variant_id TEXT NOT NULL REFERENCES product_variants(id) ON DELETE RESTRICT,
        warehouse_id TEXT NOT NULL REFERENCES warehouses(id) ON DELETE RESTRICT,
        quantity TEXT NOT NULL CHECK(quantity<>'' AND quantity<>'0'),
        status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active','released','consumed')),
        source_type TEXT NOT NULL DEFAULT 'manual',
        source_id TEXT NOT NULL DEFAULT '',
        reason TEXT NOT NULL DEFAULT '',
        created_by TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        released_at TEXT NOT NULL DEFAULT '',
        consumed_at TEXT NOT NULL DEFAULT '',
        consumed_movement_id TEXT REFERENCES stock_movements(id) ON DELETE RESTRICT)""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_stres_variant_wh ON stock_reservations(variant_id, warehouse_id, status)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_stres_wh_status ON stock_reservations(warehouse_id, status)")
    conn.execute("""CREATE TABLE IF NOT EXISTS stock_transfers (
        id TEXT PRIMARY KEY,
        variant_id TEXT NOT NULL REFERENCES product_variants(id) ON DELETE RESTRICT,
        origin_warehouse_id TEXT NOT NULL REFERENCES warehouses(id) ON DELETE RESTRICT,
        destination_warehouse_id TEXT NOT NULL REFERENCES warehouses(id) ON DELETE RESTRICT,
        origin_location_id TEXT REFERENCES warehouse_locations(id) ON DELETE RESTRICT,
        destination_location_id TEXT REFERENCES warehouse_locations(id) ON DELETE RESTRICT,
        quantity TEXT NOT NULL CHECK(quantity<>'' AND quantity<>'0'),
        reason TEXT NOT NULL DEFAULT '',
        note TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL DEFAULT 'completed' CHECK(status IN ('completed')),
        out_movement_id TEXT NOT NULL REFERENCES stock_movements(id) ON DELETE RESTRICT,
        in_movement_id TEXT NOT NULL REFERENCES stock_movements(id) ON DELETE RESTRICT,
        created_by TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        CHECK(origin_warehouse_id <> destination_warehouse_id))""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_sttrf_origin ON stock_transfers(origin_warehouse_id, created_at)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_sttrf_dest ON stock_transfers(destination_warehouse_id, created_at)")
    conn.execute("""CREATE TABLE IF NOT EXISTS stock_counts (
        id TEXT PRIMARY KEY,
        warehouse_id TEXT NOT NULL REFERENCES warehouses(id) ON DELETE RESTRICT,
        status TEXT NOT NULL DEFAULT 'draft' CHECK(status IN ('draft','closed','cancelled')),
        note TEXT NOT NULL DEFAULT '',
        reason TEXT NOT NULL DEFAULT '',
        created_by TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        closed_by TEXT NOT NULL DEFAULT '',
        closed_at TEXT NOT NULL DEFAULT '',
        cancelled_by TEXT NOT NULL DEFAULT '',
        cancelled_at TEXT NOT NULL DEFAULT '')""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_stcnt_wh_status ON stock_counts(warehouse_id, status, created_at)")
    conn.execute("""CREATE TABLE IF NOT EXISTS stock_count_lines (
        id TEXT PRIMARY KEY,
        count_id TEXT NOT NULL REFERENCES stock_counts(id) ON DELETE CASCADE,
        variant_id TEXT NOT NULL REFERENCES product_variants(id) ON DELETE RESTRICT,
        counted_quantity TEXT NOT NULL,
        expected_quantity TEXT NOT NULL DEFAULT '',
        difference_quantity TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        UNIQUE(count_id, variant_id))""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_stcntl_count ON stock_count_lines(count_id)")
    conn.execute("""CREATE TRIGGER IF NOT EXISTS trg_stock_movements_no_update
        BEFORE UPDATE ON stock_movements
        BEGIN SELECT RAISE(ABORT, 'stock_movements es historial inmutable'); END""")
    conn.execute("""CREATE TRIGGER IF NOT EXISTS trg_stock_movements_no_delete
        BEFORE DELETE ON stock_movements
        BEGIN SELECT RAISE(ABORT, 'stock_movements es historial inmutable'); END""")
    conn.execute("""CREATE TRIGGER IF NOT EXISTS trg_stock_transfers_no_update
        BEFORE UPDATE ON stock_transfers
        BEGIN SELECT RAISE(ABORT, 'stock_transfers es historial inmutable'); END""")
    conn.execute("""CREATE TRIGGER IF NOT EXISTS trg_stock_transfers_no_delete
        BEFORE DELETE ON stock_transfers
        BEGIN SELECT RAISE(ABORT, 'stock_transfers es historial inmutable'); END""")


def _migrate_core_v9(conn):
    """Core v8 -> v9 (correcciones auditoria Etapa 5).

    - Saldos reales por ubicacion: stock_balances gana location_id en la PK
      (bucket '' = sin ubicacion) y se reconstruye desde stock_movements
      agrupados por variante x almacen x ubicacion, conservando el historial.
    - Reservas con location_id opcional.
    - Conteos con evidencia temporal por linea (saldo de referencia, rowid
      de referencia, movimientos posteriores, movimiento de ajuste y saldo
      final); ubicacion opcional por linea.
    - Transferencias con cabecera + lineas (draft/confirmed/cancelled) y
      ubicaciones de origen/destino por linea; los documentos v8 existentes
      se migran como confirmed con una linea y sus movimientos enlazados.
    - Triggers de inmutabilidad condicionados: borrador editable/cancelable,
      confirmada/cancelada no se edita ni elimina. Sin commit() internos."""
    def cols(table):
        return {r[1] for r in conn.execute("PRAGMA table_info(%s)" % table).fetchall()}

    def has_table(name):
        return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                            (name,)).fetchone() is not None

    ts = now_iso()

    # 1) Reservas: ubicacion opcional (NULL = bucket sin ubicacion).
    if has_table("stock_reservations") and "location_id" not in cols("stock_reservations"):
        conn.execute("ALTER TABLE stock_reservations ADD COLUMN location_id TEXT "
                     "REFERENCES warehouse_locations(id) ON DELETE RESTRICT")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_stres_location ON stock_reservations(location_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_stmov_variant_wh_loc ON stock_movements(variant_id, warehouse_id, location_id, created_at)")

    # 2) Saldos por ubicacion: rebuild no destructivo (los movimientos no se tocan).
    if has_table("stock_balances") and "location_id" not in cols("stock_balances"):
        conn.execute("ALTER TABLE stock_balances RENAME TO stock_balances_v8_legacy")
        conn.execute("""CREATE TABLE stock_balances (
            variant_id TEXT NOT NULL REFERENCES product_variants(id) ON DELETE RESTRICT,
            warehouse_id TEXT NOT NULL REFERENCES warehouses(id) ON DELETE RESTRICT,
            location_id TEXT NOT NULL DEFAULT '',
            quantity TEXT NOT NULL DEFAULT '0',
            lot_code TEXT NOT NULL DEFAULT '',
            serial_code TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL,
            PRIMARY KEY(variant_id, warehouse_id, location_id))""")
        old_rows = conn.execute("SELECT * FROM stock_balances_v8_legacy").fetchall()
        sums = {}
        meta = {}
        movement_keys = set()
        with localcontext() as ctx:
            ctx.prec = 60
            for r in conn.execute(
                    "SELECT variant_id,warehouse_id,location_id,quantity,lot_code,serial_code,created_at "
                    "FROM stock_movements ORDER BY rowid").fetchall():
                key = (r["variant_id"], r["warehouse_id"], r["location_id"] or "")
                movement_keys.add((r["variant_id"], r["warehouse_id"]))
                sums[key] = sums.get(key, Decimal("0")) + Decimal(str(r["quantity"]))
                meta[key] = (r["lot_code"] or "", r["serial_code"] or "", r["created_at"])
        # Si existia un saldo historico sin movimientos (p. ej. dato legado),
        # conservarlo en el bucket sin ubicacion en lugar de perderlo.
        for r in old_rows:
            key2 = (r["variant_id"], r["warehouse_id"])
            q = Decimal(str(r["quantity"]))
            if key2 not in movement_keys and q != 0:
                key = (r["variant_id"], r["warehouse_id"], "")
                sums[key] = sums.get(key, Decimal("0")) + q
                meta[key] = (r["lot_code"] or "", r["serial_code"] or "", r["updated_at"] or ts)
        for key, q in sums.items():
            lot, ser, upd = meta.get(key, ("", "", ts))
            conn.execute("INSERT INTO stock_balances "
                         "(variant_id,warehouse_id,location_id,quantity,lot_code,serial_code,updated_at) "
                         "VALUES (?,?,?,?,?,?,?)",
                         (key[0], key[1], key[2], _inv_str(q), lot, ser, upd or ts))
        conn.execute("DROP TABLE stock_balances_v8_legacy")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_stbal_wh ON stock_balances(warehouse_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_stbal_wh_loc ON stock_balances(warehouse_id, location_id)")

    # 3) Lineas de conteo: ubicacion + evidencia temporal verificable.
    if has_table("stock_count_lines") and ("reference_balance" not in cols("stock_count_lines")
                                          or "location_id" not in cols("stock_count_lines")):
        conn.execute("ALTER TABLE stock_count_lines RENAME TO stock_count_lines_v8_legacy")
        conn.execute("""CREATE TABLE stock_count_lines (
            id TEXT PRIMARY KEY,
            count_id TEXT NOT NULL REFERENCES stock_counts(id) ON DELETE CASCADE,
            variant_id TEXT NOT NULL REFERENCES product_variants(id) ON DELETE RESTRICT,
            location_id TEXT REFERENCES warehouse_locations(id) ON DELETE RESTRICT,
            counted_quantity TEXT NOT NULL,
            expected_quantity TEXT NOT NULL DEFAULT '',
            difference_quantity TEXT NOT NULL DEFAULT '',
            reference_balance TEXT NOT NULL DEFAULT '',
            reference_movement_rowid INTEGER NOT NULL DEFAULT 0,
            reference_at TEXT NOT NULL DEFAULT '',
            subsequent_movements_json TEXT NOT NULL DEFAULT '[]',
            adjustment_movement_id TEXT REFERENCES stock_movements(id) ON DELETE RESTRICT,
            final_balance TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL)""")
        old_lines = conn.execute(
            "SELECT l.*, c.status AS count_status, c.warehouse_id AS count_warehouse_id "
            "FROM stock_count_lines_v8_legacy l JOIN stock_counts c ON c.id=l.count_id "
            "ORDER BY l.rowid").fetchall()
        for r in old_lines:
            counted_s = r["counted_quantity"]
            ref_balance = r["expected_quantity"] or ""
            ref_rowid = 0
            ref_at = r["updated_at"] or r["created_at"] or ts
            diff_s = r["difference_quantity"] or ""
            if ref_balance == "":
                br = conn.execute(
                    "SELECT quantity FROM stock_balances WHERE variant_id=? AND warehouse_id=? AND location_id=''",
                    (r["variant_id"], r["count_warehouse_id"])).fetchone()
                ref_balance = br["quantity"] if br else "0"
                mx = conn.execute(
                    "SELECT COALESCE(MAX(rowid),0) FROM stock_movements "
                    "WHERE variant_id=? AND warehouse_id=? AND location_id IS NULL",
                    (r["variant_id"], r["count_warehouse_id"])).fetchone()[0]
                ref_rowid = int(mx or 0)
                with localcontext() as ctx:
                    ctx.prec = 60
                    diff_s = _inv_str(Decimal(str(counted_s)) - Decimal(str(ref_balance)))
            final_s = counted_s if r["count_status"] == "closed" else ""
            adj_id = None
            if r["count_status"] == "closed":
                ar = conn.execute(
                    "SELECT id FROM stock_movements WHERE source_type='count' AND source_id=? "
                    "AND variant_id=? ORDER BY rowid DESC LIMIT 1",
                    (r["count_id"], r["variant_id"])).fetchone()
                if ar:
                    adj_id = ar["id"]
            conn.execute(
                "INSERT INTO stock_count_lines (id,count_id,variant_id,location_id,counted_quantity,"
                "expected_quantity,difference_quantity,reference_balance,reference_movement_rowid,"
                "reference_at,subsequent_movements_json,adjustment_movement_id,final_balance,"
                "created_at,updated_at) VALUES (?,?,?,NULL,?,?,?,?,?,?,'[]',?,?,?,?)",
                (r["id"], r["count_id"], r["variant_id"], counted_s,
                 r["expected_quantity"] or "", diff_s, ref_balance, ref_rowid, ref_at,
                 adj_id, final_s, r["created_at"], r["updated_at"]))
        conn.execute("DROP TABLE stock_count_lines_v8_legacy")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_stcntl_count ON stock_count_lines(count_id)")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_stcntl_unique_located "
                 "ON stock_count_lines(count_id, variant_id, location_id) WHERE location_id IS NOT NULL")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_stcntl_unique_unlocated "
                 "ON stock_count_lines(count_id, variant_id) WHERE location_id IS NULL")

    # 4) Transferencias: cabecera + lineas (borrador/confirmada/cancelada).
    if has_table("stock_transfers") and "variant_id" in cols("stock_transfers"):
        conn.execute("DROP TRIGGER IF EXISTS trg_stock_transfers_no_update")
        conn.execute("DROP TRIGGER IF EXISTS trg_stock_transfers_no_delete")
        conn.execute("DROP TRIGGER IF EXISTS trg_stock_transfer_lines_no_update")
        conn.execute("DROP TRIGGER IF EXISTS trg_stock_transfer_lines_no_delete")
        conn.execute("ALTER TABLE stock_transfers RENAME TO stock_transfers_v8_legacy")
        conn.execute("""CREATE TABLE stock_transfers (
            id TEXT PRIMARY KEY,
            origin_warehouse_id TEXT NOT NULL REFERENCES warehouses(id) ON DELETE RESTRICT,
            destination_warehouse_id TEXT NOT NULL REFERENCES warehouses(id) ON DELETE RESTRICT,
            origin_location_id TEXT REFERENCES warehouse_locations(id) ON DELETE RESTRICT,
            destination_location_id TEXT REFERENCES warehouse_locations(id) ON DELETE RESTRICT,
            status TEXT NOT NULL DEFAULT 'draft' CHECK(status IN ('draft','confirmed','cancelled')),
            reason TEXT NOT NULL DEFAULT '',
            note TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            confirmed_by TEXT NOT NULL DEFAULT '',
            confirmed_at TEXT NOT NULL DEFAULT '',
            cancelled_by TEXT NOT NULL DEFAULT '',
            cancelled_at TEXT NOT NULL DEFAULT '')""")
        conn.execute("""CREATE TABLE stock_transfer_lines (
            id TEXT PRIMARY KEY,
            transfer_id TEXT NOT NULL REFERENCES stock_transfers(id) ON DELETE CASCADE,
            variant_id TEXT NOT NULL REFERENCES product_variants(id) ON DELETE RESTRICT,
            quantity TEXT NOT NULL CHECK(quantity<>'' AND quantity<>'0'),
            origin_location_id TEXT REFERENCES warehouse_locations(id) ON DELETE RESTRICT,
            destination_location_id TEXT REFERENCES warehouse_locations(id) ON DELETE RESTRICT,
            out_movement_id TEXT REFERENCES stock_movements(id) ON DELETE RESTRICT,
            in_movement_id TEXT REFERENCES stock_movements(id) ON DELETE RESTRICT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL)""")
        old_trfs = conn.execute("SELECT * FROM stock_transfers_v8_legacy ORDER BY rowid").fetchall()
        for r in old_trfs:
            status = "confirmed" if r["status"] in ("completed", "confirmed") else (
                "cancelled" if r["status"] == "cancelled" else "draft")
            confirmed_at = r["created_at"] if status == "confirmed" else ""
            conn.execute(
                "INSERT INTO stock_transfers (id,origin_warehouse_id,destination_warehouse_id,"
                "origin_location_id,destination_location_id,status,reason,note,created_by,created_at,"
                "updated_at,confirmed_by,confirmed_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (r["id"], r["origin_warehouse_id"], r["destination_warehouse_id"],
                 r["origin_location_id"], r["destination_location_id"], status, r["reason"],
                 r["note"], r["created_by"], r["created_at"], r["created_at"],
                 r["created_by"] if status == "confirmed" else "", confirmed_at))
            line_id = "strl_" + (r["id"][5:] if str(r["id"]).startswith("strf_") else str(r["id"]))
            conn.execute(
                "INSERT INTO stock_transfer_lines (id,transfer_id,variant_id,quantity,"
                "origin_location_id,destination_location_id,out_movement_id,in_movement_id,"
                "created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (line_id, r["id"], r["variant_id"], r["quantity"], r["origin_location_id"],
                 r["destination_location_id"], r["out_movement_id"], r["in_movement_id"],
                 r["created_at"], r["created_at"]))
        conn.execute("DROP TABLE stock_transfers_v8_legacy")
    if not has_table("stock_transfer_lines"):
        conn.execute("""CREATE TABLE stock_transfer_lines (
            id TEXT PRIMARY KEY,
            transfer_id TEXT NOT NULL REFERENCES stock_transfers(id) ON DELETE CASCADE,
            variant_id TEXT NOT NULL REFERENCES product_variants(id) ON DELETE RESTRICT,
            quantity TEXT NOT NULL CHECK(quantity<>'' AND quantity<>'0'),
            origin_location_id TEXT REFERENCES warehouse_locations(id) ON DELETE RESTRICT,
            destination_location_id TEXT REFERENCES warehouse_locations(id) ON DELETE RESTRICT,
            out_movement_id TEXT REFERENCES stock_movements(id) ON DELETE RESTRICT,
            in_movement_id TEXT REFERENCES stock_movements(id) ON DELETE RESTRICT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL)""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_sttrf_origin ON stock_transfers(origin_warehouse_id, created_at)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_sttrf_dest ON stock_transfers(destination_warehouse_id, created_at)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_sttrf_status ON stock_transfers(status, created_at)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_strl_transfer ON stock_transfer_lines(transfer_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_strl_variant ON stock_transfer_lines(variant_id)")
    conn.execute("""CREATE TRIGGER IF NOT EXISTS trg_stock_transfers_no_update
        BEFORE UPDATE ON stock_transfers WHEN OLD.status <> 'draft'
        BEGIN SELECT RAISE(ABORT, 'stock_transfers confirmada/cancelada es inmutable'); END""")
    conn.execute("""CREATE TRIGGER IF NOT EXISTS trg_stock_transfers_no_delete
        BEFORE DELETE ON stock_transfers WHEN OLD.status <> 'draft'
        BEGIN SELECT RAISE(ABORT, 'stock_transfers confirmada/cancelada es inmutable'); END""")
    conn.execute("""CREATE TRIGGER IF NOT EXISTS trg_stock_transfer_lines_no_update
        BEFORE UPDATE ON stock_transfer_lines
        WHEN (SELECT status FROM stock_transfers WHERE id=OLD.transfer_id) <> 'draft'
        BEGIN SELECT RAISE(ABORT, 'lineas de transferencia confirmada/cancelada son inmutables'); END""")
    conn.execute("""CREATE TRIGGER IF NOT EXISTS trg_stock_transfer_lines_no_delete
        BEFORE DELETE ON stock_transfer_lines
        WHEN (SELECT status FROM stock_transfers WHERE id=OLD.transfer_id) <> 'draft'
        BEGIN SELECT RAISE(ABORT, 'lineas de transferencia confirmada/cancelada son inmutables'); END""")


def _migrate_core_v10(conn):
    """Core v9 -> v10 (Etapa 6): Ventas y facturacion.

    Crea el dominio de ventas del tenant (cotizaciones, pedidos, facturas,
    notas de credito, devoluciones, cobros/asignaciones, reservas de pedido y
    despachos) y las secuencias fiscales configurables. Incluye la capa
    minima de integracion financiera (payment_methods + financial_transactions)
    porque el dominio Finanzas aun no existe en esta base: cada Payment
    contabilizado generara exactamente una FinancialTransaction 1:1 en la
    misma transaccion, sin duplicar el hecho. Aditiva, idempotente y sin
    commit() internos (transaccion controlada por _init_tenant)."""
    ts = now_iso()
    conn.execute("""CREATE TABLE IF NOT EXISTS payment_methods (
        id TEXT PRIMARY KEY,
        code TEXT NOT NULL UNIQUE,
        name TEXT NOT NULL,
        active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1)),
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL)""")
    for mid, code, name in (("pm_cash", "CASH", "Efectivo"),
                            ("pm_transfer", "TRANSFER", "Transferencia bancaria"),
                            ("pm_card", "CARD", "Tarjeta"),
                            ("pm_check", "CHECK", "Cheque")):
        conn.execute("INSERT OR IGNORE INTO payment_methods (id,code,name,active,created_at,updated_at) "
                     "VALUES (?,?,?,1,?,?)", (mid, code, name, ts, ts))
    conn.execute("""CREATE TABLE IF NOT EXISTS financial_transactions (
        id TEXT PRIMARY KEY,
        source_type TEXT NOT NULL,
        source_id TEXT NOT NULL,
        direction TEXT NOT NULL CHECK(direction IN ('in','out')),
        amount_cents INTEGER NOT NULL CHECK(amount_cents > 0),
        currency TEXT NOT NULL DEFAULT 'RD$',
        payment_method_id TEXT REFERENCES payment_methods(id) ON DELETE RESTRICT,
        contact_id TEXT REFERENCES contacts(id) ON DELETE RESTRICT,
        transaction_date TEXT NOT NULL,
        reference TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL DEFAULT 'posted' CHECK(status IN ('posted','voided')),
        created_by TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        voided_by TEXT NOT NULL DEFAULT '',
        voided_at TEXT NOT NULL DEFAULT '')""")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_ftx_source ON financial_transactions(source_type, source_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_ftx_date ON financial_transactions(transaction_date)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_ftx_contact ON financial_transactions(contact_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_ftx_status ON financial_transactions(status)")
    conn.execute("""CREATE TABLE IF NOT EXISTS fiscal_document_sequences (
        id TEXT PRIMARY KEY,
        document_type TEXT NOT NULL,
        prefix TEXT NOT NULL DEFAULT '',
        next_number INTEGER NOT NULL CHECK(next_number >= 1),
        range_start INTEGER NOT NULL CHECK(range_start >= 1),
        range_end INTEGER NOT NULL CHECK(range_end >= range_start),
        valid_from TEXT NOT NULL DEFAULT '',
        valid_until TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active','exhausted','expired','inactive')),
        created_by TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL)""")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_fseq_doc_prefix_range "
                 "ON fiscal_document_sequences(document_type, prefix, range_start)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_fseq_type_status ON fiscal_document_sequences(document_type, status)")
    conn.execute("""CREATE TABLE IF NOT EXISTS sales_quotes (
        id TEXT PRIMARY KEY,
        number TEXT NOT NULL UNIQUE,
        contact_id TEXT NOT NULL REFERENCES contacts(id) ON DELETE RESTRICT,
        issue_date TEXT NOT NULL,
        expiration_date TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL DEFAULT 'draft'
            CHECK(status IN ('draft','sent','accepted','rejected','expired','converted','cancelled')),
        currency TEXT NOT NULL DEFAULT 'RD$',
        subtotal_cents INTEGER NOT NULL DEFAULT 0 CHECK(subtotal_cents >= 0),
        discount_total_cents INTEGER NOT NULL DEFAULT 0 CHECK(discount_total_cents >= 0),
        tax_total_cents INTEGER NOT NULL DEFAULT 0 CHECK(tax_total_cents >= 0),
        grand_total_cents INTEGER NOT NULL DEFAULT 0 CHECK(grand_total_cents >= 0),
        notes TEXT NOT NULL DEFAULT '',
        created_by TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL)""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_squote_contact ON sales_quotes(contact_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_squote_status ON sales_quotes(status, issue_date)")
    conn.execute("""CREATE TABLE IF NOT EXISTS sales_quote_lines (
        id TEXT PRIMARY KEY,
        quote_id TEXT NOT NULL REFERENCES sales_quotes(id) ON DELETE CASCADE,
        product_id TEXT NOT NULL REFERENCES products(id) ON DELETE RESTRICT,
        variant_id TEXT NOT NULL REFERENCES product_variants(id) ON DELETE RESTRICT,
        description_snapshot TEXT NOT NULL DEFAULT '',
        sku_snapshot TEXT NOT NULL DEFAULT '',
        quantity TEXT NOT NULL,
        unit_price_cents INTEGER NOT NULL CHECK(unit_price_cents >= 0),
        discount_amount_cents INTEGER NOT NULL DEFAULT 0 CHECK(discount_amount_cents >= 0),
        tax_rate TEXT NOT NULL DEFAULT '0',
        tax_amount_cents INTEGER NOT NULL DEFAULT 0 CHECK(tax_amount_cents >= 0),
        line_total_cents INTEGER NOT NULL DEFAULT 0 CHECK(line_total_cents >= 0),
        position INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL)""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_squotel_quote ON sales_quote_lines(quote_id, position)")
    conn.execute("""CREATE TABLE IF NOT EXISTS sales_orders (
        id TEXT PRIMARY KEY,
        number TEXT NOT NULL UNIQUE,
        contact_id TEXT NOT NULL REFERENCES contacts(id) ON DELETE RESTRICT,
        quote_id TEXT REFERENCES sales_quotes(id) ON DELETE RESTRICT,
        branch_id TEXT NOT NULL REFERENCES branches(id) ON DELETE RESTRICT,
        issue_date TEXT NOT NULL,
        expected_delivery_date TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL DEFAULT 'draft'
            CHECK(status IN ('draft','confirmed','partially_fulfilled','fulfilled','partially_invoiced','invoiced','cancelled')),
        currency TEXT NOT NULL DEFAULT 'RD$',
        subtotal_cents INTEGER NOT NULL DEFAULT 0 CHECK(subtotal_cents >= 0),
        discount_total_cents INTEGER NOT NULL DEFAULT 0 CHECK(discount_total_cents >= 0),
        tax_total_cents INTEGER NOT NULL DEFAULT 0 CHECK(tax_total_cents >= 0),
        grand_total_cents INTEGER NOT NULL DEFAULT 0 CHECK(grand_total_cents >= 0),
        notes TEXT NOT NULL DEFAULT '',
        created_by TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        confirm_idempotency_key TEXT NOT NULL DEFAULT '',
        cancelled_at TEXT NOT NULL DEFAULT '',
        cancel_reason TEXT NOT NULL DEFAULT '')""")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_sorder_quote ON sales_orders(quote_id) WHERE quote_id IS NOT NULL")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_sorder_confirm_key "
                 "ON sales_orders(confirm_idempotency_key) WHERE confirm_idempotency_key<>''")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_sorder_contact ON sales_orders(contact_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_sorder_branch_status ON sales_orders(branch_id, status)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_sorder_date ON sales_orders(issue_date)")
    conn.execute("""CREATE TABLE IF NOT EXISTS sales_order_lines (
        id TEXT PRIMARY KEY,
        order_id TEXT NOT NULL REFERENCES sales_orders(id) ON DELETE CASCADE,
        product_id TEXT NOT NULL REFERENCES products(id) ON DELETE RESTRICT,
        variant_id TEXT NOT NULL REFERENCES product_variants(id) ON DELETE RESTRICT,
        description_snapshot TEXT NOT NULL DEFAULT '',
        sku_snapshot TEXT NOT NULL DEFAULT '',
        quantity TEXT NOT NULL,
        unit_price_cents INTEGER NOT NULL CHECK(unit_price_cents >= 0),
        discount_amount_cents INTEGER NOT NULL DEFAULT 0 CHECK(discount_amount_cents >= 0),
        tax_rate TEXT NOT NULL DEFAULT '0',
        tax_amount_cents INTEGER NOT NULL DEFAULT 0 CHECK(tax_amount_cents >= 0),
        line_total_cents INTEGER NOT NULL DEFAULT 0 CHECK(line_total_cents >= 0),
        invoiced_quantity TEXT NOT NULL DEFAULT '0',
        returned_quantity TEXT NOT NULL DEFAULT '0',
        dispatched_quantity TEXT NOT NULL DEFAULT '0',
        position INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL)""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_sorderl_order ON sales_order_lines(order_id, position)")
    conn.execute("""CREATE TABLE IF NOT EXISTS sales_invoices (
        id TEXT PRIMARY KEY,
        number TEXT NOT NULL UNIQUE,
        contact_id TEXT NOT NULL REFERENCES contacts(id) ON DELETE RESTRICT,
        sales_order_id TEXT REFERENCES sales_orders(id) ON DELETE RESTRICT,
        branch_id TEXT REFERENCES branches(id) ON DELETE RESTRICT,
        issue_date TEXT NOT NULL,
        due_date TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL DEFAULT 'draft'
            CHECK(status IN ('draft','issued','partially_paid','paid','voided')),
        currency TEXT NOT NULL DEFAULT 'RD$',
        subtotal_cents INTEGER NOT NULL DEFAULT 0 CHECK(subtotal_cents >= 0),
        discount_total_cents INTEGER NOT NULL DEFAULT 0 CHECK(discount_total_cents >= 0),
        tax_total_cents INTEGER NOT NULL DEFAULT 0 CHECK(tax_total_cents >= 0),
        grand_total_cents INTEGER NOT NULL DEFAULT 0 CHECK(grand_total_cents >= 0),
        paid_total_cents INTEGER NOT NULL DEFAULT 0 CHECK(paid_total_cents >= 0),
        credited_total_cents INTEGER NOT NULL DEFAULT 0 CHECK(credited_total_cents >= 0),
        balance_due_cents INTEGER NOT NULL DEFAULT 0,
        fiscal_document_type TEXT NOT NULL DEFAULT '',
        fiscal_document_number TEXT NOT NULL DEFAULT '',
        fiscal_sequence_id TEXT REFERENCES fiscal_document_sequences(id) ON DELETE RESTRICT,
        customer_snapshot TEXT NOT NULL DEFAULT '{}',
        issuer_snapshot TEXT NOT NULL DEFAULT '{}',
        notes TEXT NOT NULL DEFAULT '',
        created_by TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        issued_at TEXT NOT NULL DEFAULT '',
        issue_idempotency_key TEXT NOT NULL DEFAULT '',
        void_reason TEXT NOT NULL DEFAULT '',
        voided_by TEXT NOT NULL DEFAULT '',
        voided_at TEXT NOT NULL DEFAULT '')""")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_sinvoice_fiscal_num "
                 "ON sales_invoices(fiscal_document_number) WHERE fiscal_document_number<>''")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_sinvoice_issue_key "
                 "ON sales_invoices(issue_idempotency_key) WHERE issue_idempotency_key<>''")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_sinvoice_contact ON sales_invoices(contact_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_sinvoice_order ON sales_invoices(sales_order_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_sinvoice_branch_status ON sales_invoices(branch_id, status)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_sinvoice_date ON sales_invoices(issue_date)")
    conn.execute("""CREATE TABLE IF NOT EXISTS sales_invoice_lines (
        id TEXT PRIMARY KEY,
        invoice_id TEXT NOT NULL REFERENCES sales_invoices(id) ON DELETE CASCADE,
        sales_order_line_id TEXT REFERENCES sales_order_lines(id) ON DELETE RESTRICT,
        product_id TEXT REFERENCES products(id) ON DELETE RESTRICT,
        variant_id TEXT REFERENCES product_variants(id) ON DELETE RESTRICT,
        description_snapshot TEXT NOT NULL DEFAULT '',
        sku_snapshot TEXT NOT NULL DEFAULT '',
        quantity TEXT NOT NULL,
        unit_price_cents INTEGER NOT NULL CHECK(unit_price_cents >= 0),
        discount_amount_cents INTEGER NOT NULL DEFAULT 0 CHECK(discount_amount_cents >= 0),
        tax_rate TEXT NOT NULL DEFAULT '0',
        tax_amount_cents INTEGER NOT NULL DEFAULT 0 CHECK(tax_amount_cents >= 0),
        line_total_cents INTEGER NOT NULL DEFAULT 0 CHECK(line_total_cents >= 0),
        returned_quantity TEXT NOT NULL DEFAULT '0',
        credited_quantity TEXT NOT NULL DEFAULT '0',
        position INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL)""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_sinvoicel_invoice ON sales_invoice_lines(invoice_id, position)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_sinvoicel_orderline ON sales_invoice_lines(sales_order_line_id)")
    conn.execute("""CREATE TABLE IF NOT EXISTS sales_credit_notes (
        id TEXT PRIMARY KEY,
        number TEXT NOT NULL UNIQUE,
        invoice_id TEXT NOT NULL REFERENCES sales_invoices(id) ON DELETE RESTRICT,
        contact_id TEXT NOT NULL REFERENCES contacts(id) ON DELETE RESTRICT,
        issue_date TEXT NOT NULL,
        reason TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL DEFAULT 'draft' CHECK(status IN ('draft','issued','voided')),
        currency TEXT NOT NULL DEFAULT 'RD$',
        subtotal_cents INTEGER NOT NULL DEFAULT 0 CHECK(subtotal_cents >= 0),
        discount_total_cents INTEGER NOT NULL DEFAULT 0 CHECK(discount_total_cents >= 0),
        tax_total_cents INTEGER NOT NULL DEFAULT 0 CHECK(tax_total_cents >= 0),
        grand_total_cents INTEGER NOT NULL DEFAULT 0 CHECK(grand_total_cents >= 0),
        fiscal_document_type TEXT NOT NULL DEFAULT '',
        fiscal_document_number TEXT NOT NULL DEFAULT '',
        fiscal_sequence_id TEXT REFERENCES fiscal_document_sequences(id) ON DELETE RESTRICT,
        created_by TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        issued_at TEXT NOT NULL DEFAULT '',
        issue_idempotency_key TEXT NOT NULL DEFAULT '',
        void_reason TEXT NOT NULL DEFAULT '',
        voided_by TEXT NOT NULL DEFAULT '',
        voided_at TEXT NOT NULL DEFAULT '')""")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_scnote_fiscal_num "
                 "ON sales_credit_notes(fiscal_document_number) WHERE fiscal_document_number<>''")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_scnote_issue_key "
                 "ON sales_credit_notes(issue_idempotency_key) WHERE issue_idempotency_key<>''")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_scnote_invoice ON sales_credit_notes(invoice_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_scnote_contact ON sales_credit_notes(contact_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_scnote_status ON sales_credit_notes(status)")
    conn.execute("""CREATE TABLE IF NOT EXISTS sales_credit_note_lines (
        id TEXT PRIMARY KEY,
        credit_note_id TEXT NOT NULL REFERENCES sales_credit_notes(id) ON DELETE CASCADE,
        invoice_line_id TEXT NOT NULL REFERENCES sales_invoice_lines(id) ON DELETE RESTRICT,
        quantity TEXT NOT NULL,
        unit_price_cents INTEGER NOT NULL CHECK(unit_price_cents >= 0),
        discount_amount_cents INTEGER NOT NULL DEFAULT 0 CHECK(discount_amount_cents >= 0),
        tax_rate TEXT NOT NULL DEFAULT '0',
        tax_amount_cents INTEGER NOT NULL DEFAULT 0 CHECK(tax_amount_cents >= 0),
        line_total_cents INTEGER NOT NULL DEFAULT 0 CHECK(line_total_cents >= 0),
        position INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL)""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_scnotel_note ON sales_credit_note_lines(credit_note_id, position)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_scnotel_invoiceline ON sales_credit_note_lines(invoice_line_id)")
    conn.execute("""CREATE TABLE IF NOT EXISTS sales_returns (
        id TEXT PRIMARY KEY,
        number TEXT NOT NULL UNIQUE,
        contact_id TEXT NOT NULL REFERENCES contacts(id) ON DELETE RESTRICT,
        invoice_id TEXT NOT NULL REFERENCES sales_invoices(id) ON DELETE RESTRICT,
        branch_id TEXT NOT NULL REFERENCES branches(id) ON DELETE RESTRICT,
        return_date TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'draft'
            CHECK(status IN ('draft','approved','received','rejected','cancelled')),
        reason TEXT NOT NULL DEFAULT '',
        created_by TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        approved_by TEXT NOT NULL DEFAULT '',
        approved_at TEXT NOT NULL DEFAULT '',
        received_by TEXT NOT NULL DEFAULT '',
        received_at TEXT NOT NULL DEFAULT '',
        receive_idempotency_key TEXT NOT NULL DEFAULT '',
        rejected_by TEXT NOT NULL DEFAULT '',
        rejected_at TEXT NOT NULL DEFAULT '',
        reject_reason TEXT NOT NULL DEFAULT '',
        cancelled_by TEXT NOT NULL DEFAULT '',
        cancelled_at TEXT NOT NULL DEFAULT '',
        cancel_reason TEXT NOT NULL DEFAULT '')""")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_sreturn_receive_key "
                 "ON sales_returns(receive_idempotency_key) WHERE receive_idempotency_key<>''")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_sreturn_invoice ON sales_returns(invoice_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_sreturn_branch_status ON sales_returns(branch_id, status)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_sreturn_date ON sales_returns(return_date)")
    conn.execute("""CREATE TABLE IF NOT EXISTS sales_return_lines (
        id TEXT PRIMARY KEY,
        sales_return_id TEXT NOT NULL REFERENCES sales_returns(id) ON DELETE CASCADE,
        invoice_line_id TEXT NOT NULL REFERENCES sales_invoice_lines(id) ON DELETE RESTRICT,
        quantity TEXT NOT NULL,
        condition TEXT NOT NULL DEFAULT '',
        disposition TEXT NOT NULL DEFAULT 'restock',
        movement_id TEXT REFERENCES stock_movements(id) ON DELETE RESTRICT,
        received_warehouse_id TEXT REFERENCES warehouses(id) ON DELETE RESTRICT,
        received_location_id TEXT REFERENCES warehouse_locations(id) ON DELETE RESTRICT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL)""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_sreturnl_return ON sales_return_lines(sales_return_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_sreturnl_invoiceline ON sales_return_lines(invoice_line_id)")
    conn.execute("""CREATE TABLE IF NOT EXISTS sales_payments (
        id TEXT PRIMARY KEY,
        number TEXT NOT NULL UNIQUE,
        contact_id TEXT NOT NULL REFERENCES contacts(id) ON DELETE RESTRICT,
        payment_date TEXT NOT NULL,
        payment_method_id TEXT NOT NULL REFERENCES payment_methods(id) ON DELETE RESTRICT,
        currency TEXT NOT NULL DEFAULT 'RD$',
        amount_cents INTEGER NOT NULL CHECK(amount_cents > 0),
        reference TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL DEFAULT 'draft' CHECK(status IN ('draft','posted','voided')),
        notes TEXT NOT NULL DEFAULT '',
        created_by TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        posted_by TEXT NOT NULL DEFAULT '',
        posted_at TEXT NOT NULL DEFAULT '',
        post_idempotency_key TEXT NOT NULL DEFAULT '',
        voided_by TEXT NOT NULL DEFAULT '',
        voided_at TEXT NOT NULL DEFAULT '',
        void_reason TEXT NOT NULL DEFAULT '',
        financial_transaction_id TEXT REFERENCES financial_transactions(id) ON DELETE RESTRICT,
        create_idempotency_key TEXT NOT NULL DEFAULT '')""")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_spay_create_key "
                 "ON sales_payments(create_idempotency_key) WHERE create_idempotency_key<>''")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_spay_post_key "
                 "ON sales_payments(post_idempotency_key) WHERE post_idempotency_key<>''")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_spay_contact ON sales_payments(contact_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_spay_status ON sales_payments(status, payment_date)")
    conn.execute("""CREATE TABLE IF NOT EXISTS sales_payment_allocations (
        id TEXT PRIMARY KEY,
        payment_id TEXT NOT NULL REFERENCES sales_payments(id) ON DELETE CASCADE,
        invoice_id TEXT NOT NULL REFERENCES sales_invoices(id) ON DELETE RESTRICT,
        amount_cents INTEGER NOT NULL CHECK(amount_cents > 0),
        created_at TEXT NOT NULL,
        created_by TEXT NOT NULL DEFAULT '',
        voided_at TEXT NOT NULL DEFAULT '',
        voided_by TEXT NOT NULL DEFAULT '')""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_spayalloc_payment ON sales_payment_allocations(payment_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_spayalloc_invoice ON sales_payment_allocations(invoice_id)")
    conn.execute("""CREATE TABLE IF NOT EXISTS sales_order_reservations (
        id TEXT PRIMARY KEY,
        order_id TEXT NOT NULL REFERENCES sales_orders(id) ON DELETE CASCADE,
        order_line_id TEXT NOT NULL REFERENCES sales_order_lines(id) ON DELETE CASCADE,
        reservation_id TEXT NOT NULL REFERENCES stock_reservations(id) ON DELETE RESTRICT,
        warehouse_id TEXT NOT NULL REFERENCES warehouses(id) ON DELETE RESTRICT,
        location_id TEXT REFERENCES warehouse_locations(id) ON DELETE RESTRICT,
        quantity TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active','consumed','released')),
        created_by TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL)""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_sorderres_order ON sales_order_reservations(order_id, status)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_sorderres_line ON sales_order_reservations(order_line_id, status)")
    conn.execute("""CREATE TABLE IF NOT EXISTS sales_dispatches (
        id TEXT PRIMARY KEY,
        number TEXT NOT NULL UNIQUE,
        sales_order_id TEXT NOT NULL REFERENCES sales_orders(id) ON DELETE RESTRICT,
        branch_id TEXT NOT NULL REFERENCES branches(id) ON DELETE RESTRICT,
        warehouse_id TEXT NOT NULL REFERENCES warehouses(id) ON DELETE RESTRICT,
        location_id TEXT REFERENCES warehouse_locations(id) ON DELETE RESTRICT,
        dispatch_date TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'posted' CHECK(status IN ('posted')),
        notes TEXT NOT NULL DEFAULT '',
        idempotency_key TEXT NOT NULL DEFAULT '',
        created_by TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL)""")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_sdispatch_idem "
                 "ON sales_dispatches(idempotency_key) WHERE idempotency_key<>''")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_sdispatch_order ON sales_dispatches(sales_order_id, dispatch_date)")
    conn.execute("""CREATE TABLE IF NOT EXISTS sales_dispatch_lines (
        id TEXT PRIMARY KEY,
        dispatch_id TEXT NOT NULL REFERENCES sales_dispatches(id) ON DELETE RESTRICT,
        sales_order_line_id TEXT NOT NULL REFERENCES sales_order_lines(id) ON DELETE RESTRICT,
        product_id TEXT NOT NULL REFERENCES products(id) ON DELETE RESTRICT,
        variant_id TEXT NOT NULL REFERENCES product_variants(id) ON DELETE RESTRICT,
        quantity TEXT NOT NULL,
        movement_id TEXT REFERENCES stock_movements(id) ON DELETE RESTRICT,
        created_at TEXT NOT NULL)""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_sdispatchl_dispatch ON sales_dispatch_lines(dispatch_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_sdispatchl_orderline ON sales_dispatch_lines(sales_order_line_id)")


def _migrate_core_v11(conn):
    """Core v10 -> v11: separacion Ventas / Facturacion / Finanzas.

    Migracion aditiva e idempotente (sin commit() interno). Agrega dimensiones
    de estado documental/fiscal, snapshot historico de representacion, origen
    por entrega, descuento global autorizado, cuentas financieras y permisos
    granulares sin duplicar entidades de Contactos/Productos/Inventario."""
    ts = now_iso()

    def cols(table):
        return {r[1] for r in conn.execute("PRAGMA table_info(%s)" % table).fetchall()}

    def add_col(table, name, ddl):
        if name not in cols(table):
            conn.execute("ALTER TABLE %s ADD COLUMN %s %s" % (table, name, ddl))

    # --- cuentas de caja/bancos y capa financiera centralizada ---
    conn.execute("""CREATE TABLE IF NOT EXISTS finance_accounts (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        type TEXT NOT NULL CHECK(type IN ('cash','bank')),
        currency TEXT NOT NULL DEFAULT 'RD$',
        active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1)),
        created_by TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL)""")
    for aid, name, typ in (("fa_cash", "Caja general", "cash"),
                           ("fa_bank", "Banco general", "bank")):
        conn.execute("INSERT OR IGNORE INTO finance_accounts (id,name,type,currency,active,created_at,updated_at) "
                     "VALUES (?,?,?,?,1,?,?)", (aid, name, typ, "RD$", ts, ts))
    add_col("financial_transactions", "account_id", "TEXT")
    add_col("sales_payments", "account_id", "TEXT")
    # backfill de transacciones existentes: efectivo -> caja, resto -> banco
    for r in conn.execute(
            "SELECT ft.id, pm.code FROM financial_transactions ft "
            "LEFT JOIN payment_methods pm ON pm.id=ft.payment_method_id "
            "WHERE COALESCE(ft.account_id,'')=''").fetchall():
        code = (r["code"] or "").upper()
        conn.execute("UPDATE financial_transactions SET account_id=? WHERE id=?",
                     ("fa_cash" if code == "CASH" else "fa_bank", r["id"]))
    for r in conn.execute(
            "SELECT p.id, pm.code FROM sales_payments p "
            "LEFT JOIN payment_methods pm ON pm.id=p.payment_method_id "
            "WHERE COALESCE(p.account_id,'')=''").fetchall():
        code = (r["code"] or "").upper()
        conn.execute("UPDATE sales_payments SET account_id=? WHERE id=?",
                     ("fa_cash" if code == "CASH" else "fa_bank", r["id"]))

    # --- dimensiones independientes y snapshot de representacion ---
    add_col("sales_invoices", "document_status", "TEXT NOT NULL DEFAULT 'draft'")
    add_col("sales_invoices", "fiscal_status", "TEXT NOT NULL DEFAULT 'not_applicable'")
    add_col("sales_invoices", "global_discount_cents", "INTEGER NOT NULL DEFAULT 0")
    add_col("sales_invoices", "payment_terms", "TEXT NOT NULL DEFAULT ''")
    add_col("sales_invoices", "commercial_reference", "TEXT NOT NULL DEFAULT ''")
    add_col("sales_invoices", "template_key", "TEXT NOT NULL DEFAULT 'classic'")
    add_col("sales_invoices", "representation_snapshot", "TEXT NOT NULL DEFAULT ''")
    add_col("sales_invoices", "sales_dispatch_id", "TEXT")
    add_col("sales_invoice_lines", "base_discount_amount_cents", "INTEGER NOT NULL DEFAULT 0")
    add_col("sales_invoice_lines", "sales_dispatch_line_id", "TEXT")
    add_col("sales_dispatch_lines", "invoiced_quantity", "TEXT NOT NULL DEFAULT '0'")
    add_col("sales_credit_notes", "fiscal_status", "TEXT NOT NULL DEFAULT 'not_applicable'")

    # --- permisos granulares independientes (override por usuario) ---
    conn.execute("""CREATE TABLE IF NOT EXISTS sales_permission_grants (
        user_id TEXT NOT NULL,
        permission TEXT NOT NULL,
        allowed INTEGER NOT NULL CHECK(allowed IN (0,1)),
        updated_by TEXT NOT NULL DEFAULT '',
        updated_at TEXT NOT NULL,
        PRIMARY KEY (user_id, permission))""")

    conn.execute("CREATE INDEX IF NOT EXISTS idx_sinvoice_document_status "
                 "ON sales_invoices(document_status)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_sinvoice_fiscal_status "
                 "ON sales_invoices(fiscal_status)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_sinvoice_dispatch "
                 "ON sales_invoices(sales_dispatch_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_sinvoicel_dispatchline "
                 "ON sales_invoice_lines(sales_dispatch_line_id)")

    # backfill de lineas existentes: el descuento previo era solo de linea
    conn.execute("UPDATE sales_invoice_lines SET base_discount_amount_cents=discount_amount_cents "
                 "WHERE COALESCE(base_discount_amount_cents,0)=0 AND discount_amount_cents<>0")
    # dimensiones historicas derivadas de los estados v10 (sin tocar saldos)
    conn.execute(
        "UPDATE sales_invoices SET document_status = CASE "
        "WHEN status='draft' THEN 'draft' "
        "WHEN COALESCE(voided_at,'')<>'' THEN 'voided' ELSE 'issued' END "
        "WHERE document_status='draft' AND status<>'draft'")
    conn.execute(
        "UPDATE sales_invoices SET fiscal_status = CASE "
        "WHEN document_status='issued' AND fiscal_document_number<>'' THEN 'pending' "
        "WHEN document_status='voided' AND fiscal_document_number<>'' THEN 'cancelled' "
        "ELSE 'not_applicable' END")
    conn.execute(
        "UPDATE sales_credit_notes SET fiscal_status = CASE "
        "WHEN status='issued' AND fiscal_document_number<>'' THEN 'pending' "
        "WHEN status='voided' AND fiscal_document_number<>'' THEN 'cancelled' "
        "ELSE 'not_applicable' END")

    # snapshot de representacion para facturas ya emitidas (historico)
    try:
        _sales_backfill_invoice_representations(conn)
    except Exception as e:
        # no bloquear la migracion por un tenant con datos atipicos; el
        # endpoint de representacion sigue siendo capaz de reconstruirlo.
        print("ERP: aviso backfill representaciones facturas: %s" % (e,), flush=True)


PRODUCT_IMAGE_MAX_BYTES = 4 * 1024 * 1024
PRODUCT_IMAGE_MAX_COUNT = 10
PRODUCT_IMAGE_BODY_MAX = 6 * 1024 * 1024
PRODUCT_IMAGE_MAX_SIDE = 12000
PRODUCT_IMAGE_MAX_PIXELS = 40_000_000  # 40 MP (p. ej. 8000x5000)
PRODUCT_IMAGE_FILE_RE = re.compile(r"^pimg_[a-f0-9]+\.(jpg|png|webp)$")
PRODUCT_IMAGE_TMP_RE = re.compile(r"^pimg_[a-f0-9]+\.(jpg|png|webp)\.tmp$")
PRODUCT_IMAGE_MIMES = {".jpg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}
PRODUCT_IMAGE_FORMATS = {"JPEG": (".jpg", "image/jpeg"),
                         "PNG": (".png", "image/png"),
                         "WEBP": (".webp", "image/webp")}


def _cat_now():
    """ISO UTC con microsegundos para control de concurrencia (updated_at)."""
    return _datetime.now(_timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")


def _cat_decimal(value, allow_zero=False):
    """Decimal exacto desde string/int/float JSON; rechaza bool, no finitos,
    negativos (salvo allow_zero para cantidades 0), precision/scale absurdos."""
    if value is None or isinstance(value, bool) or isinstance(value, (list, dict)):
        return None
    try:
        d = Decimal(str(value).strip())
    except (InvalidOperation, ValueError, ArithmeticError):
        return None
    if not d.is_finite():
        return None
    if d < 0 or (d == 0 and not allow_zero):
        return None
    _sign, digits, exp = d.as_tuple()
    if abs(exp) > 12 or len(digits) > 20:
        return None
    return d


def _cat_decimal_str(d):
    if d == 0:
        return "0"
    s = format(d.normalize(), "f")
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return s or "0"


def _cat_fraction_decimal_str(q):
    """Decimal exacto terminante de un Fraction >= 0, o None si es periodico.

    No redondea: si el denominador reducido solo tiene factores 2 y 5,
    construye todos sus digitos decimales exactos; en cualquier otro caso
    devuelve None para que el llamador use la representacion racional."""
    if q == 0:
        return "0"
    num, den = q.numerator, q.denominator
    if num < 0:
        return None
    x = den
    twos = fives = 0
    while x % 2 == 0:
        x //= 2
        twos += 1
    while x % 5 == 0:
        x //= 5
        fives += 1
    if x != 1:
        return None
    scale = max(twos, fives)
    scaled = num * (10 ** scale) // den
    out = str(scaled)
    if scale:
        out = out.rjust(scale + 1, "0")
        out = out[:-scale] + "." + out[-scale:]
        out = out.rstrip("0").rstrip(".")
    return out or "0"


def _cat_fraction_rational_str(q):
    return "%d/%d" % (q.numerator, q.denominator)


def _cat_date(value):
    """'' (abierto) o fecha ISO YYYY-MM-DD valida; None si invalida."""
    s = clean_str(value, 10)
    if not s:
        return ""
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", s):
        return None
    try:
        _date.fromisoformat(s)
    except ValueError:
        return None
    return s


def _cat_ranges_overlap(af, at, bf, bt):
    """Vigencias semiabiertas [from, to): from vacio = -inf, to vacio = +inf."""
    if at and bf and at <= bf:
        return False
    if bt and af and bt <= af:
        return False
    return True


def _cat_attrs_canon(value):
    """Atributos de variante: objeto JSON plano clave->texto (1..12 claves,
    claves/valores no vacios). Devuelve JSON canonico (claves ordenadas)."""
    if value is None:
        return "{}"
    if not isinstance(value, dict) or len(value) == 0 or len(value) > 12:
        return None
    out = {}
    for k, v in value.items():
        if not isinstance(k, str) or not isinstance(v, str):
            return None
        kk = k.strip()
        vv = v.strip()
        if not kk or len(kk) > 40 or not vv or len(vv) > 80:
            return None
        if kk in out:
            return None
        out[kk] = vv
    return json.dumps(out, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _cat_price_cents(value):
    """Precio en unidades menores: entero JSON no negativo (prohibido float/bool)."""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if value >= 0 else None


def _cat_category_public(r):
    return {"id": r["id"], "name": r["name"], "description": r["description"],
            "parent_id": r["parent_id"] or "", "active": bool(r["active"]),
            "created_by": r["created_by"], "created_at": r["created_at"], "updated_at": r["updated_at"]}


def _cat_unit_public(r):
    return {"id": r["id"], "code": r["code"], "name": r["name"], "dimension": r["dimension"],
            "factor_to_base": r["factor_to_base"], "active": bool(r["active"]),
            "created_by": r["created_by"], "created_at": r["created_at"], "updated_at": r["updated_at"]}


def _cat_pricelist_public(r):
    return {"id": r["id"], "name": r["name"], "description": r["description"],
            "active": bool(r["active"]), "is_default": bool(r["is_default"]),
            "created_by": r["created_by"], "created_at": r["created_at"], "updated_at": r["updated_at"]}


def _cat_variant_public(r):
    try:
        attrs = json.loads(r["attributes_json"] or "{}")
        if not isinstance(attrs, dict):
            attrs = {}
    except Exception:
        attrs = {}
    return {"id": r["id"], "product_id": r["product_id"], "name": r["name"],
            "sku": r["sku"], "barcode": r["barcode"], "attributes": attrs,
            "is_default": bool(r["is_default"]), "active": bool(r["active"]),
            "created_at": r["created_at"], "updated_at": r["updated_at"]}


def _cat_price_public(r):
    d = {"id": r["id"], "variant_id": r["variant_id"], "price_list_id": r["price_list_id"],
         "price_cents": r["price_cents"], "valid_from": r["valid_from"], "valid_to": r["valid_to"],
         "active": bool(r["active"]), "created_by": r["created_by"],
         "created_at": r["created_at"], "updated_at": r["updated_at"]}
    keys = set(r.keys()) if hasattr(r, "keys") else set()
    if "list_name" in keys:
        d["list_name"] = r["list_name"]
    if "list_is_default" in keys:
        d["list_is_default"] = bool(r["list_is_default"])
    if "list_active" in keys:
        d["list_active"] = bool(r["list_active"])
    return d


def _cat_product_public(r):
    return {"id": r["id"], "name": r["name"], "description": r["description"], "code": r["code"],
            "type": r["type"], "category_id": r["category_id"] or "", "unit_id": r["unit_id"],
            "active": bool(r["active"]), "created_by": r["created_by"],
            "created_at": r["created_at"], "updated_at": r["updated_at"]}


def _cat_image_public(r):
    return {"id": r["id"], "product_id": r["product_id"],
            "url": APP_PREFIX + "/api/products/images/" + r["id"] + "/content",
            "mime": r["mime"], "size_bytes": r["size_bytes"],
            "original_name": r["original_name"], "is_primary": bool(r["is_primary"]),
            "sort_order": r["sort_order"], "created_by": r["created_by"],
            "created_at": r["created_at"], "updated_at": r["updated_at"]}


def _cat_product_images(conn, pid):
    rows = conn.execute(
        "SELECT * FROM product_images WHERE product_id=? "
        "ORDER BY is_primary DESC, sort_order ASC, created_at ASC, id ASC", (pid,)).fetchall()
    imgs = [_cat_image_public(r) for r in rows]
    primary = next((im for im in imgs if im["is_primary"]), imgs[0] if imgs else None)
    return imgs, primary


def _cat_decode_image(data_url):
    """Valida data URL base64 y decodifica realmente la imagen (JPG/PNG/WebP).

    No confia en el MIME ni en el nombre enviados por el navegador: el formato
    almacenado se determina con Pillow (firma + decodificacion completa). El
    MIME declarado en la data URL solo se contrasta con el formato detectado.
    Rechaza truncados/malformados, dimensiones/pixeles excesivos y tamano >4MB.
    Devuelve (raw, extension, error); error None si es valida."""
    if not isinstance(data_url, str):
        return None, None, "imagen invalida (usa JPG, PNG o WebP en data URL base64)"
    m = re.match(r"^data:(image/(?:jpeg|png|webp));base64,([A-Za-z0-9+/=\s]+)$", data_url.strip(), re.S)
    if not m:
        return None, None, "imagen invalida (usa JPG, PNG o WebP en data URL base64)"
    import base64 as _b64
    try:
        raw = _b64.b64decode(re.sub(r"\s+", "", m.group(2)), validate=True)
    except Exception:
        return None, None, "imagen invalida (base64 incorrecto)"
    if not raw:
        return None, None, "imagen invalida (archivo vacio)"
    if len(raw) > PRODUCT_IMAGE_MAX_BYTES:
        return None, None, "la imagen supera el maximo de 4 MB"
    declared_mime = m.group(1).lower()
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", _PILImage.DecompressionBombWarning)
            with _PILImage.open(BytesIO(raw)) as im:
                fmt = (im.format or "").upper()
                if fmt not in PRODUCT_IMAGE_FORMATS:
                    return None, None, "formato de imagen no soportado (usa JPG, PNG o WebP)"
                ext, mime = PRODUCT_IMAGE_FORMATS[fmt]
                if declared_mime != mime:
                    return None, None, "el tipo declarado no coincide con el contenido de la imagen"
                w, h = im.size
                if (w <= 0 or h <= 0 or w > PRODUCT_IMAGE_MAX_SIDE or h > PRODUCT_IMAGE_MAX_SIDE
                        or w * h > PRODUCT_IMAGE_MAX_PIXELS):
                    return None, None, ("dimensiones de imagen no permitidas (max. %d px por lado y %d megapixeles)"
                                        % (PRODUCT_IMAGE_MAX_SIDE, PRODUCT_IMAGE_MAX_PIXELS // 1_000_000))
                im.verify()
            # verify() consume el parser: reabrir y decodificar todos los pixeles.
            with warnings.catch_warnings():
                warnings.simplefilter("error", _PILImage.DecompressionBombWarning)
                with _PILImage.open(BytesIO(raw)) as im2:
                    fmt2 = (im2.format or "").upper()
                    if fmt2 != fmt:
                        return None, None, "imagen invalida o danada (no se pudo decodificar completa)"
                    w2, h2 = im2.size
                    if (w2 != w or h2 != h or w2 <= 0 or h2 <= 0
                            or w2 > PRODUCT_IMAGE_MAX_SIDE or h2 > PRODUCT_IMAGE_MAX_SIDE
                            or w2 * h2 > PRODUCT_IMAGE_MAX_PIXELS):
                        return None, None, "imagen invalida o danada (no se pudo decodificar completa)"
                    im2.load()
    except (_PILUnidentifiedImageError, _PILImage.DecompressionBombError,
            _PILImage.DecompressionBombWarning, OSError, ValueError, SyntaxError):
        return None, None, "imagen invalida o danada (no se pudo decodificar completa)"
    except Exception:
        return None, None, "imagen invalida o danada (no se pudo decodificar completa)"
    return raw, ext, None


def _cat_image_name(value, ext):
    s = os.path.basename(str(value or "").replace("\\", "/")).strip()
    s = re.sub(r"[\x00-\x1f\x7f]+", " ", s).strip()
    return clean_str(s, 160) or ("imagen" + ext)


def _cat_products_dir(cid):
    if not cid or not re.match(r"^[A-Za-z0-9_-]+$", str(cid)):
        return None
    return os.path.join(BASE, "uploads", str(cid), "products")


def _cat_image_path(cid, filename):
    d = _cat_products_dir(cid)
    if not d or not PRODUCT_IMAGE_FILE_RE.match(str(filename or "")):
        return None
    return os.path.join(d, filename)


def _cat_save_image_file(path, raw):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    try:
        with open(tmp, "wb") as fh:
            fh.write(raw)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _cat_cleanup_orphan_images(conn, cid):
    """Detecta y recupera (elimina) archivos huerfanos del tenant.

    Solo considera archivos regulares con nombre de imagen/temporal dentro de
    uploads/<cid>/products/; NUNCA borra un archivo cuyo filename siga en
    product_images ni sale del directorio del tenant. Se invoca dentro de la
    transaccion de mutaciones de imagen o en la inicializacion del tenant para
    evitar carreras con subidas en curso. Devuelve {removed, failed}."""
    d = _cat_products_dir(cid)
    if not d or not os.path.isdir(d):
        return {"removed": [], "failed": []}
    try:
        known = {r["filename"] for r in conn.execute("SELECT filename FROM product_images").fetchall()}
    except sqlite3.Error:
        return {"removed": [], "failed": []}
    removed, failed = [], []
    try:
        names = sorted(os.listdir(d))
    except OSError:
        return {"removed": [], "failed": []}
    for name in names:
        if name in known:
            continue
        if not (PRODUCT_IMAGE_FILE_RE.match(name) or PRODUCT_IMAGE_TMP_RE.match(name)):
            continue
        fpath = os.path.join(d, name)
        try:
            st = os.lstat(fpath)
        except OSError:
            continue
        if not stat.S_ISREG(st.st_mode):
            continue
        try:
            os.unlink(fpath)
            removed.append(name)
        except OSError:
            failed.append(name)
    return {"removed": removed, "failed": failed}


def _cat_delete_image(conn, cid, pid, iid):
    """Elimina una imagen (archivo + fila) manteniendo integridad.

    Primero valida y elimina el archivo fisico (sin tocar otras rutas/tenants)
    dentro de la transaccion; si el unlink falla se revierte y no se borra el
    registro. Si el DELETE/commit en SQLite falla despues, restaura el archivo
    desde una copia en memoria (<=4MB) antes de devolver error. Devuelve
    (resultado, error) donde error es None o {status, error}."""
    try:
        conn.execute("BEGIN IMMEDIATE")
    except sqlite3.OperationalError:
        try:
            conn.rollback()
        except Exception:
            pass
        return None, {"status": 500, "error": "no se pudo iniciar la transaccion; la imagen no fue eliminada"}
    row = conn.execute("SELECT * FROM product_images WHERE id=? AND product_id=?", (iid, pid)).fetchone()
    if not row:
        conn.rollback()
        return None, {"status": 404, "error": "imagen no encontrada"}
    fpath = _cat_image_path(cid, row["filename"])
    if not fpath:
        conn.rollback()
        return None, {"status": 500, "error": "ruta de imagen invalida; la imagen no fue eliminada"}
    try:
        st = os.lstat(fpath)
    except FileNotFoundError:
        st = None
    except OSError:
        conn.rollback()
        return None, {"status": 500, "error": "no se pudo acceder al archivo de imagen; la imagen no fue eliminada"}
    file_existed = False
    raw_backup = None
    if st is not None:
        if not stat.S_ISREG(st.st_mode):
            conn.rollback()
            return None, {"status": 500, "error": "el archivo de imagen no es regular; la imagen no fue eliminada"}
        try:
            with open(fpath, "rb") as fh:
                raw_backup = fh.read(PRODUCT_IMAGE_MAX_BYTES + 1)
            if len(raw_backup) > PRODUCT_IMAGE_MAX_BYTES:
                raise OSError("archivo de imagen alterado (excede el limite)")
        except OSError:
            conn.rollback()
            return None, {"status": 500, "error": "no se pudo leer el archivo de imagen; la imagen no fue eliminada"}
        try:
            os.unlink(fpath)
            file_existed = True
        except OSError:
            conn.rollback()
            return None, {"status": 500, "error": "no se pudo eliminar el archivo de imagen; la imagen no fue eliminada"}
    try:
        was_primary = bool(row["is_primary"])
        ts = _cat_now()
        conn.execute("DELETE FROM product_images WHERE id=?", (iid,))
        promoted_id = ""
        if was_primary:
            nxt = conn.execute(
                "SELECT id FROM product_images WHERE product_id=? "
                "ORDER BY sort_order ASC, created_at ASC, id ASC LIMIT 1", (pid,)).fetchone()
            if nxt:
                conn.execute("UPDATE product_images SET is_primary=1, updated_at=? WHERE id=?",
                             (ts, nxt["id"]))
                promoted_id = nxt["id"]
        conn.execute("UPDATE products SET updated_at=? WHERE id=?", (ts, pid))
        try:
            _cat_cleanup_orphan_images(conn, cid)
        except Exception:
            pass
        conn.commit()
    except Exception:
        conn.rollback()
        if file_existed and raw_backup is not None:
            try:
                _cat_save_image_file(fpath, raw_backup)
            except Exception as e:
                print("ERP: no se pudo restaurar archivo de imagen %s tras fallo de BD: %s"
                      % (fpath, e), flush=True)
                return None, {"status": 500, "error": "no se pudo completar la eliminacion ni restaurar el archivo; revise uploads"}
        return None, {"status": 500, "error": "no se pudo completar la eliminacion; la imagen no fue eliminada"}
    return {"row": row, "was_primary": was_primary, "promoted": promoted_id, "path": fpath}, None


def _cat_product_detail(conn, pid):
    row = conn.execute("SELECT * FROM products WHERE id=?", (pid,)).fetchone()
    if row is None:
        return None
    d = _cat_product_public(row)
    if d["category_id"]:
        c = conn.execute("SELECT * FROM product_categories WHERE id=?", (d["category_id"],)).fetchone()
        d["category"] = _cat_category_public(c) if c else None
    else:
        d["category"] = None
    u = conn.execute("SELECT * FROM units_of_measure WHERE id=?", (d["unit_id"],)).fetchone()
    d["unit"] = _cat_unit_public(u) if u else None
    d["images"], d["primary_image"] = _cat_product_images(conn, pid)
    variants = []
    for v in conn.execute("SELECT * FROM product_variants WHERE product_id=? "
                          "ORDER BY is_default DESC, name COLLATE NOCASE, id", (pid,)).fetchall():
        vd = _cat_variant_public(v)
        prices = conn.execute(
            "SELECT pp.*, pl.name AS list_name, pl.is_default AS list_is_default, pl.active AS list_active "
            "FROM product_prices pp JOIN price_lists pl ON pl.id=pp.price_list_id "
            "WHERE pp.variant_id=? ORDER BY pl.name COLLATE NOCASE, pp.valid_from, pp.id", (v["id"],)).fetchall()
        vd["prices"] = [_cat_price_public(p) for p in prices]
        variants.append(vd)
    d["variants"] = variants
    return d


def _cat_category_descendants(conn, root_id):
    out = [root_id]
    frontier = [root_id]
    while frontier:
        marks = ",".join("?" * len(frontier))
        nxt = [r[0] for r in conn.execute(
            "SELECT id FROM product_categories WHERE parent_id IN (%s)" % marks, frontier).fetchall()]
        frontier = [x for x in nxt if x not in out]
        out.extend(frontier)
    return out


def _cat_price_overlap(conn, variant_id, price_list_id, vf, vt, exclude_id=""):
    rows = conn.execute(
        "SELECT id, valid_from, valid_to FROM product_prices "
        "WHERE variant_id=? AND price_list_id=? AND active=1 AND id<>?",
        (variant_id, price_list_id, exclude_id)).fetchall()
    for r in rows:
        if _cat_ranges_overlap(vf, vt, r["valid_from"], r["valid_to"]):
            return r["id"]
    return None


def _cat_variant_detail(conn, vid):
    row = conn.execute("SELECT * FROM product_variants WHERE id=?", (vid,)).fetchone()
    if row is None:
        return None
    d = _cat_variant_public(row)
    prices = conn.execute(
        "SELECT pp.*, pl.name AS list_name, pl.is_default AS list_is_default, pl.active AS list_active "
        "FROM product_prices pp JOIN price_lists pl ON pl.id=pp.price_list_id "
        "WHERE pp.variant_id=? ORDER BY pl.name COLLATE NOCASE, pp.valid_from, pp.id", (vid,)).fetchall()
    d["prices"] = [_cat_price_public(p) for p in prices]
    return d



class _InvError(Exception):
    """Error de dominio de inventario con status HTTP, codigo y detalles."""

    def __init__(self, status, message, code="", details=None):
        super().__init__(message)
        self.status = status
        self.message = message
        self.code = code
        self.details = details


INV_MANUAL_TYPES = ("in", "out", "adjustment", "return")
INV_MOVEMENT_TYPES = ("in", "out", "adjustment", "return", "transfer_out", "transfer_in",
                      "count_adjustment", "reservation_out")
INV_RESERVATION_STATUSES = ("active", "released", "consumed")
INV_TRANSFER_STATUSES = ("draft", "confirmed", "cancelled")
INV_POSITIVE_TYPES = ("in", "return", "transfer_in")
INV_NEGATIVE_TYPES = ("out", "transfer_out", "reservation_out")


def _inv_decimal(value, allow_zero=False, allow_negative=False):
    """Decimal exacto para cantidades de inventario (sin float de calculo).

    Acepta numero JSON o texto decimal, rechaza bool/list/dict/NaN/Infinity,
    precisión/scale absurdos y (salvo indicacion) cero y negativos."""
    if value is None or isinstance(value, bool) or isinstance(value, (list, dict)):
        return None
    s = str(value).strip()
    if not s or len(s) > 40:
        return None
    try:
        d = Decimal(s)
    except (InvalidOperation, ValueError, ArithmeticError):
        return None
    if not d.is_finite():
        return None
    if d < 0 and not allow_negative:
        return None
    if d == 0 and not allow_zero:
        return None
    _sign, digits, exp = d.as_tuple()
    if abs(exp) > 10 or len(digits) > 20:
        return None
    return d


def _inv_str(d):
    if d == 0:
        return "0"
    s = format(d.normalize(), "f")
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return s or "0"


def _inv_dec(value):
    if value is None or value == "":
        return Decimal("0")
    return Decimal(str(value))


def _inv_add(a, b):
    with localcontext() as ctx:
        ctx.prec = 60
        return a + b


def _inv_sub(a, b):
    with localcontext() as ctx:
        ctx.prec = 60
        return a - b


def _inv_begin(conn):
    try:
        conn.execute("BEGIN IMMEDIATE")
    except sqlite3.OperationalError:
        try:
            conn.rollback()
        except Exception:
            pass
        raise _InvError(409, "no se pudo iniciar la transaccion de inventario; intenta de nuevo", "busy")


def _inv_allow_negative(conn):
    """Politica por tenant en settings (nunca variable global); por defecto false."""
    try:
        return str(get_setting(conn, "allow_negative_inventory", "0")).strip().lower() in ("1", "true", "yes")
    except Exception:
        return False


def _inv_warehouse_or_error(conn, user, wid, require_active=True):
    row = _org_warehouse_row(conn, wid)
    if row is None:
        raise _InvError(404, "almacen no encontrado")
    if require_active:
        brow = _org_branch_row(conn, row["branch_id"])
        if not row["active"] or brow is None or not brow["active"]:
            raise _InvError(400, "el almacen o su sucursal esta inactivo")
        if not _org_can_warehouse(conn, user, wid):
            raise _InvError(403, "sin acceso a este almacen", "warehouse_denied")
    else:
        if not _org_can_warehouse(conn, user, wid):
            raise _InvError(403, "sin acceso a este almacen", "warehouse_denied")
    return row


def _inv_warehouses_for(conn, user):
    """Almacenes operativos visibles para el usuario (admin ve todos los activos;
    member solo los asignados con sucursal activa)."""
    rows = conn.execute(
        "SELECT w.*, b.name AS branch_name, b.code AS branch_code FROM warehouses w "
        "JOIN branches b ON b.id=w.branch_id ORDER BY b.name COLLATE NOCASE, w.is_default DESC, "
        "w.name COLLATE NOCASE, w.id").fetchall()
    return [r for r in rows if _org_can_warehouse(conn, user, r["id"])]


def _inv_locations_for(conn, user, warehouse_id=""):
    """Ubicaciones activas visibles en almacenes operativos accesibles."""
    allowed = _inv_warehouses_for(conn, user)
    if warehouse_id:
        allowed = [w for w in allowed if w["id"] == warehouse_id]
    out = []
    for w in allowed:
        for loc in conn.execute(
                "SELECT * FROM warehouse_locations WHERE warehouse_id=? AND active=1 "
                "ORDER BY code, name, id", (w["id"],)).fetchall():
            out.append({"id": loc["id"], "warehouse_id": w["id"], "warehouse_name": w["name"],
                        "warehouse_code": w["code"], "branch_id": w["branch_id"],
                        "branch_name": w["branch_name"], "name": loc["name"], "code": loc["code"],
                        "active": bool(loc["active"]), "created_at": loc["created_at"],
                        "updated_at": loc["updated_at"]})
    return out


def _inv_location_public(loc):
    return {"id": loc["id"], "warehouse_id": loc["warehouse_id"], "name": loc["name"],
            "code": loc["code"], "active": bool(loc["active"])}


def _inv_warehouse_public(r):
    d = _warehouse_public(r)
    if "branch_name" in r.keys():
        d["branch_name"] = r["branch_name"]
    if "branch_code" in r.keys():
        d["branch_code"] = r["branch_code"]
    return d


def _inv_variant_or_error(conn, variant_id, active_required=True):
    vrow = conn.execute("SELECT * FROM product_variants WHERE id=?", (variant_id,)).fetchone()
    if not vrow:
        raise _InvError(404, "variante no encontrada")
    prow = conn.execute("SELECT * FROM products WHERE id=?", (vrow["product_id"],)).fetchone()
    if not prow:
        raise _InvError(404, "producto no encontrado")
    if prow["type"] != "product":
        raise _InvError(400, "los servicios no manejan inventario")
    if active_required and (not vrow["active"] or not prow["active"]):
        raise _InvError(400, "el producto o la variante esta inactiva")
    return vrow, prow


def _inv_location_or_error(conn, loc_id, wid, require_active=True):
    if not loc_id:
        return None
    row = _org_location_row(conn, loc_id)
    if not row:
        raise _InvError(404, "ubicacion no encontrada")
    if row["warehouse_id"] != wid:
        raise _InvError(400, "la ubicacion no pertenece al almacen indicado")
    if require_active and not row["active"]:
        raise _InvError(400, "la ubicacion esta inactiva")
    return row


def _inv_balance_line(conn, variant_id, warehouse_id, location_id=None):
    loc = location_id or ""
    return conn.execute(
        "SELECT * FROM stock_balances WHERE variant_id=? AND warehouse_id=? AND location_id=?",
        (variant_id, warehouse_id, loc)).fetchone()


def _inv_balance_qty(conn, variant_id, warehouse_id, location_id=None):
    row = _inv_balance_line(conn, variant_id, warehouse_id, location_id)
    return _inv_dec(row["quantity"]) if row else Decimal("0")


def _inv_reserved_qty(conn, variant_id, warehouse_id, location_id=None, all_locations=False):
    with localcontext() as ctx:
        ctx.prec = 60
        total = Decimal("0")
        if all_locations:
            rows = conn.execute(
                "SELECT quantity FROM stock_reservations "
                "WHERE variant_id=? AND warehouse_id=? AND status='active'",
                (variant_id, warehouse_id)).fetchall()
        else:
            rows = conn.execute(
                "SELECT quantity FROM stock_reservations "
                "WHERE variant_id=? AND warehouse_id=? AND COALESCE(location_id,'')=? AND status='active'",
                (variant_id, warehouse_id, location_id or "")).fetchall()
        for row in rows:
            total += _inv_dec(row["quantity"])
        return total


def _inv_capture_reference(conn, variant_id, warehouse_id, location_id=None):
    """Captura saldo + marca de historial (max rowid) del bucket en este instante.

    Debe llamarse dentro de la transaccion que crea/edita la linea de conteo."""
    loc = location_id or ""
    bal = _inv_balance_qty(conn, variant_id, warehouse_id, loc)
    mx = conn.execute(
        "SELECT COALESCE(MAX(rowid),0) FROM stock_movements "
        "WHERE variant_id=? AND warehouse_id=? AND COALESCE(location_id,'')=?",
        (variant_id, warehouse_id, loc)).fetchone()[0]
    return _inv_str(bal), int(mx or 0), _cat_now()


def _inv_subsequent_movements(conn, variant_id, warehouse_id, location_id, reference_rowid):
    rows = conn.execute(
        "SELECT id,rowid,movement_type,quantity,reason,source_type,source_id,created_at "
        "FROM stock_movements WHERE variant_id=? AND warehouse_id=? AND COALESCE(location_id,'')=? "
        "AND rowid>? ORDER BY rowid",
        (variant_id, warehouse_id, location_id or "", int(reference_rowid or 0))).fetchall()
    return [{"id": r["id"], "movement_type": r["movement_type"], "type": r["movement_type"],
             "quantity": r["quantity"], "reason": r["reason"], "source_type": r["source_type"],
             "source_id": r["source_id"], "created_at": r["created_at"]} for r in rows]


def _inv_apply_movement(conn, *, variant_id, product_id, warehouse_id, movement_type,
                        quantity, reason="", source_type="", source_id="", location_id=None,
                        lot_code="", serial_code="", created_by="", created_at=None,
                        consume_reservation_id=None):
    """UNICA funcion que aplica un movimiento fisico y proyecta el saldo del bucket.

    Bucket = variante x almacen x ubicacion (sin ubicacion = bucket ''). No hace
    commit: el llamador controla la transaccion (BEGIN IMMEDIATE). Valida signo,
    protege las reservas activas del bucket: ninguna salida/ajuste/transferencia
    puede reducir la existencia fisica por debajo de las reservas activas
    (physical_after - active_reserved_after >= 0). La UNICA excepcion es el
    consumo de una reserva (consume_reservation_id), que reduce en la misma
    transaccion la existencia y esa reserva activa; las demas reservas siguen
    protegidas. Respeta allow_negative_inventory solo cuando no hay reservas
    activas comprometidas; rechaza con 409 insufficient_available si afecta
    reservas y con 409 insufficient_stock si la politica prohibe negativos.
    Inserta la fila inmutable y devuelve (movement_id, balance_qty)."""
    if movement_type not in INV_MOVEMENT_TYPES:
        raise _InvError(400, "tipo de movimiento invalido")
    q = quantity if isinstance(quantity, Decimal) else _inv_decimal(quantity, allow_negative=True)
    if q is None or q == 0:
        raise _InvError(400, "cantidad invalida (decimal distinto de cero)")
    if movement_type in INV_POSITIVE_TYPES and q <= 0:
        raise _InvError(400, "este movimiento requiere cantidad positiva")
    if movement_type in INV_NEGATIVE_TYPES and q >= 0:
        raise _InvError(400, "este movimiento requiere cantidad negativa")
    if consume_reservation_id and movement_type != "reservation_out":
        raise _InvError(400, "solo el consumo de reserva puede ignorar su propia reserva activa")
    loc_ref = location_id or None
    current = _inv_balance_qty(conn, variant_id, warehouse_id, loc_ref)
    with localcontext() as ctx:
        ctx.prec = 60
        new_qty = current + q
    reserved_after = _inv_reserved_qty(conn, variant_id, warehouse_id, loc_ref)
    if consume_reservation_id:
        rr = conn.execute("SELECT * FROM stock_reservations WHERE id=?",
                          (consume_reservation_id,)).fetchone()
        if not rr or rr["status"] != "active":
            raise _InvError(409, "la reserva a consumir ya no esta activa", "reservation_not_active")
        if (rr["variant_id"] != variant_id or rr["warehouse_id"] != warehouse_id
                or (rr["location_id"] or "") != (loc_ref or "")):
            raise _InvError(400, "la reserva no corresponde al bucket del movimiento")
        reserved_after = _inv_sub(reserved_after, _inv_dec(rr["quantity"]))
    if q < 0 and reserved_after > 0 and new_qty < reserved_after:
        available_after = _inv_sub(new_qty, reserved_after)
        raise _InvError(
            409,
            "stock disponible insuficiente: la operacion consumiria reservas activas "
            "(existencia resultante %s, reservado %s, disponible %s); libera o consume "
            "las reservas o corrige la cantidad" % (_inv_str(new_qty), _inv_str(reserved_after),
                                                    _inv_str(available_after)),
            "insufficient_available",
            {"physical_after": _inv_str(new_qty), "reserved_after": _inv_str(reserved_after),
             "available_after": _inv_str(available_after)})
    if new_qty < 0 and not _inv_allow_negative(conn):
        raise _InvError(409, "stock insuficiente en el almacen/ubicacion", "insufficient_stock")
    ts = created_at or _cat_now()
    mid = new_id("stmov_")
    conn.execute(
        "INSERT INTO stock_movements (id,variant_id,product_id,warehouse_id,location_id,"
        "movement_type,quantity,reason,source_type,source_id,lot_code,serial_code,created_by,created_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (mid, variant_id, product_id, warehouse_id, loc_ref, movement_type, _inv_str(q),
         clean_str(reason, 300), clean_str(source_type, 40), clean_str(source_id, 80),
         clean_str(lot_code, 80), clean_str(serial_code, 80), created_by or "", ts))
    row = _inv_balance_line(conn, variant_id, warehouse_id, loc_ref)
    loc_bucket = loc_ref or ""
    if row:
        conn.execute("UPDATE stock_balances SET quantity=?, lot_code=?, serial_code=?, updated_at=? "
                     "WHERE variant_id=? AND warehouse_id=? AND location_id=?",
                     (_inv_str(new_qty), clean_str(lot_code, 80) or row["lot_code"],
                      clean_str(serial_code, 80) or row["serial_code"], ts,
                      variant_id, warehouse_id, loc_bucket))
    else:
        conn.execute("INSERT INTO stock_balances (variant_id,warehouse_id,location_id,quantity,lot_code,serial_code,updated_at) "
                     "VALUES (?,?,?,?,?,?,?)",
                     (variant_id, warehouse_id, loc_bucket, _inv_str(new_qty), clean_str(lot_code, 80),
                      clean_str(serial_code, 80), ts))
    return mid, new_qty


def _inv_movement_public(r):
    keys = set(r.keys()) if hasattr(r, "keys") else set()
    d = {"id": r["id"], "variant_id": r["variant_id"], "product_id": r["product_id"],
         "warehouse_id": r["warehouse_id"], "location_id": r["location_id"] or "",
         "movement_type": r["movement_type"], "type": r["movement_type"],
         "quantity": r["quantity"], "quantity_signed": r["quantity"], "reason": r["reason"],
         "source_type": r["source_type"], "source_id": r["source_id"],
         "lot_code": r["lot_code"], "serial_code": r["serial_code"],
         "created_by": r["created_by"], "created_at": r["created_at"]}
    for k in ("product_name", "product_code", "variant_name", "variant_sku", "warehouse_name",
              "warehouse_code", "branch_name", "location_name", "unit_code"):
        if k in keys:
            d[k] = r[k] or ""
    return d


def _inv_movement_select():
    return ("SELECT m.*, p.name AS product_name, p.code AS product_code, "
            "v.name AS variant_name, v.sku AS variant_sku, w.name AS warehouse_name, "
            "w.code AS warehouse_code, b.name AS branch_name, l.name AS location_name, "
            "u.code AS unit_code FROM stock_movements m "
            "JOIN products p ON p.id=m.product_id "
            "JOIN product_variants v ON v.id=m.variant_id "
            "JOIN warehouses w ON w.id=m.warehouse_id "
            "JOIN branches b ON b.id=w.branch_id "
            "JOIN units_of_measure u ON u.id=p.unit_id "
            "LEFT JOIN warehouse_locations l ON l.id=m.location_id ")


def _inv_movement_detail(conn, mid):
    row = conn.execute(_inv_movement_select() + "WHERE m.id=?", (mid,)).fetchone()
    return _inv_movement_public(row) if row else None


def _inv_balance_public(conn, r, aggregate=False):
    keys = set(r.keys())
    loc_id = (r["location_id"] if "location_id" in keys else "") or ""
    if aggregate:
        reserved = _inv_reserved_qty(conn, r["variant_id"], r["warehouse_id"], all_locations=True)
    else:
        reserved = _inv_reserved_qty(conn, r["variant_id"], r["warehouse_id"], loc_id)
    qty = _inv_dec(r["quantity"])
    available = _inv_sub(qty, reserved)
    d = {"variant_id": r["variant_id"], "product_id": r["product_id"],
         "warehouse_id": r["warehouse_id"], "location_id": loc_id,
         "quantity": r["quantity"], "on_hand": r["quantity"],
         "reserved": _inv_str(reserved), "reserved_quantity": _inv_str(reserved),
         "available": _inv_str(available), "available_quantity": _inv_str(available),
         "updated_at": r["updated_at"],
         "lot_code": r["lot_code"] if "lot_code" in keys else "",
         "serial_code": r["serial_code"] if "serial_code" in keys else ""}
    for k in ("product_name", "product_code", "variant_name", "variant_sku", "unit_code",
              "warehouse_name", "warehouse_code", "branch_id", "branch_name", "location_name", "locations_count"):
        if k in keys:
            d[k] = r[k] or ""
    if not aggregate:
        d["location_name"] = (r["location_name"] if "location_name" in keys else "") or ""
    return d


def _inv_balance_select():
    return ("SELECT sb.*, p.id AS product_id, p.name AS product_name, p.code AS product_code, "
            "v.name AS variant_name, v.sku AS variant_sku, w.name AS warehouse_name, "
            "w.code AS warehouse_code, b.id AS branch_id, b.name AS branch_name, u.code AS unit_code, "
            "l.name AS location_name FROM stock_balances sb "
            "JOIN product_variants v ON v.id=sb.variant_id "
            "JOIN products p ON p.id=v.product_id "
            "JOIN warehouses w ON w.id=sb.warehouse_id "
            "JOIN branches b ON b.id=w.branch_id "
            "JOIN units_of_measure u ON u.id=p.unit_id "
            "LEFT JOIN warehouse_locations l ON l.id=sb.location_id ")


def _inv_balance_detail(conn, variant_id, warehouse_id, location_id=None):
    loc = location_id or ""
    row = conn.execute(_inv_balance_select() + "WHERE sb.variant_id=? AND sb.warehouse_id=? AND sb.location_id=?",
                       (variant_id, warehouse_id, loc)).fetchone()
    if not row:
        loc_name = ""
        if loc:
            lr = _org_location_row(conn, loc)
            loc_name = lr["name"] if lr else ""
        return {"variant_id": variant_id, "warehouse_id": warehouse_id, "location_id": loc,
                "location_name": loc_name, "product_id": "", "branch_id": "", "branch_name": "",
                "quantity": "0", "on_hand": "0", "reserved": "0", "reserved_quantity": "0",
                "available": "0", "available_quantity": "0", "updated_at": "",
                "lot_code": "", "serial_code": ""}
    return _inv_balance_public(conn, row)


def _inv_reservation_select():
    return ("SELECT r.*, p.id AS product_id, p.name AS product_name, p.code AS product_code, "
            "v.name AS variant_name, v.sku AS variant_sku, w.name AS warehouse_name, "
            "w.code AS warehouse_code, b.name AS branch_name, u.code AS unit_code, "
            "l.name AS location_name FROM stock_reservations r "
            "JOIN product_variants v ON v.id=r.variant_id "
            "JOIN products p ON p.id=v.product_id "
            "JOIN warehouses w ON w.id=r.warehouse_id "
            "JOIN branches b ON b.id=w.branch_id "
            "JOIN units_of_measure u ON u.id=p.unit_id "
            "LEFT JOIN warehouse_locations l ON l.id=r.location_id ")


def _inv_reservation_public(r):
    keys = set(r.keys())
    d = {"id": r["id"], "variant_id": r["variant_id"], "warehouse_id": r["warehouse_id"],
         "location_id": (r["location_id"] if "location_id" in keys else "") or "",
         "quantity": r["quantity"], "status": r["status"], "source_type": r["source_type"],
         "source_id": r["source_id"], "reason": r["reason"], "created_by": r["created_by"],
         "created_at": r["created_at"], "updated_at": r["updated_at"],
         "released_at": r["released_at"], "consumed_at": r["consumed_at"],
         "consumed_movement_id": r["consumed_movement_id"] or ""}
    for k in ("product_id", "product_name", "product_code", "variant_name", "variant_sku",
              "warehouse_name", "warehouse_code", "branch_name", "unit_code", "location_name"):
        if k in keys:
            d[k] = r[k] or ""
    return d


def _inv_reservation_detail(conn, rid):
    row = conn.execute(_inv_reservation_select() + "WHERE r.id=?", (rid,)).fetchone()
    return _inv_reservation_public(row) if row else None


def _inv_transfer_select():
    return ("SELECT t.*, wo.name AS origin_warehouse_name, wo.code AS origin_warehouse_code, "
            "wd.name AS destination_warehouse_name, wd.code AS destination_warehouse_code, "
            "(SELECT COUNT(*) FROM stock_transfer_lines sl WHERE sl.transfer_id=t.id) AS lines_count, "
            "bo.name AS origin_branch_name, bd.name AS destination_branch_name, "
            "lo.name AS origin_location_name, ld.name AS destination_location_name "
            "FROM stock_transfers t "
            "JOIN warehouses wo ON wo.id=t.origin_warehouse_id "
            "JOIN warehouses wd ON wd.id=t.destination_warehouse_id "
            "JOIN branches bo ON bo.id=wo.branch_id "
            "JOIN branches bd ON bd.id=wd.branch_id "
            "LEFT JOIN warehouse_locations lo ON lo.id=t.origin_location_id "
            "LEFT JOIN warehouse_locations ld ON ld.id=t.destination_location_id ")


def _inv_transfer_public(r):
    keys = set(r.keys())
    d = {"id": r["id"], "origin_warehouse_id": r["origin_warehouse_id"],
         "destination_warehouse_id": r["destination_warehouse_id"],
         "origin_location_id": r["origin_location_id"] or "",
         "destination_location_id": r["destination_location_id"] or "",
         "reason": r["reason"], "note": r["note"], "status": r["status"],
         "created_by": r["created_by"], "created_at": r["created_at"],
         "updated_at": r["updated_at"],
         "confirmed_by": r["confirmed_by"], "confirmed_at": r["confirmed_at"],
         "cancelled_by": r["cancelled_by"], "cancelled_at": r["cancelled_at"]}
    for k in ("origin_warehouse_name", "origin_warehouse_code", "destination_warehouse_name",
              "destination_warehouse_code", "origin_branch_name", "destination_branch_name",
              "origin_location_name", "destination_location_name", "lines_count"):
        if k in keys:
            d[k] = r[k] or "" if k != "lines_count" else r[k]
    return d


def _inv_transfer_line_select():
    return ("SELECT l.*, p.id AS product_id, p.name AS product_name, p.code AS product_code, "
            "v.name AS variant_name, v.sku AS variant_sku, u.code AS unit_code, "
            "lo.name AS origin_location_name, ld.name AS destination_location_name "
            "FROM stock_transfer_lines l JOIN stock_transfers t ON t.id=l.transfer_id "
            "JOIN product_variants v ON v.id=l.variant_id "
            "JOIN products p ON p.id=v.product_id "
            "JOIN units_of_measure u ON u.id=p.unit_id "
            "LEFT JOIN warehouse_locations lo ON lo.id=l.origin_location_id "
            "LEFT JOIN warehouse_locations ld ON ld.id=l.destination_location_id ")


def _inv_transfer_line_public(r):
    keys = set(r.keys())
    d = {"id": r["id"], "transfer_id": r["transfer_id"], "variant_id": r["variant_id"],
         "quantity": r["quantity"],
         "origin_location_id": r["origin_location_id"] or "",
         "destination_location_id": r["destination_location_id"] or "",
         "out_movement_id": r["out_movement_id"] or "",
         "in_movement_id": r["in_movement_id"] or "",
         "created_at": r["created_at"], "updated_at": r["updated_at"]}
    for k in ("product_id", "product_name", "product_code", "variant_name", "variant_sku",
              "unit_code", "origin_location_name", "destination_location_name"):
        if k in keys:
            d[k] = r[k] or ""
    return d


def _inv_transfer_detail(conn, tid):
    row = conn.execute(_inv_transfer_select() + "WHERE t.id=?", (tid,)).fetchone()
    if not row:
        return None
    d = _inv_transfer_public(row)
    lines = []
    for lr in conn.execute(_inv_transfer_line_select() + "WHERE l.transfer_id=? ORDER BY l.created_at, l.rowid",
                           (tid,)).fetchall():
        ld = _inv_transfer_line_public(lr)
        if ld["out_movement_id"]:
            ld["out_movement"] = _inv_movement_detail(conn, ld["out_movement_id"])
        if ld["in_movement_id"]:
            ld["in_movement"] = _inv_movement_detail(conn, ld["in_movement_id"])
        lines.append(ld)
    d["lines"] = lines
    d["lines_count"] = len(lines)
    return d


def _inv_transfer_or_error(conn, user, tid, require_draft=False):
    row = conn.execute("SELECT * FROM stock_transfers WHERE id=?", (tid,)).fetchone()
    if not row:
        raise _InvError(404, "transferencia no encontrada")
    _inv_warehouse_or_error(conn, user, row["origin_warehouse_id"])
    _inv_warehouse_or_error(conn, user, row["destination_warehouse_id"])
    if require_draft and row["status"] != "draft":
        code = "already_confirmed" if row["status"] == "confirmed" else "transfer_not_draft"
        raise _InvError(409, "solo se modifica una transferencia en borrador (estado: %s)" % row["status"], code)
    return row


def _inv_parse_transfer_lines(raw_lines):
    if raw_lines is None:
        raw_lines = []
    if not isinstance(raw_lines, list) or len(raw_lines) > 500:
        raise _InvError(400, "lines debe ser una lista (max. 500 lineas)")
    out = []
    for item in raw_lines:
        if not isinstance(item, dict):
            raise _InvError(400, "cada linea de transferencia debe ser un objeto")
        vid = clean_str(item.get("variant_id"), 64)
        if not vid:
            raise _InvError(400, "variant_id requerido en cada linea de transferencia")
        qty = _inv_decimal(item.get("quantity"), allow_zero=False, allow_negative=False)
        if qty is None:
            raise _InvError(400, "quantity invalida en linea de transferencia (decimal positivo)")
        out.append({"variant_id": vid, "quantity": qty,
                    "quantity_str": _inv_str(qty),
                    "origin_location_id": clean_str(item.get("origin_location_id"), 64) or None,
                    "destination_location_id": clean_str(item.get("destination_location_id"), 64) or None})
    return out


def _inv_transfer_line_effective(conn, origin_wh, dest_wh, header_origin_loc, header_dest_loc,
                                 line, active_required=True):
    _vrow, prow = _inv_variant_or_error(conn, line["variant_id"], active_required=active_required)
    eff_orig = line.get("origin_location_id") or header_origin_loc or None
    eff_dest = line.get("destination_location_id") or header_dest_loc or None
    _inv_location_or_error(conn, eff_orig, origin_wh)
    _inv_location_or_error(conn, eff_dest, dest_wh)
    if origin_wh == dest_wh and (eff_orig or "") == (eff_dest or ""):
        raise _InvError(400, "origen y destino de la linea deben ser ubicaciones distintas del mismo almacen")
    return prow["id"], eff_orig, eff_dest


def _inv_confirm_transfer_tx(conn, user, tid):
    """Valida todas las lineas y aplica salida+entrada de todas en la transaccion
    ya abierta por el llamador. Un fallo revierte todo (rollback externo)."""
    row = _inv_transfer_or_error(conn, user, tid)
    if row["status"] == "confirmed":
        raise _InvError(409, "la transferencia ya fue confirmada", "already_confirmed")
    if row["status"] != "draft":
        raise _InvError(409, "solo se confirma una transferencia en borrador", "transfer_not_draft")
    lines = conn.execute("SELECT * FROM stock_transfer_lines WHERE transfer_id=? ORDER BY rowid",
                         (tid,)).fetchall()
    if not lines:
        raise _InvError(400, "la transferencia no tiene lineas")
    origin_wh = row["origin_warehouse_id"]
    dest_wh = row["destination_warehouse_id"]
    _inv_location_or_error(conn, row["origin_location_id"], origin_wh)
    _inv_location_or_error(conn, row["destination_location_id"], dest_wh)
    valid = []
    for ln in lines:
        line = {"variant_id": ln["variant_id"], "quantity": _inv_dec(ln["quantity"]),
                "origin_location_id": ln["origin_location_id"],
                "destination_location_id": ln["destination_location_id"]}
        prow_id, eff_o, eff_d = _inv_transfer_line_effective(
            conn, origin_wh, dest_wh, row["origin_location_id"], row["destination_location_id"],
            line, active_required=True)
        valid.append((ln, line, prow_id, eff_o, eff_d))
    ts = _cat_now()
    movements = []
    for ln, line, prow_id, eff_o, eff_d in valid:
        reason = row["reason"] or row["note"]
        mid_out, _b1 = _inv_apply_movement(
            conn, variant_id=line["variant_id"], product_id=prow_id,
            warehouse_id=origin_wh, movement_type="transfer_out", quantity=-line["quantity"],
            reason=reason, source_type="transfer", source_id=tid, location_id=eff_o,
            created_by=user["id"], created_at=ts)
        mid_in, _b2 = _inv_apply_movement(
            conn, variant_id=line["variant_id"], product_id=prow_id,
            warehouse_id=dest_wh, movement_type="transfer_in", quantity=line["quantity"],
            reason=reason, source_type="transfer", source_id=tid, location_id=eff_d,
            created_by=user["id"], created_at=_cat_now())
        conn.execute("UPDATE stock_transfer_lines SET out_movement_id=?, in_movement_id=?, updated_at=? "
                     "WHERE id=?", (mid_out, mid_in, ts, ln["id"]))
        movements.append({"line_id": ln["id"], "out_movement_id": mid_out, "in_movement_id": mid_in})
    conn.execute("UPDATE stock_transfers SET status='confirmed', confirmed_by=?, confirmed_at=?, "
                 "updated_at=? WHERE id=?", (user["id"], ts, ts, tid))
    return {"transfer_id": tid, "lines": len(valid), "movements": movements}


def _inv_parse_count_lines(raw_lines):
    if raw_lines is None:
        raw_lines = []
    if not isinstance(raw_lines, list) or len(raw_lines) > 500:
        raise _InvError(400, "lines debe ser una lista (max. 500 lineas)")
    out = []
    seen = set()
    for item in raw_lines:
        if not isinstance(item, dict):
            raise _InvError(400, "cada linea del conteo debe ser un objeto")
        vid = clean_str(item.get("variant_id"), 64)
        loc_id = clean_str(item.get("location_id"), 64) or None
        if not vid:
            raise _InvError(400, "variant_id requerido en cada linea del conteo")
        key = (vid, loc_id or "")
        if key in seen:
            raise _InvError(400, "variante duplicada en el conteo para la misma ubicacion")
        seen.add(key)
        qty = _inv_decimal(item.get("counted_quantity"), allow_zero=True, allow_negative=False)
        if qty is None:
            raise _InvError(400, "counted_quantity invalida (decimal no negativo)")
        out.append({"variant_id": vid, "location_id": loc_id,
                    "counted_quantity": qty, "counted_str": _inv_str(qty)})
    return out


def _inv_insert_count_line(conn, cid, warehouse_id, item, ts=None):
    """Inserta una linea de conteo capturando saldo + rowid de referencia."""
    _inv_variant_or_error(conn, item["variant_id"], active_required=True)
    _inv_location_or_error(conn, item["location_id"], warehouse_id)
    ref_bal, ref_rowid, ref_at = _inv_capture_reference(
        conn, item["variant_id"], warehouse_id, item["location_id"])
    diff_s = _inv_str(_inv_sub(item["counted_quantity"], _inv_dec(ref_bal)))
    lid = new_id("scln_")
    ts = ts or ref_at
    conn.execute(
        "INSERT INTO stock_count_lines (id,count_id,variant_id,location_id,counted_quantity,"
        "expected_quantity,difference_quantity,reference_balance,reference_movement_rowid,"
        "reference_at,subsequent_movements_json,adjustment_movement_id,final_balance,"
        "created_at,updated_at) VALUES (?,?,?,?,?,'',?,?,?,?,'[]',NULL,'',?,?)",
        (lid, cid, item["variant_id"], item["location_id"], item["counted_str"], diff_s,
         ref_bal, ref_rowid, ref_at, ts, ts))
    return lid


def _inv_duplicate_count_line(conn, cid, variant_id, location_id, exclude_id=""):
    if location_id:
        row = conn.execute(
            "SELECT id FROM stock_count_lines WHERE count_id=? AND variant_id=? AND location_id=? AND id<>?",
            (cid, variant_id, location_id, exclude_id)).fetchone()
    else:
        row = conn.execute(
            "SELECT id FROM stock_count_lines WHERE count_id=? AND variant_id=? AND location_id IS NULL AND id<>?",
            (cid, variant_id, exclude_id)).fetchone()
    return row is not None


def _inv_count_detail(conn, cid):
    row = conn.execute(
        "SELECT c.*, w.name AS warehouse_name, w.code AS warehouse_code, b.name AS branch_name "
        "FROM stock_counts c JOIN warehouses w ON w.id=c.warehouse_id "
        "JOIN branches b ON b.id=w.branch_id WHERE c.id=?", (cid,)).fetchone()
    if not row:
        return None
    d = {"id": row["id"], "warehouse_id": row["warehouse_id"],
         "warehouse_name": row["warehouse_name"], "warehouse_code": row["warehouse_code"],
         "branch_name": row["branch_name"], "status": row["status"], "note": row["note"],
         "reason": row["reason"], "created_by": row["created_by"],
         "created_at": row["created_at"], "updated_at": row["updated_at"],
         "closed_by": row["closed_by"], "closed_at": row["closed_at"],
         "cancelled_by": row["cancelled_by"], "cancelled_at": row["cancelled_at"], "lines": []}
    lines = conn.execute(
        "SELECT l.*, p.id AS product_id, p.name AS product_name, p.code AS product_code, "
        "v.name AS variant_name, v.sku AS variant_sku, u.code AS unit_code, "
        "loc.name AS location_name FROM stock_count_lines l "
        "JOIN product_variants v ON v.id=l.variant_id "
        "JOIN products p ON p.id=v.product_id "
        "JOIN units_of_measure u ON u.id=p.unit_id "
        "LEFT JOIN warehouse_locations loc ON loc.id=l.location_id "
        "WHERE l.count_id=? ORDER BY p.name COLLATE NOCASE, v.name COLLATE NOCASE, l.id",
        (cid,)).fetchall()
    for l in lines:
        counted = _inv_dec(l["counted_quantity"])
        ref_s = l["reference_balance"] or l["expected_quantity"] or ""
        if ref_s == "":
            expected = _inv_balance_qty(conn, l["variant_id"], row["warehouse_id"], l["location_id"])
            ref_s = _inv_str(expected)
        if row["status"] != "draft" and l["expected_quantity"] != "":
            expected_s = l["expected_quantity"]
            diff_s = l["difference_quantity"] or "0"
        else:
            expected_s = ref_s
            diff_s = _inv_str(_inv_sub(counted, _inv_dec(ref_s)))
        try:
            subsequent = json.loads(l["subsequent_movements_json"] or "[]")
            if not isinstance(subsequent, list):
                subsequent = []
        except Exception:
            subsequent = []
        d["lines"].append({
            "id": l["id"], "count_id": l["count_id"], "variant_id": l["variant_id"],
            "location_id": l["location_id"] or "", "location_name": l["location_name"] or "",
            "product_id": l["product_id"], "product_name": l["product_name"],
            "product_code": l["product_code"] or "", "variant_name": l["variant_name"],
            "variant_sku": l["variant_sku"] or "", "unit_code": l["unit_code"] or "",
            "counted_quantity": l["counted_quantity"], "expected_quantity": expected_s,
            "difference_quantity": diff_s, "reference_balance": l["reference_balance"] or ref_s,
            "reference_movement_rowid": l["reference_movement_rowid"],
            "reference_at": l["reference_at"] or "",
            "subsequent_movements": subsequent,
            "subsequent_movements_json": l["subsequent_movements_json"] or "[]",
            "adjustment_movement_id": l["adjustment_movement_id"] or "",
            "final_balance": l["final_balance"] or "",
            "created_at": l["created_at"], "updated_at": l["updated_at"]})
    return d


def _inv_rebuild_data(conn, apply=False):
    """Reconstruye la proyeccion de saldos por ubicacion desde stock_movements.

    Sin apply solo reporta discrepancias (verificacion). Con apply reemplaza
    las filas de stock_balances por la suma exacta de movimientos por
    (variante x almacen x ubicacion) dentro de la transaccion del llamador.
    Respeta allow_negative_inventory del tenant."""
    saved = {}
    for r in conn.execute("SELECT variant_id,warehouse_id,location_id,quantity FROM stock_balances").fetchall():
        saved[(r["variant_id"], r["warehouse_id"], r["location_id"] or "")] = _inv_dec(r["quantity"])
    computed = {}
    n_mov = 0
    with localcontext() as ctx:
        ctx.prec = 60
        for r in conn.execute(
                "SELECT variant_id,warehouse_id,location_id,quantity FROM stock_movements ORDER BY rowid").fetchall():
            n_mov += 1
            k = (r["variant_id"], r["warehouse_id"], r["location_id"] or "")
            computed[k] = computed.get(k, Decimal("0")) + _inv_dec(r["quantity"])
    allow_neg = _inv_allow_negative(conn)
    if not allow_neg:
        for k, v in computed.items():
            if v < 0:
                raise _InvError(409, "los movimientos reconstruyen un saldo negativo; revise el historial",
                                "negative_reconstruction")
    discrepancies = []
    for k in sorted(set(saved) | set(computed)):
        sv = saved.get(k, Decimal("0"))
        cv = computed.get(k, Decimal("0"))
        if k not in saved and cv == 0:
            continue
        if k not in computed and sv == 0:
            continue
        if sv != cv:
            discrepancies.append({"variant_id": k[0], "warehouse_id": k[1], "location_id": k[2],
                                  "stored": _inv_str(sv), "computed": _inv_str(cv)})
    if apply:
        ts = _cat_now()
        for k in set(saved) | set(computed):
            if k in computed:
                q = _inv_str(computed[k])
                if k in saved:
                    conn.execute("UPDATE stock_balances SET quantity=?, updated_at=? "
                                 "WHERE variant_id=? AND warehouse_id=? AND location_id=?",
                                 (q, ts, k[0], k[1], k[2]))
                else:
                    conn.execute("INSERT INTO stock_balances "
                                 "(variant_id,warehouse_id,location_id,quantity,lot_code,serial_code,updated_at) "
                                 "VALUES (?,?,?,?,'','',?)", (k[0], k[1], k[2], q, ts))
            elif k in saved:
                conn.execute("DELETE FROM stock_balances WHERE variant_id=? AND warehouse_id=? AND location_id=?",
                             (k[0], k[1], k[2]))
    return {"ok": not discrepancies, "discrepancies": discrepancies,
            "movements_count": n_mov, "balances_count": len(computed), "repaired": bool(apply),
            "allow_negative_inventory": allow_neg}


class _SalesError(Exception):
    """Error del dominio Ventas/Facturacion con status HTTP y codigo."""

    def __init__(self, status, message, code="", details=None):
        super().__init__(message)
        self.status = status
        self.message = message
        self.code = code
        self.details = details


# ---------- interfaces publicas de dominios existentes usadas por Ventas ----------

def _products_service_line_context(conn, product_id, variant_id, active_required=True):
    """Interfaz de dominio Productos: resuelve producto+variante+unidad."""
    if not product_id or not variant_id:
        raise _SalesError(400, "product_id y variant_id son requeridos")
    row = conn.execute(
        "SELECT v.*, p.name AS product_name, p.code AS product_code, p.type AS product_type, "
        "p.active AS product_active, v.active AS variant_active, v.name AS variant_name, "
        "v.sku AS variant_sku, u.code AS unit_code, u.dimension AS unit_dimension "
        "FROM product_variants v JOIN products p ON p.id=v.product_id "
        "JOIN units_of_measure u ON u.id=p.unit_id WHERE v.id=? AND v.product_id=?",
        (variant_id, product_id)).fetchone()
    if not row:
        raise _SalesError(404, "producto o variante no encontrados")
    if active_required and (not row["product_active"] or not row["variant_active"]):
        raise _SalesError(400, "el producto o la variante esta inactiva")
    return {"product_id": row["product_id"], "variant_id": row["id"],
            "product_name": row["product_name"], "product_code": row["product_code"] or "",
            "product_type": row["product_type"], "variant_name": row["variant_name"],
            "variant_sku": row["variant_sku"] or "", "is_default": bool(row["is_default"]),
            "unit_code": row["unit_code"] or "", "unit_dimension": row["unit_dimension"] or ""}


def _contacts_service_client(conn, contact_id, require_client=True, require_active=True):
    """Interfaz de dominio Contactos: valida contacto y rol cliente."""
    if not contact_id:
        raise _SalesError(400, "contact_id requerido")
    row = conn.execute("SELECT * FROM contacts WHERE id=?", (contact_id,)).fetchone()
    if not row:
        raise _SalesError(404, "contacto no encontrado")
    if require_active and not row["active"]:
        raise _SalesError(400, "el contacto esta inactivo")
    roles = [r[0] for r in conn.execute(
        "SELECT role FROM contact_roles WHERE contact_id=?", (contact_id,)).fetchall()]
    if require_client and "cliente" not in roles:
        raise _SalesError(400, "el contacto no tiene rol de cliente")
    tp = conn.execute("SELECT * FROM contact_tax_profiles WHERE contact_id=?", (contact_id,)).fetchone()
    return {"row": row, "roles": roles, "tax_profile": tp}


def _inventory_service_reserve(conn, user, variant_id, warehouse_id, location_id,
                               quantity, reason, source_type, source_id):
    """Interfaz de dominio Inventario: crea StockReservation atomica."""
    _inv_warehouse_or_error(conn, user, warehouse_id)
    _inv_variant_or_error(conn, variant_id, active_required=True)
    _inv_location_or_error(conn, location_id, warehouse_id)
    physical = _inv_balance_qty(conn, variant_id, warehouse_id, location_id)
    reserved = _inv_reserved_qty(conn, variant_id, warehouse_id, location_id)
    available = _inv_sub(physical, reserved)
    if quantity > available:
        raise _InvError(409, "stock disponible insuficiente (disponible %s)" % _inv_str(available),
                        "insufficient_available")
    rid = new_id("sres_")
    ts = _cat_now()
    conn.execute(
        "INSERT INTO stock_reservations (id,variant_id,warehouse_id,location_id,quantity,status,"
        "source_type,source_id,reason,created_by,created_at,updated_at) "
        "VALUES (?,?,?,?,?,'active',?,?,?,?,?,?)",
        (rid, variant_id, warehouse_id, location_id, _inv_str(quantity), source_type,
         source_id, clean_str(reason, 300), user["id"], ts, ts))
    return rid


def _inventory_service_release_reservation(conn, reservation_id):
    """Interfaz de dominio Inventario: libera una reserva activa (sin stock)."""
    row = conn.execute("SELECT * FROM stock_reservations WHERE id=?", (reservation_id,)).fetchone()
    if not row:
        raise _InvError(404, "reserva no encontrada")
    if row["status"] != "active":
        raise _InvError(409, "la reserva ya no esta activa (estado: %s)" % row["status"],
                        "reservation_not_active")
    ts = _cat_now()
    conn.execute("UPDATE stock_reservations SET status='released', released_at=?, updated_at=? WHERE id=?",
                 (ts, ts, reservation_id))
    return row


def _inventory_service_outbound(conn, variant_id, product_id, warehouse_id, location_id,
                                quantity, reason, source_type, source_id, created_by):
    """Interfaz de dominio Inventario: salida fisica unitaria via _inv_apply_movement."""
    mid, _bal = _inv_apply_movement(
        conn, variant_id=variant_id, product_id=product_id, warehouse_id=warehouse_id,
        location_id=location_id, movement_type="out", quantity=-quantity,
        reason=reason, source_type=source_type, source_id=source_id, created_by=created_by)
    return mid


def _inventory_service_return_in(conn, variant_id, product_id, warehouse_id, location_id,
                                 quantity, reason, source_id, created_by):
    """Interfaz de dominio Inventario: entrada por devolucion via _inv_apply_movement."""
    mid, _bal = _inv_apply_movement(
        conn, variant_id=variant_id, product_id=product_id, warehouse_id=warehouse_id,
        location_id=location_id, movement_type="return", quantity=quantity,
        reason=reason, source_type="sales_return", source_id=source_id, created_by=created_by)
    return mid


# ---------- capa minima de integracion financiera (hasta Etapa Finanzas) ----------

def _finance_payment_method_or_error(conn, pm_id):
    row = conn.execute("SELECT * FROM payment_methods WHERE id=?", (pm_id,)).fetchone()
    if not row:
        raise _SalesError(404, "metodo de pago no encontrado")
    if not row["active"]:
        raise _SalesError(400, "el metodo de pago esta inactivo")
    return row


def _finance_create_transaction(conn, *, source_type, source_id, direction, amount_cents,
                                currency, payment_method_id, contact_id, transaction_date,
                                reference, created_by, account_id=None):
    existing = conn.execute("SELECT id FROM financial_transactions WHERE source_type=? AND source_id=?",
                            (source_type, source_id)).fetchone()
    if existing:
        raise _SalesError(409, "ya existe una transaccion financiera para este origen", "financial_duplicate")
    fid = new_id("ftx_")
    ts = _cat_now()
    account_id = _finance_default_account_id(conn, payment_method_id, account_id)
    conn.execute(
        "INSERT INTO financial_transactions (id,source_type,source_id,direction,amount_cents,currency,"
        "payment_method_id,contact_id,transaction_date,reference,status,created_by,created_at,account_id) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,'posted',?,?,?)",
        (fid, source_type, source_id, direction, amount_cents, currency, payment_method_id,
         contact_id, transaction_date, reference, created_by, ts, account_id))
    return fid


def _finance_void_transaction(conn, ftx_id, user_id, ts):
    row = conn.execute("SELECT * FROM financial_transactions WHERE id=?", (ftx_id,)).fetchone()
    if not row:
        raise _SalesError(404, "transaccion financiera no encontrada")
    if row["status"] != "posted":
        raise _SalesError(409, "la transaccion financiera ya no esta contabilizada", "financial_not_posted")
    conn.execute("UPDATE financial_transactions SET status='voided', voided_by=?, voided_at=? WHERE id=?",
                 (user_id, ts, ftx_id))


# ---------- helpers de Ventas y Facturacion ----------

def _sales_qty(value, allow_zero=False):
    d = _inv_decimal(value, allow_zero=allow_zero, allow_negative=False)
    if d is None:
        raise _SalesError(400, "cantidad invalida (decimal exacto %s)" % ("no negativo" if allow_zero else "positivo"))
    return d


def _sales_cents(value, field="importe", allow_zero=True):
    if isinstance(value, bool) or not isinstance(value, int):
        raise _SalesError(400, "%s debe ser un entero en centavos (sin decimales)" % field)
    if value < 0 or (not allow_zero and value == 0):
        raise _SalesError(400, "%s invalido (entero %s)" % (field, "no negativo" if allow_zero else "positivo"))
    if value > 9007199254740991:
        raise _SalesError(400, "%s excede el maximo permitido" % field)
    return value


def _sales_cents_from(data, *keys, default=0, required=False, allow_zero=True, label="importe"):
    for k in keys:
        if k in data:
            return _sales_cents(data.get(k), label, allow_zero=(allow_zero if k == keys[0] else allow_zero))
    if required:
        raise _SalesError(400, "%s requerido (entero en centavos)" % label)
    return default


def _sales_tax_rate(value):
    if value is None or value == "":
        return Decimal("0")
    if isinstance(value, bool) or isinstance(value, (list, dict)):
        raise _SalesError(400, "tax_rate invalido (fraccion decimal, ej. 0.18)")
    try:
        d = Decimal(str(value).strip())
    except (InvalidOperation, ValueError, ArithmeticError):
        raise _SalesError(400, "tax_rate invalido (fraccion decimal, ej. 0.18)")
    if not d.is_finite() or d < 0 or d > 1:
        raise _SalesError(400, "tax_rate debe ser una fraccion decimal entre 0 y 1 (ej. 0.18)")
    _sign, digits, exp = d.as_tuple()
    if abs(exp) > 6 or len(digits) > 12:
        raise _SalesError(400, "tax_rate con precision excesiva")
    return d


def _sales_tax_rate_str(d):
    return _cat_decimal_str(d)


def _sales_round_cents(d):
    with localcontext() as ctx:
        ctx.prec = 60
        out = int(d.quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    if out > 9007199254740991 or out < 0:
        raise _SalesError(400, "importe fuera de rango")
    return out


def _sales_calc_line(quantity, unit_price_cents, discount_amount_cents, tax_rate):
    gross = _sales_round_cents(quantity * Decimal(unit_price_cents))
    if discount_amount_cents < 0 or discount_amount_cents > gross:
        raise _SalesError(400, "discount_amount no puede superar el importe bruto de la linea")
    taxable = gross - discount_amount_cents
    tax = _sales_round_cents(Decimal(taxable) * tax_rate)
    total = taxable + tax
    if total > 9007199254740991:
        raise _SalesError(400, "total de linea fuera de rango")
    return gross, discount_amount_cents, tax, total


def _sales_calc_totals(lines):
    subtotal = sum(int(x["gross_cents"]) for x in lines)
    discount = sum(int(x["discount_amount_cents"]) for x in lines)
    tax = sum(int(x["tax_amount_cents"]) for x in lines)
    grand = sum(int(x["line_total_cents"]) for x in lines)
    return subtotal, discount, tax, grand


def _sales_apply_global_discount(lines, global_cents):
    """Distribuye un descuento global en centavos de forma determinista.

    El descuento de linea original se conserva en base_discount_amount_cents
    y discount_amount_cents pasa a ser el descuento total (linea + prorrateo
    global), de modo que los totales, impuestos y notas de credito mantienen
    la misma base de calculo que las facturas v10."""
    if global_cents is None:
        global_cents = 0
    if isinstance(global_cents, bool) or not isinstance(global_cents, int):
        raise _SalesError(400, "global_discount debe ser un entero en centavos")
    if global_cents < 0:
        raise _SalesError(400, "global_discount invalido (no negativo)")
    for ln in lines:
        base = int(ln.get("base_discount_amount_cents", ln.get("discount_amount_cents", 0)) or 0)
        ln["base_discount_amount_cents"] = base
        ln["global_discount_share_cents"] = 0
    if global_cents > 0:
        taxable = []
        total_taxable = 0
        for ln in lines:
            gross = int(ln["gross_cents"])
            base = int(ln["base_discount_amount_cents"])
            if base > gross:
                raise _SalesError(400, "discount_amount no puede superar el importe bruto de la linea")
            t = gross - base
            taxable.append(t)
            total_taxable += t
        if total_taxable <= 0:
            raise _SalesError(400, "no se puede aplicar descuento global sin base imponible",
                              "global_discount_without_base")
        if global_cents > total_taxable:
            raise _SalesError(400, "el descuento global supera el subtotal de las lineas",
                              "global_discount_exceeds_subtotal",
                              {"max_discount_cents": total_taxable})
        shares = []
        remainders = []
        allocated = 0
        for idx, t in enumerate(taxable):
            if t <= 0:
                shares.append(0)
                remainders.append((Decimal(0), idx))
                continue
            exact = (Decimal(global_cents) * Decimal(t)) / Decimal(total_taxable)
            floor = int(exact)
            shares.append(floor)
            allocated += floor
            remainders.append((exact - Decimal(floor), idx))
        remainder = global_cents - allocated
        if remainder > 0:
            order = sorted(remainders, key=lambda x: (-x[0], x[1]))
            for _, idx in order[:remainder]:
                shares[idx] += 1
        for ln, share in zip(lines, shares):
            ln["global_discount_share_cents"] = share
            total_discount = int(ln["base_discount_amount_cents"]) + share
            qty = ln.get("quantity_dec")
            if qty is None:
                qty = _inv_dec(ln["quantity"])
            gross, disc, tax, total = _sales_calc_line(
                qty, int(ln["unit_price_cents"]), total_discount,
                _sales_tax_rate(ln["tax_rate"]))
            ln["gross_cents"] = gross
            ln["discount_amount_cents"] = disc
            ln["tax_amount_cents"] = tax
            ln["line_total_cents"] = total
    else:
        for ln in lines:
            qty = ln.get("quantity_dec")
            if qty is None:
                qty = _inv_dec(ln["quantity"])
            base = int(ln["base_discount_amount_cents"])
            gross, disc, tax, total = _sales_calc_line(
                qty, int(ln["unit_price_cents"]), base, _sales_tax_rate(ln["tax_rate"]))
            ln["gross_cents"] = gross
            ln["discount_amount_cents"] = disc
            ln["tax_amount_cents"] = tax
            ln["line_total_cents"] = total
    return lines


def _sales_date(value, required=False, field="fecha"):
    s = clean_str(value, 10)
    if not s:
        if required:
            raise _SalesError(400, "%s requerida (AAAA-MM-DD)" % field)
        return ""
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", s):
        raise _SalesError(400, "%s invalida (AAAA-MM-DD)" % field)
    try:
        _date.fromisoformat(s)
    except ValueError:
        raise _SalesError(400, "%s invalida (AAAA-MM-DD)" % field)
    return s


def _sales_today():
    return time.strftime("%Y-%m-%d", time.gmtime())


def _sales_currency(conn, requested=None):
    cur = get_setting(conn, "currency", "RD$") or "RD$"
    if requested is not None and clean_str(requested, 12) not in ("", cur):
        raise _SalesError(400, "moneda no soportada: este tenant opera en %s" % cur)
    return cur


def _sales_next_number(conn, table, prefix, width=6):
    rows = conn.execute("SELECT number FROM %s WHERE number LIKE ?" % table, (prefix + "%",)).fetchall()
    mx = 0
    for r in rows:
        suffix = str(r["number"])[len(prefix):]
        if suffix.isdigit():
            mx = max(mx, int(suffix))
    return prefix + str(mx + 1).zfill(width)


def _sales_parse_line(conn, item, allow_manual=False):
    if not isinstance(item, dict):
        raise _SalesError(400, "cada linea debe ser un objeto")
    product_id = clean_str(item.get("product_id"), 64) or None
    variant_id = clean_str(item.get("variant_id"), 64) or None
    if product_id or variant_id:
        ctx = _products_service_line_context(conn, product_id, variant_id, active_required=True)
        desc = ctx["product_name"]
        if ctx["variant_name"] and not ctx["is_default"]:
            desc += " - " + ctx["variant_name"]
        sku = ctx["variant_sku"] or ctx["product_code"]
        pid, vid = ctx["product_id"], ctx["variant_id"]
    elif allow_manual:
        desc = clean_str(item.get("description_snapshot", item.get("description")), 300)
        if not desc:
            raise _SalesError(400, "description_snapshot requerida en linea manual")
        sku = clean_str(item.get("sku_snapshot", item.get("sku")), 80)
        pid = vid = None
    else:
        raise _SalesError(400, "product_id y variant_id son requeridos en cada linea")
    qty = _sales_qty(item.get("quantity"))
    unit_price = _sales_cents_from(item, "unit_price", "unit_price_cents", default=0,
                                   label="unit_price")
    discount = _sales_cents_from(item, "discount_amount", "discount_amount_cents", default=0,
                                 label="discount_amount")
    tax_rate = _sales_tax_rate(item.get("tax_rate"))
    gross, discount, tax, total = _sales_calc_line(qty, unit_price, discount, tax_rate)
    return {"product_id": pid, "variant_id": vid, "description_snapshot": desc,
            "sku_snapshot": sku, "quantity": _inv_str(qty), "quantity_dec": qty,
            "unit_price_cents": unit_price, "discount_amount_cents": discount,
            "base_discount_amount_cents": discount,
            "tax_rate": _sales_tax_rate_str(tax_rate), "tax_rate_dec": tax_rate,
            "tax_amount_cents": tax, "line_total_cents": total, "gross_cents": gross}


def _sales_parse_lines(conn, raw_lines, allow_manual=False):
    if not isinstance(raw_lines, list) or len(raw_lines) == 0 or len(raw_lines) > 500:
        raise _SalesError(400, "lines debe ser una lista no vacia (max. 500 lineas)")
    return [_sales_parse_line(conn, item, allow_manual=allow_manual) for item in raw_lines]


def _sales_reconstruct_invoice_lines(conn, invoice_id):
    rows = conn.execute("SELECT * FROM sales_invoice_lines WHERE invoice_id=? ORDER BY position, id",
                        (invoice_id,)).fetchall()
    out = []
    for r in rows:
        keys = set(r.keys())
        qty = _inv_dec(r["quantity"])
        rate = _sales_tax_rate(r["tax_rate"])
        base = int(r["base_discount_amount_cents"]) if "base_discount_amount_cents" in keys else int(r["discount_amount_cents"])
        # el descuento de linea original se recalcula sobre la base guardada
        gross, base, tax, total = _sales_calc_line(qty, int(r["unit_price_cents"]), base, rate)
        out.append({
            "id": r["id"], "product_id": r["product_id"], "variant_id": r["variant_id"],
            "sales_order_line_id": r["sales_order_line_id"],
            "sales_dispatch_line_id": r["sales_dispatch_line_id"] if "sales_dispatch_line_id" in keys else None,
            "description_snapshot": r["description_snapshot"], "sku_snapshot": r["sku_snapshot"] or "",
            "quantity": r["quantity"], "quantity_dec": qty,
            "unit_price_cents": int(r["unit_price_cents"]),
            "discount_amount_cents": base, "base_discount_amount_cents": base,
            "tax_rate": r["tax_rate"], "tax_rate_dec": rate,
            "tax_amount_cents": tax, "line_total_cents": total, "gross_cents": gross,
        })
    return out


def _sales_insert_lines(conn, table, fk_col, doc_id, lines, ts):
    for pos, ln in enumerate(lines):
        line_id = new_id("sqln_") if table == "sales_quote_lines" else (
            new_id("soln_") if table == "sales_order_lines" else new_id("siln_"))
        if table == "sales_quote_lines":
            conn.execute(
                "INSERT INTO sales_quote_lines (id,quote_id,product_id,variant_id,description_snapshot,"
                "sku_snapshot,quantity,unit_price_cents,discount_amount_cents,tax_rate,tax_amount_cents,"
                "line_total_cents,position,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (line_id, doc_id, ln["product_id"], ln["variant_id"], ln.get("description_snapshot", ""),
                 ln.get("sku_snapshot", ""), ln.get("quantity", _inv_str(ln.get("quantity_dec", Decimal("0")))),
                 ln["unit_price_cents"], ln["discount_amount_cents"], ln["tax_rate"],
                 ln["tax_amount_cents"], ln["line_total_cents"], pos, ts))
        elif table == "sales_order_lines":
            qty_s = ln.get("quantity") or _inv_str(ln["quantity_dec"])
            conn.execute(
                "INSERT INTO sales_order_lines (id,order_id,product_id,variant_id,description_snapshot,"
                "sku_snapshot,quantity,unit_price_cents,discount_amount_cents,tax_rate,tax_amount_cents,"
                "line_total_cents,invoiced_quantity,returned_quantity,dispatched_quantity,position,"
                "created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (line_id, doc_id, ln["product_id"], ln["variant_id"], ln.get("description_snapshot", ""),
                 ln.get("sku_snapshot", ""), qty_s, ln["unit_price_cents"], ln["discount_amount_cents"],
                 ln["tax_rate"], ln["tax_amount_cents"], ln["line_total_cents"], "0", "0", "0", pos, ts, ts))
        elif table == "sales_invoice_lines":
            conn.execute(
                "INSERT INTO sales_invoice_lines (id,invoice_id,sales_order_line_id,sales_dispatch_line_id,"
                "product_id,variant_id,description_snapshot,sku_snapshot,quantity,unit_price_cents,"
                "discount_amount_cents,base_discount_amount_cents,tax_rate,tax_amount_cents,"
                "line_total_cents,returned_quantity,credited_quantity,position,created_at,updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (line_id, doc_id, ln.get("sales_order_line_id"),
                 ln.get("sales_dispatch_line_id"), ln.get("product_id"), ln.get("variant_id"),
                 ln.get("description_snapshot", ""), ln.get("sku_snapshot", ""),
                 ln.get("quantity") or _inv_str(ln["quantity_dec"]), ln["unit_price_cents"],
                 ln["discount_amount_cents"], ln.get("base_discount_amount_cents", ln["discount_amount_cents"]),
                 ln["tax_rate"], ln["tax_amount_cents"],
                 ln["line_total_cents"], "0", "0", pos, ts, ts))
        elif table == "sales_credit_note_lines":
            conn.execute(
                "INSERT INTO sales_credit_note_lines (id,credit_note_id,invoice_line_id,quantity,"
                "unit_price_cents,discount_amount_cents,tax_rate,tax_amount_cents,line_total_cents,"
                "position,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (line_id, doc_id, ln["invoice_line_id"], ln.get("quantity") or _inv_str(ln["quantity_dec"]),
                 ln["unit_price_cents"], ln["discount_amount_cents"], ln["tax_rate"],
                 ln["tax_amount_cents"], ln["line_total_cents"], pos, ts))


def _sales_update_totals(conn, table, doc_id, lines, ts):
    subtotal, discount, tax, grand = _sales_calc_totals(lines)
    if table == "sales_quotes":
        conn.execute("UPDATE sales_quotes SET subtotal_cents=?, discount_total_cents=?, tax_total_cents=?, "
                     "grand_total_cents=?, updated_at=? WHERE id=?",
                     (subtotal, discount, tax, grand, ts, doc_id))
    elif table == "sales_orders":
        conn.execute("UPDATE sales_orders SET subtotal_cents=?, discount_total_cents=?, tax_total_cents=?, "
                     "grand_total_cents=?, updated_at=? WHERE id=?",
                     (subtotal, discount, tax, grand, ts, doc_id))
    elif table == "sales_invoices":
        conn.execute("UPDATE sales_invoices SET subtotal_cents=?, discount_total_cents=?, tax_total_cents=?, "
                     "grand_total_cents=?, balance_due_cents=?, updated_at=? WHERE id=?",
                     (subtotal, discount, tax, grand, grand, ts, doc_id))
    elif table == "sales_credit_notes":
        conn.execute("UPDATE sales_credit_notes SET subtotal_cents=?, discount_total_cents=?, tax_total_cents=?, "
                     "grand_total_cents=?, updated_at=? WHERE id=?",
                     (subtotal, discount, tax, grand, ts, doc_id))
    return subtotal, discount, tax, grand


def _sales_apply_credit_delta(conn, invoice_id, delta_cents, ts):
    row = conn.execute("SELECT * FROM sales_invoices WHERE id=?", (invoice_id,)).fetchone()
    if not row:
        raise _SalesError(404, "factura no encontrada")
    credited = row["credited_total_cents"] + delta_cents
    if credited < 0:
        credited = 0
    if credited > row["grand_total_cents"]:
        raise _SalesError(409, "el credito excede el total de la factura", "credit_exceeds_invoice")
    paid = row["paid_total_cents"]
    balance = row["grand_total_cents"] - credited - paid
    if row["status"] == "voided":
        status = "voided"
    elif paid == 0 and credited == 0:
        status = "issued"
    elif credited >= row["grand_total_cents"] and paid == 0:
        status = "voided"
    elif balance <= 0:
        status = "paid"
    elif paid > 0:
        status = "partially_paid"
    else:
        status = "issued"
    conn.execute("UPDATE sales_invoices SET credited_total_cents=?, balance_due_cents=?, status=?, "
                 "updated_at=? WHERE id=?", (credited, balance, status, ts, invoice_id))


def _sales_recalculate_invoice_paid(conn, invoice_id, ts):
    row = conn.execute("SELECT * FROM sales_invoices WHERE id=?", (invoice_id,)).fetchone()
    if not row:
        raise _SalesError(404, "factura no encontrada")
    total_paid = conn.execute(
        "SELECT COALESCE(SUM(amount_cents),0) FROM sales_payment_allocations "
        "WHERE invoice_id=? AND voided_at=''", (invoice_id,)).fetchone()[0] or 0
    if total_paid < 0:
        total_paid = 0
    balance = row["grand_total_cents"] - row["credited_total_cents"] - total_paid
    if row["status"] == "voided":
        status = "voided"
    elif total_paid == 0 and row["credited_total_cents"] == 0:
        status = "issued"
    elif row["credited_total_cents"] >= row["grand_total_cents"] and total_paid == 0:
        status = "voided"
    elif balance <= 0:
        status = "paid"
    elif total_paid > 0:
        status = "partially_paid"
    else:
        status = "issued"
    conn.execute("UPDATE sales_invoices SET paid_total_cents=?, balance_due_cents=?, status=?, "
                 "updated_at=? WHERE id=?", (total_paid, balance, status, ts, invoice_id))
    return row


def _sales_recalculate_order_status(conn, order_id, ts):
    row = conn.execute("SELECT * FROM sales_orders WHERE id=?", (order_id,)).fetchone()
    if not row:
        raise _SalesError(404, "pedido no encontrado")
    if row["status"] in ("draft", "cancelled"):
        return row["status"]
    lines = conn.execute("SELECT * FROM sales_order_lines WHERE order_id=?", (order_id,)).fetchall()
    if not lines:
        status = row["status"]
    else:
        all_invoiced = True
        any_invoiced = False
        all_dispatched = True
        any_dispatched = False
        for ln in lines:
            q = _inv_dec(ln["quantity"])
            inv = _inv_dec(ln["invoiced_quantity"])
            disp = _inv_dec(ln["dispatched_quantity"])
            if inv < q:
                all_invoiced = False
            if inv > 0:
                any_invoiced = True
            if disp < q:
                all_dispatched = False
            if disp > 0:
                any_dispatched = True
        if all_invoiced:
            status = "invoiced"
        elif any_invoiced:
            status = "partially_invoiced"
        elif all_dispatched:
            status = "fulfilled"
        elif any_dispatched:
            status = "partially_fulfilled"
        else:
            status = "confirmed"
    conn.execute("UPDATE sales_orders SET status=?, updated_at=? WHERE id=?", (status, ts, order_id))
    return status


def _sales_public_line(r, table):
    keys = set(r.keys())
    if table == "sales_credit_note_lines":
        base = {"id": r["id"], "credit_note_id": r["credit_note_id"],
                "invoice_line_id": r["invoice_line_id"],
                "quantity": r["quantity"],
                "unit_price": r["unit_price_cents"], "unit_price_cents": r["unit_price_cents"],
                "discount_amount": r["discount_amount_cents"],
                "discount_amount_cents": r["discount_amount_cents"],
                "tax_rate": r["tax_rate"],
                "tax_amount": r["tax_amount_cents"], "tax_amount_cents": r["tax_amount_cents"],
                "line_total": r["line_total_cents"], "line_total_cents": r["line_total_cents"]}
        for k in ("description_snapshot", "sku_snapshot", "product_id", "variant_id"):
            if k in keys:
                base[k] = r[k]
        return base
    base = {"id": r["id"], "description_snapshot": r["description_snapshot"],
            "sku_snapshot": r["sku_snapshot"] or "", "quantity": r["quantity"],
            "unit_price": r["unit_price_cents"], "unit_price_cents": r["unit_price_cents"],
            "discount_amount": r["discount_amount_cents"],
            "discount_amount_cents": r["discount_amount_cents"],
            "tax_rate": r["tax_rate"],
            "tax_amount": r["tax_amount_cents"], "tax_amount_cents": r["tax_amount_cents"],
            "line_total": r["line_total_cents"], "line_total_cents": r["line_total_cents"]}
    for k, outk in (("quote_id", "quote_id"), ("order_id", "order_id"),
                    ("invoice_id", "invoice_id"), ("sales_order_line_id", "sales_order_line_id"),
                    ("sales_dispatch_line_id", "sales_dispatch_line_id"),
                    ("product_id", "product_id"), ("variant_id", "variant_id"),
                    ("base_discount_amount_cents", "base_discount_amount_cents"),
                    ("invoiced_quantity", "invoiced_quantity"),
                    ("returned_quantity", "returned_quantity"),
                    ("dispatched_quantity", "dispatched_quantity"),
                    ("credited_quantity", "credited_quantity")):
        if k in keys:
            base[outk] = r[k] if r[k] is not None else ""
    return base


def _sales_quote_public(r, lines=None):
    d = {"id": r["id"], "number": r["number"], "contact_id": r["contact_id"],
         "issue_date": r["issue_date"], "expiration_date": r["expiration_date"],
         "status": r["status"], "currency": r["currency"],
         "subtotal": r["subtotal_cents"], "subtotal_cents": r["subtotal_cents"],
         "discount_total": r["discount_total_cents"], "discount_total_cents": r["discount_total_cents"],
         "tax_total": r["tax_total_cents"], "tax_total_cents": r["tax_total_cents"],
         "grand_total": r["grand_total_cents"], "grand_total_cents": r["grand_total_cents"],
         "notes": r["notes"], "created_by": r["created_by"],
         "created_at": r["created_at"], "updated_at": r["updated_at"]}
    if "contact_name" in set(r.keys()):
        d["contact_name"] = r["contact_name"] or ""
    if lines is not None:
        d["lines"] = [_sales_public_line(x, "sales_quote_lines") for x in lines]
    return d


def _sales_quote_detail(conn, qid):
    row = conn.execute("SELECT q.*, c.name AS contact_name FROM sales_quotes q "
                       "LEFT JOIN contacts c ON c.id=q.contact_id WHERE q.id=?", (qid,)).fetchone()
    if not row:
        return None
    lines = conn.execute("SELECT * FROM sales_quote_lines WHERE quote_id=? ORDER BY position, id", (qid,)).fetchall()
    d = _sales_quote_public(row, lines)
    o = conn.execute("SELECT id,number FROM sales_orders WHERE quote_id=?", (qid,)).fetchone()
    d["converted_order_id"] = o["id"] if o else ""
    d["converted_order_number"] = o["number"] if o else ""
    return d


def _sales_order_public(r, lines=None):
    d = {"id": r["id"], "number": r["number"], "contact_id": r["contact_id"],
         "quote_id": r["quote_id"] or "", "branch_id": r["branch_id"],
         "issue_date": r["issue_date"], "expected_delivery_date": r["expected_delivery_date"],
         "status": r["status"], "currency": r["currency"],
         "subtotal": r["subtotal_cents"], "subtotal_cents": r["subtotal_cents"],
         "discount_total": r["discount_total_cents"], "discount_total_cents": r["discount_total_cents"],
         "tax_total": r["tax_total_cents"], "tax_total_cents": r["tax_total_cents"],
         "grand_total": r["grand_total_cents"], "grand_total_cents": r["grand_total_cents"],
         "notes": r["notes"], "created_by": r["created_by"],
         "created_at": r["created_at"], "updated_at": r["updated_at"],
         "cancelled_at": r["cancelled_at"], "cancel_reason": r["cancel_reason"]}
    for k in ("contact_name", "branch_name"):
        if k in set(r.keys()):
            d[k] = r[k] or ""
    if lines is not None:
        d["lines"] = [_sales_public_line(x, "sales_order_lines") for x in lines]
    return d


def _sales_order_detail(conn, oid):
    row = conn.execute("SELECT o.*, c.name AS contact_name, b.name AS branch_name "
                       "FROM sales_orders o LEFT JOIN contacts c ON c.id=o.contact_id "
                       "LEFT JOIN branches b ON b.id=o.branch_id WHERE o.id=?", (oid,)).fetchone()
    if not row:
        return None
    lines = conn.execute("SELECT * FROM sales_order_lines WHERE order_id=? ORDER BY position, id", (oid,)).fetchall()
    d = _sales_order_public(row, lines)
    for item in d.get("lines", []):
        try:
            pending_inv = _inv_dec(item.get("quantity") or "0") - _inv_dec(item.get("invoiced_quantity") or "0")
            pending_disp = _inv_dec(item.get("quantity") or "0") - _inv_dec(item.get("dispatched_quantity") or "0")
            item["pending_invoice_quantity"] = _inv_str(pending_inv if pending_inv > 0 else Decimal("0"))
            item["pending_dispatch_quantity"] = _inv_str(pending_disp if pending_disp > 0 else Decimal("0"))
        except Exception:
            pass
    res = conn.execute("SELECT * FROM sales_order_reservations WHERE order_id=? ORDER BY rowid", (oid,)).fetchall()
    d["reservations"] = [{"id": x["id"], "order_line_id": x["order_line_id"],
                          "reservation_id": x["reservation_id"], "warehouse_id": x["warehouse_id"],
                          "location_id": x["location_id"] or "", "quantity": x["quantity"],
                          "status": x["status"]} for x in res]
    return d


def _sales_invoice_public(r, lines=None, financial=None):
    import json as _json
    def _snap(v):
        try:
            x = _json.loads(v or "{}")
            return x if isinstance(x, dict) else {}
        except Exception:
            return {}
    keys = set(r.keys())
    paid_total = r["paid_total_cents"]
    credited_total = r["credited_total_cents"]
    balance_due = r["balance_due_cents"]
    fin_status = "not_applicable"
    is_overdue = False
    doc_status = r["document_status"] if "document_status" in keys else (
        "draft" if r["status"] == "draft" else ("voided" if r["status"] == "voided" else "issued"))
    fiscal_status = r["fiscal_status"] if "fiscal_status" in keys else "not_applicable"
    if financial:
        paid_total = financial.get("paid_total_cents", paid_total)
        credited_total = financial.get("credited_total_cents", credited_total)
        balance_due = financial.get("balance_due_cents", balance_due)
        fin_status = financial.get("financial_status", fin_status)
        is_overdue = bool(financial.get("is_overdue", False))
    d = {"id": r["id"], "number": r["number"], "contact_id": r["contact_id"],
         "sales_order_id": r["sales_order_id"] or "",
         "sales_dispatch_id": (r["sales_dispatch_id"] if "sales_dispatch_id" in keys else "") or "",
         "branch_id": r["branch_id"] or "",
         "issue_date": r["issue_date"], "due_date": r["due_date"],
         "status": r["status"], "document_status": doc_status,
         "fiscal_status": fiscal_status, "financial_status": fin_status,
         "is_overdue": is_overdue,
         "currency": r["currency"],
         "subtotal": r["subtotal_cents"], "subtotal_cents": r["subtotal_cents"],
         "discount_total": r["discount_total_cents"], "discount_total_cents": r["discount_total_cents"],
         "global_discount_cents": int(r["global_discount_cents"] or 0) if "global_discount_cents" in keys else 0,
         "tax_total": r["tax_total_cents"], "tax_total_cents": r["tax_total_cents"],
         "grand_total": r["grand_total_cents"], "grand_total_cents": r["grand_total_cents"],
         "paid_total": paid_total, "paid_total_cents": paid_total,
         "credited_total": credited_total, "credited_total_cents": credited_total,
         "balance_due": balance_due, "balance_due_cents": balance_due,
         "fiscal_document_type": r["fiscal_document_type"],
         "fiscal_document_number": r["fiscal_document_number"],
         "fiscal_sequence_id": r["fiscal_sequence_id"] or "",
         "payment_terms": r["payment_terms"] if "payment_terms" in keys else "",
         "commercial_reference": r["commercial_reference"] if "commercial_reference" in keys else "",
         "template_key": (r["template_key"] if "template_key" in keys else "classic") or "classic",
         "customer_snapshot": _snap(r["customer_snapshot"]),
         "issuer_snapshot": _snap(r["issuer_snapshot"]),
         "notes": r["notes"], "created_by": r["created_by"],
         "created_at": r["created_at"], "updated_at": r["updated_at"],
         "issued_at": r["issued_at"], "void_reason": r["void_reason"],
         "voided_by": r["voided_by"], "voided_at": r["voided_at"],
         "has_representation_snapshot": bool(
             r["representation_snapshot"] if "representation_snapshot" in keys else "")}
    for k in ("contact_name", "branch_name", "order_number", "dispatch_number"):
        if k in keys:
            d[k] = r[k] or ""
    if lines is not None:
        d["lines"] = [_sales_public_line(x, "sales_invoice_lines") for x in lines]
    return d


def _sales_invoice_detail(conn, iid):
    row = conn.execute(
        "SELECT i.*, c.name AS contact_name, b.name AS branch_name, o.number AS order_number, "
        "d.number AS dispatch_number FROM sales_invoices i "
        "LEFT JOIN contacts c ON c.id=i.contact_id "
        "LEFT JOIN branches b ON b.id=i.branch_id "
        "LEFT JOIN sales_orders o ON o.id=i.sales_order_id "
        "LEFT JOIN sales_dispatches d ON d.id=i.sales_dispatch_id "
        "WHERE i.id=?", (iid,)).fetchone()
    if not row:
        return None
    lines = conn.execute("SELECT * FROM sales_invoice_lines WHERE invoice_id=? ORDER BY position, id",
                         (iid,)).fetchall()
    fin = _sales_invoice_financial(conn, row)
    d = _sales_invoice_public(row, lines, financial=fin)
    allocs = conn.execute(
        "SELECT a.*, p.number AS payment_number, p.payment_date FROM sales_payment_allocations a "
        "JOIN sales_payments p ON p.id=a.payment_id WHERE a.invoice_id=? ORDER BY a.rowid", (iid,)).fetchall()
    d["allocations"] = [{"id": a["id"], "payment_id": a["payment_id"],
                         "payment_number": a["payment_number"], "amount": a["amount_cents"],
                         "amount_cents": a["amount_cents"], "created_at": a["created_at"],
                         "voided_at": a["voided_at"]} for a in allocs]
    rep = _sales_invoice_representation(conn, iid)
    if rep:
        d["representation"] = rep
    return d


def _sales_credit_note_public(r, lines=None):
    d = {"id": r["id"], "number": r["number"], "invoice_id": r["invoice_id"],
         "contact_id": r["contact_id"], "issue_date": r["issue_date"], "reason": r["reason"],
         "status": r["status"], "currency": r["currency"],
         "subtotal": r["subtotal_cents"], "subtotal_cents": r["subtotal_cents"],
         "discount_total": r["discount_total_cents"], "discount_total_cents": r["discount_total_cents"],
         "tax_total": r["tax_total_cents"], "tax_total_cents": r["tax_total_cents"],
         "grand_total": r["grand_total_cents"], "grand_total_cents": r["grand_total_cents"],
         "fiscal_document_type": r["fiscal_document_type"],
         "fiscal_document_number": r["fiscal_document_number"],
         "fiscal_sequence_id": r["fiscal_sequence_id"] or "",
         "fiscal_status": (r["fiscal_status"] if "fiscal_status" in set(r.keys()) else "not_applicable"),
         "created_by": r["created_by"], "created_at": r["created_at"],
         "updated_at": r["updated_at"], "issued_at": r["issued_at"],
         "void_reason": r["void_reason"]}
    for k in ("contact_name", "invoice_number"):
        if k in set(r.keys()):
            d[k] = r[k] or ""
    if lines is not None:
        d["lines"] = []
        for x in lines:
            ld = _sales_public_line(x, "sales_credit_note_lines")
            for k in ("description_snapshot", "sku_snapshot"):
                if k in set(x.keys()):
                    ld[k] = x[k] or ""
            d["lines"].append(ld)
    return d


def _sales_credit_note_detail(conn, cnid):
    row = conn.execute(
        "SELECT cn.*, c.name AS contact_name, i.number AS invoice_number "
        "FROM sales_credit_notes cn LEFT JOIN contacts c ON c.id=cn.contact_id "
        "LEFT JOIN sales_invoices i ON i.id=cn.invoice_id WHERE cn.id=?", (cnid,)).fetchone()
    if not row:
        return None
    lines = conn.execute(
        "SELECT cl.*, il.description_snapshot, il.sku_snapshot FROM sales_credit_note_lines cl "
        "JOIN sales_invoice_lines il ON il.id=cl.invoice_line_id "
        "WHERE cl.credit_note_id=? ORDER BY cl.position, cl.id", (cnid,)).fetchall()
    return _sales_credit_note_public(row, lines)


def _sales_return_public(r, lines=None):
    d = {"id": r["id"], "number": r["number"], "contact_id": r["contact_id"],
         "invoice_id": r["invoice_id"], "branch_id": r["branch_id"],
         "return_date": r["return_date"], "status": r["status"], "reason": r["reason"],
         "created_by": r["created_by"], "created_at": r["created_at"],
         "updated_at": r["updated_at"], "approved_by": r["approved_by"],
         "approved_at": r["approved_at"], "received_by": r["received_by"],
         "received_at": r["received_at"], "rejected_by": r["rejected_by"],
         "rejected_at": r["rejected_at"], "reject_reason": r["reject_reason"],
         "cancelled_by": r["cancelled_by"], "cancelled_at": r["cancelled_at"],
         "cancel_reason": r["cancel_reason"]}
    for k in ("contact_name", "invoice_number", "branch_name"):
        if k in set(r.keys()):
            d[k] = r[k] or ""
    if lines is not None:
        d["lines"] = [{"id": x["id"], "sales_return_id": x["sales_return_id"],
                       "invoice_line_id": x["invoice_line_id"],
                       "description_snapshot": x["description_snapshot"] if "description_snapshot" in set(x.keys()) else "",
                       "sku_snapshot": x["sku_snapshot"] if "sku_snapshot" in set(x.keys()) else "",
                       "quantity": x["quantity"], "condition": x["condition"],
                       "disposition": x["disposition"],
                       "movement_id": x["movement_id"] or "",
                       "received_warehouse_id": x["received_warehouse_id"] or "",
                       "received_location_id": x["received_location_id"] or "",
                       "created_at": x["created_at"], "updated_at": x["updated_at"]} for x in lines]
    return d


def _sales_return_detail(conn, rid):
    row = conn.execute(
        "SELECT r.*, c.name AS contact_name, i.number AS invoice_number, b.name AS branch_name "
        "FROM sales_returns r LEFT JOIN contacts c ON c.id=r.contact_id "
        "LEFT JOIN sales_invoices i ON i.id=r.invoice_id "
        "LEFT JOIN branches b ON b.id=r.branch_id WHERE r.id=?", (rid,)).fetchone()
    if not row:
        return None
    lines = conn.execute(
        "SELECT rl.*, il.description_snapshot, il.sku_snapshot FROM sales_return_lines rl "
        "JOIN sales_invoice_lines il ON il.id=rl.invoice_line_id "
        "WHERE rl.sales_return_id=? ORDER BY rl.rowid", (rid,)).fetchall()
    return _sales_return_public(row, lines)


def _sales_payment_public(r, allocations=None, ftx=None):
    keys = set(r.keys())
    d = {"id": r["id"], "number": r["number"], "contact_id": r["contact_id"],
         "payment_date": r["payment_date"], "payment_method_id": r["payment_method_id"],
         "account_id": (r["account_id"] if "account_id" in keys else "") or "",
         "currency": r["currency"], "amount": r["amount_cents"], "amount_cents": r["amount_cents"],
         "reference": r["reference"], "status": r["status"], "notes": r["notes"],
         "created_by": r["created_by"], "created_at": r["created_at"],
         "updated_at": r["updated_at"], "posted_by": r["posted_by"],
         "posted_at": r["posted_at"], "voided_by": r["voided_by"],
         "voided_at": r["voided_at"], "void_reason": r["void_reason"],
         "financial_transaction_id": r["financial_transaction_id"] or ""}
    for k in ("contact_name", "payment_method_name", "account_name"):
        if k in keys:
            d[k] = r[k] or ""
    allocated = None
    if "allocated_cents" in keys:
        allocated = int(r["allocated_cents"] or 0)
    if allocations is not None:
        allocated = sum(int(a["amount_cents"] or 0) for a in allocations if not a["voided_at"])
        d["allocations"] = [{"id": a["id"], "payment_id": a["payment_id"],
                             "invoice_id": a["invoice_id"],
                             "invoice_number": a["invoice_number"] if "invoice_number" in set(a.keys()) else "",
                             "amount": a["amount_cents"], "amount_cents": a["amount_cents"],
                             "created_at": a["created_at"], "voided_at": a["voided_at"]}
                            for a in allocations]
    if allocated is not None:
        d["allocated_cents"] = allocated
        d["unapplied_cents"] = max(0, int(r["amount_cents"] or 0) - allocated) if r["status"] == "posted" else 0
    if ftx is not None:
        d["financial_transaction"] = dict(ftx)
    return d


def _sales_payment_detail(conn, pid):
    row = conn.execute(
        "SELECT p.*, c.name AS contact_name, pm.name AS payment_method_name, fa.name AS account_name "
        "FROM sales_payments p LEFT JOIN contacts c ON c.id=p.contact_id "
        "LEFT JOIN payment_methods pm ON pm.id=p.payment_method_id "
        "LEFT JOIN finance_accounts fa ON fa.id=p.account_id WHERE p.id=?", (pid,)).fetchone()
    if not row:
        return None
    allocs = conn.execute(
        "SELECT a.*, i.number AS invoice_number FROM sales_payment_allocations a "
        "LEFT JOIN sales_invoices i ON i.id=a.invoice_id WHERE a.payment_id=? ORDER BY a.rowid",
        (pid,)).fetchall()
    ftx = None
    if row["financial_transaction_id"]:
        fr = conn.execute("SELECT ft.*, fa.name AS account_name FROM financial_transactions ft "
                          "LEFT JOIN finance_accounts fa ON fa.id=ft.account_id WHERE ft.id=?",
                          (row["financial_transaction_id"],)).fetchone()
        if fr:
            ftx = {"id": fr["id"], "source_type": fr["source_type"], "source_id": fr["source_id"],
                   "account_id": fr["account_id"] or "",
                   "account_name": fr["account_name"] or "",
                   "direction": fr["direction"], "amount": fr["amount_cents"],
                   "amount_cents": fr["amount_cents"], "currency": fr["currency"],
                   "payment_method_id": fr["payment_method_id"] or "",
                   "contact_id": fr["contact_id"] or "", "transaction_date": fr["transaction_date"],
                   "reference": fr["reference"], "status": fr["status"],
                   "created_at": fr["created_at"], "voided_at": fr["voided_at"]}
    return _sales_payment_public(row, allocs, ftx)


def _sales_sequence_public(r):
    return {"id": r["id"], "document_type": r["document_type"], "prefix": r["prefix"],
            "next_number": r["next_number"], "range_start": r["range_start"],
            "range_end": r["range_end"], "valid_from": r["valid_from"],
            "valid_until": r["valid_until"], "status": r["status"],
            "created_by": r["created_by"], "created_at": r["created_at"],
            "updated_at": r["updated_at"]}


def _sales_dispatch_public(r, lines=None):
    d = {"id": r["id"], "number": r["number"], "sales_order_id": r["sales_order_id"],
         "branch_id": r["branch_id"], "warehouse_id": r["warehouse_id"],
         "location_id": r["location_id"] or "", "dispatch_date": r["dispatch_date"],
         "status": r["status"], "notes": r["notes"], "created_by": r["created_by"],
         "created_at": r["created_at"]}
    for k in ("order_number", "warehouse_name", "location_name", "branch_name"):
        if k in set(r.keys()):
            d[k] = r[k] or ""
    if lines is not None:
        out_lines = []
        for x in lines:
            xk = set(x.keys())
            item = {"id": x["id"], "dispatch_id": x["dispatch_id"],
                    "sales_order_line_id": x["sales_order_line_id"],
                    "product_id": x["product_id"], "variant_id": x["variant_id"],
                    "quantity": x["quantity"],
                    "invoiced_quantity": (x["invoiced_quantity"] if "invoiced_quantity" in xk else "0") or "0",
                    "pending_invoice_quantity": (x["pending_invoice_quantity"] if "pending_invoice_quantity" in xk else ""),
                    "movement_id": x["movement_id"] or "",
                    "description_snapshot": x["description_snapshot"] if "description_snapshot" in xk else "",
                    "sku_snapshot": x["sku_snapshot"] if "sku_snapshot" in xk else ""}
            out_lines.append(item)
        d["lines"] = out_lines
    return d


def _sales_dispatch_detail(conn, did):
    row = conn.execute(
        "SELECT d.*, o.number AS order_number, w.name AS warehouse_name, b.name AS branch_name, "
        "l.name AS location_name FROM sales_dispatches d JOIN sales_orders o ON o.id=d.sales_order_id "
        "JOIN warehouses w ON w.id=d.warehouse_id JOIN branches b ON b.id=d.branch_id "
        "LEFT JOIN warehouse_locations l ON l.id=d.location_id WHERE d.id=?", (did,)).fetchone()
    if not row:
        return None
    lines = conn.execute(
        "SELECT dl.*, ol.description_snapshot, ol.sku_snapshot, ol.quantity AS order_quantity, "
        "ol.invoiced_quantity AS order_invoiced_quantity "
        "FROM sales_dispatch_lines dl JOIN sales_order_lines ol ON ol.id=dl.sales_order_line_id "
        "WHERE dl.dispatch_id=? ORDER BY dl.rowid", (did,)).fetchall()
    out = []
    for ln in lines:
        d = dict(ln)
        try:
            disp_pending = _inv_dec(ln["quantity"]) - _inv_dec(ln["invoiced_quantity"] or "0")
            order_pending = _inv_dec(ln["order_quantity"]) - _inv_dec(ln["order_invoiced_quantity"] or "0")
            pend = min(disp_pending, order_pending)
            d["pending_invoice_quantity"] = _inv_str(pend if pend > 0 else Decimal("0"))
        except Exception:
            d["pending_invoice_quantity"] = "0"
        out.append(d)
    return _sales_dispatch_public(row, out)


def _sales_customer_snapshot(conn, contact_id):
    import json as _json
    c = _contacts_service_client(conn, contact_id, require_client=False, require_active=False)
    r = c["row"]
    tp = c["tax_profile"]
    addr = conn.execute("SELECT * FROM contact_addresses WHERE contact_id=? ORDER BY is_default DESC, rowid LIMIT 1",
                        (contact_id,)).fetchone()
    snap = {"id": r["id"], "name": r["name"], "legal_name": r["legal_name"],
            "type": (r["type"] if "type" in r.keys() else ""),
            "doc_type": r["doc_type"], "doc_number": r["doc_number"],
            "email": r["email"], "phone": r["phone"],
            "taxpayer_type": tp["taxpayer_type"] if tp else "",
            "regime": tp["regime"] if tp else "",
            "rnc_cedula": tp["rnc_cedula"] if tp else ""}
    if addr:
        snap["address"] = ", ".join(x for x in (addr["line1"], addr["line2"], addr["city"],
                                                addr["state"], addr["postal"], addr["country"]) if x)
    else:
        snap["address"] = ""
    return _json.dumps(snap, ensure_ascii=False, sort_keys=True)


def _sales_issuer_snapshot(conn):
    import json as _json
    row = _fiscal_profile_row(conn)
    if row:
        snap = {"legal_name": row["legal_name"], "trade_name": row["trade_name"],
                "rnc": row["rnc"], "regime": row["regime"],
                "taxpayer_type": row["taxpayer_type"], "email": row["email"],
                "phone": row["phone"], "address": row["address"]}
    else:
        snap = {"legal_name": get_setting(conn, "company", ""), "trade_name": "",
                "rnc": "", "regime": "", "taxpayer_type": "", "email": "",
                "phone": "", "address": ""}
    return _json.dumps(snap, ensure_ascii=False, sort_keys=True)


# ---------- separacion Ventas / Facturacion / Finanzas (core v11) ----------

SALES_BILLING_TEMPLATES = ("classic", "modern", "minimal")
SALES_FISCAL_STATUSES = ("not_applicable", "pending", "in_process", "accepted",
                         "rejected", "attention", "cancelled")
SALES_DOCUMENT_STATUSES = ("draft", "issued", "voided")
SALES_FINANCIAL_STATUSES = ("not_applicable", "unpaid", "partially_paid", "paid",
                            "overdue", "credit_balance", "voided")

SALES_PERMISSION_CATALOG = [
    ("sales.quotes.view", "Ver cotizaciones", "Ventas"),
    ("sales.quotes.manage", "Crear y editar cotizaciones", "Ventas"),
    ("sales.orders.view", "Ver pedidos", "Ventas"),
    ("sales.orders.manage", "Crear y editar pedidos", "Ventas"),
    ("sales.deliveries.manage", "Gestionar despachos", "Ventas"),
    ("sales.returns.view", "Ver devoluciones comerciales", "Ventas"),
    ("sales.returns.manage", "Gestionar devoluciones comerciales", "Ventas"),
    ("sales.invoices.view", "Ver facturas", "Facturacion"),
    ("sales.invoices.manage", "Crear y editar borradores de factura", "Facturacion"),
    ("sales.invoices.issue", "Emitir facturas", "Facturacion"),
    ("sales.invoices.discount.apply", "Aplicar descuentos de linea", "Facturacion"),
    ("sales.invoices.discount.special", "Autorizar descuentos globales/especiales", "Facturacion"),
    ("sales.invoices.download", "Descargar/imprimir documentos", "Facturacion"),
    ("sales.invoices.void", "Anular facturas emitidas", "Facturacion"),
    ("sales.invoices.fiscal_status", "Actualizar estado fiscal (integracion)", "Facturacion"),
    ("sales.history.view", "Consultar historial comercial y financiero", "Transversal"),
    ("sales.credit_notes.view", "Ver notas de credito", "Facturacion"),
    ("sales.credit_notes.manage", "Crear y editar notas de credito", "Facturacion"),
    ("sales.credit_notes.issue", "Emitir notas de credito", "Facturacion"),
    ("sales.credit_notes.void", "Anular notas de credito", "Facturacion"),
    ("sales.fiscal_documents.view", "Consultar documentos fiscales/secuencias", "Facturacion"),
    ("sales.fiscal_sequences.manage", "Gestionar secuencias fiscales", "Facturacion"),
    ("sales.billing_settings.manage", "Configurar plantilla y personalizacion de facturas", "Facturacion"),
    ("sales.finance.view", "Ver Finanzas y cartera", "Finanzas"),
    ("sales.payments.view", "Ver cobros, anticipos y movimientos", "Finanzas"),
    ("sales.payments.manage", "Crear y editar cobros/anticipos en borrador", "Finanzas"),
    ("sales.payments.post", "Contabilizar cobros y aplicar pagos", "Finanzas"),
    ("sales.payments.void", "Reversar/anular cobros contabilizados", "Finanzas"),
    ("sales.finance.accounts.manage", "Gestionar caja y bancos", "Finanzas"),
    ("sales.permissions.manage", "Administrar permisos granulares de Ventas/Facturacion/Finanzas", "Transversal"),
]
SALES_PERMISSION_SET = {p[0] for p in SALES_PERMISSION_CATALOG}
SALES_MEMBER_DEFAULT_PERMISSIONS = {
    "sales.quotes.view", "sales.quotes.manage",
    "sales.orders.view", "sales.orders.manage", "sales.deliveries.manage",
    "sales.returns.view", "sales.returns.manage",
    "sales.invoices.view", "sales.invoices.manage", "sales.invoices.issue",
    "sales.invoices.discount.apply", "sales.invoices.download",
    "sales.credit_notes.view", "sales.credit_notes.manage", "sales.credit_notes.issue",
    "sales.fiscal_documents.view", "sales.history.view",
    "sales.finance.view", "sales.payments.view", "sales.payments.manage",
    "sales.payments.post",
}


def _sales_role_bypass(user):
    return bool(user and (user.get("is_super") or user.get("role") == "admin"))


def _sales_permissions_for(conn, user):
    if _sales_role_bypass(user):
        return set(SALES_PERMISSION_SET)
    perms = set(SALES_MEMBER_DEFAULT_PERMISSIONS)
    rows = conn.execute("SELECT permission, allowed FROM sales_permission_grants WHERE user_id=?",
                        (user["id"],)).fetchall()
    for r in rows:
        if r["permission"] not in SALES_PERMISSION_SET:
            continue
        if r["allowed"]:
            perms.add(r["permission"])
        else:
            perms.discard(r["permission"])
    return perms


def _sales_has_permission(conn, user, permission):
    return permission in _sales_permissions_for(conn, user)


def _sales_require_permission(conn, user, permission):
    if not _sales_has_permission(conn, user, permission):
        raise _SalesError(403, "sin permiso para esta operacion (%s)" % permission,
                          "permission_denied", {"permission": permission})


def _sales_permission_catalog_public():
    return [{"permission": p, "label": label, "module": module}
            for p, label, module in SALES_PERMISSION_CATALOG]


def _sales_billing_settings(conn):
    tpl = get_setting(conn, "billing_template", "classic")
    if tpl not in SALES_BILLING_TEMPLATES:
        tpl = "classic"
    color = clean_str(get_setting(conn, "billing_color", "#0f766e"), 7)
    if not re.match(r"^#[0-9a-fA-F]{6}$", color):
        color = "#0f766e"
    show_logo = str(get_setting(conn, "billing_show_logo", "1")).strip().lower() not in ("0", "false", "no", "off")
    return {
        "template": tpl,
        "templates": list(SALES_BILLING_TEMPLATES),
        "color": color,
        "show_logo": show_logo,
        "footer": clean_str(get_setting(conn, "billing_footer", ""), 500),
        "contact": clean_str(get_setting(conn, "billing_contact", ""), 300),
        "terms": clean_str(get_setting(conn, "billing_terms", "Pago segun condiciones acordadas."), 500),
        "logo_data_url": Ctx().logo_dataurl(conn),
        "issuer": _sales_parse_json_obj(_sales_issuer_snapshot(conn)),
    }


def _finance_account_or_error(conn, account_id, active_required=True):
    row = conn.execute("SELECT * FROM finance_accounts WHERE id=?", (account_id,)).fetchone()
    if not row:
        raise _SalesError(404, "cuenta financiera no encontrada")
    if active_required and not row["active"]:
        raise _SalesError(400, "la cuenta financiera esta inactiva")
    return row


def _finance_default_account_id(conn, payment_method_id, requested=None):
    if requested:
        return _finance_account_or_error(conn, requested, active_required=True)["id"]
    pm = conn.execute("SELECT code FROM payment_methods WHERE id=?", (payment_method_id,)).fetchone()
    code = (pm["code"] if pm else "").upper()
    wanted = "fa_cash" if code == "CASH" else "fa_bank"
    row = conn.execute("SELECT id FROM finance_accounts WHERE id=? AND active=1", (wanted,)).fetchone()
    if row:
        return row["id"]
    fallback = conn.execute("SELECT id FROM finance_accounts WHERE active=1 ORDER BY type DESC, id LIMIT 1").fetchone()
    if not fallback:
        raise _SalesError(409, "no hay cuentas financieras activas", "no_finance_account")
    return fallback["id"]


def _sales_invoice_paid_derived(conn, invoice_id):
    return int(conn.execute(
        "SELECT COALESCE(SUM(a.amount_cents),0) FROM sales_payment_allocations a "
        "JOIN sales_payments p ON p.id=a.payment_id "
        "WHERE a.invoice_id=? AND a.voided_at='' AND p.status='posted'",
        (invoice_id,)).fetchone()[0] or 0)


def _sales_invoice_financial_status(row, paid_total, today=None):
    keys = set(row.keys())
    doc = row["document_status"] if "document_status" in keys else (
        "draft" if row["status"] == "draft" else ("voided" if row["status"] == "voided" else "issued"))
    if doc == "draft":
        return "not_applicable"
    if doc == "voided":
        return "voided"
    today = today or _sales_today()
    grand = int(row["grand_total_cents"] or 0)
    credited = int(row["credited_total_cents"] or 0)
    paid = int(paid_total or 0)
    balance = grand - credited - paid
    if balance < 0:
        return "credit_balance"
    if balance == 0:
        return "paid"
    due = row["due_date"] if "due_date" in keys else ""
    if due and due < today:
        return "overdue"
    if paid > 0:
        return "partially_paid"
    return "unpaid"


def _sales_invoice_financial(conn, row, paid_total=None):
    if paid_total is None:
        paid_total = _sales_invoice_paid_derived(conn, row["id"])
    credited = int(row["credited_total_cents"] or 0)
    grand = int(row["grand_total_cents"] or 0)
    keys = set(row.keys())
    doc = row["document_status"] if "document_status" in keys else (
        "draft" if row["status"] == "draft" else ("voided" if row["status"] == "voided" else "issued"))
    balance = 0 if doc == "voided" else grand - credited - paid_total
    status = _sales_invoice_financial_status(row, paid_total)
    return {
        "paid_total_cents": paid_total,
        "credited_total_cents": credited,
        "balance_due_cents": balance,
        "financial_status": status,
        "is_overdue": status == "overdue",
    }


def _sales_parse_json_obj(raw):
    import json as _json
    try:
        v = _json.loads(raw or "{}")
        return v if isinstance(v, dict) else {}
    except Exception:
        return {}


def _sales_invoice_unit(conn, variant_id):
    if not variant_id:
        return ""
    row = conn.execute(
        "SELECT u.code FROM product_variants v JOIN products p ON p.id=v.product_id "
        "JOIN units_of_measure u ON u.id=p.unit_id WHERE v.id=?", (variant_id,)).fetchone()
    return (row["code"] if row else "") or ""


def _sales_build_invoice_representation(conn, row, lines, template=None, immutable=False):
    settings = _sales_billing_settings(conn)
    tpl = template if (template and template in SALES_BILLING_TEMPLATES and not immutable) else (
        row["template_key"] if "template_key" in row.keys() and row["template_key"] in SALES_BILLING_TEMPLATES else settings["template"])
    keys = set(row.keys())
    customer = _sales_parse_json_obj(row["customer_snapshot"])
    issuer = _sales_parse_json_obj(row["issuer_snapshot"])
    if not issuer:
        issuer = _sales_parse_json_obj(_sales_issuer_snapshot(conn))
    if not customer:
        try:
            customer = _sales_parse_json_obj(_sales_customer_snapshot(conn, row["contact_id"]))
        except Exception:
            customer = {}
    logo_url = settings["logo_data_url"] if settings["show_logo"] else ""
    line_items = []
    subtotal = 0
    discount_total = 0
    tax_total = 0
    grand_total = 0
    for ln in lines:
        lk = set(ln.keys())
        qty = ln["quantity"]
        gross, disc, tax, total = _sales_calc_line(
            _inv_dec(qty), int(ln["unit_price_cents"]), int(ln["discount_amount_cents"]),
            _sales_tax_rate(ln["tax_rate"]))
        subtotal += gross
        discount_total += disc
        tax_total += tax
        grand_total += total
        line_items.append({
            "id": ln["id"],
            "description": ln["description_snapshot"],
            "sku": ln["sku_snapshot"] or "",
            "quantity": qty,
            "unit": _sales_invoice_unit(conn, ln["variant_id"]) if ("variant_id" in lk) else "",
            "unit_price_cents": int(ln["unit_price_cents"]),
            "discount_amount_cents": int(ln["discount_amount_cents"]),
            "base_discount_amount_cents": int(ln["base_discount_amount_cents"]) if "base_discount_amount_cents" in lk else int(ln["discount_amount_cents"]),
            "tax_rate": ln["tax_rate"],
            "tax_amount_cents": tax,
            "line_total_cents": total,
        })
    # totales canonicos: los guardados mandan en documentos emitidos
    subtotal_out = int(row["subtotal_cents"] or subtotal) if immutable else int(row["subtotal_cents"] or subtotal)
    discount_out = int(row["discount_total_cents"] or discount_total) if immutable else int(row["discount_total_cents"] or discount_total)
    tax_out = int(row["tax_total_cents"] or tax_total) if immutable else int(row["tax_total_cents"] or tax_total)
    grand_out = int(row["grand_total_cents"] or grand_total) if immutable else int(row["grand_total_cents"] or grand_total)
    paid_total = _sales_invoice_paid_derived(conn, row["id"])
    fin_status = _sales_invoice_financial_status(row, paid_total)
    doc_status = row["document_status"] if "document_status" in keys else (
        "draft" if row["status"] == "draft" else ("voided" if row["status"] == "voided" else "issued"))
    fiscal_status = row["fiscal_status"] if "fiscal_status" in keys else "not_applicable"
    now = _cat_now() if not immutable else (row["issued_at"] or _cat_now())
    return {
        "schema": "erp.invoice.representation.v1",
        "generated_at": now,
        "immutable": bool(immutable),
        "document_status": doc_status,
        "template": tpl,
        "branding": {
            "color": settings["color"],
            "show_logo": settings["show_logo"],
            "footer": settings["footer"],
            "contact": settings["contact"],
            "logo_data_url": logo_url,
        },
        "issuer": dict(issuer, logo_data_url=logo_url),
        "customer": customer,
        "invoice": {
            "id": row["id"], "number": row["number"],
            "issue_date": row["issue_date"], "due_date": row["due_date"] or "",
            "currency": row["currency"],
            "fiscal_document_type": row["fiscal_document_type"] or "",
            "fiscal_document_number": row["fiscal_document_number"] or "",
            "commercial_reference": row["commercial_reference"] if "commercial_reference" in keys else "",
            "payment_terms": row["payment_terms"] if "payment_terms" in keys else "",
            "notes": row["notes"] or "",
            "sales_order_id": row["sales_order_id"] or "",
            "sales_dispatch_id": row["sales_dispatch_id"] if "sales_dispatch_id" in keys else "",
        },
        "lines": line_items,
        "totals": {
            "subtotal_cents": subtotal_out,
            "discount_total_cents": discount_out,
            "global_discount_cents": int(row["global_discount_cents"] or 0) if "global_discount_cents" in keys else 0,
            "taxable_base_cents": subtotal_out - discount_out,
            "tax_total_cents": tax_out,
            "grand_total_cents": grand_out,
        },
        "fiscal": {
            "document_type": row["fiscal_document_type"] or "",
            "document_number": row["fiscal_document_number"] or "",
            "sequence_id": row["fiscal_sequence_id"] or "",
            "status": fiscal_status,
        },
        "payment": {
            "financial_status": fin_status,
            "paid_total_cents": paid_total,
            "credited_total_cents": int(row["credited_total_cents"] or 0),
            "balance_due_cents": grand_out - int(row["credited_total_cents"] or 0) - paid_total,
            "due_date": row["due_date"] or "",
        },
    }


def _sales_invoice_representation(conn, invoice_id, template=None):
    import json as _json
    row = conn.execute("SELECT * FROM sales_invoices WHERE id=?", (invoice_id,)).fetchone()
    if not row:
        return None
    keys = set(row.keys())
    doc = row["document_status"] if "document_status" in keys else (
        "draft" if row["status"] == "draft" else ("voided" if row["status"] == "voided" else "issued"))
    snap = row["representation_snapshot"] if "representation_snapshot" in keys else ""
    if doc in ("issued", "voided") and snap:
        try:
            parsed = _json.loads(snap)
            if isinstance(parsed, dict):
                return parsed
        except Exception:
            pass
    lines = conn.execute("SELECT * FROM sales_invoice_lines WHERE invoice_id=? ORDER BY position, id",
                         (invoice_id,)).fetchall()
    return _sales_build_invoice_representation(conn, row, lines, template=template,
                                               immutable=(doc != "draft"))


def _sales_backfill_invoice_representations(conn):
    import json as _json
    rows = conn.execute(
        "SELECT id FROM sales_invoices WHERE document_status<>'draft' AND COALESCE(representation_snapshot,'')=''"
    ).fetchall()
    for r in rows:
        rep = _sales_invoice_representation(conn, r["id"])
        if rep:
            conn.execute("UPDATE sales_invoices SET representation_snapshot=?, template_key=? WHERE id=?",
                         (_json.dumps(rep, ensure_ascii=False, sort_keys=True), rep.get("template", "classic"),
                          r["id"]))


def _sales_representation_pdf(rep):
    """Genera un PDF simple pero valido desde la representacion canonica."""
    def clean(v):
        return str(v if v is not None else "").encode("latin-1", "replace").decode("latin-1")

    def wrap(text, width=94):
        text = clean(text).replace("\r", "").replace("\n", " ")
        out, cur = [], ""
        for word in text.split(" "):
            if len(cur) + len(word) + (1 if cur else 0) <= width:
                cur = (cur + " " + word).strip()
            else:
                if cur:
                    out.append(cur)
                cur = word
        if cur:
            out.append(cur)
        return out or [""]

    def money(cents):
        return "RD$ %s" % ("{:,.2f}".format((int(cents or 0)) / 100.0))

    rows = []
    def add(text="", size=9, bold=False):
        for ln in wrap(text, 96 if size <= 10 else 70):
            rows.append((ln, size, bold))

    issuer = rep.get("issuer", {}) or {}
    customer = rep.get("customer", {}) or {}
    inv = rep.get("invoice", {}) or {}
    totals = rep.get("totals", {}) or {}
    branding = rep.get("branding", {}) or {}
    title = issuer.get("legal_name") or issuer.get("trade_name") or "Empresa"
    add(title, 15, True)
    sub = []
    if issuer.get("trade_name") and issuer.get("trade_name") != title:
        sub.append(issuer["trade_name"])
    if issuer.get("rnc"):
        sub.append("RNC: " + str(issuer["rnc"]))
    if issuer.get("phone"):
        sub.append("Tel: " + str(issuer["phone"]))
    if issuer.get("email"):
        sub.append(str(issuer["email"]))
    if sub:
        add(" | ".join(sub), 9)
    add("")
    add("FACTURA %s   Fecha: %s   Vence: %s" % (inv.get("number", ""), inv.get("issue_date", ""),
                                                inv.get("due_date", "") or "-"), 11, True)
    if inv.get("fiscal_document_number"):
        add("Comprobante fiscal: %s (%s)" % (inv.get("fiscal_document_number"),
                                             inv.get("fiscal_document_type", "")), 9)
    if inv.get("commercial_reference"):
        add("Referencia: " + str(inv.get("commercial_reference")), 9)
    add("")
    add("Cliente: %s" % (customer.get("name") or customer.get("legal_name") or "Consumidor final"), 10, True)
    if customer.get("rnc_cedula") or customer.get("doc_number"):
        add("RNC/Cedula: %s" % (customer.get("rnc_cedula") or customer.get("doc_number")), 9)
    if customer.get("address"):
        add("Direccion: " + str(customer.get("address")), 9)
    add("")
    add("%-46s %8s %12s %12s" % ("Descripcion", "Cant.", "Precio", "Importe"), 9, True)
    add("-" * 86, 9)
    for ln in rep.get("lines", []) or []:
        desc = str(ln.get("description", ""))
        if ln.get("sku"):
            desc += " [" + str(ln.get("sku")) + "]"
        qty = str(ln.get("quantity", ""))
        desc_lines = wrap(desc, 46)
        for dpos, dline in enumerate(desc_lines):
            if dpos == 0:
                add("%-46s %8s %12s %12s" % (dline, qty[:8], money(ln.get("unit_price_cents")),
                                             money(ln.get("line_total_cents"))), 9)
            else:
                add("%-46s %8s %12s %12s" % (dline, "", "", ""), 9)
    add("-" * 86, 9)
    add("Subtotal: %s" % money(totals.get("subtotal_cents")), 10)
    if totals.get("discount_total_cents"):
        add("Descuentos: -%s" % money(totals.get("discount_total_cents")), 10)
    add("Impuestos: %s" % money(totals.get("tax_total_cents")), 10)
    add("TOTAL: %s" % money(totals.get("grand_total_cents")), 12, True)
    add("")
    if inv.get("notes"):
        add("Notas: " + str(inv.get("notes")), 9)
    if inv.get("payment_terms"):
        add("Condiciones de pago: " + str(inv.get("payment_terms")), 9)
    if branding.get("contact"):
        add("Contacto: " + str(branding.get("contact")), 9)
    if branding.get("footer"):
        add(str(branding.get("footer")), 9)
    if rep.get("document_status") == "draft":
        add("BORRADOR - no constituye comprobante fiscal emitido", 9, True)

    # end-of-line markers preserve spaces
    def esc(text):
        return clean(text).replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

    per_page = 52
    pages = [rows[i:i + per_page] for i in range(0, max(1, len(rows)), per_page)] or [[]]
    objs = {}
    objs[1] = b"<< /Type /Catalog /Pages 2 0 R >>"
    kids = " ".join("%d 0 R" % (6 + 2 * i) for i in range(len(pages)))
    objs[2] = ("<< /Type /Pages /Kids [%s] /Count %d >>" % (kids, len(pages))).encode("latin-1")
    objs[3] = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"
    objs[4] = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>"
    for i, page_rows in enumerate(pages):
        content_id = 5 + 2 * i
        page_id = 6 + 2 * i
        stream = ["BT"]
        y = 800
        for text, size, bold in page_rows:
            font = "F2" if bold else "F1"
            stream.append("/%s %d Tf" % (font, size))
            stream.append("1 0 0 1 40 %d Tm" % y)
            stream.append("(%s) Tj" % esc(text))
            y -= max(12, size + 4)
        stream.append("ET")
        raw = "\n".join(stream).encode("latin-1", "replace")
        objs[content_id] = b"<< /Length %d >>\nstream\n" % len(raw) + raw + b"\nendstream"
        objs[page_id] = (
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
            "/Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> "
            "/Contents %d 0 R >>" % content_id).encode("latin-1")
    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = {}
    max_id = max(objs.keys())
    for obj_id in range(1, max_id + 1):
        if obj_id not in objs:
            objs[obj_id] = b"<< >>"
        offsets[obj_id] = len(out)
        out.extend(("%d 0 obj\n" % obj_id).encode("ascii"))
        out.extend(objs[obj_id])
        out.extend(b"\nendobj\n")
    xref_pos = len(out)
    out.extend(("xref\n0 %d\n" % (max_id + 1)).encode("ascii"))
    out.extend(b"0000000000 65535 f \n")
    for obj_id in range(1, max_id + 1):
        out.extend(("%010d 00000 n \n" % offsets[obj_id]).encode("ascii"))
    out.extend(("trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" %
                (max_id + 1, xref_pos)).encode("ascii"))
    return bytes(out)


def _sales_allocate_fiscal_number(conn, document_type, sequence_id, issue_date):
    """Asigna numero fiscal bajo transaccion inmediata del llamador; sin reuso."""
    if not document_type and not sequence_id:
        return "", "", ""
    if not document_type or not sequence_id:
        # permitir resolver por tipo si solo viene el tipo y hay una secuencia activa
        if document_type and not sequence_id:
            seq = conn.execute(
                "SELECT * FROM fiscal_document_sequences WHERE document_type=? AND status='active' "
                "ORDER BY rowid LIMIT 1", (document_type,)).fetchone()
            if not seq:
                raise _SalesError(409, "no hay secuencia fiscal activa para el tipo %s" % document_type,
                                  "no_fiscal_sequence")
        else:
            raise _SalesError(400, "fiscal_document_type y fiscal_sequence_id deben indicarse juntos")
    else:
        seq = conn.execute("SELECT * FROM fiscal_document_sequences WHERE id=?", (sequence_id,)).fetchone()
        if not seq:
            raise _SalesError(404, "secuencia fiscal no encontrada")
        if seq["document_type"] != document_type:
            raise _SalesError(400, "la secuencia fiscal no corresponde al tipo de documento")
    if seq["status"] == "exhausted":
        raise _SalesError(409, "rango de secuencia fiscal agotado", "fiscal_sequence_exhausted")
    if seq["status"] == "expired":
        raise _SalesError(409, "la secuencia fiscal esta vencida", "fiscal_sequence_expired")
    if seq["status"] == "inactive":
        raise _SalesError(409, "la secuencia fiscal esta inactiva", "fiscal_sequence_unavailable")
    if seq["valid_from"] and issue_date < seq["valid_from"]:
        raise _SalesError(409, "la secuencia fiscal aun no es valida para la fecha de emision",
                          "fiscal_sequence_not_yet_valid")
    if seq["valid_until"] and issue_date > seq["valid_until"]:
        conn.execute("UPDATE fiscal_document_sequences SET status='expired', updated_at=? WHERE id=?",
                     (_cat_now(), seq["id"]))
        raise _SalesError(409, "la secuencia fiscal esta vencida para la fecha de emision",
                          "fiscal_sequence_expired")
    num = int(seq["next_number"])
    if num < int(seq["range_start"]) or num > int(seq["range_end"]):
        new_status = "exhausted" if num > int(seq["range_end"]) else seq["status"]
        conn.execute("UPDATE fiscal_document_sequences SET status=?, updated_at=? WHERE id=?",
                     (new_status, _cat_now(), seq["id"]))
        raise _SalesError(409, "rango de secuencia fiscal agotado", "fiscal_sequence_exhausted")
    fiscal_number = "%s%s" % (seq["prefix"] or "", num)
    next_num = num + 1
    next_status = "exhausted" if next_num > int(seq["range_end"]) else seq["status"]
    conn.execute("UPDATE fiscal_document_sequences SET next_number=?, status=?, updated_at=? WHERE id=?",
                 (next_num, next_status, _cat_now(), seq["id"]))
    return seq["id"], fiscal_number, document_type


def _sales_branch_or_error(conn, user, branch_id, require_active=True):
    row = _org_branch_row(conn, branch_id)
    if not row:
        raise _SalesError(404, "sucursal no encontrada")
    if not _org_can_branch(conn, user, branch_id):
        raise _SalesError(403, "sin acceso a esta sucursal", "branch_denied")
    return row


def _sales_branch_ids(conn, user):
    rows = conn.execute("SELECT id FROM branches ORDER BY id").fetchall()
    if _org_is_bypass(user):
        return [r["id"] for r in rows]
    return [r["id"] for r in rows if _org_can_branch(conn, user, r["id"])]


def _sales_can_branch(conn, user, branch_id):
    if not branch_id:
        return True
    return _org_can_branch(conn, user, branch_id)


def _sales_add_qty(conn, table, column, row_id, delta):
    if table not in ("sales_order_lines", "sales_invoice_lines"):
        raise _SalesError(400, "tabla de cantidad invalida")
    if column not in ("invoiced_quantity", "returned_quantity", "credited_quantity", "dispatched_quantity"):
        raise _SalesError(400, "columna de cantidad invalida")
    row = conn.execute("SELECT %s FROM %s WHERE id=?" % (column, table), (row_id,)).fetchone()
    if not row:
        raise _SalesError(404, "linea no encontrada")
    with localcontext() as ctx:
        ctx.prec = 60
        new_val = _inv_dec(row[column]) + delta
    if new_val < 0:
        raise _SalesError(409, "inconsistencia de cantidades en la linea", "quantity_inconsistency")
    conn.execute("UPDATE %s SET %s=?, updated_at=? WHERE id=?" % (table, column),
                 (_inv_str(new_val), _cat_now(), row_id))
    return new_val


def _sales_adjust_return_quantities(conn, return_id, sign, include_order=False):
    rows = conn.execute(
        "SELECT rl.quantity, rl.invoice_line_id, il.sales_order_line_id "
        "FROM sales_return_lines rl JOIN sales_invoice_lines il ON il.id=rl.invoice_line_id "
        "WHERE rl.sales_return_id=?", (return_id,)).fetchall()
    for r in rows:
        q = _inv_dec(r["quantity"]) * Decimal(sign)
        _sales_add_qty(conn, "sales_invoice_lines", "returned_quantity", r["invoice_line_id"], q)
        if include_order and r["sales_order_line_id"]:
            _sales_add_qty(conn, "sales_order_lines", "returned_quantity", r["sales_order_line_id"], q)


def _sales_dispatch_order_tx(conn, user, order_id, data):
    idem = clean_str(data.get("idempotency_key"), 80)
    if idem:
        ex = conn.execute("SELECT id, sales_order_id FROM sales_dispatches WHERE idempotency_key=?", (idem,)).fetchone()
        if ex:
            if ex["sales_order_id"] != order_id:
                raise _SalesError(409, "clave de idempotencia usada en otro despacho", "idempotency_conflict")
            return ex["id"], True
    order = conn.execute("SELECT * FROM sales_orders WHERE id=?", (order_id,)).fetchone()
    if not order:
        raise _SalesError(404, "pedido no encontrado")
    _sales_branch_or_error(conn, user, order["branch_id"])
    if order["status"] in ("draft", "cancelled"):
        raise _SalesError(409, "solo se despacha un pedido confirmado/en curso (estado: %s)" % order["status"],
                          "order_not_dispatchable")
    dispatch_date = _sales_date(data.get("dispatch_date") or _sales_today(), required=True,
                                field="dispatch_date")
    warehouse_id = clean_str(data.get("warehouse_id"), 64)
    if not warehouse_id:
        raise _SalesError(400, "warehouse_id requerido para despachar")
    wh = _inv_warehouse_or_error(conn, user, warehouse_id)
    if wh["branch_id"] != order["branch_id"]:
        raise _SalesError(400, "el almacen no pertenece a la sucursal del pedido")
    location_id = clean_str(data.get("location_id"), 64) or None
    _inv_location_or_error(conn, location_id, warehouse_id)
    raw_lines = data.get("lines")
    req_lines = []
    if raw_lines is None:
        for ol in conn.execute("SELECT * FROM sales_order_lines WHERE order_id=? ORDER BY position, id",
                               (order_id,)).fetchall():
            rem = _inv_dec(ol["quantity"]) - _inv_dec(ol["dispatched_quantity"])
            if rem > 0:
                req_lines.append((ol, rem))
        if not req_lines:
            raise _SalesError(409, "el pedido no tiene cantidades pendientes por despachar", "nothing_to_dispatch")
    else:
        if not isinstance(raw_lines, list) or not raw_lines or len(raw_lines) > 500:
            raise _SalesError(400, "lines debe ser una lista no vacia")
        seen = set()
        for item in raw_lines:
            if not isinstance(item, dict):
                raise _SalesError(400, "cada linea de despacho debe ser un objeto")
            olid = clean_str(item.get("order_line_id", item.get("sales_order_line_id")), 64)
            if not olid or olid in seen:
                raise _SalesError(400, "order_line_id invalido o duplicado en el despacho")
            seen.add(olid)
            ol = conn.execute("SELECT * FROM sales_order_lines WHERE id=? AND order_id=?", (olid, order_id)).fetchone()
            if not ol:
                raise _SalesError(404, "linea de pedido no encontrada")
            qty = _sales_qty(item.get("quantity"))
            rem = _inv_dec(ol["quantity"]) - _inv_dec(ol["dispatched_quantity"])
            if qty > rem:
                raise _SalesError(409, "la cantidad a despachar excede lo pendiente del pedido",
                                  "dispatch_exceeds_quantity")
            req_lines.append((ol, qty))
    # validar productos y reservas antes de escribir
    validated = []
    for ol, qty in req_lines:
        ctx = _products_service_line_context(conn, ol["product_id"], ol["variant_id"], active_required=False)
        validated.append((ol, qty, ctx))
    ts = _cat_now()
    did = new_id("sdis_")
    number = _sales_next_number(conn, "sales_dispatches", "DES-")
    conn.execute(
        "INSERT INTO sales_dispatches (id,number,sales_order_id,branch_id,warehouse_id,location_id,"
        "dispatch_date,status,notes,idempotency_key,created_by,created_at) "
        "VALUES (?,?,?,?,?,?,?,'posted',?,?,?,?)",
        (did, number, order_id, order["branch_id"], warehouse_id, location_id, dispatch_date,
         clean_str(data.get("notes"), 400), idem, user["id"], ts))
    for ol, qty, ctx in validated:
        movement_id = None
        if ctx["product_type"] == "product":
            active_res = conn.execute(
                "SELECT * FROM sales_order_reservations WHERE order_line_id=? AND status='active' ORDER BY rowid",
                (ol["id"],)).fetchall()
            total_reserved = Decimal("0")
            if active_res:
                for rr in active_res:
                    if (rr["warehouse_id"] != warehouse_id
                            or (rr["location_id"] or "") != (location_id or "")):
                        raise _SalesError(400, "el despacho no coincide con el almacen/ubicacion de la reserva del pedido")
                    total_reserved += _inv_dec(rr["quantity"])
                for rr in active_res:
                    _inventory_service_release_reservation(conn, rr["reservation_id"])
                residual = total_reserved - qty
                new_status = "consumed" if residual <= 0 else "released"
                for rr in active_res:
                    conn.execute("UPDATE sales_order_reservations SET status=?, updated_at=? WHERE id=?",
                                 (new_status, ts, rr["id"]))
            movement_id = _inventory_service_outbound(
                conn, ol["variant_id"], ol["product_id"], warehouse_id, location_id, qty,
                "Despacho %s pedido %s" % (number, order["number"]),
                "sales_dispatch", did, user["id"])
            if active_res and residual > 0:
                new_rid = _inventory_service_reserve(
                    conn, user, ol["variant_id"], warehouse_id, location_id, residual,
                    "Reserva remanente despacho %s pedido %s" % (number, order["number"]),
                    "sales_order", order_id)
                conn.execute(
                    "INSERT INTO sales_order_reservations (id,order_id,order_line_id,reservation_id,"
                    "warehouse_id,location_id,quantity,status,created_by,created_at,updated_at) "
                    "VALUES (?,?,?,?,?,?,?,'active',?,?,?)",
                    (new_id("sor_"), order_id, ol["id"], new_rid, warehouse_id, location_id,
                     _inv_str(residual), user["id"], ts, ts))
        _sales_add_qty(conn, "sales_order_lines", "dispatched_quantity", ol["id"], qty)
        conn.execute(
            "INSERT INTO sales_dispatch_lines (id,dispatch_id,sales_order_line_id,product_id,"
            "variant_id,quantity,movement_id,created_at) VALUES (?,?,?,?,?,?,?,?)",
            (new_id("sdln_"), did, ol["id"], ol["product_id"], ol["variant_id"],
             _inv_str(qty), movement_id, ts))
    _sales_recalculate_order_status(conn, order_id, ts)
    return did, False


def _sales_receive_return_tx(conn, user, return_id, data):
    idem = clean_str(data.get("idempotency_key"), 80)
    if idem:
        ex = conn.execute("SELECT id FROM sales_returns WHERE receive_idempotency_key=?", (idem,)).fetchone()
        if ex:
            if ex["id"] != return_id:
                raise _SalesError(409, "clave de idempotencia usada en otra devolucion", "idempotency_conflict")
            return ex["id"], True
    row = conn.execute("SELECT * FROM sales_returns WHERE id=?", (return_id,)).fetchone()
    if not row:
        raise _SalesError(404, "devolucion no encontrada")
    _sales_branch_or_error(conn, user, row["branch_id"])
    if row["status"] == "received":
        raise _SalesError(409, "la devolucion ya fue recibida", "already_received")
    if row["status"] != "approved":
        raise _SalesError(409, "solo se recibe una devolucion aprobada", "return_not_approved")
    lines = conn.execute(
        "SELECT rl.*, il.product_id, il.variant_id FROM sales_return_lines rl "
        "JOIN sales_invoice_lines il ON il.id=rl.invoice_line_id WHERE rl.sales_return_id=?",
        (return_id,)).fetchall()
    if not lines:
        raise _SalesError(400, "la devolucion no tiene lineas")
    warehouse_id = clean_str(data.get("warehouse_id"), 64) or None
    location_id = clean_str(data.get("location_id"), 64) or None
    overrides = {}
    raw_ov = data.get("lines")
    if raw_ov is not None:
        if not isinstance(raw_ov, list):
            raise _SalesError(400, "lines debe ser una lista")
        for it in raw_ov:
            if isinstance(it, dict):
                lid = clean_str(it.get("line_id"), 64)
                if lid:
                    overrides[lid] = (clean_str(it.get("warehouse_id"), 64) or None,
                                      clean_str(it.get("location_id"), 64) or None)
    ts = _cat_now()
    # validar lineas con reposicion antes de mover
    valid = []
    for ln in lines:
        wh = warehouse_id
        loc = location_id
        if ln["id"] in overrides:
            ow, oloc = overrides[ln["id"]]
            if ow:
                wh = ow
            if oloc:
                loc = oloc
        disp = (ln["disposition"] or "restock").strip().lower()
        ctx = None
        if disp == "restock":
            if not wh:
                raise _SalesError(400, "warehouse_id requerido para recibir lineas con reposicion")
            whrow = _inv_warehouse_or_error(conn, user, wh)
            if whrow["branch_id"] != row["branch_id"]:
                raise _SalesError(400, "el almacen no pertenece a la sucursal de la devolucion")
            _inv_location_or_error(conn, loc, wh)
            if not ln["product_id"] or not ln["variant_id"]:
                raise _SalesError(400, "linea de devolucion sin producto/variante inventariable para reposicion")
            ctx = _products_service_line_context(conn, ln["product_id"], ln["variant_id"], active_required=False)
            if ctx["product_type"] != "product":
                raise _SalesError(400, "no se repone inventario para un servicio")
        valid.append((ln, disp, wh, loc, ctx))
    for ln, disp, wh, loc, ctx in valid:
        if disp == "restock":
            mid = _inventory_service_return_in(
                conn, ln["variant_id"], ln["product_id"], wh, loc, _inv_dec(ln["quantity"]),
                "Recepcion devolucion %s" % row["number"], return_id, user["id"])
            conn.execute(
                "UPDATE sales_return_lines SET movement_id=?, received_warehouse_id=?, "
                "received_location_id=?, updated_at=? WHERE id=?",
                (mid, wh, loc, ts, ln["id"]))
        else:
            conn.execute("UPDATE sales_return_lines SET received_warehouse_id=?, received_location_id=?, "
                         "updated_at=? WHERE id=?", (None, None, ts, ln["id"]))
    conn.execute("UPDATE sales_returns SET status='received', received_by=?, received_at=?, "
                 "receive_idempotency_key=?, updated_at=? WHERE id=?",
                 (user["id"], ts, idem, ts, return_id))
    return return_id, False


def _sales_post_payment_tx(conn, user, payment_id, data):
    _sales_require_permission(conn, user, "sales.payments.post")
    idem = clean_str(data.get("idempotency_key"), 80)
    row = conn.execute("SELECT * FROM sales_payments WHERE id=?", (payment_id,)).fetchone()
    if not row:
        raise _SalesError(404, "pago no encontrado")
    if row["status"] == "posted":
        if idem and idem == row["post_idempotency_key"]:
            return payment_id, True
        raise _SalesError(409, "el pago ya fue contabilizado", "already_posted")
    if row["status"] == "voided":
        raise _SalesError(409, "el pago esta anulado", "payment_voided")
    if idem and conn.execute("SELECT 1 FROM sales_payments WHERE post_idempotency_key=? AND id<>?",
                             (idem, payment_id)).fetchone():
        raise _SalesError(409, "clave de idempotencia usada en otro pago", "idempotency_conflict")
    _contacts_service_client(conn, row["contact_id"], require_client=True, require_active=True)
    _finance_payment_method_or_error(conn, row["payment_method_id"])
    _sales_currency(conn, row["currency"])
    raw_allocs = data.get("allocations", [])
    if raw_allocs is None:
        raw_allocs = []
    if not isinstance(raw_allocs, list) or len(raw_allocs) > 200:
        raise _SalesError(400, "allocations debe ser una lista")
    alloc_map = {}
    for item in raw_allocs:
        if not isinstance(item, dict):
            raise _SalesError(400, "cada aplicacion debe ser un objeto")
        inv_id = clean_str(item.get("invoice_id"), 64)
        if not inv_id:
            raise _SalesError(400, "invoice_id requerido en cada aplicacion")
        amt = _sales_cents_from(item, "amount", "amount_cents", required=True, allow_zero=False,
                                label="amount")
        alloc_map[inv_id] = alloc_map.get(inv_id, 0) + amt
    total_alloc = sum(alloc_map.values())
    if total_alloc > row["amount_cents"]:
        raise _SalesError(409, "las aplicaciones superan el importe del pago", "allocation_exceeds_payment",
                          {"payment_amount": row["amount_cents"], "allocated": total_alloc})
    for inv_id, amt in alloc_map.items():
        inv = conn.execute("SELECT * FROM sales_invoices WHERE id=?", (inv_id,)).fetchone()
        if not inv:
            raise _SalesError(404, "factura no encontrada")
        if inv["branch_id"] and not _sales_can_branch(conn, user, inv["branch_id"]):
            raise _SalesError(403, "sin acceso a la sucursal de la factura", "branch_denied")
        if inv["status"] not in ("issued", "partially_paid"):
            raise _SalesError(409, "la factura no admite pagos en su estado actual (%s)" % inv["status"],
                              "invoice_not_payable")
        if inv["currency"] != row["currency"]:
            raise _SalesError(400, "la moneda del pago no coincide con la factura")
        if inv["contact_id"] != row["contact_id"]:
            raise _SalesError(400, "la factura pertenece a otro cliente")
        balance = inv["grand_total_cents"] - inv["credited_total_cents"] - inv["paid_total_cents"]
        if amt > balance:
            raise _SalesError(409, "la aplicacion excede el saldo pendiente de la factura",
                              "allocation_exceeds_balance",
                              {"invoice_id": inv_id, "balance_due": balance})
    ts = _cat_now()
    account_id = row["account_id"] if "account_id" in set(row.keys()) else None
    fid = _finance_create_transaction(
        conn, source_type="sales_payment", source_id=payment_id, direction="in",
        amount_cents=row["amount_cents"], currency=row["currency"],
        payment_method_id=row["payment_method_id"], contact_id=row["contact_id"],
        transaction_date=row["payment_date"], reference=row["reference"], created_by=user["id"],
        account_id=account_id)
    for inv_id, amt in alloc_map.items():
        conn.execute(
            "INSERT INTO sales_payment_allocations (id,payment_id,invoice_id,amount_cents,created_at,"
            "created_by) VALUES (?,?,?,?,?,?)",
            (new_id("spal_"), payment_id, inv_id, amt, ts, user["id"]))
    for inv_id in alloc_map:
        _sales_recalculate_invoice_paid(conn, inv_id, ts)
    conn.execute("UPDATE sales_payments SET status='posted', posted_by=?, posted_at=?, "
                 "post_idempotency_key=?, financial_transaction_id=?, updated_at=? WHERE id=?",
                 (user["id"], ts, idem, fid, ts, payment_id))
    return payment_id, False


def _sales_issue_invoice_tx(conn, user, invoice_id, data):
    _sales_require_permission(conn, user, "sales.invoices.issue")
    idem = clean_str(data.get("idempotency_key"), 80)
    row = conn.execute("SELECT * FROM sales_invoices WHERE id=?", (invoice_id,)).fetchone()
    if not row:
        raise _SalesError(404, "factura no encontrada")
    if row["branch_id"]:
        _sales_branch_or_error(conn, user, row["branch_id"])
    if row["status"] != "draft":
        if row["status"] in ("issued", "partially_paid", "paid") and idem and idem == row["issue_idempotency_key"]:
            return invoice_id, True
        raise _SalesError(409, "la factura ya fue emitida (estado: %s)" % row["status"], "already_issued")
    if idem and conn.execute("SELECT 1 FROM sales_invoices WHERE issue_idempotency_key=? AND id<>?",
                             (idem, invoice_id)).fetchone():
        raise _SalesError(409, "clave de idempotencia usada en otra factura", "idempotency_conflict")
    _contacts_service_client(conn, row["contact_id"], require_client=True, require_active=True)
    lines = conn.execute("SELECT * FROM sales_invoice_lines WHERE invoice_id=? ORDER BY position, id",
                         (invoice_id,)).fetchall()
    if not lines:
        raise _SalesError(400, "la factura no tiene lineas")
    issue_date = _sales_date(data.get("issue_date", row["issue_date"] or _sales_today()),
                             required=True, field="issue_date")
    due_date = _sales_date(data.get("due_date", row["due_date"]), field="due_date")
    if due_date and due_date < issue_date:
        raise _SalesError(400, "due_date no puede ser anterior a issue_date")
    # recalcular y validar cada linea con los importes almacenados
    calc_lines = []
    for ln in lines:
        qty = _inv_dec(ln["quantity"])
        rate = _sales_tax_rate(ln["tax_rate"])
        gross, disc, tax, total = _sales_calc_line(qty, ln["unit_price_cents"],
                                                   ln["discount_amount_cents"], rate)
        calc_lines.append((ln, qty, rate, tax, total))
    order_row = None
    dispatch_row = None
    if row["sales_order_id"]:
        order_row = conn.execute("SELECT * FROM sales_orders WHERE id=?", (row["sales_order_id"],)).fetchone()
        if not order_row:
            raise _SalesError(404, "pedido de la factura no encontrado")
        _sales_branch_or_error(conn, user, order_row["branch_id"])
        if order_row["status"] in ("draft", "cancelled"):
            raise _SalesError(409, "no se factura un pedido borrador o cancelado", "order_not_invoiceable")
        for ln, qty, _rate, _tax, _total in calc_lines:
            olid = ln["sales_order_line_id"]
            if not olid:
                raise _SalesError(400, "factura de pedido con linea sin sales_order_line_id")
            ol = conn.execute("SELECT * FROM sales_order_lines WHERE id=? AND order_id=?",
                              (olid, row["sales_order_id"])).fetchone()
            if not ol:
                raise _SalesError(404, "linea de pedido no encontrada")
            remaining = _inv_dec(ol["quantity"]) - _inv_dec(ol["invoiced_quantity"])
            if qty > remaining:
                raise _SalesError(409, "la cantidad facturada excede lo pendiente del pedido",
                                  "invoice_exceeds_order", {"order_line_id": olid,
                                                            "remaining": _inv_str(remaining)})
    if row["sales_dispatch_id"]:
        dispatch_row = conn.execute("SELECT * FROM sales_dispatches WHERE id=?",
                                    (row["sales_dispatch_id"],)).fetchone()
        if not dispatch_row:
            raise _SalesError(404, "entrega de la factura no encontrada")
        _sales_branch_or_error(conn, user, dispatch_row["branch_id"])
        if order_row and dispatch_row["sales_order_id"] != order_row["id"]:
            raise _SalesError(400, "la entrega no corresponde al pedido de la factura")
        for ln, qty, _rate, _tax, _total in calc_lines:
            dlid = ln["sales_dispatch_line_id"] if "sales_dispatch_line_id" in set(ln.keys()) else None
            if not dlid:
                raise _SalesError(400, "factura de entrega con linea sin sales_dispatch_line_id")
            dl = conn.execute("SELECT * FROM sales_dispatch_lines WHERE id=? AND dispatch_id=?",
                              (dlid, dispatch_row["id"])).fetchone()
            if not dl:
                raise _SalesError(404, "linea de entrega no encontrada")
            remaining = _inv_dec(dl["quantity"]) - _inv_dec(dl["invoiced_quantity"] or "0")
            if qty > remaining:
                raise _SalesError(409, "la cantidad facturada excede lo pendiente de la entrega",
                                  "invoice_exceeds_delivery",
                                  {"dispatch_line_id": dlid, "remaining": _inv_str(remaining)})
    ftype = clean_str(data.get("fiscal_document_type", row["fiscal_document_type"]), 40)
    fseqid = clean_str(data.get("fiscal_sequence_id", row["fiscal_sequence_id"]), 64) or None
    if fseqid and not ftype:
        sr = conn.execute("SELECT document_type FROM fiscal_document_sequences WHERE id=?", (fseqid,)).fetchone()
        if sr:
            ftype = sr["document_type"]
    seq_id, fnumber, ftype = _sales_allocate_fiscal_number(conn, ftype, fseqid, issue_date)
    ts = _cat_now()
    # actualizar lineas con calculo reproducible y sumas
    subtotal, discount, tax_total, grand = 0, 0, 0, 0
    for ln, qty, rate, tax, total in calc_lines:
        gross, disc, _tax2, _tot2 = _sales_calc_line(qty, ln["unit_price_cents"],
                                                     ln["discount_amount_cents"], rate)
        conn.execute("UPDATE sales_invoice_lines SET tax_amount_cents=?, line_total_cents=?, updated_at=? "
                     "WHERE id=?", (tax, total, ts, ln["id"]))
        subtotal += gross
        discount += disc
        tax_total += tax
        grand += total
    if order_row:
        for ln, qty, _rate, _tax, _total in calc_lines:
            _sales_add_qty(conn, "sales_order_lines", "invoiced_quantity",
                           ln["sales_order_line_id"], qty)
        _sales_recalculate_order_status(conn, order_row["id"], ts)
    if dispatch_row:
        for ln, qty, _rate, _tax, _total in calc_lines:
            dlid = ln["sales_dispatch_line_id"]
            dl = conn.execute("SELECT * FROM sales_dispatch_lines WHERE id=? AND dispatch_id=?",
                              (dlid, dispatch_row["id"])).fetchone()
            new_qty = _inv_dec(dl["invoiced_quantity"] or "0") + qty
            conn.execute("UPDATE sales_dispatch_lines SET invoiced_quantity=? WHERE id=?",
                         (_inv_str(new_qty), dlid))
    fiscal_status = "pending" if (fnumber or ftype) else "not_applicable"
    customer_snap = _sales_customer_snapshot(conn, row["contact_id"])
    issuer_snap = _sales_issuer_snapshot(conn)
    conn.execute(
        "UPDATE sales_invoices SET status='issued', document_status='issued', fiscal_status=?, "
        "issue_date=?, due_date=?, subtotal_cents=?, "
        "discount_total_cents=?, tax_total_cents=?, grand_total_cents=?, paid_total_cents=0, "
        "credited_total_cents=0, balance_due_cents=?, fiscal_document_type=?, fiscal_document_number=?, "
        "fiscal_sequence_id=?, customer_snapshot=?, issuer_snapshot=?, issued_at=?, "
        "issue_idempotency_key=?, updated_at=? WHERE id=?",
        (fiscal_status, issue_date, due_date, subtotal, discount, tax_total, grand, grand, ftype, fnumber,
         seq_id or None, customer_snap, issuer_snap, ts, idem, ts, invoice_id))
    import json as _json
    row2 = conn.execute("SELECT * FROM sales_invoices WHERE id=?", (invoice_id,)).fetchone()
    lines2 = conn.execute("SELECT * FROM sales_invoice_lines WHERE invoice_id=? ORDER BY position, id",
                          (invoice_id,)).fetchall()
    rep = _sales_build_invoice_representation(conn, row2, lines2, immutable=True)
    conn.execute("UPDATE sales_invoices SET representation_snapshot=?, template_key=?, updated_at=? WHERE id=?",
                 (_json.dumps(rep, ensure_ascii=False, sort_keys=True), rep.get("template", "classic"),
                  ts, invoice_id))
    return invoice_id, False


def _sales_issue_credit_note_tx(conn, user, cn_id, data):
    _sales_require_permission(conn, user, "sales.credit_notes.issue")
    idem = clean_str(data.get("idempotency_key"), 80)
    row = conn.execute("SELECT * FROM sales_credit_notes WHERE id=?", (cn_id,)).fetchone()
    if not row:
        raise _SalesError(404, "nota de credito no encontrada")
    inv = conn.execute("SELECT * FROM sales_invoices WHERE id=?", (row["invoice_id"],)).fetchone()
    if not inv:
        raise _SalesError(404, "factura referenciada no encontrada")
    if inv["branch_id"]:
        _sales_branch_or_error(conn, user, inv["branch_id"])
    if row["status"] != "draft":
        if row["status"] == "issued" and idem and idem == row["issue_idempotency_key"]:
            return cn_id, True
        raise _SalesError(409, "la nota de credito ya fue emitida (estado: %s)" % row["status"],
                          "already_issued")
    if idem and conn.execute("SELECT 1 FROM sales_credit_notes WHERE issue_idempotency_key=? AND id<>?",
                             (idem, cn_id)).fetchone():
        raise _SalesError(409, "clave de idempotencia usada en otra nota de credito", "idempotency_conflict")
    if inv["status"] not in ("issued", "partially_paid", "paid"):
        raise _SalesError(409, "la factura no admite nota de credito en su estado actual (%s)" % inv["status"],
                          "invoice_not_creditable")
    if row["currency"] != inv["currency"]:
        raise _SalesError(400, "la moneda de la nota no coincide con la factura")
    lines = conn.execute(
        "SELECT cl.*, il.invoice_id AS inv_invoice_id, il.quantity AS inv_qty, "
        "il.returned_quantity AS inv_ret, il.credited_quantity AS inv_cred "
        "FROM sales_credit_note_lines cl "
        "JOIN sales_invoice_lines il ON il.id=cl.invoice_line_id WHERE cl.credit_note_id=? "
        "ORDER BY cl.position, cl.id", (cn_id,)).fetchall()
    if not lines:
        raise _SalesError(400, "la nota de credito no tiene lineas")
    issue_date = _sales_date(data.get("issue_date", row["issue_date"] or _sales_today()),
                             required=True, field="issue_date")
    calc = []
    for ln in lines:
        if ln["inv_invoice_id"] != inv["id"]:
            raise _SalesError(400, "linea de nota no pertenece a la factura")
        qty = _inv_dec(ln["quantity"])
        avail = _inv_dec(ln["inv_qty"]) - _inv_dec(ln["inv_ret"]) - _inv_dec(ln["inv_cred"])
        if qty > avail:
            raise _SalesError(409, "la cantidad acreditada excede la disponible de la linea",
                              "credit_exceeds_quantity",
                              {"invoice_line_id": ln["invoice_line_id"], "available": _inv_str(avail)})
        rate = _sales_tax_rate(ln["tax_rate"])
        gross, disc, tax, total = _sales_calc_line(qty, ln["unit_price_cents"],
                                                   ln["discount_amount_cents"], rate)
        calc.append((ln, qty, gross, disc, tax, total))
    subtotal = sum(x[2] for x in calc)
    discount = sum(x[3] for x in calc)
    tax_total = sum(x[4] for x in calc)
    grand = sum(x[5] for x in calc)
    available_money = inv["grand_total_cents"] - inv["credited_total_cents"]
    if grand > available_money:
        raise _SalesError(409, "la nota de credito excede el saldo acreditable de la factura",
                          "credit_exceeds_invoice", {"available": available_money})
    ftype = clean_str(data.get("fiscal_document_type", row["fiscal_document_type"]), 40)
    fseqid = clean_str(data.get("fiscal_sequence_id", row["fiscal_sequence_id"]), 64) or None
    if fseqid and not ftype:
        sr = conn.execute("SELECT document_type FROM fiscal_document_sequences WHERE id=?", (fseqid,)).fetchone()
        if sr:
            ftype = sr["document_type"]
    seq_id, fnumber, ftype = _sales_allocate_fiscal_number(conn, ftype, fseqid, issue_date)
    ts = _cat_now()
    for ln, qty, gross, disc, tax, total in calc:
        conn.execute("UPDATE sales_credit_note_lines SET tax_amount_cents=?, line_total_cents=? WHERE id=?",
                     (tax, total, ln["id"]))
        _sales_add_qty(conn, "sales_invoice_lines", "credited_quantity", ln["invoice_line_id"], qty)
    _sales_apply_credit_delta(conn, inv["id"], grand, ts)
    cn_fiscal_status = "pending" if (fnumber or ftype) else "not_applicable"
    conn.execute(
        "UPDATE sales_credit_notes SET status='issued', issue_date=?, subtotal_cents=?, "
        "discount_total_cents=?, tax_total_cents=?, grand_total_cents=?, fiscal_document_type=?, "
        "fiscal_document_number=?, fiscal_sequence_id=?, fiscal_status=?, issued_at=?, "
        "issue_idempotency_key=?, updated_at=? WHERE id=?",
        (issue_date, subtotal, discount, tax_total, grand, ftype, fnumber, seq_id or None,
         cn_fiscal_status, ts, idem, ts, cn_id))
    return cn_id, False


def _create_subscription(conn, cid, plan_id, status, trial_days=0, period_days=0):
    """Inserta una suscripcion (la mas reciente manda). No hace commit."""
    ts = now_iso()
    sid = new_id("sb_")
    trial_end = _iso_plus_days(trial_days) if status == "trial" else ""
    period_end = _iso_plus_days(period_days) if period_days else ""
    conn.execute("INSERT INTO subscriptions (id,company_id,plan_id,status,trial_end,period_end,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?)",
                 (sid, cid, plan_id, status, trial_end, period_end, ts, ts))
    return sid


def _latest_subscription(conn, cid):
    return conn.execute("""SELECT s.*, p.name AS plan_name, p.slug AS plan_slug,
        p.price_cents AS plan_price_cents, p.max_users AS plan_max_users
        FROM subscriptions s LEFT JOIN plans p ON p.id=s.plan_id
        WHERE s.company_id=? ORDER BY s.rowid DESC LIMIT 1""", (cid,)).fetchone()


READONLY_GRACE_DAYS = 7  # dias de solo lectura tras vencer trial/periodo antes del bloqueo


def _subscription_access(conn, urow):
    """Modo de acceso segun empresa+suscripcion: ("full"|"readonly"|"blocked", mensaje).
    Fail-closed: sin empresa o sin suscripcion se bloquea (el super-admin nunca)."""
    keys = urow.keys() if hasattr(urow, "keys") else []
    if "is_super" in keys and urow["is_super"]:
        return "full", ""
    cid = urow["company_id"] if "company_id" in keys else ""
    if not cid:
        return "blocked", "tu usuario no pertenece a ninguna empresa; contacta al administrador de la plataforma"
    crow = conn.execute("SELECT active FROM companies WHERE id=?", (cid,)).fetchone()
    if crow and not crow["active"]:
        return "blocked", "esta empresa esta desactivada; contacta al administrador de la plataforma"
    sub = _latest_subscription(conn, cid)
    if not sub:
        return "blocked", "esta empresa no tiene una suscripcion activa; contacta al administrador de la plataforma"
    st, now = sub["status"], now_iso()
    if st in ("trial", "active"):
        end = sub["trial_end"] if st == "trial" else sub["period_end"]
        if not end or now <= end:
            return "full", ""
        if now <= _iso_add_days(end, READONLY_GRACE_DAYS):
            que = "el periodo de prueba" if st == "trial" else "la suscripcion"
            return "readonly", ("%s de esta empresa vencio: esta en solo lectura por %d dias. Renuevala en el panel de la plataforma para volver a operar." % (que.capitalize(), READONLY_GRACE_DAYS))
        que = "el periodo de prueba" if st == "trial" else "la suscripcion"
        return "blocked", ("%s de esta empresa vencio; contacta al administrador de la plataforma para renovarlo" % que)
    if st == "past_due":
        end = sub["period_end"] or sub["updated_at"]
        if end and now > _iso_add_days(end, READONLY_GRACE_DAYS):
            return "blocked", "la suscripcion de esta empresa tiene un pago pendiente vencido; contacta al administrador de la plataforma"
        return "readonly", "la suscripcion de esta empresa tiene un pago pendiente: esta en solo lectura. Regulariza el pago en el panel de la plataforma."
    if st in ("canceled", "expired"):
        return "blocked", "la suscripcion de esta empresa esta cancelada; contacta al administrador de la plataforma"
    return "full", ""


def _access_block(conn, urow):
    """Mensaje si el acceso esta bloqueado (login/sesion); '' si entra (full o readonly)."""
    mode, msg = _subscription_access(conn, urow)
    return msg if mode == "blocked" else ""


def _readonly_block(conn, urow):
    """Mensaje si el usuario esta en solo lectura y no puede mutar."""
    mode, msg = _subscription_access(conn, urow)
    return msg if mode == "readonly" else ""


SUB_STATUSES = ("trial", "active", "past_due", "canceled", "expired")


def _memberships_of(conn, user_id):
    return conn.execute("""SELECT m.*, co.name AS company_name FROM memberships m
        LEFT JOIN companies co ON co.id=m.company_id WHERE m.user_id=? ORDER BY m.created_at, m.rowid""",
                        (user_id,)).fetchall()


def _active_membership(conn, user_id, cid):
    if not cid:
        return None
    return conn.execute("SELECT * FROM memberships WHERE user_id=? AND company_id=? AND active=1", (user_id, cid)).fetchone()


def _first_active_membership(conn, user_id):
    return conn.execute("SELECT * FROM memberships WHERE user_id=? AND active=1 ORDER BY created_at, rowid LIMIT 1", (user_id,)).fetchone()


def _default_company_id(conn, urow):
    """Empresa por defecto de un usuario: su company_id legado si tiene membresia activa, o la primera activa."""
    keys = urow.keys() if hasattr(urow, "keys") else []
    uid = urow["id"] if "id" in keys else ""
    legacy = urow["company_id"] if "company_id" in keys else ""
    if legacy and _active_membership(conn, uid, legacy):
        return legacy
    first = _first_active_membership(conn, uid)
    return first["company_id"] if first else (legacy or "")


def _plan_public(row):
    return {"id": row["id"], "name": row["name"], "slug": row["slug"],
            "price_cents": row["price_cents"], "price": (row["price_cents"] or 0) / 100,
            "currency": row["currency"], "max_users": row["max_users"],
            "description": row["description"], "active": bool(row["active"])}


def _subscription_public(row):
    if not row:
        return None
    keys = row.keys()
    return {"id": row["id"], "company_id": row["company_id"], "plan_id": row["plan_id"],
            "plan_name": row["plan_name"] if "plan_name" in keys else "",
            "status": row["status"], "trial_end": row["trial_end"], "period_end": row["period_end"],
            "created_at": row["created_at"], "updated_at": row["updated_at"]}


def _company_public(conn, crow):
    sub = _latest_subscription(conn, crow["id"]) if crow["id"] else None
    return {"id": crow["id"], "name": crow["name"], "slug": crow["slug"],
            "active": bool(crow["active"]), "created_at": crow["created_at"],
            "users": conn.execute("SELECT COUNT(*) c FROM users WHERE company_id=?", (crow["id"],)).fetchone()["c"],
            "active_users": conn.execute("SELECT COUNT(*) c FROM users WHERE company_id=? AND active=1", (crow["id"],)).fetchone()["c"],
            "subscription": _subscription_public(sub)}


def _super_stats(conn):
    """Metricas de la plataforma para el panel /super/: empresas, suscripciones,
    visitas a la landing y conversion (visita -> clic -> empresa creada)."""
    companies = conn.execute("SELECT * FROM companies ORDER BY created_at DESC").fetchall()
    latest = {}
    for r in conn.execute("SELECT * FROM subscriptions ORDER BY rowid DESC").fetchall():
        latest.setdefault(r["company_id"], r)
    plans = {r["id"]: r for r in conn.execute("SELECT * FROM plans").fetchall()}
    by_status, by_plan, mrr = {}, {}, 0
    for cid, sub in latest.items():
        by_status[sub["status"]] = by_status.get(sub["status"], 0) + 1
        pr = plans.get(sub["plan_id"])
        if pr:
            by_plan[pr["name"]] = by_plan.get(pr["name"], 0) + 1
            if sub["status"] == "active":
                mrr += pr["price_cents"] or 0
    def ev_count(kind, since=""):
        sql = "SELECT COUNT(*) c FROM events WHERE kind=?"
        args = [kind]
        if since:
            sql += " AND created_at>=?"
            args.append(since)
        return conn.execute(sql, args).fetchone()["c"]
    since30 = _iso_plus_days(-30)
    visits = ev_count("visit")
    visits30 = ev_count("visit", since30)
    ctas = ev_count("cta")
    created = ev_count("company_created")
    today = time.strftime("%Y-%m-%d", time.gmtime())
    visits_today = ev_count("visit", today)
    uniq30 = conn.execute("SELECT COUNT(DISTINCT ip) c FROM events WHERE kind='visit' AND ip<>'' AND created_at>=?", (since30,)).fetchone()["c"]
    # visitas por dia (ultimos 14 dias, con ceros)
    since14 = _iso_plus_days(-13)[:10]
    per_day = {r["day"]: r["c"] for r in conn.execute(
        "SELECT substr(created_at,1,10) AS day, COUNT(*) c FROM events WHERE kind='visit' AND created_at>=? GROUP BY day", (since14,)).fetchall()}
    days = []
    for i in range(13, -1, -1):
        d = time.strftime("%Y-%m-%d", time.gmtime(time.time() - i * 86400))
        days.append({"day": d, "count": per_day.get(d, 0)})
    recent_events = [{"kind": r["kind"], "path": r["path"], "ip": r["ip"],
                      "company_id": r["company_id"], "created_at": r["created_at"]}
                     for r in conn.execute("SELECT * FROM events ORDER BY rowid DESC LIMIT 15").fetchall()]
    return {
        "totals": {
            "companies": len(companies),
            "active_companies": sum(1 for c in companies if c["active"]),
            "users": conn.execute("SELECT COUNT(*) c FROM users").fetchone()["c"],
            "active_users": conn.execute("SELECT COUNT(*) c FROM users WHERE active=1").fetchone()["c"],
            "visits": visits, "visits_30d": visits30, "visits_today": visits_today,
            "unique_ips_30d": uniq30, "cta_clicks": ctas, "companies_created": created,
            "ctr_pct": round(100.0 * ctas / visits, 1) if visits else 0,
            "trial_conv_pct": round(100.0 * created / visits, 1) if visits else 0,
            "mrr_cents": mrr,
        },
        "by_status": by_status,
        "by_plan": [{"plan": k, "count": v} for k, v in sorted(by_plan.items())],
        "visits_by_day": days,
        "recent_events": recent_events,
        "recent_companies": [_company_public(conn, c) for c in companies[:10]],
    }


def migrate_legacy_tenant(core_conn):
    """Una sola vez: lleva la base monolito anterior a formato multi-empresa.

    Copia cada tabla del tenant (settings, IA y las de cada modulo ya
    registradas) a tenants/co_default.db, VERIFICA los conteos y solo
    entonces inserta la empresa, asigna los usuarios y borra las tablas
    viejas de la base central. Si algo falla no se borra nada y se
    puede reintentar en el siguiente arranque."""
    if core_conn.execute("SELECT COUNT(*) c FROM companies").fetchone()["c"] > 0:
        return
    if core_conn.execute("SELECT COUNT(*) c FROM users").fetchone()["c"] == 0:
        return
    legacy_company, logo_fname = "", ""
    main_tables = {r[0] for r in core_conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "settings" in main_tables:
        legacy_company = get_setting(core_conn, "company", "")
        logo_fname = get_setting(core_conn, "company_logo", "")
    cid = "co_default"
    tconn = tenant_db(cid)  # crea el esquema del tenant + tablas de modulos (vacias)
    tenant_tables = {r[0] for r in tconn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    tconn.close()
    tpath = tenant_path(cid)
    copy_tables = sorted(t for t in tenant_tables if t in main_tables)
    core_conn.commit()
    core_conn.execute("PRAGMA foreign_keys=OFF")  # la copia es completa: el orden alfabetico no debe importar
    core_conn.execute("ATTACH DATABASE ? AS tenant", (tpath,))
    try:
        for t in copy_tables:
            if t in ("settings", "installed_modules"):
                core_conn.execute('DELETE FROM tenant."%s"' % t)  # defaults recien creados: manda lo legacy
            main_cols = [r[1] for r in core_conn.execute('PRAGMA main.table_info("%s")' % t)]
            tenant_cols = {r[1] for r in core_conn.execute('PRAGMA tenant.table_info("%s")' % t)}
            cols = [c for c in main_cols if c in tenant_cols]
            if not cols:
                continue
            collist = ",".join('"%s"' % c for c in cols)
            core_conn.execute('INSERT OR IGNORE INTO tenant."%s" (%s) SELECT %s FROM main."%s"' % (t, collist, collist, t))
        core_conn.commit()
        for t in copy_tables:
            n_main = core_conn.execute('SELECT COUNT(*) FROM main."%s"' % t).fetchone()[0]
            n_ten = core_conn.execute('SELECT COUNT(*) FROM tenant."%s"' % t).fetchone()[0]
            if n_main != n_ten:
                raise RuntimeError("migracion: conteo distinto en %s (origen %d, tenant %d); no se borro nada" % (t, n_main, n_ten))
    except Exception:
        core_conn.rollback()
        raise
    finally:
        try:
            core_conn.rollback()
        except Exception:
            pass
        core_conn.execute("DETACH DATABASE tenant")
        core_conn.execute("PRAGMA foreign_keys=ON")
    ts = now_iso()
    core_conn.execute("INSERT INTO companies (id, name, slug, active, created_at) VALUES (?,?,?,?,?)",
                      (cid, legacy_company or "Mi empresa", "default", 1, ts))
    core_conn.execute("UPDATE users SET company_id=? WHERE company_id=''", (cid,))
    first_admin = core_conn.execute("SELECT id FROM users WHERE role='admin' ORDER BY created_at LIMIT 1").fetchone()
    if first_admin:
        core_conn.execute("UPDATE users SET is_super=1 WHERE id=?", (first_admin["id"],))
    core_conn.commit()
    if logo_fname and logo_fname == os.path.basename(logo_fname):
        src = os.path.join(BASE, "uploads", logo_fname)
        if os.path.isfile(src):
            import shutil as _sh
            dst_dir = os.path.join(BASE, "uploads", cid)
            os.makedirs(dst_dir, exist_ok=True)
            _sh.copyfile(src, os.path.join(dst_dir, logo_fname))
    for t in copy_tables:
        core_conn.execute('DROP TABLE IF EXISTS "%s"' % t)
    core_conn.commit()
    print("ERP: migracion multitenant completa (empresa co_default, datos en %s)" % tpath, flush=True)

def _strip_prefix(path):
    """Quita el prefijo /erp si viene; las rutas conocidas siguen sin prefijo.
    Las URLs viejas sin prefijo (/api/..., /modules/...) siguen funcionando."""
    if path == APP_PREFIX:
        return "/"
    if path.startswith(APP_PREFIX + "/"):
        return path[len(APP_PREFIX):]
    return path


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


def _token_hash(raw):
    """Hash SHA-256 del token de sesion tal como se guarda en la BD
    (la cookie lleva el token crudo; la BD solo guarda el hash)."""
    return hashlib.sha256(str(raw or "").encode("utf-8")).hexdigest()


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
    keys = row.keys() if hasattr(row, "keys") else []
    return {"id": row["id"], "name": row["name"], "username": row["username"],
            "role": row["role"], "active": bool(row["active"]),
            "company_id": row["company_id"] if "company_id" in keys else "",
            "is_super": bool(row["is_super"]) if "is_super" in keys else False}


USERNAME_RE = re.compile(r"^[a-z0-9_.\-]{3,30}$")  # legado: ya no se usa para login (correos)
EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,80}\.[^@\s]{2,}$")


def _clean_email(v):
    return clean_str(v, 120).lower()


class Ctx:
    """Objetos que el nucleo entrega a cada modulo al registrarse."""

    def setting(self, conn, key, default=""):
        return get_setting(conn, key, default)

    def set_setting(self, conn, key, value):
        set_setting(conn, key, value)

    def now(self):
        return now_iso()

    def tenant_id(self, conn):
        """Id de la empresa dueña de esta conexion (del archivo tenants/<id>.db) o ''."""
        try:
            for r in conn.execute("PRAGMA database_list").fetchall():
                f = r["file"] or ""
                if f.endswith(".db") and os.path.basename(os.path.dirname(f)) == "tenants":
                    return os.path.splitext(os.path.basename(f))[0]
        except Exception:
            pass
        return ""

    def logo_bytes(self, conn):
        """Bytes JPEG del logo de ESTA empresa (subido en Cuenta) o None."""
        fname = get_setting(conn, "company_logo", "")
        if not fname or fname != os.path.basename(fname):
            return None
        cid = self.tenant_id(conn)
        path = os.path.join(BASE, "uploads", cid, fname) if cid else os.path.join(BASE, "uploads", fname)
        if cid == "co_default" and not os.path.isfile(path):
            legacy = os.path.join(BASE, "uploads", fname)
            if os.path.isfile(legacy):
                path = legacy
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


def module_enabled(module_id, conn=None):
    own = False
    if conn is None:
        if not getattr(_LOCAL, "company_id", None):
            return True  # sin empresa en contexto (health, paginas): cargado = visible
        try:
            conn = tenant_db()
            own = True
        except Exception:
            return False
    try:
        row = conn.execute("SELECT enabled FROM installed_modules WHERE id=?", (module_id,)).fetchone()
        return bool(row and row["enabled"])
    except Exception:
        return False
    finally:
        if own:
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
        entry_rec = {
            "manifest": manifest, "id": mid, "dir": mdir, "app_dir": app_dir,
            "name": clean_str(manifest.get("name"), 60) or mid,
            "description": clean_str(manifest.get("description"), 200),
            "version": clean_str(manifest.get("version"), 20),
            "order": manifest.get("order") if isinstance(manifest.get("order"), (int, float)) else 100,
            "icon": clean_str(manifest.get("icon", "icon-512.png"), 80),
            "page": APP_PREFIX + "/modules/%s/" % mid,
            "loaded": False, "error": "", "routes": [], "dashboard": None, "tools": [], "search": None,
        }
        try:
            spec = importlib.util.spec_from_file_location("erp_module_" + mid.replace("-", "_"), entry_path)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            reg = mod.register(Ctx()) or {}
            if callable(reg.get("init_db")):
                entry_rec["init_db"] = reg["init_db"]  # se ejecuta por tenant en tenant_db()
            try:
                entry_rec["schema_version"] = max(1, int(reg.get("schema_version") or 1))
            except (TypeError, ValueError):
                entry_rec["schema_version"] = 1
            entry_rec["migrations"] = {int(k): v for k, v in (reg.get("migrations") or {}).items()
                                       if isinstance(k, (int, str)) and str(k).isdigit() and callable(v)}
            for method, pattern, func in reg.get("routes") or []:
                entry_rec["routes"].append((str(method).upper(), re.compile(pattern), func))
            if callable(reg.get("dashboard")):
                entry_rec["dashboard"] = reg["dashboard"]
            if callable(reg.get("search")):
                entry_rec["search"] = reg["search"]
            for t in reg.get("tools") or []:
                if not isinstance(t, dict) or not callable(t.get("handler")):
                    continue
                tname = clean_str(t.get("name"), 64)
                if not re.match(r"^[a-z0-9_]+$", tname):
                    continue
                entry_rec["tools"].append({
                    "name": tname, "label": clean_str(t.get("label"), 80) or tname,
                    "description": clean_str(t.get("description"), 500),
                    "parameters": t.get("parameters") or {"type": "object", "properties": {}},
                    "handler": t["handler"], "admin": bool(t.get("admin")),
                    "destructive": bool(t.get("destructive")), "module": mid,
                })
            entry_rec["loaded"] = True
            print("ERP: modulo %s v%s cargado (%d ruta(s))" % (mid, entry_rec["version"], len(entry_rec["routes"])), flush=True)
        except Exception as e:
            entry_rec["error"] = str(e)
            print("ERP: modulo %s fallo al cargar: %s" % (mid, e), flush=True)
        REGISTRY[mid] = entry_rec
    conn.commit()


def enabled_modules(conn=None):
    out = [m for m in REGISTRY.values() if m["loaded"] and module_enabled(m["id"], conn)]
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
        _ico = str(s.get("icon") or "").strip()[:24]
        out.append({
            "id": clean_str(s.get("id"), 40),
            "label": clean_str(s.get("label"), 60) or clean_str(s.get("id"), 40),
            "icon": _ico if re.fullmatch(r"[a-z0-9][a-z0-9-]*", _ico) else "•",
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
        "icon": APP_PREFIX + "/modules/%s/%s" % (m["id"], m["icon"].lstrip("/")),
        "url": m["page"], "loaded": m["loaded"], "error": m["error"],
        "enabled": bool(row["enabled"]) if row else module_enabled(m["id"]),
        "routes": len(m["routes"]),
        "shortcuts": module_shortcuts(m),
    }


# ================= IA del nucleo (proveedores + herramientas de modulos) =================
AI_PROVIDERS = {
    "openai": {"label": "OpenAI", "base": "https://api.openai.com/v1", "kind": "openai", "key_required": True,
               "models": ["gpt-4o-mini", "gpt-4o", "gpt-4.1-mini"]},
    "openrouter": {"label": "OpenRouter", "base": "https://openrouter.ai/api/v1", "kind": "openai", "key_required": True,
                   "models": ["openai/gpt-4o-mini", "anthropic/claude-sonnet-4", "google/gemini-2.0-flash-001"]},
    "ollama": {"label": "Ollama (local)", "base": "http://localhost:11434/v1", "kind": "openai", "key_required": False,
               "models": ["llama3.1", "qwen2.5", "llama3.2"]},
    "anthropic": {"label": "Anthropic (Claude)", "base": "https://api.anthropic.com/v1", "kind": "anthropic", "key_required": True,
                  "models": ["claude-sonnet-4-20250514", "claude-3-5-haiku-latest"]},
    "gemini": {"label": "Google (Gemini)", "base": "https://generativelanguage.googleapis.com/v1beta", "kind": "gemini", "key_required": True,
               "models": ["gemini-2.0-flash", "gemini-1.5-flash"]},
}
AI_SYSTEM = ("Eres el asistente IA del ERP. Respondes en español, breve y claro. "
             "Para datos reales del negocio USA las herramientas disponibles, no inventes montos, nombres ni estados. "
             "Las herramientas de escritura o destructivas se detienen para que el usuario confirme en el chat.")


class AIError(Exception):
    pass


# Generaciones de IA en curso (para el boton Detener): (user_id, req_id) -> Event
_AI_ACTIVE = {}
_AI_ACTIVE_LOCK = threading.Lock()


def _ai_begin(user_id, req_id):
    if not req_id:
        return None
    ev = threading.Event()
    with _AI_ACTIVE_LOCK:
        _AI_ACTIVE[(user_id, req_id)] = ev
    return ev


def _ai_end(user_id, req_id, ev):
    if ev is None:
        return
    with _AI_ACTIVE_LOCK:
        if _AI_ACTIVE.get((user_id, req_id)) is ev:
            del _AI_ACTIVE[(user_id, req_id)]


def _ai_stop(user_id, req_id):
    with _AI_ACTIVE_LOCK:
        if req_id:
            ev = _AI_ACTIVE.get((user_id, req_id))
        else:
            ev = None
            for (uid, _rid), e in _AI_ACTIVE.items():
                if uid == user_id and not e.is_set():
                    ev = e
                    break
    if ev is not None:
        ev.set()
        return True
    return False


def _clean_home_order(raw):
    """Valida la lista de ids del Home: strings cortos [a-z0-9_-], sin duplicados."""
    out = []
    if not isinstance(raw, list):
        return out
    for x in raw[:100]:
        v = str(x or "").strip()[:40]
        if v and v not in out and re.fullmatch(r"[a-z0-9_-]+", v):
            out.append(v)
    return out


def _ai_config(conn, override=None):
    override = override or {}
    provider = str(override.get("provider") or get_setting(conn, "ai_provider", "openai"))
    if provider not in AI_PROVIDERS:
        provider = "openai"
    info = AI_PROVIDERS[provider]
    env_key = os.environ.get("ERP_AI_API_KEY", "")
    key = str(override.get("api_key") or "") or env_key or get_setting(conn, "ai_key_" + provider, "")
    model = str(override.get("model") or "") or get_setting(conn, "ai_model_" + provider, "") or info["models"][0]
    if "enabled" in override:
        enabled = bool(override.get("enabled"))
    else:
        enabled = get_setting(conn, "ai_enabled", "0") == "1"
    base = os.environ.get("ERP_AI_%s_BASE" % provider.upper(), info["base"]).rstrip("/")
    return {"provider": provider, "kind": info["kind"], "base": base, "key": key, "model": model,
            "enabled": enabled, "key_required": info["key_required"],
            "configured": bool(enabled and model and (key or not info["key_required"]))}


def _ai_public_status(conn):
    cfg = _ai_config(conn)
    prov = cfg["provider"]
    return {
        "enabled": cfg["enabled"], "provider": prov, "model": cfg["model"],
        "configured": cfg["configured"], "key_required": cfg["key_required"],
        "key_masked": ("••••" + cfg["key"][-4:]) if cfg["key"] else "",
        "env_key": bool(os.environ.get("ERP_AI_API_KEY")),
        "providers": {pid: {"label": p["label"], "models": p["models"], "key_required": p["key_required"]}
                      for pid, p in AI_PROVIDERS.items()},
    }


def _http_json(url, payload, headers, timeout=60):
    import urllib.error as _ue
    import urllib.request as _ur
    req = _ur.Request(url, data=json.dumps(payload).encode("utf-8"), method="POST")
    req.add_header("Content-Type", "application/json")
    for k, v in headers.items():
        req.add_header(k, v)
    try:
        with _ur.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8", "replace") or "{}")
    except _ue.HTTPError as e:
        body = ""
        try:
            body = e.read().decode("utf-8", "replace")[:400]
        except Exception:
            pass
        msg = body
        try:
            parsed = json.loads(body)
            msg = ((parsed.get("error") or {}).get("message") if isinstance(parsed.get("error"), dict) else parsed.get("error")) or body
        except Exception:
            pass
        raise AIError("El proveedor devolvió HTTP %d: %s" % (e.code, str(msg)[:300]))
    except Exception as e:
        raise AIError("No se pudo contactar al proveedor de IA (%s). Revisa la conexión, el modelo y que el servicio esté activo." % type(e).__name__)


def _tools_for_provider(kind, tools):
    if kind == "openai":
        return [{"type": "function", "function": {"name": t["name"], "description": t["description"], "parameters": t["parameters"]}} for t in tools]
    if kind == "anthropic":
        return [{"name": t["name"], "description": t["description"], "input_schema": t["parameters"]} for t in tools]
    return [{"functionDeclarations": [{"name": t["name"], "description": t["description"], "parameters": t["parameters"]} for t in tools]}]


def _provider_call(cfg, history, tools, system_extra=""):
    """history interna: items user/assistant(texto) | assistant_tool{ calls } | tool{ id,name,content }.
    Devuelve (texto, [{id,name,args}])."""
    kind = cfg["kind"]
    system = AI_SYSTEM + (("\n" + system_extra) if system_extra else "")
    if kind == "openai":
        msgs = [{"role": "system", "content": system}]
        for it in history:
            if it["role"] == "assistant_tool":
                msgs.append({"role": "assistant", "content": None, "tool_calls": [
                    {"id": c["id"], "type": "function", "function": {"name": c["name"], "arguments": json.dumps(c["args"] or {})}} for c in it["calls"]]})
            elif it["role"] == "tool":
                msgs.append({"role": "tool", "tool_call_id": it["id"], "content": it["content"]})
            else:
                msgs.append({"role": it["role"], "content": it["content"]})
        headers = {}
        if cfg["key"]:
            headers["Authorization"] = "Bearer " + cfg["key"]
        if cfg["provider"] == "openrouter":
            headers["HTTP-Referer"] = "http://localhost"
            headers["X-Title"] = "ERP"
        data = _http_json(cfg["base"] + "/chat/completions",
                          {"model": cfg["model"], "messages": msgs, "tools": _tools_for_provider(kind, tools) if tools else None},
                          headers)
        try:
            msg = data["choices"][0]["message"]
        except Exception:
            raise AIError("Respuesta inesperada del proveedor de IA.")
        calls = []
        for tc in msg.get("tool_calls") or []:
            fn = tc.get("function") or {}
            try:
                args = json.loads(fn.get("arguments") or "{}")
            except Exception:
                args = {}
            calls.append({"id": tc.get("id") or ("call_" + fn.get("name", "x")), "name": fn.get("name", ""), "args": args if isinstance(args, dict) else {}})
        return (msg.get("content") or ""), calls
    if kind == "anthropic":
        msgs = []
        i = 0
        while i < len(history):
            it = history[i]
            if it["role"] == "assistant_tool":
                blocks = [{"type": "tool_use", "id": c["id"], "name": c["name"], "input": c["args"] or {}} for c in it["calls"]]
                msgs.append({"role": "assistant", "content": blocks})
                i += 1
            elif it["role"] == "tool":
                blocks = []
                while i < len(history) and history[i]["role"] == "tool":
                    blocks.append({"type": "tool_result", "tool_use_id": history[i]["id"], "content": history[i]["content"]})
                    i += 1
                msgs.append({"role": "user", "content": blocks})
            else:
                msgs.append({"role": it["role"], "content": it["content"]})
                i += 1
        headers = {"anthropic-version": "2023-06-01"}
        if cfg["key"]:
            headers["x-api-key"] = cfg["key"]
        data = _http_json(cfg["base"] + "/messages",
                          {"model": cfg["model"], "max_tokens": 4096, "system": system, "messages": msgs,
                           "tools": _tools_for_provider(kind, tools) if tools else None}, headers)
        text, calls = "", []
        for block in data.get("content") or []:
            if block.get("type") == "text":
                text += block.get("text") or ""
            elif block.get("type") == "tool_use":
                calls.append({"id": block.get("id") or ("call_" + block.get("name", "x")), "name": block.get("name", ""), "args": block.get("input") or {}})
        return text, calls
    # gemini
    contents = []
    i = 0
    while i < len(history):
        it = history[i]
        if it["role"] == "assistant_tool":
            contents.append({"role": "model", "parts": [{"functionCall": {"name": c["name"], "args": c["args"] or {}}} for c in it["calls"]]})
            i += 1
        elif it["role"] == "tool":
            parts = []
            while i < len(history) and history[i]["role"] == "tool":
                try:
                    resp_obj = json.loads(history[i]["content"])
                except Exception:
                    resp_obj = {"content": history[i]["content"]}
                parts.append({"functionResponse": {"name": history[i]["name"], "response": resp_obj if isinstance(resp_obj, dict) else {"result": resp_obj}}})
                i += 1
            contents.append({"role": "user", "parts": parts})
        else:
            contents.append({"role": "user" if it["role"] == "user" else "model", "parts": [{"text": it["content"]}]})
            i += 1
    headers = {}
    if cfg["key"]:
        headers["x-goog-api-key"] = cfg["key"]
    data = _http_json("%s/models/%s:generateContent" % (cfg["base"], cfg["model"]),
                      {"systemInstruction": {"parts": [{"text": system}]}, "contents": contents,
                       "tools": _tools_for_provider(kind, tools) if tools else None}, headers)
    text, calls = "", []
    try:
        parts = data["candidates"][0]["content"]["parts"]
    except Exception:
        raise AIError("Respuesta inesperada del proveedor de IA.")
    for part in parts:
        if "text" in part:
            text += part.get("text") or ""
        elif "functionCall" in part:
            fc = part["functionCall"]
            calls.append({"id": "call_" + fc.get("name", "x"), "name": fc.get("name", ""), "args": fc.get("args") or {}})
    return text, calls


# ---- herramientas (core + las que registra cada modulo) ----
def _core_tool_resumen(ctx, conn, user, args):
    mods = [m["id"] for m in enabled_modules(conn)]
    cdb = get_db()
    try:
        if user.get("is_super"):
            n = cdb.execute("SELECT COUNT(*) c FROM users WHERE active=1").fetchone()["c"]
        else:
            n = cdb.execute("SELECT COUNT(*) c FROM users WHERE active=1 AND company_id=?", (user.get("company_id") or "",)).fetchone()["c"]
    finally:
        cdb.close()
    return {"empresa": get_setting(conn, "company", ""), "modulos_activos": mods, "usuarios_activos": n}


def _core_tool_usuarios(ctx, conn, user, args):
    cdb = get_db()
    try:
        if user.get("is_super"):
            rows = cdb.execute("SELECT name, username, role, active, company_id FROM users ORDER BY username").fetchall()
            return {"usuarios": [{"nombre": r["name"], "usuario": r["username"], "rol": r["role"], "activo": bool(r["active"]), "empresa_id": r["company_id"]} for r in rows]}
        rows = cdb.execute("SELECT name, username, role, active FROM users WHERE company_id=? ORDER BY username", (user.get("company_id") or "",)).fetchall()
        return {"usuarios": [{"nombre": r["name"], "usuario": r["username"], "rol": r["role"], "activo": bool(r["active"])} for r in rows]}
    finally:
        cdb.close()


def _core_tool_modulo(ctx, conn, user, args, enabled):
    mid = clean_str(args.get("modulo_id"), 40)
    if mid not in REGISTRY:
        return {"error": "modulo no encontrado: " + mid}
    conn.execute("UPDATE installed_modules SET enabled=?, updated_at=? WHERE id=?", (1 if enabled else 0, now_iso(), mid))
    conn.commit()
    return {"ok": True, "modulo": mid, "enabled": enabled}


CORE_TOOLS = [
    {"name": "erp_resumen", "label": "Resumen del ERP", "module": "core", "admin": False, "destructive": False,
     "description": "Resumen general: empresa, modulos activos y usuarios activos. Sin parametros.",
     "parameters": {"type": "object", "properties": {}},
     "handler": lambda ctx, conn, user, args: _core_tool_resumen(ctx, conn, user, args or {})},
    {"name": "erp_usuarios", "label": "Listar usuarios", "module": "core", "admin": True, "destructive": False,
     "description": "Lista los usuarios del ERP con rol y estado. Solo administradores.",
     "parameters": {"type": "object", "properties": {}},
     "handler": lambda ctx, conn, user, args: _core_tool_usuarios(ctx, conn, user, args or {})},
    {"name": "erp_desactivar_modulo", "label": "Desactivar modulo", "module": "core", "admin": True, "destructive": True,
     "description": "Desactiva un modulo del ERP por su id (desaparece del Home y su API/pagina dejan de responder).",
     "parameters": {"type": "object", "properties": {"modulo_id": {"type": "string", "description": "id del modulo, ej. gastos"}}, "required": ["modulo_id"]},
     "handler": lambda ctx, conn, user, args: _core_tool_modulo(ctx, conn, user, args or {}, False)},
    {"name": "erp_activar_modulo", "label": "Activar modulo", "module": "core", "admin": True, "destructive": True,
     "description": "Activa un modulo del ERP por su id (vuelve a aparecer en el Home).",
     "parameters": {"type": "object", "properties": {"modulo_id": {"type": "string", "description": "id del modulo, ej. nomina"}}, "required": ["modulo_id"]},
     "handler": lambda ctx, conn, user, args: _core_tool_modulo(ctx, conn, user, args or {}, True)},
]


def all_tools(conn=None):
    out = list(CORE_TOOLS)
    for m in enabled_modules(conn):
        out.extend(m.get("tools") or [])
    return out


def _ai_conv_title(clean_msgs):
    for mitem in clean_msgs:
        if mitem.get("role") == "user" and mitem.get("content"):
            return clean_str(mitem["content"], 48)
    return "Conversación"


def _ai_latest_conversation(conn, user_id):
    """Ultima conversacion del usuario; migra la unica legacy de ai_chats si hace falta."""
    row = conn.execute("SELECT id FROM ai_conversations WHERE user_id=? ORDER BY updated_at DESC LIMIT 1", (user_id,)).fetchone()
    if row:
        return row["id"]
    legacy = conn.execute("SELECT messages_json FROM ai_chats WHERE user_id=?", (user_id,)).fetchone()
    if legacy and legacy["messages_json"] and legacy["messages_json"] != "[]":
        try:
            msgs = json.loads(legacy["messages_json"] or "[]")
        except Exception:
            msgs = []
        if msgs:
            cid = new_id("chat_")
            ts = now_iso()
            conn.execute("INSERT INTO ai_conversations (id,user_id,title,messages_json,created_at,updated_at) VALUES (?,?,?,?,?,?)",
                         (cid, user_id, _ai_conv_title(msgs), json.dumps(msgs, ensure_ascii=False), ts, ts))
            conn.commit()
            return cid
    return None


def _persist_ai_conversation(conn, user_id, conv_id, clean_msgs):
    """Guarda la conversacion en el servidor (fuente de verdad al navegar).

    Se usa al inicio de /api/ai/chat (mensaje del usuario) y antes de cada
    respuesta (asistente/pendientes), para que el intercambio sobreviva
    aunque el navegador se vaya a mitad de la peticion."""
    clean_msgs = [m for m in (clean_msgs or []) if isinstance(m, dict) and m.get("role") in ("user", "assistant") and m.get("content")]
    cid = clean_str(conv_id, 40)
    ts = now_iso()
    payload = json.dumps(clean_msgs, ensure_ascii=False)
    title = _ai_conv_title(clean_msgs)
    if cid and conn.execute("SELECT id FROM ai_conversations WHERE id=? AND user_id=?", (cid, user_id)).fetchone():
        conn.execute("UPDATE ai_conversations SET messages_json=?, title=?, updated_at=? WHERE id=?", (payload, title, ts, cid))
    else:
        cid = _ai_latest_conversation(conn, user_id)
        if cid:
            conn.execute("UPDATE ai_conversations SET messages_json=?, title=?, updated_at=? WHERE id=?", (payload, title, ts, cid))
        else:
            cid = new_id("chat_")
            conn.execute("INSERT INTO ai_conversations (id,user_id,title,messages_json,created_at,updated_at) VALUES (?,?,?,?,?,?)",
                         (cid, user_id, title, payload, ts, ts))
    conn.commit()
    return cid, ts


def _search_items(conn, user, q):
    """Resultados del buscador global (Ctrl+K): modulos + atajos + contenido
    (proveedor search de cada modulo) + acciones del nucleo. Nada se agrega
    a mano: todo sale del descubrimiento y del registro de cada modulo."""
    ql = (q or "").strip().lower()
    items = []

    def wanted(title, sub=""):
        return not ql or ql in str(title).lower() or ql in str(sub).lower()

    for m in enabled_modules(conn):
        pub = module_public(m, conn)
        if wanted(m["name"], m["description"]):
            items.append({"title": m["name"], "subtitle": "Módulo", "kind": "module", "icon": pub["icon"], "url": m["page"]})
        for s in module_shortcuts(m):
            t = "%s: %s" % (m["name"], s["label"])
            if wanted(t):
                items.append({"title": t, "subtitle": "Atajo", "kind": "shortcut", "icon": s["icon"], "url": s["url"]})
        if callable(m.get("search")):
            try:
                res = m["search"](Ctx(), conn, user, q or "") or []
            except Exception as e:
                print("ERP: busqueda del modulo %s fallo: %s" % (m["id"], e), flush=True)
                res = []
            for r in res[:8] if isinstance(res, list) else []:
                if not isinstance(r, dict):
                    continue
                url = clean_str(r.get("url"), 300)
                if not url.startswith(m["page"]):
                    continue
                items.append({"title": clean_str(r.get("title"), 120), "subtitle": clean_str(r.get("subtitle"), 160),
                              "kind": "Contenido", "icon": clean_str(r.get("icon"), 40) or "file", "url": url})
    core_items = [
        {"title": "Asistente IA", "subtitle": "Pregúntale al ERP", "kind": "Núcleo", "icon": "sparkles", "action": "open-chat"},
        {"title": "Cuenta", "subtitle": "Usuarios y ajustes", "kind": "Núcleo", "icon": "users", "action": "view-cuenta"},
    ]
    if user.get("role") == "admin" or user.get("is_super"):
        core_items.append({"title": "Configuración de IA", "subtitle": "Proveedor y API key", "kind": "Núcleo", "icon": "sparkles", "action": "view-cuenta"})
        core_items.append({"title": "Módulos instalados", "subtitle": "Activar o desactivar", "kind": "Núcleo", "icon": "grid", "action": "view-cuenta"})
    for it in core_items:
        if wanted(it["title"], it["subtitle"]):
            items.append(it)
    return items[:20]


def _exec_tool(tool, user, args):
    # Defensa en profundidad: la marca admin de la tool se re-verifica aqui,
    # en el unico punto de ejecucion, sin depender del llamante (chat/confirm).
    if tool.get("admin") and not (user.get("role") == "admin" or user.get("is_super")):
        return {"error": "solo administradores"}
    conn = tenant_db(user.get("company_id") or None)
    try:
        result = tool["handler"](Ctx(), conn, user, args or {})
        if isinstance(result, dict) and "error" not in result:
            # Toda ejecucion de tool queda auditada aqui (los handlers de modulo
            # no tienen `h`): outbox durable en el tenant + entrega a la central,
            # con la misma disciplina que Handler.audit (solo nombre y claves de
            # args, sin valores sensibles; fallo visible, nunca silencioso).
            try:
                _audit_enqueue(conn, user, "tool.execute", tool.get("name") or "",
                               {"keys": sorted((args or {}).keys()), "destructive": bool(tool.get("destructive"))})
                _flush_audit_outbox(conn, user.get("company_id") or None)
            except Exception as e:
                print("ERP: ERROR no se pudo registrar auditoria de tool (%s): %s" % (tool.get("name") or "", e), flush=True)
    finally:
        conn.close()
    return result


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

    def _mutation_ok(self):
        """Anti-CSRF explicito para mutaciones: exige al menos una senal confiable.
        1) Origin presente y coincidente con Host; 2) Sec-Fetch-Site same-origin/none;
        3) header propio X-ERP-Request=1 (lo manda siempre nuestro frontend)."""
        origin = self.headers.get("Origin", "")
        if origin:
            try:
                host = urlparse(origin).netloc
            except Exception:
                return False
            if bool(host) and host == (self.headers.get("Host") or ""):
                return True
            # Detras de un proxy TLS el Host que ve el backend puede diferir del
            # dominio publico del Origin: no cortar aqui, seguir con las otras
            # senales (Sec-Fetch-Site / header propio, infalsificables cross-site).
        sfs = self.headers.get("Sec-Fetch-Site", "")
        if sfs:
            return sfs in ("same-origin", "none")
        return self.headers.get("X-ERP-Request", "") == "1"

    # ---- helpers para el nucleo y para los modulos ----
    def db(self):
        """Conexion a la BD de la empresa en contexto (modulos)."""
        if not getattr(_LOCAL, "company_id", None):
            self.session_user()
        return tenant_db()

    def core_db(self):
        return get_db()

    def tenant_conn(self, user=None):
        """Conexion a la BD de la empresa del usuario en sesion (o de `user`)."""
        if user is not None:
            return tenant_db(user.get("company_id") or None)
        if not getattr(_LOCAL, "company_id", None):
            self.session_user()
        return tenant_db()

    def _visible_user(self, admin, row, conn=None):
        """Un admin solo toca usuarios con membresia en SU empresa activa; el super, todos."""
        if admin.get("is_super"):
            return True
        acid = admin.get("company_id") or ""
        if not acid or conn is None:
            return (row["company_id"] or "") == acid
        return conn.execute("SELECT 1 FROM memberships WHERE user_id=? AND company_id=? LIMIT 1", (row["id"], acid)).fetchone() is not None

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
            thash = _token_hash(token)
            srow = conn.execute("SELECT * FROM sessions WHERE token=?", (thash,)).fetchone()
            if not srow:
                # Legado: tokens guardados en claro antes de este cambio; se migran al vuelo
                srow = conn.execute("SELECT * FROM sessions WHERE token=?", (token,)).fetchone()
                if srow:
                    conn.execute("UPDATE sessions SET token=? WHERE token=?", (thash, token))
            if not srow:
                conn.commit()
                return None
            token = thash
            urow = conn.execute("SELECT * FROM users WHERE id=?", (srow["user_id"],)).fetchone()
            if not urow or not urow["active"]:
                conn.commit()
                return None
            conn.execute("UPDATE sessions SET expires_at=? WHERE token=?",
                         (time.time() + SESSION_DAYS * 86400, token))
            conn.commit()
            user = public_user(urow)
            memberships = _memberships_of(conn, urow["id"])
            user["memberships"] = [{"company_id": mm["company_id"], "name": mm["company_name"] or "",
                                    "role": mm["role"], "active": bool(mm["active"])} for mm in memberships]
            sess_cid = srow["company_id"] if "company_id" in srow.keys() else ""
            memb = _active_membership(conn, urow["id"], sess_cid) or _active_membership(conn, urow["id"], user.get("company_id") or "")
            if memb is None:
                memb = memberships[0] if memberships and memberships[0]["active"] else _first_active_membership(conn, urow["id"])
            if memb is None and not user.get("is_super"):
                conn.commit()
                return None  # sin membresia activa: la sesion no vale (fail-closed)
            if memb is not None:
                user["company_id"] = memb["company_id"]
                user["role"] = memb["role"]
            cid = user.get("company_id") or ""
            if _access_block(conn, user):
                conn.commit()
                return None
            _LOCAL.company_id = cid or None
            return user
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
        if user["role"] != "admin" and not user.get("is_super"):
            self.json({"error": "solo administradores"}, 403)
            return None
        return user

    # ---------- Etapa 2: organizacion (sucursales/almacenes/ubicaciones) ----------
    def require_branch_access(self, branch_id):
        user = self.require_auth()
        if not user:
            return None
        conn = self.db()
        try:
            if not _org_branch_row(conn, branch_id):
                self.json({"error": "sucursal no encontrada"}, 404)
                return None
            if not _org_can_branch(conn, user, branch_id):
                self.json({"error": "sin acceso a esta sucursal"}, 403)
                return None
            return user
        finally:
            conn.close()

    def require_warehouse_access(self, warehouse_id):
        user = self.require_auth()
        if not user:
            return None
        conn = self.db()
        try:
            if not _org_warehouse_row(conn, warehouse_id):
                self.json({"error": "almacen no encontrado"}, 404)
                return None
            if not _org_can_warehouse(conn, user, warehouse_id):
                self.json({"error": "sin acceso a este almacen"}, 403)
                return None
            return user
        finally:
            conn.close()

    def require_location_access(self, location_id):
        user = self.require_auth()
        if not user:
            return None
        conn = self.db()
        try:
            if not _org_location_row(conn, location_id):
                self.json({"error": "ubicacion no encontrada"}, 404)
                return None
            if not _org_can_location(conn, user, location_id):
                self.json({"error": "sin acceso a esta ubicacion"}, 403)
                return None
            return user
        finally:
            conn.close()

    def _org_admin(self, resource):
        user = self.require_admin()
        if not user:
            self.audit("org.admin_denied", resource)
            return None
        return user

    def _org_route(self, method, path, q):
        """Rutas organizacionales del Core (/api/org/*). True si manejo la ruta."""
        # ---- sucursales ----
        if path == "/api/org/branches":
            if method == "GET":
                user = self.require_auth()
                if not user:
                    return True
                conn = self.db()
                try:
                    if _org_is_bypass(user):
                        rows = conn.execute("SELECT * FROM branches ORDER BY is_default DESC, name").fetchall()
                    else:
                        rows = conn.execute("SELECT b.* FROM branches b JOIN user_branch_access a ON a.branch_id=b.id "
                                            "WHERE a.user_id=? ORDER BY b.is_default DESC, b.name", (user["id"],)).fetchall()
                    self.json({"branches": [_branch_public(r) for r in rows]})
                finally:
                    conn.close()
                return True
            if method == "POST":
                user = self._org_admin("branch_create")
                if not user:
                    return True
                data = self.body()
                if data is None:
                    self.json({"error": "datos invalidos"}, 400)
                    return True
                name = clean_str(data.get("name"), 80)
                code = clean_str(data.get("code"), 30)
                _okb, _is_def = _org_bool(data, "is_default", 0)
                if not _okb:
                    self.json({"error": "is_default debe ser booleano (true/false)"}, 400)
                    return True
                if not name or not code:
                    self.json({"error": "nombre y codigo son requeridos"}, 400)
                    return True
                conn = self.db()
                try:
                    ts = now_iso()
                    bid = new_id("br_")
                    if _is_def:
                        conn.execute("UPDATE branches SET is_default=0 WHERE is_default=1")
                    try:
                        conn.execute("INSERT INTO branches (id,name,code,active,is_default,created_at,updated_at) "
                                     "VALUES (?,?,?,?,?,?,?)", (bid, name, code, 1, _is_def, ts, ts))
                    except sqlite3.IntegrityError:
                        conn.rollback()
                        self.json({"error": "ya existe una sucursal con ese codigo"}, 409)
                        return True
                    conn.commit()
                    row = _org_branch_row(conn, bid)
                    self.audit("org.branch_create", bid, {"code": code})
                    self.json({"branch": _branch_public(row)}, 201)
                finally:
                    conn.close()
                return True
            return False
        m = re.match(r"^/api/org/branches/([A-Za-z0-9_]+)$", path)
        if m:
            bid = m.group(1)
            if method == "PATCH":
                user = self._org_admin("branch_update:" + bid)
                if not user:
                    return True
                data = self.body()
                if data is None:
                    self.json({"error": "datos invalidos"}, 400)
                    return True
                conn = self.db()
                try:
                    row = _org_branch_row(conn, bid)
                    if not row:
                        self.json({"error": "sucursal no encontrada"}, 404)
                        return True
                    name = clean_str(data.get("name", row["name"]), 80) or row["name"]
                    code = clean_str(data.get("code", row["code"]), 30) or row["code"]
                    if not clean_str(data.get("name", row["name"]), 80) or not clean_str(data.get("code", row["code"]), 30):
                        self.json({"error": "nombre y codigo no pueden estar vacios"}, 400)
                        return True
                    _oka, active = _org_bool(data, "active", row["active"])
                    _okd, is_def = _org_bool(data, "is_default", row["is_default"])
                    if not _oka or not _okd:
                        self.json({"error": "active/is_default deben ser booleanos (true/false)"}, 400)
                        return True
                    if is_def:
                        conn.execute("UPDATE branches SET is_default=0 WHERE is_default=1 AND id<>?", (bid,))
                    try:
                        conn.execute("UPDATE branches SET name=?, code=?, active=?, is_default=?, updated_at=? WHERE id=?",
                                     (name, code, active, is_def, now_iso(), bid))
                    except sqlite3.IntegrityError:
                        conn.rollback()
                        self.json({"error": "ya existe una sucursal con ese codigo"}, 409)
                        return True
                    conn.commit()
                    out = _org_branch_row(conn, bid)
                    if active != row["active"]:
                        self.audit("org.branch_activate" if active else "org.branch_deactivate", bid, {"code": code})
                    else:
                        self.audit("org.branch_update", bid, {"code": code})
                    self.json({"branch": _branch_public(out)})
                finally:
                    conn.close()
                return True
            if method == "DELETE":
                user = self._org_admin("branch_delete:" + bid)
                if not user:
                    return True
                conn = self.db()
                try:
                    if not _org_branch_row(conn, bid):
                        self.json({"error": "sucursal no encontrada"}, 404)
                        return True
                    nwh = conn.execute("SELECT COUNT(*) c FROM warehouses WHERE branch_id=?", (bid,)).fetchone()["c"]
                    nacc = conn.execute("SELECT COUNT(*) c FROM user_branch_access WHERE branch_id=?", (bid,)).fetchone()["c"]
                    if nwh or nacc:
                        self.json({"error": "la sucursal tiene almacenes o asignaciones: no se elimina fisicamente (desactivala)"}, 409)
                        return True
                    conn.execute("DELETE FROM branches WHERE id=?", (bid,))
                    conn.commit()
                    self.audit("org.branch_delete", bid)
                    self.json({"ok": True})
                finally:
                    conn.close()
                return True
            return False
        # ---- almacenes ----
        if path == "/api/org/warehouses":
            if method == "GET":
                user = self.require_auth()
                if not user:
                    return True
                conn = self.db()
                try:
                    bf = clean_str((q.get("branch_id") or [""])[0], 64)
                    if _org_is_bypass(user):
                        if bf:
                            rows = conn.execute("SELECT * FROM warehouses WHERE branch_id=? ORDER BY is_default DESC, name", (bf,)).fetchall()
                        else:
                            rows = conn.execute("SELECT * FROM warehouses ORDER BY branch_id, is_default DESC, name").fetchall()
                    else:
                        if bf:
                            rows = conn.execute(
                                "SELECT w.* FROM warehouses w JOIN user_branch_access ba ON ba.branch_id=w.branch_id "
                                "JOIN user_warehouse_access wa ON wa.warehouse_id=w.id "
                                "WHERE wa.user_id=? AND w.branch_id=? ORDER BY w.is_default DESC, w.name",
                                (user["id"], bf)).fetchall()
                        else:
                            rows = conn.execute(
                                "SELECT w.* FROM warehouses w JOIN user_branch_access ba ON ba.branch_id=w.branch_id "
                                "JOIN user_warehouse_access wa ON wa.warehouse_id=w.id "
                                "WHERE wa.user_id=? ORDER BY w.branch_id, w.is_default DESC, w.name",
                                (user["id"],)).fetchall()
                    self.json({"warehouses": [_warehouse_public(r) for r in rows]})
                finally:
                    conn.close()
                return True
            if method == "POST":
                user = self._org_admin("warehouse_create")
                if not user:
                    return True
                data = self.body()
                if data is None:
                    self.json({"error": "datos invalidos"}, 400)
                    return True
                branch_id = clean_str(data.get("branch_id"), 64)
                name = clean_str(data.get("name"), 80)
                code = clean_str(data.get("code"), 30)
                _okb, _is_def = _org_bool(data, "is_default", 0)
                if not _okb:
                    self.json({"error": "is_default debe ser booleano (true/false)"}, 400)
                    return True
                if not branch_id or not name or not code:
                    self.json({"error": "sucursal, nombre y codigo son requeridos"}, 400)
                    return True
                conn = self.db()
                try:
                    brow = _org_branch_row(conn, branch_id)
                    if not brow:
                        self.json({"error": "sucursal no encontrada"}, 404)
                        return True
                    if not brow["active"]:
                        self.json({"error": "la sucursal esta inactiva: no acepta almacenes nuevos"}, 400)
                        return True
                    ts = now_iso()
                    wid = new_id("wh_")
                    if _is_def:
                        conn.execute("UPDATE warehouses SET is_default=0 WHERE branch_id=? AND is_default=1", (branch_id,))
                    try:
                        conn.execute("INSERT INTO warehouses (id,branch_id,name,code,active,is_default,created_at,updated_at) "
                                     "VALUES (?,?,?,?,?,?,?,?)", (wid, branch_id, name, code, 1, _is_def, ts, ts))
                    except sqlite3.IntegrityError:
                        conn.rollback()
                        self.json({"error": "ya existe un almacen con ese codigo en la sucursal"}, 409)
                        return True
                    conn.commit()
                    self.audit("org.warehouse_create", wid, {"branch_id": branch_id, "code": code})
                    self.json({"warehouse": _warehouse_public(_org_warehouse_row(conn, wid))}, 201)
                finally:
                    conn.close()
                return True
            return False
        m = re.match(r"^/api/org/warehouses/([A-Za-z0-9_]+)/locations$", path)
        if m:
            wid = m.group(1)
            if method == "GET":
                if not self.require_warehouse_access(wid):
                    return True
                conn = self.db()
                try:
                    rows = conn.execute("SELECT * FROM warehouse_locations WHERE warehouse_id=? ORDER BY code, name", (wid,)).fetchall()
                    self.json({"locations": [_location_public(r) for r in rows]})
                finally:
                    conn.close()
                return True
            if method == "POST":
                user = self._org_admin("location_create:" + wid)
                if not user:
                    return True
                data = self.body()
                if data is None:
                    self.json({"error": "datos invalidos"}, 400)
                    return True
                name = clean_str(data.get("name"), 80)
                code = clean_str(data.get("code"), 30)
                if not name or not code:
                    self.json({"error": "nombre y codigo son requeridos"}, 400)
                    return True
                conn = self.db()
                try:
                    _whrow = _org_warehouse_row(conn, wid)
                    if not _whrow:
                        self.json({"error": "almacen no encontrado"}, 404)
                        return True
                    if not _whrow["active"]:
                        self.json({"error": "el almacen esta inactivo: no acepta ubicaciones nuevas"}, 400)
                        return True
                    _brow3 = _org_branch_row(conn, _whrow["branch_id"])
                    if _brow3 is None or not _brow3["active"]:
                        self.json({"error": "la sucursal del almacen esta inactiva"}, 400)
                        return True
                    ts = now_iso()
                    lid = new_id("wl_")
                    try:
                        conn.execute("INSERT INTO warehouse_locations (id,warehouse_id,name,code,active,created_at,updated_at) "
                                     "VALUES (?,?,?,?,?,?,?)", (lid, wid, name, code, 1, ts, ts))
                    except sqlite3.IntegrityError:
                        conn.rollback()
                        self.json({"error": "ya existe una ubicacion con ese codigo en el almacen"}, 409)
                        return True
                    conn.commit()
                    self.audit("org.location_create", lid, {"warehouse_id": wid, "code": code})
                    self.json({"location": _location_public(_org_location_row(conn, lid))}, 201)
                finally:
                    conn.close()
                return True
            return False
        m = re.match(r"^/api/org/warehouses/([A-Za-z0-9_]+)$", path)
        if m:
            wid = m.group(1)
            if method == "PATCH":
                user = self._org_admin("warehouse_update:" + wid)
                if not user:
                    return True
                data = self.body()
                if data is None:
                    self.json({"error": "datos invalidos"}, 400)
                    return True
                conn = self.db()
                try:
                    row = _org_warehouse_row(conn, wid)
                    if not row:
                        self.json({"error": "almacen no encontrado"}, 404)
                        return True
                    name = clean_str(data.get("name", row["name"]), 80) or row["name"]
                    code = clean_str(data.get("code", row["code"]), 30) or row["code"]
                    if not clean_str(data.get("name", row["name"]), 80) or not clean_str(data.get("code", row["code"]), 30):
                        self.json({"error": "nombre y codigo no pueden estar vacios"}, 400)
                        return True
                    branch_id = clean_str(data.get("branch_id", row["branch_id"]), 64) or row["branch_id"]
                    if branch_id != row["branch_id"]:
                        brow = _org_branch_row(conn, branch_id)
                        if not brow:
                            self.json({"error": "sucursal no encontrada"}, 404)
                            return True
                        if not brow["active"]:
                            self.json({"error": "la sucursal destino esta inactiva"}, 400)
                            return True
                    _oka, active = _org_bool(data, "active", row["active"])
                    _okd, is_def = _org_bool(data, "is_default", row["is_default"])
                    if not _oka or not _okd:
                        self.json({"error": "active/is_default deben ser booleanos (true/false)"}, 400)
                        return True
                    if active and not row["active"]:
                        _brow2 = _org_branch_row(conn, branch_id)
                        if _brow2 is None or not _brow2["active"]:
                            self.json({"error": "no se puede reactivar el almacen: su sucursal esta inactiva"}, 400)
                            return True
                    if is_def:
                        conn.execute("UPDATE warehouses SET is_default=0 WHERE branch_id=? AND is_default=1 AND id<>?",
                                     (branch_id, wid))
                    try:
                        conn.execute("UPDATE warehouses SET branch_id=?, name=?, code=?, active=?, is_default=?, updated_at=? WHERE id=?",
                                     (branch_id, name, code, active, is_def, now_iso(), wid))
                    except sqlite3.IntegrityError:
                        conn.rollback()
                        self.json({"error": "ya existe un almacen con ese codigo en la sucursal"}, 409)
                        return True
                    conn.commit()
                    out = _org_warehouse_row(conn, wid)
                    if active != row["active"]:
                        self.audit("org.warehouse_activate" if active else "org.warehouse_deactivate", wid, {"code": code})
                    else:
                        self.audit("org.warehouse_update", wid, {"code": code, "branch_id": branch_id})
                    self.json({"warehouse": _warehouse_public(out)})
                finally:
                    conn.close()
                return True
            if method == "DELETE":
                user = self._org_admin("warehouse_delete:" + wid)
                if not user:
                    return True
                conn = self.db()
                try:
                    if not _org_warehouse_row(conn, wid):
                        self.json({"error": "almacen no encontrado"}, 404)
                        return True
                    nloc = conn.execute("SELECT COUNT(*) c FROM warehouse_locations WHERE warehouse_id=?", (wid,)).fetchone()["c"]
                    nacc = conn.execute("SELECT COUNT(*) c FROM user_warehouse_access WHERE warehouse_id=?", (wid,)).fetchone()["c"]
                    if nloc or nacc:
                        self.json({"error": "el almacen tiene ubicaciones o asignaciones: no se elimina fisicamente (desactivalo)"}, 409)
                        return True
                    conn.execute("DELETE FROM warehouses WHERE id=?", (wid,))
                    conn.commit()
                    self.audit("org.warehouse_delete", wid)
                    self.json({"ok": True})
                finally:
                    conn.close()
                return True
            return False
        m = re.match(r"^/api/org/locations/([A-Za-z0-9_]+)$", path)
        if m:
            lid = m.group(1)
            if method == "PATCH":
                user = self._org_admin("location_update:" + lid)
                if not user:
                    return True
                data = self.body()
                if data is None:
                    self.json({"error": "datos invalidos"}, 400)
                    return True
                conn = self.db()
                try:
                    row = _org_location_row(conn, lid)
                    if not row:
                        self.json({"error": "ubicacion no encontrada"}, 404)
                        return True
                    name = clean_str(data.get("name", row["name"]), 80) or row["name"]
                    code = clean_str(data.get("code", row["code"]), 30) or row["code"]
                    if not clean_str(data.get("name", row["name"]), 80) or not clean_str(data.get("code", row["code"]), 30):
                        self.json({"error": "nombre y codigo no pueden estar vacios"}, 400)
                        return True
                    _oka, active = _org_bool(data, "active", row["active"])
                    if not _oka:
                        self.json({"error": "active debe ser booleano (true/false)"}, 400)
                        return True
                    if active and not row["active"]:
                        _wh2 = _org_warehouse_row(conn, row["warehouse_id"])
                        _br2 = _org_branch_row(conn, _wh2["branch_id"]) if _wh2 else None
                        if not _wh2 or not _wh2["active"] or _br2 is None or not _br2["active"]:
                            self.json({"error": "no se puede reactivar la ubicacion: su almacen o sucursal esta inactivo"}, 400)
                            return True
                    try:
                        conn.execute("UPDATE warehouse_locations SET name=?, code=?, active=?, updated_at=? WHERE id=?",
                                     (name, code, active, now_iso(), lid))
                    except sqlite3.IntegrityError:
                        conn.rollback()
                        self.json({"error": "ya existe una ubicacion con ese codigo en el almacen"}, 409)
                        return True
                    conn.commit()
                    out = _org_location_row(conn, lid)
                    if active != row["active"]:
                        self.audit("org.location_activate" if active else "org.location_deactivate", lid, {"code": code})
                    else:
                        self.audit("org.location_update", lid, {"code": code})
                    self.json({"location": _location_public(out)})
                finally:
                    conn.close()
                return True
            if method == "DELETE":
                user = self._org_admin("location_delete:" + lid)
                if not user:
                    return True
                conn = self.db()
                try:
                    if not _org_location_row(conn, lid):
                        self.json({"error": "ubicacion no encontrada"}, 404)
                        return True
                    conn.execute("DELETE FROM warehouse_locations WHERE id=?", (lid,))
                    conn.commit()
                    self.audit("org.location_delete", lid)
                    self.json({"ok": True})
                finally:
                    conn.close()
                return True
            return False
        # ---- permisos por usuario ----
        if path == "/api/org/users":
            if method == "GET":
                user = self._org_admin("users_list")
                if not user:
                    return True
                conn = self.db()
                try:
                    npruned, nrows = _org_prune_access(conn, user.get("company_id") or "")
                    if nrows:
                        self.audit("org.access_pruned", "", {"users": npruned, "rows": nrows})
                    central = get_db()
                    try:
                        members = central.execute(
                            "SELECT u.id, u.name, u.username, m.role FROM memberships m JOIN users u ON u.id=m.user_id "
                            "WHERE m.company_id=? AND m.active=1 AND u.active=1 ORDER BY u.name",
                            (user.get("company_id") or "",)).fetchall()
                    finally:
                        central.close()
                    out = []
                    for mu in members:
                        ba = [r[0] for r in conn.execute("SELECT branch_id FROM user_branch_access WHERE user_id=?", (mu["id"],)).fetchall()]
                        wa = [r[0] for r in conn.execute("SELECT warehouse_id FROM user_warehouse_access WHERE user_id=?", (mu["id"],)).fetchall()]
                        out.append({"id": mu["id"], "name": mu["name"], "username": mu["username"],
                                    "role": mu["role"], "admin": mu["role"] == "admin",
                                    "branch_access": ba, "warehouse_access": wa})
                    self.json({"users": out})
                finally:
                    conn.close()
                return True
            return False
        m = re.match(r"^/api/org/users/([A-Za-z0-9_]+)/access$", path)
        if m and method == "GET":
            uid = m.group(1)
            user = self.require_auth()
            if not user:
                return True
            if uid != user["id"] and not _org_is_bypass(user):
                self.json({"error": "sin acceso a los permisos de otro usuario"}, 403)
                return True
            conn = self.db()
            try:
                if _org_is_bypass(user):
                    npruned, nrows = _org_prune_access(conn, user.get("company_id") or "")
                    if nrows:
                        self.audit("org.access_pruned", uid, {"users": npruned, "rows": nrows})
                if not _org_membership_ok(user.get("company_id"), uid):
                    self.json({"error": "usuario sin membresia activa"}, 404)
                    return True
                ba = [r[0] for r in conn.execute("SELECT branch_id FROM user_branch_access WHERE user_id=?", (uid,)).fetchall()]
                wa_raw = [r[0] for r in conn.execute("SELECT warehouse_id FROM user_warehouse_access WHERE user_id=?", (uid,)).fetchall()]
                wa = []
                for wid in wa_raw:
                    wh = _org_warehouse_row(conn, wid)
                    if wh and wh["branch_id"] in ba:
                        wa.append(wid)
                central = get_db()
                try:
                    _mr = central.execute("SELECT role FROM memberships WHERE user_id=? AND company_id=? AND active=1",
                                          (uid, user.get("company_id") or "")).fetchone()
                finally:
                    central.close()
                is_admin = bool(_mr and _mr["role"] == "admin")
                if is_admin:
                    ba_eff = [r["id"] for r in conn.execute("SELECT id FROM branches").fetchall()]
                    wa_eff = [r["id"] for r in conn.execute("SELECT id FROM warehouses").fetchall()]
                else:
                    ba_eff, wa_eff = ba, wa
                self.json({"user_id": uid, "admin": is_admin, "effective_all": is_admin,
                           "branches": ba_eff, "warehouses": wa_eff,
                           "assigned_branches": ba, "assigned_warehouses": wa_raw})
            finally:
                conn.close()
            return True
        m = re.match(r"^/api/org/users/([A-Za-z0-9_]+)/branch-access$", path)
        if m and method == "POST":
            uid = m.group(1)
            user = self._org_admin("access_grant_branch:" + uid)
            if not user:
                return True
            data = self.body()
            if data is None:
                self.json({"error": "datos invalidos"}, 400)
                return True
            branch_id = clean_str(data.get("branch_id"), 64)
            conn = self.db()
            try:
                if not branch_id or not _org_branch_row(conn, branch_id):
                    self.json({"error": "sucursal no encontrada"}, 404)
                    return True
                if not _org_membership_ok(user.get("company_id"), uid):
                    self.json({"error": "usuario inexistente, inactivo o sin membresia activa"}, 400)
                    return True
                conn.execute("INSERT OR IGNORE INTO user_branch_access (user_id,branch_id,created_at,created_by) VALUES (?,?,?,?)",
                             (uid, branch_id, now_iso(), user["id"]))
                conn.commit()
                self.audit("org.access_grant_branch", uid, {"branch_id": branch_id})
                ba = [r[0] for r in conn.execute("SELECT branch_id FROM user_branch_access WHERE user_id=?", (uid,)).fetchall()]
                self.json({"ok": True, "branch_access": ba})
            finally:
                conn.close()
            return True
        m = re.match(r"^/api/org/users/([A-Za-z0-9_]+)/branch-access/([A-Za-z0-9_]+)$", path)
        if m and method == "DELETE":
            uid, bid = m.group(1), m.group(2)
            user = self._org_admin("access_revoke_branch:" + uid)
            if not user:
                return True
            conn = self.db()
            try:
                conn.execute("DELETE FROM user_branch_access WHERE user_id=? AND branch_id=?", (uid, bid))
                cur = conn.execute("DELETE FROM user_warehouse_access WHERE user_id=? AND warehouse_id IN "
                                   "(SELECT id FROM warehouses WHERE branch_id=?)", (uid, bid))
                nwa = cur.rowcount or 0
                conn.commit()
                self.audit("org.access_revoke_branch", uid, {"branch_id": bid, "warehouses_revoked": nwa})
                self.json({"ok": True, "warehouses_revoked": nwa})
            finally:
                conn.close()
            return True
        m = re.match(r"^/api/org/users/([A-Za-z0-9_]+)/warehouse-access$", path)
        if m and method == "POST":
            uid = m.group(1)
            user = self._org_admin("access_grant_warehouse:" + uid)
            if not user:
                return True
            data = self.body()
            if data is None:
                self.json({"error": "datos invalidos"}, 400)
                return True
            warehouse_id = clean_str(data.get("warehouse_id"), 64)
            conn = self.db()
            try:
                wh = _org_warehouse_row(conn, warehouse_id) if warehouse_id else None
                if not wh:
                    self.json({"error": "almacen no encontrado"}, 404)
                    return True
                if not _org_membership_ok(user.get("company_id"), uid):
                    self.json({"error": "usuario inexistente, inactivo o sin membresia activa"}, 400)
                    return True
                _central = get_db()
                try:
                    _mr = _central.execute("SELECT role FROM memberships WHERE user_id=? AND company_id=? AND active=1",
                                           (uid, user.get("company_id") or "")).fetchone()
                finally:
                    _central.close()
                _target_admin = bool(_mr and _mr["role"] == "admin")
                _has_branch = conn.execute("SELECT 1 FROM user_branch_access WHERE user_id=? AND branch_id=?",
                                           (uid, wh["branch_id"])).fetchone() is not None
                if not (_target_admin or _has_branch):
                    self.json({"error": "la asignacion de almacen exige primero acceso a su sucursal"}, 400)
                    return True
                conn.execute("INSERT OR IGNORE INTO user_warehouse_access (user_id,warehouse_id,created_at,created_by) VALUES (?,?,?,?)",
                             (uid, warehouse_id, now_iso(), user["id"]))
                conn.commit()
                self.audit("org.access_grant_warehouse", uid, {"warehouse_id": warehouse_id, "branch_id": wh["branch_id"]})
                wa = [r[0] for r in conn.execute("SELECT warehouse_id FROM user_warehouse_access WHERE user_id=?", (uid,)).fetchall()]
                self.json({"ok": True, "warehouse_access": wa})
            finally:
                conn.close()
            return True
        m = re.match(r"^/api/org/users/([A-Za-z0-9_]+)/warehouse-access/([A-Za-z0-9_]+)$", path)
        if m and method == "DELETE":
            uid, wid = m.group(1), m.group(2)
            user = self._org_admin("access_revoke_warehouse:" + uid)
            if not user:
                return True
            conn = self.db()
            try:
                conn.execute("DELETE FROM user_warehouse_access WHERE user_id=? AND warehouse_id=?", (uid, wid))
                conn.commit()
                self.audit("org.access_revoke_warehouse", uid, {"warehouse_id": wid})
                self.json({"ok": True})
            finally:
                conn.close()
            return True
        return False


    # ---------- Etapa 3: contactos y perfil fiscal unico ----------
    def _contacts_route(self, method, path, q):
        """Rutas del nucleo /api/contacts/* y /api/company/fiscal-profile."""
        if path == "/api/company/fiscal-profile":
            if method == "GET":
                user = self.require_auth()
                if not user:
                    return True
                conn = self.db()
                try:
                    self.json({"fiscal_profile": _fiscal_public(_fiscal_profile_row(conn))})
                finally:
                    conn.close()
                return True
            if method == "PUT":
                user = self._org_admin("company_fiscal_update")
                if not user:
                    return True
                data = self.body()
                if data is None:
                    self.json({"error": "datos invalidos"}, 400)
                    return True
                conn = self.db()
                try:
                    cur = _fiscal_profile_row(conn)
                    if cur is None:
                        cur = {"legal_name": "", "trade_name": "", "rnc": "", "regime": "",
                               "taxpayer_type": "", "email": "", "phone": "", "address": ""}
                    rnc = _valid_fiscal_doc(data.get("rnc", cur["rnc"]))
                    if rnc is None:
                        self.json({"error": "RNC/cedula invalido (9 digitos RNC o 11 cedula, con digito verificador)"}, 400)
                        return True
                    vals = {
                        "legal_name": clean_str(data.get("legal_name", cur["legal_name"]), 160),
                        "trade_name": clean_str(data.get("trade_name", cur["trade_name"]), 160),
                        "rnc": rnc,
                        "regime": clean_str(data.get("regime", cur["regime"]), 60),
                        "taxpayer_type": clean_str(data.get("taxpayer_type", cur["taxpayer_type"]), 60),
                        "email": clean_str(data.get("email", cur["email"]), 120),
                        "phone": clean_str(data.get("phone", cur["phone"]), 40),
                        "address": clean_str(data.get("address", cur["address"]), 300),
                    }
                    ts = now_iso()
                    conn.execute("INSERT INTO company_fiscal_profile (id,legal_name,trade_name,rnc,regime,taxpayer_type,email,phone,address,created_at,updated_at) "
                                 "VALUES ('default',?,?,?,?,?,?,?,?,?,?) "
                                 "ON CONFLICT(id) DO UPDATE SET legal_name=excluded.legal_name, trade_name=excluded.trade_name, "
                                 "rnc=excluded.rnc, regime=excluded.regime, taxpayer_type=excluded.taxpayer_type, "
                                 "email=excluded.email, phone=excluded.phone, address=excluded.address, updated_at=excluded.updated_at",
                                 (vals["legal_name"], vals["trade_name"], vals["rnc"], vals["regime"],
                                  vals["taxpayer_type"], vals["email"], vals["phone"], vals["address"], ts, ts))
                    conn.commit()
                    self.audit("company_fiscal_update", "default", {"rnc": vals["rnc"], "keys": sorted(data.keys())})
                    self.json({"fiscal_profile": _fiscal_public(_fiscal_profile_row(conn))})
                finally:
                    conn.close()
                return True
            return False

        if path == "/api/contacts":
            if method == "GET":
                user = self.require_auth()
                if not user:
                    return True
                conn = self.db()
                try:
                    try:
                        limit = int(clean_str((q.get("limit") or ["100"])[0], 10))
                        offset = int(clean_str((q.get("offset") or ["0"])[0], 10))
                    except (TypeError, ValueError):
                        self.json({"error": "limit/offset invalidos"}, 400)
                        return True
                    if not (1 <= limit <= 500) or offset < 0:
                        self.json({"error": "limit debe estar entre 1 y 500 y offset >= 0"}, 400)
                        return True
                    term = clean_str((q.get("q") or [""])[0], 80)
                    role = clean_str((q.get("role") or [""])[0], 20)
                    act_raw = clean_str((q.get("active") or [""])[0], 10).lower()
                    if act_raw in ("", "todos", "all"):
                        act_filter = None
                    elif act_raw in ("1", "true"):
                        act_filter = 1
                    elif act_raw in ("0", "false"):
                        act_filter = 0
                    else:
                        self.json({"error": "active invalido (true/false)"}, 400)
                        return True
                    sql = "SELECT DISTINCT c.* FROM contacts c"
                    where = []
                    params = []
                    if role in CONTACT_ROLES:
                        sql += " JOIN contact_roles cr ON cr.contact_id=c.id AND cr.role=?"
                        params.append(role)
                    if act_filter is not None:
                        where.append("c.active=?")
                        params.append(act_filter)
                    if term:
                        digits_term = re.sub(r"\D", "", term)
                        like = "%" + term + "%"
                        dlike = "%" + (digits_term or term) + "%"
                        phone_norm = ("REPLACE(REPLACE(REPLACE(REPLACE(REPLACE(c.phone,'-',''),' ',''),'(',''),')',''),'+','')")
                        where.append("(c.name LIKE ? COLLATE NOCASE OR c.legal_name LIKE ? COLLATE NOCASE "
                                     "OR c.doc_number LIKE ? OR c.email LIKE ? COLLATE NOCASE "
                                     "OR c.phone LIKE ? COLLATE NOCASE OR (?<>'' AND " + phone_norm + " LIKE ?))")
                        params += [like, like, dlike, like, like, digits_term, dlike]
                    if where:
                        sql += " WHERE " + " AND ".join(where)
                    count_sql = "SELECT COUNT(DISTINCT c.id) FROM contacts c"
                    if role in CONTACT_ROLES:
                        count_sql += " JOIN contact_roles cr ON cr.contact_id=c.id AND cr.role=?"
                    if where:
                        count_sql += " WHERE " + " AND ".join(where)
                    total = conn.execute(count_sql, params).fetchone()[0]
                    sql += " ORDER BY c.active DESC, c.name COLLATE NOCASE LIMIT ? OFFSET ?"
                    rows = conn.execute(sql, params + [limit, offset]).fetchall()
                    out = []
                    for r in rows:
                        d = _contact_public(r)
                        d["roles"] = [x[0] for x in conn.execute("SELECT role FROM contact_roles WHERE contact_id=? ORDER BY role", (r["id"],)).fetchall()]
                        out.append(d)
                    self.json({"contacts": out, "pagination": {"total": total, "limit": limit,
                                                               "offset": offset, "has_more": offset + len(out) < total}})
                finally:
                    conn.close()
                return True
            if method == "POST":
                user = self.require_auth()
                if not user:
                    return True
                data = self.body()
                if data is None:
                    self.json({"error": "datos invalidos"}, 400)
                    return True
                name = clean_str(data.get("name"), 160)
                if not name:
                    self.json({"error": "nombre requerido"}, 400)
                    return True
                doc_type = clean_str(data.get("doc_type"), 20).lower()
                if "type" in data and clean_str(data.get("type"), 20).lower() not in ("person", "company"):
                    self.json({"error": "type invalido (person/company)"}, 400)
                    return True
                doc_number = _valid_doc_number(doc_type, data.get("doc_number") or "")
                if doc_number is None:
                    self.json({"error": "documento invalido: RNC/cedula debe tener 9 u 11 digitos"}, 400)
                    return True
                roles = data.get("roles") or ([data.get("role")] if data.get("role") else [])
                if not isinstance(roles, list) or any(r not in CONTACT_ROLES for r in roles):
                    self.json({"error": "roles invalidos (cliente/proveedor/empleado/otro)"}, 400)
                    return True
                tp = data.get("tax_profile") if isinstance(data.get("tax_profile"), dict) else None
                tp_rnc = ""
                tp_wa = 0
                if tp is not None:
                    tp_rnc = _valid_fiscal_doc(tp.get("rnc_cedula") or "")
                    if tp_rnc is None:
                        self.json({"error": "RNC/cedula del perfil fiscal invalido (digito verificador)"}, 400)
                        return True
                    if "withholding_agent" in tp and type(tp["withholding_agent"]) is not bool:
                        self.json({"error": "withholding_agent debe ser booleano (true/false)"}, 400)
                        return True
                    tp_wa = 1 if tp.get("withholding_agent") else 0
                    if tp_rnc and not doc_number:
                        doc_number = tp_rnc
                        if not doc_type:
                            doc_type = "rnc" if len(tp_rnc) == 9 else "cedula"
                conn = self.db()
                try:
                    ts = now_iso()
                    cid = new_id("ct_")
                    ctype = clean_str(data.get("type"), 20).lower() or ("person" if doc_type == "cedula" else "company")
                    try:
                        conn.execute("INSERT INTO contacts (id,name,legal_name,type,doc_type,doc_number,email,phone,notes,active,created_at,updated_at) "
                                     "VALUES (?,?,?,?,?,?,?,?,?,1,?,?)",
                                     (cid, name, clean_str(data.get("legal_name"), 160), ctype, doc_type, doc_number,
                                      clean_str(data.get("email"), 120), clean_str(data.get("phone"), 40),
                                      clean_str(data.get("notes"), 500), ts, ts))
                    except sqlite3.IntegrityError:
                        conn.rollback()
                        self.json({"error": "ya existe un contacto con ese documento"}, 409)
                        return True
                    for role in roles:
                        conn.execute("INSERT OR IGNORE INTO contact_roles (contact_id, role) VALUES (?,?)", (cid, role))
                    if tp is not None:
                        conn.execute("INSERT INTO contact_tax_profiles (contact_id,taxpayer_type,rnc_cedula,regime,withholding_agent,created_at,updated_at) "
                                     "VALUES (?,?,?,?,?,?,?)",
                                     (cid, clean_str(tp.get("taxpayer_type"), 60), tp_rnc or doc_number,
                                      clean_str(tp.get("regime"), 60), tp_wa, ts, ts))
                    conn.commit()
                    self.audit("contact_create", cid, {"roles": roles, "doc_type": doc_type})
                    self.json({"contact": _contact_detail(conn, cid)}, 201)
                finally:
                    conn.close()
                return True
            return False

        m = re.match(r"^/api/contacts/([A-Za-z0-9_]+)$", path)
        if m:
            cid = m.group(1)
            if method == "GET":
                user = self.require_auth()
                if not user:
                    return True
                conn = self.db()
                try:
                    d = _contact_detail(conn, cid)
                    if d is None:
                        self.json({"error": "contacto no encontrado"}, 404)
                        return True
                    self.json({"contact": d})
                finally:
                    conn.close()
                return True
            if method == "PATCH":
                user = self.require_auth()
                if not user:
                    return True
                data = self.body()
                if data is None:
                    self.json({"error": "datos invalidos"}, 400)
                    return True
                conn = self.db()
                try:
                    row = conn.execute("SELECT * FROM contacts WHERE id=?", (cid,)).fetchone()
                    if row is None:
                        self.json({"error": "contacto no encontrado"}, 404)
                        return True
                    if "active" in data:
                        _oka, _act = None, None
                        if type(data["active"]) is not bool:
                            self.json({"error": "active debe ser booleano (true/false)"}, 400)
                            return True
                        _act = int(data["active"])
                        if _act != row["active"]:
                            if not self._org_admin("contact_active:" + cid):
                                return True
                    if "type" in data and clean_str(data.get("type"), 20).lower() not in ("person", "company"):
                        self.json({"error": "type invalido (person/company)"}, 400)
                        return True
                    doc_type = clean_str(data.get("doc_type", row["doc_type"]), 20).lower()
                    doc_number = _valid_doc_number(doc_type, data.get("doc_number", row["doc_number"]))
                    if doc_number is None:
                        self.json({"error": "documento invalido: RNC/cedula debe tener 9 u 11 digitos"}, 400)
                        return True
                    name = clean_str(data.get("name", row["name"]), 160) or row["name"]
                    if not clean_str(data.get("name", row["name"]), 160):
                        self.json({"error": "nombre no puede estar vacio"}, 400)
                        return True
                    active = int(data["active"]) if ("active" in data and type(data["active"]) is bool) else row["active"]
                    try:
                        conn.execute("UPDATE contacts SET name=?, legal_name=?, type=?, doc_type=?, doc_number=?, email=?, phone=?, notes=?, active=?, updated_at=? WHERE id=?",
                                     (name, clean_str(data.get("legal_name", row["legal_name"]), 160),
                                      clean_str(data.get("type", row["type"] if "type" in row.keys() else ("person" if row["doc_type"] == "cedula" else "company")), 20).lower(),
                                      doc_type, doc_number,
                                      clean_str(data.get("email", row["email"]), 120), clean_str(data.get("phone", row["phone"]), 40),
                                      clean_str(data.get("notes", row["notes"]), 500), active, now_iso(), cid))
                    except sqlite3.IntegrityError:
                        conn.rollback()
                        self.json({"error": "ya existe un contacto con ese documento"}, 409)
                        return True
                    conn.commit()
                    if active != row["active"]:
                        self.audit("contact_activate" if active else "contact_deactivate", cid)
                    else:
                        self.audit("contact_update", cid)
                    self.json({"contact": _contact_detail(conn, cid)})
                finally:
                    conn.close()
                return True
            if method == "DELETE":
                # Borrado logico: desactivar (nunca se pierden vinculos ni historico).
                user = self._org_admin("contact_delete:" + cid)
                if not user:
                    return True
                conn = self.db()
                try:
                    row = conn.execute("SELECT * FROM contacts WHERE id=?", (cid,)).fetchone()
                    if row is None:
                        self.json({"error": "contacto no encontrado"}, 404)
                        return True
                    conn.execute("UPDATE contacts SET active=0, updated_at=? WHERE id=?", (now_iso(), cid))
                    conn.commit()
                    self.audit("contact_deactivate", cid)
                    self.json({"ok": True, "deactivated": True, "contact": _contact_detail(conn, cid)})
                finally:
                    conn.close()
                return True
            return False

        m = re.match(r"^/api/contacts/([A-Za-z0-9_]+)/roles$", path)
        if m and method == "POST":
            cid = m.group(1)
            user = self.require_auth()
            if not user:
                return True
            data = self.body()
            if data is None:
                self.json({"error": "datos invalidos"}, 400)
                return True
            role = clean_str(data.get("role"), 20)
            if role not in CONTACT_ROLES:
                self.json({"error": "rol invalido (cliente/proveedor/empleado/otro)"}, 400)
                return True
            conn = self.db()
            try:
                if conn.execute("SELECT 1 FROM contacts WHERE id=?", (cid,)).fetchone() is None:
                    self.json({"error": "contacto no encontrado"}, 404)
                    return True
                conn.execute("INSERT OR IGNORE INTO contact_roles (contact_id, role) VALUES (?,?)", (cid, role))
                conn.commit()
                self.audit("contact_role_grant", cid, {"role": role})
                self.json({"contact": _contact_detail(conn, cid)})
            finally:
                conn.close()
            return True
        m = re.match(r"^/api/contacts/([A-Za-z0-9_]+)/roles/([a-z]+)$", path)
        if m and method == "DELETE":
            cid, role = m.group(1), m.group(2)
            user = self.require_auth()
            if not user:
                return True
            conn = self.db()
            try:
                if conn.execute("SELECT 1 FROM contacts WHERE id=?", (cid,)).fetchone() is None:
                    self.json({"error": "contacto no encontrado"}, 404)
                    return True
                conn.execute("DELETE FROM contact_roles WHERE contact_id=? AND role=?", (cid, role))
                conn.commit()
                self.audit("contact_role_revoke", cid, {"role": role})
                self.json({"contact": _contact_detail(conn, cid)})
            finally:
                conn.close()
            return True

        m = re.match(r"^/api/contacts/([A-Za-z0-9_]+)/tax-profile$", path)
        if m and method == "PUT":
            cid = m.group(1)
            user = self.require_auth()
            if not user:
                return True
            data = self.body()
            if data is None:
                self.json({"error": "datos invalidos"}, 400)
                return True
            rnc = _valid_fiscal_doc(data.get("rnc_cedula") or "")
            if rnc is None:
                self.json({"error": "RNC/cedula invalido (digito verificador)"}, 400)
                return True
            if "withholding_agent" in data and type(data["withholding_agent"]) is not bool:
                self.json({"error": "withholding_agent debe ser booleano (true/false)"}, 400)
                return True
            conn = self.db()
            try:
                crow = conn.execute("SELECT * FROM contacts WHERE id=?", (cid,)).fetchone()
                if crow is None:
                    self.json({"error": "contacto no encontrado"}, 404)
                    return True
                ts = now_iso()
                cur = conn.execute("SELECT * FROM contact_tax_profiles WHERE contact_id=?", (cid,)).fetchone()
                wa = int(bool(data["withholding_agent"])) if "withholding_agent" in data else (cur["withholding_agent"] if cur else 0)
                try:
                    conn.execute("INSERT INTO contact_tax_profiles (contact_id,taxpayer_type,rnc_cedula,regime,withholding_agent,created_at,updated_at) "
                                 "VALUES (?,?,?,?,?,?,?) ON CONFLICT(contact_id) DO UPDATE SET taxpayer_type=excluded.taxpayer_type, "
                                 "rnc_cedula=excluded.rnc_cedula, regime=excluded.regime, withholding_agent=excluded.withholding_agent, updated_at=excluded.updated_at",
                                 (cid, clean_str(data.get("taxpayer_type", cur["taxpayer_type"] if cur else ""), 60),
                                  rnc if "rnc_cedula" in data else (cur["rnc_cedula"] if cur else ""),
                                  clean_str(data.get("regime", cur["regime"] if cur else ""), 60), wa, ts, ts))
                    if rnc and not crow["doc_number"]:
                        conn.execute("UPDATE contacts SET doc_type=?, doc_number=?, updated_at=? WHERE id=?",
                                     ("rnc" if len(rnc) == 9 else "cedula", rnc, ts, cid))
                except sqlite3.IntegrityError:
                    conn.rollback()
                    self.json({"error": "ya existe un contacto con ese documento"}, 409)
                    return True
                conn.commit()
                self.audit("contact_tax_profile_update", cid, {"regime": clean_str(data.get("regime", ""), 60)})
                self.json({"contact": _contact_detail(conn, cid)})
            finally:
                conn.close()
            return True

        m = re.match(r"^/api/contacts/([A-Za-z0-9_]+)/addresses$", path)
        if m and method == "POST":
            cid = m.group(1)
            user = self.require_auth()
            if not user:
                return True
            data = self.body()
            if data is None:
                self.json({"error": "datos invalidos"}, 400)
                return True
            if "is_default" in data and type(data["is_default"]) is not bool:
                self.json({"error": "is_default debe ser booleano (true/false)"}, 400)
                return True
            conn = self.db()
            try:
                if conn.execute("SELECT 1 FROM contacts WHERE id=?", (cid,)).fetchone() is None:
                    self.json({"error": "contacto no encontrado"}, 404)
                    return True
                ts = now_iso()
                aid = new_id("ca_")
                if data.get("is_default"):
                    try:
                        conn.execute("BEGIN IMMEDIATE")
                    except Exception:
                        pass
                    conn.execute("UPDATE contact_addresses SET is_default=0 WHERE contact_id=? AND kind=?",
                                 (cid, clean_str(data.get("kind") or "fiscal", 30)))
                conn.execute("INSERT INTO contact_addresses (id,contact_id,kind,label,line1,line2,city,state,postal,country,is_default,created_at,updated_at) "
                             "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                             (aid, cid, clean_str(data.get("kind") or "fiscal", 30), clean_str(data.get("label"), 60),
                              clean_str(data.get("line1"), 200), clean_str(data.get("line2"), 200),
                              clean_str(data.get("city"), 80), clean_str(data.get("state"), 80),
                              clean_str(data.get("postal"), 20), clean_str(data.get("country") or "DO", 10),
                              1 if data.get("is_default") else 0, ts, ts))
                conn.commit()
                self.audit("contact_address_create", cid, {"address_id": aid})
                self.json({"contact": _contact_detail(conn, cid)}, 201)
            finally:
                conn.close()
            return True
        m = re.match(r"^/api/contacts/([A-Za-z0-9_]+)/addresses/([A-Za-z0-9_]+)$", path)
        if m and method in ("PATCH", "DELETE"):
            cid, aid = m.group(1), m.group(2)
            user = self.require_auth()
            if not user:
                return True
            conn = self.db()
            try:
                row = conn.execute("SELECT * FROM contact_addresses WHERE id=? AND contact_id=?", (aid, cid)).fetchone()
                if row is None:
                    self.json({"error": "direccion no encontrada"}, 404)
                    return True
                if method == "DELETE":
                    conn.execute("DELETE FROM contact_addresses WHERE id=?", (aid,))
                    conn.commit()
                    self.audit("contact_address_delete", cid, {"address_id": aid})
                    self.json({"contact": _contact_detail(conn, cid)})
                    return True
                data = self.body()
                if data is None:
                    self.json({"error": "datos invalidos"}, 400)
                    return True
                if "is_default" in data and type(data["is_default"]) is not bool:
                    self.json({"error": "is_default debe ser booleano (true/false)"}, 400)
                    return True
                if data.get("is_default"):
                    try:
                        conn.execute("BEGIN IMMEDIATE")
                    except Exception:
                        pass
                    conn.execute("UPDATE contact_addresses SET is_default=0 WHERE contact_id=? AND kind=? AND id<>?",
                                 (cid, clean_str(data.get("kind", row["kind"]), 30), aid))
                conn.execute("UPDATE contact_addresses SET kind=?, label=?, line1=?, line2=?, city=?, state=?, postal=?, country=?, is_default=?, updated_at=? WHERE id=?",
                             (clean_str(data.get("kind", row["kind"]), 30), clean_str(data.get("label", row["label"]), 60),
                              clean_str(data.get("line1", row["line1"]), 200), clean_str(data.get("line2", row["line2"]), 200),
                              clean_str(data.get("city", row["city"]), 80), clean_str(data.get("state", row["state"]), 80),
                              clean_str(data.get("postal", row["postal"]), 20), clean_str(data.get("country", row["country"]), 10),
                              int(bool(data["is_default"])) if "is_default" in data else row["is_default"], now_iso(), aid))
                conn.commit()
                self.audit("contact_address_update", cid, {"address_id": aid})
                self.json({"contact": _contact_detail(conn, cid)})
            finally:
                conn.close()
            return True

        m = re.match(r"^/api/contacts/([A-Za-z0-9_]+)/persons$", path)
        if m and method == "POST":
            cid = m.group(1)
            user = self.require_auth()
            if not user:
                return True
            data = self.body()
            if data is None:
                self.json({"error": "datos invalidos"}, 400)
                return True
            name = clean_str(data.get("name"), 120)
            if not name:
                self.json({"error": "nombre de la persona requerido"}, 400)
                return True
            if "is_primary" in data and type(data["is_primary"]) is not bool:
                self.json({"error": "is_primary debe ser booleano (true/false)"}, 400)
                return True
            conn = self.db()
            try:
                if conn.execute("SELECT 1 FROM contacts WHERE id=?", (cid,)).fetchone() is None:
                    self.json({"error": "contacto no encontrado"}, 404)
                    return True
                ts = now_iso()
                pid = new_id("cp_")
                _primary = bool(data.get("is_primary"))
                if _primary:
                    try:
                        conn.execute("BEGIN IMMEDIATE")
                    except Exception:
                        pass
                    conn.execute("UPDATE contact_persons SET is_primary=0 WHERE contact_id=? AND is_primary=1", (cid,))
                try:
                    conn.execute("INSERT INTO contact_persons (id,contact_id,name,job_title,phone,email,notes,active,is_primary,created_at,updated_at) "
                                 "VALUES (?,?,?,?,?,?,?,1,?,?,?)",
                                 (pid, cid, name, clean_str(data.get("job_title"), 80), clean_str(data.get("phone"), 40),
                                  clean_str(data.get("email"), 120), clean_str(data.get("notes"), 300),
                                  1 if _primary else 0, ts, ts))
                except sqlite3.IntegrityError:
                    conn.rollback()
                    self.json({"error": "ya hay una persona principal activa en este contacto"}, 409)
                    return True
                conn.commit()
                self.audit("contact_person_create", cid, {"person_id": pid})
                self.json({"contact": _contact_detail(conn, cid)}, 201)
            finally:
                conn.close()
            return True
        m = re.match(r"^/api/contacts/([A-Za-z0-9_]+)/persons/([A-Za-z0-9_]+)$", path)
        if m and method in ("PATCH", "DELETE"):
            cid, pid = m.group(1), m.group(2)
            user = self.require_auth()
            if not user:
                return True
            conn = self.db()
            try:
                row = conn.execute("SELECT * FROM contact_persons WHERE id=? AND contact_id=?", (pid, cid)).fetchone()
                if row is None:
                    self.json({"error": "persona no encontrada"}, 404)
                    return True
                if method == "DELETE":
                    conn.execute("DELETE FROM contact_persons WHERE id=?", (pid,))
                    conn.commit()
                    self.audit("contact_person_delete", cid, {"person_id": pid})
                    self.json({"contact": _contact_detail(conn, cid)})
                    return True
                data = self.body()
                if data is None:
                    self.json({"error": "datos invalidos"}, 400)
                    return True
                if "active" in data and type(data["active"]) is not bool:
                    self.json({"error": "active debe ser booleano (true/false)"}, 400)
                    return True
                if "is_primary" in data and type(data["is_primary"]) is not bool:
                    self.json({"error": "is_primary debe ser booleano (true/false)"}, 400)
                    return True
                _new_active = int(bool(data["active"])) if "active" in data else row["active"]
                _new_primary = int(bool(data["is_primary"])) if "is_primary" in data else row["is_primary"]
                if not _new_active:
                    _new_primary = 0
                if _new_primary and not row["is_primary"]:
                    try:
                        conn.execute("BEGIN IMMEDIATE")
                    except Exception:
                        pass
                    conn.execute("UPDATE contact_persons SET is_primary=0 WHERE contact_id=? AND is_primary=1 AND id<>?", (cid, pid))
                try:
                    conn.execute("UPDATE contact_persons SET name=?, job_title=?, phone=?, email=?, notes=?, active=?, is_primary=?, updated_at=? WHERE id=?",
                                 (clean_str(data.get("name", row["name"]), 120) or row["name"],
                                  clean_str(data.get("job_title", row["job_title"]), 80),
                                  clean_str(data.get("phone", row["phone"]), 40),
                                  clean_str(data.get("email", row["email"]), 120),
                                  clean_str(data.get("notes", row["notes"]), 300),
                                  _new_active, _new_primary, now_iso(), pid))
                except sqlite3.IntegrityError:
                    conn.rollback()
                    self.json({"error": "ya hay una persona principal activa en este contacto"}, 409)
                    return True
                conn.commit()
                self.audit("contact_person_update", cid, {"person_id": pid})
                self.json({"contact": _contact_detail(conn, cid)})
            finally:
                conn.close()
            return True
        return False

    def _catalog_admin(self, resource):
        user = self.require_admin()
        if not user:
            self.audit("products.admin_denied", resource)
            return None
        return user

    def _products_route(self, method, path, q):
        """Rutas del dominio central de Productos (/api/products/*).

        Lectura: cualquier sesion autenticada del tenant. Mutaciones: solo
        administradores (el backend manda). Todo vive en la BD del tenant;
        los IDs se resuelven siempre dentro de esa BD."""
        def qp(name, default=""):
            return clean_str((q.get(name) or [default])[0], 80)

        # ---------------- categorias -> /api/products/categories ----------------
        if path == "/api/products/categories":
            if method == "GET":
                user = self.require_auth()
                if not user:
                    return True
                conn = self.db()
                try:
                    rows = conn.execute("SELECT * FROM product_categories ORDER BY name COLLATE NOCASE, id").fetchall()
                    self.json({"categories": [_cat_category_public(r) for r in rows]})
                finally:
                    conn.close()
                return True
            if method == "POST":
                user = self._catalog_admin("products:category_create")
                if not user:
                    return True
                data = self.body()
                if data is None:
                    self.json({"error": "datos invalidos"}, 400)
                    return True
                name = clean_str(data.get("name"), 120)
                if not name:
                    self.json({"error": "nombre requerido"}, 400)
                    return True
                description = clean_str(data.get("description"), 400)
                parent_id = clean_str(data.get("parent_id"), 64) or None
                okb, active = _org_bool(data, "active", 1)
                if not okb:
                    self.json({"error": "active debe ser booleano (true/false)"}, 400)
                    return True
                conn = self.db()
                try:
                    try:
                        conn.execute("BEGIN IMMEDIATE")
                    except sqlite3.OperationalError:
                        pass
                    if parent_id:
                        prow = conn.execute("SELECT * FROM product_categories WHERE id=?", (parent_id,)).fetchone()
                        if not prow:
                            conn.rollback()
                            self.json({"error": "categoria padre no encontrada"}, 404)
                            return True
                        if not prow["active"]:
                            conn.rollback()
                            self.json({"error": "la categoria padre esta inactiva"}, 400)
                            return True
                    if conn.execute("SELECT 1 FROM product_categories WHERE parent_id IS ? AND name=? COLLATE NOCASE",
                                    (parent_id, name)).fetchone():
                        conn.rollback()
                        self.json({"error": "ya existe una categoria con ese nombre en el mismo nivel"}, 409)
                        return True
                    ts = _cat_now()
                    cid = new_id("pcat_")
                    conn.execute("INSERT INTO product_categories (id,name,description,parent_id,active,created_by,created_at,updated_at) "
                                 "VALUES (?,?,?,?,?,?,?,?)",
                                 (cid, name, description, parent_id, active, user["id"], ts, ts))
                    conn.commit()
                    row = conn.execute("SELECT * FROM product_categories WHERE id=?", (cid,)).fetchone()
                    self.audit("products.category_create", cid, {"name": name, "parent_id": parent_id or ""})
                    self.json({"category": _cat_category_public(row)}, 201)
                finally:
                    conn.close()
                return True
            return False
        m = re.match(r"^/api/products/categories/([A-Za-z0-9_]+)$", path)
        if m:
            cid = m.group(1)
            if method == "PATCH":
                user = self._catalog_admin("products:category_update:" + cid)
                if not user:
                    return True
                data = self.body()
                if data is None:
                    self.json({"error": "datos invalidos"}, 400)
                    return True
                conn = self.db()
                try:
                    try:
                        conn.execute("BEGIN IMMEDIATE")
                    except sqlite3.OperationalError:
                        pass
                    row = conn.execute("SELECT * FROM product_categories WHERE id=?", (cid,)).fetchone()
                    if not row:
                        conn.rollback()
                        self.json({"error": "categoria no encontrada"}, 404)
                        return True
                    base = clean_str(data.get("base_updated_at"), 40)
                    if base and base != row["updated_at"]:
                        conn.rollback()
                        self.json({"error": "conflicto: la categoria cambio en el servidor", "code": "conflict",
                                   "current": _cat_category_public(row)}, 409)
                        return True
                    name = clean_str(data.get("name", row["name"]), 120)
                    if not name:
                        conn.rollback()
                        self.json({"error": "nombre requerido"}, 400)
                        return True
                    description = clean_str(data.get("description", row["description"]), 400)
                    parent_id = row["parent_id"] or None
                    if "parent_id" in data:
                        parent_id = clean_str(data.get("parent_id"), 64) or None
                    if parent_id:
                        if parent_id == cid:
                            conn.rollback()
                            self.json({"error": "una categoria no puede ser su propia categoria padre"}, 400)
                            return True
                        prow = conn.execute("SELECT * FROM product_categories WHERE id=?", (parent_id,)).fetchone()
                        if not prow:
                            conn.rollback()
                            self.json({"error": "categoria padre no encontrada"}, 404)
                            return True
                        if not prow["active"]:
                            conn.rollback()
                            self.json({"error": "la categoria padre esta inactiva"}, 400)
                            return True
                        # Prevencion de ciclos: el nuevo padre no puede ser descendiente de esta categoria.
                        walk = parent_id
                        seen = set()
                        while walk and walk not in seen:
                            if walk == cid:
                                conn.rollback()
                                self.json({"error": "ciclo jerarquico: la categoria padre seria descendiente de si misma"}, 400)
                                return True
                            seen.add(walk)
                            pr = conn.execute("SELECT parent_id FROM product_categories WHERE id=?", (walk,)).fetchone()
                            walk = (pr["parent_id"] or None) if pr else None
                    if conn.execute("SELECT 1 FROM product_categories WHERE parent_id IS ? AND name=? COLLATE NOCASE AND id<>?",
                                    (parent_id, name, cid)).fetchone():
                        conn.rollback()
                        self.json({"error": "ya existe una categoria con ese nombre en el mismo nivel"}, 409)
                        return True
                    okb, active = _org_bool(data, "active", row["active"])
                    if not okb:
                        conn.rollback()
                        self.json({"error": "active debe ser booleano (true/false)"}, 400)
                        return True
                    conn.execute("UPDATE product_categories SET name=?, description=?, parent_id=?, active=?, updated_at=? WHERE id=?",
                                 (name, description, parent_id, active, _cat_now(), cid))
                    conn.commit()
                    out = conn.execute("SELECT * FROM product_categories WHERE id=?", (cid,)).fetchone()
                    if active != row["active"]:
                        self.audit("products.category_activate" if active else "products.category_deactivate", cid, {"name": name})
                    else:
                        self.audit("products.category_update", cid, {"name": name})
                    self.json({"category": _cat_category_public(out)})
                finally:
                    conn.close()
                return True
            if method == "DELETE":
                user = self._catalog_admin("products:category_delete:" + cid)
                if not user:
                    return True
                conn = self.db()
                try:
                    try:
                        conn.execute("BEGIN IMMEDIATE")
                    except sqlite3.OperationalError:
                        pass
                    row = conn.execute("SELECT * FROM product_categories WHERE id=?", (cid,)).fetchone()
                    if not row:
                        conn.rollback()
                        self.json({"error": "categoria no encontrada"}, 404)
                        return True
                    if conn.execute("SELECT 1 FROM product_categories WHERE parent_id=?", (cid,)).fetchone():
                        conn.rollback()
                        self.json({"error": "la categoria tiene subcategorias: no se elimina fisicamente (desactivala)"}, 409)
                        return True
                    if conn.execute("SELECT 1 FROM products WHERE category_id=?", (cid,)).fetchone():
                        conn.rollback()
                        self.json({"error": "la categoria esta en uso por productos: no se elimina fisicamente (desactivala)"}, 409)
                        return True
                    conn.execute("DELETE FROM product_categories WHERE id=?", (cid,))
                    conn.commit()
                    self.audit("products.category_delete", cid, {"name": row["name"]})
                    self.json({"ok": True})
                finally:
                    conn.close()
                return True
            return False

        # ---------------- unidades -> /api/products/units ----------------
        if path == "/api/products/units/convert":
            if method in ("GET", "POST"):
                user = self.require_auth()
                if not user:
                    return True
                if method == "POST":
                    data = self.body()
                    if data is None:
                        self.json({"error": "datos invalidos"}, 400)
                        return True
                else:
                    data = {"from": qp("from"), "to": qp("to"), "quantity": qp("quantity", qp("qty"))}
                from_ref = clean_str(data.get("from"), 40)
                to_ref = clean_str(data.get("to"), 40)
                qty = _cat_decimal(data.get("quantity", data.get("qty")), allow_zero=True)
                if not from_ref or not to_ref:
                    self.json({"error": "indica unidad de origen y destino"}, 400)
                    return True
                if qty is None:
                    self.json({"error": "cantidad invalida (decimal no negativo)"}, 400)
                    return True
                conn = self.db()
                try:
                    def _unit(ref):
                        return conn.execute("SELECT * FROM units_of_measure WHERE id=? OR UPPER(code)=?", (ref, ref.upper())).fetchone()
                    fu = _unit(from_ref)
                    tu = _unit(to_ref)
                    if not fu or not tu:
                        self.json({"error": "unidad no encontrada"}, 404)
                        return True
                    if fu["dimension"] != tu["dimension"]:
                        self.json({"error": "unidades incompatibles: distinta dimension (%s vs %s)" % (fu["dimension"], tu["dimension"])}, 400)
                        return True
                    try:
                        factor_from = Fraction(Decimal(fu["factor_to_base"]))
                        factor_to = Fraction(Decimal(tu["factor_to_base"]))
                    except (InvalidOperation, ValueError, ZeroDivisionError):
                        self.json({"error": "factor de unidad invalido en el catalogo"}, 500)
                        return True
                    if factor_from <= 0 or factor_to <= 0:
                        self.json({"error": "factor de unidad invalido en el catalogo"}, 500)
                        return True
                    # Aritmetica racional exacta (sin float ni redondeo silencioso).
                    exact = Fraction(qty) * factor_from / factor_to
                    decimal_result = _cat_fraction_decimal_str(exact)
                    rational_result = _cat_fraction_rational_str(exact)
                    if decimal_result is not None:
                        result, result_type = decimal_result, "decimal"
                    else:
                        result, result_type = rational_result, "rational"
                    self.json({"from": fu["code"], "to": tu["code"], "dimension": fu["dimension"],
                               "quantity": _cat_decimal_str(qty), "result": result,
                               "result_type": result_type, "rational": rational_result,
                               "exact": True})
                finally:
                    conn.close()
                return True
            return False
        if path == "/api/products/units":
            if method == "GET":
                user = self.require_auth()
                if not user:
                    return True
                conn = self.db()
                try:
                    dim = qp("dimension").lower()
                    if dim:
                        rows = conn.execute("SELECT * FROM units_of_measure WHERE dimension=? ORDER BY name COLLATE NOCASE, code", (dim,)).fetchall()
                    else:
                        rows = conn.execute("SELECT * FROM units_of_measure ORDER BY dimension, name COLLATE NOCASE, code").fetchall()
                    self.json({"units": [_cat_unit_public(r) for r in rows]})
                finally:
                    conn.close()
                return True
            if method == "POST":
                user = self._catalog_admin("products:unit_create")
                if not user:
                    return True
                data = self.body()
                if data is None:
                    self.json({"error": "datos invalidos"}, 400)
                    return True
                code = clean_str(data.get("code"), 20).upper()
                if not re.match(r"^[A-Z0-9][A-Z0-9._-]{0,19}$", code):
                    self.json({"error": "codigo de unidad invalido"}, 400)
                    return True
                name = clean_str(data.get("name"), 80)
                if not name:
                    self.json({"error": "nombre requerido"}, 400)
                    return True
                dimension = clean_str(data.get("dimension"), 40).lower()
                if not re.match(r"^[a-z][a-z0-9_-]{1,39}$", dimension):
                    self.json({"error": "dimension invalida"}, 400)
                    return True
                factor = _cat_decimal(data.get("factor_to_base"))
                if factor is None:
                    self.json({"error": "factor_to_base invalido (decimal exacto > 0)"}, 400)
                    return True
                factor_s = _cat_decimal_str(factor)
                okb, active = _org_bool(data, "active", 1)
                if not okb:
                    self.json({"error": "active debe ser booleano (true/false)"}, 400)
                    return True
                conn = self.db()
                try:
                    try:
                        conn.execute("BEGIN IMMEDIATE")
                    except sqlite3.OperationalError:
                        pass
                    if conn.execute("SELECT 1 FROM units_of_measure WHERE UPPER(code)=?", (code,)).fetchone():
                        conn.rollback()
                        self.json({"error": "ya existe una unidad con ese codigo"}, 409)
                        return True
                    ts = _cat_now()
                    uid = new_id("uom_")
                    conn.execute("INSERT INTO units_of_measure (id,code,name,dimension,factor_to_base,active,created_by,created_at,updated_at) "
                                 "VALUES (?,?,?,?,?,?,?,?,?)",
                                 (uid, code, name, dimension, factor_s, active, user["id"], ts, ts))
                    conn.commit()
                    row = conn.execute("SELECT * FROM units_of_measure WHERE id=?", (uid,)).fetchone()
                    self.audit("products.unit_create", uid, {"code": code, "dimension": dimension, "factor": factor_s})
                    self.json({"unit": _cat_unit_public(row)}, 201)
                finally:
                    conn.close()
                return True
            return False
        m = re.match(r"^/api/products/units/([A-Za-z0-9_]+)$", path)
        if m:
            uid = m.group(1)
            if method == "PATCH":
                user = self._catalog_admin("products:unit_update:" + uid)
                if not user:
                    return True
                data = self.body()
                if data is None:
                    self.json({"error": "datos invalidos"}, 400)
                    return True
                conn = self.db()
                try:
                    try:
                        conn.execute("BEGIN IMMEDIATE")
                    except sqlite3.OperationalError:
                        pass
                    row = conn.execute("SELECT * FROM units_of_measure WHERE id=?", (uid,)).fetchone()
                    if not row:
                        conn.rollback()
                        self.json({"error": "unidad no encontrada"}, 404)
                        return True
                    base = clean_str(data.get("base_updated_at"), 40)
                    if base and base != row["updated_at"]:
                        conn.rollback()
                        self.json({"error": "conflicto: la unidad cambio en el servidor", "code": "conflict",
                                   "current": _cat_unit_public(row)}, 409)
                        return True
                    if "dimension" in data and clean_str(data.get("dimension"), 40).lower() != row["dimension"]:
                        conn.rollback()
                        self.json({"error": "la dimension de una unidad no se puede cambiar; crea una unidad nueva"}, 400)
                        return True
                    if "factor_to_base" in data:
                        factor = _cat_decimal(data.get("factor_to_base"))
                        if factor is None or _cat_decimal_str(factor) != row["factor_to_base"]:
                            conn.rollback()
                            self.json({"error": "el factor de conversion es inmutable para no alterar documentos/movimientos; crea una unidad nueva"}, 400)
                            return True
                    code = clean_str(data.get("code", row["code"]), 20).upper()
                    if not re.match(r"^[A-Z0-9][A-Z0-9._-]{0,19}$", code):
                        conn.rollback()
                        self.json({"error": "codigo de unidad invalido"}, 400)
                        return True
                    name = clean_str(data.get("name", row["name"]), 80)
                    if not name:
                        conn.rollback()
                        self.json({"error": "nombre requerido"}, 400)
                        return True
                    okb, active = _org_bool(data, "active", row["active"])
                    if not okb:
                        conn.rollback()
                        self.json({"error": "active debe ser booleano (true/false)"}, 400)
                        return True
                    if conn.execute("SELECT 1 FROM units_of_measure WHERE UPPER(code)=? AND id<>?", (code, uid)).fetchone():
                        conn.rollback()
                        self.json({"error": "ya existe una unidad con ese codigo"}, 409)
                        return True
                    conn.execute("UPDATE units_of_measure SET code=?, name=?, active=?, updated_at=? WHERE id=?",
                                 (code, name, active, _cat_now(), uid))
                    conn.commit()
                    out = conn.execute("SELECT * FROM units_of_measure WHERE id=?", (uid,)).fetchone()
                    if active != row["active"]:
                        self.audit("products.unit_activate" if active else "products.unit_deactivate", uid, {"code": code})
                    else:
                        self.audit("products.unit_update", uid, {"code": code})
                    self.json({"unit": _cat_unit_public(out)})
                finally:
                    conn.close()
                return True
            if method == "DELETE":
                user = self._catalog_admin("products:unit_delete:" + uid)
                if not user:
                    return True
                conn = self.db()
                try:
                    try:
                        conn.execute("BEGIN IMMEDIATE")
                    except sqlite3.OperationalError:
                        pass
                    row = conn.execute("SELECT * FROM units_of_measure WHERE id=?", (uid,)).fetchone()
                    if not row:
                        conn.rollback()
                        self.json({"error": "unidad no encontrada"}, 404)
                        return True
                    if conn.execute("SELECT 1 FROM products WHERE unit_id=?", (uid,)).fetchone():
                        conn.rollback()
                        self.json({"error": "la unidad esta en uso por productos: no se elimina fisicamente (desactivala)"}, 409)
                        return True
                    conn.execute("DELETE FROM units_of_measure WHERE id=?", (uid,))
                    conn.commit()
                    self.audit("products.unit_delete", uid, {"code": row["code"]})
                    self.json({"ok": True})
                finally:
                    conn.close()
                return True
            return False

        # ---------------- listas de precios -> /api/products/price-lists ----------------
        if path == "/api/products/price-lists":
            if method == "GET":
                user = self.require_auth()
                if not user:
                    return True
                conn = self.db()
                try:
                    rows = conn.execute("SELECT * FROM price_lists ORDER BY is_default DESC, name COLLATE NOCASE, id").fetchall()
                    self.json({"price_lists": [_cat_pricelist_public(r) for r in rows]})
                finally:
                    conn.close()
                return True
            if method == "POST":
                user = self._catalog_admin("products:pricelist_create")
                if not user:
                    return True
                data = self.body()
                if data is None:
                    self.json({"error": "datos invalidos"}, 400)
                    return True
                name = clean_str(data.get("name"), 80)
                if not name:
                    self.json({"error": "nombre requerido"}, 400)
                    return True
                description = clean_str(data.get("description"), 300)
                okb, active = _org_bool(data, "active", 1)
                okd, is_def = _org_bool(data, "is_default", 0)
                if not okb or not okd:
                    self.json({"error": "active/is_default deben ser booleanos (true/false)"}, 400)
                    return True
                if is_def and not active:
                    self.json({"error": "una lista predeterminada debe estar activa"}, 400)
                    return True
                conn = self.db()
                try:
                    try:
                        conn.execute("BEGIN IMMEDIATE")
                    except sqlite3.OperationalError:
                        pass
                    if conn.execute("SELECT 1 FROM price_lists WHERE name=? COLLATE NOCASE", (name,)).fetchone():
                        conn.rollback()
                        self.json({"error": "ya existe una lista de precios con ese nombre"}, 409)
                        return True
                    ts = _cat_now()
                    plid = new_id("pl_")
                    if is_def:
                        conn.execute("UPDATE price_lists SET is_default=0 WHERE is_default=1")
                    conn.execute("INSERT INTO price_lists (id,name,description,active,is_default,created_by,created_at,updated_at) "
                                 "VALUES (?,?,?,?,?,?,?,?)",
                                 (plid, name, description, active, is_def, user["id"], ts, ts))
                    conn.commit()
                    row = conn.execute("SELECT * FROM price_lists WHERE id=?", (plid,)).fetchone()
                    self.audit("products.pricelist_create", plid, {"name": name, "is_default": bool(is_def)})
                    self.json({"price_list": _cat_pricelist_public(row)}, 201)
                finally:
                    conn.close()
                return True
            return False
        m = re.match(r"^/api/products/price-lists/([A-Za-z0-9_]+)$", path)
        if m:
            plid = m.group(1)
            if method == "PATCH":
                user = self._catalog_admin("products:pricelist_update:" + plid)
                if not user:
                    return True
                data = self.body()
                if data is None:
                    self.json({"error": "datos invalidos"}, 400)
                    return True
                conn = self.db()
                try:
                    try:
                        conn.execute("BEGIN IMMEDIATE")
                    except sqlite3.OperationalError:
                        pass
                    row = conn.execute("SELECT * FROM price_lists WHERE id=?", (plid,)).fetchone()
                    if not row:
                        conn.rollback()
                        self.json({"error": "lista de precios no encontrada"}, 404)
                        return True
                    base = clean_str(data.get("base_updated_at"), 40)
                    if base and base != row["updated_at"]:
                        conn.rollback()
                        self.json({"error": "conflicto: la lista cambio en el servidor", "code": "conflict",
                                   "current": _cat_pricelist_public(row)}, 409)
                        return True
                    name = clean_str(data.get("name", row["name"]), 80)
                    if not name:
                        conn.rollback()
                        self.json({"error": "nombre requerido"}, 400)
                        return True
                    description = clean_str(data.get("description", row["description"]), 300)
                    okb, active = _org_bool(data, "active", row["active"])
                    okd, is_def = _org_bool(data, "is_default", row["is_default"])
                    if not okb or not okd:
                        conn.rollback()
                        self.json({"error": "active/is_default deben ser booleanos (true/false)"}, 400)
                        return True
                    if is_def and not active:
                        conn.rollback()
                        self.json({"error": "una lista predeterminada debe estar activa"}, 400)
                        return True
                    if row["is_default"] and not is_def:
                        conn.rollback()
                        self.json({"error": "debe existir una lista predeterminada; marca primero otra lista"}, 400)
                        return True
                    if row["is_default"] and not active:
                        conn.rollback()
                        self.json({"error": "una lista predeterminada no puede desactivarse; elige otra predeterminada primero"}, 400)
                        return True
                    if conn.execute("SELECT 1 FROM price_lists WHERE name=? COLLATE NOCASE AND id<>?", (name, plid)).fetchone():
                        conn.rollback()
                        self.json({"error": "ya existe una lista de precios con ese nombre"}, 409)
                        return True
                    if is_def:
                        conn.execute("UPDATE price_lists SET is_default=0 WHERE is_default=1 AND id<>?", (plid,))
                    conn.execute("UPDATE price_lists SET name=?, description=?, active=?, is_default=?, updated_at=? WHERE id=?",
                                 (name, description, active, is_def, _cat_now(), plid))
                    conn.commit()
                    out = conn.execute("SELECT * FROM price_lists WHERE id=?", (plid,)).fetchone()
                    if active != row["active"]:
                        self.audit("products.pricelist_activate" if active else "products.pricelist_deactivate", plid, {"name": name})
                    else:
                        self.audit("products.pricelist_update", plid, {"name": name, "is_default": bool(is_def)})
                    self.json({"price_list": _cat_pricelist_public(out)})
                finally:
                    conn.close()
                return True
            if method == "DELETE":
                user = self._catalog_admin("products:pricelist_delete:" + plid)
                if not user:
                    return True
                conn = self.db()
                try:
                    try:
                        conn.execute("BEGIN IMMEDIATE")
                    except sqlite3.OperationalError:
                        pass
                    row = conn.execute("SELECT * FROM price_lists WHERE id=?", (plid,)).fetchone()
                    if not row:
                        conn.rollback()
                        self.json({"error": "lista de precios no encontrada"}, 404)
                        return True
                    if row["is_default"]:
                        conn.rollback()
                        self.json({"error": "la lista predeterminada no se elimina; elige otra predeterminada primero"}, 409)
                        return True
                    if conn.execute("SELECT 1 FROM product_prices WHERE price_list_id=?", (plid,)).fetchone():
                        conn.rollback()
                        self.json({"error": "la lista tiene precios: no se elimina fisicamente (desactivala)"}, 409)
                        return True
                    conn.execute("DELETE FROM price_lists WHERE id=?", (plid,))
                    conn.commit()
                    self.audit("products.pricelist_delete", plid, {"name": row["name"]})
                    self.json({"ok": True})
                finally:
                    conn.close()
                return True
            return False

        # ---------------- precios -> /api/products/prices ----------------
        if path == "/api/products/prices":
            if method == "GET":
                user = self.require_auth()
                if not user:
                    return True
                conn = self.db()
                try:
                    vid_f = qp("variant_id")
                    pl_f = qp("price_list_id")
                    sql = ("SELECT pp.*, pl.name AS list_name, pl.is_default AS list_is_default, pl.active AS list_active "
                           "FROM product_prices pp JOIN price_lists pl ON pl.id=pp.price_list_id WHERE 1=1")
                    params = []
                    if vid_f:
                        sql += " AND pp.variant_id=?"
                        params.append(vid_f)
                    if pl_f:
                        sql += " AND pp.price_list_id=?"
                        params.append(pl_f)
                    sql += " ORDER BY pp.variant_id, pl.name COLLATE NOCASE, pp.valid_from, pp.id"
                    rows = conn.execute(sql, params).fetchall()
                    self.json({"prices": [_cat_price_public(r) for r in rows]})
                finally:
                    conn.close()
                return True
            if method == "POST":
                user = self._catalog_admin("products:price_set")
                if not user:
                    return True
                data = self.body()
                if data is None:
                    self.json({"error": "datos invalidos"}, 400)
                    return True
                variant_id = clean_str(data.get("variant_id"), 64)
                price_list_id = clean_str(data.get("price_list_id"), 64)
                cents = _cat_price_cents(data.get("price_cents"))
                if not variant_id or not price_list_id:
                    self.json({"error": "variant_id y price_list_id son requeridos"}, 400)
                    return True
                if cents is None:
                    self.json({"error": "price_cents debe ser un entero no negativo (sin decimales)"}, 400)
                    return True
                vf = _cat_date(data.get("valid_from", ""))
                vt = _cat_date(data.get("valid_to", ""))
                if vf is None or vt is None:
                    self.json({"error": "fechas de vigencia invalidas (AAAA-MM-DD)"}, 400)
                    return True
                if vf and vt and vf >= vt:
                    self.json({"error": "valid_to debe ser posterior a valid_from (intervalo semiabierto)"}, 400)
                    return True
                okb, active = _org_bool(data, "active", 1)
                if not okb:
                    self.json({"error": "active debe ser booleano (true/false)"}, 400)
                    return True
                conn = self.db()
                try:
                    try:
                        conn.execute("BEGIN IMMEDIATE")
                    except sqlite3.OperationalError:
                        pass
                    vrow = conn.execute("SELECT * FROM product_variants WHERE id=?", (variant_id,)).fetchone()
                    if not vrow:
                        conn.rollback()
                        self.json({"error": "variante no encontrada"}, 404)
                        return True
                    prow = conn.execute("SELECT * FROM products WHERE id=?", (vrow["product_id"],)).fetchone()
                    lrow = conn.execute("SELECT * FROM price_lists WHERE id=?", (price_list_id,)).fetchone()
                    if not lrow:
                        conn.rollback()
                        self.json({"error": "lista de precios no encontrada"}, 404)
                        return True
                    if active:
                        if not vrow["active"] or (prow and not prow["active"]):
                            conn.rollback()
                            self.json({"error": "no se asigna precio a una variante/producto inactivo"}, 400)
                            return True
                        if not lrow["active"]:
                            conn.rollback()
                            self.json({"error": "la lista de precios esta inactiva"}, 400)
                            return True
                    if _cat_price_overlap(conn, variant_id, price_list_id, vf, vt):
                        conn.rollback()
                        self.json({"error": "la vigencia se solapa con otro precio activo de la misma variante y lista"}, 409)
                        return True
                    ts = _cat_now()
                    pid = new_id("ppr_")
                    conn.execute("INSERT INTO product_prices (id,variant_id,price_list_id,price_cents,valid_from,valid_to,active,created_by,created_at,updated_at) "
                                 "VALUES (?,?,?,?,?,?,?,?,?,?)",
                                 (pid, variant_id, price_list_id, cents, vf, vt, active, user["id"], ts, ts))
                    conn.commit()
                    out = conn.execute("SELECT pp.*, pl.name AS list_name, pl.is_default AS list_is_default, pl.active AS list_active "
                                       "FROM product_prices pp JOIN price_lists pl ON pl.id=pp.price_list_id WHERE pp.id=?", (pid,)).fetchone()
                    self.audit("products.price_set", pid, {"variant_id": variant_id, "price_list_id": price_list_id,
                                                           "price_cents": cents, "valid_from": vf, "valid_to": vt})
                    self.json({"price": _cat_price_public(out)}, 201)
                finally:
                    conn.close()
                return True
            return False
        m = re.match(r"^/api/products/prices/([A-Za-z0-9_]+)$", path)
        if m:
            pid = m.group(1)
            if method == "PATCH":
                user = self._catalog_admin("products:price_update:" + pid)
                if not user:
                    return True
                data = self.body()
                if data is None:
                    self.json({"error": "datos invalidos"}, 400)
                    return True
                conn = self.db()
                try:
                    try:
                        conn.execute("BEGIN IMMEDIATE")
                    except sqlite3.OperationalError:
                        pass
                    row = conn.execute("SELECT * FROM product_prices WHERE id=?", (pid,)).fetchone()
                    if not row:
                        conn.rollback()
                        self.json({"error": "precio no encontrado"}, 404)
                        return True
                    base = clean_str(data.get("base_updated_at"), 40)
                    if base and base != row["updated_at"]:
                        conn.rollback()
                        self.json({"error": "conflicto: el precio cambio en el servidor", "code": "conflict",
                                   "current": _cat_price_public(row)}, 409)
                        return True
                    cents = row["price_cents"]
                    if "price_cents" in data:
                        cents = _cat_price_cents(data.get("price_cents"))
                        if cents is None:
                            conn.rollback()
                            self.json({"error": "price_cents debe ser un entero no negativo (sin decimales)"}, 400)
                            return True
                    vf = _cat_date(data.get("valid_from", row["valid_from"]))
                    vt = _cat_date(data.get("valid_to", row["valid_to"]))
                    if vf is None or vt is None:
                        conn.rollback()
                        self.json({"error": "fechas de vigencia invalidas (AAAA-MM-DD)"}, 400)
                        return True
                    if vf and vt and vf >= vt:
                        conn.rollback()
                        self.json({"error": "valid_to debe ser posterior a valid_from (intervalo semiabierto)"}, 400)
                        return True
                    okb, active = _org_bool(data, "active", row["active"])
                    if not okb:
                        conn.rollback()
                        self.json({"error": "active debe ser booleano (true/false)"}, 400)
                        return True
                    if active:
                        vrow = conn.execute("SELECT * FROM product_variants WHERE id=?", (row["variant_id"],)).fetchone()
                        prow = conn.execute("SELECT * FROM products WHERE id=?", (vrow["product_id"],)).fetchone() if vrow else None
                        lrow = conn.execute("SELECT * FROM price_lists WHERE id=?", (row["price_list_id"],)).fetchone()
                        if not vrow or not vrow["active"] or (prow and not prow["active"]):
                            conn.rollback()
                            self.json({"error": "no se activa precio de una variante/producto inactivo"}, 400)
                            return True
                        if not lrow or not lrow["active"]:
                            conn.rollback()
                            self.json({"error": "la lista de precios esta inactiva"}, 400)
                            return True
                        if _cat_price_overlap(conn, row["variant_id"], row["price_list_id"], vf, vt, exclude_id=pid):
                            conn.rollback()
                            self.json({"error": "la vigencia se solapa con otro precio activo de la misma variante y lista"}, 409)
                            return True
                    conn.execute("UPDATE product_prices SET price_cents=?, valid_from=?, valid_to=?, active=?, updated_at=? WHERE id=?",
                                 (cents, vf, vt, active, _cat_now(), pid))
                    conn.commit()
                    out = conn.execute("SELECT pp.*, pl.name AS list_name, pl.is_default AS list_is_default, pl.active AS list_active "
                                       "FROM product_prices pp JOIN price_lists pl ON pl.id=pp.price_list_id WHERE pp.id=?", (pid,)).fetchone()
                    self.audit("products.price_update", pid, {"price_cents": cents, "valid_from": vf, "valid_to": vt,
                                                              "active": bool(active)})
                    self.json({"price": _cat_price_public(out)})
                finally:
                    conn.close()
                return True
            if method == "DELETE":
                user = self._catalog_admin("products:price_delete:" + pid)
                if not user:
                    return True
                conn = self.db()
                try:
                    row = conn.execute("SELECT * FROM product_prices WHERE id=?", (pid,)).fetchone()
                    self.json({"error": "el precio es historial: no se elimina fisicamente (desactivalo)"}, 409 if row else 404)
                finally:
                    conn.close()
                return True
            return False

        # ---------------- variantes -> /api/products/{pid}/variants[/{vid}] ----------------
        m = re.match(r"^/api/products/([A-Za-z0-9_]+)/variants$", path)
        if m and method == "POST":
            pid = m.group(1)
            user = self._catalog_admin("products:variant_create:" + pid)
            if not user:
                return True
            data = self.body()
            if data is None:
                self.json({"error": "datos invalidos"}, 400)
                return True
            if "is_default" in data:
                self.json({"error": "is_default es interno: la variante predeterminada se crea con el producto"}, 400)
                return True
            attrs_json = _cat_attrs_canon(data.get("attributes"))
            if attrs_json is None or attrs_json == "{}":
                self.json({"error": "attributes debe ser un objeto JSON {atributo: valor} no vacio"}, 400)
                return True
            try:
                attrs = json.loads(attrs_json)
            except Exception:
                attrs = {}
            name = clean_str(data.get("name"), 160) or " / ".join("%s: %s" % (k, attrs[k]) for k in sorted(attrs))
            sku = clean_str(data.get("sku"), 60)
            barcode = clean_str(data.get("barcode"), 60)
            okb, active = _org_bool(data, "active", 1)
            if not okb:
                self.json({"error": "active debe ser booleano (true/false)"}, 400)
                return True
            conn = self.db()
            try:
                try:
                    conn.execute("BEGIN IMMEDIATE")
                except sqlite3.OperationalError:
                    pass
                prow = conn.execute("SELECT * FROM products WHERE id=?", (pid,)).fetchone()
                if not prow:
                    conn.rollback()
                    self.json({"error": "producto no encontrado"}, 404)
                    return True
                if not prow["active"]:
                    conn.rollback()
                    self.json({"error": "el producto esta inactivo: no acepta variantes nuevas"}, 400)
                    return True
                if sku and conn.execute("SELECT 1 FROM product_variants WHERE sku=? COLLATE NOCASE", (sku,)).fetchone():
                    conn.rollback()
                    self.json({"error": "ya existe una variante con ese SKU"}, 409)
                    return True
                if barcode and conn.execute("SELECT 1 FROM product_variants WHERE barcode=? COLLATE NOCASE", (barcode,)).fetchone():
                    conn.rollback()
                    self.json({"error": "ya existe una variante con ese codigo de barras"}, 409)
                    return True
                if conn.execute("SELECT 1 FROM product_variants WHERE product_id=? AND attributes_json=?",
                                (pid, attrs_json)).fetchone():
                    conn.rollback()
                    self.json({"error": "ya existe una variante con esos atributos en el producto"}, 409)
                    return True
                ts = _cat_now()
                vid = new_id("pvr_")
                conn.execute("INSERT INTO product_variants (id,product_id,name,sku,barcode,attributes_json,is_default,active,created_at,updated_at) "
                             "VALUES (?,?,?,?,?,?,0,?,?,?)",
                             (vid, pid, name, sku, barcode, attrs_json, active, ts, ts))
                conn.commit()
                self.audit("products.variant_create", vid, {"product_id": pid, "name": name, "sku": sku})
                self.json({"variant": _cat_variant_detail(conn, vid)}, 201)
            finally:
                conn.close()
            return True
        m = re.match(r"^/api/products/([A-Za-z0-9_]+)/variants/([A-Za-z0-9_]+)$", path)
        if m:
            pid, vid = m.group(1), m.group(2)
            if method == "PATCH":
                user = self._catalog_admin("products:variant_update:" + vid)
                if not user:
                    return True
                data = self.body()
                if data is None:
                    self.json({"error": "datos invalidos"}, 400)
                    return True
                conn = self.db()
                try:
                    try:
                        conn.execute("BEGIN IMMEDIATE")
                    except sqlite3.OperationalError:
                        pass
                    row = conn.execute("SELECT * FROM product_variants WHERE id=? AND product_id=?", (vid, pid)).fetchone()
                    if not row:
                        conn.rollback()
                        self.json({"error": "variante no encontrada"}, 404)
                        return True
                    base = clean_str(data.get("base_updated_at"), 40)
                    if base and base != row["updated_at"]:
                        conn.rollback()
                        self.json({"error": "conflicto: la variante cambio en el servidor", "code": "conflict",
                                   "current": _cat_variant_public(row)}, 409)
                        return True
                    if "product_id" in data and clean_str(data.get("product_id"), 64) not in ("", pid):
                        conn.rollback()
                        self.json({"error": "una variante no puede moverse a otro producto"}, 400)
                        return True
                    if "is_default" in data:
                        okd, is_def_in = _org_bool(data, "is_default", row["is_default"])
                        if not okd or is_def_in != row["is_default"]:
                            conn.rollback()
                            self.json({"error": "is_default es interno y no se modifica por la API"}, 400)
                            return True
                    name = clean_str(data.get("name", row["name"]), 160) or row["name"]
                    if not name:
                        conn.rollback()
                        self.json({"error": "nombre requerido"}, 400)
                        return True
                    sku = clean_str(data.get("sku", row["sku"]), 60)
                    barcode = clean_str(data.get("barcode", row["barcode"]), 60)
                    attrs_json = row["attributes_json"]
                    if "attributes" in data:
                        new_attrs = _cat_attrs_canon(data.get("attributes"))
                        if new_attrs is None:
                            conn.rollback()
                            self.json({"error": "attributes invalido"}, 400)
                            return True
                        if row["is_default"] and new_attrs != "{}":
                            conn.rollback()
                            self.json({"error": "la variante predeterminada no lleva atributos"}, 400)
                            return True
                        if not row["is_default"] and new_attrs == "{}":
                            conn.rollback()
                            self.json({"error": "attributes debe ser un objeto JSON {atributo: valor} no vacio"}, 400)
                            return True
                        attrs_json = new_attrs
                    okb, active = _org_bool(data, "active", row["active"])
                    if not okb:
                        conn.rollback()
                        self.json({"error": "active debe ser booleano (true/false)"}, 400)
                        return True
                    if not active and row["is_default"]:
                        conn.rollback()
                        self.json({"error": "la variante predeterminada no puede desactivarse (desactiva el producto)"}, 400)
                        return True
                    if active and not row["active"]:
                        prow = conn.execute("SELECT * FROM products WHERE id=?", (pid,)).fetchone()
                        if not prow or not prow["active"]:
                            conn.rollback()
                            self.json({"error": "no se reactiva una variante de un producto inactivo"}, 400)
                            return True
                    if sku and conn.execute("SELECT 1 FROM product_variants WHERE sku=? COLLATE NOCASE AND id<>?", (sku, vid)).fetchone():
                        conn.rollback()
                        self.json({"error": "ya existe una variante con ese SKU"}, 409)
                        return True
                    if barcode and conn.execute("SELECT 1 FROM product_variants WHERE barcode=? COLLATE NOCASE AND id<>?", (barcode, vid)).fetchone():
                        conn.rollback()
                        self.json({"error": "ya existe una variante con ese codigo de barras"}, 409)
                        return True
                    if attrs_json != row["attributes_json"] and conn.execute(
                            "SELECT 1 FROM product_variants WHERE product_id=? AND attributes_json=? AND id<>?",
                            (pid, attrs_json, vid)).fetchone():
                        conn.rollback()
                        self.json({"error": "ya existe una variante con esos atributos en el producto"}, 409)
                        return True
                    conn.execute("UPDATE product_variants SET name=?, sku=?, barcode=?, attributes_json=?, active=?, updated_at=? WHERE id=?",
                                 (name, sku, barcode, attrs_json, active, _cat_now(), vid))
                    conn.commit()
                    self.audit("products.variant_update", vid,
                               {"product_id": pid, "name": name, "sku": sku, "active": bool(active)})
                    self.json({"variant": _cat_variant_detail(conn, vid)})
                finally:
                    conn.close()
                return True
            if method == "DELETE":
                user = self._catalog_admin("products:variant_delete:" + vid)
                if not user:
                    return True
                conn = self.db()
                try:
                    row = conn.execute("SELECT * FROM product_variants WHERE id=? AND product_id=?", (vid, pid)).fetchone()
                    self.json({"error": "la variante se conserva por historial: no se elimina fisicamente (desactivala)"},
                              409 if row else 404)
                finally:
                    conn.close()
                return True
            return False

        # ---------------- contenido de imagen -> /api/products/images/{iid}/content ----------------
        m = re.match(r"^/api/products/images/([A-Za-z0-9_]+)/content$", path)
        if m:
            if method != "GET":
                return False
            user = self.require_auth()
            if not user:
                return True
            conn = self.db()
            try:
                row = conn.execute("SELECT id, filename, mime FROM product_images WHERE id=?",
                                   (m.group(1),)).fetchone()
            finally:
                conn.close()
            fpath = _cat_image_path(user.get("company_id") or "", row["filename"]) if row else None
            if not row or not fpath or not os.path.isfile(fpath):
                self.json({"error": "imagen no encontrada"}, 404)
                return True
            self.serve_photo(fpath, row["mime"])
            return True

        # ---------------- imagenes de producto -> /api/products/{pid}/images[/{iid}] ----------------
        m = re.match(r"^/api/products/([A-Za-z0-9_]+)/images$", path)
        if m:
            pid = m.group(1)
            if method == "GET":
                user = self.require_auth()
                if not user:
                    return True
                conn = self.db()
                try:
                    if not conn.execute("SELECT 1 FROM products WHERE id=?", (pid,)).fetchone():
                        self.json({"error": "producto no encontrado"}, 404)
                        return True
                    imgs, primary = _cat_product_images(conn, pid)
                    self.json({"images": imgs, "primary_image": primary})
                finally:
                    conn.close()
                return True
            if method == "POST":
                user = self._catalog_admin("products:image_upload:" + pid)
                if not user:
                    return True
                data = self.body(PRODUCT_IMAGE_BODY_MAX)
                if data is None:
                    self.json({"error": "datos invalidos o imagen demasiado grande (max. 4 MB)"}, 400)
                    return True
                raw, ext, err = _cat_decode_image(data.get("data"))
                if err:
                    self.json({"error": err}, 400)
                    return True
                if "is_primary" in data and type(data.get("is_primary")) is not bool:
                    self.json({"error": "is_primary debe ser booleano (true/false)"}, 400)
                    return True
                want_primary = bool(data.get("is_primary")) if "is_primary" in data else False
                original_name = _cat_image_name(data.get("filename") or data.get("original_name"), ext)
                mime = PRODUCT_IMAGE_MIMES[ext]
                conn = self.db()
                saved_path = None
                try:
                    try:
                        conn.execute("BEGIN IMMEDIATE")
                    except sqlite3.OperationalError:
                        pass
                    if not conn.execute("SELECT 1 FROM products WHERE id=?", (pid,)).fetchone():
                        conn.rollback()
                        self.json({"error": "producto no encontrado"}, 404)
                        return True
                    cnt = conn.execute("SELECT COUNT(*) FROM product_images WHERE product_id=?", (pid,)).fetchone()[0]
                    if cnt >= PRODUCT_IMAGE_MAX_COUNT:
                        conn.rollback()
                        self.json({"error": "limite de imagenes alcanzado (maximo %d)" % PRODUCT_IMAGE_MAX_COUNT}, 409)
                        return True
                    ts = _cat_now()
                    iid = new_id("pimg_")
                    fpath = _cat_image_path(user.get("company_id") or "", iid + ext)
                    if not fpath:
                        conn.rollback()
                        self.json({"error": "empresa invalida para guardar imagenes"}, 400)
                        return True
                    try:
                        _cat_save_image_file(fpath, raw)
                        saved_path = fpath
                    except Exception:
                        conn.rollback()
                        self.json({"error": "no se pudo guardar la imagen"}, 500)
                        return True
                    try:
                        is_primary = 1 if (cnt == 0 or want_primary) else 0
                        if is_primary:
                            conn.execute("UPDATE product_images SET is_primary=0, updated_at=? "
                                         "WHERE product_id=? AND is_primary=1", (ts, pid))
                        sort_order = conn.execute(
                            "SELECT COALESCE(MAX(sort_order), -1) + 1 FROM product_images WHERE product_id=?",
                            (pid,)).fetchone()[0]
                        conn.execute(
                            "INSERT INTO product_images (id,product_id,filename,mime,size_bytes,original_name,"
                            "sort_order,is_primary,created_by,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                            (iid, pid, iid + ext, mime, len(raw), original_name, sort_order, is_primary,
                             user["id"], ts, ts))
                        conn.execute("UPDATE products SET updated_at=? WHERE id=?", (ts, pid))
                        try:
                            _cat_cleanup_orphan_images(conn, user.get("company_id") or "")
                        except Exception:
                            pass
                        conn.commit()
                    except Exception:
                        conn.rollback()
                        if saved_path:
                            try:
                                os.unlink(saved_path)
                            except OSError:
                                pass
                        raise
                    row = conn.execute("SELECT * FROM product_images WHERE id=?", (iid,)).fetchone()
                    self.audit("products.image_upload", iid,
                               {"product_id": pid, "is_primary": bool(is_primary), "mime": mime,
                                "size_bytes": len(raw)})
                    self.json({"image": _cat_image_public(row),
                               "product": _cat_product_detail(conn, pid)}, 201)
                finally:
                    conn.close()
                return True
            return False

        m = re.match(r"^/api/products/([A-Za-z0-9_]+)/images/([A-Za-z0-9_]+)$", path)
        if m:
            pid, iid = m.group(1), m.group(2)
            if method == "PATCH":
                user = self._catalog_admin("products:image_primary:" + iid)
                if not user:
                    return True
                data = self.body()
                if data is None:
                    self.json({"error": "datos invalidos"}, 400)
                    return True
                if type(data.get("is_primary")) is not bool:
                    self.json({"error": "is_primary debe ser booleano (true/false)"}, 400)
                    return True
                if data["is_primary"] is not True:
                    self.json({"error": "debe existir una imagen principal: marca otra imagen como principal"}, 400)
                    return True
                conn = self.db()
                try:
                    try:
                        conn.execute("BEGIN IMMEDIATE")
                    except sqlite3.OperationalError:
                        pass
                    row = conn.execute("SELECT * FROM product_images WHERE id=? AND product_id=?",
                                       (iid, pid)).fetchone()
                    if not row:
                        conn.rollback()
                        self.json({"error": "imagen no encontrada"}, 404)
                        return True
                    if row["is_primary"]:
                        conn.rollback()
                        self.json({"image": _cat_image_public(row),
                                   "product": _cat_product_detail(conn, pid)})
                        return True
                    ts = _cat_now()
                    conn.execute("UPDATE product_images SET is_primary=0, updated_at=? "
                                 "WHERE product_id=? AND is_primary=1", (ts, pid))
                    conn.execute("UPDATE product_images SET is_primary=1, updated_at=? WHERE id=?", (ts, iid))
                    conn.execute("UPDATE products SET updated_at=? WHERE id=?", (ts, pid))
                    conn.commit()
                    row2 = conn.execute("SELECT * FROM product_images WHERE id=?", (iid,)).fetchone()
                    self.audit("products.image_primary", iid, {"product_id": pid})
                    self.json({"image": _cat_image_public(row2),
                               "product": _cat_product_detail(conn, pid)})
                finally:
                    conn.close()
                return True
            if method == "DELETE":
                user = self._catalog_admin("products:image_delete:" + iid)
                if not user:
                    return True
                conn = self.db()
                try:
                    res, err = _cat_delete_image(conn, user.get("company_id") or "", pid, iid)
                    if err:
                        self.json({"error": err["error"]}, err["status"])
                        return True
                    self.audit("products.image_delete", iid,
                               {"product_id": pid, "was_primary": res["was_primary"],
                                "promoted": res["promoted"]})
                    self.json({"ok": True, "product": _cat_product_detail(conn, pid)})
                finally:
                    conn.close()
                return True
            return False

        # ---------------- productos -> /api/products y /api/products/{id} ----------------
        if path == "/api/products":
            if method == "GET":
                user = self.require_auth()
                if not user:
                    return True
                try:
                    limit = int(qp("limit", "100"))
                    offset = int(qp("offset", "0"))
                except ValueError:
                    self.json({"error": "limit/offset invalidos"}, 400)
                    return True
                if not (1 <= limit <= 200) or offset < 0:
                    self.json({"error": "limit debe estar entre 1 y 200 y offset >= 0"}, 400)
                    return True
                term = qp("q")
                ptype = qp("type").lower()
                if ptype and ptype not in ("product", "service"):
                    self.json({"error": "type invalido (product/service)"}, 400)
                    return True
                cat_f = qp("category_id")
                act_raw = qp("active").lower()
                if act_raw in ("", "todos", "all"):
                    act_f = None
                elif act_raw in ("1", "true"):
                    act_f = 1
                elif act_raw in ("0", "false"):
                    act_f = 0
                else:
                    self.json({"error": "active invalido (true/false)"}, 400)
                    return True
                conn = self.db()
                try:
                    where = []
                    params = []
                    if ptype:
                        where.append("p.type=?")
                        params.append(ptype)
                    if cat_f:
                        if not conn.execute("SELECT 1 FROM product_categories WHERE id=?", (cat_f,)).fetchone():
                            self.json({"error": "categoria no encontrada"}, 404)
                            return True
                        ids = _cat_category_descendants(conn, cat_f)
                        where.append("p.category_id IN (%s)" % ",".join("?" * len(ids)))
                        params.extend(ids)
                    if act_f is not None:
                        where.append("p.active=?")
                        params.append(act_f)
                    if term:
                        like = "%" + term + "%"
                        where.append("(p.name LIKE ? COLLATE NOCASE OR p.code LIKE ? COLLATE NOCASE OR EXISTS ("
                                     "SELECT 1 FROM product_variants v WHERE v.product_id=p.id AND "
                                     "(v.sku LIKE ? COLLATE NOCASE OR v.barcode LIKE ? COLLATE NOCASE OR v.name LIKE ? COLLATE NOCASE)))")
                        params.extend([like, like, like, like, like])
                    wsql = (" WHERE " + " AND ".join(where)) if where else ""
                    total = conn.execute("SELECT COUNT(*) FROM products p" + wsql, params).fetchone()[0]
                    rows = conn.execute("SELECT p.* FROM products p" + wsql +
                                        " ORDER BY p.active DESC, p.name COLLATE NOCASE, p.id LIMIT ? OFFSET ?",
                                        params + [limit, offset]).fetchall()
                    cats = {r["id"]: r for r in conn.execute("SELECT * FROM product_categories").fetchall()}
                    units = {r["id"]: r for r in conn.execute("SELECT * FROM units_of_measure").fetchall()}
                    out = []
                    for r in rows:
                        d = _cat_product_public(r)
                        c = cats.get(d["category_id"])
                        u = units.get(d["unit_id"])
                        d["category_name"] = c["name"] if c else ""
                        d["unit_name"] = u["name"] if u else ""
                        d["unit_code"] = u["code"] if u else ""
                        d["variants_count"] = conn.execute("SELECT COUNT(*) FROM product_variants WHERE product_id=?", (r["id"],)).fetchone()[0]
                        dv = conn.execute("SELECT id,name,sku,barcode,is_default FROM product_variants WHERE product_id=? "
                                          "ORDER BY is_default DESC, name COLLATE NOCASE, id LIMIT 1", (r["id"],)).fetchone()
                        d["default_variant"] = ({"id": dv["id"], "name": dv["name"], "sku": dv["sku"],
                                                 "barcode": dv["barcode"], "is_default": bool(dv["is_default"])} if dv else None)
                        d["images_count"] = conn.execute("SELECT COUNT(*) FROM product_images WHERE product_id=?", (r["id"],)).fetchone()[0]
                        _pimg = conn.execute("SELECT * FROM product_images WHERE product_id=? "
                                             "ORDER BY is_primary DESC, sort_order ASC, created_at ASC, id ASC LIMIT 1",
                                             (r["id"],)).fetchone()
                        d["primary_image"] = _cat_image_public(_pimg) if _pimg else None
                        out.append(d)
                    self.json({"products": out, "pagination": {"total": total, "limit": limit, "offset": offset,
                                                              "has_more": offset + len(out) < total}})
                finally:
                    conn.close()
                return True
            if method == "POST":
                user = self._catalog_admin("products:product_create")
                if not user:
                    return True
                data = self.body()
                if data is None:
                    self.json({"error": "datos invalidos"}, 400)
                    return True
                name = clean_str(data.get("name"), 160)
                if not name:
                    self.json({"error": "nombre requerido"}, 400)
                    return True
                description = clean_str(data.get("description"), 600)
                code = clean_str(data.get("code"), 60)
                ptype = clean_str(data.get("type") or "product", 20).lower()
                if ptype not in ("product", "service"):
                    self.json({"error": "type invalido (product/service)"}, 400)
                    return True
                category_id = clean_str(data.get("category_id"), 64) or None
                unit_id = clean_str(data.get("unit_id"), 64)
                if not unit_id:
                    self.json({"error": "unit_id (unidad de medida base) requerido"}, 400)
                    return True
                okb, active = _org_bool(data, "active", 1)
                if not okb:
                    self.json({"error": "active debe ser booleano (true/false)"}, 400)
                    return True
                conn = self.db()
                try:
                    try:
                        conn.execute("BEGIN IMMEDIATE")
                    except sqlite3.OperationalError:
                        pass
                    if category_id:
                        crow = conn.execute("SELECT * FROM product_categories WHERE id=?", (category_id,)).fetchone()
                        if not crow:
                            conn.rollback()
                            self.json({"error": "categoria no encontrada"}, 404)
                            return True
                        if not crow["active"]:
                            conn.rollback()
                            self.json({"error": "la categoria esta inactiva"}, 400)
                            return True
                    urow = conn.execute("SELECT * FROM units_of_measure WHERE id=?", (unit_id,)).fetchone()
                    if not urow:
                        conn.rollback()
                        self.json({"error": "unidad de medida no encontrada"}, 404)
                        return True
                    if not urow["active"]:
                        conn.rollback()
                        self.json({"error": "la unidad de medida esta inactiva"}, 400)
                        return True
                    if code and conn.execute("SELECT 1 FROM products WHERE code=? COLLATE NOCASE", (code,)).fetchone():
                        conn.rollback()
                        self.json({"error": "ya existe un producto con ese codigo"}, 409)
                        return True
                    ts = _cat_now()
                    pid = new_id("prd_")
                    conn.execute("INSERT INTO products (id,name,description,code,type,category_id,unit_id,active,created_by,created_at,updated_at) "
                                 "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                                 (pid, name, description, code, ptype, category_id, unit_id, active, user["id"], ts, ts))
                    conn.execute("INSERT INTO product_variants (id,product_id,name,sku,barcode,attributes_json,is_default,active,created_at,updated_at) "
                                 "VALUES (?,?,?,?,?,?,1,1,?,?)",
                                 (new_id("pvr_"), pid, "Predeterminada", "", "", "{}", ts, ts))
                    conn.commit()
                    self.audit("products.product_create", pid, {"name": name, "type": ptype, "code": code})
                    self.json({"product": _cat_product_detail(conn, pid)}, 201)
                finally:
                    conn.close()
                return True
            return False
        m = re.match(r"^/api/products/([A-Za-z0-9_]+)$", path)
        if m:
            pid = m.group(1)
            if method == "GET":
                user = self.require_auth()
                if not user:
                    return True
                conn = self.db()
                try:
                    d = _cat_product_detail(conn, pid)
                    if d is None:
                        self.json({"error": "producto no encontrado"}, 404)
                        return True
                    self.json({"product": d})
                finally:
                    conn.close()
                return True
            if method == "PATCH":
                user = self._catalog_admin("products:product_update:" + pid)
                if not user:
                    return True
                data = self.body()
                if data is None:
                    self.json({"error": "datos invalidos"}, 400)
                    return True
                conn = self.db()
                try:
                    try:
                        conn.execute("BEGIN IMMEDIATE")
                    except sqlite3.OperationalError:
                        pass
                    row = conn.execute("SELECT * FROM products WHERE id=?", (pid,)).fetchone()
                    if not row:
                        conn.rollback()
                        self.json({"error": "producto no encontrado"}, 404)
                        return True
                    base = clean_str(data.get("base_updated_at"), 40)
                    if base and base != row["updated_at"]:
                        conn.rollback()
                        self.json({"error": "conflicto: el producto cambio en el servidor", "code": "conflict",
                                   "current": _cat_product_public(row)}, 409)
                        return True
                    name = clean_str(data.get("name", row["name"]), 160)
                    if not name:
                        conn.rollback()
                        self.json({"error": "nombre requerido"}, 400)
                        return True
                    description = clean_str(data.get("description", row["description"]), 600)
                    code = clean_str(data.get("code", row["code"]), 60)
                    ptype = clean_str(data.get("type", row["type"]), 20).lower()
                    if ptype not in ("product", "service"):
                        conn.rollback()
                        self.json({"error": "type invalido (product/service)"}, 400)
                        return True
                    category_id = row["category_id"] or None
                    if "category_id" in data:
                        category_id = clean_str(data.get("category_id"), 64) or None
                        if category_id:
                            crow = conn.execute("SELECT * FROM product_categories WHERE id=?", (category_id,)).fetchone()
                            if not crow:
                                conn.rollback()
                                self.json({"error": "categoria no encontrada"}, 404)
                                return True
                            if category_id != (row["category_id"] or None) and not crow["active"]:
                                conn.rollback()
                                self.json({"error": "la categoria esta inactiva"}, 400)
                                return True
                    unit_id = clean_str(data.get("unit_id", row["unit_id"]), 64)
                    if not unit_id:
                        conn.rollback()
                        self.json({"error": "unit_id (unidad de medida base) requerido"}, 400)
                        return True
                    if unit_id != row["unit_id"]:
                        urow = conn.execute("SELECT * FROM units_of_measure WHERE id=?", (unit_id,)).fetchone()
                        if not urow:
                            conn.rollback()
                            self.json({"error": "unidad de medida no encontrada"}, 404)
                            return True
                        if not urow["active"]:
                            conn.rollback()
                            self.json({"error": "la unidad de medida esta inactiva"}, 400)
                            return True
                    okb, active = _org_bool(data, "active", row["active"])
                    if not okb:
                        conn.rollback()
                        self.json({"error": "active debe ser booleano (true/false)"}, 400)
                        return True
                    if code and conn.execute("SELECT 1 FROM products WHERE code=? COLLATE NOCASE AND id<>?", (code, pid)).fetchone():
                        conn.rollback()
                        self.json({"error": "ya existe un producto con ese codigo"}, 409)
                        return True
                    conn.execute("UPDATE products SET name=?, description=?, code=?, type=?, category_id=?, unit_id=?, active=?, updated_at=? WHERE id=?",
                                 (name, description, code, ptype, category_id, unit_id, active, _cat_now(), pid))
                    conn.commit()
                    if active != row["active"]:
                        self.audit("products.product_activate" if active else "products.product_deactivate", pid, {"name": name})
                    else:
                        self.audit("products.product_update", pid, {"name": name, "type": ptype, "code": code})
                    self.json({"product": _cat_product_detail(conn, pid)})
                finally:
                    conn.close()
                return True
            if method == "DELETE":
                user = self._catalog_admin("products:product_delete:" + pid)
                if not user:
                    return True
                conn = self.db()
                try:
                    row = conn.execute("SELECT * FROM products WHERE id=?", (pid,)).fetchone()
                    self.json({"error": "el producto se conserva por historial: no se elimina fisicamente (desactivalo)"},
                              409 if row else 404)
                finally:
                    conn.close()
                return True
            return False
        return False


    def _inventory_route(self, method, path, q):
        """Rutas del dominio central de Inventario (/api/inventory/*).

        Fuente de verdad: stock_movements (inmutable). Saldos = proyeccion
        transaccional via _inv_apply_movement. Acceso operativo por almacen:
        admin/super todo; member solo almacenes asignados y activos (Etapa 2).
        Los listados filtran por los almacenes visibles; un ID ajeno/inaccesible
        no se opera."""
        def qp(name, default=""):
            return clean_str((q.get(name) or [default])[0], 120)

        def fail(e):
            payload = {"error": e.message}
            if e.code:
                payload["code"] = e.code
            if getattr(e, "details", None):
                payload["details"] = e.details
            self.json(payload, e.status)

        def page_args():
            try:
                limit = int(qp("limit", "100"))
                offset = int(qp("offset", "0"))
            except ValueError:
                raise _InvError(400, "limit/offset invalidos")
            if not (1 <= limit <= 200) or offset < 0:
                raise _InvError(400, "limit debe estar entre 1 y 200 y offset >= 0")
            return limit, offset

        def tx(fn):
            conn = self.db()
            try:
                _inv_begin(conn)
                try:
                    out = fn(conn)
                except Exception:
                    conn.rollback()
                    raise
                conn.commit()
                return out
            finally:
                conn.close()

        def real_body(required=True):
            data = self.body()
            if data is None:
                if required:
                    raise _InvError(400, "datos invalidos")
                return {}
            return data

        def accessible_ids(conn, user):
            return [r["id"] for r in _inv_warehouses_for(conn, user)]

        def marks(ids):
            return ",".join("?" * len(ids))

        try:
            # ---------------- almacenes accesibles ----------------
            if path == "/api/inventory/warehouses" and method == "GET":
                user = self.require_auth()
                if not user:
                    return True
                conn = self.db()
                try:
                    rows = _inv_warehouses_for(conn, user)
                    self.json({"warehouses": [_inv_warehouse_public(r) for r in rows]})
                finally:
                    conn.close()
                return True

            # ---------------- ubicaciones y configuracion del tenant ----------------
            if path == "/api/inventory/locations" and method == "GET":
                user = self.require_auth()
                if not user:
                    return True
                wh_f = qp("warehouse_id")
                conn = self.db()
                try:
                    if wh_f:
                        _inv_warehouse_or_error(conn, user, wh_f)
                    rows = _inv_locations_for(conn, user, wh_f)
                    self.json({"locations": rows})
                finally:
                    conn.close()
                return True
            if path == "/api/inventory/settings":
                if method == "GET":
                    user = self.require_auth()
                    if not user:
                        return True
                    conn = self.db()
                    try:
                        self.json({"allow_negative_inventory": _inv_allow_negative(conn)})
                    finally:
                        conn.close()
                    return True
                if method == "PATCH":
                    user = self.require_admin()
                    if not user:
                        return True
                    data = real_body()
                    if type(data.get("allow_negative_inventory")) is not bool:
                        raise _InvError(400, "allow_negative_inventory debe ser booleano (true/false)")
                    val = bool(data["allow_negative_inventory"])
                    conn = self.db()
                    try:
                        conn.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)",
                                     ("allow_negative_inventory", "1" if val else "0"))
                        conn.commit()
                    finally:
                        conn.close()
                    self.audit("inventory.settings_update", "allow_negative_inventory",
                               {"allow_negative_inventory": val})
                    self.json({"allow_negative_inventory": val})
                    return True
                return False

            # ---------------- variantes inventariables (lookup UI) ----------------
            if path == "/api/inventory/variants" and method == "GET":
                user = self.require_auth()
                if not user:
                    return True
                term = qp("q")
                conn = self.db()
                try:
                    where = ["p.type='product'", "p.active=1", "v.active=1"]
                    params = []
                    if term:
                        like = "%" + term + "%"
                        where.append("(p.name LIKE ? COLLATE NOCASE OR p.code LIKE ? COLLATE NOCASE "
                                     "OR v.name LIKE ? COLLATE NOCASE OR v.sku LIKE ? COLLATE NOCASE "
                                     "OR v.barcode LIKE ? COLLATE NOCASE)")
                        params.extend([like] * 5)
                    rows = conn.execute(
                        "SELECT v.*, p.name AS product_name, p.code AS product_code, p.unit_id, "
                        "u.code AS unit_code, u.name AS unit_name FROM product_variants v "
                        "JOIN products p ON p.id=v.product_id "
                        "JOIN units_of_measure u ON u.id=p.unit_id WHERE " + " AND ".join(where) +
                        " ORDER BY p.name COLLATE NOCASE, v.name COLLATE NOCASE, v.id LIMIT 500",
                        params).fetchall()
                    out = [{"id": r["id"], "product_id": r["product_id"], "product_name": r["product_name"],
                            "product_code": r["product_code"] or "", "variant_name": r["name"],
                            "sku": r["sku"], "barcode": r["barcode"], "is_default": bool(r["is_default"]),
                            "unit_id": r["unit_id"], "unit_code": r["unit_code"], "unit_name": r["unit_name"]}
                           for r in rows]
                    self.json({"variants": out})
                finally:
                    conn.close()
                return True

            # ---------------- verificacion / reconstruccion de saldos ----------------
            if path == "/api/inventory/balances/verify" and method == "GET":
                user = self.require_admin()
                if not user:
                    return True
                conn = self.db()
                try:
                    self.json(_inv_rebuild_data(conn, apply=False))
                finally:
                    conn.close()
                return True
            if path == "/api/inventory/balances/rebuild" and method == "POST":
                user = self.require_admin()
                if not user:
                    return True
                res = tx(lambda conn: _inv_rebuild_data(conn, apply=True))
                self.audit("inventory.balances_rebuild", "",
                           {"discrepancies": len(res["discrepancies"]),
                            "movements_count": res["movements_count"],
                            "balances_count": res["balances_count"]})
                self.json(res)
                return True

            # ---------------- saldos / existencias ----------------
            if path == "/api/inventory/balances" and method == "GET":
                user = self.require_auth()
                if not user:
                    return True
                limit, offset = page_args()
                branch_f = qp("branch_id")
                wh_f = qp("warehouse_id")
                loc_f = qp("location_id")
                var_f = qp("variant_id")
                prod_f = qp("product_id")
                term = qp("q")
                agg = qp("aggregate").lower() in ("1", "true", "warehouse") or qp("group_by").lower() == "warehouse"
                conn = self.db()
                try:
                    if branch_f and not _org_branch_row(conn, branch_f):
                        raise _InvError(404, "sucursal no encontrada")
                    if wh_f:
                        whrow = _inv_warehouse_or_error(conn, user, wh_f)
                        if branch_f and whrow["branch_id"] != branch_f:
                            raise _InvError(400, "el almacen no pertenece a la sucursal indicada")
                    if loc_f:
                        lrow = _org_location_row(conn, loc_f)
                        if not lrow:
                            raise _InvError(404, "ubicacion no encontrada")
                        if wh_f and lrow["warehouse_id"] != wh_f:
                            raise _InvError(400, "la ubicacion no pertenece al almacen indicado")
                        wh_f = lrow["warehouse_id"]
                        whrow = _inv_warehouse_or_error(conn, user, wh_f)
                        if branch_f and whrow["branch_id"] != branch_f:
                            raise _InvError(400, "la ubicacion no pertenece a la sucursal indicada")
                    allowed = accessible_ids(conn, user)
                    if wh_f:
                        allowed = [x for x in allowed if x == wh_f]
                    if branch_f:
                        brows = conn.execute("SELECT id FROM warehouses WHERE branch_id=?", (branch_f,)).fetchall()
                        bwh = {b["id"] for b in brows}
                        allowed = [x for x in allowed if x in bwh]
                    if not allowed:
                        self.json({"balances": [], "aggregate": agg,
                                   "pagination": {"total": 0, "limit": limit,
                                                  "offset": offset, "has_more": False}})
                        return True
                    where = ["sb.warehouse_id IN (%s)" % marks(allowed)]
                    params = list(allowed)
                    if branch_f:
                        where.append("w.branch_id=?")
                        params.append(branch_f)
                    if loc_f:
                        where.append("sb.location_id=?")
                        params.append(loc_f)
                    if var_f:
                        where.append("sb.variant_id=?")
                        params.append(var_f)
                    if prod_f:
                        where.append("p.id=?")
                        params.append(prod_f)
                    if term:
                        like = "%" + term + "%"
                        where.append("(p.name LIKE ? COLLATE NOCASE OR p.code LIKE ? COLLATE NOCASE "
                                     "OR v.name LIKE ? COLLATE NOCASE OR v.sku LIKE ? COLLATE NOCASE "
                                     "OR v.barcode LIKE ? COLLATE NOCASE OR w.name LIKE ? COLLATE NOCASE "
                                     "OR l.name LIKE ? COLLATE NOCASE)")
                        params.extend([like] * 7)
                    wsql = " WHERE " + " AND ".join(where)
                    base_from = (" FROM stock_balances sb JOIN product_variants v ON v.id=sb.variant_id "
                                 "JOIN products p ON p.id=v.product_id JOIN warehouses w ON w.id=sb.warehouse_id "
                                 "JOIN branches b ON b.id=w.branch_id JOIN units_of_measure u ON u.id=p.unit_id "
                                 "LEFT JOIN warehouse_locations l ON l.id=sb.location_id ")
                    if agg:
                        rows_all = conn.execute(
                            _inv_balance_select() + wsql +
                            " ORDER BY p.name COLLATE NOCASE, v.name COLLATE NOCASE, "
                            "w.name COLLATE NOCASE, sb.variant_id, sb.warehouse_id, sb.location_id",
                            params).fetchall()
                        groups = {}
                        order = []
                        for r in rows_all:
                            key = (r["variant_id"], r["warehouse_id"])
                            if key not in groups:
                                order.append(key)
                                groups[key] = {
                                    "variant_id": r["variant_id"], "warehouse_id": r["warehouse_id"],
                                    "product_id": r["product_id"], "product_name": r["product_name"],
                                    "product_code": r["product_code"] or "",
                                    "variant_name": r["variant_name"], "variant_sku": r["variant_sku"] or "",
                                    "unit_code": r["unit_code"] or "", "warehouse_name": r["warehouse_name"],
                                    "warehouse_code": r["warehouse_code"] or "",
                                    "branch_id": r["branch_id"] or "", "branch_name": r["branch_name"] or "",
                                    "qty": Decimal("0"), "res": Decimal("0"),
                                    "updated_at": r["updated_at"], "locations_count": 0}
                            g = groups[key]
                            g["qty"] = _inv_add(g["qty"], _inv_dec(r["quantity"]))
                            g["res"] = _inv_add(g["res"], _inv_reserved_qty(conn, r["variant_id"],
                                                                            r["warehouse_id"], r["location_id"]))
                            if (r["updated_at"] or "") > (g["updated_at"] or ""):
                                g["updated_at"] = r["updated_at"]
                            g["locations_count"] += 1
                        total = len(order)
                        page_keys = order[offset:offset + limit]
                        out = []
                        for key in page_keys:
                            g = groups[key]
                            avail = _inv_sub(g["qty"], g["res"])
                            out.append({
                                "variant_id": g["variant_id"], "warehouse_id": g["warehouse_id"],
                                "product_id": g["product_id"], "product_name": g["product_name"],
                                "product_code": g["product_code"], "variant_name": g["variant_name"],
                                "variant_sku": g["variant_sku"], "unit_code": g["unit_code"],
                                "warehouse_name": g["warehouse_name"], "warehouse_code": g["warehouse_code"],
                                "branch_id": g["branch_id"], "branch_name": g["branch_name"],
                                "quantity": _inv_str(g["qty"]),
                                "on_hand": _inv_str(g["qty"]), "reserved": _inv_str(g["res"]),
                                "reserved_quantity": _inv_str(g["res"]),
                                "available": _inv_str(avail), "available_quantity": _inv_str(avail),
                                "locations_count": g["locations_count"], "updated_at": g["updated_at"]})
                    else:
                        total = conn.execute("SELECT COUNT(*)" + base_from + wsql, params).fetchone()[0]
                        rows = conn.execute(
                            _inv_balance_select() + wsql +
                            " ORDER BY p.name COLLATE NOCASE, v.name COLLATE NOCASE, w.name COLLATE NOCASE, "
                            "l.name COLLATE NOCASE, sb.variant_id, sb.warehouse_id, sb.location_id "
                            "LIMIT ? OFFSET ?", params + [limit, offset]).fetchall()
                        out = [_inv_balance_public(conn, r) for r in rows]
                    self.json({"balances": out, "aggregate": agg,
                               "pagination": {"total": total, "limit": limit,
                                              "offset": offset, "has_more": offset + len(out) < total}})
                finally:
                    conn.close()
                return True

            # ---------------- movimientos ----------------
            if path == "/api/inventory/movements":
                if method == "GET":
                    user = self.require_auth()
                    if not user:
                        return True
                    limit, offset = page_args()
                    wh_f = qp("warehouse_id")
                    loc_f = qp("location_id")
                    var_f = qp("variant_id")
                    prod_f = qp("product_id")
                    mtype = qp("movement_type", qp("type")).lower()
                    if mtype and mtype not in INV_MOVEMENT_TYPES:
                        raise _InvError(400, "tipo de movimiento invalido")
                    dfrom = _cat_date(qp("from"))
                    dto = _cat_date(qp("to"))
                    if dfrom is None or dto is None:
                        raise _InvError(400, "fechas invalidas (AAAA-MM-DD)")
                    term = qp("q")
                    conn = self.db()
                    try:
                        if wh_f:
                            _inv_warehouse_or_error(conn, user, wh_f)
                        if loc_f:
                            lrow = _org_location_row(conn, loc_f)
                            if not lrow:
                                raise _InvError(404, "ubicacion no encontrada")
                            if wh_f and lrow["warehouse_id"] != wh_f:
                                raise _InvError(400, "la ubicacion no pertenece al almacen indicado")
                            wh_f = lrow["warehouse_id"]
                            _inv_warehouse_or_error(conn, user, wh_f)
                        allowed = accessible_ids(conn, user)
                        if wh_f:
                            allowed = [x for x in allowed if x == wh_f]
                        if not allowed:
                            self.json({"movements": [], "pagination": {"total": 0, "limit": limit,
                                                                        "offset": offset, "has_more": False}})
                            return True
                        where = ["m.warehouse_id IN (%s)" % marks(allowed)]
                        params = list(allowed)
                        if loc_f:
                            where.append("m.location_id=?")
                            params.append(loc_f)
                        if var_f:
                            where.append("m.variant_id=?")
                            params.append(var_f)
                        if prod_f:
                            where.append("m.product_id=?")
                            params.append(prod_f)
                        if mtype:
                            where.append("m.movement_type=?")
                            params.append(mtype)
                        if dfrom:
                            where.append("substr(m.created_at,1,10) >= ?")
                            params.append(dfrom)
                        if dto:
                            where.append("substr(m.created_at,1,10) <= ?")
                            params.append(dto)
                        if term:
                            like = "%" + term + "%"
                            where.append("(p.name LIKE ? COLLATE NOCASE OR p.code LIKE ? COLLATE NOCASE "
                                         "OR v.name LIKE ? COLLATE NOCASE OR v.sku LIKE ? COLLATE NOCASE "
                                         "OR m.reason LIKE ? COLLATE NOCASE OR l.name LIKE ? COLLATE NOCASE)")
                            params.extend([like] * 6)
                        wsql = " WHERE " + " AND ".join(where)
                        base_from = (" FROM stock_movements m JOIN products p ON p.id=m.product_id "
                                     "JOIN product_variants v ON v.id=m.variant_id "
                                     "JOIN warehouses w ON w.id=m.warehouse_id "
                                     "JOIN branches b ON b.id=w.branch_id "
                                     "JOIN units_of_measure u ON u.id=p.unit_id "
                                     "LEFT JOIN warehouse_locations l ON l.id=m.location_id ")
                        total = conn.execute("SELECT COUNT(*)" + base_from + wsql, params).fetchone()[0]
                        rows = conn.execute(_inv_movement_select() + wsql +
                                            " ORDER BY m.created_at DESC, m.rowid DESC LIMIT ? OFFSET ?",
                                            params + [limit, offset]).fetchall()
                        out = [_inv_movement_public(r) for r in rows]
                        self.json({"movements": out, "pagination": {"total": total, "limit": limit,
                                                                   "offset": offset, "has_more": offset + len(out) < total}})
                    finally:
                        conn.close()
                    return True
                if method == "POST":
                    user = self.require_auth()
                    if not user:
                        return True
                    data = real_body()
                    variant_id = clean_str(data.get("variant_id"), 64)
                    warehouse_id = clean_str(data.get("warehouse_id"), 64)
                    mtype = clean_str(data.get("movement_type", data.get("type")), 20).lower()
                    if not variant_id or not warehouse_id:
                        raise _InvError(400, "variant_id y warehouse_id son requeridos")
                    if mtype not in INV_MANUAL_TYPES:
                        raise _InvError(400, "movement_type debe ser in, out, adjustment o return")
                    raw_qty = data.get("quantity")
                    if raw_qty is None and mtype == "adjustment":
                        raw_qty = data.get("delta")
                    if mtype == "adjustment":
                        qty = _inv_decimal(raw_qty, allow_zero=False, allow_negative=True)
                    else:
                        qty = _inv_decimal(raw_qty, allow_zero=False, allow_negative=False)
                    if qty is None:
                        raise _InvError(400, "cantidad invalida (decimal exacto; en ajustes puede ser negativa, no cero)")
                    if mtype == "adjustment" and not clean_str(data.get("reason"), 300):
                        raise _InvError(400, "motivo requerido para un ajuste manual")
                    reason = clean_str(data.get("reason"), 300)
                    loc_id = clean_str(data.get("location_id"), 64) or None
                    lot_code = clean_str(data.get("lot_code"), 80)
                    serial_code = clean_str(data.get("serial_code"), 80)

                    def op(conn):
                        _inv_warehouse_or_error(conn, user, warehouse_id)
                        _vrow, prow = _inv_variant_or_error(conn, variant_id, active_required=True)
                        _inv_location_or_error(conn, loc_id, warehouse_id)
                        if mtype == "out":
                            signed = -qty
                        else:
                            signed = qty
                        mid, _newbal = _inv_apply_movement(
                            conn, variant_id=variant_id, product_id=prow["id"],
                            warehouse_id=warehouse_id, movement_type=mtype, quantity=signed,
                            reason=reason, source_type="manual", location_id=loc_id,
                            lot_code=lot_code, serial_code=serial_code, created_by=user["id"])
                        return {"mid": mid,
                                "movement": _inv_movement_detail(conn, mid),
                                "balance": _inv_balance_detail(conn, variant_id, warehouse_id, loc_id)}
                    res = tx(op)
                    mid = res.pop("mid")
                    self.audit("inventory.movement_create", mid,
                               {"variant_id": variant_id, "warehouse_id": warehouse_id,
                                "location_id": loc_id or "", "movement_type": mtype,
                                "quantity": _inv_str(qty), "reason": reason})
                    self.json(res, 201)
                    return True
                return False
            m = re.match(r"^/api/inventory/movements/([A-Za-z0-9_]+)$", path)
            if m:
                mid = m.group(1)
                if method == "GET":
                    user = self.require_auth()
                    if not user:
                        return True
                    conn = self.db()
                    try:
                        row = conn.execute(_inv_movement_select() + "WHERE m.id=?", (mid,)).fetchone()
                        if not row:
                            self.json({"error": "movimiento no encontrado"}, 404)
                            return True
                        _inv_warehouse_or_error(conn, user, row["warehouse_id"])
                        self.json({"movement": _inv_movement_public(row)})
                    finally:
                        conn.close()
                    return True
                if method in ("PATCH", "DELETE"):
                    user = self.require_auth()
                    if not user:
                        return True
                    conn = self.db()
                    try:
                        row = conn.execute("SELECT * FROM stock_movements WHERE id=?", (mid,)).fetchone()
                        if not row:
                            self.json({"error": "movimiento no encontrado"}, 404)
                            return True
                        _inv_warehouse_or_error(conn, user, row["warehouse_id"])
                    finally:
                        conn.close()
                    self.json({"error": "el movimiento es historial inmutable: corrige con un contramovimiento",
                               "code": "immutable"}, 409)
                    return True
                return False

            # ---------------- reservas ----------------
            if path == "/api/inventory/reservations":
                if method == "GET":
                    user = self.require_auth()
                    if not user:
                        return True
                    limit, offset = page_args()
                    wh_f = qp("warehouse_id")
                    loc_f = qp("location_id")
                    var_f = qp("variant_id")
                    st_f = qp("status").lower()
                    if st_f and st_f not in INV_RESERVATION_STATUSES:
                        raise _InvError(400, "status invalido (active/released/consumed)")
                    term = qp("q")
                    conn = self.db()
                    try:
                        if wh_f:
                            _inv_warehouse_or_error(conn, user, wh_f)
                        if loc_f:
                            lrow = _org_location_row(conn, loc_f)
                            if not lrow:
                                raise _InvError(404, "ubicacion no encontrada")
                            if wh_f and lrow["warehouse_id"] != wh_f:
                                raise _InvError(400, "la ubicacion no pertenece al almacen indicado")
                            wh_f = lrow["warehouse_id"]
                            _inv_warehouse_or_error(conn, user, wh_f)
                        allowed = accessible_ids(conn, user)
                        if wh_f:
                            allowed = [x for x in allowed if x == wh_f]
                        if not allowed:
                            self.json({"reservations": [], "pagination": {"total": 0, "limit": limit,
                                                                           "offset": offset, "has_more": False}})
                            return True
                        where = ["r.warehouse_id IN (%s)" % marks(allowed)]
                        params = list(allowed)
                        if loc_f:
                            where.append("r.location_id=?")
                            params.append(loc_f)
                        if var_f:
                            where.append("r.variant_id=?")
                            params.append(var_f)
                        if st_f:
                            where.append("r.status=?")
                            params.append(st_f)
                        if term:
                            like = "%" + term + "%"
                            where.append("(p.name LIKE ? COLLATE NOCASE OR p.code LIKE ? COLLATE NOCASE "
                                         "OR v.name LIKE ? COLLATE NOCASE OR v.sku LIKE ? COLLATE NOCASE "
                                         "OR r.reason LIKE ? COLLATE NOCASE OR l.name LIKE ? COLLATE NOCASE)")
                            params.extend([like] * 6)
                        wsql = " WHERE " + " AND ".join(where)
                        base_from = (" FROM stock_reservations r JOIN product_variants v ON v.id=r.variant_id "
                                     "JOIN products p ON p.id=v.product_id "
                                     "JOIN warehouses w ON w.id=r.warehouse_id "
                                     "JOIN branches b ON b.id=w.branch_id "
                                     "JOIN units_of_measure u ON u.id=p.unit_id "
                                     "LEFT JOIN warehouse_locations l ON l.id=r.location_id ")
                        total = conn.execute("SELECT COUNT(*)" + base_from + wsql, params).fetchone()[0]
                        rows = conn.execute(_inv_reservation_select() + wsql +
                                            " ORDER BY CASE r.status WHEN 'active' THEN 0 ELSE 1 END, "
                                            "r.created_at DESC, r.rowid DESC LIMIT ? OFFSET ?",
                                            params + [limit, offset]).fetchall()
                        out = [_inv_reservation_public(r) for r in rows]
                        self.json({"reservations": out, "pagination": {"total": total, "limit": limit,
                                                                       "offset": offset, "has_more": offset + len(out) < total}})
                    finally:
                        conn.close()
                    return True
                if method == "POST":
                    user = self.require_auth()
                    if not user:
                        return True
                    data = real_body()
                    variant_id = clean_str(data.get("variant_id"), 64)
                    warehouse_id = clean_str(data.get("warehouse_id"), 64)
                    loc_id = clean_str(data.get("location_id"), 64) or None
                    qty = _inv_decimal(data.get("quantity"), allow_zero=False, allow_negative=False)
                    if not variant_id or not warehouse_id:
                        raise _InvError(400, "variant_id y warehouse_id son requeridos")
                    if qty is None:
                        raise _InvError(400, "cantidad de reserva invalida (decimal positivo)")
                    reason = clean_str(data.get("reason"), 300)
                    source_type = clean_str(data.get("source_type") or "manual", 40)
                    source_id = clean_str(data.get("source_id"), 80)

                    def op(conn):
                        _inv_warehouse_or_error(conn, user, warehouse_id)
                        _inv_variant_or_error(conn, variant_id, active_required=True)
                        _inv_location_or_error(conn, loc_id, warehouse_id)
                        physical = _inv_balance_qty(conn, variant_id, warehouse_id, loc_id)
                        reserved = _inv_reserved_qty(conn, variant_id, warehouse_id, loc_id)
                        available = _inv_sub(physical, reserved)
                        if qty > available:
                            raise _InvError(409, "stock disponible insuficiente (disponible %s)" % _inv_str(available),
                                            "insufficient_available")
                        rid = new_id("sres_")
                        ts = _cat_now()
                        conn.execute(
                            "INSERT INTO stock_reservations (id,variant_id,warehouse_id,location_id,quantity,status,"
                            "source_type,source_id,reason,created_by,created_at,updated_at) "
                            "VALUES (?,?,?,?,?,'active',?,?,?,?,?,?)",
                            (rid, variant_id, warehouse_id, loc_id, _inv_str(qty), source_type, source_id,
                             reason, user["id"], ts, ts))
                        return {"rid": rid, "reservation": _inv_reservation_detail(conn, rid),
                                "balance": _inv_balance_detail(conn, variant_id, warehouse_id, loc_id)}
                    res = tx(op)
                    rid = res.pop("rid")
                    self.audit("inventory.reservation_create", rid,
                               {"variant_id": variant_id, "warehouse_id": warehouse_id,
                                "location_id": loc_id or "", "quantity": _inv_str(qty)})
                    self.json(res, 201)
                    return True
                return False
            m = re.match(r"^/api/inventory/reservations/([A-Za-z0-9_]+)$", path)
            if m:
                rid = m.group(1)
                if method == "GET":
                    user = self.require_auth()
                    if not user:
                        return True
                    conn = self.db()
                    try:
                        row = conn.execute(_inv_reservation_select() + "WHERE r.id=?", (rid,)).fetchone()
                        if not row:
                            self.json({"error": "reserva no encontrada"}, 404)
                            return True
                        _inv_warehouse_or_error(conn, user, row["warehouse_id"])
                        self.json({"reservation": _inv_reservation_public(row),
                                   "balance": _inv_balance_detail(conn, row["variant_id"], row["warehouse_id"],
                                                                  row["location_id"])})
                    finally:
                        conn.close()
                    return True
                if method in ("PATCH", "DELETE"):
                    user = self.require_auth()
                    if not user:
                        return True
                    conn = self.db()
                    try:
                        row = conn.execute("SELECT * FROM stock_reservations WHERE id=?", (rid,)).fetchone()
                        if not row:
                            self.json({"error": "reserva no encontrada"}, 404)
                            return True
                        _inv_warehouse_or_error(conn, user, row["warehouse_id"])
                    finally:
                        conn.close()
                    self.json({"error": "las reservas se liberan o consumen, no se editan ni eliminan",
                               "code": "immutable"}, 409)
                    return True
                return False
            m = re.match(r"^/api/inventory/reservations/([A-Za-z0-9_]+)/(release|consume)$", path)
            if m and method == "POST":
                rid, action = m.group(1), m.group(2)
                user = self.require_auth()
                if not user:
                    return True
                data = real_body(required=False)

                def op(conn):
                    row = conn.execute("SELECT * FROM stock_reservations WHERE id=?", (rid,)).fetchone()
                    if not row:
                        raise _InvError(404, "reserva no encontrada")
                    _inv_warehouse_or_error(conn, user, row["warehouse_id"])
                    if row["status"] != "active":
                        raise _InvError(409, "la reserva ya no esta activa (estado: %s)" % row["status"])
                    ts = _cat_now()
                    if action == "release":
                        conn.execute("UPDATE stock_reservations SET status='released', released_at=?, updated_at=? WHERE id=?",
                                     (ts, ts, rid))
                        return {"reservation": _inv_reservation_detail(conn, rid),
                                "balance": _inv_balance_detail(conn, row["variant_id"], row["warehouse_id"],
                                                               row["location_id"])}
                    _vrow, prow = _inv_variant_or_error(conn, row["variant_id"], active_required=False)
                    qty = _inv_dec(row["quantity"])
                    reason = clean_str(data.get("reason"), 300) or row["reason"] or "Consumo de reserva"
                    mid, _newbal = _inv_apply_movement(
                        conn, variant_id=row["variant_id"], product_id=prow["id"],
                        warehouse_id=row["warehouse_id"], location_id=row["location_id"],
                        movement_type="reservation_out",
                        quantity=-qty, reason=reason, source_type="reservation", source_id=rid,
                        created_by=user["id"], created_at=ts,
                        consume_reservation_id=rid)
                    conn.execute("UPDATE stock_reservations SET status='consumed', consumed_at=?, "
                                 "consumed_movement_id=?, updated_at=? WHERE id=?", (ts, mid, ts, rid))
                    return {"rid": rid, "mid": mid,
                            "reservation": _inv_reservation_detail(conn, rid),
                            "movement": _inv_movement_detail(conn, mid),
                            "balance": _inv_balance_detail(conn, row["variant_id"], row["warehouse_id"],
                                                           row["location_id"])}
                res = tx(op)
                if action == "release":
                    self.audit("inventory.reservation_release", rid, {})
                else:
                    mid = res.pop("mid")
                    self.audit("inventory.reservation_consume", rid, {"movement_id": mid})
                res.pop("rid", None)
                self.json(res)
                return True

            # ---------------- transferencias (cabecera + lineas) ----------------
            if path == "/api/inventory/transfers":
                if method == "GET":
                    user = self.require_auth()
                    if not user:
                        return True
                    limit, offset = page_args()
                    wh_f = qp("warehouse_id")
                    loc_f = qp("location_id")
                    var_f = qp("variant_id")
                    st_f = qp("status").lower()
                    if st_f and st_f not in INV_TRANSFER_STATUSES:
                        raise _InvError(400, "status invalido (draft/confirmed/cancelled)")
                    term = qp("q")
                    conn = self.db()
                    try:
                        if wh_f:
                            _inv_warehouse_or_error(conn, user, wh_f)
                        if loc_f:
                            lrow = _org_location_row(conn, loc_f)
                            if not lrow:
                                raise _InvError(404, "ubicacion no encontrada")
                            if wh_f and lrow["warehouse_id"] != wh_f:
                                raise _InvError(400, "la ubicacion no pertenece al almacen indicado")
                            _inv_warehouse_or_error(conn, user, lrow["warehouse_id"])
                            wh_f = lrow["warehouse_id"]
                        allowed = accessible_ids(conn, user)
                        if wh_f:
                            allowed = [x for x in allowed if x == wh_f]
                        if not allowed:
                            self.json({"transfers": [], "pagination": {"total": 0, "limit": limit,
                                                                        "offset": offset, "has_more": False}})
                            return True
                        mks = marks(allowed)
                        where = ["t.origin_warehouse_id IN (%s)" % mks,
                                 "t.destination_warehouse_id IN (%s)" % mks]
                        params = list(allowed) + list(allowed)
                        if wh_f:
                            where.append("(t.origin_warehouse_id=? OR t.destination_warehouse_id=?)")
                            params.extend([wh_f, wh_f])
                        if loc_f:
                            where.append("(t.origin_location_id=? OR t.destination_location_id=? OR EXISTS ("
                                         "SELECT 1 FROM stock_transfer_lines sl WHERE sl.transfer_id=t.id AND "
                                         "(sl.origin_location_id=? OR sl.destination_location_id=?)))")
                            params.extend([loc_f] * 4)
                        if var_f:
                            where.append("EXISTS (SELECT 1 FROM stock_transfer_lines sl "
                                         "WHERE sl.transfer_id=t.id AND sl.variant_id=?)")
                            params.append(var_f)
                        if st_f:
                            where.append("t.status=?")
                            params.append(st_f)
                        if term:
                            like = "%" + term + "%"
                            where.append("(t.reason LIKE ? COLLATE NOCASE OR t.note LIKE ? COLLATE NOCASE "
                                         "OR wo.name LIKE ? COLLATE NOCASE OR wd.name LIKE ? COLLATE NOCASE "
                                         "OR lo.name LIKE ? COLLATE NOCASE OR ld.name LIKE ? COLLATE NOCASE "
                                         "OR EXISTS (SELECT 1 FROM stock_transfer_lines sl "
                                         "JOIN product_variants sv ON sv.id=sl.variant_id "
                                         "JOIN products sp ON sp.id=sv.product_id WHERE sl.transfer_id=t.id AND ("
                                         "sp.name LIKE ? COLLATE NOCASE OR sp.code LIKE ? COLLATE NOCASE "
                                         "OR sv.name LIKE ? COLLATE NOCASE OR sv.sku LIKE ? COLLATE NOCASE)))")
                            params.extend([like] * 10)
                        wsql = " WHERE " + " AND ".join(where)
                        base_from = (" FROM stock_transfers t "
                                     "JOIN warehouses wo ON wo.id=t.origin_warehouse_id "
                                     "JOIN warehouses wd ON wd.id=t.destination_warehouse_id "
                                     "JOIN branches bo ON bo.id=wo.branch_id "
                                     "JOIN branches bd ON bd.id=wd.branch_id "
                                     "LEFT JOIN warehouse_locations lo ON lo.id=t.origin_location_id "
                                     "LEFT JOIN warehouse_locations ld ON ld.id=t.destination_location_id ")
                        total = conn.execute("SELECT COUNT(*)" + base_from + wsql, params).fetchone()[0]
                        rows = conn.execute(_inv_transfer_select() + wsql +
                                            " ORDER BY t.created_at DESC, t.rowid DESC LIMIT ? OFFSET ?",
                                            params + [limit, offset]).fetchall()
                        out = [_inv_transfer_public(r) for r in rows]
                        self.json({"transfers": out, "pagination": {"total": total, "limit": limit,
                                                                   "offset": offset, "has_more": offset + len(out) < total}})
                    finally:
                        conn.close()
                    return True
                if method == "POST":
                    user = self.require_auth()
                    if not user:
                        return True
                    data = real_body()
                    origin_wh = clean_str(data.get("origin_warehouse_id", data.get("from_warehouse_id")), 64)
                    dest_wh = clean_str(data.get("destination_warehouse_id", data.get("to_warehouse_id")), 64)
                    if not origin_wh or not dest_wh:
                        raise _InvError(400, "origin_warehouse_id y destination_warehouse_id son requeridos")
                    reason = clean_str(data.get("reason"), 300)
                    note = clean_str(data.get("note"), 400)
                    origin_loc = clean_str(data.get("origin_location_id"), 64) or None
                    dest_loc = clean_str(data.get("destination_location_id"), 64) or None
                    if "lines" in data:
                        parsed_lines = _inv_parse_transfer_lines(data.get("lines"))
                    elif data.get("variant_id") is not None or data.get("quantity") is not None:
                        parsed_lines = _inv_parse_transfer_lines([{
                            "variant_id": data.get("variant_id"), "quantity": data.get("quantity"),
                            "origin_location_id": origin_loc, "destination_location_id": dest_loc}])
                    else:
                        parsed_lines = []
                    confirm_now = data.get("confirm", False)
                    if type(confirm_now) is not bool:
                        raise _InvError(400, "confirm debe ser booleano (true/false)")

                    def op(conn):
                        _inv_warehouse_or_error(conn, user, origin_wh)
                        _inv_warehouse_or_error(conn, user, dest_wh)
                        _inv_location_or_error(conn, origin_loc, origin_wh)
                        _inv_location_or_error(conn, dest_loc, dest_wh)
                        for ln in parsed_lines:
                            _inv_transfer_line_effective(conn, origin_wh, dest_wh, origin_loc, dest_loc,
                                                         ln, active_required=True)
                        tid = new_id("strf_")
                        ts = _cat_now()
                        conn.execute(
                            "INSERT INTO stock_transfers (id,origin_warehouse_id,destination_warehouse_id,"
                            "origin_location_id,destination_location_id,status,reason,note,created_by,"
                            "created_at,updated_at) VALUES (?,?,?,?,?,'draft',?,?,?,?,?)",
                            (tid, origin_wh, dest_wh, origin_loc, dest_loc, reason, note,
                             user["id"], ts, ts))
                        for ln in parsed_lines:
                            conn.execute(
                                "INSERT INTO stock_transfer_lines (id,transfer_id,variant_id,quantity,"
                                "origin_location_id,destination_location_id,created_at,updated_at) "
                                "VALUES (?,?,?,?,?,?,?,?)",
                                (new_id("strl_"), tid, ln["variant_id"], ln["quantity_str"],
                                 ln["origin_location_id"], ln["destination_location_id"], ts, ts))
                        confirmed = None
                        if confirm_now:
                            confirmed = _inv_confirm_transfer_tx(conn, user, tid)
                        return {"tid": tid, "confirm": confirmed, "transfer": _inv_transfer_detail(conn, tid)}
                    res = tx(op)
                    tid = res.pop("tid")
                    self.audit("inventory.transfer_create", tid,
                               {"origin_warehouse_id": origin_wh, "destination_warehouse_id": dest_wh,
                                "lines": len(parsed_lines), "status": res["transfer"]["status"]})
                    if res.get("confirm"):
                        self.audit("inventory.transfer_confirm", tid,
                                   {"lines": res["confirm"]["lines"],
                                    "movements": len(res["confirm"]["movements"])})
                    res.pop("confirm", None)
                    self.json(res, 201)
                    return True
                return False
            m = re.match(r"^/api/inventory/transfers/([A-Za-z0-9_]+)$", path)
            if m:
                tid = m.group(1)
                if method == "GET":
                    user = self.require_auth()
                    if not user:
                        return True
                    conn = self.db()
                    try:
                        _inv_transfer_or_error(conn, user, tid)
                        self.json({"transfer": _inv_transfer_detail(conn, tid)})
                    finally:
                        conn.close()
                    return True
                if method == "PATCH":
                    user = self.require_auth()
                    if not user:
                        return True
                    data = real_body()
                    def op(conn):
                        row = _inv_transfer_or_error(conn, user, tid, require_draft=True)
                        origin_wh = clean_str(data.get("origin_warehouse_id", data.get("from_warehouse_id",
                                                row["origin_warehouse_id"])), 64)
                        dest_wh = clean_str(data.get("destination_warehouse_id", data.get("to_warehouse_id",
                                              row["destination_warehouse_id"])), 64)
                        if not origin_wh or not dest_wh:
                            raise _InvError(400, "origin_warehouse_id y destination_warehouse_id son requeridos")
                        _inv_warehouse_or_error(conn, user, origin_wh)
                        _inv_warehouse_or_error(conn, user, dest_wh)
                        reason = clean_str(data.get("reason", row["reason"]), 300)
                        note = clean_str(data.get("note", row["note"]), 400)
                        origin_loc = (clean_str(data.get("origin_location_id"), 64) or None
                                      if "origin_location_id" in data else row["origin_location_id"])
                        dest_loc = (clean_str(data.get("destination_location_id"), 64) or None
                                    if "destination_location_id" in data else row["destination_location_id"])
                        _inv_location_or_error(conn, origin_loc, origin_wh)
                        _inv_location_or_error(conn, dest_loc, dest_wh)
                        parsed_lines = None
                        if "lines" in data:
                            parsed_lines = _inv_parse_transfer_lines(data.get("lines"))
                        if parsed_lines is not None:
                            for ln in parsed_lines:
                                _inv_transfer_line_effective(conn, origin_wh, dest_wh, origin_loc, dest_loc,
                                                             ln, active_required=True)
                        else:
                            existing = conn.execute("SELECT * FROM stock_transfer_lines WHERE transfer_id=?",
                                                    (tid,)).fetchall()
                            for ln in existing:
                                _inv_transfer_line_effective(
                                    conn, origin_wh, dest_wh, origin_loc, dest_loc,
                                    {"variant_id": ln["variant_id"], "quantity": _inv_dec(ln["quantity"]),
                                     "origin_location_id": ln["origin_location_id"],
                                     "destination_location_id": ln["destination_location_id"]},
                                    active_required=True)
                        ts = _cat_now()
                        conn.execute(
                            "UPDATE stock_transfers SET origin_warehouse_id=?, destination_warehouse_id=?, "
                            "origin_location_id=?, destination_location_id=?, reason=?, note=?, updated_at=? "
                            "WHERE id=?",
                            (origin_wh, dest_wh, origin_loc, dest_loc, reason, note, ts, tid))
                        if parsed_lines is not None:
                            conn.execute("DELETE FROM stock_transfer_lines WHERE transfer_id=?", (tid,))
                            for ln in parsed_lines:
                                conn.execute(
                                    "INSERT INTO stock_transfer_lines (id,transfer_id,variant_id,quantity,"
                                    "origin_location_id,destination_location_id,created_at,updated_at) "
                                    "VALUES (?,?,?,?,?,?,?,?)",
                                    (new_id("strl_"), tid, ln["variant_id"], ln["quantity_str"],
                                     ln["origin_location_id"], ln["destination_location_id"], ts, ts))
                        return {"transfer": _inv_transfer_detail(conn, tid)}
                    res = tx(op)
                    self.audit("inventory.transfer_update", tid,
                               {"origin_warehouse_id": clean_str(data.get("origin_warehouse_id"), 64),
                                "lines_replaced": "lines" in data})
                    self.json(res)
                    return True
                if method == "DELETE":
                    user = self.require_auth()
                    if not user:
                        return True
                    def op(conn):
                        row = _inv_transfer_or_error(conn, user, tid)
                        if row["status"] != "draft":
                            raise _InvError(409, "una transferencia confirmada o cancelada no se elimina",
                                            "immutable")
                        conn.execute("DELETE FROM stock_transfers WHERE id=?", (tid,))
                        return {"ok": True}
                    res = tx(op)
                    self.audit("inventory.transfer_delete", tid, {})
                    self.json(res)
                    return True
                return False
            m = re.match(r"^/api/inventory/transfers/([A-Za-z0-9_]+)/(confirm|cancel)$", path)
            if m and method == "POST":
                tid, action = m.group(1), m.group(2)
                user = self.require_auth()
                if not user:
                    return True
                if action == "confirm":
                    def op(conn):
                        conf = _inv_confirm_transfer_tx(conn, user, tid)
                        return conf, _inv_transfer_detail(conn, tid)
                    conf, detail = tx(op)
                    self.audit("inventory.transfer_confirm", tid,
                               {"lines": conf["lines"], "movements": len(conf["movements"])})
                    self.json({"transfer": detail})
                    return True
                def op(conn):
                    row = _inv_transfer_or_error(conn, user, tid)
                    if row["status"] == "confirmed":
                        raise _InvError(409, "una transferencia confirmada no se cancela; usa una transferencia inversa",
                                        "immutable")
                    if row["status"] != "draft":
                        raise _InvError(409, "solo se cancela una transferencia en borrador", "transfer_not_draft")
                    ts = _cat_now()
                    conn.execute("UPDATE stock_transfers SET status='cancelled', cancelled_by=?, cancelled_at=?, "
                                 "updated_at=? WHERE id=?", (user["id"], ts, ts, tid))
                    return {"transfer": _inv_transfer_detail(conn, tid)}
                res = tx(op)
                self.audit("inventory.transfer_cancel", tid, {})
                self.json(res)
                return True
            m = re.match(r"^/api/inventory/transfers/([A-Za-z0-9_]+)/lines$", path)
            if m and method == "POST":
                tid = m.group(1)
                user = self.require_auth()
                if not user:
                    return True
                data = real_body()
                parsed = _inv_parse_transfer_lines([data])
                ln = parsed[0]
                def op(conn):
                    row = _inv_transfer_or_error(conn, user, tid, require_draft=True)
                    _inv_transfer_line_effective(conn, row["origin_warehouse_id"], row["destination_warehouse_id"],
                                                 row["origin_location_id"], row["destination_location_id"],
                                                 ln, active_required=True)
                    ts = _cat_now()
                    lid = new_id("strl_")
                    conn.execute(
                        "INSERT INTO stock_transfer_lines (id,transfer_id,variant_id,quantity,"
                        "origin_location_id,destination_location_id,created_at,updated_at) "
                        "VALUES (?,?,?,?,?,?,?,?)",
                        (lid, tid, ln["variant_id"], ln["quantity_str"],
                         ln["origin_location_id"], ln["destination_location_id"], ts, ts))
                    conn.execute("UPDATE stock_transfers SET updated_at=? WHERE id=?", (ts, tid))
                    return {"lid": lid, "transfer": _inv_transfer_detail(conn, tid)}
                res = tx(op)
                lid = res.pop("lid")
                line = next((x for x in res["transfer"]["lines"] if x["id"] == lid), None)
                res["line"] = line
                self.audit("inventory.transfer_line_add", tid, {"line_id": lid, "variant_id": ln["variant_id"]})
                self.json(res, 201)
                return True
            m = re.match(r"^/api/inventory/transfers/([A-Za-z0-9_]+)/lines/([A-Za-z0-9_]+)$", path)
            if m and method in ("PATCH", "DELETE"):
                tid, lid = m.group(1), m.group(2)
                user = self.require_auth()
                if not user:
                    return True
                data = real_body() if method == "PATCH" else {}
                def op(conn):
                    row = _inv_transfer_or_error(conn, user, tid, require_draft=True)
                    lnrow = conn.execute("SELECT * FROM stock_transfer_lines WHERE id=? AND transfer_id=?",
                                         (lid, tid)).fetchone()
                    if not lnrow:
                        raise _InvError(404, "linea de transferencia no encontrada")
                    ts = _cat_now()
                    if method == "PATCH":
                        item = {
                            "variant_id": data.get("variant_id", lnrow["variant_id"]),
                            "quantity": data.get("quantity", lnrow["quantity"]),
                            "origin_location_id": (data.get("origin_location_id")
                                                   if "origin_location_id" in data else lnrow["origin_location_id"]),
                            "destination_location_id": (data.get("destination_location_id")
                                                        if "destination_location_id" in data else lnrow["destination_location_id"]),
                        }
                        parsed = _inv_parse_transfer_lines([item])[0]
                        _inv_transfer_line_effective(conn, row["origin_warehouse_id"],
                                                     row["destination_warehouse_id"],
                                                     row["origin_location_id"], row["destination_location_id"],
                                                     parsed, active_required=True)
                        conn.execute(
                            "UPDATE stock_transfer_lines SET variant_id=?, quantity=?, origin_location_id=?, "
                            "destination_location_id=?, updated_at=? WHERE id=?",
                            (parsed["variant_id"], parsed["quantity_str"], parsed["origin_location_id"],
                             parsed["destination_location_id"], ts, lid))
                    else:
                        conn.execute("DELETE FROM stock_transfer_lines WHERE id=?", (lid,))
                    conn.execute("UPDATE stock_transfers SET updated_at=? WHERE id=?", (ts, tid))
                    return {"transfer": _inv_transfer_detail(conn, tid)}
                res = tx(op)
                self.audit("inventory.transfer_line_update" if method == "PATCH" else "inventory.transfer_line_delete",
                           tid, {"line_id": lid})
                self.json(res)
                return True

            # ---------------- conteos fisicos ----------------
            if path == "/api/inventory/counts":
                if method == "GET":
                    user = self.require_auth()
                    if not user:
                        return True
                    limit, offset = page_args()
                    wh_f = qp("warehouse_id")
                    st_f = qp("status").lower()
                    term = qp("q")
                    if st_f and st_f not in ("draft", "closed", "cancelled"):
                        raise _InvError(400, "status invalido (draft/closed/cancelled)")
                    conn = self.db()
                    try:
                        if wh_f:
                            _inv_warehouse_or_error(conn, user, wh_f)
                        allowed = accessible_ids(conn, user)
                        if wh_f:
                            allowed = [x for x in allowed if x == wh_f]
                        if not allowed:
                            self.json({"counts": [], "pagination": {"total": 0, "limit": limit,
                                                                    "offset": offset, "has_more": False}})
                            return True
                        where = ["c.warehouse_id IN (%s)" % marks(allowed)]
                        params = list(allowed)
                        if st_f:
                            where.append("c.status=?")
                            params.append(st_f)
                        if term:
                            like = "%" + term + "%"
                            where.append("(w.name LIKE ? COLLATE NOCASE OR w.code LIKE ? COLLATE NOCASE "
                                         "OR c.note LIKE ? COLLATE NOCASE OR c.reason LIKE ? COLLATE NOCASE)")
                            params.extend([like] * 4)
                        wsql = " WHERE " + " AND ".join(where)
                        base_from = (" FROM stock_counts c JOIN warehouses w ON w.id=c.warehouse_id "
                                     "JOIN branches b ON b.id=w.branch_id ")
                        total = conn.execute("SELECT COUNT(*)" + base_from + wsql, params).fetchone()[0]
                        rows = conn.execute(
                            "SELECT c.*, w.name AS warehouse_name, w.code AS warehouse_code, "
                            "b.name AS branch_name FROM stock_counts c "
                            "JOIN warehouses w ON w.id=c.warehouse_id JOIN branches b ON b.id=w.branch_id " +
                            wsql + " ORDER BY c.created_at DESC, c.rowid DESC LIMIT ? OFFSET ?",
                            params + [limit, offset]).fetchall()
                        out = []
                        for r in rows:
                            d = {"id": r["id"], "warehouse_id": r["warehouse_id"],
                                 "warehouse_name": r["warehouse_name"], "warehouse_code": r["warehouse_code"],
                                 "branch_name": r["branch_name"], "status": r["status"], "note": r["note"],
                                 "reason": r["reason"], "created_by": r["created_by"],
                                 "created_at": r["created_at"], "updated_at": r["updated_at"],
                                 "closed_by": r["closed_by"], "closed_at": r["closed_at"],
                                 "cancelled_by": r["cancelled_by"], "cancelled_at": r["cancelled_at"],
                                 "lines_count": conn.execute("SELECT COUNT(*) FROM stock_count_lines WHERE count_id=?",
                                                             (r["id"],)).fetchone()[0]}
                            out.append(d)
                        self.json({"counts": out, "pagination": {"total": total, "limit": limit,
                                                                "offset": offset, "has_more": offset + len(out) < total}})
                    finally:
                        conn.close()
                    return True
                if method == "POST":
                    user = self.require_auth()
                    if not user:
                        return True
                    data = real_body()
                    warehouse_id = clean_str(data.get("warehouse_id"), 64)
                    if not warehouse_id:
                        raise _InvError(400, "warehouse_id requerido")
                    note = clean_str(data.get("note"), 400)
                    raw_lines = data.get("lines", [])
                    parsed = _inv_parse_count_lines(raw_lines)

                    def op(conn):
                        _inv_warehouse_or_error(conn, user, warehouse_id)
                        cid = new_id("scnt_")
                        ts = _cat_now()
                        conn.execute("INSERT INTO stock_counts (id,warehouse_id,status,note,created_by,created_at,updated_at) "
                                     "VALUES (?,?,'draft',?,?,?,?)",
                                     (cid, warehouse_id, note, user["id"], ts, ts))
                        for item in parsed:
                            _inv_insert_count_line(conn, cid, warehouse_id, item, ts)
                        return {"cid": cid, "count": _inv_count_detail(conn, cid)}
                    res = tx(op)
                    cid = res.pop("cid")
                    self.audit("inventory.count_create", cid,
                               {"warehouse_id": warehouse_id, "lines": len(parsed)})
                    self.json(res, 201)
                    return True
                return False
            m = re.match(r"^/api/inventory/counts/([A-Za-z0-9_]+)$", path)
            if m:
                cid = m.group(1)
                if method == "GET":
                    user = self.require_auth()
                    if not user:
                        return True
                    conn = self.db()
                    try:
                        row = conn.execute("SELECT * FROM stock_counts WHERE id=?", (cid,)).fetchone()
                        if not row:
                            self.json({"error": "conteo no encontrado"}, 404)
                            return True
                        _inv_warehouse_or_error(conn, user, row["warehouse_id"])
                        self.json({"count": _inv_count_detail(conn, cid)})
                    finally:
                        conn.close()
                    return True
                if method == "PATCH":
                    user = self.require_auth()
                    if not user:
                        return True
                    data = real_body()
                    parsed = _inv_parse_count_lines(data.get("lines")) if "lines" in data else None
                    note_new = clean_str(data.get("note"), 400) if "note" in data else None

                    def op(conn):
                        row = conn.execute("SELECT * FROM stock_counts WHERE id=?", (cid,)).fetchone()
                        if not row:
                            raise _InvError(404, "conteo no encontrado")
                        _inv_warehouse_or_error(conn, user, row["warehouse_id"])
                        if row["status"] != "draft":
                            raise _InvError(409, "solo se edita un conteo en borrador")
                        ts = _cat_now()
                        if note_new is not None:
                            conn.execute("UPDATE stock_counts SET note=?, updated_at=? WHERE id=?",
                                         (note_new, ts, cid))
                        if parsed is not None:
                            conn.execute("DELETE FROM stock_count_lines WHERE count_id=?", (cid,))
                            for item in parsed:
                                _inv_insert_count_line(conn, cid, row["warehouse_id"], item, ts)
                            conn.execute("UPDATE stock_counts SET updated_at=? WHERE id=?", (ts, cid))
                        return {"count": _inv_count_detail(conn, cid)}
                    res = tx(op)
                    self.audit("inventory.count_update", cid, {"lines_replaced": parsed is not None})
                    self.json(res)
                    return True
                if method == "DELETE":
                    user = self.require_auth()
                    if not user:
                        return True
                    conn = self.db()
                    try:
                        row = conn.execute("SELECT * FROM stock_counts WHERE id=?", (cid,)).fetchone()
                        if not row:
                            self.json({"error": "conteo no encontrado"}, 404)
                            return True
                        _inv_warehouse_or_error(conn, user, row["warehouse_id"])
                    finally:
                        conn.close()
                    self.json({"error": "el conteo se conserva: usa cancelar (borrador) en lugar de eliminar",
                               "code": "immutable"}, 409)
                    return True
                return False
            m = re.match(r"^/api/inventory/counts/([A-Za-z0-9_]+)/(close|cancel)$", path)
            if m and method == "POST":
                cid, action = m.group(1), m.group(2)
                user = self.require_auth()
                if not user:
                    return True
                data = real_body(required=False)
                reason = clean_str(data.get("reason"), 300)
                if action == "close" and not reason:
                    raise _InvError(400, "motivo requerido para cerrar el conteo")
                if action == "close":
                    def op(conn):
                        row = conn.execute("SELECT * FROM stock_counts WHERE id=?", (cid,)).fetchone()
                        if not row:
                            raise _InvError(404, "conteo no encontrado")
                        _inv_warehouse_or_error(conn, user, row["warehouse_id"])
                        if row["status"] != "draft":
                            raise _InvError(409, "el conteo ya no esta en borrador")
                        lines = conn.execute("SELECT * FROM stock_count_lines WHERE count_id=? ORDER BY id",
                                             (cid,)).fetchall()
                        if not lines:
                            raise _InvError(400, "el conteo no tiene lineas")
                        stale = []
                        for ln in lines:
                            moves = _inv_subsequent_movements(
                                conn, ln["variant_id"], row["warehouse_id"],
                                ln["location_id"], ln["reference_movement_rowid"])
                            if moves:
                                stale.append({
                                    "line_id": ln["id"], "variant_id": ln["variant_id"],
                                    "location_id": ln["location_id"] or "",
                                    "counted_quantity": ln["counted_quantity"],
                                    "reference_balance": ln["reference_balance"],
                                    "reference_at": ln["reference_at"],
                                    "subsequent_movements": moves})
                        if stale:
                            raise _InvError(
                                409,
                                "conteo desactualizado: existen movimientos posteriores a la captura; "
                                "reconcilia las lineas (edita/guarda el borrador) antes de cerrar",
                                "count_stale", {"lines": stale})
                        ts = _cat_now()
                        mids = []
                        for ln in lines:
                            _vrow, prow = _inv_variant_or_error(conn, ln["variant_id"], active_required=False)
                            expected = _inv_dec(ln["reference_balance"] or ln["expected_quantity"] or "0")
                            current = _inv_balance_qty(conn, ln["variant_id"], row["warehouse_id"], ln["location_id"])
                            if current != expected:
                                raise _InvError(
                                    409, "conteo desactualizado: el saldo actual no coincide con la referencia; "
                                         "reconcilia las lineas antes de cerrar", "count_stale",
                                    {"lines": [{"line_id": ln["id"], "variant_id": ln["variant_id"],
                                                "location_id": ln["location_id"] or "",
                                                "reference_balance": _inv_str(expected),
                                                "current_balance": _inv_str(current)}]})
                            counted = _inv_dec(ln["counted_quantity"])
                            diff = _inv_sub(counted, expected)
                            mid = None
                            if diff != 0:
                                mid, _nb = _inv_apply_movement(
                                    conn, variant_id=ln["variant_id"], product_id=prow["id"],
                                    warehouse_id=row["warehouse_id"], location_id=ln["location_id"],
                                    movement_type="count_adjustment", quantity=diff, reason=reason,
                                    source_type="count", source_id=cid, created_by=user["id"], created_at=ts)
                                mids.append(mid)
                            conn.execute(
                                "UPDATE stock_count_lines SET expected_quantity=?, difference_quantity=?, "
                                "subsequent_movements_json='[]', adjustment_movement_id=?, final_balance=?, "
                                "updated_at=? WHERE id=?",
                                (_inv_str(expected), _inv_str(diff), mid, _inv_str(counted), ts, ln["id"]))
                        conn.execute("UPDATE stock_counts SET status='closed', reason=?, closed_by=?, "
                                     "closed_at=?, updated_at=? WHERE id=?",
                                     (reason, user["id"], ts, ts, cid))
                        return {"count": _inv_count_detail(conn, cid),
                                "movements": [_inv_movement_detail(conn, mid) for mid in mids],
                                "adjustments": len(mids), "cid": cid}
                    res = tx(op)
                    res.pop("cid", None)
                    self.audit("inventory.count_close", cid,
                               {"reason": reason, "adjustments": res["adjustments"]})
                    self.json(res)
                    return True
                else:
                    def op(conn):
                        row = conn.execute("SELECT * FROM stock_counts WHERE id=?", (cid,)).fetchone()
                        if not row:
                            raise _InvError(404, "conteo no encontrado")
                        _inv_warehouse_or_error(conn, user, row["warehouse_id"])
                        if row["status"] != "draft":
                            raise _InvError(409, "solo se cancela un conteo en borrador")
                        ts = _cat_now()
                        conn.execute("UPDATE stock_counts SET status='cancelled', reason=?, cancelled_by=?, "
                                     "cancelled_at=?, updated_at=? WHERE id=?",
                                     (reason, user["id"], ts, ts, cid))
                        return {"count": _inv_count_detail(conn, cid)}
                    res = tx(op)
                    self.audit("inventory.count_cancel", cid, {"reason": reason})
                    self.json(res)
                    return True
            m = re.match(r"^/api/inventory/counts/([A-Za-z0-9_]+)/lines$", path)
            if m and method == "POST":
                cid = m.group(1)
                user = self.require_auth()
                if not user:
                    return True
                data = real_body()
                item = _inv_parse_count_lines([data])[0]

                def op(conn):
                    row = conn.execute("SELECT * FROM stock_counts WHERE id=?", (cid,)).fetchone()
                    if not row:
                        raise _InvError(404, "conteo no encontrado")
                    _inv_warehouse_or_error(conn, user, row["warehouse_id"])
                    if row["status"] != "draft":
                        raise _InvError(409, "solo se agregan lineas a un conteo en borrador")
                    if _inv_duplicate_count_line(conn, cid, item["variant_id"], item["location_id"]):
                        raise _InvError(409, "la variante ya esta en el conteo para esa ubicacion")
                    ts = _cat_now()
                    lid = _inv_insert_count_line(conn, cid, row["warehouse_id"], item, ts)
                    conn.execute("UPDATE stock_counts SET updated_at=? WHERE id=?", (ts, cid))
                    det = _inv_count_detail(conn, cid)
                    line = next((x for x in det["lines"] if x["id"] == lid), None)
                    return {"lid": lid, "line": line, "count": det}
                res = tx(op)
                lid = res.pop("lid")
                self.audit("inventory.count_line_add", cid, {"line_id": lid, "variant_id": item["variant_id"],
                                                             "location_id": item["location_id"] or ""})
                self.json(res, 201)
                return True
            m = re.match(r"^/api/inventory/counts/([A-Za-z0-9_]+)/lines/([A-Za-z0-9_]+)$", path)
            if m and method in ("PATCH", "DELETE"):
                cid, lid = m.group(1), m.group(2)
                user = self.require_auth()
                if not user:
                    return True
                data = real_body() if method == "PATCH" else {}

                def op(conn):
                    row = conn.execute("SELECT * FROM stock_counts WHERE id=?", (cid,)).fetchone()
                    if not row:
                        raise _InvError(404, "conteo no encontrado")
                    _inv_warehouse_or_error(conn, user, row["warehouse_id"])
                    if row["status"] != "draft":
                        raise _InvError(409, "solo se editan lineas de un conteo en borrador")
                    ln = conn.execute("SELECT * FROM stock_count_lines WHERE id=? AND count_id=?",
                                      (lid, cid)).fetchone()
                    if not ln:
                        raise _InvError(404, "linea de conteo no encontrada")
                    ts = _cat_now()
                    if method == "PATCH":
                        item = _inv_parse_count_lines([{
                            "variant_id": data.get("variant_id", ln["variant_id"]),
                            "location_id": (data.get("location_id") if "location_id" in data else ln["location_id"]),
                            "counted_quantity": data.get("counted_quantity", ln["counted_quantity"])}])[0]
                        if _inv_duplicate_count_line(conn, cid, item["variant_id"], item["location_id"], exclude_id=lid):
                            raise _InvError(409, "la variante ya esta en el conteo para esa ubicacion")
                        _inv_variant_or_error(conn, item["variant_id"], active_required=True)
                        _inv_location_or_error(conn, item["location_id"], row["warehouse_id"])
                        ref_bal, ref_rowid, ref_at = _inv_capture_reference(
                            conn, item["variant_id"], row["warehouse_id"], item["location_id"])
                        diff_s = _inv_str(_inv_sub(item["counted_quantity"], _inv_dec(ref_bal)))
                        conn.execute(
                            "UPDATE stock_count_lines SET variant_id=?, location_id=?, counted_quantity=?, "
                            "difference_quantity=?, reference_balance=?, reference_movement_rowid=?, "
                            "reference_at=?, subsequent_movements_json='[]', adjustment_movement_id=NULL, "
                            "final_balance='', expected_quantity='', updated_at=? WHERE id=?",
                            (item["variant_id"], item["location_id"], item["counted_str"], diff_s,
                             ref_bal, ref_rowid, ref_at, ts, lid))
                    else:
                        conn.execute("DELETE FROM stock_count_lines WHERE id=?", (lid,))
                    conn.execute("UPDATE stock_counts SET updated_at=? WHERE id=?", (ts, cid))
                    return {"count": _inv_count_detail(conn, cid)}
                res = tx(op)
                self.audit("inventory.count_line_update" if method == "PATCH" else "inventory.count_line_delete",
                           cid, {"line_id": lid})
                self.json(res)
                return True
            return False
        except _InvError as e:
            fail(e)
            return True

    def _sales_route(self, method, path, q):
        """Rutas del dominio Ventas y Facturacion (/api/sales/*).

        Documentos del tenant, importes en centavos enteros, cantidades
        decimales exactas. Orders/returns/dispatches respetan acceso por
        sucursal/almacen; secuencias fiscales son solo admin; todas las
        operaciones sensibles se auditan."""
        def qp(name, default=""):
            return clean_str((q.get(name) or [default])[0], 120)

        def fail(e):
            payload = {"error": e.message}
            if getattr(e, "code", ""):
                payload["code"] = e.code
            if getattr(e, "details", None):
                payload["details"] = e.details
            self.json(payload, e.status)

        def page_args():
            try:
                limit = int(qp("limit", "100"))
                offset = int(qp("offset", "0"))
            except ValueError:
                raise _SalesError(400, "limit/offset invalidos")
            if not (1 <= limit <= 200) or offset < 0:
                raise _SalesError(400, "limit debe estar entre 1 y 200 y offset >= 0")
            return limit, offset

        def tx(fn):
            conn = self.db()
            try:
                _inv_begin(conn)
                try:
                    out = fn(conn)
                except Exception:
                    conn.rollback()
                    raise
                conn.commit()
                return out
            finally:
                conn.close()

        def real_body(required=True):
            data = self.body()
            if data is None:
                if required:
                    raise _SalesError(400, "datos invalidos")
                return {}
            return data

        def admin(resource):
            user = self.require_admin()
            if not user:
                self.audit("sales.admin_denied", resource)
                return None
            return user

        def detail_response(key, fn, doc_id, status=200):
            conn = self.db()
            try:
                d = fn(conn, doc_id)
            finally:
                conn.close()
            self.json({key: d}, status)

        def route_permission(method, path):
            """Permiso granular central por ruta (independiente del rol admin)."""
            def seg(prefix):
                return path == prefix or path.startswith(prefix + "/")
            if path == "/api/sales/billing-settings":
                return "sales.invoices.view" if method == "GET" else "sales.billing_settings.manage"
            if seg("/api/sales/permissions"):
                return "sales.permissions.manage"
            if seg("/api/sales/fiscal-sequences"):
                if method == "GET":
                    return "sales.fiscal_documents.view"
                return "sales.fiscal_sequences.manage"
            if seg("/api/sales/quotes"):
                if method == "GET":
                    return "sales.quotes.view"
                return "sales.quotes.manage"
            if seg("/api/sales/orders"):
                if method == "GET":
                    return "sales.orders.view"
                if path.endswith("/dispatch"):
                    return "sales.deliveries.manage"
                return "sales.orders.manage"
            if seg("/api/sales/dispatches"):
                return "sales.orders.view" if method == "GET" else "sales.deliveries.manage"
            if seg("/api/sales/pending-billing"):
                return "sales.invoices.view"
            if path.startswith("/api/sales/customers/") and path.endswith("/history"):
                return "sales.history.view"
            if seg("/api/sales/invoices"):
                if path.endswith("/issue"):
                    return "sales.invoices.issue"
                if path.endswith("/void"):
                    return "sales.invoices.void"
                if path.endswith("/representation"):
                    return "sales.invoices.view"
                if path.endswith("/pdf"):
                    return "sales.invoices.download"
                if path.endswith("/fiscal-status"):
                    return "sales.invoices.fiscal_status"
                if method == "GET":
                    return "sales.invoices.view"
                return "sales.invoices.manage"
            if seg("/api/sales/credit-notes"):
                if path.endswith("/issue"):
                    return "sales.credit_notes.issue"
                if path.endswith("/void"):
                    return "sales.credit_notes.void"
                if method == "GET":
                    return "sales.credit_notes.view"
                return "sales.credit_notes.manage"
            if seg("/api/sales/returns"):
                if method == "GET":
                    return "sales.returns.view"
                return "sales.returns.manage"
            if seg("/api/sales/payments"):
                if path.endswith("/post"):
                    return "sales.payments.post"
                if path.endswith("/void"):
                    return "sales.payments.void"
                if method == "GET":
                    return "sales.payments.view"
                return "sales.payments.manage"
            if seg("/api/sales/payment-allocations"):
                return "sales.payments.view" if method == "GET" else "sales.payments.post"
            if seg("/api/sales/finance/accounts"):
                return "sales.finance.view" if method == "GET" else "sales.finance.accounts.manage"
            if path in ("/api/sales/finance/summary", "/api/sales/finance/receivables",
                        "/api/sales/finance/payables", "/api/sales/balances"):
                return "sales.finance.view"
            if seg("/api/sales/finance/advances") or seg("/api/sales/finance/transactions") or seg("/api/sales/finance/reversals"):
                return "sales.payments.view"
            return None

        try:
            _rp = route_permission(method, path)
            if _rp:
                _ru = self.require_auth()
                if not _ru:
                    return True
                _rc = self.db()
                try:
                    _sales_require_permission(_rc, _ru, _rp)
                finally:
                    _rc.close()
            # ---------------- lookup de catalogo para lineas comerciales ----------------
            if path == "/api/sales/variants" and method == "GET":
                user = self.require_auth()
                if not user:
                    return True
                term = qp("q")
                lim_raw = (q.get("limit") or [""])[0]
                if str(lim_raw).strip():
                    try:
                        limit = int(str(lim_raw).strip())
                        offset = int(str((q.get("offset") or ["0"])[0]).strip())
                    except ValueError:
                        raise _SalesError(400, "limit/offset invalidos")
                    if not (1 <= limit <= 200) or offset < 0:
                        raise _SalesError(400, "limit debe estar entre 1 y 200 y offset >= 0")
                    paginated = True
                else:
                    limit, offset, paginated = 500, 0, False
                conn = self.db()
                try:
                    where = ["p.active=1", "v.active=1"]
                    params = []
                    if term:
                        like = "%" + term + "%"
                        where.append("(p.name LIKE ? COLLATE NOCASE OR p.code LIKE ? COLLATE NOCASE "
                                     "OR p.description LIKE ? COLLATE NOCASE OR v.name LIKE ? COLLATE NOCASE "
                                     "OR v.sku LIKE ? COLLATE NOCASE OR v.barcode LIKE ? COLLATE NOCASE)")
                        params.extend([like] * 6)
                    wsql = " WHERE " + " AND ".join(where)
                    total = conn.execute(
                        "SELECT COUNT(*) FROM product_variants v JOIN products p ON p.id=v.product_id" + wsql,
                        params).fetchone()[0]
                    rows = conn.execute(
                        "SELECT v.*, p.name AS product_name, p.description AS product_description, "
                        "p.code AS product_code, p.type AS product_type, p.unit_id AS unit_id, "
                        "u.code AS unit_code, u.name AS unit_name, "
                        "(SELECT COUNT(*) FROM product_variants v2 WHERE v2.product_id=p.id AND v2.active=1) AS variants_count "
                        "FROM product_variants v JOIN products p ON p.id=v.product_id "
                        "JOIN units_of_measure u ON u.id=p.unit_id" + wsql +
                        " ORDER BY p.name COLLATE NOCASE, v.is_default DESC, v.name COLLATE NOCASE, v.id "
                        "LIMIT ? OFFSET ?", params + [limit, offset]).fetchall()
                    out = []
                    for r in rows:
                        try:
                            attrs = json.loads(r["attributes_json"] or "{}")
                            if not isinstance(attrs, dict):
                                attrs = {}
                        except Exception:
                            attrs = {}
                        pimg = conn.execute(
                            "SELECT * FROM product_images WHERE product_id=? "
                            "ORDER BY is_primary DESC, sort_order ASC, created_at ASC, id ASC LIMIT 1",
                            (r["product_id"],)).fetchone()
                        out.append({
                            "id": r["id"], "product_id": r["product_id"],
                            "product_name": r["product_name"], "product_code": r["product_code"] or "",
                            "product_description": r["product_description"] or "",
                            "product_type": r["product_type"], "variant_name": r["name"],
                            "attributes": attrs, "sku": r["sku"], "barcode": r["barcode"],
                            "is_default": bool(r["is_default"]), "unit_id": r["unit_id"],
                            "unit_code": r["unit_code"] or "", "unit_name": r["unit_name"] or "",
                            "variants_count": int(r["variants_count"] or 1),
                            "primary_image": _cat_image_public(pimg) if pimg else None})
                    resp = {"variants": out}
                    if paginated:
                        resp["pagination"] = {"total": total, "limit": limit, "offset": offset,
                                              "has_more": offset + len(out) < total}
                    else:
                        resp["total"] = total
                    self.json(resp)
                finally:
                    conn.close()
                return True

            # ---------------- metodos de pago (catalogo financiero base) ----------------
            if path == "/api/sales/payment-methods" and method == "GET":
                user = self.require_auth()
                if not user:
                    return True
                conn = self.db()
                try:
                    rows = conn.execute("SELECT * FROM payment_methods ORDER BY name COLLATE NOCASE, id").fetchall()
                    self.json({"payment_methods": [{"id": r["id"], "code": r["code"], "name": r["name"],
                                                    "active": bool(r["active"])} for r in rows]})
                finally:
                    conn.close()
                return True

            # ---------------- permisos granulares y configuracion de facturacion ----------------
            if path == "/api/sales/me/permissions" and method == "GET":
                user = self.require_auth()
                if not user:
                    return True
                conn = self.db()
                try:
                    perms = sorted(_sales_permissions_for(conn, user))
                    can = {p[0]: (p[0] in perms) for p in SALES_PERMISSION_CATALOG}
                    self.json({"permissions": perms, "can": can,
                               "role": user.get("role") or "member",
                               "is_admin": _sales_role_bypass(user),
                               "catalog": _sales_permission_catalog_public()})
                finally:
                    conn.close()
                return True

            if path == "/api/sales/billing-settings":
                user = self.require_auth()
                if not user:
                    return True
                conn = self.db()
                try:
                    if method == "GET":
                        self.json({"settings": _sales_billing_settings(conn),
                                   "templates": list(SALES_BILLING_TEMPLATES)})
                        return True
                    if method in ("PATCH", "PUT"):
                        _sales_require_permission(conn, user, "sales.billing_settings.manage")
                        data = real_body()
                        changes = {}
                        if "template" in data:
                            tpl = clean_str(data.get("template"), 20)
                            if tpl not in SALES_BILLING_TEMPLATES:
                                raise _SalesError(400, "template invalido")
                            set_setting(conn, "billing_template", tpl)
                            changes["template"] = tpl
                        if "color" in data:
                            color = clean_str(data.get("color"), 7)
                            if not re.match(r"^#[0-9a-fA-F]{6}$", color):
                                raise _SalesError(400, "color invalido (formato #RRGGBB)")
                            set_setting(conn, "billing_color", color.lower())
                            changes["color"] = color.lower()
                        if "show_logo" in data:
                            val = data.get("show_logo")
                            flag = val if type(val) is bool else str(val).strip().lower() in ("1", "true", "yes", "on")
                            set_setting(conn, "billing_show_logo", "1" if flag else "0")
                            changes["show_logo"] = flag
                        if "footer" in data:
                            set_setting(conn, "billing_footer", clean_str(data.get("footer"), 500))
                            changes["footer"] = clean_str(data.get("footer"), 500)
                        if "contact" in data:
                            set_setting(conn, "billing_contact", clean_str(data.get("contact"), 300))
                            changes["contact"] = clean_str(data.get("contact"), 300)
                        if "terms" in data:
                            set_setting(conn, "billing_terms", clean_str(data.get("terms"), 500))
                            changes["terms"] = clean_str(data.get("terms"), 500)
                        conn.commit()
                        self.audit("sales.billing_settings_update", "billing_settings", changes)
                        self.json({"settings": _sales_billing_settings(conn)})
                        return True
                    return False
                finally:
                    conn.close()

            if path == "/api/sales/permissions" and method == "GET":
                user = self.require_auth()
                if not user:
                    return True
                conn = self.db()
                try:
                    _sales_require_permission(conn, user, "sales.permissions.manage")
                    uid_f = qp("user_id")
                    if uid_f:
                        rows = conn.execute("SELECT * FROM sales_permission_grants WHERE user_id=? ORDER BY permission",
                                            (uid_f,)).fetchall()
                    else:
                        rows = conn.execute("SELECT * FROM sales_permission_grants ORDER BY user_id, permission LIMIT 2000").fetchall()
                    self.json({
                        "catalog": _sales_permission_catalog_public(),
                        "defaults": {"member": sorted(SALES_MEMBER_DEFAULT_PERMISSIONS),
                                     "admin": sorted(SALES_PERMISSION_SET)},
                        "overrides": [{"user_id": r["user_id"], "permission": r["permission"],
                                       "allowed": bool(r["allowed"]), "updated_by": r["updated_by"],
                                       "updated_at": r["updated_at"]} for r in rows]})
                finally:
                    conn.close()
                return True

            m_perm = re.match(r"^/api/sales/permissions/([A-Za-z0-9_]+)$", path)
            if m_perm and method in ("PATCH", "PUT"):
                target_uid = m_perm.group(1)
                user = self.require_auth()
                if not user:
                    return True
                data = real_body()
                raw = data.get("overrides", data)
                if not isinstance(raw, dict):
                    raise _SalesError(400, "overrides debe ser un objeto permiso->booleano")
                conn = self.db()
                try:
                    _sales_require_permission(conn, user, "sales.permissions.manage")
                    ts = _cat_now()
                    applied = {}
                    for perm, val in raw.items():
                        if perm not in SALES_PERMISSION_SET:
                            raise _SalesError(400, "permiso desconocido: %s" % perm)
                        if val is None:
                            conn.execute("DELETE FROM sales_permission_grants WHERE user_id=? AND permission=?",
                                         (target_uid, perm))
                            applied[perm] = None
                        else:
                            flag = 1 if (val is True or str(val).strip().lower() in ("1", "true", "yes", "on")) else 0
                            conn.execute(
                                "INSERT INTO sales_permission_grants (user_id,permission,allowed,updated_by,updated_at) "
                                "VALUES (?,?,?,?,?) ON CONFLICT(user_id,permission) DO UPDATE SET "
                                "allowed=excluded.allowed, updated_by=excluded.updated_by, updated_at=excluded.updated_at",
                                (target_uid, perm, flag, user["id"], ts))
                            applied[perm] = bool(flag)
                    conn.commit()
                    self.audit("sales.permissions_update", target_uid, {"overrides": applied})
                    rows = conn.execute("SELECT * FROM sales_permission_grants WHERE user_id=? ORDER BY permission",
                                        (target_uid,)).fetchall()
                    self.json({"user_id": target_uid, "overrides": [
                        {"permission": r["permission"], "allowed": bool(r["allowed"]),
                         "updated_by": r["updated_by"], "updated_at": r["updated_at"]} for r in rows]})
                    return True
                finally:
                    conn.close()

            # ---------------- secuencias fiscales (solo admin) ----------------
            if path == "/api/sales/fiscal-sequences":
                if method == "GET":
                    user = self.require_auth()
                    if not user:
                        return True
                    limit, offset = page_args()
                    st_f = qp("status").lower()
                    dt_f = qp("document_type").upper()
                    term = qp("q")
                    conn = self.db()
                    try:
                        where = []
                        params = []
                        if st_f:
                            where.append("status=?")
                            params.append(st_f)
                        if dt_f:
                            where.append("UPPER(document_type)=?")
                            params.append(dt_f)
                        if term:
                            like = "%" + term + "%"
                            where.append("(document_type LIKE ? COLLATE NOCASE OR prefix LIKE ? COLLATE NOCASE)")
                            params.extend([like, like])
                        wsql = (" WHERE " + " AND ".join(where)) if where else ""
                        total = conn.execute("SELECT COUNT(*) FROM fiscal_document_sequences" + wsql, params).fetchone()[0]
                        rows = conn.execute(
                            "SELECT * FROM fiscal_document_sequences" + wsql +
                            " ORDER BY document_type COLLATE NOCASE, range_start, id LIMIT ? OFFSET ?",
                            params + [limit, offset]).fetchall()
                        out = [_sales_sequence_public(r) for r in rows]
                        self.json({"sequences": out, "pagination": {"total": total, "limit": limit,
                                                                     "offset": offset, "has_more": offset + len(out) < total}})
                    finally:
                        conn.close()
                    return True
                if method == "POST":
                    user = self.require_auth()
                    if not user:
                        return True
                    data = real_body()
                    dtype = clean_str(data.get("document_type"), 20).upper()
                    if not re.match(r"^[A-Z0-9][A-Z0-9_-]{0,19}$", dtype):
                        raise _SalesError(400, "document_type invalido")
                    prefix = clean_str(data.get("prefix"), 20)
                    rs = data.get("range_start")
                    re_ = data.get("range_end")
                    if (isinstance(rs, bool) or isinstance(re_, bool)
                            or not isinstance(rs, int) or not isinstance(re_, int)
                            or rs < 1 or re_ < rs):
                        raise _SalesError(400, "rango de secuencia invalido (enteros range_start<=range_end)")
                    nn = data.get("next_number", rs)
                    if isinstance(nn, bool) or not isinstance(nn, int) or nn < rs or nn > re_:
                        raise _SalesError(400, "next_number invalido dentro del rango")
                    vf = _sales_date(data.get("valid_from"), field="valid_from")
                    vu = _sales_date(data.get("valid_until"), field="valid_until")
                    if vf and vu and vf > vu:
                        raise _SalesError(400, "valid_until no puede ser anterior a valid_from")
                    st = clean_str(data.get("status") or "active", 20).lower()
                    if st not in ("active", "inactive", "expired", "exhausted"):
                        raise _SalesError(400, "status de secuencia invalido")
                    def op(conn):
                        if conn.execute("SELECT 1 FROM fiscal_document_sequences WHERE document_type=? AND prefix=? AND range_start=?",
                                        (dtype, prefix, rs)).fetchone():
                            raise _SalesError(409, "ya existe una secuencia con ese tipo/prefijo/inicio", "sequence_duplicate")
                        sid = new_id("fseq_")
                        ts = _cat_now()
                        try:
                            conn.execute("INSERT INTO fiscal_document_sequences (id,document_type,prefix,next_number,"
                                         "range_start,range_end,valid_from,valid_until,status,created_by,created_at,updated_at) "
                                         "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                                         (sid, dtype, prefix, nn, rs, re_, vf, vu, st, user["id"], ts, ts))
                        except sqlite3.IntegrityError:
                            raise _SalesError(409, "secuencia fiscal duplicada", "sequence_duplicate")
                        return sid
                    sid = tx(op)
                    self.audit("sales.sequence_create", sid, {"document_type": dtype, "prefix": prefix,
                                                              "range_start": rs, "range_end": re_})
                    detail_response("sequence", lambda c, i: _sales_sequence_public(
                        c.execute("SELECT * FROM fiscal_document_sequences WHERE id=?", (i,)).fetchone()), sid, 201)
                    return True
                return False
            m = re.match(r"^/api/sales/fiscal-sequences/([A-Za-z0-9_]+)$", path)
            if m:
                sid = m.group(1)
                if method == "GET":
                    user = self.require_auth()
                    if not user:
                        return True
                    conn = self.db()
                    try:
                        row = conn.execute("SELECT * FROM fiscal_document_sequences WHERE id=?", (sid,)).fetchone()
                        if not row:
                            self.json({"error": "secuencia fiscal no encontrada"}, 404)
                            return True
                        self.json({"sequence": _sales_sequence_public(row)})
                    finally:
                        conn.close()
                    return True
                if method == "PATCH":
                    user = self.require_auth()
                    if not user:
                        return True
                    data = real_body()
                    def op(conn):
                        row = conn.execute("SELECT * FROM fiscal_document_sequences WHERE id=?", (sid,)).fetchone()
                        if not row:
                            raise _SalesError(404, "secuencia fiscal no encontrada")
                        prefix = clean_str(data.get("prefix", row["prefix"]), 20)
                        re_ = data.get("range_end", row["range_end"])
                        if isinstance(re_, bool) or not isinstance(re_, int) or re_ < row["range_start"] or re_ < row["next_number"] - 1:
                            raise _SalesError(400, "range_end invalido (no puede reducir numeros ya asignados)")
                        vf = _sales_date(data.get("valid_from", row["valid_from"]), field="valid_from")
                        vu = _sales_date(data.get("valid_until", row["valid_until"]), field="valid_until")
                        if vf and vu and vf > vu:
                            raise _SalesError(400, "valid_until no puede ser anterior a valid_from")
                        st = clean_str(data.get("status", row["status"]), 20).lower()
                        if st not in ("active", "inactive", "expired", "exhausted"):
                            raise _SalesError(400, "status de secuencia invalido")
                        try:
                            conn.execute("UPDATE fiscal_document_sequences SET prefix=?, range_end=?, "
                                         "valid_from=?, valid_until=?, status=?, updated_at=? WHERE id=?",
                                         (prefix, re_, vf, vu, st, _cat_now(), sid))
                        except sqlite3.IntegrityError:
                            raise _SalesError(409, "secuencia fiscal duplicada", "sequence_duplicate")
                        return _sales_sequence_public(conn.execute("SELECT * FROM fiscal_document_sequences WHERE id=?",
                                                                   (sid,)).fetchone())
                    res = tx(op)
                    self.audit("sales.sequence_update", sid, {"prefix": res["prefix"], "status": res["status"],
                                                              "range_end": res["range_end"]})
                    self.json({"sequence": res})
                    return True
                if method == "DELETE":
                    user = self.require_auth()
                    if not user:
                        return True
                    def op(conn):
                        if not conn.execute("SELECT 1 FROM fiscal_document_sequences WHERE id=?", (sid,)).fetchone():
                            raise _SalesError(404, "secuencia fiscal no encontrada")
                        if (conn.execute("SELECT 1 FROM sales_invoices WHERE fiscal_sequence_id=? LIMIT 1", (sid,)).fetchone()
                                or conn.execute("SELECT 1 FROM sales_credit_notes WHERE fiscal_sequence_id=? LIMIT 1", (sid,)).fetchone()):
                            raise _SalesError(409, "la secuencia tiene documentos emitidos: no se elimina (desactivala)",
                                              "sequence_in_use")
                        conn.execute("DELETE FROM fiscal_document_sequences WHERE id=?", (sid,))
                        return {"ok": True}
                    res = tx(op)
                    self.audit("sales.sequence_delete", sid, {})
                    self.json(res)
                    return True
                return False

            # ---------------- cotizaciones ----------------
            if path == "/api/sales/quotes":
                if method == "GET":
                    user = self.require_auth()
                    if not user:
                        return True
                    limit, offset = page_args()
                    st_f = qp("status").lower()
                    if st_f and st_f not in ("draft", "sent", "accepted", "rejected", "expired", "converted", "cancelled"):
                        raise _SalesError(400, "status invalido")
                    contact_f = qp("contact_id")
                    term = qp("q")
                    dfrom = _sales_date(qp("from"), field="from") if qp("from") else ""
                    dto = _sales_date(qp("to"), field="to") if qp("to") else ""
                    conn = self.db()
                    try:
                        where = []
                        params = []
                        if st_f:
                            where.append("q.status=?")
                            params.append(st_f)
                        if contact_f:
                            where.append("q.contact_id=?")
                            params.append(contact_f)
                        if term:
                            like = "%" + term + "%"
                            where.append("(q.number LIKE ? COLLATE NOCASE OR c.name LIKE ? COLLATE NOCASE)")
                            params.extend([like, like])
                        if dfrom:
                            where.append("q.issue_date >= ?")
                            params.append(dfrom)
                        if dto:
                            where.append("q.issue_date <= ?")
                            params.append(dto)
                        wsql = (" WHERE " + " AND ".join(where)) if where else ""
                        base_from = " FROM sales_quotes q LEFT JOIN contacts c ON c.id=q.contact_id "
                        total = conn.execute("SELECT COUNT(*)" + base_from + wsql, params).fetchone()[0]
                        rows = conn.execute("SELECT q.*, c.name AS contact_name" + base_from + wsql +
                                            " ORDER BY q.issue_date DESC, q.created_at DESC, q.rowid DESC LIMIT ? OFFSET ?",
                                            params + [limit, offset]).fetchall()
                        out = [_sales_quote_public(r) for r in rows]
                        self.json({"quotes": out, "pagination": {"total": total, "limit": limit,
                                                                  "offset": offset, "has_more": offset + len(out) < total}})
                    finally:
                        conn.close()
                    return True
                if method == "POST":
                    user = self.require_auth()
                    if not user:
                        return True
                    data = real_body()
                    def op(conn):
                        contact_id = clean_str(data.get("contact_id"), 64)
                        _contacts_service_client(conn, contact_id, require_client=True, require_active=True)
                        issue_date = _sales_date(data.get("issue_date") or _sales_today(), required=True,
                                                 field="issue_date")
                        exp_date = _sales_date(data.get("expiration_date"), field="expiration_date")
                        if exp_date and exp_date < issue_date:
                            raise _SalesError(400, "expiration_date no puede ser anterior a issue_date")
                        currency = _sales_currency(conn, data.get("currency"))
                        notes = clean_str(data.get("notes"), 1000)
                        lines = _sales_parse_lines(conn, data.get("lines"), allow_manual=False)
                        subtotal, discount, tax, grand = _sales_calc_totals(lines)
                        ts = _cat_now()
                        qid = new_id("sq_")
                        number = _sales_next_number(conn, "sales_quotes", "COT-")
                        try:
                            conn.execute(
                                "INSERT INTO sales_quotes (id,number,contact_id,issue_date,expiration_date,status,"
                                "currency,subtotal_cents,discount_total_cents,tax_total_cents,grand_total_cents,"
                                "notes,created_by,created_at,updated_at) "
                                "VALUES (?,?,?,?,?,'draft',?,?,?,?,?,?,?,?,?)",
                                (qid, number, contact_id, issue_date, exp_date, currency, subtotal, discount,
                                 tax, grand, notes, user["id"], ts, ts))
                        except sqlite3.IntegrityError:
                            raise _SalesError(409, "conflicto generando numero de cotizacion", "number_conflict")
                        _sales_insert_lines(conn, "sales_quote_lines", "quote_id", qid, lines, ts)
                        return qid
                    qid = tx(op)
                    self.audit("sales.quote_create", qid, {"contact_id": data.get("contact_id")})
                    detail_response("quote", _sales_quote_detail, qid, 201)
                    return True
                return False
            m = re.match(r"^/api/sales/quotes/([A-Za-z0-9_]+)$", path)
            if m:
                qid = m.group(1)
                if method == "GET":
                    user = self.require_auth()
                    if not user:
                        return True
                    conn = self.db()
                    try:
                        d = _sales_quote_detail(conn, qid)
                        if not d:
                            self.json({"error": "cotizacion no encontrada"}, 404)
                            return True
                        self.json({"quote": d})
                    finally:
                        conn.close()
                    return True
                if method == "PATCH":
                    user = self.require_auth()
                    if not user:
                        return True
                    data = real_body()
                    def op(conn):
                        row = conn.execute("SELECT * FROM sales_quotes WHERE id=?", (qid,)).fetchone()
                        if not row:
                            raise _SalesError(404, "cotizacion no encontrada")
                        if row["status"] != "draft":
                            raise _SalesError(409, "solo se edita una cotizacion en borrador", "only_draft")
                        base = clean_str(data.get("base_updated_at"), 40)
                        if base and base != row["updated_at"]:
                            raise _SalesError(409, "conflicto: la cotizacion cambio en el servidor", "conflict",
                                              {"current": _sales_quote_public(row)})
                        contact_id = clean_str(data.get("contact_id", row["contact_id"]), 64)
                        if contact_id != row["contact_id"]:
                            _contacts_service_client(conn, contact_id, require_client=True, require_active=True)
                        issue_date = _sales_date(data.get("issue_date", row["issue_date"]), required=True,
                                                 field="issue_date")
                        exp_date = _sales_date(data.get("expiration_date", row["expiration_date"]),
                                               field="expiration_date")
                        if exp_date and exp_date < issue_date:
                            raise _SalesError(400, "expiration_date no puede ser anterior a issue_date")
                        currency = _sales_currency(conn, data.get("currency", row["currency"]))
                        notes = clean_str(data.get("notes", row["notes"]), 1000)
                        ts = _cat_now()
                        conn.execute("UPDATE sales_quotes SET contact_id=?, issue_date=?, expiration_date=?, "
                                     "currency=?, notes=?, updated_at=? WHERE id=?",
                                     (contact_id, issue_date, exp_date, currency, notes, ts, qid))
                        if "lines" in data:
                            lines = _sales_parse_lines(conn, data.get("lines"), allow_manual=False)
                            conn.execute("DELETE FROM sales_quote_lines WHERE quote_id=?", (qid,))
                            _sales_insert_lines(conn, "sales_quote_lines", "quote_id", qid, lines, ts)
                            _sales_update_totals(conn, "sales_quotes", qid, lines, ts)
                        return qid
                    tx(op)
                    self.audit("sales.quote_update", qid, {})
                    detail_response("quote", _sales_quote_detail, qid)
                    return True
                if method == "DELETE":
                    user = self.require_auth()
                    if not user:
                        return True
                    def op(conn):
                        row = conn.execute("SELECT * FROM sales_quotes WHERE id=?", (qid,)).fetchone()
                        if not row:
                            raise _SalesError(404, "cotizacion no encontrada")
                        if row["status"] != "draft":
                            raise _SalesError(409, "solo se elimina una cotizacion en borrador (usa cancelar)", "only_draft")
                        conn.execute("DELETE FROM sales_quotes WHERE id=?", (qid,))
                        return {"ok": True}
                    res = tx(op)
                    self.audit("sales.quote_delete", qid, {})
                    self.json(res)
                    return True
                return False
            m = re.match(r"^/api/sales/quotes/([A-Za-z0-9_]+)/status$", path)
            if m and method == "POST":
                qid = m.group(1)
                user = self.require_auth()
                if not user:
                    return True
                data = real_body()
                target = clean_str(data.get("status"), 20).lower()
                transitions = {"draft": {"sent", "cancelled"},
                               "sent": {"accepted", "rejected", "expired", "cancelled"},
                               "accepted": {"cancelled", "expired"},
                               "rejected": set(), "expired": set(), "converted": set(), "cancelled": set()}
                def op(conn):
                    row = conn.execute("SELECT * FROM sales_quotes WHERE id=?", (qid,)).fetchone()
                    if not row:
                        raise _SalesError(404, "cotizacion no encontrada")
                    cur = row["status"]
                    if target == cur:
                        return qid
                    if target not in transitions.get(cur, set()):
                        raise _SalesError(409, "transicion de estado invalida: %s -> %s" % (cur, target),
                                          "invalid_transition")
                    conn.execute("UPDATE sales_quotes SET status=?, updated_at=? WHERE id=?",
                                 (target, _cat_now(), qid))
                    return qid
                tx(op)
                self.audit("sales.quote_status", qid, {"status": target})
                detail_response("quote", _sales_quote_detail, qid)
                return True
            m = re.match(r"^/api/sales/quotes/([A-Za-z0-9_]+)/convert$", path)
            if m and method == "POST":
                qid = m.group(1)
                user = self.require_auth()
                if not user:
                    return True
                data = real_body(required=False)
                def op(conn):
                    row = conn.execute("SELECT * FROM sales_quotes WHERE id=?", (qid,)).fetchone()
                    if not row:
                        raise _SalesError(404, "cotizacion no encontrada")
                    if row["status"] == "converted" or conn.execute(
                            "SELECT 1 FROM sales_orders WHERE quote_id=?", (qid,)).fetchone():
                        raise _SalesError(409, "la cotizacion ya fue convertida", "already_converted")
                    if row["status"] != "accepted":
                        raise _SalesError(409, "solo una cotizacion aceptada puede convertirse a pedido",
                                          "quote_not_accepted")
                    expired = bool(row["expiration_date"] and row["expiration_date"] < _sales_today())
                    if expired:
                        auth_exp = data.get("authorize_expired", False)
                        if type(auth_exp) is not bool:
                            raise _SalesError(400, "authorize_expired debe ser booleano")
                        if not (auth_exp and _org_is_bypass(user)):
                            raise _SalesError(409, "la cotizacion esta vencida; requiere autorizacion explicita de administrador",
                                              "quote_expired")
                    branch_id = clean_str(data.get("branch_id"), 64)
                    if not branch_id:
                        dbr = conn.execute("SELECT id FROM branches WHERE is_default=1 LIMIT 1").fetchone()
                        branch_id = dbr["id"] if dbr else ""
                    _sales_branch_or_error(conn, user, branch_id)
                    issue_date = _sales_date(data.get("issue_date") or _sales_today(), required=True,
                                             field="issue_date")
                    exp_delivery = _sales_date(data.get("expected_delivery_date"), field="expected_delivery_date")
                    notes = clean_str(data.get("notes", row["notes"]), 1000)
                    ts = _cat_now()
                    oid = new_id("so_")
                    number = _sales_next_number(conn, "sales_orders", "PED-")
                    try:
                        conn.execute(
                            "INSERT INTO sales_orders (id,number,contact_id,quote_id,branch_id,issue_date,"
                            "expected_delivery_date,status,currency,subtotal_cents,discount_total_cents,"
                            "tax_total_cents,grand_total_cents,notes,created_by,created_at,updated_at) "
                            "VALUES (?,?,?,?,?,?,?,'draft',?,?,?,?,?,?,?,?,?)",
                            (oid, number, row["contact_id"], qid, branch_id, issue_date, exp_delivery,
                             row["currency"], row["subtotal_cents"], row["discount_total_cents"],
                             row["tax_total_cents"], row["grand_total_cents"], notes, user["id"], ts, ts))
                    except sqlite3.IntegrityError:
                        raise _SalesError(409, "la cotizacion ya fue convertida", "already_converted")
                    qlines = conn.execute("SELECT * FROM sales_quote_lines WHERE quote_id=? ORDER BY position, id",
                                          (qid,)).fetchall()
                    for pos, ln in enumerate(qlines):
                        conn.execute(
                            "INSERT INTO sales_order_lines (id,order_id,product_id,variant_id,description_snapshot,"
                            "sku_snapshot,quantity,unit_price_cents,discount_amount_cents,tax_rate,"
                            "tax_amount_cents,line_total_cents,invoiced_quantity,returned_quantity,"
                            "dispatched_quantity,position,created_at,updated_at) "
                            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                            (new_id("soln_"), oid, ln["product_id"], ln["variant_id"], ln["description_snapshot"],
                             ln["sku_snapshot"], ln["quantity"], ln["unit_price_cents"],
                             ln["discount_amount_cents"], ln["tax_rate"], ln["tax_amount_cents"],
                             ln["line_total_cents"], "0", "0", "0", pos, ts, ts))
                    conn.execute("UPDATE sales_quotes SET status='converted', updated_at=? WHERE id=?", (ts, qid))
                    return oid
                oid = tx(op)
                self.audit("sales.quote_convert", qid, {"order_id": oid})
                detail_response("order", _sales_order_detail, oid, 201)
                return True

            # ---------------- pedidos ----------------
            if path == "/api/sales/orders":
                if method == "GET":
                    user = self.require_auth()
                    if not user:
                        return True
                    limit, offset = page_args()
                    branch_f = qp("branch_id")
                    st_f = qp("status").lower()
                    if st_f and st_f not in ("draft", "confirmed", "partially_fulfilled", "fulfilled",
                                             "partially_invoiced", "invoiced", "cancelled"):
                        raise _SalesError(400, "status invalido")
                    contact_f = qp("contact_id")
                    quote_f = qp("quote_id")
                    term = qp("q")
                    dfrom = _sales_date(qp("from"), field="from") if qp("from") else ""
                    dto = _sales_date(qp("to"), field="to") if qp("to") else ""
                    conn = self.db()
                    try:
                        allowed = _sales_branch_ids(conn, user)
                        if branch_f:
                            _sales_branch_or_error(conn, user, branch_f)
                            allowed = [branch_f] if branch_f in allowed else []
                        if not allowed:
                            self.json({"orders": [], "pagination": {"total": 0, "limit": limit,
                                                                     "offset": offset, "has_more": False}})
                            return True
                        marks = ",".join("?" * len(allowed))
                        where = ["o.branch_id IN (%s)" % marks]
                        params = list(allowed)
                        if st_f:
                            where.append("o.status=?")
                            params.append(st_f)
                        if contact_f:
                            where.append("o.contact_id=?")
                            params.append(contact_f)
                        if quote_f:
                            where.append("o.quote_id=?")
                            params.append(quote_f)
                        if term:
                            like = "%" + term + "%"
                            where.append("(o.number LIKE ? COLLATE NOCASE OR c.name LIKE ? COLLATE NOCASE)")
                            params.extend([like, like])
                        if dfrom:
                            where.append("o.issue_date>=?")
                            params.append(dfrom)
                        if dto:
                            where.append("o.issue_date<=?")
                            params.append(dto)
                        wsql = " WHERE " + " AND ".join(where)
                        base_from = (" FROM sales_orders o LEFT JOIN contacts c ON c.id=o.contact_id "
                                     "LEFT JOIN branches b ON b.id=o.branch_id ")
                        total = conn.execute("SELECT COUNT(*)" + base_from + wsql, params).fetchone()[0]
                        rows = conn.execute("SELECT o.*, c.name AS contact_name, b.name AS branch_name" +
                                            base_from + wsql +
                                            " ORDER BY o.issue_date DESC, o.created_at DESC, o.rowid DESC LIMIT ? OFFSET ?",
                                            params + [limit, offset]).fetchall()
                        out = [_sales_order_public(r) for r in rows]
                        self.json({"orders": out, "pagination": {"total": total, "limit": limit,
                                                                  "offset": offset, "has_more": offset + len(out) < total}})
                    finally:
                        conn.close()
                    return True
                if method == "POST":
                    user = self.require_auth()
                    if not user:
                        return True
                    data = real_body()
                    def op(conn):
                        contact_id = clean_str(data.get("contact_id"), 64)
                        _contacts_service_client(conn, contact_id, require_client=True, require_active=True)
                        branch_id = clean_str(data.get("branch_id"), 64)
                        if not branch_id:
                            dbr = conn.execute("SELECT id FROM branches WHERE is_default=1 LIMIT 1").fetchone()
                            branch_id = dbr["id"] if dbr else ""
                        _sales_branch_or_error(conn, user, branch_id)
                        issue_date = _sales_date(data.get("issue_date") or _sales_today(), required=True,
                                                 field="issue_date")
                        exp_delivery = _sales_date(data.get("expected_delivery_date"), field="expected_delivery_date")
                        currency = _sales_currency(conn, data.get("currency"))
                        notes = clean_str(data.get("notes"), 1000)
                        lines = _sales_parse_lines(conn, data.get("lines"), allow_manual=False)
                        subtotal, discount, tax, grand = _sales_calc_totals(lines)
                        ts = _cat_now()
                        oid = new_id("so_")
                        number = _sales_next_number(conn, "sales_orders", "PED-")
                        try:
                            conn.execute(
                                "INSERT INTO sales_orders (id,number,contact_id,quote_id,branch_id,issue_date,"
                                "expected_delivery_date,status,currency,subtotal_cents,discount_total_cents,"
                                "tax_total_cents,grand_total_cents,notes,created_by,created_at,updated_at) "
                                "VALUES (?,?,?,NULL,?,?,?,'draft',?,?,?,?,?,?,?,?,?)",
                                (oid, number, contact_id, branch_id, issue_date, exp_delivery, currency,
                                 subtotal, discount, tax, grand, notes, user["id"], ts, ts))
                        except sqlite3.IntegrityError:
                            raise _SalesError(409, "conflicto generando numero de pedido", "number_conflict")
                        _sales_insert_lines(conn, "sales_order_lines", "order_id", oid, lines, ts)
                        return oid
                    oid = tx(op)
                    self.audit("sales.order_create", oid, {"contact_id": data.get("contact_id"),
                                                           "branch_id": data.get("branch_id")})
                    detail_response("order", _sales_order_detail, oid, 201)
                    return True
                return False
            m = re.match(r"^/api/sales/orders/([A-Za-z0-9_]+)$", path)
            if m:
                oid = m.group(1)
                if method == "GET":
                    user = self.require_auth()
                    if not user:
                        return True
                    conn = self.db()
                    try:
                        row = conn.execute("SELECT * FROM sales_orders WHERE id=?", (oid,)).fetchone()
                        if not row:
                            self.json({"error": "pedido no encontrado"}, 404)
                            return True
                        _sales_branch_or_error(conn, user, row["branch_id"])
                        self.json({"order": _sales_order_detail(conn, oid)})
                    finally:
                        conn.close()
                    return True
                if method == "PATCH":
                    user = self.require_auth()
                    if not user:
                        return True
                    data = real_body()
                    def op(conn):
                        row = conn.execute("SELECT * FROM sales_orders WHERE id=?", (oid,)).fetchone()
                        if not row:
                            raise _SalesError(404, "pedido no encontrado")
                        _sales_branch_or_error(conn, user, row["branch_id"])
                        if row["status"] != "draft":
                            raise _SalesError(409, "solo se edita un pedido en borrador; usa operaciones explicitas",
                                              "only_draft")
                        base = clean_str(data.get("base_updated_at"), 40)
                        if base and base != row["updated_at"]:
                            raise _SalesError(409, "conflicto: el pedido cambio en el servidor", "conflict",
                                              {"current": _sales_order_public(row)})
                        contact_id = clean_str(data.get("contact_id", row["contact_id"]), 64)
                        if contact_id != row["contact_id"]:
                            _contacts_service_client(conn, contact_id, require_client=True, require_active=True)
                        branch_id = clean_str(data.get("branch_id", row["branch_id"]), 64)
                        if branch_id != row["branch_id"]:
                            _sales_branch_or_error(conn, user, branch_id)
                        issue_date = _sales_date(data.get("issue_date", row["issue_date"]), required=True,
                                                 field="issue_date")
                        exp_delivery = _sales_date(data.get("expected_delivery_date", row["expected_delivery_date"]),
                                                   field="expected_delivery_date")
                        currency = _sales_currency(conn, data.get("currency", row["currency"]))
                        notes = clean_str(data.get("notes", row["notes"]), 1000)
                        ts = _cat_now()
                        conn.execute("UPDATE sales_orders SET contact_id=?, branch_id=?, issue_date=?, "
                                     "expected_delivery_date=?, currency=?, notes=?, updated_at=? WHERE id=?",
                                     (contact_id, branch_id, issue_date, exp_delivery, currency, notes, ts, oid))
                        if "lines" in data:
                            lines = _sales_parse_lines(conn, data.get("lines"), allow_manual=False)
                            conn.execute("DELETE FROM sales_order_lines WHERE order_id=?", (oid,))
                            _sales_insert_lines(conn, "sales_order_lines", "order_id", oid, lines, ts)
                            _sales_update_totals(conn, "sales_orders", oid, lines, ts)
                        return oid
                    tx(op)
                    self.audit("sales.order_update", oid, {})
                    detail_response("order", _sales_order_detail, oid)
                    return True
                if method == "DELETE":
                    user = self.require_auth()
                    if not user:
                        return True
                    def op(conn):
                        row = conn.execute("SELECT * FROM sales_orders WHERE id=?", (oid,)).fetchone()
                        if not row:
                            raise _SalesError(404, "pedido no encontrado")
                        _sales_branch_or_error(conn, user, row["branch_id"])
                        if row["status"] != "draft":
                            raise _SalesError(409, "solo se elimina un pedido en borrador (usa cancelar)", "only_draft")
                        conn.execute("DELETE FROM sales_orders WHERE id=?", (oid,))
                        return {"ok": True}
                    res = tx(op)
                    self.audit("sales.order_delete", oid, {})
                    self.json(res)
                    return True
                return False
            m = re.match(r"^/api/sales/orders/([A-Za-z0-9_]+)/confirm$", path)
            if m and method == "POST":
                oid = m.group(1)
                user = self.require_auth()
                if not user:
                    return True
                data = real_body(required=False)
                def op(conn):
                    row = conn.execute("SELECT * FROM sales_orders WHERE id=?", (oid,)).fetchone()
                    if not row:
                        raise _SalesError(404, "pedido no encontrado")
                    _sales_branch_or_error(conn, user, row["branch_id"])
                    idem = clean_str(data.get("idempotency_key"), 80)
                    if row["status"] != "draft":
                        if row["status"] == "confirmed" and idem and idem == row["confirm_idempotency_key"]:
                            return oid, True
                        raise _SalesError(409, "el pedido ya no esta en borrador (estado: %s)" % row["status"],
                                          "order_not_draft")
                    if idem and conn.execute("SELECT 1 FROM sales_orders WHERE confirm_idempotency_key=? AND id<>?",
                                             (idem, oid)).fetchone():
                        raise _SalesError(409, "clave de idempotencia usada en otro pedido", "idempotency_conflict")
                    _contacts_service_client(conn, row["contact_id"], require_client=True, require_active=True)
                    lines = conn.execute("SELECT * FROM sales_order_lines WHERE order_id=? ORDER BY position, id",
                                         (oid,)).fetchall()
                    if not lines:
                        raise _SalesError(400, "el pedido no tiene lineas")
                    ctxs = []
                    for ln in lines:
                        ctx = _products_service_line_context(conn, ln["product_id"], ln["variant_id"],
                                                             active_required=True)
                        ctxs.append((ln, ctx))
                    reserve = data.get("reserve_stock", False)
                    if type(reserve) is not bool:
                        raise _SalesError(400, "reserve_stock debe ser booleano (true/false)")
                    ts = _cat_now()
                    if reserve:
                        warehouse_id = clean_str(data.get("warehouse_id"), 64)
                        if not warehouse_id:
                            raise _SalesError(400, "warehouse_id requerido para reservar existencias")
                        wh = _inv_warehouse_or_error(conn, user, warehouse_id)
                        if wh["branch_id"] != row["branch_id"]:
                            raise _SalesError(400, "el almacen no pertenece a la sucursal del pedido")
                        location_id = clean_str(data.get("location_id"), 64) or None
                        _inv_location_or_error(conn, location_id, warehouse_id)
                        for ln, ctx in ctxs:
                            if ctx["product_type"] != "product":
                                continue
                            rid = _inventory_service_reserve(
                                conn, user, ln["variant_id"], warehouse_id, location_id,
                                _inv_dec(ln["quantity"]),
                                "Reserva pedido %s" % row["number"], "sales_order", oid)
                            conn.execute(
                                "INSERT INTO sales_order_reservations (id,order_id,order_line_id,reservation_id,"
                                "warehouse_id,location_id,quantity,status,created_by,created_at,updated_at) "
                                "VALUES (?,?,?,?,?,?,?,'active',?,?,?)",
                                (new_id("sor_"), oid, ln["id"], rid, warehouse_id, location_id,
                                 ln["quantity"], user["id"], ts, ts))
                    conn.execute("UPDATE sales_orders SET status='confirmed', confirm_idempotency_key=?, "
                                 "updated_at=? WHERE id=?", (idem, ts, oid))
                    return oid, False
                oid_res, replay = tx(op)
                if not replay:
                    self.audit("sales.order_confirm", oid, {"reserve_stock": bool(data.get("reserve_stock"))})
                detail_response("order", _sales_order_detail, oid_res)
                return True
            m = re.match(r"^/api/sales/orders/([A-Za-z0-9_]+)/cancel$", path)
            if m and method == "POST":
                oid = m.group(1)
                user = self.require_auth()
                if not user:
                    return True
                data = real_body(required=False)
                def op(conn):
                    row = conn.execute("SELECT * FROM sales_orders WHERE id=?", (oid,)).fetchone()
                    if not row:
                        raise _SalesError(404, "pedido no encontrado")
                    _sales_branch_or_error(conn, user, row["branch_id"])
                    if row["status"] == "cancelled":
                        return oid
                    if row["status"] not in ("draft", "confirmed"):
                        raise _SalesError(409, "no se cancela un pedido con operaciones posteriores incompatibles",
                                          "order_not_cancellable")
                    if (conn.execute("SELECT 1 FROM sales_invoices WHERE sales_order_id=? LIMIT 1", (oid,)).fetchone()
                            or conn.execute("SELECT 1 FROM sales_dispatches WHERE sales_order_id=? LIMIT 1", (oid,)).fetchone()):
                        raise _SalesError(409, "el pedido tiene facturas o despachos: no se cancela sin procedimiento explicito",
                                          "order_has_operations")
                    for ln in conn.execute("SELECT * FROM sales_order_lines WHERE order_id=?", (oid,)).fetchall():
                        if (_inv_dec(ln["invoiced_quantity"]) > 0 or _inv_dec(ln["dispatched_quantity"]) > 0
                                or _inv_dec(ln["returned_quantity"]) > 0):
                            raise _SalesError(409, "el pedido tiene cantidades facturadas/despachadas/devueltas: no se cancela",
                                              "order_has_operations")
                    ts = _cat_now()
                    for rr in conn.execute("SELECT * FROM sales_order_reservations WHERE order_id=? AND status='active'",
                                           (oid,)).fetchall():
                        try:
                            _inventory_service_release_reservation(conn, rr["reservation_id"])
                        except _InvError as e:
                            if e.code != "reservation_not_active":
                                raise
                        conn.execute("UPDATE sales_order_reservations SET status='released', updated_at=? WHERE id=?",
                                     (ts, rr["id"]))
                    reason = clean_str(data.get("reason"), 300)
                    conn.execute("UPDATE sales_orders SET status='cancelled', cancel_reason=?, cancelled_at=?, "
                                 "updated_at=? WHERE id=?", (reason, ts, ts, oid))
                    return oid
                tx(op)
                self.audit("sales.order_cancel", oid, {"reason": clean_str(data.get("reason"), 300)})
                detail_response("order", _sales_order_detail, oid)
                return True

            # ---------------- despachos ----------------
            if path == "/api/sales/dispatches":
                if method == "GET":
                    user = self.require_auth()
                    if not user:
                        return True
                    limit, offset = page_args()
                    order_f = qp("order_id")
                    branch_f = qp("branch_id")
                    conn = self.db()
                    try:
                        allowed = _sales_branch_ids(conn, user)
                        if branch_f:
                            _sales_branch_or_error(conn, user, branch_f)
                            allowed = [branch_f] if branch_f in allowed else []
                        if not allowed:
                            self.json({"dispatches": [], "pagination": {"total": 0, "limit": limit,
                                                                         "offset": offset, "has_more": False}})
                            return True
                        marks = ",".join("?" * len(allowed))
                        where = ["d.branch_id IN (%s)" % marks]
                        params = list(allowed)
                        if order_f:
                            where.append("d.sales_order_id=?")
                            params.append(order_f)
                        wsql = " WHERE " + " AND ".join(where)
                        base_from = (" FROM sales_dispatches d JOIN sales_orders o ON o.id=d.sales_order_id "
                                     "JOIN warehouses w ON w.id=d.warehouse_id JOIN branches b ON b.id=d.branch_id "
                                     "LEFT JOIN warehouse_locations l ON l.id=d.location_id ")
                        total = conn.execute("SELECT COUNT(*)" + base_from + wsql, params).fetchone()[0]
                        rows = conn.execute(
                            "SELECT d.*, o.number AS order_number, w.name AS warehouse_name, b.name AS branch_name, "
                            "l.name AS location_name" + base_from + wsql +
                            " ORDER BY d.dispatch_date DESC, d.created_at DESC, d.rowid DESC LIMIT ? OFFSET ?",
                            params + [limit, offset]).fetchall()
                        out = [_sales_dispatch_public(r) for r in rows]
                        self.json({"dispatches": out, "pagination": {"total": total, "limit": limit,
                                                                      "offset": offset, "has_more": offset + len(out) < total}})
                    finally:
                        conn.close()
                    return True
                if method == "POST":
                    user = self.require_auth()
                    if not user:
                        return True
                    data = real_body()
                    order_id = clean_str(data.get("sales_order_id", data.get("order_id")), 64)
                    if not order_id:
                        raise _SalesError(400, "sales_order_id requerido")
                    did, replay = tx(lambda conn: _sales_dispatch_order_tx(conn, user, order_id, data))
                    if not replay:
                        self.audit("sales.order_dispatch", did, {"order_id": order_id})
                    detail_response("dispatch", _sales_dispatch_detail, did, 200 if replay else 201)
                    return True
                return False
            m = re.match(r"^/api/sales/dispatches/([A-Za-z0-9_]+)$", path)
            if m and method == "GET":
                did = m.group(1)
                user = self.require_auth()
                if not user:
                    return True
                conn = self.db()
                try:
                    row = conn.execute("SELECT * FROM sales_dispatches WHERE id=?", (did,)).fetchone()
                    if not row:
                        self.json({"error": "despacho no encontrado"}, 404)
                        return True
                    _sales_branch_or_error(conn, user, row["branch_id"])
                    self.json({"dispatch": _sales_dispatch_detail(conn, did)})
                finally:
                    conn.close()
                return True
            m = re.match(r"^/api/sales/orders/([A-Za-z0-9_]+)/dispatch$", path)
            if m and method == "POST":
                oid = m.group(1)
                user = self.require_auth()
                if not user:
                    return True
                data = real_body()
                did, replay = tx(lambda conn: _sales_dispatch_order_tx(conn, user, oid, data))
                if not replay:
                    self.audit("sales.order_dispatch", did, {"order_id": oid})
                detail_response("dispatch", _sales_dispatch_detail, did, 200 if replay else 201)
                return True

            # ---------------- facturacion pendiente (pedidos y entregas) ----------------
            if path == "/api/sales/pending-billing" and method == "GET":
                user = self.require_auth()
                if not user:
                    return True
                limit, offset = page_args()
                src_f = qp("source").lower()
                if src_f and src_f not in ("order", "delivery", "order", "dispatch"):
                    raise _SalesError(400, "source invalido")
                if src_f == "dispatch":
                    src_f = "delivery"
                contact_f = qp("contact_id")
                term = qp("q").lower()
                conn = self.db()
                try:
                    _sales_require_permission(conn, user, "sales.invoices.view")
                    allowed = _sales_branch_ids(conn, user)
                    if not allowed:
                        self.json({"items": [], "pagination": {"total": 0, "limit": limit,
                                                               "offset": offset, "has_more": False}})
                        return True
                    marks = ",".join("?" * len(allowed))
                    items = []
                    if src_f in ("", "order"):
                        o_where = ["o.branch_id IN (%s)" % marks, "o.status NOT IN ('draft','cancelled')"]
                        o_params = list(allowed)
                        if contact_f:
                            o_where.append("o.contact_id=?")
                            o_params.append(contact_f)
                        if term:
                            like = "%" + term + "%"
                            o_where.append("(o.number LIKE ? COLLATE NOCASE OR c.name LIKE ? COLLATE NOCASE)")
                            o_params.extend([like, like])
                        orders = conn.execute(
                            "SELECT o.*, c.name AS contact_name FROM sales_orders o "
                            "LEFT JOIN contacts c ON c.id=o.contact_id WHERE " + " AND ".join(o_where) +
                            " ORDER BY o.issue_date DESC, o.created_at DESC, o.rowid DESC LIMIT 500",
                            o_params).fetchall()
                        for o in orders:
                            olines = conn.execute(
                                "SELECT * FROM sales_order_lines WHERE order_id=? ORDER BY position, id",
                                (o["id"],)).fetchall()
                            out_lines = []
                            est_sub = est_tax = est_total = 0
                            for ol in olines:
                                total_qty = _inv_dec(ol["quantity"])
                                rem = total_qty - _inv_dec(ol["invoiced_quantity"])
                                if rem <= 0:
                                    continue
                                rate = _sales_tax_rate(ol["tax_rate"])
                                disc = ol["discount_amount_cents"] if rem == total_qty else _sales_round_cents(
                                    Decimal(ol["discount_amount_cents"]) * rem / total_qty)
                                gross, disc, tax, total_line = _sales_calc_line(rem, ol["unit_price_cents"], disc, rate)
                                out_lines.append({
                                    "order_line_id": ol["id"], "product_id": ol["product_id"],
                                    "variant_id": ol["variant_id"],
                                    "description_snapshot": ol["description_snapshot"],
                                    "sku_snapshot": ol["sku_snapshot"] or "",
                                    "quantity_pending": _inv_str(rem),
                                    "unit_price_cents": ol["unit_price_cents"],
                                    "discount_amount_cents": disc,
                                    "tax_rate": ol["tax_rate"],
                                    "tax_amount_cents": tax,
                                    "line_total_cents": total_line})
                                est_sub += gross
                                est_tax += tax
                                est_total += total_line
                            if out_lines:
                                items.append({
                                    "source_type": "order", "source_id": o["id"], "number": o["number"],
                                    "order_number": o["number"], "order_id": o["id"],
                                    "contact_id": o["contact_id"], "contact_name": o["contact_name"] or "",
                                    "date": o["issue_date"], "branch_id": o["branch_id"],
                                    "status": o["status"], "currency": o["currency"],
                                    "notes": o["notes"] or "", "lines": out_lines,
                                    "estimated_subtotal_cents": est_sub,
                                    "estimated_tax_cents": est_tax,
                                    "estimated_total_cents": est_total})
                    if src_f in ("", "delivery"):
                        d_where = ["d.branch_id IN (%s)" % marks]
                        d_params = list(allowed)
                        if contact_f:
                            d_where.append("o.contact_id=?")
                            d_params.append(contact_f)
                        if term:
                            like = "%" + term + "%"
                            d_where.append("(d.number LIKE ? COLLATE NOCASE OR o.number LIKE ? COLLATE NOCASE "
                                           "OR c.name LIKE ? COLLATE NOCASE)")
                            d_params.extend([like, like, like])
                        dispatches = conn.execute(
                            "SELECT d.*, o.number AS order_number, o.contact_id, o.currency, "
                            "o.status AS order_status, c.name AS contact_name "
                            "FROM sales_dispatches d JOIN sales_orders o ON o.id=d.sales_order_id "
                            "LEFT JOIN contacts c ON c.id=o.contact_id WHERE " + " AND ".join(d_where) +
                            " ORDER BY d.dispatch_date DESC, d.created_at DESC, d.rowid DESC LIMIT 500",
                            d_params).fetchall()
                        for d in dispatches:
                            dl_rows = conn.execute(
                                "SELECT dl.*, ol.quantity AS ol_qty, ol.invoiced_quantity AS ol_inv, "
                                "ol.description_snapshot, ol.sku_snapshot, ol.unit_price_cents, "
                                "ol.discount_amount_cents, ol.tax_rate, ol.product_id, ol.variant_id "
                                "FROM sales_dispatch_lines dl JOIN sales_order_lines ol ON ol.id=dl.sales_order_line_id "
                                "WHERE dl.dispatch_id=? ORDER BY dl.rowid", (d["id"],)).fetchall()
                            out_lines = []
                            est_sub = est_tax = est_total = 0
                            for dl in dl_rows:
                                rem_dl = _inv_dec(dl["quantity"]) - _inv_dec(dl["invoiced_quantity"] or "0")
                                rem_ol = _inv_dec(dl["ol_qty"]) - _inv_dec(dl["ol_inv"])
                                rem = min(rem_dl, rem_ol)
                                if rem <= 0:
                                    continue
                                total_qty = _inv_dec(dl["ol_qty"])
                                rate = _sales_tax_rate(dl["tax_rate"])
                                disc = dl["discount_amount_cents"] if rem == total_qty else _sales_round_cents(
                                    Decimal(dl["discount_amount_cents"]) * rem / total_qty)
                                gross, disc, tax, total_line = _sales_calc_line(rem, dl["unit_price_cents"], disc, rate)
                                out_lines.append({
                                    "dispatch_line_id": dl["id"],
                                    "order_line_id": dl["sales_order_line_id"],
                                    "product_id": dl["product_id"], "variant_id": dl["variant_id"],
                                    "description_snapshot": dl["description_snapshot"],
                                    "sku_snapshot": dl["sku_snapshot"] or "",
                                    "quantity_pending": _inv_str(rem),
                                    "unit_price_cents": dl["unit_price_cents"],
                                    "discount_amount_cents": disc,
                                    "tax_rate": dl["tax_rate"],
                                    "tax_amount_cents": tax,
                                    "line_total_cents": total_line})
                                est_sub += gross
                                est_tax += tax
                                est_total += total_line
                            if out_lines:
                                items.append({
                                    "source_type": "delivery", "source_id": d["id"], "number": d["number"],
                                    "order_number": d["order_number"], "order_id": d["sales_order_id"],
                                    "dispatch_id": d["id"],
                                    "contact_id": d["contact_id"], "contact_name": d["contact_name"] or "",
                                    "date": d["dispatch_date"], "branch_id": d["branch_id"],
                                    "status": "posted", "currency": d["currency"],
                                    "notes": d["notes"] or "", "lines": out_lines,
                                    "estimated_subtotal_cents": est_sub,
                                    "estimated_tax_cents": est_tax,
                                    "estimated_total_cents": est_total})
                    items.sort(key=lambda x: (x["date"], x["number"]), reverse=True)
                    total = len(items)
                    page_items = items[offset:offset + limit]
                    self.json({"items": page_items, "pagination": {"total": total, "limit": limit,
                                                                   "offset": offset, "has_more": offset + len(page_items) < total}})
                finally:
                    conn.close()
                return True

            # ---------------- facturas ----------------
            if path == "/api/sales/invoices":
                if method == "GET":
                    user = self.require_auth()
                    if not user:
                        return True
                    limit, offset = page_args()
                    branch_f = qp("branch_id")
                    st_f = qp("status").lower()
                    if st_f and st_f not in ("draft", "issued", "partially_paid", "paid", "voided"):
                        raise _SalesError(400, "status invalido")
                    doc_f = qp("document_status").lower()
                    if doc_f and doc_f not in SALES_DOCUMENT_STATUSES:
                        raise _SalesError(400, "document_status invalido")
                    fiscal_f = qp("fiscal_status").lower()
                    if fiscal_f and fiscal_f not in SALES_FISCAL_STATUSES:
                        raise _SalesError(400, "fiscal_status invalido")
                    fin_f = qp("financial_status").lower()
                    if fin_f and fin_f not in SALES_FINANCIAL_STATUSES:
                        raise _SalesError(400, "financial_status invalido")
                    contact_f = qp("contact_id")
                    order_f = qp("sales_order_id")
                    dispatch_f = qp("sales_dispatch_id")
                    term = qp("q")
                    outstanding = qp("outstanding").lower() in ("1", "true", "yes")
                    dfrom = _sales_date(qp("from"), field="from") if qp("from") else ""
                    dto = _sales_date(qp("to"), field="to") if qp("to") else ""
                    conn = self.db()
                    try:
                        allowed = _sales_branch_ids(conn, user)
                        if branch_f:
                            _sales_branch_or_error(conn, user, branch_f)
                            allowed = [branch_f] if branch_f in allowed else []
                        where = []
                        params = []
                        if _org_is_bypass(user):
                            if branch_f:
                                where.append("i.branch_id=?")
                                params.append(branch_f)
                        else:
                            if allowed:
                                where.append("(i.branch_id IS NULL OR i.branch_id IN (%s))" % ",".join("?" * len(allowed)))
                                params.extend(allowed)
                            else:
                                where.append("i.branch_id IS NULL")
                        if st_f:
                            where.append("i.status=?")
                            params.append(st_f)
                        if doc_f:
                            where.append("i.document_status=?")
                            params.append(doc_f)
                        if fiscal_f:
                            where.append("i.fiscal_status=?")
                            params.append(fiscal_f)
                        if contact_f:
                            where.append("i.contact_id=?")
                            params.append(contact_f)
                        if order_f:
                            where.append("i.sales_order_id=?")
                            params.append(order_f)
                        if dispatch_f:
                            where.append("i.sales_dispatch_id=?")
                            params.append(dispatch_f)
                        if term:
                            like = "%" + term + "%"
                            where.append("(i.number LIKE ? COLLATE NOCASE OR c.name LIKE ? COLLATE NOCASE "
                                         "OR i.fiscal_document_number LIKE ? COLLATE NOCASE "
                                         "OR i.commercial_reference LIKE ? COLLATE NOCASE)")
                            params.extend([like, like, like, like])
                        if dfrom:
                            where.append("i.issue_date>=?")
                            params.append(dfrom)
                        if dto:
                            where.append("i.issue_date<=?")
                            params.append(dto)
                        wsql = (" WHERE " + " AND ".join(where)) if where else ""
                        base_from = (" FROM sales_invoices i LEFT JOIN contacts c ON c.id=i.contact_id "
                                     "LEFT JOIN sales_orders o ON o.id=i.sales_order_id "
                                     "LEFT JOIN sales_dispatches d ON d.id=i.sales_dispatch_id "
                                     "LEFT JOIN branches b ON b.id=i.branch_id ")
                        select_cols = ("SELECT i.*, c.name AS contact_name, o.number AS order_number, "
                                       "d.number AS dispatch_number, b.name AS branch_name")
                        order_sql = " ORDER BY i.issue_date DESC, i.created_at DESC, i.rowid DESC"
                        post_filter = bool(outstanding or fin_f)
                        if post_filter:
                            rows_all = conn.execute(select_cols + base_from + wsql + order_sql, params).fetchall()
                            filtered = []
                            for r in rows_all:
                                fin = _sales_invoice_financial(conn, r)
                                if outstanding and not (fin["balance_due_cents"] > 0
                                                        and fin["financial_status"] in ("unpaid", "partially_paid", "overdue")):
                                    continue
                                if fin_f and fin["financial_status"] != fin_f:
                                    continue
                                filtered.append((r, fin))
                            total = len(filtered)
                            page_items = filtered[offset:offset + limit]
                        else:
                            total = conn.execute("SELECT COUNT(*)" + base_from + wsql, params).fetchone()[0]
                            rows = conn.execute(select_cols + base_from + wsql + order_sql + " LIMIT ? OFFSET ?",
                                                params + [limit, offset]).fetchall()
                            page_items = [(r, _sales_invoice_financial(conn, r)) for r in rows]
                        out = [_sales_invoice_public(r, financial=fin) for r, fin in page_items]
                        self.json({"invoices": out, "pagination": {"total": total, "limit": limit,
                                                                   "offset": offset, "has_more": offset + len(out) < total}})
                    finally:
                        conn.close()
                    return True
                if method == "POST":
                    user = self.require_auth()
                    if not user:
                        return True
                    data = real_body()
                    def op(conn):
                        _sales_require_permission(conn, user, "sales.invoices.manage")
                        ts = _cat_now()
                        order_id = clean_str(data.get("sales_order_id"), 64)
                        dispatch_id = clean_str(data.get("sales_dispatch_id"), 64)
                        issue_date = _sales_date(data.get("issue_date") or _sales_today(), required=True,
                                                 field="issue_date")
                        due_date = _sales_date(data.get("due_date"), field="due_date")
                        if due_date and due_date < issue_date:
                            raise _SalesError(400, "due_date no puede ser anterior a issue_date")
                        if dispatch_id:
                            dispatch = conn.execute("SELECT * FROM sales_dispatches WHERE id=?", (dispatch_id,)).fetchone()
                            if not dispatch:
                                raise _SalesError(404, "entrega no encontrada")
                            _sales_branch_or_error(conn, user, dispatch["branch_id"])
                            if order_id and dispatch["sales_order_id"] != order_id:
                                raise _SalesError(400, "la entrega no corresponde al pedido indicado")
                            order_id = dispatch["sales_order_id"]
                            order = conn.execute("SELECT * FROM sales_orders WHERE id=?", (order_id,)).fetchone()
                            if not order:
                                raise _SalesError(404, "pedido de la entrega no encontrado")
                            _sales_branch_or_error(conn, user, order["branch_id"])
                            if order["status"] in ("draft", "cancelled"):
                                raise _SalesError(409, "no se factura un pedido borrador o cancelado", "order_not_invoiceable")
                            currency = _sales_currency(conn, order["currency"])
                            raw_lines = data.get("lines")
                            req = []
                            if raw_lines is None:
                                dl_rows = conn.execute(
                                    "SELECT dl.*, ol.quantity AS ol_qty, ol.invoiced_quantity AS ol_inv "
                                    "FROM sales_dispatch_lines dl JOIN sales_order_lines ol ON ol.id=dl.sales_order_line_id "
                                    "WHERE dl.dispatch_id=? ORDER BY dl.rowid", (dispatch_id,)).fetchall()
                                for dl in dl_rows:
                                    rem_dl = _inv_dec(dl["quantity"]) - _inv_dec(dl["invoiced_quantity"] or "0")
                                    rem_ol = _inv_dec(dl["ol_qty"]) - _inv_dec(dl["ol_inv"])
                                    pend = min(rem_dl, rem_ol)
                                    if pend > 0:
                                        req.append((dl, pend))
                                if not req:
                                    raise _SalesError(409, "la entrega no tiene cantidades pendientes por facturar",
                                                      "nothing_to_invoice")
                            else:
                                if not isinstance(raw_lines, list) or not raw_lines or len(raw_lines) > 500:
                                    raise _SalesError(400, "lines debe ser una lista no vacia")
                                seen = set()
                                for item in raw_lines:
                                    if not isinstance(item, dict):
                                        raise _SalesError(400, "cada linea debe ser un objeto")
                                    dlid = clean_str(item.get("dispatch_line_id", item.get("sales_dispatch_line_id")), 64)
                                    if dlid:
                                        dl = conn.execute(
                                            "SELECT dl.*, ol.quantity AS ol_qty, ol.invoiced_quantity AS ol_inv "
                                            "FROM sales_dispatch_lines dl JOIN sales_order_lines ol ON ol.id=dl.sales_order_line_id "
                                            "WHERE dl.id=? AND dl.dispatch_id=?", (dlid, dispatch_id)).fetchone()
                                    else:
                                        olid = clean_str(item.get("order_line_id", item.get("sales_order_line_id")), 64)
                                        dl = conn.execute(
                                            "SELECT dl.*, ol.quantity AS ol_qty, ol.invoiced_quantity AS ol_inv "
                                            "FROM sales_dispatch_lines dl JOIN sales_order_lines ol ON ol.id=dl.sales_order_line_id "
                                            "WHERE dl.sales_order_line_id=? AND dl.dispatch_id=? "
                                            "ORDER BY dl.rowid LIMIT 1", (olid, dispatch_id)).fetchone() if olid else None
                                    if not dl:
                                        raise _SalesError(404, "linea de entrega no encontrada")
                                    if dl["id"] in seen:
                                        raise _SalesError(400, "linea de entrega duplicada")
                                    seen.add(dl["id"])
                                    qty = _sales_qty(item.get("quantity"))
                                    rem_dl = _inv_dec(dl["quantity"]) - _inv_dec(dl["invoiced_quantity"] or "0")
                                    rem_ol = _inv_dec(dl["ol_qty"]) - _inv_dec(dl["ol_inv"])
                                    if qty > rem_dl or qty > rem_ol:
                                        raise _SalesError(409, "la cantidad a facturar excede lo pendiente de la entrega/pedido",
                                                          "invoice_exceeds_delivery")
                                    req.append((dl, qty))
                            lines = []
                            for dl, qty in req:
                                ol = conn.execute("SELECT * FROM sales_order_lines WHERE id=?",
                                                  (dl["sales_order_line_id"],)).fetchone()
                                inv_qty = _inv_dec(ol["quantity"])
                                rate = _sales_tax_rate(ol["tax_rate"])
                                disc = ol["discount_amount_cents"] if qty == inv_qty else _sales_round_cents(
                                    Decimal(ol["discount_amount_cents"]) * qty / inv_qty)
                                gross, disc, tax, total_line = _sales_calc_line(qty, ol["unit_price_cents"], disc, rate)
                                lines.append({"sales_order_line_id": ol["id"],
                                              "sales_dispatch_line_id": dl["id"],
                                              "product_id": ol["product_id"], "variant_id": ol["variant_id"],
                                              "description_snapshot": ol["description_snapshot"],
                                              "sku_snapshot": ol["sku_snapshot"], "quantity": _inv_str(qty),
                                              "quantity_dec": qty, "unit_price_cents": ol["unit_price_cents"],
                                              "discount_amount_cents": disc, "base_discount_amount_cents": disc,
                                              "tax_rate": _sales_tax_rate_str(rate),
                                              "tax_amount_cents": tax, "line_total_cents": total_line,
                                              "gross_cents": gross})
                            contact_id = order["contact_id"]
                            branch_id = dispatch["branch_id"]
                            notes = clean_str(data.get("notes", order["notes"]), 1000)
                        elif order_id:
                            order = conn.execute("SELECT * FROM sales_orders WHERE id=?", (order_id,)).fetchone()
                            if not order:
                                raise _SalesError(404, "pedido no encontrado")
                            _sales_branch_or_error(conn, user, order["branch_id"])
                            if order["status"] in ("draft", "cancelled"):
                                raise _SalesError(409, "no se factura un pedido borrador o cancelado", "order_not_invoiceable")
                            currency = _sales_currency(conn, order["currency"])
                            raw_lines = data.get("lines")
                            requests = []
                            if raw_lines is None:
                                for ol in conn.execute("SELECT * FROM sales_order_lines WHERE order_id=? ORDER BY position, id",
                                                       (order_id,)).fetchall():
                                    rem = _inv_dec(ol["quantity"]) - _inv_dec(ol["invoiced_quantity"])
                                    if rem > 0:
                                        requests.append((ol["id"], rem))
                                if not requests:
                                    raise _SalesError(409, "el pedido no tiene cantidades pendientes por facturar",
                                                      "nothing_to_invoice")
                            else:
                                if not isinstance(raw_lines, list) or not raw_lines or len(raw_lines) > 500:
                                    raise _SalesError(400, "lines debe ser una lista no vacia")
                                seen = set()
                                for item in raw_lines:
                                    if not isinstance(item, dict):
                                        raise _SalesError(400, "cada linea debe ser un objeto")
                                    olid = clean_str(item.get("order_line_id", item.get("sales_order_line_id")), 64)
                                    if not olid or olid in seen:
                                        raise _SalesError(400, "order_line_id invalido o duplicado")
                                    seen.add(olid)
                                    ol = conn.execute("SELECT * FROM sales_order_lines WHERE id=? AND order_id=?",
                                                      (olid, order_id)).fetchone()
                                    if not ol:
                                        raise _SalesError(404, "linea de pedido no encontrada")
                                    qty = _sales_qty(item.get("quantity"))
                                    rem = _inv_dec(ol["quantity"]) - _inv_dec(ol["invoiced_quantity"])
                                    if qty > rem:
                                        raise _SalesError(409, "la cantidad a facturar excede lo pendiente del pedido",
                                                          "invoice_exceeds_order")
                                    requests.append((olid, qty))
                            lines = []
                            for olid, qty in requests:
                                ol = conn.execute("SELECT * FROM sales_order_lines WHERE id=?", (olid,)).fetchone()
                                inv_qty = _inv_dec(ol["quantity"])
                                rate = _sales_tax_rate(ol["tax_rate"])
                                if qty == inv_qty:
                                    disc = ol["discount_amount_cents"]
                                else:
                                    disc = _sales_round_cents(Decimal(ol["discount_amount_cents"]) * qty / inv_qty)
                                gross, disc, tax, total_line = _sales_calc_line(qty, ol["unit_price_cents"], disc, rate)
                                lines.append({"sales_order_line_id": olid,
                                              "product_id": ol["product_id"], "variant_id": ol["variant_id"],
                                              "description_snapshot": ol["description_snapshot"],
                                              "sku_snapshot": ol["sku_snapshot"], "quantity": _inv_str(qty),
                                              "quantity_dec": qty, "unit_price_cents": ol["unit_price_cents"],
                                              "discount_amount_cents": disc, "base_discount_amount_cents": disc,
                                              "tax_rate": _sales_tax_rate_str(rate),
                                              "tax_amount_cents": tax, "line_total_cents": total_line,
                                              "gross_cents": gross})
                            contact_id = order["contact_id"]
                            branch_id = order["branch_id"]
                            notes = clean_str(data.get("notes", order["notes"]), 1000)
                        else:
                            contact_id = clean_str(data.get("contact_id"), 64)
                            _contacts_service_client(conn, contact_id, require_client=True, require_active=True)
                            branch_id = clean_str(data.get("branch_id"), 64) or None
                            if branch_id:
                                _sales_branch_or_error(conn, user, branch_id)
                            currency = _sales_currency(conn, data.get("currency"))
                            notes = clean_str(data.get("notes"), 1000)
                            lines = _sales_parse_lines(conn, data.get("lines"), allow_manual=True)
                        global_cents = _sales_cents_from(data, "global_discount", "global_discount_cents",
                                                         default=0, label="global_discount")
                        if any(int(ln.get("base_discount_amount_cents", ln.get("discount_amount_cents", 0)) or 0) > 0
                               for ln in lines):
                            _sales_require_permission(conn, user, "sales.invoices.discount.apply")
                        if global_cents > 0:
                            _sales_require_permission(conn, user, "sales.invoices.discount.special")
                        _sales_apply_global_discount(lines, global_cents)
                        subtotal, discount, tax, grand = _sales_calc_totals(lines)
                        payment_terms = clean_str(data.get("payment_terms"), 300)
                        commercial_reference = clean_str(data.get("commercial_reference"), 80)
                        template_key = clean_str(data.get("template_key"), 20)
                        if template_key not in SALES_BILLING_TEMPLATES:
                            template_key = _sales_billing_settings(conn)["template"]
                        iid = new_id("sinv_")
                        number = _sales_next_number(conn, "sales_invoices", "FAC-")
                        try:
                            conn.execute(
                                "INSERT INTO sales_invoices (id,number,contact_id,sales_order_id,sales_dispatch_id,"
                                "branch_id,issue_date,due_date,status,document_status,fiscal_status,currency,"
                                "subtotal_cents,discount_total_cents,global_discount_cents,tax_total_cents,"
                                "grand_total_cents,paid_total_cents,credited_total_cents,balance_due_cents,"
                                "fiscal_document_type,fiscal_sequence_id,payment_terms,commercial_reference,"
                                "template_key,customer_snapshot,issuer_snapshot,notes,created_by,created_at,updated_at) "
                                "VALUES (?,?,?,?,?,?,?,?,'draft','draft','not_applicable',?,?,?,?,?,?,0,0,?,?,?,?,?,?,?,?,?,?,?,?)",
                                (iid, number, contact_id, order_id or None, dispatch_id or None,
                                 branch_id, issue_date, due_date,
                                 currency, subtotal, discount, global_cents, tax, grand, grand,
                                 clean_str(data.get("fiscal_document_type"), 40),
                                 clean_str(data.get("fiscal_sequence_id"), 64) or None,
                                 payment_terms, commercial_reference, template_key,
                                 _sales_customer_snapshot(conn, contact_id),
                                 _sales_issuer_snapshot(conn),
                                 notes, user["id"], ts, ts))
                        except sqlite3.IntegrityError:
                            raise _SalesError(409, "conflicto generando numero de factura", "number_conflict")
                        _sales_insert_lines(conn, "sales_invoice_lines", "invoice_id", iid, lines, ts)
                        return iid
                    iid = tx(op)
                    self.audit("sales.invoice_create", iid, {"order_id": data.get("sales_order_id") or "",
                                                             "dispatch_id": data.get("sales_dispatch_id") or "",
                                                             "global_discount": data.get("global_discount",
                                                                                         data.get("global_discount_cents", 0))})
                    detail_response("invoice", _sales_invoice_detail, iid, 201)
                    return True
                return False
            m = re.match(r"^/api/sales/invoices/([A-Za-z0-9_]+)$", path)
            if m:
                iid = m.group(1)
                if method == "GET":
                    user = self.require_auth()
                    if not user:
                        return True
                    conn = self.db()
                    try:
                        row = conn.execute("SELECT * FROM sales_invoices WHERE id=?", (iid,)).fetchone()
                        if not row:
                            self.json({"error": "factura no encontrada"}, 404)
                            return True
                        if row["branch_id"]:
                            _sales_branch_or_error(conn, user, row["branch_id"])
                        self.json({"invoice": _sales_invoice_detail(conn, iid)})
                    finally:
                        conn.close()
                    return True
                if method == "PATCH":
                    user = self.require_auth()
                    if not user:
                        return True
                    data = real_body()
                    def op(conn):
                        _sales_require_permission(conn, user, "sales.invoices.manage")
                        row = conn.execute("SELECT * FROM sales_invoices WHERE id=?", (iid,)).fetchone()
                        if not row:
                            raise _SalesError(404, "factura no encontrada")
                        if row["branch_id"]:
                            _sales_branch_or_error(conn, user, row["branch_id"])
                        if row["status"] != "draft":
                            raise _SalesError(409, "la factura emitida es inmutable: usa anulacion o nota de credito",
                                              "immutable")
                        base = clean_str(data.get("base_updated_at"), 40)
                        if base and base != row["updated_at"]:
                            raise _SalesError(409, "conflicto: la factura cambio en el servidor", "conflict",
                                              {"current": _sales_invoice_public(row)})
                        contact_id = clean_str(data.get("contact_id", row["contact_id"]), 64)
                        if contact_id != row["contact_id"]:
                            _contacts_service_client(conn, contact_id, require_client=True, require_active=True)
                        branch_id = row["branch_id"]
                        if "branch_id" in data:
                            branch_id = clean_str(data.get("branch_id"), 64) or None
                            if branch_id:
                                _sales_branch_or_error(conn, user, branch_id)
                        issue_date = _sales_date(data.get("issue_date", row["issue_date"]), required=True,
                                                 field="issue_date")
                        due_date = _sales_date(data.get("due_date", row["due_date"]), field="due_date")
                        if due_date and due_date < issue_date:
                            raise _SalesError(400, "due_date no puede ser anterior a issue_date")
                        currency = _sales_currency(conn, data.get("currency", row["currency"]))
                        notes = clean_str(data.get("notes", row["notes"]), 1000)
                        ftype = clean_str(data.get("fiscal_document_type", row["fiscal_document_type"]), 40)
                        fseqid = clean_str(data.get("fiscal_sequence_id", row["fiscal_sequence_id"]), 64) or None
                        payment_terms = clean_str(data.get("payment_terms", row["payment_terms"]), 300)
                        commercial_reference = clean_str(data.get("commercial_reference", row["commercial_reference"]), 80)
                        template_key = clean_str(data.get("template_key", row["template_key"]), 20)
                        if template_key not in SALES_BILLING_TEMPLATES:
                            raise _SalesError(400, "template_key invalido")
                        ts = _cat_now()
                        global_cents = int(row["global_discount_cents"] or 0)
                        if "global_discount" in data or "global_discount_cents" in data:
                            global_cents = _sales_cents_from(data, "global_discount", "global_discount_cents",
                                                             default=0, label="global_discount")
                            if global_cents > 0:
                                _sales_require_permission(conn, user, "sales.invoices.discount.special")
                        conn.execute(
                            "UPDATE sales_invoices SET contact_id=?, branch_id=?, issue_date=?, due_date=?, "
                            "currency=?, notes=?, fiscal_document_type=?, fiscal_sequence_id=?, "
                            "payment_terms=?, commercial_reference=?, template_key=?, global_discount_cents=?, "
                            "customer_snapshot=?, updated_at=? WHERE id=?",
                            (contact_id, branch_id, issue_date, due_date, currency, notes, ftype, fseqid,
                             payment_terms, commercial_reference, template_key, global_cents,
                             _sales_customer_snapshot(conn, contact_id), ts, iid))
                        if "lines" in data:
                            if row["sales_order_id"]:
                                raise _SalesError(400, "las lineas de una factura de pedido no se reemplazan; edita cantidades con nueva factura")
                            lines = _sales_parse_lines(conn, data.get("lines"), allow_manual=True)
                            if any(int(ln.get("base_discount_amount_cents", ln.get("discount_amount_cents", 0)) or 0) > 0
                                   for ln in lines):
                                _sales_require_permission(conn, user, "sales.invoices.discount.apply")
                            lines = _sales_apply_global_discount(lines, global_cents)
                            conn.execute("DELETE FROM sales_invoice_lines WHERE invoice_id=?", (iid,))
                            _sales_insert_lines(conn, "sales_invoice_lines", "invoice_id", iid, lines, ts)
                            _sales_update_totals(conn, "sales_invoices", iid, lines, ts)
                            conn.execute("UPDATE sales_invoices SET global_discount_cents=? WHERE id=?",
                                         (global_cents, iid))
                        elif "global_discount" in data or "global_discount_cents" in data:
                            lines = _sales_apply_global_discount(_sales_reconstruct_invoice_lines(conn, iid),
                                                                 global_cents)
                            for ln in lines:
                                conn.execute(
                                    "UPDATE sales_invoice_lines SET discount_amount_cents=?, "
                                    "base_discount_amount_cents=?, tax_amount_cents=?, line_total_cents=?, "
                                    "updated_at=? WHERE id=?",
                                    (ln["discount_amount_cents"], ln["base_discount_amount_cents"],
                                     ln["tax_amount_cents"], ln["line_total_cents"], ts, ln["id"]))
                            _sales_update_totals(conn, "sales_invoices", iid, lines, ts)
                            conn.execute("UPDATE sales_invoices SET global_discount_cents=? WHERE id=?",
                                         (global_cents, iid))
                        return iid
                    tx(op)
                    self.audit("sales.invoice_update", iid, {})
                    detail_response("invoice", _sales_invoice_detail, iid)
                    return True
                if method == "DELETE":
                    user = self.require_auth()
                    if not user:
                        return True
                    def op(conn):
                        row = conn.execute("SELECT * FROM sales_invoices WHERE id=?", (iid,)).fetchone()
                        if not row:
                            raise _SalesError(404, "factura no encontrada")
                        if row["branch_id"]:
                            _sales_branch_or_error(conn, user, row["branch_id"])
                        if row["status"] != "draft":
                            raise _SalesError(409, "una factura emitida no se elimina fisicamente", "immutable")
                        conn.execute("DELETE FROM sales_invoices WHERE id=?", (iid,))
                        return {"ok": True}
                    res = tx(op)
                    self.audit("sales.invoice_delete", iid, {})
                    self.json(res)
                    return True
                return False
            m = re.match(r"^/api/sales/invoices/([A-Za-z0-9_]+)/issue$", path)
            if m and method == "POST":
                iid = m.group(1)
                user = self.require_auth()
                if not user:
                    return True
                data = real_body(required=False)
                iid_res, replay = tx(lambda conn: _sales_issue_invoice_tx(conn, user, iid, data))
                if not replay:
                    self.audit("sales.invoice_issue", iid, {"fiscal_document_type": clean_str(data.get("fiscal_document_type"), 40)})
                detail_response("invoice", _sales_invoice_detail, iid_res)
                return True
            m = re.match(r"^/api/sales/invoices/([A-Za-z0-9_]+)/void$", path)
            if m and method == "POST":
                iid = m.group(1)
                user = self.require_auth()
                if not user:
                    return True
                data = real_body(required=False)
                def op(conn):
                    row = conn.execute("SELECT * FROM sales_invoices WHERE id=?", (iid,)).fetchone()
                    if not row:
                        raise _SalesError(404, "factura no encontrada")
                    if row["status"] != "issued":
                        raise _SalesError(409, "solo se anula una factura emitida sin pagos ni creditos", "not_voidable")
                    if row["paid_total_cents"] != 0 or row["credited_total_cents"] != 0:
                        raise _SalesError(409, "la factura tiene pagos o notas de credito: usa el mecanismo correspondiente",
                                          "invoice_has_activity")
                    reason = clean_str(data.get("reason"), 300)
                    if not reason:
                        raise _SalesError(400, "motivo requerido para anular la factura")
                    ts = _cat_now()
                    lines = conn.execute("SELECT * FROM sales_invoice_lines WHERE invoice_id=?", (iid,)).fetchall()
                    if row["sales_order_id"]:
                        for ln in lines:
                            if ln["sales_order_line_id"]:
                                _sales_add_qty(conn, "sales_order_lines", "invoiced_quantity",
                                               ln["sales_order_line_id"], -_inv_dec(ln["quantity"]))
                        _sales_recalculate_order_status(conn, row["sales_order_id"], ts)
                    for ln in lines:
                        dlid = ln["sales_dispatch_line_id"] if "sales_dispatch_line_id" in set(ln.keys()) else None
                        if dlid:
                            dl = conn.execute("SELECT * FROM sales_dispatch_lines WHERE id=?", (dlid,)).fetchone()
                            if dl:
                                new_qty = _inv_dec(dl["invoiced_quantity"] or "0") - _inv_dec(ln["quantity"])
                                if new_qty < 0:
                                    new_qty = Decimal("0")
                                conn.execute("UPDATE sales_dispatch_lines SET invoiced_quantity=? WHERE id=?",
                                             (_inv_str(new_qty), dlid))
                    fiscal_status = "cancelled" if row["fiscal_document_number"] else "not_applicable"
                    conn.execute("UPDATE sales_invoices SET status='voided', document_status='voided', "
                                 "fiscal_status=?, balance_due_cents=0, void_reason=?, "
                                 "voided_by=?, voided_at=?, updated_at=? WHERE id=?",
                                 (fiscal_status, reason, user["id"], ts, ts, iid))
                    return iid
                tx(op)
                self.audit("sales.invoice_void", iid, {"reason": clean_str(data.get("reason"), 300)})
                detail_response("invoice", _sales_invoice_detail, iid)
                return True

            # ---------------- representacion canonica, PDF y estado fiscal ----------------
            m = re.match(r"^/api/sales/invoices/([A-Za-z0-9_]+)/representation$", path)
            if m and method == "GET":
                iid = m.group(1)
                user = self.require_auth()
                if not user:
                    return True
                conn = self.db()
                try:
                    _sales_require_permission(conn, user, "sales.invoices.view")
                    row = conn.execute("SELECT * FROM sales_invoices WHERE id=?", (iid,)).fetchone()
                    if not row:
                        self.json({"error": "factura no encontrada"}, 404)
                        return True
                    if row["branch_id"]:
                        _sales_branch_or_error(conn, user, row["branch_id"])
                    tpl = qp("template")
                    if tpl and tpl not in SALES_BILLING_TEMPLATES:
                        raise _SalesError(400, "template invalido")
                    rep = _sales_invoice_representation(conn, iid, template=(tpl or None))
                    self.json({"representation": rep})
                finally:
                    conn.close()
                return True

            m = re.match(r"^/api/sales/invoices/([A-Za-z0-9_]+)/pdf$", path)
            if m and method == "GET":
                iid = m.group(1)
                user = self.require_auth()
                if not user:
                    return True
                conn = self.db()
                try:
                    _sales_require_permission(conn, user, "sales.invoices.download")
                    row = conn.execute("SELECT * FROM sales_invoices WHERE id=?", (iid,)).fetchone()
                    if not row:
                        self.json({"error": "factura no encontrada"}, 404)
                        return True
                    if row["branch_id"]:
                        _sales_branch_or_error(conn, user, row["branch_id"])
                    rep = _sales_invoice_representation(conn, iid, template=(qp("template") or None))
                    if not rep:
                        self.json({"error": "representacion no disponible"}, 404)
                        return True
                    pdf = _sales_representation_pdf(rep)
                    fname = (row["number"] or "factura").replace('"', "") + ".pdf"
                    self.send_response(200)
                    self.send_header("Content-Type", "application/pdf")
                    self.send_header("Content-Length", str(len(pdf)))
                    self.send_header("Content-Disposition", 'attachment; filename="%s"' % fname)
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("X-Content-Type-Options", "nosniff")
                    self.end_headers()
                    self.wfile.write(pdf)
                    if row["document_status"] != "draft":
                        self.audit("sales.invoice_download", iid, {"format": "pdf"})
                finally:
                    conn.close()
                return True

            m = re.match(r"^/api/sales/invoices/([A-Za-z0-9_]+)/fiscal-status$", path)
            if m and method == "POST":
                iid = m.group(1)
                user = self.require_auth()
                if not user:
                    return True
                data = real_body()
                def op(conn):
                    _sales_require_permission(conn, user, "sales.invoices.fiscal_status")
                    row = conn.execute("SELECT * FROM sales_invoices WHERE id=?", (iid,)).fetchone()
                    if not row:
                        raise _SalesError(404, "factura no encontrada")
                    if row["branch_id"]:
                        _sales_branch_or_error(conn, user, row["branch_id"])
                    if row["document_status"] == "draft":
                        raise _SalesError(409, "un borrador no tiene estado fiscal", "not_issued")
                    status = clean_str(data.get("status"), 30).lower()
                    if status not in SALES_FISCAL_STATUSES:
                        raise _SalesError(400, "estado fiscal invalido")
                    conn.execute("UPDATE sales_invoices SET fiscal_status=?, updated_at=? WHERE id=?",
                                 (status, _cat_now(), iid))
                    return iid
                tx(op)
                self.audit("sales.invoice_fiscal_status", iid, {"status": clean_str(data.get("status"), 30),
                                                                "reason": clean_str(data.get("reason"), 300)})
                detail_response("invoice", _sales_invoice_detail, iid)
                return True

            # ---------------- notas de credito ----------------
            if path == "/api/sales/credit-notes":
                if method == "GET":
                    user = self.require_auth()
                    if not user:
                        return True
                    limit, offset = page_args()
                    st_f = qp("status").lower()
                    if st_f and st_f not in ("draft", "issued", "voided"):
                        raise _SalesError(400, "status invalido")
                    inv_f = qp("invoice_id")
                    contact_f = qp("contact_id")
                    term = qp("q")
                    dfrom = _sales_date(qp("from"), field="from") if qp("from") else ""
                    dto = _sales_date(qp("to"), field="to") if qp("to") else ""
                    conn = self.db()
                    try:
                        allowed = _sales_branch_ids(conn, user)
                        where = []
                        params = []
                        if not _org_is_bypass(user):
                            if allowed:
                                where.append("(i.branch_id IS NULL OR i.branch_id IN (%s))" % ",".join("?" * len(allowed)))
                                params.extend(allowed)
                            else:
                                where.append("i.branch_id IS NULL")
                        if st_f:
                            where.append("cn.status=?")
                            params.append(st_f)
                        if inv_f:
                            where.append("cn.invoice_id=?")
                            params.append(inv_f)
                        if contact_f:
                            where.append("cn.contact_id=?")
                            params.append(contact_f)
                        if term:
                            like = "%" + term + "%"
                            where.append("(cn.number LIKE ? COLLATE NOCASE OR c.name LIKE ? COLLATE NOCASE "
                                         "OR i.number LIKE ? COLLATE NOCASE)")
                            params.extend([like, like, like])
                        if dfrom:
                            where.append("cn.issue_date>=?")
                            params.append(dfrom)
                        if dto:
                            where.append("cn.issue_date<=?")
                            params.append(dto)
                        wsql = (" WHERE " + " AND ".join(where)) if where else ""
                        base_from = (" FROM sales_credit_notes cn JOIN sales_invoices i ON i.id=cn.invoice_id "
                                     "LEFT JOIN contacts c ON c.id=cn.contact_id ")
                        total = conn.execute("SELECT COUNT(*)" + base_from + wsql, params).fetchone()[0]
                        rows = conn.execute(
                            "SELECT cn.*, c.name AS contact_name, i.number AS invoice_number" +
                            base_from + wsql +
                            " ORDER BY cn.issue_date DESC, cn.created_at DESC, cn.rowid DESC LIMIT ? OFFSET ?",
                            params + [limit, offset]).fetchall()
                        out = [_sales_credit_note_public(r) for r in rows]
                        self.json({"credit_notes": out, "pagination": {"total": total, "limit": limit,
                                                                       "offset": offset, "has_more": offset + len(out) < total}})
                    finally:
                        conn.close()
                    return True
                if method == "POST":
                    user = self.require_auth()
                    if not user:
                        return True
                    data = real_body()
                    def op(conn):
                        inv_id = clean_str(data.get("invoice_id"), 64)
                        inv = conn.execute("SELECT * FROM sales_invoices WHERE id=?", (inv_id,)).fetchone()
                        if not inv:
                            raise _SalesError(404, "factura no encontrada")
                        if inv["branch_id"]:
                            _sales_branch_or_error(conn, user, inv["branch_id"])
                        if inv["status"] not in ("issued", "partially_paid", "paid"):
                            raise _SalesError(409, "la factura no admite nota de credito en su estado actual",
                                              "invoice_not_creditable")
                        reason = clean_str(data.get("reason"), 400)
                        if not reason:
                            raise _SalesError(400, "reason requerido para la nota de credito")
                        issue_date = _sales_date(data.get("issue_date") or _sales_today(), required=True,
                                                 field="issue_date")
                        raw_lines = data.get("lines")
                        lines = []
                        if raw_lines is None:
                            for il in conn.execute("SELECT * FROM sales_invoice_lines WHERE invoice_id=? ORDER BY position, id",
                                                   (inv_id,)).fetchall():
                                avail = _inv_dec(il["quantity"]) - _inv_dec(il["returned_quantity"]) - _inv_dec(il["credited_quantity"])
                                if avail > 0:
                                    lines.append((il, avail))
                            if not lines:
                                raise _SalesError(409, "la factura no tiene cantidades acreditables", "nothing_to_credit")
                        else:
                            if not isinstance(raw_lines, list) or not raw_lines or len(raw_lines) > 500:
                                raise _SalesError(400, "lines debe ser una lista no vacia")
                            seen = set()
                            for item in raw_lines:
                                if not isinstance(item, dict):
                                    raise _SalesError(400, "cada linea debe ser un objeto")
                                ilid = clean_str(item.get("invoice_line_id"), 64)
                                if not ilid or ilid in seen:
                                    raise _SalesError(400, "invoice_line_id invalido o duplicado")
                                seen.add(ilid)
                                il = conn.execute("SELECT * FROM sales_invoice_lines WHERE id=? AND invoice_id=?",
                                                  (ilid, inv_id)).fetchone()
                                if not il:
                                    raise _SalesError(404, "linea de factura no encontrada")
                                qty = _sales_qty(item.get("quantity"))
                                avail = _inv_dec(il["quantity"]) - _inv_dec(il["returned_quantity"]) - _inv_dec(il["credited_quantity"])
                                if qty > avail:
                                    raise _SalesError(409, "la cantidad a acreditar excede la disponible",
                                                      "credit_exceeds_quantity",
                                                      {"invoice_line_id": ilid, "available": _inv_str(avail)})
                                lines.append((il, qty))
                        calc_lines = []
                        for il, qty in lines:
                            rate = _sales_tax_rate(il["tax_rate"])
                            inv_q = _inv_dec(il["quantity"])
                            if qty == inv_q:
                                disc = il["discount_amount_cents"]
                            else:
                                disc = _sales_round_cents(Decimal(il["discount_amount_cents"]) * qty / inv_q)
                            gross, disc, tax, total = _sales_calc_line(qty, il["unit_price_cents"], disc, rate)
                            calc_lines.append({"invoice_line_id": il["id"], "quantity": _inv_str(qty),
                                               "quantity_dec": qty, "unit_price_cents": il["unit_price_cents"],
                                               "discount_amount_cents": disc,
                                               "tax_rate": _sales_tax_rate_str(rate),
                                               "tax_amount_cents": tax, "line_total_cents": total,
                                               "gross_cents": gross})
                        subtotal, discount, tax, grand = _sales_calc_totals(calc_lines)
                        if grand > inv["grand_total_cents"] - inv["credited_total_cents"]:
                            raise _SalesError(409, "la nota excede el saldo acreditable de la factura",
                                              "credit_exceeds_invoice")
                        ts = _cat_now()
                        cnid = new_id("scn_")
                        number = _sales_next_number(conn, "sales_credit_notes", "NC-")
                        try:
                            conn.execute(
                                "INSERT INTO sales_credit_notes (id,number,invoice_id,contact_id,issue_date,reason,"
                                "status,currency,subtotal_cents,discount_total_cents,tax_total_cents,"
                                "grand_total_cents,fiscal_document_type,fiscal_sequence_id,created_by,created_at,"
                                "updated_at) VALUES (?,?,?,?,?,?,'draft',?,?,?,?,?,?,?,?,?,?)",
                                (cnid, number, inv_id, inv["contact_id"], issue_date, reason, inv["currency"],
                                 subtotal, discount, tax, grand,
                                 clean_str(data.get("fiscal_document_type"), 40),
                                 clean_str(data.get("fiscal_sequence_id"), 64) or None,
                                 user["id"], ts, ts))
                        except sqlite3.IntegrityError:
                            raise _SalesError(409, "conflicto generando numero de nota de credito", "number_conflict")
                        _sales_insert_lines(conn, "sales_credit_note_lines", "credit_note_id", cnid, calc_lines, ts)
                        return cnid
                    cnid = tx(op)
                    self.audit("sales.credit_note_create", cnid, {"invoice_id": data.get("invoice_id")})
                    detail_response("credit_note", _sales_credit_note_detail, cnid, 201)
                    return True
                return False
            m = re.match(r"^/api/sales/credit-notes/([A-Za-z0-9_]+)$", path)
            if m:
                cnid = m.group(1)
                if method == "GET":
                    user = self.require_auth()
                    if not user:
                        return True
                    conn = self.db()
                    try:
                        row = conn.execute("SELECT * FROM sales_credit_notes WHERE id=?", (cnid,)).fetchone()
                        if not row:
                            self.json({"error": "nota de credito no encontrada"}, 404)
                            return True
                        inv = conn.execute("SELECT branch_id FROM sales_invoices WHERE id=?", (row["invoice_id"],)).fetchone()
                        if inv and inv["branch_id"]:
                            _sales_branch_or_error(conn, user, inv["branch_id"])
                        self.json({"credit_note": _sales_credit_note_detail(conn, cnid)})
                    finally:
                        conn.close()
                    return True
                if method == "PATCH":
                    user = self.require_auth()
                    if not user:
                        return True
                    data = real_body()
                    def op(conn):
                        row = conn.execute("SELECT * FROM sales_credit_notes WHERE id=?", (cnid,)).fetchone()
                        if not row:
                            raise _SalesError(404, "nota de credito no encontrada")
                        inv = conn.execute("SELECT * FROM sales_invoices WHERE id=?", (row["invoice_id"],)).fetchone()
                        if inv and inv["branch_id"]:
                            _sales_branch_or_error(conn, user, inv["branch_id"])
                        if row["status"] != "draft":
                            raise _SalesError(409, "la nota de credito emitida es inmutable", "immutable")
                        reason = clean_str(data.get("reason", row["reason"]), 400) or row["reason"]
                        issue_date = _sales_date(data.get("issue_date", row["issue_date"]), required=True,
                                                 field="issue_date")
                        ftype = clean_str(data.get("fiscal_document_type", row["fiscal_document_type"]), 40)
                        fseqid = clean_str(data.get("fiscal_sequence_id", row["fiscal_sequence_id"]), 64) or None
                        ts = _cat_now()
                        conn.execute("UPDATE sales_credit_notes SET reason=?, issue_date=?, fiscal_document_type=?, "
                                     "fiscal_sequence_id=?, updated_at=? WHERE id=?",
                                     (reason, issue_date, ftype, fseqid, ts, cnid))
                        if "lines" in data:
                            raw_lines = data.get("lines")
                            if not isinstance(raw_lines, list) or not raw_lines:
                                raise _SalesError(400, "lines no puede estar vacia")
                            calc_lines = []
                            seen = set()
                            for item in raw_lines:
                                if not isinstance(item, dict):
                                    raise _SalesError(400, "cada linea debe ser un objeto")
                                ilid = clean_str(item.get("invoice_line_id"), 64)
                                if not ilid or ilid in seen:
                                    raise _SalesError(400, "invoice_line_id invalido o duplicado")
                                seen.add(ilid)
                                il = conn.execute("SELECT * FROM sales_invoice_lines WHERE id=? AND invoice_id=?",
                                                  (ilid, row["invoice_id"])).fetchone()
                                if not il:
                                    raise _SalesError(404, "linea de factura no encontrada")
                                qty = _sales_qty(item.get("quantity"))
                                avail = _inv_dec(il["quantity"]) - _inv_dec(il["returned_quantity"]) - _inv_dec(il["credited_quantity"])
                                if qty > avail:
                                    raise _SalesError(409, "la cantidad a acreditar excede la disponible",
                                                      "credit_exceeds_quantity")
                                rate = _sales_tax_rate(il["tax_rate"])
                                inv_q = _inv_dec(il["quantity"])
                                disc = il["discount_amount_cents"] if qty == inv_q else _sales_round_cents(
                                    Decimal(il["discount_amount_cents"]) * qty / inv_q)
                                gross, disc, tax, total = _sales_calc_line(qty, il["unit_price_cents"], disc, rate)
                                calc_lines.append({"invoice_line_id": ilid, "quantity": _inv_str(qty),
                                                   "quantity_dec": qty, "unit_price_cents": il["unit_price_cents"],
                                                   "discount_amount_cents": disc,
                                                   "tax_rate": _sales_tax_rate_str(rate),
                                                   "tax_amount_cents": tax, "line_total_cents": total,
                                                   "gross_cents": gross})
                            subtotal, discount, tax, grand = _sales_calc_totals(calc_lines)
                            if grand > inv["grand_total_cents"] - inv["credited_total_cents"]:
                                raise _SalesError(409, "la nota excede el saldo acreditable de la factura",
                                                  "credit_exceeds_invoice")
                            conn.execute("DELETE FROM sales_credit_note_lines WHERE credit_note_id=?", (cnid,))
                            _sales_insert_lines(conn, "sales_credit_note_lines", "credit_note_id", cnid, calc_lines, ts)
                            _sales_update_totals(conn, "sales_credit_notes", cnid, calc_lines, ts)
                        return cnid
                    tx(op)
                    self.audit("sales.credit_note_update", cnid, {})
                    detail_response("credit_note", _sales_credit_note_detail, cnid)
                    return True
                if method == "DELETE":
                    user = self.require_auth()
                    if not user:
                        return True
                    def op(conn):
                        row = conn.execute("SELECT * FROM sales_credit_notes WHERE id=?", (cnid,)).fetchone()
                        if not row:
                            raise _SalesError(404, "nota de credito no encontrada")
                        inv = conn.execute("SELECT branch_id FROM sales_invoices WHERE id=?", (row["invoice_id"],)).fetchone()
                        if inv and inv["branch_id"]:
                            _sales_branch_or_error(conn, user, inv["branch_id"])
                        if row["status"] != "draft":
                            raise _SalesError(409, "una nota de credito emitida no se elimina", "immutable")
                        conn.execute("DELETE FROM sales_credit_notes WHERE id=?", (cnid,))
                        return {"ok": True}
                    res = tx(op)
                    self.audit("sales.credit_note_delete", cnid, {})
                    self.json(res)
                    return True
                return False
            m = re.match(r"^/api/sales/credit-notes/([A-Za-z0-9_]+)/issue$", path)
            if m and method == "POST":
                cnid = m.group(1)
                user = self.require_auth()
                if not user:
                    return True
                data = real_body(required=False)
                cnid_res, replay = tx(lambda conn: _sales_issue_credit_note_tx(conn, user, cnid, data))
                if not replay:
                    self.audit("sales.credit_note_issue", cnid, {})
                detail_response("credit_note", _sales_credit_note_detail, cnid_res)
                return True
            m = re.match(r"^/api/sales/credit-notes/([A-Za-z0-9_]+)/void$", path)
            if m and method == "POST":
                cnid = m.group(1)
                user = self.require_auth()
                if not user:
                    return True
                data = real_body(required=False)
                def op(conn):
                    row = conn.execute("SELECT * FROM sales_credit_notes WHERE id=?", (cnid,)).fetchone()
                    if not row:
                        raise _SalesError(404, "nota de credito no encontrada")
                    inv = conn.execute("SELECT branch_id FROM sales_invoices WHERE id=?", (row["invoice_id"],)).fetchone()
                    if inv and inv["branch_id"]:
                        _sales_branch_or_error(conn, user, inv["branch_id"])
                    if row["status"] != "draft":
                        raise _SalesError(409, "la nota de credito emitida es inmutable", "immutable")
                    ts = _cat_now()
                    conn.execute("UPDATE sales_credit_notes SET status='voided', void_reason=?, voided_by=?, "
                                 "voided_at=?, updated_at=? WHERE id=?",
                                 (clean_str(data.get("reason"), 300), user["id"], ts, ts, cnid))
                    return cnid
                tx(op)
                self.audit("sales.credit_note_void", cnid, {})
                detail_response("credit_note", _sales_credit_note_detail, cnid)
                return True

            # ---------------- devoluciones ----------------
            if path == "/api/sales/returns":
                if method == "GET":
                    user = self.require_auth()
                    if not user:
                        return True
                    limit, offset = page_args()
                    branch_f = qp("branch_id")
                    st_f = qp("status").lower()
                    if st_f and st_f not in ("draft", "approved", "received", "rejected", "cancelled"):
                        raise _SalesError(400, "status invalido")
                    invoice_f = qp("invoice_id")
                    contact_f = qp("contact_id")
                    term = qp("q")
                    dfrom = _sales_date(qp("from"), field="from") if qp("from") else ""
                    dto = _sales_date(qp("to"), field="to") if qp("to") else ""
                    conn = self.db()
                    try:
                        allowed = _sales_branch_ids(conn, user)
                        if branch_f:
                            _sales_branch_or_error(conn, user, branch_f)
                            allowed = [branch_f] if branch_f in allowed else []
                        if not allowed:
                            self.json({"returns": [], "pagination": {"total": 0, "limit": limit,
                                                                      "offset": offset, "has_more": False}})
                            return True
                        marks = ",".join("?" * len(allowed))
                        where = ["r.branch_id IN (%s)" % marks]
                        params = list(allowed)
                        if st_f:
                            where.append("r.status=?")
                            params.append(st_f)
                        if invoice_f:
                            where.append("r.invoice_id=?")
                            params.append(invoice_f)
                        if contact_f:
                            where.append("r.contact_id=?")
                            params.append(contact_f)
                        if term:
                            like = "%" + term + "%"
                            where.append("(r.number LIKE ? COLLATE NOCASE OR c.name LIKE ? COLLATE NOCASE "
                                         "OR i.number LIKE ? COLLATE NOCASE)")
                            params.extend([like, like, like])
                        if dfrom:
                            where.append("r.return_date>=?")
                            params.append(dfrom)
                        if dto:
                            where.append("r.return_date<=?")
                            params.append(dto)
                        wsql = " WHERE " + " AND ".join(where)
                        base_from = (" FROM sales_returns r LEFT JOIN contacts c ON c.id=r.contact_id "
                                     "LEFT JOIN sales_invoices i ON i.id=r.invoice_id "
                                     "LEFT JOIN branches b ON b.id=r.branch_id ")
                        total = conn.execute("SELECT COUNT(*)" + base_from + wsql, params).fetchone()[0]
                        rows = conn.execute(
                            "SELECT r.*, c.name AS contact_name, i.number AS invoice_number, b.name AS branch_name" +
                            base_from + wsql +
                            " ORDER BY r.return_date DESC, r.created_at DESC, r.rowid DESC LIMIT ? OFFSET ?",
                            params + [limit, offset]).fetchall()
                        out = [_sales_return_public(r) for r in rows]
                        self.json({"returns": out, "pagination": {"total": total, "limit": limit,
                                                                  "offset": offset, "has_more": offset + len(out) < total}})
                    finally:
                        conn.close()
                    return True
                if method == "POST":
                    user = self.require_auth()
                    if not user:
                        return True
                    data = real_body()
                    def op(conn):
                        inv_id = clean_str(data.get("invoice_id"), 64)
                        inv = conn.execute("SELECT * FROM sales_invoices WHERE id=?", (inv_id,)).fetchone()
                        if not inv:
                            raise _SalesError(404, "factura no encontrada")
                        if inv["status"] not in ("issued", "partially_paid", "paid"):
                            raise _SalesError(409, "la factura no admite devoluciones en su estado actual",
                                              "invoice_not_returnable")
                        branch_id = clean_str(data.get("branch_id"), 64) or (inv["branch_id"] or "")
                        _sales_branch_or_error(conn, user, branch_id)
                        return_date = _sales_date(data.get("return_date") or _sales_today(), required=True,
                                                  field="return_date")
                        reason = clean_str(data.get("reason"), 400)
                        raw_lines = data.get("lines")
                        if not isinstance(raw_lines, list) or not raw_lines or len(raw_lines) > 500:
                            raise _SalesError(400, "lines debe ser una lista no vacia")
                        parsed = []
                        seen = set()
                        for item in raw_lines:
                            if not isinstance(item, dict):
                                raise _SalesError(400, "cada linea de devolucion debe ser un objeto")
                            ilid = clean_str(item.get("invoice_line_id"), 64)
                            if not ilid or ilid in seen:
                                raise _SalesError(400, "invoice_line_id invalido o duplicado")
                            seen.add(ilid)
                            il = conn.execute("SELECT * FROM sales_invoice_lines WHERE id=? AND invoice_id=?",
                                              (ilid, inv_id)).fetchone()
                            if not il:
                                raise _SalesError(404, "linea de factura no encontrada")
                            qty = _sales_qty(item.get("quantity"))
                            avail = _inv_dec(il["quantity"]) - _inv_dec(il["returned_quantity"]) - _inv_dec(il["credited_quantity"])
                            if qty > avail:
                                raise _SalesError(409, "la cantidad devuelta excede la disponible para devolucion",
                                                  "return_exceeds_quantity",
                                                  {"invoice_line_id": ilid, "available": _inv_str(avail)})
                            cond = clean_str(item.get("condition"), 80)
                            disp = clean_str(item.get("disposition") or "restock", 40).lower() or "restock"
                            parsed.append((il, qty, cond, disp))
                        ts = _cat_now()
                        rid = new_id("sret_")
                        number = _sales_next_number(conn, "sales_returns", "DEV-")
                        try:
                            conn.execute(
                                "INSERT INTO sales_returns (id,number,contact_id,invoice_id,branch_id,return_date,"
                                "status,reason,created_by,created_at,updated_at) "
                                "VALUES (?,?,?,?,?,?,'draft',?,?,?,?)",
                                (rid, number, inv["contact_id"], inv_id, branch_id, return_date, reason,
                                 user["id"], ts, ts))
                        except sqlite3.IntegrityError:
                            raise _SalesError(409, "conflicto generando numero de devolucion", "number_conflict")
                        for il, qty, cond, disp in parsed:
                            conn.execute(
                                "INSERT INTO sales_return_lines (id,sales_return_id,invoice_line_id,quantity,"
                                "condition,disposition,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?)",
                                (new_id("srln_"), rid, il["id"], _inv_str(qty), cond, disp, ts, ts))
                            _sales_add_qty(conn, "sales_invoice_lines", "returned_quantity", il["id"], qty)
                        return rid
                    rid = tx(op)
                    self.audit("sales.return_create", rid, {"invoice_id": data.get("invoice_id")})
                    detail_response("return", _sales_return_detail, rid, 201)
                    return True
                return False
            m = re.match(r"^/api/sales/returns/([A-Za-z0-9_]+)$", path)
            if m:
                rid = m.group(1)
                if method == "GET":
                    user = self.require_auth()
                    if not user:
                        return True
                    conn = self.db()
                    try:
                        row = conn.execute("SELECT * FROM sales_returns WHERE id=?", (rid,)).fetchone()
                        if not row:
                            self.json({"error": "devolucion no encontrada"}, 404)
                            return True
                        _sales_branch_or_error(conn, user, row["branch_id"])
                        self.json({"return": _sales_return_detail(conn, rid)})
                    finally:
                        conn.close()
                    return True
                if method == "PATCH":
                    user = self.require_auth()
                    if not user:
                        return True
                    data = real_body()
                    def op(conn):
                        row = conn.execute("SELECT * FROM sales_returns WHERE id=?", (rid,)).fetchone()
                        if not row:
                            raise _SalesError(404, "devolucion no encontrada")
                        _sales_branch_or_error(conn, user, row["branch_id"])
                        if row["status"] != "draft":
                            raise _SalesError(409, "solo se edita una devolucion en borrador", "only_draft")
                        branch_id = clean_str(data.get("branch_id", row["branch_id"]), 64)
                        _sales_branch_or_error(conn, user, branch_id)
                        return_date = _sales_date(data.get("return_date", row["return_date"]), required=True,
                                                  field="return_date")
                        reason = clean_str(data.get("reason", row["reason"]), 400)
                        ts = _cat_now()
                        conn.execute("UPDATE sales_returns SET branch_id=?, return_date=?, reason=?, updated_at=? "
                                     "WHERE id=?", (branch_id, return_date, reason, ts, rid))
                        if "lines" in data:
                            _sales_adjust_return_quantities(conn, rid, -1, include_order=False)
                            conn.execute("DELETE FROM sales_return_lines WHERE sales_return_id=?", (rid,))
                            raw_lines = data.get("lines")
                            if not isinstance(raw_lines, list) or not raw_lines:
                                raise _SalesError(400, "lines no puede estar vacia")
                            inv_id = row["invoice_id"]
                            seen = set()
                            for item in raw_lines:
                                if not isinstance(item, dict):
                                    raise _SalesError(400, "cada linea debe ser un objeto")
                                ilid = clean_str(item.get("invoice_line_id"), 64)
                                if not ilid or ilid in seen:
                                    raise _SalesError(400, "invoice_line_id invalido o duplicado")
                                seen.add(ilid)
                                il = conn.execute("SELECT * FROM sales_invoice_lines WHERE id=? AND invoice_id=?",
                                                  (ilid, inv_id)).fetchone()
                                if not il:
                                    raise _SalesError(404, "linea de factura no encontrada")
                                qty = _sales_qty(item.get("quantity"))
                                avail = _inv_dec(il["quantity"]) - _inv_dec(il["returned_quantity"]) - _inv_dec(il["credited_quantity"])
                                if qty > avail:
                                    raise _SalesError(409, "la cantidad devuelta excede la disponible para devolucion",
                                                      "return_exceeds_quantity")
                                conn.execute(
                                    "INSERT INTO sales_return_lines (id,sales_return_id,invoice_line_id,quantity,"
                                    "condition,disposition,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?)",
                                    (new_id("srln_"), rid, ilid, _inv_str(qty),
                                     clean_str(item.get("condition"), 80),
                                     clean_str(item.get("disposition") or "restock", 40).lower() or "restock",
                                     ts, ts))
                                _sales_add_qty(conn, "sales_invoice_lines", "returned_quantity", ilid, qty)
                        return rid
                    tx(op)
                    self.audit("sales.return_update", rid, {})
                    detail_response("return", _sales_return_detail, rid)
                    return True
                if method == "DELETE":
                    user = self.require_auth()
                    if not user:
                        return True
                    def op(conn):
                        row = conn.execute("SELECT * FROM sales_returns WHERE id=?", (rid,)).fetchone()
                        if not row:
                            raise _SalesError(404, "devolucion no encontrada")
                        _sales_branch_or_error(conn, user, row["branch_id"])
                        if row["status"] != "draft":
                            raise _SalesError(409, "solo se elimina una devolucion en borrador", "only_draft")
                        _sales_adjust_return_quantities(conn, rid, -1, include_order=False)
                        conn.execute("DELETE FROM sales_returns WHERE id=?", (rid,))
                        return {"ok": True}
                    res = tx(op)
                    self.audit("sales.return_delete", rid, {})
                    self.json(res)
                    return True
                return False
            m = re.match(r"^/api/sales/returns/([A-Za-z0-9_]+)/(approve|reject|cancel|receive)$", path)
            if m and method == "POST":
                rid, action = m.group(1), m.group(2)
                user = self.require_auth()
                if not user:
                    return True
                data = real_body(required=False)
                if action == "receive":
                    rid_res, replay = tx(lambda conn: _sales_receive_return_tx(conn, user, rid, data))
                    if not replay:
                        self.audit("sales.return_receive", rid, {})
                    detail_response("return", _sales_return_detail, rid_res)
                    return True
                def op(conn):
                    row = conn.execute("SELECT * FROM sales_returns WHERE id=?", (rid,)).fetchone()
                    if not row:
                        raise _SalesError(404, "devolucion no encontrada")
                    _sales_branch_or_error(conn, user, row["branch_id"])
                    ts = _cat_now()
                    if action == "approve":
                        if row["status"] != "draft":
                            raise _SalesError(409, "solo se aprueba una devolucion en borrador", "invalid_transition")
                        for r in conn.execute(
                                "SELECT rl.quantity, il.sales_order_line_id FROM sales_return_lines rl "
                                "JOIN sales_invoice_lines il ON il.id=rl.invoice_line_id "
                                "WHERE rl.sales_return_id=?", (rid,)).fetchall():
                            if r["sales_order_line_id"]:
                                _sales_add_qty(conn, "sales_order_lines", "returned_quantity",
                                               r["sales_order_line_id"], _inv_dec(r["quantity"]))
                        conn.execute("UPDATE sales_returns SET status='approved', approved_by=?, approved_at=?, "
                                     "updated_at=? WHERE id=?", (user["id"], ts, ts, rid))
                    elif action == "reject":
                        if row["status"] not in ("draft", "approved"):
                            raise _SalesError(409, "no se rechaza una devolucion en su estado actual", "invalid_transition")
                        if row["status"] == "approved":
                            for r in conn.execute(
                                    "SELECT rl.quantity, il.sales_order_line_id FROM sales_return_lines rl "
                                    "JOIN sales_invoice_lines il ON il.id=rl.invoice_line_id "
                                    "WHERE rl.sales_return_id=?", (rid,)).fetchall():
                                if r["sales_order_line_id"]:
                                    _sales_add_qty(conn, "sales_order_lines", "returned_quantity",
                                                   r["sales_order_line_id"], -_inv_dec(r["quantity"]))
                        _sales_adjust_return_quantities(conn, rid, -1, include_order=False)
                        conn.execute("UPDATE sales_returns SET status='rejected', rejected_by=?, rejected_at=?, "
                                     "reject_reason=?, updated_at=? WHERE id=?",
                                     (user["id"], ts, clean_str(data.get("reason"), 300), ts, rid))
                    else:
                        if row["status"] not in ("draft", "approved"):
                            raise _SalesError(409, "no se cancela una devolucion en su estado actual", "invalid_transition")
                        if row["status"] == "approved":
                            for r in conn.execute(
                                    "SELECT rl.quantity, il.sales_order_line_id FROM sales_return_lines rl "
                                    "JOIN sales_invoice_lines il ON il.id=rl.invoice_line_id "
                                    "WHERE rl.sales_return_id=?", (rid,)).fetchall():
                                if r["sales_order_line_id"]:
                                    _sales_add_qty(conn, "sales_order_lines", "returned_quantity",
                                                   r["sales_order_line_id"], -_inv_dec(r["quantity"]))
                        _sales_adjust_return_quantities(conn, rid, -1, include_order=False)
                        conn.execute("UPDATE sales_returns SET status='cancelled', cancelled_by=?, cancelled_at=?, "
                                     "cancel_reason=?, updated_at=? WHERE id=?",
                                     (user["id"], ts, clean_str(data.get("reason"), 300), ts, rid))
                    return rid
                tx(op)
                self.audit("sales.return_" + action, rid, {})
                detail_response("return", _sales_return_detail, rid)
                return True

            # ---------------- cobros y aplicaciones ----------------
            if path == "/api/sales/payments":
                if method == "GET":
                    user = self.require_auth()
                    if not user:
                        return True
                    limit, offset = page_args()
                    st_f = qp("status").lower()
                    if st_f and st_f not in ("draft", "posted", "voided"):
                        raise _SalesError(400, "status invalido")
                    contact_f = qp("contact_id")
                    term = qp("q")
                    dfrom = _sales_date(qp("from"), field="from") if qp("from") else ""
                    dto = _sales_date(qp("to"), field="to") if qp("to") else ""
                    conn = self.db()
                    try:
                        where = []
                        params = []
                        if st_f:
                            where.append("p.status=?")
                            params.append(st_f)
                        if contact_f:
                            where.append("p.contact_id=?")
                            params.append(contact_f)
                        if term:
                            like = "%" + term + "%"
                            where.append("(p.number LIKE ? COLLATE NOCASE OR c.name LIKE ? COLLATE NOCASE "
                                         "OR p.reference LIKE ? COLLATE NOCASE)")
                            params.extend([like, like, like])
                        if dfrom:
                            where.append("p.payment_date>=?")
                            params.append(dfrom)
                        if dto:
                            where.append("p.payment_date<=?")
                            params.append(dto)
                        wsql = (" WHERE " + " AND ".join(where)) if where else ""
                        base_from = (" FROM sales_payments p LEFT JOIN contacts c ON c.id=p.contact_id "
                                     "LEFT JOIN payment_methods pm ON pm.id=p.payment_method_id "
                                     "LEFT JOIN finance_accounts fa ON fa.id=p.account_id ")
                        total = conn.execute("SELECT COUNT(*)" + base_from + wsql, params).fetchone()[0]
                        rows = conn.execute(
                            "SELECT p.*, c.name AS contact_name, pm.name AS payment_method_name, "
                            "fa.name AS account_name, "
                            "(SELECT COALESCE(SUM(a.amount_cents),0) FROM sales_payment_allocations a "
                            " WHERE a.payment_id=p.id AND a.voided_at='') AS allocated_cents" +
                            base_from + wsql +
                            " ORDER BY p.payment_date DESC, p.created_at DESC, p.rowid DESC LIMIT ? OFFSET ?",
                            params + [limit, offset]).fetchall()
                        out = [_sales_payment_public(r) for r in rows]
                        self.json({"payments": out, "pagination": {"total": total, "limit": limit,
                                                                   "offset": offset, "has_more": offset + len(out) < total}})
                    finally:
                        conn.close()
                    return True
                if method == "POST":
                    user = self.require_auth()
                    if not user:
                        return True
                    data = real_body()
                    def op(conn):
                        _sales_require_permission(conn, user, "sales.payments.manage")
                        contact_id = clean_str(data.get("contact_id"), 64)
                        _contacts_service_client(conn, contact_id, require_client=True, require_active=True)
                        pm_id = clean_str(data.get("payment_method_id"), 64)
                        _finance_payment_method_or_error(conn, pm_id)
                        account_id = _finance_default_account_id(
                            conn, pm_id, clean_str(data.get("account_id"), 64) or None)
                        payment_date = _sales_date(data.get("payment_date") or _sales_today(), required=True,
                                                   field="payment_date")
                        currency = _sales_currency(conn, data.get("currency"))
                        amount = _sales_cents_from(data, "amount", "amount_cents", required=True,
                                                   allow_zero=False, label="amount")
                        reference = clean_str(data.get("reference"), 120)
                        notes = clean_str(data.get("notes"), 500)
                        create_key = clean_str(data.get("idempotency_key"), 80)
                        if create_key:
                            ex = conn.execute("SELECT id, contact_id, amount_cents, currency, reference FROM sales_payments "
                                              "WHERE create_idempotency_key=?", (create_key,)).fetchone()
                            if ex:
                                if (ex["contact_id"] != contact_id or ex["amount_cents"] != amount
                                        or ex["currency"] != currency or (ex["reference"] or "") != reference):
                                    raise _SalesError(409, "clave de idempotencia usada con otro pago",
                                                      "idempotency_conflict")
                                return ex["id"], True, False
                        post = data.get("post", False)
                        if type(post) is not bool:
                            raise _SalesError(400, "post debe ser booleano (true/false)")
                        ts = _cat_now()
                        pid = new_id("spay_")
                        number = _sales_next_number(conn, "sales_payments", "PAG-")
                        try:
                            conn.execute(
                                "INSERT INTO sales_payments (id,number,contact_id,payment_date,payment_method_id,"
                                "account_id,currency,amount_cents,reference,status,notes,created_by,created_at,"
                                "updated_at,create_idempotency_key) VALUES (?,?,?,?,?,?,?,?,?,'draft',?,?,?,?,?)",
                                (pid, number, contact_id, payment_date, pm_id, account_id, currency, amount,
                                 reference, notes, user["id"], ts, ts, create_key))
                        except sqlite3.IntegrityError:
                            raise _SalesError(409, "conflicto generando numero de pago", "number_conflict")
                        posted = False
                        if post:
                            _sales_post_payment_tx(conn, user, pid, data)
                            posted = True
                        return pid, False, posted
                    pid, replay, posted = tx(op)
                    if not replay:
                        self.audit("sales.payment_create", pid, {"amount": data.get("amount", data.get("amount_cents")),
                                                                 "post": posted})
                        if posted:
                            self.audit("sales.payment_post", pid, {})
                    detail_response("payment", _sales_payment_detail, pid, 200 if replay else 201)
                    return True
                return False
            m = re.match(r"^/api/sales/payments/([A-Za-z0-9_]+)$", path)
            if m:
                pid = m.group(1)
                if method == "GET":
                    user = self.require_auth()
                    if not user:
                        return True
                    conn = self.db()
                    try:
                        d = _sales_payment_detail(conn, pid)
                        if not d:
                            self.json({"error": "pago no encontrado"}, 404)
                            return True
                        self.json({"payment": d})
                    finally:
                        conn.close()
                    return True
                if method == "PATCH":
                    user = self.require_auth()
                    if not user:
                        return True
                    data = real_body()
                    def op(conn):
                        row = conn.execute("SELECT * FROM sales_payments WHERE id=?", (pid,)).fetchone()
                        if not row:
                            raise _SalesError(404, "pago no encontrado")
                        if row["status"] != "draft":
                            raise _SalesError(409, "un pago contabilizado no se modifica: anula y registra otro",
                                              "immutable")
                        contact_id = clean_str(data.get("contact_id", row["contact_id"]), 64)
                        if contact_id != row["contact_id"]:
                            _contacts_service_client(conn, contact_id, require_client=True, require_active=True)
                        pm_id = clean_str(data.get("payment_method_id", row["payment_method_id"]), 64)
                        if pm_id != row["payment_method_id"]:
                            _finance_payment_method_or_error(conn, pm_id)
                        account_id = row["account_id"] if "account_id" in set(row.keys()) else None
                        if "account_id" in data or pm_id != row["payment_method_id"]:
                            account_id = _finance_default_account_id(
                                conn, pm_id, clean_str(data.get("account_id"), 64) or account_id)
                        payment_date = _sales_date(data.get("payment_date", row["payment_date"]), required=True,
                                                   field="payment_date")
                        currency = _sales_currency(conn, data.get("currency", row["currency"]))
                        amount = row["amount_cents"]
                        if "amount" in data or "amount_cents" in data:
                            amount = _sales_cents_from(data, "amount", "amount_cents", required=True,
                                                       allow_zero=False, label="amount")
                        reference = clean_str(data.get("reference", row["reference"]), 120)
                        notes = clean_str(data.get("notes", row["notes"]), 500)
                        conn.execute(
                            "UPDATE sales_payments SET contact_id=?, payment_date=?, payment_method_id=?, "
                            "account_id=?, currency=?, amount_cents=?, reference=?, notes=?, updated_at=? WHERE id=?",
                            (contact_id, payment_date, pm_id, account_id, currency, amount, reference, notes,
                             _cat_now(), pid))
                        return pid
                    tx(op)
                    self.audit("sales.payment_update", pid, {})
                    detail_response("payment", _sales_payment_detail, pid)
                    return True
                if method == "DELETE":
                    user = self.require_auth()
                    if not user:
                        return True
                    def op(conn):
                        row = conn.execute("SELECT * FROM sales_payments WHERE id=?", (pid,)).fetchone()
                        if not row:
                            raise _SalesError(404, "pago no encontrado")
                        if row["status"] != "draft":
                            raise _SalesError(409, "un pago contabilizado no se elimina; se anula mediante operacion explicita",
                                              "immutable")
                        conn.execute("DELETE FROM sales_payments WHERE id=?", (pid,))
                        return {"ok": True}
                    res = tx(op)
                    self.audit("sales.payment_delete", pid, {})
                    self.json(res)
                    return True
                return False
            m = re.match(r"^/api/sales/payments/([A-Za-z0-9_]+)/post$", path)
            if m and method == "POST":
                pid = m.group(1)
                user = self.require_auth()
                if not user:
                    return True
                data = real_body(required=False)
                pid_res, replay = tx(lambda conn: _sales_post_payment_tx(conn, user, pid, data))
                if not replay:
                    self.audit("sales.payment_post", pid, {})
                detail_response("payment", _sales_payment_detail, pid_res)
                return True
            m = re.match(r"^/api/sales/payments/([A-Za-z0-9_]+)/void$", path)
            if m and method == "POST":
                pid = m.group(1)
                user = self.require_auth()
                if not user:
                    return True
                data = real_body(required=False)
                def op(conn):
                    row = conn.execute("SELECT * FROM sales_payments WHERE id=?", (pid,)).fetchone()
                    if not row:
                        raise _SalesError(404, "pago no encontrado")
                    if row["status"] != "posted":
                        raise _SalesError(409, "solo se anula un pago contabilizado", "payment_not_posted")
                    ts = _cat_now()
                    inv_ids = [r["invoice_id"] for r in conn.execute(
                        "SELECT DISTINCT invoice_id FROM sales_payment_allocations WHERE payment_id=? AND voided_at=''",
                        (pid,)).fetchall()]
                    conn.execute("UPDATE sales_payment_allocations SET voided_at=?, voided_by=? "
                                 "WHERE payment_id=? AND voided_at=''", (ts, user["id"], pid))
                    if row["financial_transaction_id"]:
                        _finance_void_transaction(conn, row["financial_transaction_id"], user["id"], ts)
                    for inv_id in inv_ids:
                        _sales_recalculate_invoice_paid(conn, inv_id, ts)
                    conn.execute("UPDATE sales_payments SET status='voided', voided_by=?, voided_at=?, "
                                 "void_reason=?, updated_at=? WHERE id=?",
                                 (user["id"], ts, clean_str(data.get("reason"), 300), ts, pid))
                    return pid
                tx(op)
                self.audit("sales.payment_void", pid, {"reason": clean_str(data.get("reason"), 300)})
                detail_response("payment", _sales_payment_detail, pid)
                return True
            if path == "/api/sales/payment-allocations":
                if method == "GET":
                    user = self.require_auth()
                    if not user:
                        return True
                    pay_f = qp("payment_id")
                    inv_f = qp("invoice_id")
                    conn = self.db()
                    try:
                        where = []
                        params = []
                        if pay_f:
                            where.append("a.payment_id=?")
                            params.append(pay_f)
                        if inv_f:
                            where.append("a.invoice_id=?")
                            params.append(inv_f)
                        if not _org_is_bypass(user):
                            allowed = _sales_branch_ids(conn, user)
                            if allowed:
                                where.append("(i.branch_id IS NULL OR i.branch_id IN (%s))" % ",".join("?" * len(allowed)))
                                params.extend(allowed)
                            else:
                                where.append("i.branch_id IS NULL")
                        wsql = (" WHERE " + " AND ".join(where)) if where else ""
                        rows = conn.execute(
                            "SELECT a.*, p.number AS payment_number, i.number AS invoice_number "
                            "FROM sales_payment_allocations a JOIN sales_payments p ON p.id=a.payment_id "
                            "JOIN sales_invoices i ON i.id=a.invoice_id" + wsql +
                            " ORDER BY a.created_at DESC, a.rowid DESC LIMIT 500", params).fetchall()
                        out = [{"id": r["id"], "payment_id": r["payment_id"],
                                "payment_number": r["payment_number"], "invoice_id": r["invoice_id"],
                                "invoice_number": r["invoice_number"], "amount": r["amount_cents"],
                                "amount_cents": r["amount_cents"], "created_at": r["created_at"],
                                "voided_at": r["voided_at"]} for r in rows]
                        self.json({"allocations": out})
                    finally:
                        conn.close()
                    return True
                if method == "POST":
                    user = self.require_auth()
                    if not user:
                        return True
                    data = real_body()
                    def op(conn):
                        _sales_require_permission(conn, user, "sales.payments.post")
                        pid = clean_str(data.get("payment_id"), 64)
                        iid = clean_str(data.get("invoice_id"), 64)
                        amount = _sales_cents_from(data, "amount", "amount_cents", required=True,
                                                   allow_zero=False, label="amount")
                        pay = conn.execute("SELECT * FROM sales_payments WHERE id=?", (pid,)).fetchone()
                        if not pay:
                            raise _SalesError(404, "pago no encontrado")
                        if pay["status"] != "posted":
                            raise _SalesError(409, "solo se aplica un pago contabilizado", "payment_not_posted")
                        inv = conn.execute("SELECT * FROM sales_invoices WHERE id=?", (iid,)).fetchone()
                        if not inv:
                            raise _SalesError(404, "factura no encontrada")
                        if inv["branch_id"] and not _sales_can_branch(conn, user, inv["branch_id"]):
                            raise _SalesError(403, "sin acceso a la sucursal de la factura", "branch_denied")
                        if inv["status"] not in ("issued", "partially_paid"):
                            raise _SalesError(409, "la factura no admite pagos en su estado actual", "invoice_not_payable")
                        if inv["currency"] != pay["currency"]:
                            raise _SalesError(400, "la moneda del pago no coincide con la factura")
                        if inv["contact_id"] != pay["contact_id"]:
                            raise _SalesError(400, "la factura pertenece a otro cliente")
                        used = conn.execute("SELECT COALESCE(SUM(amount_cents),0) FROM sales_payment_allocations "
                                            "WHERE payment_id=? AND voided_at=''", (pid,)).fetchone()[0] or 0
                        if amount > pay["amount_cents"] - used:
                            raise _SalesError(409, "la aplicacion excede el importe disponible del pago",
                                              "allocation_exceeds_payment")
                        balance = inv["grand_total_cents"] - inv["credited_total_cents"] - inv["paid_total_cents"]
                        if amount > balance:
                            raise _SalesError(409, "la aplicacion excede el saldo pendiente de la factura",
                                              "allocation_exceeds_balance")
                        ts = _cat_now()
                        aid = new_id("spal_")
                        conn.execute("INSERT INTO sales_payment_allocations (id,payment_id,invoice_id,amount_cents,"
                                     "created_at,created_by) VALUES (?,?,?,?,?,?)",
                                     (aid, pid, iid, amount, ts, user["id"]))
                        _sales_recalculate_invoice_paid(conn, iid, ts)
                        return aid, pid, iid
                    aid, pid, iid = tx(op)
                    self.audit("sales.payment_allocation_create", aid, {"payment_id": pid, "invoice_id": iid})
                    detail_response("payment", _sales_payment_detail, pid, 201)
                    return True
                return False

            # ---------------- Finanzas: cartera, anticipos, caja/bancos, movimientos y reversiones ----------------
            if path == "/api/sales/finance/summary" and method == "GET":
                user = self.require_auth()
                if not user:
                    return True
                conn = self.db()
                try:
                    _sales_require_permission(conn, user, "sales.finance.view")
                    allowed = _sales_branch_ids(conn, user)
                    cur = _sales_currency(conn)
                    inv_rows = conn.execute(
                        "SELECT i.*, c.name AS contact_name FROM sales_invoices i "
                        "LEFT JOIN contacts c ON c.id=i.contact_id "
                        "WHERE i.document_status='issued' ORDER BY i.due_date, i.rowid").fetchall()
                    rec_total = overdue_total = 0
                    open_count = overdue_count = 0
                    fiscal_pending_count = 0
                    for r in inv_rows:
                        if not _org_is_bypass(user) and r["branch_id"] and r["branch_id"] not in allowed:
                            continue
                        fin = _sales_invoice_financial(conn, r)
                        if fin["balance_due_cents"] > 0 and fin["financial_status"] in ("unpaid", "partially_paid", "overdue"):
                            open_count += 1
                            rec_total += fin["balance_due_cents"]
                            if fin["financial_status"] == "overdue":
                                overdue_count += 1
                                overdue_total += fin["balance_due_cents"]
                        if (r["fiscal_status"] or "") in ("pending", "in_process", "attention"):
                            fiscal_pending_count += 1
                    pay_rows = conn.execute(
                        "SELECT p.*, (SELECT COALESCE(SUM(a.amount_cents),0) FROM sales_payment_allocations a "
                        " WHERE a.payment_id=p.id AND a.voided_at='') AS allocated_cents "
                        "FROM sales_payments p WHERE p.status='posted'").fetchall()
                    advances_total = sum(max(0, int(p["amount_cents"] or 0) - int(p["allocated_cents"] or 0))
                                         for p in pay_rows)
                    month_start = _sales_today()[:8] + "01"
                    posted_total = sum(int(p["amount_cents"] or 0) for p in pay_rows)
                    posted_month = sum(int(p["amount_cents"] or 0) for p in pay_rows
                                       if (p["payment_date"] or "") >= month_start)
                    acct_rows = conn.execute("SELECT * FROM finance_accounts ORDER BY type DESC, name COLLATE NOCASE").fetchall()
                    accounts = []
                    for a in acct_rows:
                        tx_row = conn.execute(
                            "SELECT COALESCE(SUM(CASE WHEN direction='in' THEN amount_cents ELSE 0 END),0) AS inn, "
                            "COALESCE(SUM(CASE WHEN direction='out' THEN amount_cents ELSE 0 END),0) AS outt "
                            "FROM financial_transactions WHERE status='posted' AND account_id=?", (a["id"],)).fetchone()
                        accounts.append({"id": a["id"], "name": a["name"], "type": a["type"],
                                         "currency": a["currency"], "active": bool(a["active"]),
                                         "balance_in_cents": int(tx_row["inn"] or 0),
                                         "balance_out_cents": int(tx_row["outt"] or 0),
                                         "balance_cents": int(tx_row["inn"] or 0) - int(tx_row["outt"] or 0)})
                    self.json({
                        "currency": cur,
                        "receivables_total_cents": rec_total,
                        "overdue_total_cents": overdue_total,
                        "open_invoices": open_count,
                        "overdue_invoices": overdue_count,
                        "fiscal_pending_count": fiscal_pending_count,
                        "posted_payments_total_cents": posted_total,
                        "posted_payments_month_cents": posted_month,
                        "advances_available_total_cents": advances_total,
                        "accounts": accounts,
                        "payables_total_cents": 0,
                        "payables_integration": "purchases_pending",
                    })
                finally:
                    conn.close()
                return True

            if path == "/api/sales/finance/receivables" and method == "GET":
                user = self.require_auth()
                if not user:
                    return True
                limit, offset = page_args()
                status_f = qp("status").lower()
                if status_f and status_f not in SALES_FINANCIAL_STATUSES and status_f != "open":
                    raise _SalesError(400, "status invalido")
                contact_f = qp("contact_id")
                branch_f = qp("branch_id")
                term = qp("q").lower()
                conn = self.db()
                try:
                    _sales_require_permission(conn, user, "sales.finance.view")
                    allowed = _sales_branch_ids(conn, user)
                    if branch_f:
                        _sales_branch_or_error(conn, user, branch_f)
                        allowed = [branch_f] if branch_f in allowed else []
                    where = ["i.document_status='issued'"]
                    params = []
                    if contact_f:
                        where.append("i.contact_id=?")
                        params.append(contact_f)
                    if term:
                        like = "%" + term + "%"
                        where.append("(i.number LIKE ? COLLATE NOCASE OR c.name LIKE ? COLLATE NOCASE "
                                     "OR i.fiscal_document_number LIKE ? COLLATE NOCASE)")
                        params.extend([like, like, like])
                    rows = conn.execute(
                        "SELECT i.*, c.name AS contact_name, b.name AS branch_name, o.number AS order_number "
                        "FROM sales_invoices i LEFT JOIN contacts c ON c.id=i.contact_id "
                        "LEFT JOIN branches b ON b.id=i.branch_id LEFT JOIN sales_orders o ON o.id=i.sales_order_id "
                        "WHERE " + " AND ".join(where) + " ORDER BY i.due_date, i.issue_date, i.rowid",
                        params).fetchall()
                    out = []
                    for r in rows:
                        if not _org_is_bypass(user) and r["branch_id"] and r["branch_id"] not in allowed:
                            continue
                        fin = _sales_invoice_financial(conn, r)
                        if status_f:
                            if status_f == "open":
                                if not (fin["balance_due_cents"] > 0 and fin["financial_status"] in ("unpaid", "partially_paid", "overdue")):
                                    continue
                            elif fin["financial_status"] != status_f:
                                continue
                        item = _sales_invoice_public(r, financial=fin)
                        item["amount_due_cents"] = fin["balance_due_cents"]
                        out.append(item)
                    total = len(out)
                    page_items = out[offset:offset + limit]
                    self.json({"receivables": page_items,
                               "total_balance_cents": sum(max(0, x["balance_due_cents"]) for x in out),
                               "currency": _sales_currency(conn),
                               "pagination": {"total": total, "limit": limit, "offset": offset,
                                              "has_more": offset + len(page_items) < total}})
                finally:
                    conn.close()
                return True

            if path == "/api/sales/finance/advances" and method == "GET":
                user = self.require_auth()
                if not user:
                    return True
                limit, offset = page_args()
                contact_f = qp("contact_id")
                term = qp("q")
                conn = self.db()
                try:
                    _sales_require_permission(conn, user, "sales.payments.view")
                    where = ["p.status='posted'"]
                    params = []
                    if contact_f:
                        where.append("p.contact_id=?")
                        params.append(contact_f)
                    if term:
                        like = "%" + term + "%"
                        where.append("(p.number LIKE ? COLLATE NOCASE OR c.name LIKE ? COLLATE NOCASE "
                                     "OR p.reference LIKE ? COLLATE NOCASE)")
                        params.extend([like, like, like])
                    rows = conn.execute(
                        "SELECT p.*, c.name AS contact_name, pm.name AS payment_method_name, "
                        "fa.name AS account_name, "
                        "(SELECT COALESCE(SUM(a.amount_cents),0) FROM sales_payment_allocations a "
                        " WHERE a.payment_id=p.id AND a.voided_at='') AS allocated_cents "
                        "FROM sales_payments p LEFT JOIN contacts c ON c.id=p.contact_id "
                        "LEFT JOIN payment_methods pm ON pm.id=p.payment_method_id "
                        "LEFT JOIN finance_accounts fa ON fa.id=p.account_id WHERE " + " AND ".join(where) +
                        " ORDER BY p.payment_date DESC, p.created_at DESC, p.rowid DESC", params).fetchall()
                    advances = []
                    for r in rows:
                        item = _sales_payment_public(r)
                        if item.get("unapplied_cents", 0) > 0:
                            advances.append(item)
                    total = len(advances)
                    page_items = advances[offset:offset + limit]
                    self.json({"advances": page_items,
                               "total_available_cents": sum(x["unapplied_cents"] for x in advances),
                               "currency": _sales_currency(conn),
                               "pagination": {"total": total, "limit": limit, "offset": offset,
                                              "has_more": offset + len(page_items) < total}})
                finally:
                    conn.close()
                return True

            if path == "/api/sales/finance/accounts":
                user = self.require_auth()
                if not user:
                    return True
                data = real_body(required=False) if method in ("POST", "PATCH") else {}
                conn = self.db()
                try:
                    if method == "GET":
                        _sales_require_permission(conn, user, "sales.finance.view")
                        rows = conn.execute("SELECT * FROM finance_accounts ORDER BY type DESC, name COLLATE NOCASE").fetchall()
                        out = []
                        for a in rows:
                            tx_row = conn.execute(
                                "SELECT COALESCE(SUM(CASE WHEN direction='in' THEN amount_cents ELSE 0 END),0) AS inn, "
                                "COALESCE(SUM(CASE WHEN direction='out' THEN amount_cents ELSE 0 END),0) AS outt "
                                "FROM financial_transactions WHERE status='posted' AND account_id=?", (a["id"],)).fetchone()
                            out.append({"id": a["id"], "name": a["name"], "type": a["type"],
                                        "currency": a["currency"], "active": bool(a["active"]),
                                        "balance_in_cents": int(tx_row["inn"] or 0),
                                        "balance_out_cents": int(tx_row["outt"] or 0),
                                        "balance_cents": int(tx_row["inn"] or 0) - int(tx_row["outt"] or 0),
                                        "created_at": a["created_at"], "updated_at": a["updated_at"]})
                        self.json({"accounts": out, "currency": _sales_currency(conn)})
                        return True
                    if method == "POST":
                        _sales_require_permission(conn, user, "sales.finance.accounts.manage")
                        name = clean_str(data.get("name"), 120)
                        if not name:
                            raise _SalesError(400, "name requerido")
                        typ = clean_str(data.get("type"), 20).lower()
                        if typ not in ("cash", "bank"):
                            raise _SalesError(400, "type debe ser cash o bank")
                        cur = _sales_currency(conn, data.get("currency"))
                        aid = new_id("facc_")
                        ts = _cat_now()
                        conn.execute(
                            "INSERT INTO finance_accounts (id,name,type,currency,active,created_by,created_at,updated_at) "
                            "VALUES (?,?,?,?,1,?,?,?)", (aid, name, typ, cur, user["id"], ts, ts))
                        conn.commit()
                        self.audit("sales.finance_account_create", aid, {"name": name, "type": typ})
                        row = conn.execute("SELECT * FROM finance_accounts WHERE id=?", (aid,)).fetchone()
                        self.json({"account": {"id": row["id"], "name": row["name"], "type": row["type"],
                                               "currency": row["currency"], "active": bool(row["active"]),
                                               "balance_in_cents": 0, "balance_out_cents": 0,
                                               "balance_cents": 0}}, 201)
                        return True
                    return False
                finally:
                    conn.close()

            if path == "/api/sales/finance/transactions" and method == "GET":
                user = self.require_auth()
                if not user:
                    return True
                limit, offset = page_args()
                st_f = qp("status").lower()
                if st_f and st_f not in ("posted", "voided"):
                    raise _SalesError(400, "status invalido")
                account_f = qp("account_id")
                method_f = qp("payment_method_id")
                term = qp("q")
                dfrom = _sales_date(qp("from"), field="from") if qp("from") else ""
                dto = _sales_date(qp("to"), field="to") if qp("to") else ""
                conn = self.db()
                try:
                    _sales_require_permission(conn, user, "sales.payments.view")
                    where, params = [], []
                    if st_f:
                        where.append("ft.status=?")
                        params.append(st_f)
                    if account_f:
                        where.append("ft.account_id=?")
                        params.append(account_f)
                    if method_f:
                        where.append("ft.payment_method_id=?")
                        params.append(method_f)
                    if dfrom:
                        where.append("ft.transaction_date>=?")
                        params.append(dfrom)
                    if dto:
                        where.append("ft.transaction_date<=?")
                        params.append(dto)
                    if term:
                        like = "%" + term + "%"
                        where.append("(ft.reference LIKE ? COLLATE NOCASE OR ft.source_id LIKE ? COLLATE NOCASE "
                                     "OR c.name LIKE ? COLLATE NOCASE)")
                        params.extend([like, like, like])
                    wsql = (" WHERE " + " AND ".join(where)) if where else ""
                    base = (" FROM financial_transactions ft LEFT JOIN payment_methods pm ON pm.id=ft.payment_method_id "
                            "LEFT JOIN contacts c ON c.id=ft.contact_id LEFT JOIN finance_accounts fa ON fa.id=ft.account_id ")
                    total = conn.execute("SELECT COUNT(*)" + base + wsql, params).fetchone()[0]
                    rows = conn.execute(
                        "SELECT ft.*, pm.name AS payment_method_name, c.name AS contact_name, fa.name AS account_name" +
                        base + wsql + " ORDER BY ft.transaction_date DESC, ft.created_at DESC, ft.rowid DESC LIMIT ? OFFSET ?",
                        params + [limit, offset]).fetchall()
                    out = []
                    for r in rows:
                        out.append({
                            "id": r["id"], "source_type": r["source_type"], "source_id": r["source_id"],
                            "direction": r["direction"], "amount": r["amount_cents"],
                            "amount_cents": r["amount_cents"], "currency": r["currency"],
                            "payment_method_id": r["payment_method_id"] or "",
                            "payment_method_name": r["payment_method_name"] or "",
                            "account_id": r["account_id"] or "", "account_name": r["account_name"] or "",
                            "contact_id": r["contact_id"] or "", "contact_name": r["contact_name"] or "",
                            "transaction_date": r["transaction_date"], "reference": r["reference"],
                            "status": r["status"], "created_at": r["created_at"],
                            "created_by": r["created_by"], "voided_at": r["voided_at"],
                            "voided_by": r["voided_by"]})
                    self.json({"transactions": out,
                               "pagination": {"total": total, "limit": limit, "offset": offset,
                                              "has_more": offset + len(out) < total}})
                finally:
                    conn.close()
                return True

            if path == "/api/sales/finance/reversals" and method == "GET":
                user = self.require_auth()
                if not user:
                    return True
                conn = self.db()
                try:
                    _sales_require_permission(conn, user, "sales.payments.view")
                    rows = conn.execute(
                        "SELECT ft.*, pm.name AS payment_method_name, c.name AS contact_name, "
                        "fa.name AS account_name, p.number AS payment_number, p.void_reason AS payment_void_reason, "
                        "p.voided_by AS payment_voided_by, p.voided_at AS payment_voided_at "
                        "FROM financial_transactions ft LEFT JOIN payment_methods pm ON pm.id=ft.payment_method_id "
                        "LEFT JOIN contacts c ON c.id=ft.contact_id "
                        "LEFT JOIN finance_accounts fa ON fa.id=ft.account_id "
                        "LEFT JOIN sales_payments p ON p.id=ft.source_id AND ft.source_type='sales_payment' "
                        "WHERE ft.status='voided' ORDER BY ft.voided_at DESC, ft.rowid DESC LIMIT 500").fetchall()
                    reversals = []
                    for r in rows:
                        reversals.append({
                            "id": r["id"], "source_type": r["source_type"], "source_id": r["source_id"],
                            "payment_id": r["source_id"] if r["source_type"] == "sales_payment" else "",
                            "payment_number": r["payment_number"] or "",
                            "amount_cents": r["amount_cents"], "currency": r["currency"],
                            "contact_name": r["contact_name"] or "",
                            "payment_method_name": r["payment_method_name"] or "",
                            "account_name": r["account_name"] or "",
                            "transaction_date": r["transaction_date"], "reference": r["reference"],
                            "voided_by": r["voided_by"] or r["payment_voided_by"] or "",
                            "voided_at": r["voided_at"] or r["payment_voided_at"] or "",
                            "void_reason": r["payment_void_reason"] or ""})
                    posted = conn.execute(
                        "SELECT p.*, c.name AS contact_name, pm.name AS payment_method_name, fa.name AS account_name "
                        "FROM sales_payments p LEFT JOIN contacts c ON c.id=p.contact_id "
                        "LEFT JOIN payment_methods pm ON pm.id=p.payment_method_id "
                        "LEFT JOIN finance_accounts fa ON fa.id=p.account_id "
                        "WHERE p.status='posted' ORDER BY p.posted_at DESC, p.rowid DESC LIMIT 200").fetchall()
                    reversible = []
                    for p in posted:
                        alloc = conn.execute("SELECT COALESCE(SUM(amount_cents),0) FROM sales_payment_allocations "
                                             "WHERE payment_id=? AND voided_at=''", (p["id"],)).fetchone()[0]
                        d = _sales_payment_public(p, allocations=[])
                        d["allocated_cents"] = int(alloc or 0)
                        d["unapplied_cents"] = max(0, int(p["amount_cents"] or 0) - int(alloc or 0))
                        reversible.append(d)
                    self.json({"reversals": reversals, "reversible_payments": reversible})
                finally:
                    conn.close()
                return True

            if path == "/api/sales/finance/payables" and method == "GET":
                user = self.require_auth()
                if not user:
                    return True
                conn = self.db()
                try:
                    _sales_require_permission(conn, user, "sales.finance.view")
                    self.json({"payables": [], "total_balance_cents": 0, "currency": _sales_currency(conn),
                               "message": "Cuentas por pagar: punto de integracion preparado; el modulo de Compras aun no existe en esta base.",
                               "integration": {"source": "purchases", "status": "pending"}})
                finally:
                    conn.close()
                return True

            # ---------------- saldos pendientes e historial por cliente ----------------
            if path == "/api/sales/balances" and method == "GET":
                user = self.require_auth()
                if not user:
                    return True
                contact_f = qp("contact_id")
                conn = self.db()
                try:
                    where = ["i.document_status='issued'"]
                    params = []
                    if contact_f:
                        where.append("i.contact_id=?")
                        params.append(contact_f)
                    if not _org_is_bypass(user):
                        allowed = _sales_branch_ids(conn, user)
                        if allowed:
                            where.append("(i.branch_id IS NULL OR i.branch_id IN (%s))" % ",".join("?" * len(allowed)))
                            params.extend(allowed)
                        else:
                            where.append("i.branch_id IS NULL")
                    wsql = " WHERE " + " AND ".join(where)
                    rows = conn.execute(
                        "SELECT i.*, c.name AS contact_name FROM sales_invoices i "
                        "LEFT JOIN contacts c ON c.id=i.contact_id" + wsql +
                        " ORDER BY i.due_date, i.issue_date, i.rowid LIMIT 500", params).fetchall()
                    out = []
                    for r in rows:
                        fin = _sales_invoice_financial(conn, r)
                        if fin["balance_due_cents"] <= 0:
                            continue
                        out.append({"id": r["id"], "number": r["number"], "contact_id": r["contact_id"],
                                    "contact_name": r["contact_name"] or "", "issue_date": r["issue_date"],
                                    "due_date": r["due_date"], "status": r["status"],
                                    "document_status": r["document_status"],
                                    "financial_status": fin["financial_status"],
                                    "currency": r["currency"],
                                    "grand_total": r["grand_total_cents"],
                                    "paid_total": fin["paid_total_cents"],
                                    "credited_total": fin["credited_total_cents"],
                                    "balance_due": fin["balance_due_cents"]})
                    total = sum(x["balance_due"] for x in out)
                    self.json({"invoices": out, "total_balance": total, "currency": _sales_currency(conn)})
                finally:
                    conn.close()
                return True
            m = re.match(r"^/api/sales/customers/([A-Za-z0-9_]+)/history$", path)
            if m and method == "GET":
                cid = m.group(1)
                user = self.require_auth()
                if not user:
                    return True
                conn = self.db()
                try:
                    c = conn.execute("SELECT * FROM contacts WHERE id=?", (cid,)).fetchone()
                    if not c:
                        self.json({"error": "contacto no encontrado"}, 404)
                        return True
                    allowed = _sales_branch_ids(conn, user)
                    quotes = conn.execute(
                        "SELECT q.*, c.name AS contact_name FROM sales_quotes q LEFT JOIN contacts c ON c.id=q.contact_id "
                        "WHERE q.contact_id=? ORDER BY q.issue_date DESC, q.rowid DESC LIMIT 100", (cid,)).fetchall()
                    orders_rows = conn.execute(
                        "SELECT o.*, c.name AS contact_name, b.name AS branch_name FROM sales_orders o "
                        "LEFT JOIN contacts c ON c.id=o.contact_id LEFT JOIN branches b ON b.id=o.branch_id "
                        "WHERE o.contact_id=? ORDER BY o.issue_date DESC, o.rowid DESC LIMIT 100", (cid,)).fetchall()
                    if not _org_is_bypass(user):
                        orders_rows = [r for r in orders_rows if r["branch_id"] in allowed]
                    inv_rows = conn.execute(
                        "SELECT i.*, c.name AS contact_name FROM sales_invoices i "
                        "LEFT JOIN contacts c ON c.id=i.contact_id WHERE i.contact_id=? "
                        "ORDER BY i.issue_date DESC, i.rowid DESC LIMIT 200", (cid,)).fetchall()
                    if not _org_is_bypass(user):
                        inv_rows = [r for r in inv_rows if (not r["branch_id"] or r["branch_id"] in allowed)]
                    pay_rows = conn.execute(
                        "SELECT p.*, c.name AS contact_name, pm.name AS payment_method_name FROM sales_payments p "
                        "LEFT JOIN contacts c ON c.id=p.contact_id LEFT JOIN payment_methods pm ON pm.id=p.payment_method_id "
                        "WHERE p.contact_id=? ORDER BY p.payment_date DESC, p.rowid DESC LIMIT 100", (cid,)).fetchall()
                    ret_rows = conn.execute(
                        "SELECT r.*, c.name AS contact_name, i.number AS invoice_number, b.name AS branch_name "
                        "FROM sales_returns r LEFT JOIN contacts c ON c.id=r.contact_id "
                        "LEFT JOIN sales_invoices i ON i.id=r.invoice_id LEFT JOIN branches b ON b.id=r.branch_id "
                        "WHERE r.contact_id=? ORDER BY r.return_date DESC, r.rowid DESC LIMIT 100", (cid,)).fetchall()
                    if not _org_is_bypass(user):
                        ret_rows = [r for r in ret_rows if r["branch_id"] in allowed]
                    inv_out = []
                    balance_total = 0
                    for r in inv_rows:
                        fin = _sales_invoice_financial(conn, r)
                        inv_out.append(_sales_invoice_public(r, financial=fin))
                        if r["document_status"] == "issued" and fin["balance_due_cents"] > 0:
                            balance_total += fin["balance_due_cents"]
                    self.json({"contact": _contact_public(c),
                               "quotes": [_sales_quote_public(r) for r in quotes],
                               "orders": [_sales_order_public(r) for r in orders_rows],
                               "invoices": inv_out,
                               "returns": [_sales_return_public(r) for r in ret_rows],
                               "payments": [_sales_payment_public(r) for r in pay_rows],
                               "total_balance": balance_total})
                finally:
                    conn.close()
                return True
            return False
        except (_SalesError, _InvError) as e:
            if getattr(e, "code", "") == "permission_denied":
                try:
                    self.audit("sales.permission_denied", path,
                               {"error": e.message, "permission": (getattr(e, "details", None) or {}).get("permission", "")})
                except Exception:
                    pass
            fail(e)
            return True

    def require_super(self):
        user = self.require_auth()
        if not user:
            return None
        if not user.get("is_super"):
            self.json({"error": "solo el administrador de la plataforma"}, 403)
            return None
        return user

    def _require_admin(self):
        return self.require_admin()

    def audit(self, action, resource="", detail=None, company_id=None):
        """Audita una accion sensible sin tumbar nunca la peticion.

        El evento se persiste primero en el outbox del tenant (durable) y
        luego se intenta entregar a la central. Si la entrega falla, la fila
        queda pendiente con attempts/last_error y se reintenta en el proximo
        flush: el evento no desaparece en silencio. Si ni siquiera el outbox
        se puede escribir se deja log ERROR (visible en el log del servidor).
        Las operaciones ya hicieron commit de negocio antes de llamar aqui,
        asi que jamas se revierte el negocio por un fallo de auditoria."""
        try:
            user = self.session_user()
            if not user:
                return
            ip = self.client_address[0] if self.client_address else ""
            cid = company_id or user.get("company_id") or None
            try:
                tconn = tenant_db(cid)
            except Exception:
                tconn = None
            if tconn is not None:
                try:
                    _audit_enqueue(tconn, user, action, resource, detail,
                                   company_id=company_id, ip=ip)
                    _flush_audit_outbox(tconn, cid)
                    return
                except Exception:
                    pass  # cae al registro directo abajo; nada se pierde aun
                finally:
                    tconn.close()
            # Sin tenant disponible (p. ej. login/setup): registro directo en
            # la central, como antes de existir el outbox.
            conn = get_db()
            try:
                _audit(conn, user, action, resource, detail, ip=ip, company_id=company_id)
                conn.commit()
            finally:
                conn.close()
        except Exception as e:
            print("ERP: ERROR no se pudo registrar auditoria (%s %s): %s" % (action, resource, e), flush=True)

    def _new_session(self, user_id, company_id=""):
        token = secrets.token_hex(32)
        conn = get_db()
        try:
            conn.execute("INSERT INTO sessions (token, user_id, company_id, created_at, expires_at) VALUES (?,?,?,?,?)",
                         (_token_hash(token), user_id, company_id or "", now_iso(), time.time() + SESSION_DAYS * 86400))
            conn.commit()
        finally:
            conn.close()
        return token

    def _login_blocked(self, key):
        conn = get_db()
        try:
            conn.execute("DELETE FROM login_attempts WHERE ts<?", (time.time() - 600,))
            conn.commit()
            n = conn.execute("SELECT COUNT(*) c FROM login_attempts WHERE key=?", (key,)).fetchone()["c"]
            return n >= 10
        finally:
            conn.close()

    def _login_fail(self, key):
        conn = get_db()
        try:
            conn.execute("INSERT INTO login_attempts (key, ts) VALUES (?,?)", (key, time.time()))
            conn.commit()
        finally:
            conn.close()

    # ---- despacho a modulos ----
    def _dispatch_module(self, method, path, query):
        """True si alguna ruta de modulo coincidio (y ya respondio)."""
        self.session_user()  # peek: fija la empresa en contexto si hay sesion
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
                if getattr(_LOCAL, "company_id", None) and not module_enabled(mid):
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

    def _ai_chat(self, data, user):
        _req_id = str(data.get("req_id") or "").strip()[:80] or None
        _ev = _ai_begin(user["id"], _req_id)
        conn = self.tenant_conn(user)
        try:
            cfg = _ai_config(conn)
            if not cfg["configured"]:
                return self.json({"error": "La IA no está configurada. Un administrador debe elegir proveedor, modelo y API key en Cuenta → Inteligencia artificial.", "code": "ai_not_configured"}, 400)
            raw_msgs = data.get("messages") or []
            history = []
            for mitem in raw_msgs[-50:]:
                if not isinstance(mitem, dict):
                    continue
                role = mitem.get("role")
                content = str(mitem.get("content") or "").strip()[:8000]
                if role in ("user", "assistant") and content:
                    history.append({"role": role, "content": content})
            if not history or history[-1]["role"] != "user":
                return self.json({"error": "envía al menos un mensaje"}, 400)
            conv_id, _upd = _persist_ai_conversation(conn, user["id"], data.get("conversation_id"), history)
            _ctx = data.get("context") if isinstance(data.get("context"), dict) else {}
            _mod = str(_ctx.get("modulo") or "").strip()[:40]
            if not re.fullmatch(r"[a-z0-9_-]+", _mod or ""):
                _mod = ""
            _meses = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"]
            _now = time.gmtime()
            _fecha = "%d de %s de %d" % (_now.tm_mday, _meses[_now.tm_mon - 1], _now.tm_year)
            system_extra = ("Contexto actual: fecha %s; usuario %s (%s); empresa %s%s." % (
                _fecha, user.get("name") or user.get("username") or user["id"], user.get("role") or "usuario",
                get_setting(conn, "company", "") or "sin nombre",
                ("; modulo/pagina actual: " + _mod) if _mod else ""))
            tools = all_tools(conn)
            by_name = {t["name"]: t for t in tools}
            for _step in range(5):
                if _ev is not None and _ev.is_set():
                    return self.json({"reply": "", "stopped": True, "conversation_id": conv_id, "updated_at": now_iso()})
                try:
                    text, calls = _provider_call(cfg, history, tools, system_extra)
                except AIError as e:
                    return self.json({"error": str(e)}, 502)
                if not calls:
                    _final = text or "(sin respuesta del modelo)"
                    _persist_ai_conversation(conn, user["id"], conv_id, history + [{"role": "assistant", "content": _final}])
                    return self.json({"reply": _final, "conversation_id": conv_id, "updated_at": now_iso()})
                if _ev is not None and _ev.is_set():
                    return self.json({"reply": "", "stopped": True, "conversation_id": conv_id, "updated_at": now_iso()})
                history.append({"role": "assistant_tool", "calls": calls})
                pendientes = []
                for call in calls:
                    if _ev is not None and _ev.is_set():
                        return self.json({"reply": "", "stopped": True, "conversation_id": conv_id, "updated_at": now_iso()})
                    tool = by_name.get(call["name"])
                    if tool is None:
                        result = {"error": "herramienta desconocida: " + call["name"]}
                    elif tool.get("admin") and user["role"] != "admin" and not user.get("is_super"):
                        result = {"error": "esta accion requiere ser administrador"}
                    elif tool.get("destructive"):
                        pendientes.append((tool, call))
                        continue
                    else:
                        try:
                            result = _exec_tool(tool, user, call["args"])
                        except Exception as e:
                            result = {"error": "la herramienta %s fallo: %s" % (call["name"], str(e)[:200])}
                        history.append({"role": "tool", "id": call["id"], "name": call["name"],
                                        "content": json.dumps(result, ensure_ascii=False)[:8000]})
                        print("ERP-IA: herramienta %s ejecutada por %s" % (call["name"], user["username"]), flush=True)
                        continue
                    history.append({"role": "tool", "id": call["id"], "name": call["name"],
                                    "content": json.dumps(result, ensure_ascii=False)[:8000]})
                if pendientes:
                    # Todas las acciones de escritura de este paso quedan en cola:
                    # el chat las confirma una por una y luego continua el turno.
                    actions = []
                    for tool, call in pendientes:
                        token = secrets.token_hex(16)
                        conn.execute("INSERT INTO ai_pending (token, user_id, tool, args_json, expires_at) VALUES (?,?,?,?,?)",
                                     (token, user["id"], tool["name"], json.dumps(call["args"] or {}, ensure_ascii=False), time.time() + 600))
                        actions.append({"token": token, "tool": tool["name"], "label": tool["label"], "args": call["args"]})
                    conn.commit()
                    _reply = text or ("Necesito tu confirmación para: " + ", ".join(a["label"] for a in actions) + ".")
                    _persist_ai_conversation(conn, user["id"], conv_id, history + [{"role": "assistant", "content": _reply}])
                    return self.json({
                        "reply": _reply,
                        "conversation_id": conv_id,
                        "updated_at": now_iso(),
                        "pending_action": actions[0],
                        "pending_actions": actions,
                    })
            _final = text or "No pude completar la acción en varios pasos. Intenta reformular la petición."
            _persist_ai_conversation(conn, user["id"], conv_id, history + [{"role": "assistant", "content": _final}])
            return self.json({"reply": _final, "conversation_id": conv_id, "updated_at": now_iso()})
        finally:
            _ai_end(user["id"], _req_id, _ev)
            conn.close()

    def _serve_static_file(self, fpath, security_override=None):
        if not os.path.isfile(fpath):
            self.json({"error": "no encontrado"}, 404)
            return
        try:
            st = os.stat(fpath)
        except OSError:
            return self.json({"error": "no encontrado"}, 404)
        etag = '"%d-%d"' % (st.st_size, st.st_mtime_ns)
        versioned = "v" in parse_qs(urlparse(self.path).query)
        cache_ctl = "public, max-age=31536000, immutable" if versioned else "no-cache"
        inm = self.headers.get("If-None-Match", "")
        if inm and etag in inm:
            self.send_response(304)
            self.send_header("ETag", etag)
            self.send_header("Cache-Control", cache_ctl)
            for k, v in {**self._security_headers(), **(security_override or {})}.items():
                self.send_header(k, v)
            self.end_headers()
            return
        with open(fpath, "rb") as fh:
            raw = fh.read()
        ext = os.path.splitext(fpath)[1]
        body = raw
        gz = False
        if (len(raw) > 1024 and ext in (".js", ".css", ".html", ".svg", ".json", ".txt", ".webmanifest")
                and "gzip" in (self.headers.get("Accept-Encoding") or "")):
            body = _gzip_cached(fpath, st.st_mtime_ns, raw)
            gz = True
        self.send_response(200)
        self.send_header("Content-Type", MIME.get(ext, "application/octet-stream"))
        self.send_header("Content-Length", str(len(body)))
        self.send_header("ETag", etag)
        if gz:
            self.send_header("Content-Encoding", "gzip")
            self.send_header("Vary", "Accept-Encoding")
        for k, v in {**self._security_headers(), **(security_override or {})}.items():
            self.send_header(k, v)
        self.send_header("Cache-Control", cache_ctl)
        self.end_headers()
        self.wfile.write(body)

    def _serve_core_static(self, fname):
        self._serve_static_file(os.path.join(BASE, "app", fname))

    def _serve_module_page(self, mid, fname):
        self.session_user()  # peek: fija la empresa en contexto si hay sesion
        m = REGISTRY.get(mid)
        if not m or not m["loaded"] or not module_enabled(mid):
            self.json({"error": "modulo no encontrado o desactivado"}, 404)
            return
        if os.path.splitext(fname)[1] not in STATIC_EXTS:
            self.json({"error": "no encontrado"}, 404)
            return
        self._serve_static_file(os.path.join(m["app_dir"], fname))

    # ---------- envoltorios: anti-crash + chequeo de Origin en mutaciones ----------
    _MUTATION_EXEMPT = ("/api/logout", "/api/login", "/api/setup", "/api/track",
                       "/api/change-password", "/api/ai/chat", "/api/ai/cancel", "/api/ai/stop")

    def _guarded(self, fn, mutating=False):
        _LOCAL.company_id = None  # cada peticion empieza sin empresa; la fija la sesion
        if mutating and not self._mutation_ok():
            return self.json({"error": "origen no permitido"}, 403)
        if mutating and _strip_prefix(urlparse(self.path).path) not in self._MUTATION_EXEMPT:
            _u = self.session_user()
            if _u:
                _c = get_db()
                try:
                    _ro = _readonly_block(_c, _u)
                finally:
                    _c.close()
                if _ro:
                    return self.json({"error": _ro}, 403)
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

    def do_PUT(self):
        self._guarded(self._do_PUT, mutating=True)

    def _do_PUT(self):
        parsed = urlparse(self.path)
        path, q = _strip_prefix(parsed.path), parse_qs(parsed.query)
        if self._prefs_route("PUT", path):
            return
        if self._contacts_route("PUT", path, q):
            return
        self.json({"error": "no encontrado"}, 404)

    def do_DELETE(self):
        self._guarded(self._do_DELETE, mutating=True)

    def _prefs_route(self, method, path):
        if path != "/api/prefs":
            return False
        user = self.require_auth()
        if not user:
            return True
        conn = get_db()
        try:
            if method in ("PATCH", "POST", "PUT"):
                data = self.body()
                if data is None:
                    self.json({"error": "datos invalidos"}, 400)
                    return True
                src = data.get("prefs", data)
                if not isinstance(src, dict):
                    self.json({"error": "prefs debe ser un objeto"}, 400)
                    return True
                changed = []
                for k, v in src.items():
                    k = clean_str(k, 80)
                    if not re.match(r"^[A-Za-z0-9_.:-]{1,80}$", k):
                        continue
                    raw = json.dumps(v, ensure_ascii=False)
                    if len(raw) > 4000:
                        self.json({"error": "preferencia demasiado grande"}, 400)
                        return True
                    conn.execute(
                        "INSERT INTO user_prefs (user_id,company_id,key,value,updated_at) VALUES (?,?,?,?,?) "
                        "ON CONFLICT(user_id,company_id,key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
                        (user["id"], user.get("company_id") or "", k, raw, now_iso()))
                    changed.append(k)
                conn.commit()
                self.json({"ok": True, "changed": changed})
                return True
            rows = conn.execute(
                "SELECT key, value FROM user_prefs WHERE user_id=? AND company_id=?",
                (user["id"], user.get("company_id") or "")).fetchall()
            out = {}
            for r in rows:
                if not (r["key"] or "").startswith("ui."):
                    continue
                try:
                    out[r["key"]] = json.loads(r["value"])
                except Exception:
                    out[r["key"]] = r["value"]
            self.json({"prefs": out})
        finally:
            conn.close()
        return True

    # ---------- GET ----------
    def _do_GET(self):
        parsed = urlparse(self.path)
        raw_path = parsed.path
        if raw_path in ("/", "/index.html", "/landing", "/landing/"):
            try:
                _ec = get_db()
                try:
                    _record_event(_ec, "visit", path="/", referrer=self.headers.get("Referer", ""),
                                  ip=self.client_address[0] if self.client_address else "")
                    _ec.commit()
                finally:
                    _ec.close()
            except Exception:
                pass
            return self._serve_static_file(os.path.join(LANDING_DIR, "index.html"))
        if raw_path == "/super" or raw_path.startswith("/super/"):
            _fname = raw_path[len("/super/"):].strip("/") or "index.html"
            if "/" in _fname or os.path.splitext(_fname)[1] not in STATIC_EXTS:
                return self.json({"error": "no encontrado"}, 404)
            return self._serve_static_file(os.path.join(BASE, "super", _fname))
        if raw_path.startswith("/landing/"):
            _fname = os.path.basename(raw_path)
            if _fname and os.path.splitext(_fname)[1] in STATIC_EXTS:
                return self._serve_static_file(os.path.join(LANDING_DIR, _fname))
        path, q = _strip_prefix(raw_path), parse_qs(parsed.query)
        if self._prefs_route("GET", path):
            return
        if (self._org_route("GET", path, q) or self._contacts_route("GET", path, q)
                or self._products_route("GET", path, q)
                or self._inventory_route("GET", path, q)
                or self._sales_route("GET", path, q)):
            return
        if path == "/ui-kit" or path.startswith("/ui-kit/"):
            # Laboratorio y sus assets: la MISMA guardia para HTML, JS y CSS.
            # Solo admin de tenant o super; no es un modulo comercial.
            user = self.require_auth()
            if not user:
                return
            if not (user.get("is_super") or user.get("role") == "admin"):
                self.audit("ui_kit_denied", user.get("id") or "")
                return self.json({"error": "catalogo interno: solo administradores"}, 403)
            fname = path[len("/ui-kit/"):].strip("/") if path != "/ui-kit" else "index.html"
            if not fname or "/" in fname or fname.startswith(".") or os.path.splitext(fname)[1] not in STATIC_EXTS:
                return self.json({"error": "no encontrado"}, 404)
            # Solo el frame de preview puede incrustarse y exclusivamente en el
            # mismo origen (el selector de viewport usa media queries reales).
            # El resto del laboratorio conserva DENY/frame-ancestors 'none'.
            override = None
            if fname == "frame.html":
                csp = self._security_headers()["Content-Security-Policy"].replace("frame-ancestors 'none'", "frame-ancestors 'self'")
                override = {"Content-Security-Policy": csp, "X-Frame-Options": "SAMEORIGIN"}
            return self._serve_static_file(os.path.join(BASE, "ui-kit", fname), security_override=override)
        if path == "/super" or path.startswith("/super/"):
            _fname = path[len("/super/"):].strip("/") or "index.html"
            if "/" in _fname or os.path.splitext(_fname)[1] not in STATIC_EXTS:
                return self.json({"error": "no encontrado"}, 404)
            return self._serve_static_file(os.path.join(BASE, "super", _fname))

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
            _cdb = get_db()
            try:
                _mode, _amsg = _subscription_access(_cdb, user)
            finally:
                _cdb.close()
            if user.get("company_id"):
                conn = self.tenant_conn(user)
                try:
                    self.json({"user": user, "currency": get_setting(conn, "currency", "RD$"),
                               "ai_enabled": get_setting(conn, "ai_enabled", "0") == "1",
                               "company": get_setting(conn, "company", ""), "access_mode": _mode, "access_message": _amsg,
                               "logo_url": APP_PREFIX + "/api/company-logo" if get_setting(conn, "company_logo", "") else ""})
                finally:
                    conn.close()
            else:
                self.json({"user": user, "currency": "RD$", "ai_enabled": False, "company": "", "access_mode": _mode, "access_message": _amsg, "logo_url": ""})
            return
        if path == "/api/settings":
            if not self.require_auth():
                return
            conn = self.db()
            try:
                self.json({"currency": get_setting(conn, "currency", "RD$"),
                           "company": get_setting(conn, "company", ""),
                           "logo_url": APP_PREFIX + "/api/company-logo" if get_setting(conn, "company_logo", "") else ""})
            finally:
                conn.close()
            return
        if path == "/api/home-order":
            user = self.require_auth()
            if not user:
                return
            _cdb = get_db()
            try:
                _row = _cdb.execute("SELECT value FROM user_prefs WHERE user_id=? AND company_id=? AND key='home_order'",
                                    (user["id"], user.get("company_id") or "")).fetchone()
            finally:
                _cdb.close()
            _order = []
            if _row:
                try:
                    _order = _clean_home_order(json.loads(_row["value"] or "[]"))
                except Exception:
                    _order = []
            self.json({"order": _order})
            return
        if path == "/api/ai/settings":
            if not self.require_auth():
                return
            conn = self.db()
            try:
                self.json(_ai_public_status(conn))
            finally:
                conn.close()
            return
        if path == "/api/ai/history":
            user = self.require_auth()
            if not user:
                return
            conn = self.db()
            try:
                cid = _ai_latest_conversation(conn, user["id"])
                msgs, title, updated_at = [], "", ""
                if cid:
                    row = conn.execute("SELECT title, messages_json, updated_at FROM ai_conversations WHERE id=?", (cid,)).fetchone()
                    if row:
                        title = row["title"]
                        updated_at = row["updated_at"] or ""
                        try:
                            parsed = json.loads(row["messages_json"] or "[]")
                            msgs = parsed if isinstance(parsed, list) else []
                        except Exception:
                            msgs = []
                self.json({"messages": msgs, "conversation_id": cid, "title": title, "updated_at": updated_at})
            finally:
                conn.close()
            return
        if path == "/api/ai/pending":
            user = self.require_auth()
            if not user:
                return
            conn = self.db()
            try:
                conn.execute("DELETE FROM ai_pending WHERE expires_at<?", (time.time(),))
                conn.commit()
                rows = conn.execute("SELECT * FROM ai_pending WHERE user_id=? ORDER BY rowid", (user["id"],)).fetchall()
                by_name = {t["name"]: t for t in all_tools(conn)}
                actions = []
                for r in rows:
                    tool = by_name.get(r["tool"])
                    if not tool:
                        continue
                    try:
                        args = json.loads(r["args_json"] or "{}")
                    except Exception:
                        args = {}
                    actions.append({"token": r["token"], "tool": r["tool"], "label": tool["label"], "args": args})
                self.json({"pending_actions": actions})
            finally:
                conn.close()
            return
        if path == "/api/ai/conversations":
            user = self.require_auth()
            if not user:
                return
            conn = self.db()
            try:
                _ai_latest_conversation(conn, user["id"])
                rows = conn.execute("SELECT id, title, messages_json, updated_at FROM ai_conversations WHERE user_id=? ORDER BY updated_at DESC LIMIT 50", (user["id"],)).fetchall()
                out = []
                for r in rows:
                    try:
                        cnt = len(json.loads(r["messages_json"] or "[]"))
                    except Exception:
                        cnt = 0
                    out.append({"id": r["id"], "title": r["title"], "updated_at": r["updated_at"], "count": cnt})
                self.json({"conversations": out})
            finally:
                conn.close()
            return
        m = re.match(r"^/api/ai/conversations/([A-Za-z0-9_]+)$", path)
        if m:
            user = self.require_auth()
            if not user:
                return
            conn = self.db()
            try:
                row = conn.execute("SELECT title, messages_json, updated_at FROM ai_conversations WHERE id=? AND user_id=?", (m.group(1), user["id"])).fetchone()
                if not row:
                    return self.json({"error": "conversación no encontrada"}, 404)
                try:
                    msgs = json.loads(row["messages_json"] or "[]")
                except Exception:
                    msgs = []
                self.json({"id": m.group(1), "title": row["title"], "updated_at": row["updated_at"], "messages": msgs if isinstance(msgs, list) else []})
            finally:
                conn.close()
            return
        if path == "/api/company-logo":
            user = self.require_auth()
            if not user:
                return
            conn = self.db()
            try:
                fname = get_setting(conn, "company_logo", "")
            finally:
                conn.close()
            if not fname or fname != os.path.basename(fname):
                self.json({"error": "sin logo"}, 404)
                return
            cid = user.get("company_id") or ""
            fpath = os.path.join(BASE, "uploads", cid, fname) if cid else os.path.join(BASE, "uploads", fname)
            if not os.path.isfile(fpath) and cid == "co_default":
                legacy = os.path.join(BASE, "uploads", fname)
                if os.path.isfile(legacy):
                    fpath = legacy
            if not os.path.isfile(fpath):
                self.json({"error": "sin logo"}, 404)
                return
            self.serve_photo(fpath, "image/jpeg")
            return
        if path == "/api/search":
            user = self.require_auth()
            if not user:
                return
            q = (q.get("q") or [""])[0]
            conn = self.db()
            try:
                self.json({"items": _search_items(conn, user, q), "ai_configured": _ai_config(conn)["configured"]})
            finally:
                conn.close()
            return
        if path == "/api/modules":
            if not self.require_auth():
                return
            conn = self.db()
            try:
                mods = [module_public(m, conn) for m in sorted(REGISTRY.values(), key=lambda x: (x["order"], x["id"]))]
                self.json({"modules": mods})
            finally:
                conn.close()
            return
        if path == "/api/dashboard":
            if not self.require_auth():
                return
            conn = self.db()
            try:
                tiles = []
                for m in enabled_modules(conn):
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
        if path == "/api/super/stats":
            if not self.require_super():
                return
            conn = get_db()
            try:
                self.json(_super_stats(conn))
            finally:
                conn.close()
            return
        if path == "/api/super/plans":
            if not self.require_super():
                return
            conn = get_db()
            try:
                rows = conn.execute("SELECT * FROM plans ORDER BY price_cents, name").fetchall()
                self.json({"plans": [_plan_public(r) for r in rows]})
            finally:
                conn.close()
            return
        if path == "/api/super/subscriptions":
            if not self.require_super():
                return
            conn = get_db()
            try:
                rows = conn.execute("""SELECT s.*, co.name AS company_name, p.name AS plan_name
                    FROM subscriptions s JOIN companies co ON co.id=s.company_id
                    LEFT JOIN plans p ON p.id=s.plan_id ORDER BY s.rowid DESC LIMIT 100""").fetchall()
                out = []
                for r in rows:
                    d = _subscription_public(r)
                    d["company_name"] = r["company_name"]
                    out.append(d)
                self.json({"subscriptions": out})
            finally:
                conn.close()
            return
        if path == "/api/super/audit":
            if not self.require_super():
                return
            conn = get_db()
            try:
                try:
                    lim = max(1, min(200, int((q.get("limit") or ["50"])[0])))
                except (TypeError, ValueError):
                    lim = 50
                fcompany = clean_str((q.get("company_id") or [""])[0], 40)
                sql = """SELECT a.*, co.name AS company_name FROM audit_events a
                         LEFT JOIN companies co ON co.id=a.company_id WHERE 1=1"""
                args = []
                if fcompany:
                    sql += " AND a.company_id=?"
                    args.append(fcompany)
                rows = conn.execute(sql + " ORDER BY a.rowid DESC LIMIT ?", args + [lim]).fetchall()
                self.json({"events": [{"id": r["id"], "company_id": r["company_id"], "company_name": r["company_name"] or "",
                                        "actor": r["actor"], "action": r["action"], "resource": r["resource"],
                                        "detail": r["detail"], "ip": r["ip"], "created_at": r["created_at"]} for r in rows]})
            finally:
                conn.close()
            return
        if path == "/api/companies":
            if not self.require_super():
                return
            conn = get_db()
            try:
                rows = conn.execute("SELECT * FROM companies ORDER BY created_at, name").fetchall()
                self.json({"companies": [_company_public(conn, r) for r in rows]})
            finally:
                conn.close()
            return
        if path == "/api/users":
            admin = self.require_admin()
            if not admin:
                return
            conn = get_db()
            try:
                if admin.get("is_super"):
                    rows = conn.execute("SELECT * FROM users ORDER BY created_at, username").fetchall()
                    out = []
                    for r in rows:
                        u = public_user(r)
                        u["memberships"] = [{"company_id": mm["company_id"], "role": mm["role"], "active": bool(mm["active"])} for mm in _memberships_of(conn, r["id"])]
                        out.append(u)
                else:
                    acid = admin.get("company_id") or ""
                    rows = conn.execute("""SELECT u.*, m.role AS m_role, m.active AS m_active FROM users u
                        JOIN memberships m ON m.user_id=u.id AND m.company_id=?
                        ORDER BY u.created_at, u.username""", (acid,)).fetchall()
                    out = []
                    for r in rows:
                        u = public_user(r)
                        u["role"] = r["m_role"]
                        u["active"] = bool(r["m_active"])
                        u["memberships"] = [{"company_id": mm["company_id"], "role": mm["role"], "active": bool(mm["active"])} for mm in _memberships_of(conn, r["id"])]
                        out.append(u)
                self.json({"users": out})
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
        path, q = _strip_prefix(parsed.path), parse_qs(parsed.query)
        if (self._org_route("POST", path, q) or self._contacts_route("POST", path, q)
                or self._products_route("POST", path, q)
                or self._inventory_route("POST", path, q)
                or self._sales_route("POST", path, q)):
            return

        if path == "/api/track":
            data = self.body() or {}
            kind = clean_str(data.get("kind"), 30)
            if kind not in ("cta",):
                return self.json({"error": "evento no valido"}, 400)
            conn = get_db()
            try:
                _record_event(conn, kind, path="/", referrer=self.headers.get("Referer", ""),
                              ip=self.client_address[0] if self.client_address else "", meta=clean_str(data.get("meta"), 200))
                conn.commit()
                self.json({"ok": True})
            finally:
                conn.close()
            return
        if path == "/api/super/plans":
            if not self.require_super():
                return
            data = self.body()
            if data is None:
                return self.json({"error": "datos invalidos"}, 400)
            pname = clean_str(data.get("name"), 60)
            if not pname:
                return self.json({"error": "indica el nombre del plan"}, 400)
            conn = get_db()
            try:
                import unicodedata as _ud
                pslug = re.sub(r"[^a-z0-9]+", "-", _ud.normalize("NFKD", clean_str(data.get("slug"), 40) or pname).encode("ascii", "ignore").decode().lower()).strip("-") or "plan"
                base = pslug
                n = 0
                while conn.execute("SELECT 1 FROM plans WHERE slug=?", (pslug,)).fetchone():
                    n += 1
                    pslug = ("%s-%d" % (base, n))[:40]
                try:
                    cents = int(round(float(data.get("price", 0) or 0) * 100)) if data.get("price_cents") is None else int(data.get("price_cents") or 0)
                    maxu = max(0, int(data.get("max_users") or 0))
                except (TypeError, ValueError):
                    return self.json({"error": "precio o maximo de usuarios invalido"}, 400)
                pid = new_id("pl_")
                conn.execute("INSERT INTO plans (id,name,slug,price_cents,currency,max_users,description,active,created_at) VALUES (?,?,?,?,?,?,?,1,?)",
                             (pid, pname, pslug, cents, clean_str(data.get("currency"), 8) or "RD$", maxu, clean_str(data.get("description"), 200), now_iso()))
                conn.commit()
                self.audit("plans.create", pid, {"slug": pslug, "price_cents": cents, "max_users": maxu})
                self.json({"plan": _plan_public(conn.execute("SELECT * FROM plans WHERE id=?", (pid,)).fetchone())}, 201)
            finally:
                conn.close()
            return
        if path == "/api/super/subscriptions":
            if not self.require_super():
                return
            data = self.body()
            if data is None:
                return self.json({"error": "datos invalidos"}, 400)
            cid = clean_str(data.get("company_id"), 40)
            plan_id = clean_str(data.get("plan_id"), 40)
            status = clean_str(data.get("status"), 20) or "active"
            if status not in SUB_STATUSES:
                return self.json({"error": "estado de suscripcion invalido"}, 400)
            conn = get_db()
            try:
                if not conn.execute("SELECT 1 FROM companies WHERE id=?", (cid,)).fetchone():
                    return self.json({"error": "empresa no encontrada"}, 404)
                if not conn.execute("SELECT 1 FROM plans WHERE id=?", (plan_id,)).fetchone():
                    return self.json({"error": "plan no encontrado"}, 404)
                try:
                    td = int(data.get("trial_days", 0) or 0)
                    pd_ = int(data.get("period_days", 0) or 0)
                except (TypeError, ValueError):
                    return self.json({"error": "dias invalidos"}, 400)
                sid = _create_subscription(conn, cid, plan_id, status, trial_days=td, period_days=pd_)
                conn.commit()
                self.audit("subscriptions.create", sid, {"plan_id": plan_id, "status": status}, company_id=cid)
                row = conn.execute("""SELECT s.*, p.name AS plan_name FROM subscriptions s
                    LEFT JOIN plans p ON p.id=s.plan_id WHERE s.id=?""", (sid,)).fetchone()
                d = _subscription_public(row)
                d["company_name"] = conn.execute("SELECT name FROM companies WHERE id=?", (cid,)).fetchone()["name"]
                self.json({"subscription": d}, 201)
            finally:
                conn.close()
            return
        if path == "/api/setup":
            data = self.body()
            if data is None:
                return self.json({"error": "datos invalidos"}, 400)
            name = clean_str(data.get("name"), 80)
            username = _clean_email(data.get("email") or data.get("username"))
            password = str(data.get("password") or "")
            if not name or not EMAIL_RE.match(username) or len(password) < 8:
                return self.json({"error": "datos invalidos: nombre, correo electronico valido y clave (min. 8)"}, 400)
            company = clean_str(data.get("company"), 80)
            conn = get_db()
            try:
                conn.execute("BEGIN IMMEDIATE")  # atomico: dos setups simultaneos no crean dos admins
                if conn.execute("SELECT COUNT(*) c FROM users").fetchone()["c"] > 0:
                    conn.rollback()
                    return self.json({"error": "la cuenta ya esta configurada"}, 409)
                cid = new_id("co_")
                ts = now_iso()
                slug_base = re.sub(r"[^a-z0-9]+", "-", (company or "empresa").lower()).strip("-") or "empresa"
                conn.execute("INSERT INTO companies (id,name,slug,active,created_at) VALUES (?,?,?,1,?)",
                             (cid, company or "Mi empresa", slug_base[:40], ts))
                uid = new_id("u_")
                conn.execute("INSERT INTO users (id,name,username,pw,role,active,created_at,company_id,is_super) VALUES (?,?,?,?,?,1,?,?,1)",
                             (uid, name, username, hash_pw(password), "admin", ts, cid))
                conn.execute("INSERT INTO memberships (id,user_id,company_id,role,active,created_at) VALUES (?,?,?,?,1,?)",
                             (new_id("mb_"), uid, cid, "admin", ts))
                conn.commit()
                tconn = tenant_db(cid)
                try:
                    if company:
                        set_setting(tconn, "company", company)
                        tconn.commit()
                finally:
                    tconn.close()
                _pro = conn.execute("SELECT id FROM plans WHERE slug='pro'").fetchone()
                if _pro:
                    _create_subscription(conn, cid, _pro["id"], "trial", trial_days=14)
                    _record_event(conn, "company_created", meta=company, company_id=cid)
                    conn.commit()
                token = self._new_session(uid, cid)
                row = conn.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
                _audit(conn, public_user(row), "auth.setup", cid, {"company": company}, ip=(self.client_address[0] if self.client_address else ""), company_id=cid)
                conn.commit()
                self.json({"user": public_user(row), "company": company}, 201, self._session_cookie(token, SESSION_DAYS * 86400))
            finally:
                conn.close()
            return
        if path == "/api/login":
            data = self.body()
            if data is None:
                return self.json({"error": "datos invalidos"}, 400)
            username = _clean_email(data.get("email") or data.get("username"))
            password = str(data.get("password") or "")
            key = (self.client_address[0] if self.client_address else "?") + "|" + username
            if self._login_blocked(key):
                return self.json({"error": "demasiados intentos; espera unos minutos"}, 429)
            conn = get_db()
            try:
                row = conn.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
                if not row or not row["active"] or not check_pw(password, row["pw"]):
                    self._login_fail(key)
                    _audit(conn, {"username": username}, "auth.login_failed", username, {}, ip=(self.client_address[0] if self.client_address else ""))
                    conn.commit()
                    return self.json({"error": "correo o clave incorrectos"}, 401)
                _eff = public_user(row)
                _eff["company_id"] = _default_company_id(conn, row)
                _block = _access_block(conn, _eff)
                if _block:
                    return self.json({"error": _block}, 403)
                try:
                    _iters = int(str(row["pw"]).split("$")[1])
                except Exception:
                    _iters = PBKDF2_ITER
                if _iters < PBKDF2_ITER:
                    conn.execute("UPDATE users SET pw=? WHERE id=?", (hash_pw(password), row["id"]))
                    conn.commit()
                token = self._new_session(row["id"], _eff["company_id"])
                _audit(conn, public_user(row), "auth.login", row["id"], {}, ip=(self.client_address[0] if self.client_address else ""))
                conn.commit()
                self.json({"user": public_user(row)}, 200, self._session_cookie(token, SESSION_DAYS * 86400))
            finally:
                conn.close()
            return
        if path == "/api/switch-company":
            user = self.require_auth()
            if not user:
                return
            data = self.body()
            if data is None:
                return self.json({"error": "datos invalidos"}, 400)
            cid = clean_str(data.get("company_id"), 40)
            conn = get_db()
            try:
                memb = _active_membership(conn, user["id"], cid)
                if not memb:
                    return self.json({"error": "no tienes acceso a esa empresa"}, 403)
                token = self._cookies().get("session", "")
                conn.execute("UPDATE sessions SET company_id=? WHERE token=? OR token=?", (cid, _token_hash(token), token))
                conn.commit()
            finally:
                conn.close()
            _LOCAL.company_id = cid
            self.audit("companies.switch", cid, {"role": memb["role"]}, company_id=cid)
            self.json({"ok": True, "company_id": cid})
            return
        if path == "/api/logout":
            self.audit("auth.logout")
            token = self._cookies().get("session", "")
            if token:
                conn = get_db()
                try:
                    conn.execute("DELETE FROM sessions WHERE token=? OR token=?", (_token_hash(token), token))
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
                conn.execute("DELETE FROM sessions WHERE user_id=? AND token NOT IN (?,?)", (user["id"], _token_hash(token), token))
                conn.commit()
                self.audit("auth.password_change", user["id"])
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
            # Claves del core (moneda/nombre de la empresa): solo admin escribe.
            if ("currency" in data or "company" in data) and not self.require_admin():
                return
            conn = self.db()
            try:
                if "currency" in data:
                    set_setting(conn, "currency", clean_str(data.get("currency"), 8) or "RD$")
                if "company" in data:
                    set_setting(conn, "company", clean_str(data.get("company"), 80))
                conn.commit()
                self.audit("settings.update", "", {"keys": sorted(data.keys())})
                self.json({"ok": True})
            finally:
                conn.close()
            return
        if path == "/api/home-order":
            user = self.require_auth()
            if not user:
                return
            data = self.body()
            if data is None:
                return self.json({"error": "datos invalidos"}, 400)
            _order = _clean_home_order(data.get("order"))
            _cdb = get_db()
            try:
                _cdb.execute("""INSERT INTO user_prefs (user_id, company_id, key, value, updated_at) VALUES (?,?,?,?,?)
                    ON CONFLICT(user_id, company_id, key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at""",
                             (user["id"], user.get("company_id") or "", "home_order", json.dumps(_order), now_iso()))
                _cdb.commit()
            finally:
                _cdb.close()
            self.json({"ok": True, "order": _order})
            return
        if self._prefs_route("POST", path):
            return
        if path == "/api/companies":
            if not self.require_super():
                return
            data = self.body()
            if data is None:
                return self.json({"error": "datos invalidos"}, 400)
            cname = clean_str(data.get("name"), 80)
            slug_hint = clean_str(data.get("slug"), 40).lower()
            if slug_hint and not re.match(r"^[a-z0-9][a-z0-9_-]{0,39}$", slug_hint):
                return self.json({"error": "slug invalido (solo letras minusculas, numeros, - y _)"}, 400)
            if not cname:
                return self.json({"error": "indica el nombre de la empresa"}, 400)
            conn = get_db()
            try:
                try:
                    _tdays = int(data.get("trial_days", 14))
                except (TypeError, ValueError):
                    _tdays = 14
                cid = create_company(conn, cname, slug_hint, clean_str(data.get("plan_id"), 40), _tdays)
                tconn = tenant_db(cid)
                try:
                    set_setting(tconn, "company", cname)
                    tconn.commit()
                finally:
                    tconn.close()
                crow = conn.execute("SELECT * FROM companies WHERE id=?", (cid,)).fetchone()
                self.audit("companies.create", cid, {"name": cname, "slug": crow["slug"]}, company_id=cid)
                self.json({"company": _company_public(conn, crow)}, 201)
            finally:
                conn.close()
            return
        if path == "/api/users":
            admin = self.require_admin()
            if not admin:
                return
            data = self.body()
            if data is None:
                return self.json({"error": "datos invalidos"}, 400)
            name = clean_str(data.get("name"), 80)
            email = _clean_email(data.get("email") or data.get("username"))
            password = str(data.get("password") or "")
            role = data.get("role") if data.get("role") in ("admin", "member") else "member"
            if not EMAIL_RE.match(email):
                return self.json({"error": "correo electronico invalido"}, 400)
            conn = get_db()
            try:
                cid = admin.get("company_id") or ""
                if admin.get("is_super") and data.get("company_id"):
                    cid = clean_str(data.get("company_id"), 40)
                    if not conn.execute("SELECT id FROM companies WHERE id=?", (cid,)).fetchone():
                        return self.json({"error": "empresa no encontrada"}, 400)
                if not cid:
                    return self.json({"error": "indica la empresa del usuario"}, 400)
                _sub = _latest_subscription(conn, cid)
                if _sub and _sub["plan_max_users"]:
                    _nact = conn.execute("""SELECT COUNT(*) c FROM memberships m JOIN users u ON u.id=m.user_id
                        WHERE m.company_id=? AND m.active=1 AND u.active=1""", (cid,)).fetchone()["c"]
                    if _nact >= _sub["plan_max_users"]:
                        return self.json({"error": "el plan %s permite hasta %d usuarios activos; sube de plan en el panel de la plataforma" % (_sub["plan_name"] or "", _sub["plan_max_users"])}, 400)
                existing = conn.execute("SELECT * FROM users WHERE username=?", (email,)).fetchone()
                ts = now_iso()
                if existing:
                    # Identidad global existente: se le agrega membresia en esta empresa (sin tocar su clave)
                    if conn.execute("SELECT 1 FROM memberships WHERE user_id=? AND company_id=?", (existing["id"], cid)).fetchone():
                        return self.json({"error": "ese correo ya pertenece a esta empresa"}, 400)
                    conn.execute("INSERT INTO memberships (id,user_id,company_id,role,active,created_at) VALUES (?,?,?,?,1,?)",
                                 (new_id("mb_"), existing["id"], cid, role, ts))
                    conn.commit()
                    self.audit("users.membership_add", existing["id"], {"username": email, "role": role}, company_id=cid)
                    u = public_user(existing)
                    u["memberships"] = [{"company_id": mm["company_id"], "role": mm["role"], "active": bool(mm["active"])} for mm in _memberships_of(conn, existing["id"])]
                    return self.json({"user": u}, 201)
                if not name or len(password) < 8:
                    return self.json({"error": "datos invalidos: nombre y clave (min. 8) para usuarios nuevos"}, 400)
                uid = new_id("u_")
                conn.execute("INSERT INTO users (id,name,username,pw,role,active,created_at,company_id,is_super) VALUES (?,?,?,?,?,1,?,?,0)",
                             (uid, name, email, hash_pw(password), role, ts, cid))
                conn.execute("INSERT INTO memberships (id,user_id,company_id,role,active,created_at) VALUES (?,?,?,?,1,?)",
                             (new_id("mb_"), uid, cid, role, ts))
                conn.commit()
                self.audit("users.create", uid, {"username": email, "role": role}, company_id=cid)
                row = conn.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
                self.json({"user": public_user(row)}, 201)
            finally:
                conn.close()
            return
        m = re.match(r"^/api/users/([A-Za-z0-9_]+)/password$", path)
        if m:
            admin = self.require_admin()
            if not admin:
                return
            data = self.body()
            if data is None:
                return self.json({"error": "datos invalidos"}, 400)
            pw = str(data.get("password") or "")
            if len(pw) < 8:
                return self.json({"error": "clave minimo 8 caracteres"}, 400)
            conn = get_db()
            try:
                target = conn.execute("SELECT * FROM users WHERE id=?", (m.group(1),)).fetchone()
                if not target or not self._visible_user(admin, target, conn):
                    return self.json({"error": "usuario no encontrado"}, 404)
                conn.execute("UPDATE users SET pw=? WHERE id=?", (hash_pw(pw), m.group(1)))
                conn.execute("DELETE FROM sessions WHERE user_id=?", (m.group(1),))
                conn.commit()
                self.audit("users.password_reset", m.group(1), {"company_id": target["company_id"]}, company_id=target["company_id"])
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
            conn = self.db()
            try:
                conn.execute("UPDATE installed_modules SET enabled=?, updated_at=? WHERE id=?",
                             (1 if data["enabled"] else 0, now_iso(), mid))
                conn.commit()
                self.audit("modules.toggle", mid, {"enabled": bool(data["enabled"])})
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
            _me = self.session_user() or {}
            _cid = _me.get("company_id") or ""
            updir = os.path.join(BASE, "uploads", _cid) if _cid else os.path.join(BASE, "uploads")
            os.makedirs(updir, exist_ok=True)
            tmp = os.path.join(updir, "company-logo.tmp.jpg")
            with open(tmp, "wb") as fh:
                fh.write(raw)
            os.replace(tmp, os.path.join(updir, "company-logo.jpg"))
            conn = self.db()
            try:
                set_setting(conn, "company_logo", "company-logo.jpg")
                conn.commit()
            finally:
                conn.close()
            self.audit("company.logo_upload")
            self.json({"ok": True, "logo_url": APP_PREFIX + "/api/company-logo"})
            return

        if path == "/api/ai/history":
            user = self.require_auth()
            if not user:
                return
            data = self.body(512 * 1024)
            if data is None:
                return self.json({"error": "datos invalidos"}, 400)
            raw = data.get("messages") or []
            clean = []
            if isinstance(raw, list):
                for mitem in raw[-40:]:
                    if not isinstance(mitem, dict):
                        continue
                    role = mitem.get("role")
                    content = clean_str(mitem.get("content"), 8000)
                    if role in ("user", "assistant") and content:
                        ts = mitem.get("ts")
                        entry = {"role": role, "content": content}
                        if isinstance(ts, (int, float)) and ts > 0:
                            entry["ts"] = int(ts)
                        clean.append(entry)
            conn = self.db()
            try:
                cid = clean_str(data.get("conversation_id"), 40) or _ai_latest_conversation(conn, user["id"])
                ts = now_iso()
                if cid and conn.execute("SELECT id FROM ai_conversations WHERE id=? AND user_id=?", (cid, user["id"])).fetchone():
                    conn.execute("UPDATE ai_conversations SET messages_json=?, title=?, updated_at=? WHERE id=?",
                                 (json.dumps(clean, ensure_ascii=False), _ai_conv_title(clean), ts, cid))
                else:
                    cid = new_id("chat_")
                    conn.execute("INSERT INTO ai_conversations (id,user_id,title,messages_json,created_at,updated_at) VALUES (?,?,?,?,?,?)",
                                 (cid, user["id"], _ai_conv_title(clean), json.dumps(clean, ensure_ascii=False), ts, ts))
                conn.commit()
                self.json({"ok": True, "count": len(clean), "conversation_id": cid, "updated_at": ts})
            finally:
                conn.close()
            return
        if path == "/api/ai/settings":
            if not self.require_admin():
                return
            data = self.body()
            if data is None:
                return self.json({"error": "datos invalidos"}, 400)
            provider = clean_str(data.get("provider"), 30)
            if provider and provider not in AI_PROVIDERS:
                return self.json({"error": "proveedor no valido"}, 400)
            conn = self.db()
            try:
                if provider:
                    set_setting(conn, "ai_provider", provider)
                if "enabled" in data:
                    set_setting(conn, "ai_enabled", "1" if data.get("enabled") else "0")
                use_prov = provider or get_setting(conn, "ai_provider", "openai")
                if data.get("api_key"):
                    set_setting(conn, "ai_key_" + use_prov, clean_str(data.get("api_key"), 500))
                if data.get("model") is not None:
                    set_setting(conn, "ai_model_" + use_prov, clean_str(data.get("model"), 80))
                conn.commit()
                self.audit("ai.settings_update", use_prov, {"provider": use_prov, "enabled": bool(data.get("enabled")) if "enabled" in data else None})
                self.json(_ai_public_status(conn))
            finally:
                conn.close()
            return
        if path == "/api/ai/test":
            user = self.require_admin()
            if not user:
                return
            data = self.body() or {}
            conn = self.db()
            try:
                cfg = _ai_config(conn, data if isinstance(data, dict) else {})
                if not cfg["configured"]:
                    return self.json({"error": "configura proveedor, modelo y API key antes de probar"}, 400)
                try:
                    text, _calls = _provider_call(cfg, [{"role": "user", "content": "Responde solo: OK"}], [])
                except AIError as e:
                    return self.json({"error": str(e)}, 502)
                self.json({"ok": True, "reply": (text or "").strip()[:200]})
            finally:
                conn.close()
            return
        if path == "/api/ai/chat":
            user = self.require_auth()
            if not user:
                return
            data = self.body(256 * 1024)
            if data is None:
                return self.json({"error": "datos invalidos"}, 400)
            return self._ai_chat(data, user)
        if path == "/api/ai/confirm":
            user = self.require_auth()
            if not user:
                return
            data = self.body()
            if data is None:
                return self.json({"error": "datos invalidos"}, 400)
            token = clean_str(data.get("token"), 80)
            conn = self.db()
            try:
                row = conn.execute("SELECT * FROM ai_pending WHERE token=? AND user_id=?", (token, user["id"])).fetchone()
                if not row:
                    return self.json({"error": "accion no encontrada o ya ejecutada"}, 404)
                conn.execute("DELETE FROM ai_pending WHERE token=?", (token,))
                conn.commit()
                if row["expires_at"] < time.time():
                    return self.json({"error": "la confirmacion venció; pide la acción de nuevo en el chat"}, 410)
                tool = {t["name"]: t for t in all_tools(conn)}.get(row["tool"])
                if tool is None:
                    return self.json({"error": "herramienta no disponible (el modulo esta desactivado?)"}, 404)
                if tool.get("admin") and user["role"] != "admin" and not user.get("is_super"):
                    return self.json({"error": "esta accion requiere ser administrador"}, 403)
                try:
                    args = json.loads(row["args_json"] or "{}")
                except Exception:
                    args = {}
                try:
                    result = _exec_tool(tool, user, args)
                except Exception as e:
                    return self.json({"error": "la accion fallo: %s" % str(e)[:300]}, 500)
                print("ERP-IA: accion confirmada %s ejecutada por %s" % (tool["name"], user["username"]), flush=True)
                self.audit("ai.confirm", tool["name"], {"tool": tool["name"], "label": tool["label"], "args_keys": sorted((args or {}).keys())})
                self.json({"ok": True, "tool": tool["name"], "label": tool["label"], "result": result})
            finally:
                conn.close()
            return
        if path == "/api/ai/stop":
            user = self.require_auth()
            if not user:
                return
            data = self.body()
            if data is None:
                return self.json({"error": "datos invalidos"}, 400)
            _rid = str(data.get("req_id") or "").strip()[:80] or None
            self.json({"ok": True, "stopped": _ai_stop(user["id"], _rid)})
            return
        if path == "/api/ai/cancel":
            user = self.require_auth()
            if not user:
                return
            data = self.body()
            if data is None:
                return self.json({"error": "datos invalidos"}, 400)
            conn = self.db()
            try:
                conn.execute("DELETE FROM ai_pending WHERE token=? AND user_id=?", (clean_str(data.get("token"), 80), user["id"]))
                conn.commit()
                self.json({"ok": True})
            finally:
                conn.close()
            return

        if self._dispatch_module("POST", path, q):
            return
        self.json({"error": "no encontrado"}, 404)

    # ---------- PATCH ----------
    def _do_PATCH(self):
        parsed = urlparse(self.path)
        path, q = _strip_prefix(parsed.path), parse_qs(parsed.query)
        if self._prefs_route("PATCH", path):
            return
        if (self._org_route("PATCH", path, q) or self._contacts_route("PATCH", path, q)
                or self._products_route("PATCH", path, q)
                or self._inventory_route("PATCH", path, q)
                or self._sales_route("PATCH", path, q)):
            return
        m = re.match(r"^/api/super/plans/([A-Za-z0-9_]+)$", path)
        if m:
            if not self.require_super():
                return
            data = self.body()
            if data is None:
                return self.json({"error": "datos invalidos"}, 400)
            conn = get_db()
            try:
                prow = conn.execute("SELECT * FROM plans WHERE id=?", (m.group(1),)).fetchone()
                if not prow:
                    return self.json({"error": "plan no encontrado"}, 404)
                name = clean_str(data.get("name", prow["name"]), 60) or prow["name"]
                try:
                    cents = int(round(float(data["price"]) * 100)) if "price" in data else (int(data["price_cents"]) if "price_cents" in data else prow["price_cents"])
                    maxu = max(0, int(data["max_users"])) if "max_users" in data else prow["max_users"]
                except (TypeError, ValueError):
                    return self.json({"error": "precio o maximo de usuarios invalido"}, 400)
                active = int(bool(data["active"])) if "active" in data else prow["active"]
                conn.execute("UPDATE plans SET name=?, price_cents=?, max_users=?, description=?, active=? WHERE id=?",
                             (name, cents, maxu, clean_str(data.get("description", prow["description"]), 200), active, prow["id"]))
                conn.commit()
                self.audit("plans.update", prow["id"], {"price_cents": cents, "max_users": maxu, "active": bool(active)})
                self.json({"plan": _plan_public(conn.execute("SELECT * FROM plans WHERE id=?", (prow["id"],)).fetchone())})
            finally:
                conn.close()
            return
        m = re.match(r"^/api/super/subscriptions/([A-Za-z0-9_]+)$", path)
        if m:
            if not self.require_super():
                return
            data = self.body()
            if data is None:
                return self.json({"error": "datos invalidos"}, 400)
            conn = get_db()
            try:
                srow = conn.execute("SELECT * FROM subscriptions WHERE id=?", (m.group(1),)).fetchone()
                if not srow:
                    return self.json({"error": "suscripcion no encontrada"}, 404)
                status = clean_str(data.get("status", srow["status"]), 20)
                if status not in SUB_STATUSES:
                    return self.json({"error": "estado invalido"}, 400)
                plan_id = clean_str(data.get("plan_id", srow["plan_id"]), 40)
                if not conn.execute("SELECT 1 FROM plans WHERE id=?", (plan_id,)).fetchone():
                    return self.json({"error": "plan no encontrado"}, 404)
                trial_end = clean_str(data.get("trial_end", srow["trial_end"]), 30)
                period_end = clean_str(data.get("period_end", srow["period_end"]), 30)
                if "extend_days" in data:
                    try:
                        ext = int(data.get("extend_days") or 0)
                    except (TypeError, ValueError):
                        ext = 0
                    if status == "trial" or trial_end:
                        trial_end = _iso_add_days(trial_end or now_iso(), ext)
                    else:
                        period_end = _iso_add_days(period_end or now_iso(), ext)
                conn.execute("UPDATE subscriptions SET status=?, plan_id=?, trial_end=?, period_end=?, updated_at=? WHERE id=?",
                             (status, plan_id, trial_end, period_end, now_iso(), srow["id"]))
                conn.commit()
                self.audit("subscriptions.update", srow["id"], {"status": status, "plan_id": plan_id, "extend_days": data.get("extend_days")}, company_id=srow["company_id"])
                row = conn.execute("""SELECT s.*, p.name AS plan_name FROM subscriptions s
                    LEFT JOIN plans p ON p.id=s.plan_id WHERE s.id=?""", (srow["id"],)).fetchone()
                self.json({"subscription": _subscription_public(row)})
            finally:
                conn.close()
            return
        m = re.match(r"^/api/companies/([A-Za-z0-9_]+)$", path)
        if m:
            if not self.require_super():
                return
            data = self.body()
            if data is None:
                return self.json({"error": "datos invalidos"}, 400)
            conn = get_db()
            try:
                crow = conn.execute("SELECT * FROM companies WHERE id=?", (m.group(1),)).fetchone()
                if not crow:
                    return self.json({"error": "empresa no encontrada"}, 404)
                active = int(bool(data.get("active", crow["active"])))
                conn.execute("UPDATE companies SET active=? WHERE id=?", (active, crow["id"]))
                if not active:
                    conn.execute("DELETE FROM sessions WHERE user_id IN (SELECT id FROM users WHERE company_id=?)", (crow["id"],))
                conn.commit()
                self.audit("companies.update", crow["id"], {"active": bool(active)}, company_id=crow["id"])
                r2 = conn.execute("SELECT * FROM companies WHERE id=?", (crow["id"],)).fetchone()
                self.json({"company": _company_public(conn, r2)})
            finally:
                conn.close()
            return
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
                if not row or not self._visible_user(admin, row, conn):
                    return self.json({"error": "usuario no encontrado"}, 404)
                cid = clean_str(data.get("company_id"), 40) if admin.get("is_super") else (admin.get("company_id") or "")
                if not cid:
                    cid = row["company_id"] or ""
                memb = conn.execute("SELECT * FROM memberships WHERE user_id=? AND company_id=?", (row["id"], cid)).fetchone()
                if not memb:
                    return self.json({"error": "usuario no encontrado en esta empresa"}, 404)
                role = data.get("role", memb["role"]) if data.get("role") in ("admin", "member") else memb["role"]
                active = int(bool(data.get("active", memb["active"])))
                if row["id"] == admin["id"] and not active and cid == (admin.get("company_id") or ""):
                    return self.json({"error": "no puedes desactivar tu propia membresia"}, 400)
                if memb["role"] == "admin" and memb["active"] and (not active or role != "admin"):
                    otros = conn.execute("""SELECT COUNT(*) c FROM memberships m JOIN users u ON u.id=m.user_id
                        WHERE m.company_id=? AND m.role='admin' AND m.active=1 AND u.active=1 AND m.user_id<>?""",
                                         (cid, row["id"])).fetchone()["c"]
                    if not otros and not row["is_super"]:
                        return self.json({"error": "esta empresa necesita al menos un administrador activo"}, 400)
                conn.execute("UPDATE users SET name=? WHERE id=?", (clean_str(data.get("name", row["name"]), 80), row["id"]))
                conn.execute("UPDATE memberships SET role=?, active=? WHERE id=?", (role, active, memb["id"]))
                if "global_active" in data:
                    conn.execute("UPDATE users SET active=? WHERE id=?", (1 if data["global_active"] else 0, row["id"]))
                if not active:
                    conn.execute("DELETE FROM sessions WHERE user_id=? AND company_id=?", (row["id"], cid))
                conn.commit()
                self.audit("users.update", row["id"], {"role": role, "active": bool(active), "company_id": cid}, company_id=cid)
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
        path, q = _strip_prefix(parsed.path), parse_qs(parsed.query)
        if (self._org_route("DELETE", path, q) or self._contacts_route("DELETE", path, q)
                or self._products_route("DELETE", path, q)
                or self._inventory_route("DELETE", path, q)
                or self._sales_route("DELETE", path, q)):
            return
        if path == "/api/ai/history":
            user = self.require_auth()
            if not user:
                return
            data = self.body() or {}
            conn = self.db()
            try:
                cid = clean_str(data.get("conversation_id"), 40) or _ai_latest_conversation(conn, user["id"])
                if cid:
                    conn.execute("DELETE FROM ai_conversations WHERE id=? AND user_id=?", (cid, user["id"]))
                else:
                    conn.execute("DELETE FROM ai_conversations WHERE user_id=?", (user["id"],))
                    conn.execute("DELETE FROM ai_chats WHERE user_id=?", (user["id"],))
                conn.commit()
                self.json({"ok": True})
            finally:
                conn.close()
            return
        m = re.match(r"^/api/ai/conversations/([A-Za-z0-9_]+)$", path)
        if m:
            user = self.require_auth()
            if not user:
                return
            conn = self.db()
            try:
                conn.execute("DELETE FROM ai_conversations WHERE id=? AND user_id=?", (m.group(1), user["id"]))
                conn.commit()
                self.json({"ok": True})
            finally:
                conn.close()
            return
        if path == "/api/company-logo":
            _adm = self.require_admin()
            if not _adm:
                return
            _cid = _adm.get("company_id") or ""
            try:
                os.unlink(os.path.join(BASE, "uploads", _cid, "company-logo.jpg") if _cid else os.path.join(BASE, "uploads", "company-logo.jpg"))
            except OSError:
                pass
            conn = self.db()
            try:
                set_setting(conn, "company_logo", "")
                conn.commit()
            finally:
                conn.close()
            self.audit("company.logo_delete")
            self.json({"ok": True})
            return
        if self._dispatch_module("DELETE", path, q):
            return
        self.json({"error": "no encontrado"}, 404)


def _drop_legacy_central_f606(core_conn):
    """Retira las tablas f606_* de la BD central: son copia pre-multi-empresa
    y ningun codigo las lee/escribe (cada empresa vive en su BD tenant).
    Se llama DESPUES de migrate_legacy_tenant, que es la unica ruta que
    aun podria necesitarlas en una instalacion monolito sin empresas."""
    for _t in ("f606_invoices", "f606_reports"):
        core_conn.execute("DROP TABLE IF EXISTS " + _t)
    core_conn.commit()


if __name__ == "__main__":
    _conn = get_db()
    try:
        discover_modules(_conn)
        migrate_legacy_tenant(_conn)
        _drop_legacy_central_f606(_conn)
        try:
            _apply_retention(_conn)
        except Exception as _ret_e:
            print("ERP: retencion de eventos fallo (se continua): %s" % _ret_e, flush=True)
    finally:
        _conn.close()
    srv = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    print("ERP (nucleo) escuchando en puerto %d - modulos: %s" % (PORT, ", ".join(sorted(REGISTRY)) or "(ninguno)"), flush=True)
    srv.serve_forever()
