"""Modulo Productos (Etapa 4): unidad funcional propia en la navegacion del ERP.

Las tablas del catalogo (products, product_variants, product_categories,
units_of_measure, price_lists, product_prices, product_images) y su API viven en el NUCLEO
(migracion core v7 y rutas /api/products/* en server.py): este modulo no
duplica logica ni tablas. Aqui solo se declara el manifiesto/pagina del
modulo, su aporte al Home y al buscador global. El catalogo pertenece al
tenant (no a sucursal/almacen) y no incluye inventario en esta etapa.
"""
_CTX = [None]


def init_db(conn):
    # Sin tablas propias: el esquema del catalogo es del nucleo (core v7).
    pass


def dashboard(conn, ctx):
    try:
        n = conn.execute("SELECT COUNT(*) c FROM products WHERE active=1").fetchone()["c"]
    except Exception:
        n = 0
    return {"badge": n, "sub": "productos y servicios activos"}


def search(ctx, conn, user, q):
    from urllib.parse import quote as _q
    q = (q or "").strip()
    if not q:
        return []
    like = "%" + q + "%"
    items = []
    try:
        rows = conn.execute(
            "SELECT p.* FROM products p WHERE p.active=1 AND (p.name LIKE ? COLLATE NOCASE OR p.code LIKE ? COLLATE NOCASE "
            "OR EXISTS (SELECT 1 FROM product_variants v WHERE v.product_id=p.id AND "
            "(v.sku LIKE ? COLLATE NOCASE OR v.barcode LIKE ? COLLATE NOCASE))) "
            "ORDER BY p.name COLLATE NOCASE LIMIT 8", (like, like, like, like)).fetchall()
    except Exception:
        return []
    for r in rows:
        sub = "Servicio" if r["type"] == "service" else "Producto"
        if r["code"]:
            sub += " · " + r["code"]
        items.append({"title": r["name"], "subtitle": sub, "icon": "file",
                      "url": "/erp/modules/productos/?producto=" + _q(r["id"])})
    return items


def register(ctx):
    _CTX[0] = ctx
    return {"init_db": init_db, "schema_version": 1, "routes": [], "dashboard": dashboard,
            "tools": [], "search": search}
