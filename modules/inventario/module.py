"""Modulo Inventario (Etapa 5): existencias por almacen y ubicacion como
proyeccion de movimientos inmutables.

Las tablas (stock_movements, stock_balances por variante x almacen x ubicacion,
stock_reservations, stock_transfers + stock_transfer_lines y stock_counts +
stock_count_lines con evidencia temporal) y la API /api/inventory/* viven en
el NUCLEO (migracion core v9 y rutas en server.py): este modulo no duplica
logica ni crea tablas. Aqui solo se declara el manifiesto/pagina del modulo,
su aporte al Home y al buscador global. El acceso operativo se controla por
almacen con la fundacion organizacional (Etapa 2)."""
_CTX = [None]


def init_db(conn):
    # Sin tablas propias: el esquema de inventario es del nucleo (core v9).
    pass


def dashboard(conn, ctx):
    try:
        n = conn.execute("SELECT COUNT(*) c FROM stock_balances WHERE quantity<>'0'").fetchone()["c"]
    except Exception:
        n = 0
    return {"badge": n, "sub": "existencias con saldo"}


def search(ctx, conn, user, q):
    from urllib.parse import quote as _q
    q = (q or "").strip()
    if not q:
        return []
    like = "%" + q + "%"
    items = []
    try:
        # Mismo alcance operativo que la API: solo almacenes activos y, para
        # miembros, aquellos con asignacion vigente de sucursal + almacen.
        bypass = bool(user and (user.get("role") == "admin" or user.get("is_super")))
        sql = (
            "SELECT sb.variant_id, sb.warehouse_id, sb.quantity, p.name AS product_name, "
            "p.code AS product_code, v.name AS variant_name, v.sku, w.name AS warehouse_name, "
            "u.code AS unit_code, loc.name AS location_name FROM stock_balances sb "
            "JOIN product_variants v ON v.id=sb.variant_id "
            "JOIN products p ON p.id=v.product_id "
            "JOIN warehouses w ON w.id=sb.warehouse_id "
            "JOIN branches b ON b.id=w.branch_id "
            "JOIN units_of_measure u ON u.id=p.unit_id "
            "LEFT JOIN warehouse_locations loc ON loc.id=sb.location_id "
            "WHERE w.active=1 AND b.active=1 AND (p.name LIKE ? COLLATE NOCASE OR p.code LIKE ? COLLATE NOCASE "
            "OR v.name LIKE ? COLLATE NOCASE OR v.sku LIKE ? COLLATE NOCASE "
            "OR w.name LIKE ? COLLATE NOCASE)")
        params = [like, like, like, like, like]
        if not bypass:
            sql += (
                " AND EXISTS (SELECT 1 FROM user_warehouse_access wa "
                "JOIN user_branch_access ba ON ba.branch_id=w.branch_id AND ba.user_id=wa.user_id "
                "WHERE wa.user_id=? AND wa.warehouse_id=sb.warehouse_id)")
            params.append(user["id"])
        sql += " ORDER BY p.name COLLATE NOCASE LIMIT 8"
        rows = conn.execute(sql, params).fetchall()
    except Exception:
        return []
    for r in rows:
        # El buscador global no salta el control por almacen: solo enlaza al
        # modulo; el listado real filtra por acceso en backend.
        sub = "%s %s · %s · %s" % (r["quantity"], r["unit_code"], r["variant_name"], r["warehouse_name"])
        if r["location_name"]:
            sub += " · " + r["location_name"]
        if r["sku"]:
            sub += " · SKU " + r["sku"]
        items.append({"title": r["product_name"], "subtitle": sub, "icon": "package",
                      "url": "/erp/modules/inventario/?vista=existencias&q=" + _q(r["product_name"])})
    return items


def register(ctx):
    _CTX[0] = ctx
    return {"init_db": init_db, "schema_version": 1, "routes": [], "dashboard": dashboard,
            "tools": [], "search": search}
