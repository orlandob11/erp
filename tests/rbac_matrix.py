#!/usr/bin/env python3
"""Matriz RBAC de la Etapa 1 (PR A): verificaciones de permisos por endpoint
y herramientas IA sobre una copia temporal del arbol.

- Sin sesion -> 401 en endpoints protegidos.
- Usuario member: las operaciones sensibles de Gastos/Nomina/Impuestos -> 403;
  la captura ordinaria (crear gastos/registros, horas de nomina) sigue pasando.
- Usuario admin de la empresa: las operaciones protegidas funcionan.
- Usuario de otra empresa: nunca accede a datos del tenant ajeno (403/404).
- Tools IA: las administrativas (nomina) declaran admin:true y el nucleo las
  bloquea en _exec_tool aunque se invoquen por fuera del chat.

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

        # ---- fixtures como admin ----
        s, j = req(admin, "POST", "/api/modules/gastos/expenses", {"date": "2026-12-02", "description": "RbAc gasto", "amount": 100})
        exp_id = j["expense"]["id"]
        check("fixture gasto", s == 201, (s, j))
        s, j = req(admin, "POST", "/api/modules/gastos/reports", {"title": "RbAc reporte", "period_start": "2026-12-01", "period_end": "2026-12-31", "expense_ids": [exp_id]})
        rep_id = j["report"]["id"]
        s, j = req(admin, "POST", "/api/modules/nomina/employees", {"nombre": "Ana RbAc", "cedula": "00100000001", "salario": 30000, "banco": "BHD", "cuenta": "111"})
        emp_id = j["employee"]["id"]
        check("fixture empleado", s == 201, (s, j))
        s, j = req(admin, "POST", "/api/modules/nomina/periods", {"year": 2026, "month": 12, "half": 1})
        per_id = j["period"]["id"]
        check("fixture quincena", s == 201, (s, j))
        s, j = req(admin, "POST", "/api/modules/impuestos/606/reports", {"period": "202612", "name": "Dic 2026"})
        irep_id = (j.get("report") or j)["id"]
        check("fixture reporte 606", s == 201, (s, j))
        s, j = req(admin, "POST", "/api/modules/impuestos/606/reports/%s/records" % irep_id,
                   {"encf": "B0100000999", "rnc_emisor": "10123456789", "fecha": "2026-12-15", "monto_total": 1180, "itbis": 180})
        irec_id = (j.get("record") or j)["id"]
        check("fixture factura 606", s == 201, (s, j))

        # ---- Gastos ----
        s, _ = req(anon, "GET", "/api/modules/gastos/expenses")
        check("gastos: anonimo 401", s == 401, s)
        s, j = req(member, "POST", "/api/modules/gastos/expenses", {"date": "2026-12-03", "description": "captura miembro", "amount": 10})
        check("gastos: member crea gasto (captura ordinaria)", s == 201, (s, j))
        s, j = req(member, "DELETE", "/api/modules/gastos/expenses/%s" % exp_id)
        check("gastos: member no borra gasto (403)", s == 403, (s, j))
        s, j = req(member, "POST", "/api/modules/gastos/reports/%s/status" % rep_id, {"status": "submitted"})
        check("gastos: member no envia reporte (403)", s == 403, (s, j))
        s, j = req(member, "POST", "/api/modules/gastos/reports/%s/payments" % rep_id, {"amount": 50, "paid_at": "2026-12-20"})
        check("gastos: member no registra pago (403)", s == 403, (s, j))
        s, j = req(member, "GET", "/api/modules/gastos/reports/%s/csv" % rep_id)
        check("gastos: member no exporta (403)", s == 403, (s, j))
        s, j = req(admin, "POST", "/api/modules/gastos/reports/%s/payments" % rep_id, {"amount": 50, "paid_at": "2026-12-20"})
        check("gastos: admin registra pago", s == 201, (s, j))
        s2, j2 = req(admin, "GET", "/api/modules/gastos/reports/%s" % rep_id)
        _pays = ((j2.get("report") or j2).get("payments") or []) if isinstance(j2, dict) else []
        pay_id = _pays[-1]["id"] if _pays else "p_nope"
        s, j = req(member, "DELETE", "/api/modules/gastos/reports/%s/payments/%s" % (rep_id, pay_id))
        check("gastos: member no borra pago (403)", s == 403, (s, j))
        s, j = req(outsider, "DELETE", "/api/modules/gastos/expenses/%s" % exp_id)
        check("gastos: otra empresa no toca el gasto ajeno", s in (403, 404), (s, j))
        s, _ = req(admin, "GET", "/api/modules/gastos/reports/%s/csv" % rep_id, raw=True)
        check("gastos: admin exporta", s == 200, s)
        s, j = req(admin, "DELETE", "/api/modules/gastos/expenses/%s" % exp_id)
        check("gastos: admin borra gasto", s == 200, (s, j))

        # ---- Nomina ----
        s, j = req(member, "POST", "/api/modules/nomina/settings", {"dias_mes": 24})
        check("nomina: member no cambia tasas (403)", s == 403, (s, j))
        s, j = req(admin, "POST", "/api/modules/nomina/settings", {"dias_mes": 24})
        check("nomina: admin cambia tasas", s == 200, (s, j))
        s, j = req(member, "POST", "/api/modules/nomina/employees", {"nombre": "X", "salario": 1000})
        check("nomina: member no crea empleados (403)", s == 403, (s, j))
        s, j = req(member, "POST", "/api/modules/nomina/periods/%s/entries" % per_id, {"empleado_id": emp_id, "fecha": "2026-12-16", "extra35": 2})
        check("nomina: member carga horas (operacion ordinaria)", s in (200, 201), (s, j))
        s, j = req(member, "POST", "/api/modules/nomina/periods/%s/deductions" % per_id, {"empleado_id": emp_id, "monto": 100})
        check("nomina: member no registra descuentos (403)", s == 403, (s, j))
        s, j = req(member, "POST", "/api/modules/nomina/vacation-payouts", {"empleado_id": emp_id, "fecha": "2026-12-20", "dias": 5})
        check("nomina: member no crea payout vacacional (403)", s == 403, (s, j))
        s, j = req(member, "GET", "/api/modules/nomina/periods/%s/bhd" % per_id)
        check("nomina: member no descarga archivo BHD (403)", s == 403, (s, j))
        s, j = req(member, "PATCH", "/api/modules/nomina/periods/%s" % per_id, {"pagada": 1})
        check("nomina: member no marca pagada (403)", s == 403, (s, j))
        s, _ = req(admin, "GET", "/api/modules/nomina/periods/%s/bhd" % per_id, raw=True)
        check("nomina: admin descarga BHD", s == 200, s)
        s, j = req(outsider, "GET", "/api/modules/nomina/employees")
        check("nomina: otra empresa no ve empleados ajenos", s == 200 and j.get("employees") == [], (s, str(j)[:150]))

        # ---- Impuestos ----
        s, j = req(member, "PATCH", "/api/modules/impuestos/606/reports/%s" % irep_id, {"name": "Cambiado"})
        check("606: member no renombra reporte (403)", s == 403, (s, j))
        s, j = req(member, "POST", "/api/modules/impuestos/606/records/bulk", {"ids": [irec_id], "fields": {"isc": 10}})
        check("606: member no edita en masa (403)", s == 403, (s, j))
        s, j = req(member, "GET", "/api/modules/impuestos/606/reports/%s/export?fmt=txt" % irep_id)
        check("606: member no exporta (403)", s == 403, (s, j))
        s, j = req(member, "POST", "/api/modules/impuestos/606/import/txt", {"text": "606|10123456789|202612"})
        check("606: member no importa TXT (403)", s == 403, (s, j))
        s, j = req(member, "POST", "/api/modules/impuestos/606/reports/%s/records" % irep_id,
                   {"encf": "B0100000888", "rnc_emisor": "10123456789", "fecha": "2026-12-16", "monto_total": 590, "itbis": 90})
        check("606: member captura factura (ordinaria)", s == 201, (s, j))
        s, j = req(admin, "PATCH", "/api/modules/impuestos/606/reports/%s" % irep_id, {"name": "Diciembre 2026"})
        check("606: admin renombra reporte", s == 200, (s, j))

        # ---- Tools IA: flags declarados + gate central de _exec_tool ----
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
        gas = load_mod("rbac_gastos", "modules/gastos/module.py")
        gflags = {t["name"]: bool(t.get("admin")) for t in gas.TOOLS}
        check("tool gastos_crear es de captura (sin admin, paridad REST)", gflags.get("gastos_crear") is False, gflags.get("gastos_crear"))

        srv = load_mod("rbac_server", "server.py")
        called = []
        fake_tool = {"name": "fake_admin", "admin": True, "handler": lambda ctx, conn, user, args: (called.append(1), {"ok": True})[1]}
        member_user = {"id": "u-member", "role": "member", "company_id": co1}
        admin_user = {"id": "u-admin", "role": "admin", "company_id": co1}
        r = srv._exec_tool(fake_tool, member_user, {})
        check("_exec_tool bloquea tool admin a member sin ejecutar", called == [] and isinstance(r, dict) and "error" in r, (called, r))
        r = srv._exec_tool(fake_tool, admin_user, {})
        check("_exec_tool ejecuta tool admin con admin", called == [1] and r.get("ok") is True, (called, r))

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
