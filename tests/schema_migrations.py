#!/usr/bin/env python3
"""Migraciones de esquema de la Etapa 1 (PR B): versionado parejo de modulos.

Cubre, sobre una copia temporal del arbol y contra el runner real del nucleo
(`_init_tenant` en server.py):

- Instalacion fresca: BD vacia -> todas las versiones registradas
  (core 1, gastos 2, nomina 2, impuestos 3) y formas de tabla vigentes.
- Re-arranque: _init_tenant dos veces es idempotente (sin error ni cambios).
- Upgrade desde la version anterior inmediata: una BD v1 de nomina/gastos
  (pay_periods sin `tipo` con UNIQUE viejo, pay_special_payments sin
  `period_id`, sin idx_exp_report) se lleva a v2 conservando las filas.
- Reanudacion: un rebuild de pay_periods interrumpido a mitad (tabla legacy
  renombrada, tabla nueva ausente) se completa en el siguiente arranque sin
  perder filas.
- Boot HTTP real: el servidor levanta, crea una empresa y sirve los modulos.

Uso:  python3 tests/schema_migrations.py
Sale con codigo 0 si todo pasa.
"""
import importlib.util
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PORT = 18121
BASE = "http://127.0.0.1:%d/erp" % PORT
fails = []


def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else " :: " + str(extra)[:300]))
    if not cond:
        fails.append(name)


def req(jar, method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(BASE + path, data=data, method=method)
    if data:
        r.add_header("Content-Type", "application/json")
    if method not in ("GET", "HEAD"):
        r.add_header("X-ERP-Request", "1")
    if jar:
        r.add_header("Cookie", "; ".join("%s=%s" % (k, v) for k, v in jar.items()))
    try:
        with urllib.request.urlopen(r) as resp:
            txt = resp.read().decode("utf-8", "replace")
            for h in resp.headers.get_all("Set-Cookie") or []:
                kv = h.split(";")[0]
                if "=" in kv:
                    k, v = kv.split("=", 1)
                    jar[k.strip()] = v.strip()
            return resp.status, json.loads(txt or "{}")
    except urllib.error.HTTPError as e:
        txt = e.read().decode("utf-8", "replace")
        try:
            j = json.loads(txt or "{}")
        except Exception:
            j = txt
        return e.code, j


def load_server(work):
    spec = importlib.util.spec_from_file_location("mig_server", os.path.join(work, "server.py"))
    srv = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(srv)
    _conn = srv.get_db()
    try:
        srv.discover_modules(_conn)  # mismo arranque que __main__ en server.py
    finally:
        _conn.close()
    return srv


def versions(conn):
    return {r[0]: r[1] for r in conn.execute(
        "SELECT scope, MAX(version) FROM schema_versions GROUP BY scope").fetchall()}


def cols(conn, table):
    return {r[1] for r in conn.execute("PRAGMA table_info(%s)" % table).fetchall()}


def has_table(conn, table):
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                        (table,)).fetchone() is not None


def has_index(conn, name):
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='index' AND name=?",
                        (name,)).fetchone() is not None


def open_db(srv, cid):
    conn = sqlite3.connect(srv.tenant_path(cid))
    conn.row_factory = sqlite3.Row
    return conn


OLD_PERIODS_DDL = """CREATE TABLE {name} (
    id TEXT PRIMARY KEY, year INTEGER NOT NULL, month INTEGER NOT NULL, half INTEGER NOT NULL,
    pagada INTEGER NOT NULL DEFAULT 0, fecha_pago TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL, UNIQUE(year, month, half))"""

OLD_SPECIAL_DDL = """CREATE TABLE {name} (
    id TEXT PRIMARY KEY, empleado_id TEXT NOT NULL REFERENCES pay_employees(id) ON DELETE CASCADE,
    tipo TEXT NOT NULL DEFAULT 'bonificacion', concepto TEXT NOT NULL DEFAULT '',
    monto_cents INTEGER NOT NULL DEFAULT 0, fecha TEXT NOT NULL DEFAULT '',
    nota TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL, updated_at TEXT NOT NULL)"""


def downgrade_to_v1(conn):
    """Deja la BD (recien creada por el esquema vigente) como una v1 real:
    periods forma vieja con UNIQUE, specials sin period_id, sin idx_exp_report,
    versiones 2 borradas y datos de muestra insertados en la forma vieja."""
    conn.execute("PRAGMA foreign_keys=OFF")
    conn.execute("PRAGMA legacy_alter_table=ON")
    try:
        conn.execute("DROP INDEX IF EXISTS idx_pay_periods_nomina")
        conn.execute("ALTER TABLE pay_periods RENAME TO periods_new_tmp")
        conn.execute(OLD_PERIODS_DDL.format(name="pay_periods"))
        conn.execute("INSERT INTO pay_periods VALUES ('per_old',2026,12,1,0,'','2026-12-01T00:00:00')")
        conn.execute("DROP TABLE periods_new_tmp")
        conn.execute("DROP INDEX IF EXISTS idx_pay_special_period")
        conn.execute("ALTER TABLE pay_special_payments RENAME TO special_new_tmp")
        conn.execute(OLD_SPECIAL_DDL.format(name="pay_special_payments"))
        conn.execute("""INSERT INTO pay_special_payments
            (id,empleado_id,tipo,concepto,monto_cents,fecha,nota,created_at,updated_at)
            SELECT id,empleado_id,tipo,concepto,monto_cents,fecha,nota,created_at,updated_at
            FROM special_new_tmp""")
        conn.execute("DROP TABLE special_new_tmp")
    finally:
        conn.execute("PRAGMA legacy_alter_table=OFF")
        conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("DROP INDEX IF EXISTS idx_exp_report")
    conn.execute("DELETE FROM schema_versions WHERE (scope='nomina' AND version=2) OR (scope='gastos' AND version>=2)")
    ts = "2026-12-01T00:00:00"
    conn.execute("""INSERT INTO pay_employees (id,nombre,salario_cents,fecha_ingreso,created_at,updated_at)
        VALUES ('emp_old','Viejo Migra',2500000,'2024-01-01',?,?)""", (ts, ts))
    conn.execute("""INSERT INTO pay_special_payments
        (id,empleado_id,tipo,concepto,monto_cents,fecha,created_at,updated_at)
        VALUES ('sp_old','emp_old','bonificacion','Bono viejo',100000,'2026-12-20',?,?)""", (ts, ts))
    # Registros dependientes del periodo (pay_periods se reconstruye en v2):
    # deben sobrevivir a la reconstruccion con sus relaciones intactas.
    conn.execute("""INSERT INTO pay_entries
        (id,period_id,empleado_id,fecha,extra35,extra100,noct,aus_horas,aus_pagadas,nota,created_at,updated_at)
        VALUES ('ent_old','per_old','emp_old','2026-12-10',2.5,1.0,0.5,0,0,'jornada v1',?,?)""", (ts, ts))
    conn.execute("""INSERT INTO pay_deductions
        (id,period_id,empleado_id,monto_cents,nota,created_at)
        VALUES ('ded_old','per_old','emp_old',75000,'Descuento v1',?)""", (ts,))
    conn.commit()


def main():
    tmp = tempfile.mkdtemp(prefix="erp-mig-")
    work = os.path.join(tmp, "erp")
    shutil.copytree(ROOT, work, ignore=shutil.ignore_patterns(
        ".git", "erp.db*", "uploads", "__pycache__", "*.pyc", "backups"))
    srv = load_server(work)
    os.makedirs(srv.TENANTS_DIR, exist_ok=True)

    # ---------- 1. instalacion fresca ----------
    conn = open_db(srv, "co_fresh")
    srv._init_tenant(conn, "co_fresh")
    vs = versions(conn)
    check("fresco: versiones registradas", vs.get("core") == 11 and vs.get("gastos") == 4
          and vs.get("nomina") == 2 and vs.get("impuestos") == 3
          and vs.get("ventas") == 1 and vs.get("facturacion") == 1
          and vs.get("finanzas") == 1 and vs.get("contabilidad") == 1, vs)
    check("fresco: pay_periods con tipo/titulo/fecha",
          {"tipo", "titulo", "fecha"} <= cols(conn, "pay_periods"), cols(conn, "pay_periods"))
    check("fresco: pay_special_payments con period_id", "period_id" in cols(conn, "pay_special_payments"))
    check("fresco: indices clave", all(has_index(conn, i) for i in (
        "idx_pay_periods_nomina", "idx_pay_special_period", "idx_pay_special_emp",
        "idx_exp_date", "idx_exp_report", "idx_f606_report")))
    check("fresco: f606 con sort_order/source_url",
          {"sort_order", "source_url"} <= cols(conn, "f606_invoices"))
    check("fresco: sin tabla legacy residual", not has_table(conn, "pay_periods_legacy_tipo"))
    check("fresco: audit_outbox del tenant creada (core v2)", has_table(conn, "audit_outbox"))
    check("fresco: organizacion core v3 sembrada (Casa Matriz/CM + Almacen principal/AP)",
          has_table(conn, "branches") and has_table(conn, "warehouses")
          and conn.execute("SELECT name FROM branches WHERE id='br_default'").fetchone()["name"] == "Casa Matriz"
          and conn.execute("SELECT name FROM warehouses WHERE id='wh_default'").fetchone()["name"] == "Almacén principal")
    check("fresco: inventario core v9+/v10 con saldos por ubicacion y ventas integradas",
          has_table(conn, "stock_balances") and has_table(conn, "stock_transfer_lines")
          and "location_id" in cols(conn, "stock_balances")
          and "reference_balance" in cols(conn, "stock_count_lines")
          and "variant_id" not in cols(conn, "stock_transfers")
          and has_table(conn, "stock_movements") and has_table(conn, "stock_reservations"))
    check("fresco: ventas/finanzas core v10 presentes",
          has_table(conn, "sales_quotes") and has_table(conn, "sales_payment_allocations")
          and has_table(conn, "fiscal_document_sequences") and has_table(conn, "financial_transactions")
          and conn.execute("SELECT COUNT(*) FROM payment_methods").fetchone()[0] == 4)
    check("fresco: ventas/facturacion/finanzas core v11 presentes",
          {"document_status", "fiscal_status", "template_key",
           "representation_snapshot", "issuer_snapshot", "customer_snapshot",
           "global_discount_cents", "sales_dispatch_id"} <= cols(conn, "sales_invoices")
          and has_table(conn, "finance_accounts") and has_table(conn, "sales_permission_grants")
          and "invoiced_quantity" in cols(conn, "sales_order_lines")
          and "invoiced_quantity" in cols(conn, "sales_dispatch_lines")
          and "base_discount_amount_cents" in cols(conn, "sales_invoice_lines")
          and "account_id" in cols(conn, "sales_payments")
          and "account_id" in cols(conn, "financial_transactions")
          and conn.execute("SELECT COUNT(*) FROM finance_accounts").fetchone()[0] >= 2)
    conn.close()

    # ---------- 2. re-arranque idempotente ----------
    conn = open_db(srv, "co_fresh")
    srv._init_tenant(conn, "co_fresh")
    check("rearranque: versiones estables", versions(conn) == vs, versions(conn))
    conn.close()

    # ---------- 3. upgrade desde v1 (nomina y gastos) ----------
    shutil.copy(srv.tenant_path("co_fresh"), srv.tenant_path("co_up"))
    conn = open_db(srv, "co_up")
    downgrade_to_v1(conn)
    check("v1: pay_periods sin tipo (estado previo)", "tipo" not in cols(conn, "pay_periods"))
    check("v1: specials sin period_id (estado previo)", "period_id" not in cols(conn, "pay_special_payments"))
    check("v1: versiones previas", versions(conn).get("nomina") == 1 and versions(conn).get("gastos") == 1)
    conn.close()
    conn = open_db(srv, "co_up")
    srv._init_tenant(conn, "co_up")
    vs2 = versions(conn)
    check("upgrade: versiones a 2 (nomina) y 4 (gastos)", vs2.get("nomina") == 2 and vs2.get("gastos") == 4, vs2)
    check("upgrade: pay_periods gana tipo", "tipo" in cols(conn, "pay_periods"))
    row = conn.execute("SELECT tipo,pagada FROM pay_periods WHERE id='per_old'").fetchone()
    check("upgrade: fila de periodo conservada como nomina",
          row is not None and row["tipo"] == "nomina" and row["pagada"] == 0, dict(row) if row else None)
    check("upgrade: indice parcial solo-nomina creado", has_index(conn, "idx_pay_periods_nomina"))
    check("upgrade: specials ganan period_id", "period_id" in cols(conn, "pay_special_payments"))
    row = conn.execute("SELECT period_id, monto_cents FROM pay_special_payments WHERE id='sp_old'").fetchone()
    check("upgrade: pago especial conservado (period_id por defecto)",
          row is not None and row["period_id"] == "" and row["monto_cents"] == 100000, dict(row) if row else None)
    row = conn.execute("SELECT nombre FROM pay_employees WHERE id='emp_old'").fetchone()
    check("upgrade: empleado conservado", row is not None and row["nombre"] == "Viejo Migra")
    check("upgrade: idx_exp_report restaurado", has_index(conn, "idx_exp_report"))
    check("upgrade: sin tabla legacy residual", not has_table(conn, "pay_periods_legacy_tipo"))
    _e = conn.execute("SELECT period_id,empleado_id,fecha,extra35 FROM pay_entries WHERE id='ent_old'").fetchone()
    check("upgrade: entry conservado con valores",
          _e is not None and _e["period_id"] == "per_old" and _e["empleado_id"] == "emp_old"
          and _e["fecha"] == "2026-12-10" and float(_e["extra35"]) == 2.5, dict(_e) if _e else None)
    _d = conn.execute("SELECT period_id,empleado_id,monto_cents FROM pay_deductions WHERE id='ded_old'").fetchone()
    check("upgrade: deduction conservado con valores",
          _d is not None and _d["period_id"] == "per_old" and _d["monto_cents"] == 75000, dict(_d) if _d else None)
    _j = conn.execute("""SELECT COUNT(*) c FROM pay_entries e
        JOIN pay_periods pe ON pe.id=e.period_id JOIN pay_employees em ON em.id=e.empleado_id""").fetchone()
    check("upgrade: relaciones entry->periodo/empleado resolubles", _j["c"] == 1, _j["c"])
    _fk = conn.execute("PRAGMA foreign_key_check").fetchall()
    check("upgrade: PRAGMA foreign_key_check sin errores", _fk == [], _fk[:3])
    conn.close()

    # ---------- 4. reanudacion tras rebuild interrumpido ----------
    shutil.copy(srv.tenant_path("co_up"), srv.tenant_path("co_mid"))
    conn = open_db(srv, "co_mid")
    conn.execute("PRAGMA foreign_keys=OFF")
    conn.execute("PRAGMA legacy_alter_table=ON")
    conn.execute("DROP INDEX IF EXISTS idx_pay_periods_nomina")
    conn.execute("ALTER TABLE pay_periods RENAME TO pay_periods_new_tmp")
    conn.execute(OLD_PERIODS_DDL.format(name="pay_periods_legacy_tipo"))
    conn.execute("INSERT INTO pay_periods_legacy_tipo VALUES ('per_mid',2027,1,1,1,'2027-01-16','2027-01-01T00:00:00')")
    conn.execute("INSERT INTO pay_periods_legacy_tipo VALUES ('per_old',2026,12,1,0,'','2026-12-01T00:00:00')")
    conn.execute("DROP TABLE pay_periods_new_tmp")
    conn.execute("PRAGMA legacy_alter_table=OFF")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("DELETE FROM schema_versions WHERE scope='nomina' AND version=2")
    conn.commit()
    check("interrumpido: periods ausente y legacy presente",
          not has_table(conn, "pay_periods") and has_table(conn, "pay_periods_legacy_tipo"))
    conn.close()
    conn = open_db(srv, "co_mid")
    srv._init_tenant(conn, "co_mid")
    check("reanudado: version nomina en 2", versions(conn).get("nomina") == 2, versions(conn))
    row = conn.execute("SELECT tipo,pagada FROM pay_periods WHERE id='per_mid'").fetchone()
    check("reanudado: fila legacy conservada con su pagada",
          row is not None and row["tipo"] == "nomina" and row["pagada"] == 1, dict(row) if row else None)
    check("reanudado: legacy eliminada", not has_table(conn, "pay_periods_legacy_tipo"))
    _e = conn.execute("SELECT period_id FROM pay_entries WHERE id='ent_old'").fetchone()
    check("reanudado: entry del periodo reconstruido conservado", _e is not None and _e["period_id"] == "per_old")
    _fk = conn.execute("PRAGMA foreign_key_check").fetchall()
    check("reanudado: PRAGMA foreign_key_check sin errores", _fk == [], _fk[:3])
    conn.close()

    # ---------- 5. boot HTTP real ----------
    jar = {}
    env = dict(os.environ, PORT=str(PORT))
    proc = subprocess.Popen([sys.executable, "server.py"], cwd=work, env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        ok = False
        for _ in range(80):
            try:
                s, _ = req(jar, "GET", "/api/health")
                if s == 200:
                    ok = True
                    break
            except Exception:
                pass
            time.sleep(0.15)
        check("http: servidor levanta", ok)
        s, j = req(jar, "POST", "/api/setup", {"name": "Admin Migra", "username": "admin@migra.com",
                                               "password": "admin12345", "company": "Migra SRL"})
        check("http: setup crea empresa (tenant fresco por runner)", s == 201, (s, j))
        s, _ = req(jar, "GET", "/api/modules/nomina/settings")
        check("http: nomina responde tras migrar", s == 200, s)
        s, _ = req(jar, "GET", "/api/modules/gastos/expenses")
        check("http: gastos responde tras migrar", s == 200, s)
        s, _ = req(jar, "GET", "/api/modules/impuestos/606/meta")
        check("http: impuestos responde tras migrar", s == 200, s)
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()

    print("FALLOS:", fails if fails else "ninguno")
    return 1 if fails else 0


if __name__ == "__main__":
    raise SystemExit(main())
