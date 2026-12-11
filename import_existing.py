#!/usr/bin/env python3
"""Copia los datos de la app original de Gastos al modulo Gastos del ERP.

Solo LEE la base original (SQLite en modo read-only) y copia los archivos
de fotos: nunca escribe ni mueve nada en ../gastos/. Los datos quedan en
erp.db (tablas exp_*) y las fotos en modules/gastos/uploads/.

Uso (desde esta carpeta):
    python3 import_existing.py              # importa si el modulo esta vacio
    python3 import_existing.py --dry-run    # solo muestra conteos
    python3 import_existing.py --force      # borra los datos del modulo y reimporta

Si el ERP no tiene usuarios, se copia el usuario de Gastos (con la misma
clave) para que entres con tus credenciales de siempre. Los modulos 606 y
Nomina ya no viven en el ERP: cuando se reconstruyan como modulos en
modules/, tendran su propio importador o su init_db sobre sus tablas.
"""
import argparse
import os
import shutil
import sqlite3
import sys

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
import server  # noqa: E402

MOD_UPLOAD_DIR = os.path.join(BASE, "modules", "gastos", "uploads")
import re as _re
PHOTO_RE = _re.compile(r"^[a-f0-9]+\.(jpg|png|webp|gif|pdf)$")


def ro_conn(path):
    if not os.path.isfile(path):
        return None
    conn = sqlite3.connect("file:%s?mode=ro" % path, uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def table_exists(conn, name):
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None


def count(conn, table):
    if conn is None or not table_exists(conn, table):
        return 0
    return conn.execute('SELECT COUNT(*) c FROM "%s"' % table).fetchone()["c"]


def erp_counts(conn):
    return {
        "usuarios": count(conn, "users"),
        "gastos": count(conn, "exp_expenses"),
        "reportes": count(conn, "exp_reports"),
        "pagos": count(conn, "exp_payments"),
    }


def clear_module_data(conn):
    for t in ("exp_photos", "exp_expenses", "exp_payments", "exp_reports"):
        if table_exists(conn, t):
            conn.execute("DELETE FROM %s" % t)
    removed = 0
    if os.path.isdir(MOD_UPLOAD_DIR):
        for fn in os.listdir(MOD_UPLOAD_DIR):
            if PHOTO_RE.match(fn):
                try:
                    os.unlink(os.path.join(MOD_UPLOAD_DIR, fn))
                    removed += 1
                except OSError:
                    pass
    return removed


def import_gastos(conn, root, dry):
    src = ro_conn(os.path.join(root, "gastos", "gastos.db"))
    if src is None:
        print("  Gastos: no se encontro ../gastos/gastos.db, se omite")
        return {}
    stats = {"usuarios": 0, "gastos": 0, "reportes": 0, "pagos": 0, "fotos": 0}
    if dry:
        stats["usuarios"] = count(src, "users")
        stats["gastos"] = count(src, "expenses")
        stats["reportes"] = count(src, "reports")
        src.close()
        return stats
    user_map = {}
    cur_admin = conn.execute("SELECT id FROM users WHERE role='admin' AND active=1 LIMIT 1").fetchone()
    if count(conn, "users") == 0 and table_exists(src, "users"):
        for u in src.execute("SELECT * FROM users").fetchall():
            if conn.execute("SELECT id FROM users WHERE username=?", (u["username"],)).fetchone():
                continue
            conn.execute("INSERT INTO users (id,name,username,pw,role,active,created_at) VALUES (?,?,?,?,?,?,?)",
                         (u["id"], u["name"], u["username"], u["pw"], u["role"], u["active"], u["created_at"]))
            user_map[u["id"]] = u["id"]
            stats["usuarios"] += 1
    created_by = (cur_admin["id"] if cur_admin else (next(iter(user_map.values())) if user_map else ""))
    if table_exists(src, "settings"):
        row = src.execute("SELECT value FROM settings WHERE key='currency'").fetchone()
        if row:
            server.set_setting(conn, "currency", row["value"])
    sys.path.insert(0, os.path.join(BASE, "modules", "gastos"))
    import module as gastos_mod
    updir_src = os.path.join(root, "gastos", "uploads")
    rep_map = {}
    if table_exists(src, "reports"):
        for r in src.execute("SELECT * FROM reports ORDER BY created_at").fetchall():
            nid = gastos_mod.new_id("r_")
            rep_map[r["id"]] = nid
            keys = set(r.keys())
            paid_cents_src = r["paid_cents"] if "paid_cents" in keys else 0
            conn.execute("""INSERT INTO exp_reports (id,title,notes,status,period_start,period_end,submitted_at,paid_at,paid_note,paid_cents,created_by,created_at,updated_at)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                         (nid, r["title"], r["notes"], r["status"], r["period_start"], r["period_end"],
                          r["submitted_at"], r["paid_at"], r["paid_note"], paid_cents_src or 0,
                          user_map.get(r["created_by"], created_by), r["created_at"], r["updated_at"]))
            stats["reportes"] += 1
    if table_exists(src, "report_payments"):
        for p in src.execute("SELECT * FROM report_payments ORDER BY paid_at, created_at").fetchall():
            if p["report_id"] not in rep_map:
                continue
            pid = p["id"] if not conn.execute("SELECT 1 FROM exp_payments WHERE id=?", (p["id"],)).fetchone() else gastos_mod.new_id("p_")
            conn.execute("INSERT INTO exp_payments (id,report_id,amount_cents,paid_at,note,created_by,created_at) VALUES (?,?,?,?,?,?,?)",
                         (pid, rep_map[p["report_id"]], p["amount_cents"], p["paid_at"], p["note"],
                          user_map.get(p["created_by"], created_by), p["created_at"]))
            stats["pagos"] += 1
    photo_rows = {}
    if table_exists(src, "expense_photos"):
        for r in src.execute("SELECT expense_id, filename, ord FROM expense_photos ORDER BY expense_id, ord").fetchall():
            photo_rows.setdefault(r["expense_id"], []).append(r["filename"])
    if table_exists(src, "expenses"):
        for e in src.execute("SELECT * FROM expenses ORDER BY date, created_at").fetchall():
            nid = gastos_mod.new_id("e_")
            names = photo_rows.get(e["id"]) or ([e["photo"]] if e["photo"] else [])
            copied = []
            for fn in names:
                sp = os.path.join(updir_src, fn)
                if fn and PHOTO_RE.match(fn) and os.path.isfile(sp):
                    os.makedirs(MOD_UPLOAD_DIR, exist_ok=True)
                    dp = os.path.join(MOD_UPLOAD_DIR, fn)
                    if not os.path.exists(dp):
                        shutil.copy2(sp, dp)
                    copied.append(fn)
                    stats["fotos"] += 1
            conn.execute("""INSERT INTO exp_expenses (id,date,description,amount_cents,category,vendor,notes,photo,report_id,created_by,client_id,created_at,updated_at)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                         (nid, e["date"], e["description"], e["amount_cents"], e["category"], e["vendor"], e["notes"],
                          copied[0] if copied else "", rep_map.get(e["report_id"]) if e["report_id"] else None,
                          user_map.get(e["created_by"], created_by), "", e["created_at"], e["updated_at"]))
            conn.executemany("INSERT INTO exp_photos (expense_id,filename,ord) VALUES (?,?,?)",
                             [(nid, fn, i) for i, fn in enumerate(copied)])
            stats["gastos"] += 1
    for old_id, new_id in rep_map.items():
        srcrow = src.execute("SELECT status, paid_at, paid_note FROM reports WHERE id=?", (old_id,)).fetchone()
        if srcrow and srcrow["status"] == "paid":
            pagos = conn.execute("SELECT COALESCE(SUM(amount_cents),0) t FROM exp_payments WHERE report_id=?", (new_id,)).fetchone()["t"]
            total = conn.execute("SELECT COALESCE(SUM(amount_cents),0) t FROM exp_expenses WHERE report_id=?", (new_id,)).fetchone()["t"]
            if pagos < total:
                r2 = conn.execute("SELECT created_at FROM exp_reports WHERE id=?", (new_id,)).fetchone()
                conn.execute("INSERT INTO exp_payments (id,report_id,amount_cents,paid_at,note,created_by,created_at) VALUES (?,?,?,?,?,?,?)",
                             (gastos_mod.new_id("p_"), new_id, total - pagos, srcrow["paid_at"] or r2["created_at"][:10],
                              srcrow["paid_note"] or "", created_by, r2["created_at"]))
                stats["pagos"] += 1
            gastos_mod.sync_paid(conn, new_id)
    src.close()
    return stats


def main():
    ap = argparse.ArgumentParser(description="Importa Gastos (modulo) al ERP (solo lectura de origen)")
    ap.add_argument("--root", default=os.path.dirname(BASE), help="carpeta con gastos/")
    ap.add_argument("--dry-run", action="store_true", help="solo mostrar conteos, no escribir")
    ap.add_argument("--force", action="store_true", help="borrar los datos del modulo Gastos y reimportar")
    args = ap.parse_args()

    conn = server.get_db()
    try:
        # asegura las tablas del modulo (su init_db es del modulo, no del nucleo)
        sys.path.insert(0, os.path.join(BASE, "modules", "gastos"))
        import module as gastos_mod
        gastos_mod.init_db(conn)
        actuales = erp_counts(conn)
        src = ro_conn(os.path.join(args.root, "gastos", "gastos.db"))
        origen = {"usuarios": count(src, "users"), "gastos": count(src, "expenses"), "reportes": count(src, "reports")}
        if src:
            src.close()
        print("ERP ahora (modulo Gastos): %s" % actuales)
        print("Origen Gastos: %s" % origen)
        if args.dry_run:
            print("\n(dry-run: no se escribio nada)")
            return 0
        if actuales["gastos"] and not args.force:
            print("\nEl modulo Gastos ya tiene datos. Usa --force para borrarlos y reimportar.")
            return 2
        if args.force:
            n = clear_module_data(conn)
            print("Datos del modulo Gastos borrados (%d foto(s) eliminadas). Los usuarios del ERP se conservan." % n)
            conn.commit()
        print("\nImportando Gastos...")
        s = import_gastos(conn, args.root, dry=False)
        print("  Gastos: %s" % s)
        conn.commit()
        print("\nERP despues de importar: %s" % erp_counts(conn))
        print("Listo. La app original de Gastos no fue tocada (solo lectura).")
        return 0
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
