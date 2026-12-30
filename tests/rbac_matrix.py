#!/usr/bin/env python3
"""Matriz RBAC de la Etapa 1 (PR A): cobertura EXHAUSTIVA de rutas y tools IA.

Que prueba, de forma automatica y sin muestras manuales:

1. INVENTARIO DE RUTAS (53 member + 50 admin + 0 super = 103 declaradas en
   modules/gastos|nomina|impuestos): ROUTE_CLASSIFICATION debe contener
   EXACTAMENTE las rutas de ROUTES de cada modulo — una ruta nueva sin
   clasificar (o una clasificacion huerfana) hace fallar el test — y la
   guardia real del handler (require_auth/require_admin/require_super,
   siguiendo delegaciones como post_record_top -> post_record) debe coincidir
   con la clasificacion declarada.
2. RUTAS ADMIN (50): anonimo -> 401, member -> 403 y admin -> permitido,
   verificado por HTTP en las tres direcciones (positivos admin sobre
   fixtures desechables para no romper los compartidos).
3. RUTAS MEMBER (53): verificadas por HTTP como permitidas a member (sin
   401/403). Los SSE (scan/share events) se prueban por cabeceras (la
   respuesta es un stream); dgii-lookup sin URL no toca la red.
4. TOOLS IA (22: gastos 3, nomina 14, impuestos 5): TOOL_CLASSIFICATION
   exhaustiva — toda tool real existe en la tabla y viceversa; las 5
   administrativas de nomina declaran admin:true y _exec_tool las bloquea
   para member ANTES de ejecutar el handler (mensaje del gate central);
   las de captura se ejecutan como member para probar la paridad REST.
5. Aislamiento entre empresas: un usuario de otra empresa no ve ni toca
   datos del tenant ajeno.

Lecturas permitidas hoy a member (sin cambio en este PR, ver auditoria A1 y
M6): todo el tenant en modo lectura — empleados (incl. salario y cuenta
bancaria), contratos, corridas y sus totales, gastos/fotos/reportes,
registros 606 y settings de lectura de nomina/impuestos. Restriccion de
lectura por rol: PENDIENTE de decision (se revisa con M6 en el PR C); no se
relaja ni se endurece aqui por conveniencia.

Uso:  python3 tests/rbac_matrix.py
Sale con codigo 0 si todo pasa.
"""
import http.client
import importlib.util
import inspect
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


def probe_headers(jar, path, timeout=4):
    """GET sin leer el cuerpo: para SSE la respuesta es un stream infinito;
    las cabeceras (200) prueban que la ruta admitio a member."""
    conn = http.client.HTTPConnection("127.0.0.1", PORT, timeout=timeout)
    headers = {}
    if jar:
        headers["Cookie"] = "; ".join("%s=%s" % (k, v) for k, v in jar.items())
    try:
        conn.request("GET", "/erp" + path, headers=headers)
        resp = conn.getresponse()
        status = resp.status
        resp.close()
        return status
    except Exception as e:
        return "probe-error:%s" % e
    finally:
        conn.close()


def _id(j, *keys):
    if isinstance(j, dict):
        for k in keys:
            if isinstance(j.get(k), dict) and j[k].get("id"):
                return j[k]["id"]
        if j.get("id"):
            return j["id"]
    return None


def guard_cls(mod, fn, depth=0):
    """Clase de guardia real de un handler, siguiendo una delegacion simple."""
    try:
        src = inspect.getsource(fn)
    except Exception:
        return "???"
    if "require_admin()" in src:
        return "admin"
    if "require_super()" in src:
        return "super"
    if "require_auth()" in src:
        return "member"
    if depth < 3:
        for name in dir(mod):
            obj = getattr(mod, name)
            if (callable(obj) and getattr(obj, "__module__", None) == mod.__name__
                    and name != fn.__name__ and (name + "(h, m, q)" in src or name + "(h,m,q)" in src)):
                return guard_cls(mod, obj, depth + 1)
    return "???"


# ---------------------------------------------------------------------------
# Inventario exhaustivo de rutas (debe coincidir EXACTAMENTE con ROUTES).
# Una ruta nueva sin fila aqui hace fallar la suite a proposito.
# ---------------------------------------------------------------------------
ROUTE_CLASSIFICATION = {
    "gastos": {
        ('GET', '^/api/modules/gastos/summary$'): 'member',
        ('GET', '^/api/modules/gastos/vendors$'): 'member',
        ('GET', '^/api/modules/gastos/photos/([A-Za-z0-9.]+)$'): 'member',
        ('GET', '^/api/modules/gastos/expenses$'): 'member',
        ('POST', '^/api/modules/gastos/expenses$'): 'member',
        ('PATCH', '^/api/modules/gastos/expenses/([A-Za-z0-9_]+)$'): 'member',
        ('DELETE', '^/api/modules/gastos/expenses/([A-Za-z0-9_]+)$'): 'admin',
        ('GET', '^/api/modules/gastos/reports$'): 'member',
        ('POST', '^/api/modules/gastos/reports$'): 'member',
        ('GET', '^/api/modules/gastos/reports/([A-Za-z0-9_]+)$'): 'member',
        ('PATCH', '^/api/modules/gastos/reports/([A-Za-z0-9_]+)$'): 'member',
        ('DELETE', '^/api/modules/gastos/reports/([A-Za-z0-9_]+)$'): 'admin',
        ('GET', '^/api/modules/gastos/reports/([A-Za-z0-9_]+)/(csv|txt)$'): 'admin',
        ('GET', '^/api/modules/gastos/reports/([A-Za-z0-9_]+)/pdf$'): 'admin',
        ('GET', '^/api/modules/gastos/reports/([A-Za-z0-9_]+)/zip$'): 'admin',
        ('POST', '^/api/modules/gastos/reports/([A-Za-z0-9_]+)/status$'): 'admin',
        ('POST', '^/api/modules/gastos/reports/([A-Za-z0-9_]+)/payments$'): 'admin',
        ('POST', '^/api/modules/gastos/reports/([A-Za-z0-9_]+)/add-expenses$'): 'member',
        ('POST', '^/api/modules/gastos/reports/([A-Za-z0-9_]+)/remove-expense$'): 'member',
        ('DELETE', '^/api/modules/gastos/reports/([A-Za-z0-9_]+)/payments/([A-Za-z0-9_]+)$'): 'admin',
    },
    "nomina": {
        ('GET', '^/api/modules/nomina/employees$'): 'member',
        ('POST', '^/api/modules/nomina/employees$'): 'admin',
        ('PATCH', '^/api/modules/nomina/employees/([A-Za-z0-9_]+)$'): 'admin',
        ('DELETE', '^/api/modules/nomina/employees/([A-Za-z0-9_]+)$'): 'admin',
        ('GET', '^/api/modules/nomina/employees/([A-Za-z0-9_]+)/contracts$'): 'member',
        ('POST', '^/api/modules/nomina/employees/([A-Za-z0-9_]+)/contracts$'): 'admin',
        ('PATCH', '^/api/modules/nomina/employees/([A-Za-z0-9_]+)/contracts/([A-Za-z0-9_]+)$'): 'admin',
        ('DELETE', '^/api/modules/nomina/employees/([A-Za-z0-9_]+)/contracts/([A-Za-z0-9_]+)$'): 'admin',
        ('GET', '^/api/modules/nomina/special-payments$'): 'member',
        ('GET', '^/api/modules/nomina/special-payments/preview$'): 'member',
        ('POST', '^/api/modules/nomina/special-payments$'): 'admin',
        ('POST', '^/api/modules/nomina/special-payments/regalia$'): 'admin',
        ('PATCH', '^/api/modules/nomina/special-payments/([A-Za-z0-9_]+)$'): 'admin',
        ('DELETE', '^/api/modules/nomina/special-payments/([A-Za-z0-9_]+)$'): 'admin',
        ('GET', '^/api/modules/nomina/periods$'): 'member',
        ('POST', '^/api/modules/nomina/periods$'): 'admin',
        ('GET', '^/api/modules/nomina/periods/([A-Za-z0-9_]+)$'): 'member',
        ('PATCH', '^/api/modules/nomina/periods/([A-Za-z0-9_]+)$'): 'admin',
        ('DELETE', '^/api/modules/nomina/periods/([A-Za-z0-9_]+)$'): 'admin',
        ('GET', '^/api/modules/nomina/periods/([A-Za-z0-9_]+)/csv$'): 'admin',
        ('GET', '^/api/modules/nomina/periods/([A-Za-z0-9_]+)/bhd$'): 'admin',
        ('GET', '^/api/modules/nomina/periods/([A-Za-z0-9_]+)/volante-pdf$'): 'admin',
        ('GET', '^/api/modules/nomina/periods/([A-Za-z0-9_]+)/detalle-pdf$'): 'admin',
        ('GET', '^/api/modules/nomina/periods/([A-Za-z0-9_]+)/nomina-pdf$'): 'admin',
        ('GET', '^/api/modules/nomina/periods/([A-Za-z0-9_]+)/special-csv$'): 'admin',
        ('GET', '^/api/modules/nomina/periods/([A-Za-z0-9_]+)/special-bhd$'): 'admin',
        ('GET', '^/api/modules/nomina/periods/([A-Za-z0-9_]+)/special-pdf$'): 'admin',
        ('GET', '^/api/modules/nomina/periods/([A-Za-z0-9_]+)/volante-especial$'): 'admin',
        ('POST', '^/api/modules/nomina/periods/([A-Za-z0-9_]+)/entries$'): 'member',
        ('POST', '^/api/modules/nomina/periods/([A-Za-z0-9_]+)/deductions$'): 'admin',
        ('PATCH', '^/api/modules/nomina/entries/([A-Za-z0-9_]+)$'): 'member',
        ('DELETE', '^/api/modules/nomina/entries/([A-Za-z0-9_]+)$'): 'member',
        ('DELETE', '^/api/modules/nomina/deductions/([A-Za-z0-9_]+)$'): 'admin',
        ('GET', '^/api/modules/nomina/settings$'): 'member',
        ('POST', '^/api/modules/nomina/settings$'): 'admin',
        ('GET', '^/api/modules/nomina/holidays$'): 'member',
        ('POST', '^/api/modules/nomina/holidays$'): 'admin',
        ('DELETE', '^/api/modules/nomina/holidays/([A-Za-z0-9_]+)$'): 'admin',
        ('GET', '^/api/modules/nomina/vacations/balance$'): 'member',
        ('GET', '^/api/modules/nomina/vacations/pdf$'): 'admin',
        ('GET', '^/api/modules/nomina/vacations/csv$'): 'admin',
        ('GET', '^/api/modules/nomina/vacations/employees/([A-Za-z0-9_]+)$'): 'member',
        ('POST', '^/api/modules/nomina/vacations$'): 'member',
        ('PATCH', '^/api/modules/nomina/vacations/([A-Za-z0-9_]+)$'): 'member',
        ('DELETE', '^/api/modules/nomina/vacations/([A-Za-z0-9_]+)$'): 'member',
        ('POST', '^/api/modules/nomina/vacation-payouts$'): 'admin',
        ('PATCH', '^/api/modules/nomina/vacation-payouts/([A-Za-z0-9_]+)$'): 'admin',
        ('DELETE', '^/api/modules/nomina/vacation-payouts/([A-Za-z0-9_]+)$'): 'admin',
    },
    "impuestos": {
        ('GET', '^/api/modules/impuestos/606/meta$'): 'member',
        ('GET', '^/api/modules/impuestos/606/settings$'): 'member',
        ('POST', '^/api/modules/impuestos/606/settings$'): 'admin',
        ('GET', '^/api/modules/impuestos/606/reports$'): 'member',
        ('POST', '^/api/modules/impuestos/606/reports$'): 'member',
        ('GET', '^/api/modules/impuestos/606/reports/([A-Za-z0-9_\\-]+)$'): 'member',
        ('PATCH', '^/api/modules/impuestos/606/reports/([A-Za-z0-9_\\-]+)$'): 'admin',
        ('DELETE', '^/api/modules/impuestos/606/reports/([A-Za-z0-9_\\-]+)$'): 'admin',
        ('GET', '^/api/modules/impuestos/606/reports/([A-Za-z0-9_\\-]+)/records$'): 'member',
        ('POST', '^/api/modules/impuestos/606/reports/([A-Za-z0-9_\\-]+)/records$'): 'member',
        ('POST', '^/api/modules/impuestos/606/reports/([A-Za-z0-9_\\-]+)/records/reorder$'): 'member',
        ('GET', '^/api/modules/impuestos/606/reports/([A-Za-z0-9_\\-]+)/export$'): 'admin',
        ('GET', '^/api/modules/impuestos/606/records/([A-Za-z0-9_\\-]+)$'): 'member',
        ('PATCH', '^/api/modules/impuestos/606/records/([A-Za-z0-9_\\-]+)$'): 'member',
        ('DELETE', '^/api/modules/impuestos/606/records/([A-Za-z0-9_\\-]+)$'): 'admin',
        ('POST', '^/api/modules/impuestos/606/records/bulk$'): 'admin',
        ('POST', '^/api/modules/impuestos/606/records$'): 'member',
        ('GET', '^/api/modules/impuestos/606/search$'): 'member',
        ('POST', '^/api/modules/impuestos/606/import/txt$'): 'admin',
        ('POST', '^/api/modules/impuestos/606/import/csv$'): 'admin',
        ('POST', '^/api/modules/impuestos/606/dgii-lookup$'): 'member',
        ('POST', '^/api/modules/impuestos/606/scan-session$'): 'member',
        ('GET', '^/api/modules/impuestos/606/scan-session/([a-f0-9]+)/events$'): 'member',
        ('GET', '^/api/modules/impuestos/606/scan-session/([a-f0-9]+)/status$'): 'member',
        ('POST', '^/api/modules/impuestos/606/scan-session/([a-f0-9]+)/scan$'): 'member',
        ('DELETE', '^/api/modules/impuestos/606/scan-session/([a-f0-9]+)$'): 'member',
        ('POST', '^/api/modules/impuestos/606/share$'): 'member',
        ('POST', '^/api/modules/impuestos/606/share/([A-Za-z0-9]+)/join$'): 'member',
        ('GET', '^/api/modules/impuestos/606/share/([A-Za-z0-9]+)/events$'): 'member',
        ('POST', '^/api/modules/impuestos/606/share/([A-Za-z0-9]+)/op$'): 'member',
        ('POST', '^/api/modules/impuestos/606/share/([A-Za-z0-9]+)/kick$'): 'member',
        ('POST', '^/api/modules/impuestos/606/share/([A-Za-z0-9]+)/leave$'): 'member',
        ('POST', '^/api/modules/impuestos/606/share/([A-Za-z0-9]+)/close$'): 'member',
        ('GET', '^/api/modules/impuestos/606/backup$'): 'admin',
        ('POST', '^/api/modules/impuestos/606/backup/import$'): 'admin',
    },
}

# Tools IA: clase esperada por nombre. "admin" exige admin:true en el manifiesto.
TOOL_CLASSIFICATION = {
    "gastos": {
        "gastos_resumen": "member", "gastos_recientes": "member", "gastos_crear": "member",
    },
    "nomina": {
        "nomina_resumen": "member", "nomina_empleados": "member", "nomina_pagos_especiales": "member",
        "nomina_regalia": "member", "nomina_corridas": "member", "nomina_detalle_corrida": "member",
        "nomina_agregar_horas": "member", "nomina_agregar_descuento": "admin",
        "nomina_crear_corrida": "admin", "nomina_marcar_pagada": "admin",
        "nomina_feriados": "member", "nomina_agregar_feriado": "admin",
        "nomina_vacaciones": "member", "nomina_crear_empleado": "admin",
    },
    "impuestos": {
        "impuestos_606_crear_reporte": "member", "impuestos_606_resumen": "member",
        "impuestos_606_recientes": "member", "impuestos_606_buscar": "member",
        "impuestos_606_crear_registro": "member",
    },
}


def main():
    tmp = tempfile.mkdtemp(prefix="erp-rbac-")
    work = os.path.join(tmp, "erp")
    shutil.copytree(ROOT, work, ignore=shutil.ignore_patterns(
        ".git", "erp.db*", "uploads", "__pycache__", "*.pyc", "backups"))
    env = dict(os.environ, PORT=str(PORT), ERP_BACKUP_HMAC_KEY="test-hmac-secret-rbac")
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

        # ---------- carga de modulos desde la copia (fuente de ROUTES/TOOLS) ----------
        def load_mod(relname, path):
            spec = importlib.util.spec_from_file_location(relname, os.path.join(work, path))
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod

        mods = {
            "gastos": load_mod("rbac_gastos", "modules/gastos/module.py"),
            "nomina": load_mod("rbac_nomina", "modules/nomina/module.py"),
            "impuestos": load_mod("rbac_impuestos", "modules/impuestos/module.py"),
        }
        srv = load_mod("rbac_server", "server.py")

        # ---------- [A] inventario automatico de rutas ----------
        totals = {"member": 0, "admin": 0, "super": 0}
        for mname, mod in mods.items():
            declared = {(meth, pat): fn for meth, pat, fn in mod.ROUTES}
            classified = ROUTE_CLASSIFICATION[mname]
            missing = sorted(set(declared) - set(classified))
            extra = sorted(set(classified) - set(declared))
            check("inventario %s: sin rutas sin clasificar" % mname, not missing, missing)
            check("inventario %s: sin clasificaciones huerfanas" % mname, not extra, extra)
            for (meth, pat), fn in sorted(declared.items()):
                expected = classified.get((meth, pat))
                actual = guard_cls(mod, fn)
                totals[actual] = totals.get(actual, 0) + 1
                check("ruta %s %s %s = %s (guardia real)" % (mname, meth, fn.__name__, expected),
                      expected == actual, "declarada=%s real=%s" % (expected, actual))
        print("INVENTARIO RUTAS:", sum(totals.values()), totals)

        # ---------- [A2] inventario automatico de tools ----------
        for mname, mod in mods.items():
            declared = {t["name"]: t for t in mod.TOOLS}
            classified = TOOL_CLASSIFICATION[mname]
            missing = sorted(set(declared) - set(classified))
            extra = sorted(set(classified) - set(declared))
            check("tools %s: sin herramientas sin clasificar" % mname, not missing, missing)
            check("tools %s: sin clasificaciones huerfanas" % mname, not extra, extra)
            for tname, t in sorted(declared.items()):
                expected = classified.get(tname)
                actual = "admin" if t.get("admin") else "member"
                check("tool %s %s = %s" % (mname, tname, expected), expected == actual,
                      "declarada=%s real=%s" % (expected, actual))
        print("INVENTARIO TOOLS:", {m: len(mods[m].TOOLS) for m in mods})

        # ---------- usuarios ----------
        s, j = req(admin, "POST", "/api/setup", {"name": "Admin", "username": "admin@rbac.com", "password": "admin12345", "company": "Rbac SRL"})
        check("setup admin (super)", s == 201, (s, j))
        co1 = j["user"]["company_id"]
        s, j = req(admin, "POST", "/api/users", {"name": "Miembro", "username": "miembro@rbac.com", "password": "miembro123", "role": "member"})
        check("admin crea miembro en su empresa", s == 201, (s, j))
        s, j = req(member, "POST", "/api/login", {"username": "miembro@rbac.com", "password": "miembro123"})
        check("login miembro", s == 200, (s, j))
        member_id = (j.get("user") or {}).get("id", "") if isinstance(j, dict) else ""
        s, j = req(admin, "POST", "/api/companies", {"name": "Otra SRL"})
        co2 = j["company"]["id"]
        s, j = req(admin, "POST", "/api/users", {"name": "Externo", "username": "externo@rbac.com", "password": "externo123", "role": "member", "company_id": co2})
        check("super crea miembro en otra empresa", s == 201, (s, j))
        s, j = req(outsider, "POST", "/api/login", {"username": "externo@rbac.com", "password": "externo123"})
        check("login externo", s == 200, (s, j))

        # ---------- fixtures compartidos (como admin) ----------
        s, j = req(admin, "POST", "/api/modules/gastos/expenses", {"date": "2026-12-02", "description": "RbAc gasto", "amount": 100})
        exp_id = _id(j, "expense")
        check("fixture gasto G1", s == 201 and exp_id, (s, j))
        s, j = req(admin, "POST", "/api/modules/gastos/reports", {"title": "RbAc reporte", "period_start": "2026-12-01", "period_end": "2026-12-31", "expense_ids": [exp_id]})
        rep_id = _id(j, "report")
        check("fixture reporte G1", s == 201 and rep_id, (s, j))
        s, j = req(admin, "POST", "/api/modules/gastos/expenses", {"date": "2026-12-02", "description": "RbAc gasto 2", "amount": 10})
        _exp2 = _id(j, "expense")
        s, j = req(admin, "POST", "/api/modules/gastos/reports", {"title": "RbAc reporte 2", "period_start": "2026-12-01", "period_end": "2026-12-31", "expense_ids": [_exp2]})
        rep2_id = _id(j, "report")
        s, j = req(admin, "POST", "/api/modules/gastos/reports/%s/payments" % rep_id, {"amount": 50, "paid_at": "2026-12-20"})
        check("fixture pago G1", s == 201, (s, j))
        s2, j2 = req(admin, "GET", "/api/modules/gastos/reports/%s" % rep_id)
        _pays = ((j2.get("report") or j2).get("payments") or []) if isinstance(j2, dict) else []
        pay_id = _pays[-1]["id"] if _pays else "p_nope"

        s, j = req(admin, "POST", "/api/modules/nomina/employees", {"nombre": "Ana RbAc", "cedula": "00100000001", "salario": 30000, "banco": "BHD", "cuenta": "111", "fecha_ingreso": "2025-01-01"})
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
        check("fixture deduccion N1", s in (200, 201), (s, j))
        s, j = req(admin, "GET", "/api/modules/nomina/periods/%s" % per_id)
        _deds = j.get("deductions") or (j.get("period") or {}).get("deductions") or []
        ded_id = next((d["id"] for d in _deds if d.get("monto_cents") == 10000 or d.get("monto") == 100), None) or (_deds[-1]["id"] if _deds else None)
        s, j = req(admin, "POST", "/api/modules/nomina/holidays", {"fecha": "2026-12-25", "nombre": "Navidad RbAc"})
        check("fixture feriado N1", s in (200, 201), (s, j))
        s, j = req(admin, "GET", "/api/modules/nomina/holidays")
        hol_id = next((h["id"] for h in (j.get("holidays") or []) if h.get("nombre") == "Navidad RbAc"), None)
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
        s, j = req(admin, "POST", "/api/modules/impuestos/606/reports", {"period": "202611", "name": "Disp 606"})
        irep_disp = _id(j, "report")

        def mOK(name, method, path, body=None, raw=False, codes=(200, 201)):
            s, j = req(member, method, path, body, raw=raw)
            check(name + " [member permitido]", s in codes, (s, str(j)[:160]))
            return s, j

        def aOK(name, method, path, body=None, raw=False, codes=(200, 201)):
            s, j = req(admin, method, path, body, raw=raw)
            check(name + " [admin OK]", s in codes, (s, str(j)[:160]))
            return s, j

        # ---------- [C] rutas ADMIN: anonimo 401 + member 403 (50 rutas; export csv/txt = 2 subcasos) ----------
        SENSITIVE = [
            ("gastos DELETE expense", "DELETE", "/api/modules/gastos/expenses/%s" % exp_id, None, False),
            ("gastos DELETE report", "DELETE", "/api/modules/gastos/reports/%s" % rep2_id, None, False),
            ("gastos GET export csv", "GET", "/api/modules/gastos/reports/%s/csv" % rep_id, None, True),
            ("gastos GET export txt", "GET", "/api/modules/gastos/reports/%s/txt" % rep_id, None, True),
            ("gastos GET export pdf", "GET", "/api/modules/gastos/reports/%s/pdf" % rep_id, None, False),
            ("gastos GET export zip", "GET", "/api/modules/gastos/reports/%s/zip" % rep_id, None, False),
            ("gastos POST status", "POST", "/api/modules/gastos/reports/%s/status" % rep_id, {"status": "submitted"}, False),
            ("gastos POST payments", "POST", "/api/modules/gastos/reports/%s/payments" % rep_id, {"amount": 10, "paid_at": "2026-12-21"}, False),
            ("gastos DELETE payment", "DELETE", "/api/modules/gastos/reports/%s/payments/%s" % (rep_id, pay_id), None, False),
            ("nomina POST settings", "POST", "/api/modules/nomina/settings", {"dias_mes": 24}, False),
            ("nomina POST employees", "POST", "/api/modules/nomina/employees", {"nombre": "X", "salario": 1000}, False),
            ("nomina PATCH employee", "PATCH", "/api/modules/nomina/employees/%s" % emp_id, {"salario": 31000}, False),
            ("nomina DELETE employee", "DELETE", "/api/modules/nomina/employees/%s" % emp_id, None, False),
            ("nomina POST contract", "POST", "/api/modules/nomina/employees/%s/contracts" % emp_id, {"salario": 31000, "inicio": "2026-02-01"}, False),
            ("nomina PATCH contract", "PATCH", "/api/modules/nomina/employees/%s/contracts/%s" % (emp_id, con_id), {"salario": 31000}, False),
            ("nomina DELETE contract", "DELETE", "/api/modules/nomina/employees/%s/contracts/%s" % (emp_id, con_id), None, False),
            ("nomina POST special-payment", "POST", "/api/modules/nomina/special-payments", {"empleado_id": emp_id, "tipo": "otro", "concepto": "X", "monto": 10, "fecha": "2026-12-20"}, False),
            ("nomina PATCH special-payment", "PATCH", "/api/modules/nomina/special-payments/%s" % sp_id, {"monto": 2000}, False),
            ("nomina DELETE special-payment", "DELETE", "/api/modules/nomina/special-payments/%s" % sp_id, None, False),
            ("nomina POST regalia masiva", "POST", "/api/modules/nomina/special-payments/regalia", {"year": 2026}, False),
            ("nomina POST periods", "POST", "/api/modules/nomina/periods", {"year": 2027, "month": 1, "half": 1}, False),
            ("nomina PATCH period", "PATCH", "/api/modules/nomina/periods/%s" % per_id, {"pagada": 1}, False),
            ("nomina DELETE period", "DELETE", "/api/modules/nomina/periods/%s" % per_id, None, False),
            ("nomina POST deductions", "POST", "/api/modules/nomina/periods/%s/deductions" % per_id, {"empleado_id": emp_id, "monto": 100}, False),
            ("nomina DELETE deduction", "DELETE", "/api/modules/nomina/deductions/%s" % ded_id, None, False),
            ("nomina POST holiday", "POST", "/api/modules/nomina/holidays", {"fecha": "2026-12-26", "nombre": "X"}, False),
            ("nomina DELETE holiday", "DELETE", "/api/modules/nomina/holidays/%s" % hol_id, None, False),
            ("nomina POST vacation-payout", "POST", "/api/modules/nomina/vacation-payouts", {"empleado_id": emp_id, "fecha": "2026-12-22", "dias": 1}, False),
            ("nomina PATCH vacation-payout", "PATCH", "/api/modules/nomina/vacation-payouts/%s" % payo_id, {"dias": 3}, False),
            ("nomina DELETE vacation-payout", "DELETE", "/api/modules/nomina/vacation-payouts/%s" % payo_id, None, False),
            ("nomina GET vacations pdf", "GET", "/api/modules/nomina/vacations/pdf", None, True),
            ("nomina GET vacations csv", "GET", "/api/modules/nomina/vacations/csv", None, True),
            ("606 POST settings", "POST", "/api/modules/impuestos/606/settings", {"retencion_pct": 10}, False),
            ("606 PATCH report", "PATCH", "/api/modules/impuestos/606/reports/%s" % irep_id, {"name": "Cambiado"}, False),
            ("606 DELETE report", "DELETE", "/api/modules/impuestos/606/reports/%s" % irep_disp, None, False),
            ("606 GET export", "GET", "/api/modules/impuestos/606/reports/%s/export?fmt=txt" % irep_id, None, True),
            ("606 DELETE record", "DELETE", "/api/modules/impuestos/606/records/%s" % irec2_id, None, False),
            ("606 bulk delete", "POST", "/api/modules/impuestos/606/records/bulk", {"ids": [irec2_id], "delete": True}, False),
            ("606 bulk edit", "POST", "/api/modules/impuestos/606/records/bulk", {"ids": [irec_id], "fields": {"isc": 10}}, False),
            ("606 POST import txt", "POST", "/api/modules/impuestos/606/import/txt", {"text": "606|10123456789|202612"}, False),
            ("606 POST import csv", "POST", "/api/modules/impuestos/606/import/csv", {"report_id": irep_id, "rows": []}, False),
            ("606 GET backup", "GET", "/api/modules/impuestos/606/backup", None, False),
            ("606 POST backup import", "POST", "/api/modules/impuestos/606/backup/import", {}, False),
        ]
        for suffix in ("csv", "bhd", "volante-pdf", "detalle-pdf", "nomina-pdf", "special-csv", "special-bhd", "special-pdf", "volante-especial"):
            SENSITIVE.append(("nomina GET export " + suffix, "GET", "/api/modules/nomina/periods/%s/%s" % (per_id, suffix), None, True))

        for name, method, path, body, raw in SENSITIVE:
            s, _ = req(anon, method, path, body if body is not None else ({} if method != "GET" else None), raw=raw)
            check("[anon 401] " + name, s == 401, s)
            s, j = req(member, method, path, body, raw=raw)
            check("[member 403] " + name, s == 403, (s, str(j)[:140]))
        print("RUTAS ADMIN HTTP (anon+member):", len(SENSITIVE), "subcasos")

        # ---------- [D] rutas MEMBER: permitidas (lecturas + captura) ----------
        for name, path in [
            ("gastos GET summary", "/api/modules/gastos/summary"),
            ("gastos GET vendors", "/api/modules/gastos/vendors"),
            ("gastos GET expenses", "/api/modules/gastos/expenses"),
            ("gastos GET reports", "/api/modules/gastos/reports"),
            ("gastos GET report", "/api/modules/gastos/reports/%s" % rep_id),
            ("nomina GET employees", "/api/modules/nomina/employees"),
            ("nomina GET contracts", "/api/modules/nomina/employees/%s/contracts" % emp_id),
            ("nomina GET specials", "/api/modules/nomina/special-payments"),
            ("nomina GET periods", "/api/modules/nomina/periods"),
            ("nomina GET period", "/api/modules/nomina/periods/%s" % per_id),
            ("nomina GET settings", "/api/modules/nomina/settings"),
            ("nomina GET holidays", "/api/modules/nomina/holidays"),
            ("nomina GET vacation detail", "/api/modules/nomina/vacations/employees/%s" % emp_id),
            ("606 GET meta", "/api/modules/impuestos/606/meta"),
            ("606 GET settings", "/api/modules/impuestos/606/settings"),
            ("606 GET reports", "/api/modules/impuestos/606/reports"),
            ("606 GET report", "/api/modules/impuestos/606/reports/%s" % irep_id),
            ("606 GET records", "/api/modules/impuestos/606/reports/%s/records" % irep_id),
            ("606 GET one record", "/api/modules/impuestos/606/records/%s" % irec_id),
            ("606 GET search", "/api/modules/impuestos/606/search?q=RbAc"),
        ]:
            s, _ = req(member, "GET", path)
            check("[member lectura 200] " + name, s == 200, s)
        for name, path in [
            ("gastos GET photo inexistente (404, no 403)", "/api/modules/gastos/photos/nope_rbac.jpg"),
            ("nomina GET special preview (params, no 403)", "/api/modules/nomina/special-payments/preview"),
            ("nomina GET vacation balance (params, no 403)", "/api/modules/nomina/vacations/balance?empleado_id=%s" % emp_id),
        ]:
            s, _ = req(member, "GET", path)
            check("[member permitido] " + name, s not in (401, 403), s)

        # gastos: captura completa
        _, j = mOK("gastos POST expense", "POST", "/api/modules/gastos/expenses", {"date": "2026-12-03", "description": "captura miembro", "amount": 10})
        mexp = _id(j, "expense")
        mOK("gastos PATCH expense", "PATCH", "/api/modules/gastos/expenses/%s" % mexp, {"date": "2026-12-03", "description": "captura miembro editada", "amount": 120})
        _, j = mOK("gastos POST expense 2", "POST", "/api/modules/gastos/expenses", {"date": "2026-12-04", "description": "captura miembro 2", "amount": 20})
        mexp2 = _id(j, "expense")
        _, j = mOK("gastos POST reports", "POST", "/api/modules/gastos/reports", {"title": "Reporte miembro", "period_start": "2026-12-01", "period_end": "2026-12-31", "expense_ids": [mexp]})
        mrep = _id(j, "report")
        mOK("gastos PATCH report", "PATCH", "/api/modules/gastos/reports/%s" % mrep, {"title": "Reporte miembro editado"})
        mOK("gastos POST add-expenses", "POST", "/api/modules/gastos/reports/%s/add-expenses" % mrep, {"expense_ids": [mexp2]})
        mOK("gastos POST remove-expense", "POST", "/api/modules/gastos/reports/%s/remove-expense" % mrep, {"expense_id": mexp2})

        # nomina: horas y vacaciones (registro operativo)
        s, j = mOK("nomina POST entries", "POST", "/api/modules/nomina/periods/%s/entries" % per_id, {"empleado_id": emp_id, "fecha": "2026-12-16", "extra35": 2})
        ent_id = _id(j, "entry")
        if ent_id:
            mOK("nomina PATCH entry", "PATCH", "/api/modules/nomina/entries/%s" % ent_id, {"extra35": 3})
            mOK("nomina DELETE entry", "DELETE", "/api/modules/nomina/entries/%s" % ent_id)
        s, j = mOK("nomina POST vacations", "POST", "/api/modules/nomina/vacations", {"empleado_id": emp_id, "inicio": "2026-12-21", "fin": "2026-12-23"})
        vac_id = _id(j, "vacation")
        if vac_id:
            mOK("nomina PATCH vacation", "PATCH", "/api/modules/nomina/vacations/%s" % vac_id, {"nota": "ajuste"})
            mOK("nomina DELETE vacation", "DELETE", "/api/modules/nomina/vacations/%s" % vac_id)

        # impuestos: captura, reorder, scan/share, dgii sin URL
        s, j = req(member, "POST", "/api/modules/impuestos/606/reports", {"period": "202610", "name": "Reporte miembro"})
        check("606 POST report [member permitido]", s == 201, (s, j))
        mOK("606 PATCH record", "PATCH", "/api/modules/impuestos/606/records/%s" % irec_id, {"monto_total": 1180})
        s, j = req(member, "POST", "/api/modules/impuestos/606/reports/%s/records" % irep_id,
                   {"encf": "B0100000777", "rnc_emisor": "10123456789", "fecha": "2026-12-17", "monto_total": 590, "itbis": 90})
        check("606 POST record [member permitido]", s == 201, (s, j))
        s, j = req(member, "POST", "/api/modules/impuestos/606/records",
                   {"report_id": irep_id, "encf": "B0100000776", "rnc_emisor": "10123456789", "fecha": "2026-12-17", "monto_total": 590, "itbis": 90})
        check("606 POST record (top, delegada) [member permitido]", s == 201, (s, j))
        s, j = req(member, "GET", "/api/modules/impuestos/606/reports/%s/records" % irep_id)
        _ids = [(r.get("record") or r).get("id") if isinstance(r, dict) else None for r in (j.get("records") or [])]
        _ids = [x for x in _ids if x]
        s, _ = req(member, "POST", "/api/modules/impuestos/606/reports/%s/records/reorder" % irep_id, {"ids": list(reversed(_ids))})
        check("606 POST reorder [member permitido]", s == 200, s)
        s, j = req(member, "POST", "/api/modules/impuestos/606/dgii-lookup", {})
        check("606 POST dgii-lookup sin URL [member permitido, sin red]", s not in (401, 403), s)

        s, j = req(member, "POST", "/api/modules/impuestos/606/scan-session", {"report_id": irep_id})
        sid = j.get("id") or j.get("session_id") or ""
        check("606 POST scan-session [member permitido]", s in (200, 201) and bool(sid), (s, str(j)[:140]))
        st = probe_headers(member, "/api/modules/impuestos/606/scan-session/%s/events" % sid)
        check("606 GET scan events (SSE) [member permitido]", st == 200, st)
        s, _ = req(member, "GET", "/api/modules/impuestos/606/scan-session/%s/status" % sid)
        check("606 GET scan status [member permitido]", s == 200, s)
        s, _ = req(member, "POST", "/api/modules/impuestos/606/scan-session/%s/scan" % sid, {"data": "B0100000775"})
        check("606 POST scan push [member permitido]", s not in (401, 403), s)
        s, _ = req(member, "DELETE", "/api/modules/impuestos/606/scan-session/%s" % sid)
        check("606 DELETE scan-session [member permitido]", s in (200, 201), s)

        s, j = req(member, "POST", "/api/modules/impuestos/606/share", {"report_id": irep_id})
        share_code = j.get("code") or ""
        check("606 POST share [member permitido]", s in (200, 201) and bool(share_code), (s, str(j)[:140]))
        if share_code:
            s, j = req(admin, "POST", "/api/modules/impuestos/606/share/%s/join" % share_code, {})
            gid = j.get("guest_id") or "" if isinstance(j, dict) else ""
            check("606 POST share join [permitido]", s not in (401, 403), s)
            st = probe_headers(admin, "/api/modules/impuestos/606/share/%s/events?me=%s" % (share_code, gid))
            check("606 GET share events (SSE como invitado ligado) [permitido]", st == 200, st)
            s, _ = req(member, "POST", "/api/modules/impuestos/606/share/%s/op" % share_code, {"op": {"type": "noop"}})
            check("606 POST share op [member permitido]", s not in (401, 403), s)
            s, _ = req(member, "POST", "/api/modules/impuestos/606/share/%s/kick" % share_code, {})
            check("606 POST share kick [member permitido]", s not in (401, 403), s)
            s, _ = req(admin, "POST", "/api/modules/impuestos/606/share/%s/leave" % share_code, {})
            check("606 POST share leave [permitido]", s not in (401, 403), s)
            s, _ = req(member, "POST", "/api/modules/impuestos/606/share/%s/close" % share_code, {})
            check("606 POST share close [member permitido]", s not in (401, 403), s)

        # ---------- aislamiento entre empresas ----------
        s, j = req(outsider, "DELETE", "/api/modules/gastos/expenses/%s" % exp_id)
        check("aislamiento: otra empresa no toca el gasto ajeno", s in (403, 404), (s, j))
        s, j = req(outsider, "GET", "/api/modules/nomina/employees")
        check("aislamiento: otra empresa no ve empleados ajenos", s == 200 and j.get("employees") == [], (s, str(j)[:150]))
        s, j = req(outsider, "GET", "/api/modules/impuestos/606/reports/%s/records" % irep_id)
        _recs = j.get("records") if isinstance(j, dict) else None
        check("aislamiento: otra empresa no ve facturas ajenas", s in (404,) or _recs == [], (s, str(j)[:150]))
        s, j = req(outsider, "PATCH", "/api/modules/nomina/employees/%s" % emp_id, {"salario": 1})
        check("aislamiento: otra empresa no edita empleado ajeno", s in (403, 404), (s, j))

        # ---------- [E] rutas ADMIN: positivos con fixtures desechables ----------
        aOK("gastos admin POST status", "POST", "/api/modules/gastos/reports/%s/status" % rep2_id, {"status": "submitted"})
        s, j = req(admin, "POST", "/api/modules/gastos/reports/%s/payments" % rep_id, {"amount": 25, "paid_at": "2026-12-21"})
        check("gastos admin POST payments", s == 201, (s, j))
        s2, j2 = req(admin, "GET", "/api/modules/gastos/reports/%s" % rep_id)
        _pays = ((j2.get("report") or j2).get("payments") or []) if isinstance(j2, dict) else []
        pay2_id = _pays[-1]["id"] if _pays else "p_nope"
        aOK("gastos admin DELETE payment", "DELETE", "/api/modules/gastos/reports/%s/payments/%s" % (rep_id, pay2_id))
        for suf in ("csv", "txt", "pdf", "zip"):
            s, _ = req(admin, "GET", "/api/modules/gastos/reports/%s/%s" % (rep_id, suf), raw=True)
            check("gastos admin GET export " + suf, s == 200, s)
        s, j = req(admin, "POST", "/api/modules/gastos/expenses", {"date": "2026-12-05", "description": "disp gastos", "amount": 5})
        exp_disp = _id(j, "expense")
        aOK("gastos admin DELETE expense", "DELETE", "/api/modules/gastos/expenses/%s" % exp_disp)
        aOK("gastos admin DELETE report", "DELETE", "/api/modules/gastos/reports/%s" % rep2_id)

        s, j = req(admin, "POST", "/api/modules/nomina/employees", {"nombre": "Luis RbAc", "cedula": "00100000002", "salario": 20000})
        emp2_id = _id(j, "employee")
        check("nomina admin POST employee (desechable)", s == 201 and emp2_id, (s, j))
        aOK("nomina admin PATCH employee", "PATCH", "/api/modules/nomina/employees/%s" % emp2_id, {"salario": 21000})
        s, j = req(admin, "POST", "/api/modules/nomina/employees/%s/contracts" % emp2_id, {"salario": 20000, "puesto": "Aux", "inicio": "2026-01-01"})
        con2_id = _id(j, "contract")
        check("nomina admin POST contract", s == 201 and con2_id, (s, j))
        aOK("nomina admin PATCH contract", "PATCH", "/api/modules/nomina/employees/%s/contracts/%s" % (emp2_id, con2_id), {"salario": 22000, "inicio": "2026-01-01"})
        aOK("nomina admin DELETE contract", "DELETE", "/api/modules/nomina/employees/%s/contracts/%s" % (emp2_id, con2_id))
        s, j = req(admin, "POST", "/api/modules/nomina/special-payments", {"empleado_id": emp2_id, "tipo": "otro", "concepto": "Disp", "monto": 500, "fecha": "2026-12-20"})
        sp2_id = _id(j, "special_payment", "payment")
        check("nomina admin POST special-payment", s == 201 and sp2_id, (s, j))
        aOK("nomina admin PATCH special-payment", "PATCH", "/api/modules/nomina/special-payments/%s" % sp2_id, {"monto": 600})
        aOK("nomina admin DELETE special-payment", "DELETE", "/api/modules/nomina/special-payments/%s" % sp2_id)
        aOK("nomina admin DELETE employee", "DELETE", "/api/modules/nomina/employees/%s" % emp2_id)
        aOK("nomina admin POST regalia masiva", "POST", "/api/modules/nomina/special-payments/regalia", {"year": 2026})
        s, j = req(admin, "POST", "/api/modules/nomina/periods", {"year": 2027, "month": 1, "half": 1})
        per2_id = _id(j, "period")
        check("nomina admin POST period (desechable)", s == 201 and per2_id, (s, j))
        s, j = req(admin, "POST", "/api/modules/nomina/periods/%s/deductions" % per2_id, {"empleado_id": emp_id, "monto": 50})
        check("nomina admin POST deduction", s in (200, 201), (s, j))
        s, j = req(admin, "GET", "/api/modules/nomina/periods/%s" % per2_id)
        _deds2 = j.get("deductions") or (j.get("period") or {}).get("deductions") or []
        ded2_id = next((d["id"] for d in _deds2 if d.get("monto_cents") == 5000 or d.get("monto") == 50), None) or (_deds2[-1]["id"] if _deds2 else "d_nope")
        aOK("nomina admin DELETE deduction", "DELETE", "/api/modules/nomina/deductions/%s" % ded2_id)
        aOK("nomina admin PATCH period (marcar pagada)", "PATCH", "/api/modules/nomina/periods/%s" % per2_id, {"pagada": 1})
        aOK("nomina admin DELETE period", "DELETE", "/api/modules/nomina/periods/%s" % per2_id)
        for suf in ("csv", "bhd", "nomina-pdf"):
            s, _ = req(admin, "GET", "/api/modules/nomina/periods/%s/%s" % (per_id, suf), raw=True)
            check("nomina admin GET export " + suf, s == 200, s)
        for suf in ("volante-pdf", "detalle-pdf"):
            s, _ = req(admin, "GET", "/api/modules/nomina/periods/%s/%s?empleado_id=%s" % (per_id, suf, emp_id), raw=True)
            check("nomina admin GET export " + suf, s == 200, s)
        s, j = req(admin, "POST", "/api/modules/nomina/periods", {"tipo": "bonificacion", "year": 2026, "month": 12, "titulo": "Bono RbAc"})
        sper_id = _id(j, "period")
        check("nomina admin POST periodo especial (desechable)", s in (200, 201) and sper_id, (s, j))
        s, j = req(admin, "POST", "/api/modules/nomina/special-payments", {"empleado_id": emp_id, "tipo": "bonificacion", "concepto": "BonoDisp", "monto": 700, "fecha": "2026-12-20", "period_id": sper_id})
        sp3_id = _id(j, "special_payment", "payment")
        check("nomina admin POST special en periodo especial", s == 201 and sp3_id, (s, j))
        for suf in ("special-csv", "special-bhd", "special-pdf"):
            s, _ = req(admin, "GET", "/api/modules/nomina/periods/%s/%s?pago_id=%s" % (sper_id, suf, sp3_id), raw=True)
            check("nomina admin GET export " + suf, s == 200, s)
        s, _ = req(admin, "GET", "/api/modules/nomina/periods/%s/volante-especial?pago_id=%s" % (sper_id, sp3_id), raw=True)
        check("nomina admin GET export volante-especial", s == 200, s)
        s, _ = req(admin, "GET", "/api/modules/nomina/vacations/pdf", raw=True)
        check("nomina admin GET vacations pdf", s == 200, s)
        s, _ = req(admin, "GET", "/api/modules/nomina/vacations/csv", raw=True)
        check("nomina admin GET vacations csv", s == 200, s)
        s, j = req(admin, "POST", "/api/modules/nomina/holidays", {"fecha": "2026-12-26", "nombre": "Disp RbAc"})
        check("nomina admin POST holiday", s in (200, 201), (s, j))
        s, j = req(admin, "GET", "/api/modules/nomina/holidays")
        hol2_id = next((h["id"] for h in (j.get("holidays") or []) if h.get("nombre") == "Disp RbAc"), "h_nope")
        aOK("nomina admin DELETE holiday", "DELETE", "/api/modules/nomina/holidays/%s" % hol2_id)
        s, j = req(admin, "POST", "/api/modules/nomina/vacation-payouts", {"empleado_id": emp_id, "fecha": "2026-12-23", "dias": 2})
        payo2_id = _id(j, "payout")
        check("nomina admin POST vacation-payout", s == 201 and payo2_id, (s, j))
        aOK("nomina admin PATCH vacation-payout", "PATCH", "/api/modules/nomina/vacation-payouts/%s" % payo2_id, {"dias": 3})
        aOK("nomina admin DELETE vacation-payout", "DELETE", "/api/modules/nomina/vacation-payouts/%s" % payo2_id)
        aOK("nomina admin POST settings", "POST", "/api/modules/nomina/settings", {"dias_mes": 24})
        aOK("nomina admin POST settings (restaurar)", "POST", "/api/modules/nomina/settings", {"dias_mes": 23.83})

        aOK("606 admin POST settings", "POST", "/api/modules/impuestos/606/settings", {"retencion_pct": 10})
        s, _ = req(admin, "GET", "/api/modules/impuestos/606/reports/%s/export?fmt=txt" % irep_id, raw=True)
        check("606 admin GET export", s == 200, s)
        _detail = "|".join(["101234567", "1", "02", "B0100000002", "", "20261215", "15",
                            "1000.00", "", "1000.00", "180.00", "", "", "", "", "", "", "", "", "", "", "", "01"])
        s, j = req(admin, "POST", "/api/modules/impuestos/606/import/txt",
                   {"text": "606|10123456789|202612\n%s\n" % _detail, "preview": True})
        check("606 admin POST import txt (preview)", s == 200 and j.get("stage") == "preview", (s, str(j)[:160]))
        s, j = req(admin, "POST", "/api/modules/impuestos/606/import/csv",
                   {"report_id": irep_id, "rows": [{"encf": "B0100000402", "rnc_emisor": "10123456789", "fecha": "2026-12-15", "monto_total": 118, "itbis": 18}]})
        check("606 admin POST import csv", s == 200 and j.get("imported") == 1, (s, str(j)[:160]))
        s, _ = req(admin, "GET", "/api/modules/impuestos/606/backup")
        check("606 admin GET backup", s == 200, s)
        s, j = req(admin, "POST", "/api/modules/impuestos/606/backup/import", {"storage": {"dgii-reportes": {"reports": []}}, "confirm_legacy": True})
        check("606 admin POST backup import (vacio)", s == 200, (s, str(j)[:160]))
        aOK("606 admin bulk edit", "POST", "/api/modules/impuestos/606/records/bulk", {"ids": [irec_id], "fields": {"isc": 5}})
        s, j = req(admin, "POST", "/api/modules/impuestos/606/reports/%s/records" % irep_id,
                   {"encf": "B0100000666", "rnc_emisor": "10123456789", "fecha": "2026-12-18", "monto_total": 118, "itbis": 18})
        irec3_id = _id(j, "record")
        aOK("606 admin bulk delete", "POST", "/api/modules/impuestos/606/records/bulk", {"ids": [irec3_id], "delete": True})
        aOK("606 admin DELETE record", "DELETE", "/api/modules/impuestos/606/records/%s" % irec2_id)
        aOK("606 admin PATCH report", "PATCH", "/api/modules/impuestos/606/reports/%s" % irep_id, {"name": "Diciembre 2026"})
        aOK("606 admin DELETE report", "DELETE", "/api/modules/impuestos/606/reports/%s" % irep_disp)

        # ---------- [F] tools IA: gate central + ejecucion real ----------
        member_user = {"id": "u-member", "role": "member", "company_id": co1}
        admin_user = {"id": "u-admin", "role": "admin", "company_id": co1}
        called = []
        fake_tool = {"name": "fake_admin", "admin": True, "handler": lambda ctx, conn, user, args: (called.append(1), {"ok": True})[1]}
        r = srv._exec_tool(fake_tool, member_user, {})
        check("_exec_tool bloquea tool admin a member sin ejecutar", called == [] and isinstance(r, dict) and "error" in r, (called, r))
        r = srv._exec_tool(fake_tool, admin_user, {})
        check("_exec_tool ejecuta tool admin con admin", called == [1] and r.get("ok") is True, (called, r))

        admin_tool_args = {
            "nomina_agregar_descuento": {"empleado": "Ana RbAc", "monto": 100, "concepto": "RbacTool", "fecha": "2026-12-10"},
            "nomina_crear_corrida": {"tipo": "nomina", "year": 2027, "month": 3, "half": 1},
            "nomina_marcar_pagada": {"id": per_id, "pagada": True},
            "nomina_agregar_feriado": {"fecha": "2027-01-01", "nombre": "Ano Nuevo Rbac"},
            "nomina_crear_empleado": {"nombre": "Tool Rbac", "salario": 15000, "cedula": "00100000003", "banco": "BHD", "cuenta": "999"},
        }
        nom_tools = {t["name"]: t for t in mods["nomina"].TOOLS}
        for tname, targs in admin_tool_args.items():
            tool = nom_tools[tname]
            check("tool %s declara admin:true" % tname, tool.get("admin") is True, tool.get("admin"))
            r = srv._exec_tool(tool, member_user, dict(targs))
            check("_exec_tool bloquea %s a member (gate, sin ejecutar handler)" % tname,
                  isinstance(r, dict) and r.get("error") == "solo administradores", r)
        for tname, targs in admin_tool_args.items():
            if tname == "nomina_marcar_pagada":
                continue  # se ejecuta al final con verificacion de efecto
            r = srv._exec_tool(nom_tools[tname], admin_user, dict(targs))
            check("_exec_tool ejecuta %s con admin" % tname,
                  isinstance(r, dict) and "error" not in r, str(r)[:200])
        r = srv._exec_tool(nom_tools["nomina_marcar_pagada"], member_user, {"id": per_id, "pagada": True})
        s, j = req(admin, "GET", "/api/modules/nomina/periods/%s" % per_id)
        _per = j.get("period") or j
        check("_exec_tool: member no marca pagada via tool real", isinstance(r, dict) and "error" in r and not _per.get("pagada"), (r, _per.get("pagada")))
        r = srv._exec_tool(nom_tools["nomina_marcar_pagada"], admin_user, {"id": per_id, "pagada": True})
        s, j = req(admin, "GET", "/api/modules/nomina/periods/%s" % per_id)
        _per = j.get("period") or j
        check("_exec_tool: admin marca pagada via tool real", bool(_per.get("pagada")), (r, _per.get("pagada")))

        # tools de captura como member (paridad con REST member)
        gas_tools = {t["name"]: t for t in mods["gastos"].TOOLS}
        imp_tools = {t["name"]: t for t in mods["impuestos"].TOOLS}
        r = srv._exec_tool(nom_tools["nomina_agregar_horas"], member_user,
                           {"empleado": "Ana RbAc", "fecha": "2027-03-10", "tipo_horas": "extra35", "horas": 1})
        check("tool nomina_agregar_horas ejecuta como member (captura)", isinstance(r, dict) and "error" not in r, str(r)[:200])
        r = srv._exec_tool(gas_tools["gastos_crear"], member_user,
                           {"fecha": "2026-12-05", "descripcion": "tool member rbac", "monto": 25})
        check("tool gastos_crear ejecuta como member (captura)", isinstance(r, dict) and "error" not in r, str(r)[:200])
        r = srv._exec_tool(imp_tools["impuestos_606_crear_reporte"], member_user, {"periodo": "202610"})
        check("tool impuestos_606_crear_reporte ejecuta como member (captura)", isinstance(r, dict) and "error" not in r, str(r)[:200])
        r = srv._exec_tool(imp_tools["impuestos_606_crear_registro"], member_user,
                           {"periodo": "202612", "encf": "B0100000555", "rnc_emisor": "10123456789", "fecha": "2026-12-18", "monto_total": 1180, "itbis": 180})
        check("tool impuestos_606_crear_registro ejecuta como member (captura)", isinstance(r, dict) and "error" not in r, str(r)[:200])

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
