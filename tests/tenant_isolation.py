#!/usr/bin/env python3
"""Pruebas de aislamiento entre tenants (Fase 1 del plan de migracion).

Levanta el ERP en un temporal con DOS empresas (A y B), crea datos en A y
verifica que B —autenticado como admin de su empresa— no pueda leer,
modificar, borrar ni exportar ninguno por ID, ni cruzar a la plataforma.
Al final vuelve a A y comprueba que todo sigue intacto.

Uso:  python3 tests/tenant_isolation.py
Sale con codigo 0 si todo pasa.
"""
import base64
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zlib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PORT = 18098
BASE = "http://127.0.0.1:%d/erp" % PORT
cookies = {}
fails = []


def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else " :: " + str(extra)[:300]))
    if not cond:
        fails.append(name)


def req(method, path, body=None, raw=False):
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(BASE + path, data=data, method=method)
    if data:
        r.add_header("Content-Type", "application/json")
    if method not in ("GET", "HEAD"):
        r.add_header("X-ERP-Request", "1")
    if cookies:
        r.add_header("Cookie", "; ".join("%s=%s" % (k, v) for k, v in cookies.items()))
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


def switch_to(username, password):
    cookies.clear()
    s, _, j = req("POST", "/api/login", {"username": username, "password": password})
    assert s == 200, (username, s, j)
    return dict(cookies)


def tiny_png_dataurl():
    def chunk(tag, data):
        c = struct.pack(">I", len(data)) + tag + data
        return c + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    idat = zlib.compress(b"\x00\xff\x00\x00")
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b"")
    return "data:image/png;base64," + base64.b64encode(png).decode()


def main():
    tmp = tempfile.mkdtemp(prefix="erp-iso-")
    work = os.path.join(tmp, "erp")
    shutil.copytree(ROOT, work, ignore=shutil.ignore_patterns(
        ".git", "erp.db*", "tenants", "uploads", "__pycache__", "*.pyc"))
    env = dict(os.environ, PORT=str(PORT))
    proc = subprocess.Popen([sys.executable, "server.py"], cwd=work, env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        for _ in range(60):
            try:
                s, _, _j = req("GET", "/api/health")
                if s == 200:
                    break
            except Exception:
                pass
            time.sleep(0.15)
        else:
            check("arranque", False, "sin respuesta")
            return 1

        # --- Empresa A (setup = super-admin) y empresa B con su admin ---
        s, _, j = req("POST", "/api/setup", {"name": "Admin A", "username": "admina@test.com",
                                             "password": "admin12345", "company": "Empresa A"})
        check("setup A", s == 201, (s, j))
        admin_a = j["user"]["id"]
        s, _, j = req("POST", "/api/companies", {"name": "Empresa B"})
        check("super crea empresa B", s == 201, (s, j))
        co_b = j["company"]["id"]
        s, _, j = req("POST", "/api/users", {"name": "Admin B", "username": "adminb@test.com",
                                             "password": "admin12345", "role": "admin", "company_id": co_b})
        check("crear admin B", s == 201, (s, j))
        cookies_a = dict(cookies)

        # --- Datos de A: gasto con foto + reporte ---
        s, _, e = req("POST", "/api/modules/gastos/expenses",
                      {"date": "2026-12-02", "description": "Almuerzo A", "amount": 1000,
                       "vendor": "Rest A", "photos": [tiny_png_dataurl()]})
        exp_id = e["expense"]["id"]
        photo_fn = e["expense"]["photo_url"].rsplit("/", 1)[-1]
        check("A: gasto con foto", s == 201 and photo_fn, (s, e))
        s, _, rep = req("POST", "/api/modules/gastos/reports",
                        {"title": "Dic A", "period_start": "2026-12-01", "period_end": "2026-12-31",
                         "expense_ids": [exp_id]})
        rep_id = rep["report"]["id"]
        check("A: reporte", s == 201, (s, rep))

        # --- Datos de A: empleado, contrato, quincena, horas, descuento ---
        s, _, em = req("POST", "/api/modules/nomina/employees",
                       {"nombre": "Empleado A", "salario": 36000, "puesto": "Herrero",
                        "banco": "BHD", "cuenta": "111"})
        emp_a = em["employee"]["id"]
        check("A: empleado", s == 201, (s, em))
        s, _, ct = req("POST", "/api/modules/nomina/employees/%s/contracts" % emp_a,
                       {"salario": 36000, "puesto": "Herrero", "inicio": "2025-01-01"})
        ct_id = ct["contract"]["id"]
        check("A: contrato", s == 201, (s, ct))
        s, _, per = req("POST", "/api/modules/nomina/periods", {"tipo": "nomina", "year": 2026, "month": 12, "half": 1})
        per_id = per["period"]["id"]
        s, _, en = req("POST", "/api/modules/nomina/periods/%s/entries" % per_id,
                       {"empleado_id": emp_a, "fecha": "2026-12-03", "extra35": 5})
        check("A: horas extra", s in (200, 201), (s, en))
        s, _, dd = req("POST", "/api/modules/nomina/periods/%s/deductions" % per_id,
                       {"empleado_id": emp_a, "monto": 500, "nota": "Anticipo A"})
        check("A: descuento", s in (200, 201), (s, dd))

        # --- A: corrida especial + pago, feriado, logo, conversacion IA ---
        s, _, run = req("POST", "/api/modules/nomina/periods",
                        {"tipo": "bonificacion", "titulo": "Bono A", "fecha": "2026-12-22"})
        run_id = run["period"]["id"]
        s, _, sp = req("POST", "/api/modules/nomina/special-payments",
                       {"empleado_id": emp_a, "tipo": "bonificacion", "concepto": "Bono A",
                        "monto": 2000, "fecha": "2026-12-22", "period_id": run_id})
        sp_id = sp["payment"]["id"]
        check("A: pago especial en corrida", s == 201, (s, sp))
        s, _, _j = req("POST", "/api/modules/nomina/holidays", {"fecha": "2026-12-25", "nombre": "Navidad A"})
        check("A: feriado", s == 200, (s, _j))
        jpg = "data:image/jpeg;base64," + base64.b64encode(b"\xff\xd8\xff\xe0" + b"x" * 200).decode()
        s, _, _j = req("POST", "/api/company-logo", {"data": jpg})
        check("A: logo subido", s == 200, (s, _j))
        s, _, conv = req("POST", "/api/ai/history", {"messages": [{"role": "user", "content": "Hola A"}]})
        conv_id = conv["conversation_id"]
        check("A: conversacion IA", s == 200 and conv_id, (s, conv))

        # ================= B intenta cruzar =================
        switch_to("adminb@test.com", "admin12345")

        def blocked(name, method, path, body=None, expect=(400, 403, 404)):
            s, _, j = req(method, path, body)
            check(name, s in expect, (s, str(j)[:160]))

        s, _, j = req("GET", "/api/modules/gastos/expenses?scope=all")
        check("B: lista de gastos vacia", j.get("count") == 0, j)
        blocked("B: reporte ajeno 404", "GET", "/api/modules/gastos/reports/%s" % rep_id)
        blocked("B: pdf de reporte ajeno", "GET", "/api/modules/gastos/reports/%s/pdf" % rep_id)
        blocked("B: csv de reporte ajeno", "GET", "/api/modules/gastos/reports/%s/csv" % rep_id)
        blocked("B: foto ajena 404", "GET", "/api/modules/gastos/photos/%s" % photo_fn)
        blocked("B: editar gasto ajeno", "PATCH", "/api/modules/gastos/expenses/%s" % exp_id, {"description": "HACK"})
        blocked("B: estado de reporte ajeno", "POST", "/api/modules/gastos/reports/%s/status" % rep_id, {"status": "submitted"})
        blocked("B: pago a reporte ajeno", "POST", "/api/modules/gastos/reports/%s/payments" % rep_id, {"amount": 1})

        blocked("B: detalle quincena ajena", "GET", "/api/modules/nomina/periods/%s" % per_id)
        blocked("B: pagar quincena ajena", "PATCH", "/api/modules/nomina/periods/%s" % per_id, {"pagada": True})
        blocked("B: horas en quincena ajena", "POST", "/api/modules/nomina/periods/%s/entries" % per_id,
                {"empleado_id": emp_a, "fecha": "2026-12-03", "extra35": 9})
        blocked("B: contratos de empleado ajeno", "GET", "/api/modules/nomina/employees/%s/contracts" % emp_a)
        blocked("B: crear contrato ajeno", "POST", "/api/modules/nomina/employees/%s/contracts" % emp_a,
                {"salario": 1, "inicio": "2026-01-01"})
        blocked("B: editar empleado ajeno", "PATCH", "/api/modules/nomina/employees/%s" % emp_a, {"nombre": "HACK"})
        blocked("B: vacaciones de empleado ajeno", "GET", "/api/modules/nomina/vacations/employees/%s" % emp_a)
        blocked("B: pago especial para empleado ajeno", "POST", "/api/modules/nomina/special-payments",
                {"empleado_id": emp_a, "tipo": "bonificacion", "monto": 1, "fecha": "2026-12-22"})
        blocked("B: preview regalia ajena", "GET", "/api/modules/nomina/special-payments/preview?empleado_id=%s&year=2026" % emp_a)
        s, _, j = req("GET", "/api/modules/nomina/holidays")
        check("B: no ve feriados de A", all(h["nombre"] != "Navidad A" for h in j.get("holidays", [])), j)
        s, _, j = req("GET", "/api/modules/nomina/employees")
        check("B: no ve empleados de A", j.get("employees") == [], j)

        # B crea SU empleado e intenta colgar un pago en la corrida de A
        s, _, jb = req("POST", "/api/modules/nomina/employees", {"nombre": "Bee", "salario": 10000})
        emp_b = jb["employee"]["id"]
        blocked("B: pago en corrida ajena", "POST", "/api/modules/nomina/special-payments",
                {"empleado_id": emp_b, "tipo": "bonificacion", "monto": 1, "fecha": "2026-12-22", "period_id": run_id})

        # Los DELETE por id ajeno pueden responder 200 sin efecto (no existe en su BD):
        # lo importante es que A quede intacto (se verifica al final).
        for name, path in [
            ("B: borrar gasto ajeno (sin efecto)", "/api/modules/gastos/expenses/%s" % exp_id),
            ("B: borrar empleado ajeno (sin efecto)", "/api/modules/nomina/employees/%s" % emp_a),
            ("B: borrar quincena ajena (sin efecto)", "/api/modules/nomina/periods/%s" % per_id),
            ("B: borrar contrato ajeno (sin efecto)", "/api/modules/nomina/employees/%s/contracts/%s" % (emp_a, ct_id)),
        ]:
            req("DELETE", path)
            check(name + " — intento registrado", True)

        # --- Plataforma / nucleo ---
        blocked("B: sin acceso a /api/companies", "GET", "/api/companies", expect=(403,))
        blocked("B: sin acceso a /super/stats", "GET", "/api/super/stats", expect=(403,))
        blocked("B: sin acceso a /super/plans", "GET", "/api/super/plans", expect=(403,))
        s, _, j = req("GET", "/api/users")
        check("B: usuarios solo de su empresa", [u["username"] for u in j.get("users", [])] == ["adminb@test.com"], j)
        blocked("B: editar usuario de A", "PATCH", "/api/users/%s" % admin_a, {"role": "member"})
        blocked("B: clave de usuario de A", "POST", "/api/users/%s/password" % admin_a, {"password": "hack12345"})
        blocked("B: conversacion IA de A", "GET", "/api/ai/conversations/%s" % conv_id)
        blocked("B: confirmar token inexistente", "POST", "/api/ai/confirm", {"token": "no-existe"})
        s, _, j = req("GET", "/api/company-logo", None, raw=True)
        check("B: sin logo de A", s == 404, (s, str(j)[:80]))
        s, _, j = req("POST", "/api/settings", {"company": "HACK B"})
        check("B: cambia SU empresa", s == 200, (s, j))

        # --- A sigue intacto ---
        cookies.clear()
        cookies.update(cookies_a)
        s, _, j = req("GET", "/api/settings")
        check("A: empresa sin cambios", j.get("company") == "Empresa A", j)
        s, _, j = req("GET", "/api/modules/gastos/expenses?scope=all")
        check("A: gasto intacto", j.get("count") == 1 and j["expenses"][0]["description"] == "Almuerzo A", j)
        s, _, j = req("GET", "/api/modules/gastos/reports/%s" % rep_id)
        check("A: reporte intacto en borrador", s == 200 and j["report"]["status"] == "draft", (s, j))
        s, _, j = req("GET", "/api/modules/nomina/employees")
        check("A: empleado intacto", len(j.get("employees", [])) == 1 and j["employees"][0]["nombre"] == "Empleado A", j)
        s, _, j = req("GET", "/api/modules/nomina/periods/%s" % per_id)
        check("A: quincena sigue pendiente con horas y descuento",
              s == 200 and not j["period"]["pagada"] and len(j["entries"]) == 1 and len(j["deductions"]) == 1, (s, j))
        s, _, j = req("GET", "/api/modules/nomina/employees/%s/contracts" % emp_a)
        check("A: contrato intacto", len(j.get("contracts", [])) == 1, j)
        s, _, j = req("GET", "/api/modules/nomina/periods/%s" % run_id)
        check("A: corrida especial con su pago", s == 200 and len(j.get("payments", [])) == 1, (s, j))
        s, _, j = req("GET", "/api/company-logo", None, raw=True)
        check("A: su logo sigue", s == 200, s)
        s, _, j = req("GET", "/api/ai/conversations/%s" % conv_id)
        check("A: su conversacion sigue", s == 200, (s, j))
        s, _, j = req("GET", "/api/modules/nomina/holidays")
        check("A: su feriado sigue", any(h["nombre"] == "Navidad A" for h in j.get("holidays", [])), j)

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
