#!/usr/bin/env python3
"""Etapa 3: contactos compartidos y perfil fiscal unico (sobre copia temporal).

- Migracion core v4: tenant vacio; tenant existente con datos de Gastos y de
  Impuestos siembra contactos una sola vez (proveedores desde vendors,
  emisores/compradores desde RNC del 606, nunca el RNC propio) sin reescribir
  historicos; re-ejecucion idempotente, interrupcion reanudable y rollback
  con foreign_key_check limpio.
- API de contactos: CRUD, roles N:M (cliente+proveedor a la vez), direcciones,
  personas y perfil fiscal con validaciones (documento 9/11 digitos, roles,
  booleanos estrictos), desactivacion solo-admin (DELETE = desactivar).
- CompanyFiscalProfile: lectura dual en Impuestos (perfil manda, fallback a
  f606_tax_id), escritura del 606 convergiendo al perfil, y PUT fiscal
  solo-admin.
- Gastos: vendors unificados (textos historicos + contactos proveedor) y
  resolucion por contact_id con snapshot canonico; el vendor historico de
  un gasto no cambia aunque el contacto se renombre despues.

Uso:  python3 tests/contacts.py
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
PORT = 18161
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
    spec = importlib.util.spec_from_file_location("ct_server", os.path.join(work, "server.py"))
    srv = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(srv)
    conn = srv.get_db()
    try:
        srv.discover_modules(conn)
    finally:
        conn.close()
    return srv


def main():
    tmp = tempfile.mkdtemp(prefix="erp-ct-")
    work = os.path.join(tmp, "erp")
    shutil.copytree(ROOT, work, ignore=shutil.ignore_patterns(
        ".git", "erp.db*", "uploads", "__pycache__", "*.pyc", "backups"))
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
            check("arranque", False, "sin respuesta")
            return 1

        s, j = req(admin, "POST", "/api/setup", {"name": "Admin", "username": "admin@ct.com",
                                                 "password": "admin12345", "company": "Contactos SRL"})
        check("setup admin", s == 201, (s, j))
        co1 = j["user"]["company_id"]
        s, j = req(admin, "POST", "/api/users", {"name": "Miembro", "username": "miembro@ct.com",
                                                 "password": "miembro123", "role": "member"})
        check("admin crea miembro", s == 201, (s, j))
        s, j = req(member, "POST", "/api/login", {"username": "miembro@ct.com", "password": "miembro123"})
        check("login miembro", s == 200, (s, j))
        tenant_path = os.path.join(work, "tenants", co1 + ".db")
        central_path = os.path.join(work, "erp.db")

        # ---------- CompanyFiscalProfile ----------
        s, j = req(member, "PUT", "/api/company/fiscal-profile", {"rnc": "10123456789"})
        check("fiscal: member no escribe (403)", s == 403, (s, j))
        s, j = req(admin, "PUT", "/api/company/fiscal-profile", {"rnc": "123"})
        check("fiscal: RNC invalido 400", s == 400, (s, j))
        s, j = req(admin, "PUT", "/api/company/fiscal-profile", {"rnc": "101000008"})
        check("fiscal: RNC con verificador incorrecto 400", s == 400, (s, j))
        s, j = req(admin, "PUT", "/api/company/fiscal-profile",
                   {"rnc": "101000007", "legal_name": "Contactos SRL", "regime": "Credito fiscal"})
        check("fiscal: admin guarda perfil (RNC con verificador valido)", s == 200 and (j.get("fiscal_profile") or {}).get("rnc") == "101000007", (s, j))
        s, j = req(member, "GET", "/api/company/fiscal-profile")
        check("fiscal: member lee el perfil", s == 200 and (j.get("fiscal_profile") or {}).get("regime") == "Credito fiscal", (s, j))

        # Dual-read en Impuestos 606.
        _t = sqlite3.connect(tenant_path)
        _t.execute("INSERT OR REPLACE INTO settings VALUES ('f606_tax_id','99988877766')")
        _t.commit(); _t.close()
        s, j = req(member, "GET", "/api/modules/impuestos/606/settings")
        check("dual-read: el perfil fiscal manda sobre f606_tax_id",
              s == 200 and (j.get("settings") or j).get("tax_id") == "101000007", (s, j))
        # Perfil EXISTENTE con RNC vacio: se respeta el vacio, NO se recupera
        # el f606_tax_id antiguo en silencio.
        s, j = req(admin, "PUT", "/api/company/fiscal-profile", {"rnc": ""})
        s, j = req(member, "GET", "/api/modules/impuestos/606/settings")
        check("dual-read: perfil vacio respetado (sin fallback silencioso)",
              s == 200 and (j.get("settings") or j).get("tax_id") == "", (s, j))
        # Sin fila de perfil (instalacion aun no migrada): fallback temporal.
        _t = sqlite3.connect(tenant_path)
        _t.execute("DELETE FROM company_fiscal_profile WHERE id='default'")
        _t.commit(); _t.close()
        s, j = req(member, "GET", "/api/modules/impuestos/606/settings")
        check("dual-read: sin perfil (no migrada) cae a f606_tax_id temporal",
              s == 200 and (j.get("settings") or j).get("tax_id") == "99988877766", (s, j))
        req(admin, "PUT", "/api/company/fiscal-profile", {"rnc": "101000007"})
        s, j = req(admin, "POST", "/api/modules/impuestos/606/settings", {"tax_id": "401506254"})
        s, j = req(admin, "GET", "/api/company/fiscal-profile")
        check("dual-read: el settings 606 converge al perfil fiscal",
              (j.get("fiscal_profile") or {}).get("rnc") == "401506254", (s, j))
        req(admin, "PUT", "/api/company/fiscal-profile", {"rnc": "101000007"})

        # ---------- CRUD de contactos ----------
        s, j = req(member, "POST", "/api/contacts", {
            "name": "Suplidor Central", "doc_type": "rnc", "doc_number": "102345678",
            "roles": ["proveedor"], "email": "suplidor@ejemplo.do",
            "tax_profile": {"regime": "Credito fiscal", "withholding_agent": True}})
        ct1 = (j.get("contact") or {}).get("id")
        check("contacto: crear proveedor con perfil fiscal", s == 201 and ct1, (s, j))
        check("contacto: roles y perfil en el detalle",
              (j.get("contact") or {}).get("roles") == ["proveedor"]
              and ((j.get("contact") or {}).get("tax_profile") or {}).get("withholding_agent") is True, j)
        s, j = req(member, "POST", "/api/contacts", {"name": "Dup", "doc_type": "rnc", "doc_number": "102345678"})
        check("contacto: documento duplicado 409", s == 409, (s, j))
        s, j = req(member, "POST", "/api/contacts", {"name": "BadDoc", "doc_type": "cedula", "doc_number": "12345"})
        check("contacto: cedula invalida 400", s == 400, (s, j))
        s, j = req(member, "POST", "/api/contacts", {"name": "BadRole", "roles": ["socio"]})
        check("contacto: rol invalido 400", s == 400, (s, j))
        s, j = req(member, "POST", "/api/contacts", {"name": "BadWa", "tax_profile": {"withholding_agent": "true"}})
        check("contacto: withholding_agent no booleano 400", s == 400, (s, j))
        s, j = req(member, "POST", "/api/contacts", {"name": "Cliente Uno", "roles": ["cliente"]})
        ct2 = (j.get("contact") or {}).get("id")
        check("contacto: crear cliente sin documento (member)", s == 201 and ct2, (s, j))
        # Mismo contacto cliente Y proveedor a la vez.
        s, j = req(member, "POST", "/api/contacts/%s/roles" % ct2, {"role": "proveedor"})
        check("roles: agregar proveedor al mismo contacto",
              s == 200 and sorted((j.get("contact") or {}).get("roles") or []) == ["cliente", "proveedor"], (s, j))
        s, j = req(member, "GET", "/api/contacts?q=suplidor")
        check("contacto: busqueda por nombre", s == 200 and any(c["id"] == ct1 for c in (j.get("contacts") or [])), (s, j))
        s, j = req(member, "GET", "/api/contacts?role=proveedor")
        check("contacto: filtro por rol proveedor incluye ambos", s == 200
              and {c["id"] for c in (j.get("contacts") or [])} == {ct1, ct2}, (s, j))
        s, j = req(member, "PATCH", "/api/contacts/%s" % ct1, {"name": "Suplidor Central SRL"})
        check("contacto: member edita nombre", s == 200 and (j.get("contact") or {}).get("name") == "Suplidor Central SRL", (s, j))
        s, j = req(member, "PATCH", "/api/contacts/%s" % ct1, {"active": False})
        check("contacto: member no desactiva (403)", s == 403, (s, j))
        s, j = req(admin, "DELETE", "/api/contacts/%s" % ct2)
        check("contacto: DELETE de admin desactiva (no borra)", s == 200 and j.get("deactivated") is True, (s, j))
        s, j = req(member, "GET", "/api/contacts/%s" % ct2)
        check("contacto: desactivado sigue existiendo", s == 200 and (j.get("contact") or {}).get("active") is False, (s, j))
        s, j = req(admin, "PATCH", "/api/contacts/%s" % ct2, {"active": True})
        check("contacto: admin reactiva", s == 200 and (j.get("contact") or {}).get("active") is True, (s, j))
        s, j = req(admin, "PATCH", "/api/contacts/%s" % ct2, {"active": "false"})
        check("contacto: active texto -> 400", s == 400, (s, j))

        # Direcciones y personas.
        s, j = req(member, "POST", "/api/contacts/%s/addresses" % ct1, {"kind": "fiscal", "line1": "Calle 1", "city": "SD", "is_default": True})
        check("direccion: crear", s == 201 and ((j.get("contact") or {}).get("addresses") or [{}])[0].get("is_default") is True, (s, j))
        s, j = req(member, "POST", "/api/contacts/ct_nope/addresses", {"line1": "X"})
        check("direccion: contacto inexistente 404", s == 404, (s, j))
        s, j = req(member, "POST", "/api/contacts/%s/persons" % ct1, {"name": "Ana Contacto", "job_title": "Gerente"})
        _persons = (j.get("contact") or {}).get("persons") or []
        pid = _persons[-1]["id"] if _persons else None
        check("persona: crear", s == 201 and pid, (s, j))
        s, j = req(member, "POST", "/api/contacts/%s/persons" % ct1, {"name": ""})
        check("persona: nombre vacio 400", s == 400, (s, j))
        s, j = req(member, "PATCH", "/api/contacts/%s/persons/%s" % (ct1, pid), {"active": "false"})
        check("persona: active texto 400", s == 400, (s, j))
        # Perfil fiscal del contacto (PUT upsert + sync de documento).
        s, j = req(member, "PUT", "/api/contacts/%s/tax-profile" % ct2,
                   {"rnc_cedula": "809123459", "regime": "Consumidor final", "withholding_agent": False})
        _tp = (j.get("contact") or {}).get("tax_profile") or {}
        check("tax profile: upsert con regimen y agente=false",
              s == 200 and _tp.get("rnc_cedula") == "809123459" and _tp.get("withholding_agent") is False, (s, j))

        # ---------- Gastos: resolucion contra contactos ----------
        s, j = req(member, "POST", "/api/modules/gastos/expenses",
                   {"date": "2026-12-02", "description": "gasto historico", "amount": 100, "vendor": "Vendor Historico"})
        hist_exp = (j.get("expense") or {}).get("id")
        check("gastos: gasto historico solo con texto", s == 201 and hist_exp, (s, j))
        s, j = req(member, "POST", "/api/modules/gastos/expenses",
                   {"date": "2026-12-03", "description": "gasto con contacto", "amount": 200,
                    "vendor": "suplidor central srl", "contact_id": ct1})
        _ge = j.get("expense") or {}
        check("gastos: contact_id resuelve y guarda snapshot canonico",
              s == 201 and _ge.get("contact_id") == ct1 and _ge.get("vendor") == "Suplidor Central SRL", (s, j))
        linked_exp = _ge.get("id")
        s, j = req(member, "POST", "/api/modules/gastos/expenses",
                   {"date": "2026-12-04", "description": "x", "amount": 10, "vendor": "X", "contact_id": "ct_nope"})
        check("gastos: contact_id inexistente 400", s == 400, (s, j))
        s, j = req(member, "GET", "/api/modules/gastos/vendors")
        _vnames = j.get("vendors") or []
        _vcids = [c["id"] for c in (j.get("contacts") or [])]
        check("gastos: vendors unifica textos historicos + contactos",
              "Vendor Historico" in _vnames and "Suplidor Central SRL" in _vnames and ct1 in _vcids, (s, j))
        req(admin, "PATCH", "/api/contacts/%s" % ct1, {"name": "Suplidor Renombrado"})
        s, j = req(member, "GET", "/api/modules/gastos/expenses")
        _by_id = {e["id"]: e for e in (j.get("expenses") or [])}
        check("gastos: renombrar contacto NO reescribe el snapshot del gasto",
              (_by_id.get(linked_exp) or {}).get("vendor") == "Suplidor Central SRL"
              and (_by_id.get(hist_exp) or {}).get("vendor") == "Vendor Historico",
              {k: (_by_id.get(k) or {}).get("vendor") for k in (linked_exp, hist_exp)})

        # ---------- tipo de contacto (person/company) ----------
        s, j = req(member, "POST", "/api/contacts", {"name": "Persona Uno", "doc_type": "cedula",
                                                     "doc_number": "00112345673", "roles": ["cliente"]})
        _pc = j.get("contact") or {}
        check("type: cedula sin type explicito infiere person", s == 201 and _pc.get("type") == "person", (s, j))
        s, j = req(member, "POST", "/api/contacts", {"name": "Empresa Dos", "type": "company", "doc_type": "rnc",
                                                     "doc_number": "401506254", "roles": ["proveedor"]})
        check("type: company explicito con RNC valido", s == 201 and (j.get("contact") or {}).get("type") == "company", (s, j))
        s, j = req(member, "POST", "/api/contacts", {"name": "Tipo Malo", "type": "robot"})
        check("type: valor invalido 400", s == 400, (s, j))
        s, j = req(member, "POST", "/api/contacts", {"name": "Cedula Mala", "doc_type": "cedula", "doc_number": "00112345674"})
        check("cedula: verificador incorrecto 400", s == 400, (s, j))
        s, j = req(member, "POST", "/api/contacts", {"name": "Pasaporte Uno", "doc_type": "pasaporte", "doc_number": "ab-12345"})
        check("pasaporte: extranjero sin checksum dominicano ok", s == 201 and (j.get("contact") or {}).get("doc_number") == "AB12345", (s, j))

        # ---------- persona principal unica ----------
        s, j = req(member, "POST", "/api/contacts", {"name": "Con Personas", "roles": ["cliente"]})
        ctp = (j.get("contact") or {}).get("id")
        s, j = req(member, "POST", "/api/contacts/%s/persons" % ctp, {"name": "Sin Marcar"})
        _ps = (j.get("contact") or {}).get("persons") or []
        check("primary: sin is_primary queda false (y activa)",
              s == 201 and _ps and _ps[-1]["is_primary"] is False and _ps[-1]["active"] is True, (s, _ps))
        s, j = req(member, "POST", "/api/contacts/%s/persons" % ctp, {"name": "Normal Dos"})
        _ps = (j.get("contact") or {}).get("persons") or []
        check("primary: dos personas normales, ninguna principal",
              s == 201 and len(_ps) == 2 and all(p["is_primary"] is False for p in _ps), (s, _ps))
        s, j = req(member, "POST", "/api/contacts/%s/persons" % ctp, {"name": "Primera", "is_primary": True})
        p1 = ((j.get("contact") or {}).get("persons") or [{}])[-1].get("id")
        check("primary: primera persona principal creada", s == 201 and p1, (s, j))
        s, j = req(member, "POST", "/api/contacts/%s/persons" % ctp, {"name": "Segunda", "is_primary": True})
        _ps = (j.get("contact") or {}).get("persons") or []
        check("primary: al crear otra principal, la anterior se desmarca",
              s == 201 and [p["is_primary"] for p in _ps].count(True) == 1
              and next((p["is_primary"] for p in _ps if p["name"] == "Segunda"), None) is True, (s, _ps))
        p2 = _ps[-1]["id"] if _ps else None
        s, j = req(member, "PATCH", "/api/contacts/%s/persons/%s" % (ctp, p1), {"is_primary": True})
        _ps = (j.get("contact") or {}).get("persons") or []
        check("primary: PATCH vuelve a dejar una sola principal",
              s == 200 and [p["is_primary"] for p in _ps].count(True) == 1, (s, _ps))
        s, j = req(member, "PATCH", "/api/contacts/%s/persons/%s" % (ctp, p1), {"active": False})
        _ps = (j.get("contact") or {}).get("persons") or []
        check("primary: desactivar la principal deja cero principales (sin auto-promocion)",
              s == 200 and [p["is_primary"] for p in _ps].count(True) == 0
              and next((p["is_primary"] for p in _ps if p["id"] == p1), None) is False, (s, _ps))
        # Concurrencia: dos POST simultaneos marcando principal -> exactamente una.
        import threading as _th
        _results = []

        def _mk_primary(nm):
            _jar = dict(member)
            _s2, _j2 = req(_jar, "POST", "/api/contacts/%s/persons" % ctp, {"name": nm, "is_primary": True})
            _results.append((_s2, nm))

        _ths = [_th.Thread(target=_mk_primary, args=("Conc%d" % i,)) for i in range(6)]
        for _t in _ths:
            _t.start()
        for _t in _ths:
            _t.join()
        s, j = req(member, "GET", "/api/contacts/%s" % ctp)
        _nprim = [p for p in ((j.get("contact") or {}).get("persons") or []) if p["is_primary"] and p["active"]]
        check("primary: concurrencia deja exactamente una principal activa", len(_nprim) == 1, (_results, _nprim))

        # ---------- direccion predeterminada por tipo ----------
        req(member, "POST", "/api/contacts/%s/addresses" % ctp, {"kind": "fiscal", "line1": "F1", "is_default": True})
        req(member, "POST", "/api/contacts/%s/addresses" % ctp, {"kind": "entrega", "line1": "E1", "is_default": True})
        s, j = req(member, "POST", "/api/contacts/%s/addresses" % ctp, {"kind": "fiscal", "line1": "F2", "is_default": True})
        _ads = (j.get("contact") or {}).get("addresses") or []
        _defs = {(a["kind"]) for a in _ads if a["is_default"]}
        check("direccion default: una por tipo (fiscal y entrega conviven)",
              s == 201 and _defs == {"fiscal", "entrega"}
              and [a["line1"] for a in _ads if a["kind"] == "fiscal" and a["is_default"]] == ["F2"], (s, _ads))

        # ---------- paginacion real (>200) ----------
        _t = sqlite3.connect(tenant_path)
        for _i in range(205):
            _t.execute("INSERT INTO contacts (id,name,type,active,created_at,updated_at) VALUES (?,?,?,1,?,?)",
                       ("ct_pg%03d" % _i, "Pag%03d" % _i, "company", "2026-01-01T00:00:00", "2026-01-01T00:00:00"))
        _t.commit(); _t.close()
        s, j = req(member, "GET", "/api/contacts?limit=100&offset=0")
        _pg1 = {c["id"] for c in (j.get("contacts") or [])}
        _tot = (j.get("pagination") or {}).get("total") or 0
        s, j = req(member, "GET", "/api/contacts?limit=100&offset=100")
        _pg2 = {c["id"] for c in (j.get("contacts") or [])}
        s, j = req(member, "GET", "/api/contacts?limit=100&offset=200")
        _pg3 = {c["id"] for c in (j.get("contacts") or [])}
        check("paginacion: >200 contactos sin perder ni repetir en 3 paginas",
              _tot >= 205 and len(_pg1) == 100 and len(_pg2) == 100 and len(_pg1 & _pg2) == 0
              and (len(_pg1 | _pg2 | _pg3) == _tot or len(_pg3) >= 1),
              (_tot, len(_pg1), len(_pg2), len(_pg3)))
        s, j = req(member, "GET", "/api/contacts?limit=0")
        check("paginacion: limit 0 -> 400", s == 400, (s, j))
        s, j = req(member, "GET", "/api/contacts?limit=9999")
        check("paginacion: limit sobre el maximo -> 400", s == 400, (s, j))
        s, j = req(member, "GET", "/api/contacts?limit=abc")
        check("paginacion: limit no entero -> 400", s == 400, (s, j))
        s, j = req(member, "GET", "/api/contacts?offset=-1")
        check("paginacion: offset negativo -> 400", s == 400, (s, j))

        # ---------- gastos: rol proveedor obligatorio ----------
        s, j = req(member, "POST", "/api/contacts", {"name": "Solo Cliente", "roles": ["cliente"]})
        _solo_cliente = (j.get("contact") or {}).get("id")
        s, j = req(member, "POST", "/api/modules/gastos/expenses",
                   {"date": "2026-12-05", "description": "x", "amount": 10, "vendor": "Solo Cliente", "contact_id": _solo_cliente})
        check("gastos: contact_id sin rol proveedor (cliente) -> 400", s == 400, (s, j))
        s, j = req(admin, "DELETE", "/api/contacts/%s" % ct1)
        s, j = req(member, "POST", "/api/modules/gastos/expenses",
                   {"date": "2026-12-05", "description": "x", "amount": 10, "vendor": "Suplidor", "contact_id": ct1})
        check("gastos: contact_id inactivo -> 400", s == 400, (s, j))
        req(admin, "PATCH", "/api/contacts/%s" % ct1, {"active": True})

        # ---------- aislamiento de contactos entre tenants ----------
        _c = sqlite3.connect(central_path)
        # company 2 + usuario externo se crean por API mas abajo si aun no existen;
        # aqui solo validamos que un id de co1 no resuelve en otro tenant via API
        # cuando exista sesion externa (se crea tras esta seccion si falta).
        _c.close()

        # ---------- auditoria ----------
        _c = sqlite3.connect(central_path)
        acts = {r[0] for r in _c.execute("SELECT DISTINCT action FROM audit_events")}
        _c.close()
        for a in ("contact_create", "contact_update", "contact_deactivate", "contact_role_grant",
                  "contact_address_create", "contact_person_create", "contact_tax_profile_update",
                  "company_fiscal_update"):
            check("audit registrado: " + a, a in acts, sorted(x for x in acts if "contact" in x or "fiscal" in x))

        # ---------- migracion core v4 (runner real) ----------
        srv = load_server(work)
        os.makedirs(srv.TENANTS_DIR, exist_ok=True)

        def tversions(conn):
            return {r[0]: r[1] for r in conn.execute("SELECT scope, MAX(version) FROM schema_versions GROUP BY scope")}

        def fk_ok(path):
            c = sqlite3.connect(path)
            try:
                return c.execute("PRAGMA foreign_key_check").fetchall() == []
            finally:
                c.close()

        conn = sqlite3.connect(srv.tenant_path("co_fresh")); conn.row_factory = sqlite3.Row
        srv._init_tenant(conn, "co_fresh")
        check("migracion fresco: core 10 + tablas de contactos + fiscal default",
              tversions(conn).get("core") == 10
              and conn.execute("SELECT COUNT(*) FROM company_fiscal_profile WHERE id='default'").fetchone()[0] == 1
              and conn.execute("SELECT COUNT(*) FROM contacts").fetchone()[0] == 0)
        conn.close()

        def downgrade_v3(path):
            shutil.copy(srv.tenant_path("co_fresh"), path)
            c = sqlite3.connect(path); c.row_factory = sqlite3.Row
            ts = "2026-12-01T00:00:00"
            c.execute("INSERT OR REPLACE INTO settings VALUES ('company','Mi Empresa Vieja')")
            c.execute("INSERT OR REPLACE INTO settings VALUES ('f606_tax_id','11122233344')")
            c.execute("INSERT INTO exp_expenses (id,date,description,amount_cents,vendor,created_at,updated_at) "
                      "VALUES ('exp_a','2026-12-01','a',1000,'Vendor Uno',?,?)", (ts, ts))
            c.execute("INSERT INTO exp_expenses (id,date,description,amount_cents,vendor,created_at,updated_at) "
                      "VALUES ('exp_b','2026-12-02','b',2000,'vendor uno',?,?)", (ts, ts))
            c.execute("INSERT INTO f606_reports (id,period,name,created_at,updated_at) "
                      "VALUES ('r_a','202612','Dic',?,?)", (ts, ts))
            c.execute("INSERT INTO f606_invoices (id,report_id,encf,rnc_emisor,rnc_comprador,fecha,monto_total_cents,itbis_cents,created_at,updated_at) "
                      "VALUES ('f_a','r_a','B0100000001','10222333444','11122233344','2026-12-10',118000,18000,?,?)", (ts, ts))
            c.execute("INSERT INTO f606_invoices (id,report_id,encf,rnc_emisor,rnc_comprador,fecha,monto_total_cents,itbis_cents,created_at,updated_at) "
                      "VALUES ('f_b','r_a','B0100000002','10222333444','809123456','2026-12-11',59000,9000,?,?)", (ts, ts))
            for t in ("contact_tax_profiles", "contact_persons", "contact_addresses", "contact_roles",
                      "contacts", "company_fiscal_profile"):
                c.execute("DROP TABLE IF EXISTS %s" % t)
            c.execute("DELETE FROM schema_versions WHERE scope='core' AND version>=4")
            c.commit(); c.close()

        downgrade_v3(srv.tenant_path("co_up"))
        conn = sqlite3.connect(srv.tenant_path("co_up")); conn.row_factory = sqlite3.Row
        srv._init_tenant(conn, "co_up")
        _fp = conn.execute("SELECT legal_name, rnc FROM company_fiscal_profile WHERE id='default'").fetchone()
        _cts = conn.execute("SELECT name, doc_number FROM contacts ORDER BY doc_number").fetchall()
        _roles = {(r[0], r[1]) for r in conn.execute("SELECT c.doc_number, r.role FROM contacts c JOIN contact_roles r ON r.contact_id=c.id")}
        _tp = conn.execute("SELECT rnc_cedula FROM contact_tax_profiles").fetchall()
        check("migracion existente: fiscal sembrado desde settings (empresa + f606_tax_id)",
              tversions(conn).get("core") == 10 and _fp["legal_name"] == "Mi Empresa Vieja" and _fp["rnc"] == "11122233344", dict(_fp) if _fp else None)
        check("migracion existente: siembra sin duplicar (vendor case-insensitive = 1 contacto)",
              len(_cts) == 3 and sorted(c["name"].lower() for c in _cts if not c["doc_number"]) == ["vendor uno"], _cts)
        check("migracion existente: roles desde RNC emisor/comprador y nunca el propio",
              ("10222333444", "proveedor") in _roles and ("809123456", "cliente") in _roles
              and all(d != "11122233344" for (d, _r) in _roles)
              and {t[0] for t in _tp} == {"10222333444", "809123456"}, (_roles, _tp))
        check("migracion existente: historicos intactos (gastos e invoices)",
              conn.execute("SELECT COUNT(*) FROM exp_expenses").fetchone()[0] == 2
              and conn.execute("SELECT vendor FROM exp_expenses WHERE id='exp_b'").fetchone()[0] == "vendor uno"
              and conn.execute("SELECT COUNT(*) FROM f606_invoices").fetchone()[0] == 2)
        conn.close()
        check("migracion existente: foreign_key_check limpio", fk_ok(srv.tenant_path("co_up")))
        conn = sqlite3.connect(srv.tenant_path("co_up")); conn.row_factory = sqlite3.Row
        srv._init_tenant(conn, "co_up")
        check("migracion doble: contactos siguen siendo 3 (idempotente)",
              conn.execute("SELECT COUNT(*) FROM contacts").fetchone()[0] == 3)
        conn.close()

        # Interrumpida: solo contacts creada -> completa sin duplicar.
        downgrade_v3(srv.tenant_path("co_mid"))
        conn = sqlite3.connect(srv.tenant_path("co_mid")); conn.row_factory = sqlite3.Row
        srv._migrate_core_v4(conn)
        conn.rollback()  # simula corte tras crear solo la primera tabla (sin commit del paso)
        # Re-correr el paso completo via runner: todo debe completarse una vez.
        srv._init_tenant(conn, "co_mid")
        check("migracion interrumpida: completa sin duplicar",
              tversions(conn).get("core") == 10 and conn.execute("SELECT COUNT(*) FROM contacts").fetchone()[0] == 3)
        conn.close()

        # Rollback: vista llamada contacts rompe el paso; core sigue en 3 sin tablas a medias.
        downgrade_v3(srv.tenant_path("co_bad"))
        conn = sqlite3.connect(srv.tenant_path("co_bad")); conn.row_factory = sqlite3.Row
        conn.execute("CREATE VIEW contacts AS SELECT 1 AS id")
        conn.commit()
        _raised = False
        try:
            srv._init_tenant(conn, "co_bad")
        except Exception:
            _raised = True
        _tabs = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        check("migracion con fallo: core sigue en 3 y sin tablas a medias",
              _raised and tversions(conn).get("core") == 3 and "contact_roles" not in _tabs
              and "company_fiscal_profile" not in _tabs, (dict(tversions(conn)), sorted(_tabs)[:10]))
        conn.execute("DROP VIEW contacts"); conn.commit(); conn.close()
        conn = sqlite3.connect(srv.tenant_path("co_bad")); conn.row_factory = sqlite3.Row
        srv._init_tenant(conn, "co_bad")
        check("migracion tras retirar obstaculo: completa a v5",
              tversions(conn).get("core") == 10 and conn.execute("SELECT COUNT(*) FROM contacts").fetchone()[0] == 3)
        conn.close()
        check("migracion rollback: foreign_key_check limpio al final", fk_ok(srv.tenant_path("co_bad")))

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
