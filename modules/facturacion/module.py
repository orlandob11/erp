"""Modulo Facturacion: manifiesto, Home y buscador sobre la API central /api/sales/*."""
_CTX = [None]


def init_db(conn):
    pass


def dashboard(conn, ctx):
    try:
        drafts = conn.execute("SELECT COUNT(*) c FROM sales_invoices WHERE document_status='draft'").fetchone()["c"]
        issued = conn.execute("SELECT COUNT(*) c FROM sales_invoices WHERE document_status='issued'").fetchone()["c"]
    except Exception:
        drafts = issued = 0
    return {"badge": drafts, "sub": "%d borrador(es) · %d emitida(s)" % (drafts, issued)}


def search(ctx, conn, user, q):
    from urllib.parse import quote as _q
    q = (q or "").strip()
    if not q:
        return []
    like = "%" + q + "%"
    items = []
    try:
        for table, vista, label in (("sales_invoices", "facturas", "Factura"),
                                    ("sales_credit_notes", "notas-credito", "Nota de crédito")):
            rows = conn.execute(
                "SELECT d.id, d.number, c.name AS contact_name FROM " + table + " d "
                "LEFT JOIN contacts c ON c.id=d.contact_id "
                "WHERE d.number LIKE ? COLLATE NOCASE OR c.name LIKE ? COLLATE NOCASE "
                "ORDER BY d.created_at DESC LIMIT 5", (like, like)).fetchall()
            for r in rows:
                items.append({"title": label + " " + r["number"],
                              "subtitle": r["contact_name"] or "Sin cliente",
                              "icon": "receipt",
                              "url": "/erp/modules/facturacion/?vista=" + vista + "&q=" + _q(r["number"])})
    except Exception:
        return []
    return items[:8]


def register(ctx):
    _CTX[0] = ctx
    return {"init_db": init_db, "schema_version": 1, "routes": [], "dashboard": dashboard,
            "tools": [], "search": search}
