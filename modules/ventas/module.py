"""Modulo Ventas (Etapa 6): unidad funcional propia de Ventas y facturacion.

Las tablas y la API viven en el NUCLEO (migracion core v10 y rutas
/api/sales/* en server.py): este modulo no duplica entidades de Contactos,
Productos, Inventario ni Finanzas. Aqui solo se declara el manifiesto/pagina
del modulo, su aporte al Home y al buscador global. Los documentos emitidos
son historicos/inmutables y el acceso a sucursal/almacen se valida en backend.
"""
_CTX = [None]


def init_db(conn):
    # Sin tablas propias: el esquema de ventas es del nucleo (core v10).
    pass


def dashboard(conn, ctx):
    try:
        n = conn.execute(
            "SELECT COUNT(*) c FROM sales_orders WHERE status NOT IN ('cancelled','invoiced')"
        ).fetchone()["c"]
    except Exception:
        n = 0
    return {"badge": n, "sub": "pedidos abiertos"}


def search(ctx, conn, user, q):
    from urllib.parse import quote as _q
    q = (q or "").strip()
    if not q:
        return []
    like = "%" + q + "%"
    items = []
    try:
        for table, vista, label in (("sales_quotes", "cotizaciones", "Cotización"),
                                    ("sales_orders", "pedidos", "Pedido"),
                                    ("sales_invoices", "facturas", "Factura")):
            rows = conn.execute(
                "SELECT d.id, d.number, c.name AS contact_name FROM " + table + " d "
                "LEFT JOIN contacts c ON c.id=d.contact_id "
                "WHERE d.number LIKE ? COLLATE NOCASE OR c.name LIKE ? COLLATE NOCASE "
                "ORDER BY d.created_at DESC LIMIT 5", (like, like)).fetchall()
            for r in rows:
                items.append({"title": label + " " + r["number"],
                              "subtitle": (r["contact_name"] or "Sin cliente"),
                              "icon": "receipt",
                              "url": "/erp/modules/ventas/?vista=" + vista + "&q=" + _q(r["number"])})
            if len(items) >= 8:
                break
    except Exception:
        return []
    return items[:8]


def register(ctx):
    _CTX[0] = ctx
    return {"init_db": init_db, "schema_version": 1, "routes": [], "dashboard": dashboard,
            "tools": [], "search": search}
