"""Modulo Contabilidad: shell con puntos de integracion; sin contabilidad avanzada."""
_CTX = [None]


def init_db(conn):
    pass


def dashboard(conn, ctx):
    return {"badge": 0, "sub": "puntos de integración preparados"}


def search(ctx, conn, user, q):
    return []


def register(ctx):
    _CTX[0] = ctx
    return {"init_db": init_db, "schema_version": 1, "routes": [], "dashboard": dashboard,
            "tools": [], "search": search}
