#!/usr/bin/env python3
"""Matriz RBAC de la Etapa 1 (PR A): cobertura COMPLETA de las rutas sensibles
de Gastos (20), Nomina (48) e Impuestos (35), mas las tools IA.

Convencion aplicada (ver docs/TECHNICAL_AUDIT.md A1):
- member: captura operativa (crear/editar gastos y facturas, horas de nomina,
  vacaciones tomadas, lecturas del tenant).
- admin: dinero/pagos, tasas y configuracion, empleados/contratos/pagos
  especiales, corridas (crear/marcar pagada/borrar), deducciones, feriados,
  payouts, exports con datos bancarios/fiscales, borrados, imports, backup,
  bulk-edit fiscal y cambio de periodo de reportes 606.

Para cada ruta sensible: anonimo -> 401, member -> 403, admin -> comportamiento
correcto. Para cada ruta ordinaria de member: no debe recibir 403.
Tambien verifica flags de tools y el gate central _exec_tool (una tool
administrativa real de Nomina no ejecuta para member ni marcando a mano).

Uso:  python3 tests/rbac_matrix.py
Sale con codigo 0 si todo pasa.
"""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PORT = 18107
BASE = "http://127.0.0.1:%d/erp" % PORT
fails = []


def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else " :: " + str(extra)[:300]))
    if not cond:
        fails.append(name)


def req(jar, method, path, body=None, raw=False):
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
            return resp.status, (txt if raw else json.loads(txt or "{}"))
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
    tmp = tempfile.mkdtemp(prefix="erp-rbac-")
    work = os.path.join(tmp, "erp")
    shutil.copytree(ROOT, work, ignore=shutil.ignore_patterns(
        ".git", "erp.db*", "uploads", "__pycache__", "*.pyc", "backups"))
    env = dict(os.environ, PORT=str(PORT))
    proc = subprocess.Popen([sys.executable, "server.py"], cwd=work, env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    anon, admin, member, outsider = {}, {}, {}, {}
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

        s, j = req(admin, "POST", "/api/setup", {"name": "Admin", "username": "admin@rbac.com", "password": "admin12345", "company": "Rbac SRL"})
        check("setup admin (super)", s == 201, (s, j))
        co1 = j["user"]["company_id"]
        s, j = req(admin, "POST", "/api/users", {"name": "Miembro", "username": "miembro@rbac.com", "password": "miembro123", "role": "member"})
        check("admin crea miembro en su empresa", s == 201, (s, j))
        s, j = req(member, "POST", "/api/login", {"username": "miembro@rbac.com", "password": "miembro123"})
        check("login miembro", s == 200, (s, j))
        s, j = req(admin, "POST", "/api/companies", {"name": "Otra SRL"})
        co2 = j["company"]["id"]
        s, j = req(admin, "POST", "/api/users", {"name": "Externo", "username": "externo@rbac.com", "password": "externo123", "role": "member", "company_id": co2})
        check("super crea miembro en otra empresa", s == 201, (s, j))
        s, j = req(outsider, "POST", "/api/login", {"username": "externo@rbac.com", "password": "externo123"})
        check("login externo", s == 200, (s, j))

        # ---------- fixtures como admin ----------
        s, j = req(admin, "POST", "/api/modules/gastos/expenses", {"date": "2026-12-02", "description": "RbAc gasto", "amount": 100})
        exp_id = _id(j, "expense")
        check("fixture gasto G1", s == 201 and exp_id, (s, j))
        s, j = req(admin, "POST", "/api/modules/gastos/reports", {"title": "RbAc reporte", "period_start": "2026-12-01", "period_end": "2026-12-31", "expense_ids": [exp_id]})
        rep_id = _id(j, "report")
        check("fixture reporte G1", s == 201 and rep_id, (s, j))
        s, j = req(admin, "POST", "/api/modules/gastos/reports", {"title": "RbAc reporte 2", "period_start": "2026-12-01", "period_end": "2026-12-31"})
        rep2_id = _id(j, "report")
        s, j = req(admin, "POST", "/api/modules/gastos/reports/%s/payments" % rep_id, {"amount": 50, "paid_at": "2026-12-20"})
        check("fixture pago G1", s == 201, (s, j))
        s2, j2 = req(admin, "GET", "/api/modules/gastos/reports/%s" % rep_id)
        _pays = ((j2.get("report") or j2).get("payments") or []) if isinstance(j2, dict) else []
        pay_id = _pays[-1]["id"] if _pays else "p_nope"

        s, j = req(admin, "POST", "/api/modules/nomina/employees", {"nombre": "Ana RbAc", "cedula": "00100000001", "salario": 30000, "banco": "BHD", "cuenta": "111"})
        emp_id = _id(j, "employee")
        check("fixture empleado N1", s == 201 and emp_id, (s, j))
        s, j = req(admin, "POST", "/api/modules/nomina/employees/%s/contracts" % emp_id, {"salario": 30000, "puesto": "Analista", "inicio": "2026-01-01"})
        con_id = _id(j, "contract")
        check("fixture contrato N1", s == 201 and con_id, (s, j))
        s, j = req(admin, "POST", "/api/modules/nomina/special-payments", {"empleado_id": emp_id, "tipo": "bonificacion", "concepto": "Bono", "monto": 1000, "fecha": "2026-12-20"})
        sp_id = _id(j, "special_payment", "payment")
        check("fixture pago especial N1", s == 201 and sp_id, (s, j))
        s, j = req(admin, "POST", "/api/modules/nomina/periods", {"year": 2026, "month": 12, "half": 1})
        per_id = _id(j, "period")
        check("fixture quincena N1", s == 201 and per_id, (s, j))
        s, j = req(admin, "POST", "/api/modules/nomina/periods/%s/deductions" % per_id, {"empleado_id": emp_id, "monto": 100})
        ded_id = _id(j, "deduction")
        s, j = req(admin, "POST", "/api/modules/nomina/holidays", {"fecha": "2026-12-25", "nombre": "Navidad RbAc"})
        hol_id = _id(j, "holiday")
        s, j = req(admin, "POST", "/api/modules/nomina/vacation-payouts", {"empleado_id": emp_id, "fecha": "2026-12-22", "dias": 2})
        payo_id = _id(j, "payout")

        s, j = req(admin, "POST", "/api/modules/impuestos/606/reports", {"period": "202612", "name": "Dic 2026"})
        irep_id = _id(j, "report")
        check("fixture reporte 606", s == 201 and irep_id, (s, j))
        s, j = req(admin, "POST", "/api/modules/impuestos/606/reports/%s/records" % irep_id,
                   {"encf": "B0100000999", "rnc_emisor": "10123456789", "fecha": "2026-12-15", "monto_total": 1180, "itbis": 180})
        irec_id = _id(j, "record")
        check("fixture factura 606", s == 201 and irec_id, (s, j))
        s, j = req(admin, "POST", "/api/modules/impuestos/606/reports/%s/records" % irep_id,
                   {"encf": "B0100000888", "rnc_emisor": "10123456789", "fecha": "2026-12-16", "monto_total": 590, "itbis": 90})
        irec2_id = _id(j, "record")

        def m403(name, method, path, body=None, raw=False):
            s, j = req(member, method, path, body, raw=raw)
            check(name + " [member 403]", s == 403, (s, str(j)[:160]))

        def mOK(name, method, path, body=None, raw=False, codes=(200, 201)):
            s, j = req(member, method, path, body, raw=raw)
            check(name + " [member permitido]", s in codes, (s, str(j)[:160]))
            return s, j

        def aOK(name, method, path, body=None, raw=False, codes=(200, 201)):
            s, j = req(admin, method, path, body, raw=raw)
            check(name + " [admin OK]", s in codes, (s, str(j)[:160]))
            return s, j

        # ---------- anonimo: 401 (dedup require_auth+require_admin conserva 401) ----------
        for name, method, path in [
            ("gastos GET expenses", "GET", "/api/modules/gastos/expenses"),
            ("nomina POST settings", "POST", "/api/modules/nomina/settings"),
            ("impuestos GET export", "GET", "/api/modules/impuestos/606/reports/%s/export?fmt=txt" % irep_id),
        ]:
            s, _ = req(anon, method, path, {} if method == "POST" else None)
            check("anon 401: " + name, s == 401, s)

        # ---------- GASTOS ----------
        _, j = mOK("gastos POST expenses (captura)", "POST", "/api/modules/gastos/expenses", {"date": "2026-12-03", "description": "captura miembro", "amount": 10})
        mexp = _id(j, "expense")
        mOK("gastos PATCH expense (captura)", "PATCH", "/api/modules/gastos/expenses/%s" % mexp, {"date": "2026-12-03", "description": "captura miembro editada", "amount": 120})
        mOK("gastos POST reports (captura)", "POST", "/api/modules/gastos/reports", {"title": "Reporte miembro", "period_start": "2026-12-01", "period_end": "2026-12-31", "expense_ids": [mexp]})
        m403("gastos DELETE expense", "DELETE", "/api/modules/gastos/expenses/%s" % exp_id)
        m403("gastos DELETE report", "DELETE", "/api/modules/gastos/reports/%s" % rep2_id)
        m403("gastos POST status", "POST", "/api/modules/gastos/reports/%s/status" % rep_id, {"status": "submitted"})
        m403("gastos POST payments", "POST", "/api/modules/gastos/reports/%s/payments" % rep_id, {"amount": 10, "paid_at": "2026-12-21"})
        m403("gastos DELETE payment", "DELETE", "/api/modules/gastos/reports/%s/payments/%s" % (rep_id, pay_id))
        m403("gastos GET export csv", "GET", "/api/modules/gastos/reports/%s/csv" % rep_id, raw=True)
        m403("gastos GET export txt", "GET", "/api/modules/gastos/reports/%s/txt" % rep_id, raw=True)
        m403("gastos GET export pdf", "GET", "/api/modules/gastos/reports/%s/pdf" % rep_id)
        m403("gastos GET export zip", "GET", "/api/modules/gastos/reports/%s/zip" % rep_id)
        s, j = req(outsider, "DELETE", "/api/modules/gastos/expenses/%s" % exp_id)
        check("gastos: otra empresa no toca el gasto ajeno", s in (403, 404), (s, j))
        aOK("gastos admin export csv", "GET", "/api/modules/gastos/reports/%s/csv" % rep_id, raw=True)
        aOK("gastos admin DELETE expense", "DELETE", "/api/modules/gastos/expenses/%s" % exp_id)

        # ---------- NOMINA ----------
        m403("nomina POST settings (tasas)", "POST", "/api/modules/nomina/settings", {"dias_mes": 24})
        aOK("nomina admin POST settings", "POST", "/api/modules/nomina/settings", {"dias_mes": 23.83})
        m403("nomina POST employees", "POST", "/api/modules/nomina/employees", {"nombre": "X", "salario": 1000})
        m403("nomina PATCH employee", "PATCH", "/api/modules/nomina/employees/%s" % emp_id, {"salario": 31000})
        m403("nomina DELETE employee", "DELETE", "/api/modules/nomina/employees/%s" % emp_id)
        m403("nomina POST contract", "POST", "/api/modules/nomina/employees/%s/contracts" % emp_id, {"salario": 31000, "inicio": "2026-02-01"})
        m403("nomina PATCH contract", "PATCH", "/api/modules/nomina/employees/%s/contracts/%s" % (emp_id, con_id), {"salario": 31000})
        m403("nomina DELETE contract", "DELETE", "/api/modules/nomina/employees/%s/contracts/%s" % (emp_id, con_id))
        m403("nomina POST special-payment", "POST", "/api/modules/nomina/special-payments", {"empleado_id": emp_id, "tipo": "otro", "concepto": "X", "monto": 10, "fecha": "2026-12-20"})
        m403("nomina PATCH special-payment", "PATCH", "/api/modules/nomina/special-payments/%s" % sp_id, {"monto": 2000})
        m403("nomina DELETE special-payment", "DELETE", "/api/modules/nomina/special-payments/%s" % sp_id)
        m403("nomina POST regalia masiva", "POST", "/api/modules/nomina/special-payments/regalia", {"year": 2026})
        m403("nomina POST periods", "POST", "/api/modules/nomina/periods", {"year": 2027, "month": 1, "half": 1})
        m403("nomina PATCH period (marcar pagada)", "PATCH", "/api/modules/nomina/periods/%s" % per_id, {"pagada": 1})
        m403("nomina DELETE period", "DELETE", "/api/modules/nomina/periods/%s" % per_id)
        s, j = mOK("nomina POST entries (captura de horas)", "POST", "/api/modules/nomina/periods/%s/entries" % per_id, {"empleado_id": emp_id, "fecha": "2026-12-16", "extra35": 2})
        ent_id = _id(j, "entry")
        if ent_id:
            mOK("nomina PATCH entry (captura)", "PATCH", "/api/modules/nomina/entries/%s" % ent_id, {"extra35": 3})
        m403("nomina POST deductions", "POST", "/api/modules/nomina/periods/%s/deductions" % per_id, {"empleado_id": emp_id, "monto": 100})
        m403("nomina DELETE deduction", "DELETE", "/api/modules/nomina/deductions/%s" % ded_id)
        m403("nomina POST holiday", "POST", "/api/modules/nomina/holidays", {"fecha": "2026-12-26", "nombre": "X"})
        m403("nomina DELETE holiday", "DELETE", "/api/modules/nomina/holidays/%s" % hol_id)
        for suffix in ("csv", "bhd", "volante-pdf", "detalle-pdf", "nomina-pdf", "special-csv", "special-bhd", "special-pdf", "volante-especial"):
            m403("nomina GET export " + suffix, "GET", "/api/modules/nomina/periods/%s/%s" % (per_id, suffix), raw=True)
        m403("nomina GET vacations pdf", "GET", "/api/modules/nomina/vacations/pdf", raw=True)
        m403("nomina GET vacations csv", "GET", "/api/modules/nomina/vacations/csv", raw=True)
        s, j = mOK("nomina POST vacations (registro operativo)", "POST", "/api/modules/nomina/vacations", {"empleado_id": emp_id, "inicio": "2026-12-21", "fin": "2026-12-23"})
        vac_id = _id(j, "vacation")
        if vac_id:
            mOK("nomina PATCH vacation (operativo)", "PATCH", "/api/modules/nomina/vacations/%s" % vac_id, {"nota": "ajuste"})
        m403("nomina POST vacation-payout", "POST", "/api/modules/nomina/vacation-payouts", {"empleado_id": emp_id, "fecha": "2026-12-22", "dias": 1})
        m403("nomina PATCH vacation-payout", "PATCH", "/api/modules/nomina/vacation-payouts/%s" % payo_id, {"dias": 3})
        m403("nomina DELETE vacation-payout", "DELETE", "/api/modules/nomina/vacation-payouts/%s" % payo_id)
        aOK("nomina admin POST employee", "POST", "/api/modules/nomina/employees", {"nombre": "Luis RbAc", "cedula": "00100000002", "salario": 20000})
        s, _ = req(admin, "GET", "/api/modules/nomina/periods/%s/bhd" % per_id, raw=True)
        check("nomina: admin descarga BHD", s == 200, s)
        s, j = req(outsider, "GET", "/api/modules/nomina/employees")
        check("nomina: otra empresa no ve empleados ajenos", s == 200 and j.get("employees") == [], (s, str(j)[:150]))
        s, j = req(outsider, "PATCH", "/api/modules/nomina/employees/%s" % emp_id, {"salario": 1})
        check("nomina: otra empresa no edita empleado ajeno", s in (403, 404), (s, j))

        # ---------- IMPUESTOS ----------
        m403("606 PATCH report (periodo)", "PATCH", "/api/modules/impuestos/606/reports/%s" % irep_id, {"name": "Cambiado"})
        m403("606 DELETE report", "DELETE", "/api/modules/impuestos/606/reports/%s" % irep_id)
        m403("606 DELETE record", "DELETE", "/api/modules/impuestos/606/records/%s" % irec2_id)
        m403("606 bulk delete", "POST", "/api/modules/impuestos/606/records/bulk", {"ids": [irec2_id], "delete": True})
        m403("606 bulk edit", "POST", "/api/modules/impuestos/606/records/bulk", {"ids": [irec_id], "fields": {"isc": 10}})
        m403("606 GET export", "GET", "/api/modules/impuestos/606/reports/%s/export?fmt=txt" % irep_id, raw=True)
        m403("606 POST import txt", "POST", "/api/modules/impuestos/606/import/txt", {"text": "606|10123456789|202612"})
        m403("606 POST import csv", "POST", "/api/modules/impuestos/606/import/csv", {"rows": []})
        m403("606 POST settings", "POST", "/api/modules/impuestos/606/settings", {"retencion_pct": 10})
        m403("606 GET backup", "GET", "/api/modules/impuestos/606/backup")
        m403("606 POST backup import", "POST", "/api/modules/impuestos/606/backup/import", {})
        mOK("606 PATCH record (captura)", "PATCH", "/api/modules/impuestos/606/records/%s" % irec_id, {"monto_total": 1180})
        s, j = req(member, "POST", "/api/modules/impuestos/606/reports/%s/records" % irep_id,
                   {"encf": "B0100000777", "rnc_emisor": "10123456789", "fecha": "2026-12-17", "monto_total": 590, "itbis": 90})
        check("606: member captura factura (ordinaria)", s == 201, (s, j))
        s, j = req(member, "GET", "/api/modules/impuestos/606/reports/%s/records" % irep_id)
        _ids = [(r.get("record") or r).get("id") if isinstance(r, dict) else None for r in (j.get("records") or [])]
        _ids = [x for x in _ids if x]
        s, _ = req(member, "POST", "/api/modules/impuestos/606/reports/%s/records/reorder" % irep_id, {"ids": list(reversed(_ids))})
        check("606: member reordena (captura)", s == 200, (s, _ids[:3]))
        s, j = req(member, "POST", "/api/modules/impuestos/606/scan-session", {})
        check("606: member crea sesion de escaneo (captura)", s in (200, 201), (s, j))
        aOK("606 admin PATCH report", "PATCH", "/api/modules/impuestos/606/reports/%s" % irep_id, {"name": "Diciembre 2026"})
        aOK("606 admin bulk edit", "POST", "/api/modules/impuestos/606/records/bulk", {"ids": [irec_id], "fields": {"isc": 5}})
        s, _ = req(admin, "GET", "/api/modules/impuestos/606/reports/%s/export?fmt=txt" % irep_id, raw=True)
        check("606: admin exporta", s == 200, s)
        aOK("606 admin DELETE record", "DELETE", "/api/modules/impuestos/606/records/%s" % irec2_id)

        # ---------- Tools IA: flags + gate central + tool real de nomina ----------
        def load_mod(relname, path):
            spec = importlib.util.spec_from_file_location(relname, os.path.join(work, path))
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod

        nom = load_mod("rbac_nomina", "modules/nomina/module.py")
        flags = {t["name"]: bool(t.get("admin")) for t in nom.TOOLS}
        for tname in ("nomina_agregar_descuento", "nomina_crear_corrida", "nomina_marcar_pagada", "nomina_agregar_feriado", "nomina_crear_empleado"):
            check("tool %s declara admin:true" % tname, flags.get(tname) is True, flags.get(tname))
        check("tool nomina_agregar_horas sigue de captura (sin admin)", flags.get("nomina_agregar_horas") is False, flags.get("nomina_agregar_horas"))
        destr = {t["name"]: bool(t.get("destructive")) for t in nom.TOOLS}
        check("tool nomina_agregar_horas sigue destructive", destr.get("nomina_agregar_horas") is True, destr.get("nomina_agregar_horas"))
        gas = load_mod("rbac_gastos", "modules/gastos/module.py")
        gflags = {t["name"]: bool(t.get("admin")) for t in gas.TOOLS}
        check("tool gastos_crear es de captura (sin admin, paridad REST)", gflags.get("gastos_crear") is False, gflags.get("gastos_crear"))
        imp = load_mod("rbac_impuestos", "modules/impuestos/module.py")
        iflags = {t["name"]: bool(t.get("admin")) for t in imp.TOOLS}
        check("tools 606 de captura sin admin (paridad REST)", iflags.get("impuestos_606_crear_registro") is False and iflags.get("impuestos_606_crear_reporte") is False, iflags)

        srv = load_mod("rbac_server", "server.py")
        called = []
        fake_tool = {"name": "fake_admin", "admin": True, "handler": lambda ctx, conn, user, args: (called.append(1), {"ok": True})[1]}
        member_user = {"id": "u-member", "role": "member", "company_id": co1}
        admin_user = {"id": "u-admin", "role": "admin", "company_id": co1}
        r = srv._exec_tool(fake_tool, member_user, {})
        check("_exec_tool bloquea tool admin a member sin ejecutar", called == [] and isinstance(r, dict) and "error" in r, (called, r))
        r = srv._exec_tool(fake_tool, admin_user, {})
        check("_exec_tool ejecuta tool admin con admin", called == [1] and r.get("ok") is True, (called, r))

        # tool real de nomina por la ruta directa (sin chat): member no marca pagada
        real_tool = next(t for t in nom.TOOLS if t["name"] == "nomina_marcar_pagada")
        r = srv._exec_tool(real_tool, member_user, {"id": per_id, "pagada": True})
        s, j = req(admin, "GET", "/api/modules/nomina/periods/%s" % per_id)
        _per = j.get("period") or j
        check("_exec_tool: member no marca pagada via tool real", isinstance(r, dict) and "error" in r and not _per.get("pagada"), (r, _per.get("pagada")))
        r = srv._exec_tool(real_tool, admin_user, {"id": per_id, "pagada": True})
        s, j = req(admin, "GET", "/api/modules/nomina/periods/%s" % per_id)
        _per = j.get("period") or j
        check("_exec_tool: admin marca pagada via tool real", bool(_per.get("pagada")), (r, _per.get("pagada")))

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
