#!/usr/bin/env python3
"""Contratos del nucleo de la Etapa 1 (PR C): settings, auditoria y shared code.

- Settings del core: `currency`/`company` solo se escriben como admin
  (anonimo 401, member 403, admin OK); sin esas claves un member no es 403.
- Namespace de Nomina: las tasas viven en claves `nomina_*`; la lectura cae
  a la clave legada sin prefijo en tenants v1 y la primera escritura admin
  migra la clave (escribe la prefijada y borra la legada).
- Auditoria (M6): cada mutacion de negocio de Gastos/Nomina/Impuestos deja
  fila en audit_events (verificado por accion), y toda tool IA ejecutada con
  exito via _exec_tool deja `tool.execute` (las bloqueadas por rol, no).
- Central: las tablas f606_* pre-multi-empresa se retiran al arrancar
  (despues de migrate_legacy_tenant), sin tocar las BDs tenant.
- Shared code: modules/_common eliminado (sin referencias); _template
  declara el contrato real completo y su icono existe.

Uso:  python3 tests/core_contracts.py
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
PORT = 18131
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


def _id(j, *keys):
    if isinstance(j, dict):
        for k in keys:
            if isinstance(j.get(k), dict) and j[k].get("id"):
                return j[k]["id"]
        if j.get("id"):
            return j["id"]
    return None


def main():
    tmp = tempfile.mkdtemp(prefix="erp-core-")
    work = os.path.join(tmp, "erp")
    shutil.copytree(ROOT, work, ignore=shutil.ignore_patterns(
        ".git", "erp.db*", "uploads", "__pycache__", "*.pyc", "backups"))

    # Central pre-multi-empresa de muestra: tablas f606_* huerfanas con fila.
    _seed = sqlite3.connect(os.path.join(work, "erp.db"))
    _seed.execute("CREATE TABLE f606_reports (id TEXT PRIMARY KEY)")
    _seed.execute("CREATE TABLE f606_invoices (id TEXT PRIMARY KEY)")
    _seed.execute("INSERT INTO f606_reports VALUES ('r_legacy')")
    _seed.execute("INSERT INTO f606_invoices VALUES ('f_legacy')")
    _seed.commit(); _seed.close()

    env = dict(os.environ, PORT=str(PORT))
    proc = subprocess.Popen([sys.executable, "server.py"], cwd=work, env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    anon, admin, member = {}, {}, {}
    try:
        for _ in range(80):
            try:
                s, _ = req(anon, "GET", "/api/health")
                if s == 200:
                    break
            except Exception:
                pass
            time.sleep(0.15)
        else:
            check("arranque", False, "sin respuesta en /api/health")
            return 1

        # ---------- central: f606_* huerfanas retiradas al arrancar ----------
        _c = sqlite3.connect(os.path.join(work, "erp.db"))
        _tabs = {r[0] for r in _c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        check("central: f606_reports/f606_invoices retiradas", "f606_reports" not in _tabs and "f606_invoices" not in _tabs, sorted(_tabs)[:12])
        check("central: companies creada junto a la limpieza", "companies" in _tabs)
        _c.close()

        # ---------- usuarios ----------
        s, j = req(admin, "POST", "/api/setup", {"name": "Admin", "username": "admin@core.com", "password": "admin12345", "company": "Core SRL"})
        check("setup admin", s == 201, (s, j))
        co1 = j["user"]["company_id"]
        s, j = req(admin, "POST", "/api/users", {"name": "Miembro", "username": "miembro@core.com", "password": "miembro123", "role": "member"})
        check("admin crea miembro", s == 201, (s, j))
        s, j = req(member, "POST", "/api/login", {"username": "miembro@core.com", "password": "miembro123"})
        check("login miembro", s == 200, (s, j))

        # ---------- settings del core: escritura solo admin ----------
        s, _ = req(anon, "POST", "/api/settings", {"currency": "US$"})
        check("core settings: anonimo 401", s == 401, s)
        s, _ = req(member, "POST", "/api/settings", {"currency": "US$"})
        check("core settings: member no escribe currency (403)", s == 403, s)
        s, _ = req(member, "POST", "/api/settings", {"company": "Otra"})
        check("core settings: member no escribe company (403)", s == 403, s)
        s, _ = req(member, "POST", "/api/settings", {})
        check("core settings: member sin claves del core no es 403", s == 200, s)
        s, _ = req(admin, "POST", "/api/settings", {"currency": "RD$"})
        check("core settings: admin escribe currency", s == 200, s)

        tenant_db_path = os.path.join(work, "tenants", co1 + ".db")
        check("tenant: archivo creado por setup", os.path.isfile(tenant_db_path))

        def tenant_setting(key):
            _t = sqlite3.connect(tenant_db_path)
            try:
                r = _t.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
                return r[0] if r else None
            finally:
                _t.close()

        def seed_legacy_settings():
            _t = sqlite3.connect(tenant_db_path)
            try:
                _t.execute("INSERT OR REPLACE INTO settings VALUES ('dias_mes','20')")
                _t.execute("INSERT OR REPLACE INTO settings VALUES ('vacation_policy','advance')")
                _t.commit()
            finally:
                _t.close()

        # ---------- nomina: namespace con fallback y migracion al escribir ----------
        seed_legacy_settings()
        s, j = req(member, "GET", "/api/modules/nomina/settings")
        _pay = j.get("pay") or {}
        check("nomina settings: fallback lee clave legada dias_mes", s == 200 and _pay.get("dias_mes") == 20, (s, _pay))
        check("nomina settings: fallback lee vacation_policy legada", _pay.get("vacation_policy") == "advance", _pay)
        s, j = req(admin, "POST", "/api/modules/nomina/settings", {"dias_mes": 24, "vacation_policy": "strict"})
        check("nomina settings: admin guarda con namespace", s == 200, (s, j))
        check("nomina settings: nomina_dias_mes escrita", tenant_setting("nomina_dias_mes") == "24", tenant_setting("nomina_dias_mes"))
        check("nomina settings: clave legada dias_mes eliminada", tenant_setting("dias_mes") is None)
        check("nomina settings: nomina_vacation_policy escrita", tenant_setting("nomina_vacation_policy") == "strict")
        check("nomina settings: clave legada vacation_policy eliminada", tenant_setting("vacation_policy") is None)
        s, j = req(admin, "GET", "/api/modules/nomina/settings")
        check("nomina settings: lectura ya desde namespace", (j.get("pay") or {}).get("dias_mes") == 24, j)

        # ---------- auditoria: mutaciones de negocio ----------
        # Nomina (empleado desechable con ingreso viejo para payouts)
        s, j = req(admin, "POST", "/api/modules/nomina/employees", {"nombre": "Audit Emp", "cedula": "00100000999", "salario": 30000, "fecha_ingreso": "2025-01-01"})
        emp = _id(j, "employee")
        req(admin, "PATCH", "/api/modules/nomina/employees/%s" % emp, {"salario": 31000})
        s, j = req(admin, "POST", "/api/modules/nomina/employees/%s/contracts" % emp, {"salario": 30000, "inicio": "2025-01-01"})
        con = _id(j, "contract")
        req(admin, "PATCH", "/api/modules/nomina/employees/%s/contracts/%s" % (emp, con), {"salario": 32000, "inicio": "2025-01-01"})
        s, j = req(admin, "POST", "/api/modules/nomina/periods", {"year": 2026, "month": 12, "half": 1})
        per = _id(j, "period")
        s, j = req(admin, "POST", "/api/modules/nomina/special-payments", {"empleado_id": emp, "tipo": "bonificacion", "concepto": "BAudit", "monto": 500, "fecha": "2026-12-20"})
        sp = _id(j, "special_payment", "payment")
        req(admin, "PATCH", "/api/modules/nomina/special-payments/%s" % sp, {"monto": 600})
        req(admin, "POST", "/api/modules/nomina/special-payments/regalia", {"year": 2026})
        s, j = req(member, "POST", "/api/modules/nomina/periods/%s/entries" % per, {"empleado_id": emp, "fecha": "2026-12-10", "extra35": 1})
        check("audit fixture: entry creado por member", s in (200, 201), (s, j))
        s, j = req(admin, "GET", "/api/modules/nomina/periods/%s" % per)
        _ents = j.get("entries") or (j.get("period") or {}).get("entries") or []
        ent = next((e["id"] for e in _ents if e.get("empleado_id") == emp), None) or (_ents[-1]["id"] if _ents else None)
        if ent:
            req(member, "PATCH", "/api/modules/nomina/entries/%s" % ent, {"extra35": 2})
            req(member, "DELETE", "/api/modules/nomina/entries/%s" % ent)
        s, j = req(admin, "POST", "/api/modules/nomina/periods/%s/deductions" % per, {"empleado_id": emp, "monto": 100})
        s2, j2 = req(admin, "GET", "/api/modules/nomina/periods/%s" % per)
        _deds = j2.get("deductions") or []
        ded = _deds[-1]["id"] if _deds else "d_nope"
        req(admin, "DELETE", "/api/modules/nomina/deductions/%s" % ded)
        s, j = req(admin, "POST", "/api/modules/nomina/holidays", {"fecha": "2026-12-26", "nombre": "AuditHol"})
        req(admin, "GET", "/api/modules/nomina/holidays")
        s, j = req(admin, "GET", "/api/modules/nomina/holidays")
        hol = next((h["id"] for h in (j.get("holidays") or []) if h.get("nombre") == "AuditHol"), "h_nope")
        req(admin, "DELETE", "/api/modules/nomina/holidays/%s" % hol)
        s, j = req(member, "POST", "/api/modules/nomina/vacations", {"empleado_id": emp, "inicio": "2026-12-21", "fin": "2026-12-22"})
        vac = _id(j, "vacation")
        if vac:
            req(member, "PATCH", "/api/modules/nomina/vacations/%s" % vac, {"nota": "audit"})
            req(member, "DELETE", "/api/modules/nomina/vacations/%s" % vac)
        s, j = req(admin, "POST", "/api/modules/nomina/vacation-payouts", {"empleado_id": emp, "fecha": "2026-12-23", "dias": 1})
        payo = _id(j, "payout")
        if payo:
            req(admin, "PATCH", "/api/modules/nomina/vacation-payouts/%s" % payo, {"dias": 2})
            req(admin, "DELETE", "/api/modules/nomina/vacation-payouts/%s" % payo)
        req(admin, "DELETE", "/api/modules/nomina/special-payments/%s" % sp)
        req(admin, "DELETE", "/api/modules/nomina/employees/%s/contracts/%s" % (emp, con))
        req(admin, "DELETE", "/api/modules/nomina/employees/%s" % emp)

        # Gastos
        s, j = req(member, "POST", "/api/modules/gastos/expenses", {"date": "2026-12-02", "description": "audit gasto", "amount": 100})
        gexp = _id(j, "expense")
        req(member, "PATCH", "/api/modules/gastos/expenses/%s" % gexp, {"date": "2026-12-02", "description": "audit gasto e", "amount": 110})
        s, j = req(member, "POST", "/api/modules/gastos/expenses", {"date": "2026-12-03", "description": "audit gasto 2", "amount": 50})
        gexp2 = _id(j, "expense")
        s, j = req(member, "POST", "/api/modules/gastos/reports", {"title": "AuditRep", "period_start": "2026-12-01", "period_end": "2026-12-31", "expense_ids": [gexp]})
        grep_ = _id(j, "report")
        req(member, "PATCH", "/api/modules/gastos/reports/%s" % grep_, {"title": "AuditRep2"})
        req(member, "POST", "/api/modules/gastos/reports/%s/add-expenses" % grep_, {"expense_ids": [gexp2]})
        req(member, "POST", "/api/modules/gastos/reports/%s/remove-expense" % grep_, {"expense_id": gexp2})
        s, j = req(admin, "POST", "/api/modules/gastos/reports/%s/payments" % grep_, {"amount": 10, "paid_at": "2026-12-20"})
        s2, j2 = req(admin, "GET", "/api/modules/gastos/reports/%s" % grep_)
        _pays = ((j2.get("report") or j2).get("payments") or []) if isinstance(j2, dict) else []
        gpay = _pays[-1]["id"] if _pays else "p_nope"
        req(admin, "DELETE", "/api/modules/gastos/reports/%s/payments/%s" % (grep_, gpay))
        req(admin, "DELETE", "/api/modules/gastos/expenses/%s" % gexp2)

        # Impuestos (captura member + ediciones admin)
        s, j = req(member, "POST", "/api/modules/impuestos/606/reports", {"period": "202612", "name": "Audit606"})
        irep = _id(j, "report")
        req(admin, "PATCH", "/api/modules/impuestos/606/reports/%s" % irep, {"name": "Audit606 Dic"})
        s, j = req(member, "POST", "/api/modules/impuestos/606/reports/%s/records" % irep,
                   {"encf": "B0100000901", "rnc_emisor": "10123456789", "fecha": "2026-12-15", "monto_total": 1180, "itbis": 180})
        irec = _id(j, "record")
        req(member, "PATCH", "/api/modules/impuestos/606/records/%s" % irec, {"monto_total": 1180})
        s, j = req(member, "GET", "/api/modules/impuestos/606/reports/%s/records" % irep)
        _ids = [(r.get("record") or r).get("id") if isinstance(r, dict) else None for r in (j.get("records") or [])]
        _ids = [x for x in _ids if x]
        if _ids:
            req(member, "POST", "/api/modules/impuestos/606/reports/%s/records/reorder" % irep, {"ids": list(reversed(_ids))})
        req(admin, "POST", "/api/modules/impuestos/606/records/bulk", {"ids": [irec], "fields": {"isc": 5}})

        def audit_actions():
            _c = sqlite3.connect(os.path.join(work, "erp.db"))
            try:
                return {r[0] for r in _c.execute("SELECT DISTINCT action FROM audit_events")}
            finally:
                _c.close()

        acts = audit_actions()
        expected = [
            "nomina.employee_create", "nomina.employee_update", "nomina.employee_delete",
            "nomina.contract_create", "nomina.contract_update", "nomina.contract_delete",
            "nomina.special_create", "nomina.special_update", "nomina.special_delete",
            "nomina.regalia_all", "nomina.period_create",
            "nomina.entry_create", "nomina.entry_update", "nomina.entry_delete",
            "nomina.deduction_create", "nomina.deduction_delete",
            "nomina.settings_update", "nomina.holiday_create", "nomina.holiday_delete",
            "nomina.vacation_create", "nomina.vacation_update", "nomina.vacation_delete",
            "nomina.payout_create", "nomina.payout_update", "nomina.payout_delete",
            "gastos.expense_create", "gastos.expense_update", "gastos.expense_delete",
            "gastos.report_create", "gastos.report_update",
            "gastos.report_add_expenses", "gastos.report_remove_expense", "gastos.payment_delete",
            "impuestos.report_create", "impuestos.report_update",
            "impuestos.record_create", "impuestos.record_update",
            "impuestos.records_reorder", "impuestos.records_bulk_edit",
        ]
        for a in expected:
            check("audit registrado: " + a, a in acts, "presentes: %s" % sorted(acts)[:30])

        # ---------- outbox: fallo deliberado de la central ----------
        # Renombrar audit_events hace fallar TODA entrega del servidor HTTP;
        # el negocio debe responder igual y el evento quedar durable en el
        # outbox del tenant (intentado, con error registrado), nunca perdido.
        _c = sqlite3.connect(os.path.join(work, "erp.db"))
        _c.execute("ALTER TABLE audit_events RENAME TO audit_events_hidden")
        _c.commit(); _c.close()
        s, j = req(admin, "POST", "/api/modules/nomina/holidays", {"fecha": "2026-12-27", "nombre": "OutboxHol"})
        check("outbox: el negocio responde 200 con la central rota", s in (200, 201), (s, j))
        _t = sqlite3.connect(tenant_db_path)
        _pend = _t.execute("SELECT action, attempts, last_error FROM audit_outbox "
                           "WHERE action='nomina.holiday_create'").fetchall()
        check("outbox: evento pendiente en el tenant con error registrado",
              len(_pend) >= 1 and _pend[0][1] >= 1 and _pend[0][2] != "", _pend[:2])
        _t.close()
        _c = sqlite3.connect(os.path.join(work, "erp.db"))
        _c.execute("ALTER TABLE audit_events_hidden RENAME TO audit_events")
        _c.commit(); _c.close()
        s, j = req(admin, "POST", "/api/modules/nomina/holidays", {"fecha": "2026-12-28", "nombre": "OutboxHol2"})
        check("outbox: accion posterior dispara flush tras sanar", s in (200, 201), (s, j))
        _t = sqlite3.connect(tenant_db_path)
        _left = _t.execute("SELECT COUNT(*) FROM audit_outbox").fetchone()[0]
        _t.close()
        check("outbox: pendientes entregados y limpiados", _left == 0, _left)
        _c = sqlite3.connect(os.path.join(work, "erp.db"))
        _n27 = _c.execute("SELECT COUNT(*) FROM audit_events WHERE action='nomina.holiday_create' "
                          "AND detail LIKE '%2026-12-27%'").fetchone()[0]
        _c.close()
        check("outbox: el evento que fallo llego a la central al sanar", _n27 == 1, _n27)

        # ---------- auditoria de tools IA via _exec_tool ----------
        def load_mod(relname, path):
            spec = importlib.util.spec_from_file_location(relname, os.path.join(work, path))
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod

        srv = load_mod("core_server", "server.py")
        gas = load_mod("core_gastos", "modules/gastos/module.py")
        nom = load_mod("core_nomina", "modules/nomina/module.py")
        admin_user = {"id": "u-admin", "role": "admin", "company_id": co1, "username": "admin@core.com"}
        member_user = {"id": "u-member", "role": "member", "company_id": co1, "username": "miembro@core.com"}
        resumen = next(t for t in gas.TOOLS if t["name"] == "gastos_resumen")
        r = srv._exec_tool(resumen, member_user, {})
        check("tool de lectura ejecuta como member", isinstance(r, dict) and "error" not in r, str(r)[:160])
        acts = audit_actions()
        check("audit tool.execute tras tool exitosa", "tool.execute" in acts, sorted(acts)[-8:])
        _c = sqlite3.connect(os.path.join(work, "erp.db"))
        _n0 = _c.execute("SELECT COUNT(*) FROM audit_events WHERE action='tool.execute'").fetchone()[0]
        _c.close()
        marcar = next(t for t in nom.TOOLS if t["name"] == "nomina_marcar_pagada")
        r = srv._exec_tool(marcar, member_user, {"id": per, "pagada": True})
        _c = sqlite3.connect(os.path.join(work, "erp.db"))
        _n1 = _c.execute("SELECT COUNT(*) FROM audit_events WHERE action='tool.execute'").fetchone()[0]
        _c.close()
        check("tool admin bloqueada a member no deja tool.execute", isinstance(r, dict) and "error" in r and _n1 == _n0, (r, _n0, _n1))

        # Outbox de tools: con la central rota el evento no se pierde.
        _c = sqlite3.connect(os.path.join(work, "erp.db"))
        _c.execute("ALTER TABLE audit_events RENAME TO audit_events_hidden")
        _c.commit(); _c.close()
        r = srv._exec_tool(resumen, member_user, {})
        _tout = sqlite3.connect(srv.tenant_path(co1))
        _tpend = _tout.execute("SELECT COUNT(*) FROM audit_outbox WHERE action='tool.execute'").fetchone()[0]
        _tout.close()
        check("outbox tool: ejecucion con central rota queda pendiente durable",
              isinstance(r, dict) and "error" not in r and _tpend >= 1, (str(r)[:120], _tpend))
        _c = sqlite3.connect(os.path.join(work, "erp.db"))
        _c.execute("ALTER TABLE audit_events_hidden RENAME TO audit_events")
        _c.commit(); _c.close()
        _tout = sqlite3.connect(srv.tenant_path(co1))
        _tout.row_factory = sqlite3.Row
        _delivered = srv._flush_audit_outbox(_tout, co1)
        _left = _tout.execute("SELECT COUNT(*) FROM audit_outbox").fetchone()[0]
        _tout.close()
        check("outbox tool: flush entrega lo pendiente al sanar", _delivered >= 1 and _left == 0, (_delivered, _left))

        # ---------- shared code y plantilla ----------
        check("_common eliminado del arbol", not os.path.exists(os.path.join(work, "modules", "_common")))
        tmpl = load_mod("core_template", "modules/_template/module.py")

        class _Ctx:
            pass

        reg = tmpl.register(_Ctx())
        need = {"init_db", "schema_version", "migrations", "routes", "dashboard", "tools", "search"}
        check("_template declara el contrato real completo", need <= set(reg.keys()), sorted(reg.keys()))
        check("_template: migrations[2] callable", callable((reg.get("migrations") or {}).get(2)))
        _man = json.loads(open(os.path.join(work, "modules", "_template", "module.json")).read())
        check("_template: icono declarado existe", os.path.isfile(
            os.path.join(work, "modules", "_template", "app", _man.get("icon", ""))), _man.get("icon"))

        print("FALLOS:", fails if fails else "ninguno")
        return 1 if fails else 0
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()


if __name__ == "__main__":
    raise SystemExit(main())
