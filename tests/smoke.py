#!/usr/bin/env python3
"""Smoke test del ERP: copia el arbol a un temporal, levanta el servidor
en un puerto libre y verifica lo esencial del nucleo y los modulos.

Uso:  python3 tests/smoke.py
Sale con codigo 0 si todo pasa.
"""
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
PORT = 18099
BASE = "http://127.0.0.1:%d/erp" % PORT  # el ERP vive bajo /erp/; la raiz es la landing
cookies = {}
fails = []


def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else " :: " + str(extra)[:300]))
    if not cond:
        fails.append(name)


def req(method, path, body=None, raw=False, headers=None, drop_erp=False):
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(BASE + path, data=data, method=method)
    if data:
        r.add_header("Content-Type", "application/json")
    if method not in ("GET", "HEAD") and not drop_erp:
        r.add_header("X-ERP-Request", "1")
    if cookies:
        r.add_header("Cookie", "; ".join("%s=%s" % (k, v) for k, v in cookies.items()))
    for k, v in (headers or {}).items():
        r.add_header(k, v)
    try:
        with urllib.request.urlopen(r) as resp:
            txt = resp.read().decode("utf-8", "replace")
            for h in resp.headers.get_all("Set-Cookie") or []:
                kv = h.split(";")[0]
                if "=" in kv:
                    k, v = kv.split("=", 1)
                    cookies[k.strip()] = v.strip()
            return resp.status, resp.headers, (txt if raw else json.loads(txt or "{}"))
    except urllib.error.HTTPError as e:
        txt = e.read().decode("utf-8", "replace")
        try:
            j = json.loads(txt)
        except Exception:
            j = txt
        return e.code, e.headers, j


def main():
    tmp = tempfile.mkdtemp(prefix="erp-smoke-")
    work = os.path.join(tmp, "erp")
    shutil.copytree(ROOT, work, ignore=shutil.ignore_patterns(
        ".git", "erp.db*", "uploads", "__pycache__", "*.pyc"))
    env = dict(os.environ, PORT=str(PORT))
    proc = subprocess.Popen([sys.executable, "server.py"], cwd=work, env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        for _ in range(60):
            try:
                s, hdrs, j = req("GET", "/api/health")
                if s == 200:
                    break
            except Exception:
                pass
            time.sleep(0.15)
        else:
            check("arranque", False, "sin respuesta en /api/health")
            return 1
        check("health + headers de seguridad", s == 200 and "Content-Security-Policy" in hdrs and hdrs.get("X-Content-Type-Options") == "nosniff", dict(hdrs))

        # URL publica: landing en la raiz, ERP bajo /erp/, compat sin prefijo
        with urllib.request.urlopen("http://127.0.0.1:%d/" % PORT) as resp:
            landing = resp.read().decode("utf-8", "replace")
        check("landing en la raiz (proximamente)", "Próximamente" in landing and 'href="/erp/"' in landing, landing[:200])
        with urllib.request.urlopen("http://127.0.0.1:%d/erp/" % PORT) as resp:
            erp_home = resp.read().decode("utf-8", "replace")
        check("erp bajo /erp/", 'id="authView"' in erp_home, erp_home[:200])
        with urllib.request.urlopen("http://127.0.0.1:%d/api/health" % PORT) as resp:
            check("compat: /api/health sin prefijo sigue 200", resp.status == 200)
        check("modulos descubiertos", sorted(j.get("modules") or []) == ["contabilidad", "contactos", "facturacion", "finanzas", "gastos", "impuestos", "inventario", "nomina", "productos", "ventas"], j)

        s, _, j = req("POST", "/api/login", {"username": "x", "password": "claveincorrecta"}, headers={"Origin": "https://evil.example"}, drop_erp=True)
        check("anti-CSRF: Origin externo bloqueado", s == 403, (s, j))

        s, _, j = req("POST", "/api/setup", {"name": "Admin", "username": "admin@smoke.com", "password": "corta"})
        check("clave corta rechazada (min 8)", s == 400, (s, j))
        s, _, j = req("POST", "/api/setup", {"name": "Admin", "username": "admin@smoke.com", "password": "admin12345", "company": "Smoke SRL"})
        check("setup admin", s == 201, (s, j))
        check("setup: super de plataforma con empresa", j["user"]["is_super"] is True and bool(j["user"]["company_id"]), j)
        co1 = j["user"]["company_id"]
        check("setup: base del tenant creada", os.path.isfile(os.path.join(work, "tenants", co1 + ".db")))
        import sqlite3 as _sq
        _tc = _sq.connect(os.path.join(work, "tenants", co1 + ".db"))
        _vers = {r[0] for r in _tc.execute("SELECT scope FROM schema_versions")}
        _tc.close()
        check("tenant: versiones de esquema registradas", _vers == {"core", "contactos", "contabilidad", "facturacion", "finanzas", "gastos", "impuestos", "inventario", "nomina", "productos", "ventas"}, _vers)
        _c = _sq.connect(os.path.join(work, "erp.db"))
        _tok = _c.execute("SELECT token FROM sessions LIMIT 1").fetchone()[0]
        _c.close()
        check("sesion: el token se guarda hasheado", _tok != cookies.get("session") and len(_tok) == 64, _tok[:12])
        s, _, j = req("POST", "/api/setup", {"name": "Otro", "username": "otro@smoke.com", "password": "admin12345"})
        check("setup repetido 409", s == 409, (s, j))

        s, _, j = req("GET", "/api/dashboard")
        check("dashboard con modulos", sorted(m["id"] for m in j["modules"]) == ["contabilidad", "contactos", "facturacion", "finanzas", "gastos", "impuestos", "inventario", "nomina", "productos", "ventas"], j)
        s, _, j = req("GET", "/api/ai/history")
        check("ai: history trae updated_at (no leido)", s == 200 and "updated_at" in j, (s, j))

        # Gastos: flujo minimo + PDF
        s, _, e = req("POST", "/api/modules/gastos/expenses", {"date": "2026-12-02", "description": "Smoke", "amount": 100})
        exp = e["expense"]["id"]; check("gastos: crear gasto", s == 201, (s, e))
        s, _, rep = req("POST", "/api/modules/gastos/reports", {"title": "Smoke", "period_start": "2026-12-01", "period_end": "2026-12-31", "expense_ids": [exp]})
        rid = rep["report"]["id"]; check("gastos: reporte", s == 201, (s, rep))
        s, _, pdf = req("GET", "/api/modules/gastos/reports/%s/pdf" % rid, raw=True)
        check("gastos: pdf", s == 200 and pdf.startswith("%PDF"), s)

        # Buscador global (Ctrl+K): modulos + contenido de Gastos
        s, _, j = req("GET", "/api/search?q=gast")
        check("buscador: modulo gastos", any(i["title"] == "Gastos" for i in j["items"]), j)
        s, _, j = req("GET", "/api/search?q=Smoke")
        check("buscador: contenido de gastos", any("Smoke" in i["title"] for i in j["items"]), j)
        s, _, j = req("GET", "/api/search?q=asistente")
        check("buscador: accion del nucleo", any(i["title"] == "Asistente IA" for i in j["items"]), j)

        # Nomina: empleado + quincena + calculo base
        s, _, emp = req("POST", "/api/modules/nomina/employees", {"nombre": "Smoke Emp", "salario": 36000, "banco": "BHD", "cuenta": "111"})
        emp_id = emp["employee"]["id"]; check("nomina: empleado", s == 201, (s, emp))
        s, _, per = req("POST", "/api/modules/nomina/periods", {"year": 2026, "month": 12, "half": 1})
        per_id = per["period"]["id"]; check("nomina: quincena", s == 201, (s, per))
        with urllib.request.urlopen(BASE + "/modules/nomina/") as _resp:
            _nom_page = _resp.read().decode("utf-8", "replace")
        check("nomina: horas con empleados multiples (dropdown)", 'id="enMsBtn"' in _nom_page and 'id="enMsDrop"' in _nom_page and 'id="enMsList"' in _nom_page, _nom_page[:200])
        check("nomina: modal detalle por empleado", 'id="empDetalleSheet"' in _nom_page and 'id="detMenu"' in _nom_page, _nom_page[:200])
        s, _, det = req("GET", "/api/modules/nomina/periods/" + per_id)
        line = [l for l in det["lines"] if l["empleado_id"] == emp_id][0]
        check("nomina: sueldo fijo quincena", line["fijo_cents"] == 1800000, line)

        # Pagos especiales: bonificacion manual + regalia (promedio anual, prorrateada)
        s, _, j = req("GET", "/api/modules/nomina/special-payments/preview?empleado_id=" + emp_id + "&year=2026")
        check("regalia preview: año completo = salario", s == 200 and j["regal_cents"] == 3600000, (s, j))
        s, _, j = req("POST", "/api/modules/nomina/special-payments", {"empleado_id": emp_id, "tipo": "bonificacion", "concepto": "Smoke bono", "monto": 100, "fecha": "2026-06-15"})
        check("pago especial: bonificacion manual", s == 201 and j["payment"]["monto_cents"] == 10000, (s, j))
        s, _, j = req("POST", "/api/modules/nomina/special-payments/regalia", {"year": 2026, "fecha": "2026-12-20"})
        check("regalia masiva creada", s == 200 and j["created"] >= 1, (s, j))
        s, _, j = req("POST", "/api/modules/nomina/special-payments/regalia", {"year": 2026, "fecha": "2026-12-20"})
        check("regalia masiva no duplica", s == 200 and j["created"] == 0, (s, j))

        # Ciclo de vida de un modulo
        s, _, j = req("POST", "/api/modules/nomina/toggle", {"enabled": False})
        check("desactivar modulo", j["module"]["enabled"] is False, j)
        s, _, j = req("GET", "/api/modules/nomina/employees")
        check("modulo desactivado responde 404", s == 404, s)
        s, _, j = req("POST", "/api/modules/nomina/toggle", {"enabled": True})
        check("reactivar modulo", j["module"]["enabled"] is True, j)

        # Multitenencia: segunda empresa aislada (BD propia, usuarios y modulos propios)
        def switch_to(username, password):
            cookies.clear()
            s2, _, j2 = req("POST", "/api/login", {"username": username, "password": password})
            assert s2 == 200, (username, s2, j2)
            return dict(cookies)

        admin_cookies = dict(cookies)
        s, _, j = req("POST", "/api/companies", {"name": "Empresa Dos"})
        check("super crea empresa 2", s == 201 and j["company"]["slug"] == "empresa-dos", (s, j))
        co2 = j["company"]["id"]
        check("empresa 2: base del tenant creada", os.path.isfile(os.path.join(work, "tenants", co2 + ".db")))
        s, _, j = req("POST", "/api/users", {"name": "Admin Dos", "username": "admindos@smoke.com", "password": "admin12345", "role": "admin", "company_id": co2})
        check("super crea admin en empresa 2", s == 201 and j["user"]["company_id"] == co2, (s, j))
        s, _, j = req("POST", "/api/users", {"name": "Miembro Uno", "username": "miembro@smoke.com", "password": "miembro123", "role": "member"})
        check("admin crea miembro en su empresa", s == 201 and j["user"]["company_id"] == co1, (s, j))

        # Un miembro no toca la plataforma ni la gestion de usuarios
        switch_to("miembro@smoke.com", "miembro123")
        s, _, j = req("GET", "/api/companies")
        check("miembro: /api/companies 403", s == 403, (s, j))
        s, _, j = req("GET", "/api/users")
        check("miembro: /api/users 403", s == 403, (s, j))
        s, _, j = req("GET", "/api/super/stats")
        check("miembro: /api/super/stats 403", s == 403, (s, j))
        s, _, j = req("GET", "/api/super/audit")
        check("miembro: /api/super/audit 403", s == 403, (s, j))
        cookies.clear(); cookies.update(admin_cookies)

        # Aislamiento: la empresa 2 no ve gastos/nomina/empresas de la 1
        switch_to("admindos@smoke.com", "admin12345")
        s, _, j = req("GET", "/api/dashboard")
        check("empresa 2: modulos por defecto activos", sorted(m["id"] for m in j["modules"]) == ["contabilidad", "contactos", "facturacion", "finanzas", "gastos", "impuestos", "inventario", "nomina", "productos", "ventas"], j)
        s, _, j = req("GET", "/api/modules/gastos/expenses?scope=all")
        check("empresa 2: sin gastos de la 1", j["count"] == 0, j)
        s, _, j = req("GET", "/api/modules/nomina/employees")
        check("empresa 2: sin empleados de la 1", j["employees"] == [], j)
        s, _, j = req("POST", "/api/modules/gastos/expenses", {"date": "2026-12-03", "description": "SmokeDos", "amount": 50})
        check("empresa 2: crea su gasto", s == 201, (s, j))
        s, _, j = req("GET", "/api/users")
        check("empresa 2: usuarios solo de su empresa", [u["username"] for u in j["users"]] == ["admindos@smoke.com"], j)
        cookies.clear(); cookies.update(admin_cookies)

        # Y la empresa 1 no ve lo de la 2; su admin no lista usuarios de la 2
        s, _, j = req("GET", "/api/users")
        check("empresa 1 (super): ve todas las empresas", sorted(u["username"] for u in j["users"]) == ["admin@smoke.com", "admindos@smoke.com", "miembro@smoke.com"], j)
        s, _, j = req("GET", "/api/search?q=SmokeDos")
        check("empresa 1: no encuentra el gasto de la 2", not any("SmokeDos" in i["title"] for i in j["items"]), j)
        s, _, j = req("GET", "/api/search?q=Smoke")
        check("empresa 1: sigue viendo su gasto", any("Smoke" in i["title"] for i in j["items"]), j)

        # Activacion de modulos por empresa: apagar nomina en la 1 no afecta a la 2
        s, _, j = req("POST", "/api/modules/nomina/toggle", {"enabled": False})
        check("empresa 1: nomina desactivada", j["module"]["enabled"] is False, j)
        switch_to("admindos@smoke.com", "admin12345")
        s, _, j = req("GET", "/api/dashboard")
        check("empresa 2: nomina sigue activa", "nomina" in [m["id"] for m in j["modules"]], j)
        cookies.clear(); cookies.update(admin_cookies)
        s, _, j = req("GET", "/api/dashboard")
        check("empresa 1: nomina fuera del home", "nomina" not in [m["id"] for m in j["modules"]], j)
        s, _, j = req("POST", "/api/modules/nomina/toggle", {"enabled": True})
        check("empresa 1: nomina reactivada", j["module"]["enabled"] is True, j)

        # Panel de plataforma (SaaS): planes, stats, tracking y bloqueo por trial vencido
        s, _, j = req("GET", "/api/super/plans")
        check("super: planes sembrados", s == 200 and {p["slug"] for p in j["plans"]} >= {"basico", "pro", "empresa"}, j)
        s, _, j = req("POST", "/api/super/plans", {"name": "Smoke Plan", "price": 10, "max_users": 2})
        check("super: crear plan", s == 201 and j["plan"]["price_cents"] == 1000, (s, j))
        s, _, j = req("POST", "/api/track", {"kind": "cta"})
        check("track landing (cta) sin sesion", s == 200, (s, j))
        s, _, j = req("GET", "/api/super/stats")
        check("super: stats con visitas y empresas", s == 200 and j["totals"]["companies"] >= 2 and j["totals"]["visits"] >= 1 and "mrr_cents" in j["totals"], j)
        s, _, j = req("GET", "/api/super/subscriptions")
        check("super: suscripciones listadas", s == 200 and len(j["subscriptions"]) >= 1 and "company_name" in j["subscriptions"][0], j)
        s, _, j = req("POST", "/api/companies", {"name": "Vencida SRL", "trial_days": -1})
        vencida = j["company"]["id"]
        check("super: empresa con trial vencido", s == 201 and j["company"]["subscription"]["status"] == "trial", (s, j))
        s, _, j = req("POST", "/api/users", {"name": "Admin Vencida", "username": "vencida@smoke.com", "password": "admin12345", "role": "admin", "company_id": vencida})
        check("super: usuario en empresa vencida", s == 201, (s, j))
        saved2 = dict(cookies)
        cookies.clear()
        s, _, j = req("POST", "/api/login", {"username": "vencida@smoke.com", "password": "admin12345"})
        check("trial vencido hace 1d: login permitido (gracia)", s == 200, (s, j))
        s, _, j = req("GET", "/api/dashboard")
        check("solo lectura: leer sigue", s == 200, (s, j))
        s, _, j = req("POST", "/api/modules/gastos/expenses", {"date": "2026-12-02", "description": "Nope", "amount": 1})
        check("solo lectura: mutar bloqueado 403", s == 403 and "solo lectura" in (j.get("error") or ""), (s, j))
        cookies.clear(); cookies.update(saved2)
        # Trial vencido hace 10 dias: fuera de la gracia -> bloqueado
        s, _, j = req("POST", "/api/companies", {"name": "Bloqueada SRL", "trial_days": -10})
        bloq = j["company"]["id"]
        s, _, j = req("POST", "/api/users", {"name": "Admin Bloq", "username": "bloq@smoke.com", "password": "admin12345", "role": "admin", "company_id": bloq})
        check("super: usuario en empresa bloqueada", s == 201, (s, j))
        cookies.clear()
        s, _, j = req("POST", "/api/login", {"username": "bloq@smoke.com", "password": "admin12345"})
        check("trial vencido hace 10d: login bloqueado 403", s == 403 and "prueba" in (j.get("error") or ""), (s, j))
        cookies.clear(); cookies.update(saved2)
        # Fail-closed: empresa SIN ninguna suscripcion queda bloqueada (white-box: se borra el registro)
        import sqlite3 as _sq
        _c = _sq.connect(os.path.join(work, "erp.db"))
        _c.execute("DELETE FROM subscriptions WHERE company_id=?", (co2,))
        _c.commit(); _c.close()
        cookies.clear()
        s, _, j = req("POST", "/api/login", {"username": "admindos@smoke.com", "password": "admin12345"})
        check("sin suscripcion: login bloqueado (fail-closed)", s == 403 and "suscripcion" in (j.get("error") or ""), (s, j))
        cookies.clear(); cookies.update(saved2)
        # Auditoria: login/setup ya registrados; pagar quincena y exportar CSV dejan evento
        s, _, j = req("GET", "/api/super/audit?limit=50")
        acts = {e["action"] for e in j.get("events", [])}
        check("auditoria: login y setup registrados", s == 200 and "auth.login" in acts and "auth.setup" in acts, acts)
        s, _, j = req("PATCH", "/api/modules/nomina/periods/" + per_id, {"pagada": True, "fecha_pago": "2026-12-16"})
        check("nomina: marcar pagada (smoke)", s == 200, (s, j))
        s, _, _raw = req("GET", "/api/modules/nomina/periods/" + per_id + "/csv", raw=True)
        check("nomina: csv exportado", s == 200, s)
        s, _, j = req("GET", "/api/super/audit?limit=50")
        acts = {e["action"] for e in j.get("events", [])}
        check("auditoria: pago y exportacion registrados", "nomina.period_paid" in acts and "nomina.export_csv" in acts, acts)
        with urllib.request.urlopen("http://127.0.0.1:%d/super/" % PORT) as resp:
            super_html = resp.read().decode("utf-8", "replace")
        check("pagina /super/ servida", "Panel de la plataforma" in super_html, super_html[:120])

        print("\nFALLOS:", fails if fails else "ninguno")
        return 1 if fails else 0
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
