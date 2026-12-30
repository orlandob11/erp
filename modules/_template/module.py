"""Plantilla de modulo. Copia esta carpeta a modules/<tu-modulo>/ y
adaptala: el nucleo la descubre por module.json (las carpetas que
empiezan con _ se ignoran).

Contrato con el nucleo:
  register(ctx) -> {
    "init_db":   fn(conn),                     # crea tus tablas (prefijo propio)
    "schema_version": 1,                       # version de tu esquema (sube al agregar pasos)
    "migrations": {2: fn(conn), ...},          # opcional: pasos v2, v3... (init_db es el paso v1)
    "routes":    [(metodo, regex, fn), ...],   # fn(h, match, query)
    "dashboard": fn(conn, ctx) -> {"badge": int, "sub": str}  (opcional)
    "search":    fn(ctx, conn, user, q) -> [{"title","subtitle","icon","url"}]  (opcional, buscador Ctrl+K)
    "tools":     [tool, ...]                   # herramientas para la IA del nucleo (opcional)
  }
Tool: {"name": "mi_herramienta", "label": "Etiqueta legible",
       "description": "que hace (para el modelo)", "parameters": {JSON schema},
       "handler": fn(ctx, conn, user, args) -> dict,
       "admin": bool, "destructive": bool}   # destructive = pide confirmacion en el chat
Handler `h` que pasa el nucleo por ruta:
  h.db() conn SQLite a la BD de la empresa en sesion (tenants/<empresa>.db;
         tus tablas viven ahi, aisladas por empresa; init_db se ejecuta en cada tenant)
  h.json(obj, status=200, headers=None)
  h.body(max_bytes) -> dict | None
  h.require_auth() -> usuario | None (ya respondio 401)
  h.require_admin() -> usuario | None
  h.setting(conn, clave, default) / h.set_setting(conn, clave, valor)
  h.send_bytes(bytes, content_type, filename=None)
  h.serve_photo(ruta, content_type)
  ctx.logo_bytes(conn) / ctx.logo_dataurl(conn)  # logo de la empresa (subido en Cuenta)
  ctx.tenant_id(conn)                            # id de la empresa dueña de la conexion
Pagina propia en app/ (index.html + script.js + style.css), servida en
/erp/modules/<id>/ con la sesion del nucleo compartida (mismo origen).
"""
import os

BASE = os.path.dirname(os.path.abspath(__file__))
_CTX = [None]


def init_db(conn):
    # conn.execute("CREATE TABLE IF NOT EXISTS mi_prefijo_tabla (...)")
    conn.commit()


def migrate_v2(conn):
    # Paso v2 de ejemplo (patron real): columna agregada tras v1, idempotente.
    # Descomenta el ALTER cuando tu tabla exista de verdad en init_db.
    cols = {r[1] for r in conn.execute("PRAGMA table_info(mi_prefijo_tabla)")}
    if cols and "nueva_columna" not in cols:
        pass  # conn.execute("ALTER TABLE mi_prefijo_tabla ADD COLUMN nueva_columna TEXT NOT NULL DEFAULT ''")


def dashboard(conn, ctx):
    return {"badge": 0, "sub": ""}


def register(ctx):
    _CTX[0] = ctx  # patron real: las rutas fn(h, match, query) no reciben ctx
    return {"init_db": init_db, "schema_version": 2, "migrations": {2: migrate_v2},
            "routes": [], "dashboard": dashboard, "tools": [], "search": None}
