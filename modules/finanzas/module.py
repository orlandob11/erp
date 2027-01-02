"""Modulo Finanzas: manifiesto, Home y buscador sobre la API central /api/sales/finance/*."""
_CTX = [None]


def init_db(conn):
    pass


def dashboard(conn, ctx):
    try:
        n = conn.execute("SELECT COUNT(*) c FROM sales_payments WHERE status='draft'").fetchone()["c"]
    except Exception:
        n = 0
    return {"badge": n, "sub": "%d cobro(s) en borrador" % n}


def search(ctx, conn, user, q):
    from urllib.parse import quote as _q
    q = (q or "").strip()
    if not q:
        return []
    like = "%" + q + "%"
    items = []
    try:
        rows = conn.execute(
            "SELECT p.id, p.number, p.reference, c.name AS contact_name FROM sales_payments p "
            "LEFT JOIN contacts c ON c.id=p.contact_id WHERE p.number LIKE ? COLLATE NOCASE "
            "OR c.name LIKE ? COLLATE NOCASE OR p.reference LIKE ? COLLATE NOCASE "
            "ORDER BY p.payment_date DESC LIMIT 8", (like, like, like)).fetchall()
        for r in rows:
            items.append({"title": "Cobro " + r["number"],
                          "subtitle": r["contact_name"] or r["reference"] or "Sin cliente",
                          "icon": "banknote",
                          "url": "/erp/modules/finanzas/?vista=cobros&q=" + _q(r["number"])})
    except Exception:
        return []
    return items[:8]


def register(ctx):
    _CTX[0] = ctx
    return {"init_db": init_db, "schema_version": 1, "routes": [], "dashboard": dashboard,
            "tools": [], "search": search}
