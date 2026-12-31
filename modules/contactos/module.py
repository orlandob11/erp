"""Modulo Contactos (Etapa 3): unidad funcional propia en la navegacion del ERP.

Las tablas (contacts, contact_roles, contact_addresses, contact_persons,
contact_tax_profiles) y su API viven en el NUCLEO (migracion core v4/v5 y
rutas /api/contacts/* en server.py): este modulo no duplica logica ni tablas.
Aqui solo se declara el manifiesto/pagina del modulo (la misma fuente de
contactos que consumen Gastos e Impuestos), su aporte al Home y al buscador
global. El perfil fiscal de la propia empresa (company_fiscal_profile) NO
pertenece a este modulo: es configuracion empresarial (Cuenta).
"""
_CTX = [None]


def init_db(conn):
    # Sin tablas propias: el esquema de contactos es del nucleo (core v4/v5).
    pass


def dashboard(conn, ctx):
    try:
        n = conn.execute("SELECT COUNT(*) c FROM contacts WHERE active=1").fetchone()["c"]
    except Exception:
        n = 0
    return {"badge": n, "sub": "contactos activos"}


def search(ctx, conn, user, q):
    from urllib.parse import quote as _q
    q = (q or "").strip()
    if not q:
        return []
    like = "%" + q + "%"
    items = []
    try:
        rows = conn.execute(
            "SELECT * FROM contacts WHERE active=1 AND (name LIKE ? COLLATE NOCASE OR doc_number LIKE ?) "
            "ORDER BY name COLLATE NOCASE LIMIT 8", (like, like)).fetchall()
    except Exception:
        return []
    for r in rows:
        roles = [x[0] for x in conn.execute("SELECT role FROM contact_roles WHERE contact_id=?", (r["id"],)).fetchall()]
        items.append({"title": r["name"],
                      "subtitle": " · ".join(([r["doc_number"]] if r["doc_number"] else []) + roles) or "Contacto",
                      "icon": "users",
                      "url": "/erp/modules/contactos/?contacto=" + _q(r["id"])})
    return items


def register(ctx):
    _CTX[0] = ctx
    return {"init_db": init_db, "schema_version": 1, "routes": [], "dashboard": dashboard,
            "tools": [], "search": search}
