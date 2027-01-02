#!/usr/bin/env python3
"""Contrato v11 de separacion Ventas / Facturacion / Finanzas / Contabilidad.

Cubre sobre una copia temporal aislada del ERP:
- Modulos independientes (Ventas, Facturacion, Finanzas, Contabilidad) y
  redirecciones legacy de Ventas sin duplicar operaciones.
- Migracion aditiva v10 -> v11 conservando facturas, pagos, movimientos y
  backfill de estados, representacion historica y cuentas financieras.
- Permisos granulares por ruta con overrides auditados y bypass admin.
- Descuento de linea/global autorizado, prorrateo deterministico y
  preservacion de base_discount_amount_cents.
- Representacion canonica erp.invoice.representation.v1 compartida y
  congelada al emitir, PDF backend y personalizacion de plantilla.
- Estados documental, fiscal y financiero independientes.
- Finanzas: cuentas, cobros, aplicaciones, anticipos, cartera, movimientos,
  reversiones auditadas y rechazo de sobrepago.
- Preferencias UI por usuario/empresa con filtro ui.*.
- Origenes de factura directo, pedido y entrega con cantidades pendientes.
- Contabilidad como shell de integracion sin asientos ni tablas duplicadas.

Uso:  python3 tests/sales_contract.py
"""
import hashlib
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
PORT = 18196
BASE = "http://127.0.0.1:%d/erp" % PORT
fails = []


def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else " :: " + str(extra)[:360]))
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
            raw_body = resp.read()
            for h in resp.headers.get_all("Set-Cookie") or []:
                kv = h.split(";")[0]
                if "=" in kv:
                    k, v = kv.split("=", 1)
                    jar[k.strip()] = v.strip()
            if raw:
                return resp.status, dict(resp.headers), raw_body
            txt = raw_body.decode("utf-8", "replace")
            try:
                j = json.loads(txt or "{}") if txt.lstrip().startswith(("{", "[")) else txt
            except Exception:
                j = txt
            return resp.status, j
    except urllib.error.HTTPError as e:
        raw_body = e.read()
        if raw:
            return e.code, dict(e.headers), raw_body
        txt = raw_body.decode("utf-8", "replace")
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


def audit_count(audit_db, action):
    c = sqlite3.connect(audit_db)
    try:
        return c.execute("SELECT COUNT(*) FROM audit_events WHERE action=?", (action,)).fetchone()[0]
    finally:
        c.close()


def wait_audit(audit_db, action, minimum=1, timeout=2.0):
    end = time.time() + timeout
    n = 0
    while time.time() < end:
        n = audit_count(audit_db, action)
        if n >= minimum:
            return n
        time.sleep(0.05)
    return n


def main():
    tmp = tempfile.mkdtemp(prefix="erp-sales-contract-")
    work = os.path.join(tmp, "erp")
    shutil.copytree(ROOT, work, ignore=shutil.ignore_patterns(
        ".git", "erp.db*", "uploads", "tenants", "__pycache__", "*.pyc", "backups"))
    env = dict(os.environ, PORT=str(PORT))
    proc = subprocess.Popen([sys.executable, "server.py"], cwd=work, env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    admin, member, member2 = {}, {}, {}
    co1 = mem_id = mem2_id = None
    db_path = None
    try:
        for _ in range(100):
            try:
                if req({}, "GET", "/api/health")[0] == 200:
                    break
            except Exception:
                pass
            time.sleep(0.15)
        else:
            check("arranque del servidor", False, "sin /api/health")
            return 1

        s, j = req(admin, "POST", "/api/setup", {"name": "Admin Contract", "username": "admin@contract.test",
                                                 "password": "admin12345", "company": "Contract SRL"})
        co1 = (j.get("user") or {}).get("company_id")
        check("setup admin", s == 201 and co1, (s, j))
        db_path = os.path.join(work, "tenants", co1 + ".db")
        audit_db = os.path.join(work, "erp.db")
        s, j = req(admin, "PUT", "/api/company/fiscal-profile", {
            "rnc": "101000007", "legal_name": "Contract SRL", "regime": "Credito fiscal",
            "email": "facturas@contract.do", "phone": "809-555-9911", "address": "Av. Principal 10"})
        check("perfil fiscal emisor", s == 200, (s, j))

        s, j = req(admin, "POST", "/api/users", {"name": "Miembro Uno", "username": "member@contract.test",
                                                 "password": "member123", "role": "member"})
        mem_id = _id(j, "user")
        s2, j2 = req(admin, "POST", "/api/users", {"name": "Miembro Dos", "username": "member2@contract.test",
                                                   "password": "member123", "role": "member"})
        mem2_id = _id(j2, "user")
        check("crear miembros para permisos y preferencias", s == 201 and s2 == 201 and mem_id and mem2_id, (s, j, s2, j2))
        for uid in (mem_id, mem2_id):
            req(admin, "POST", "/api/org/users/%s/branch-access" % uid, {"branch_id": "br_default"})
            req(admin, "POST", "/api/org/users/%s/warehouse-access" % uid, {"warehouse_id": "wh_default"})
        s, j = req(member, "POST", "/api/login", {"username": "member@contract.test", "password": "member123"})
        check("login miembro", s == 200, (s, j))
        s, j = req(member2, "POST", "/api/login", {"username": "member2@contract.test", "password": "member123"})
        check("login segundo miembro", s == 200, (s, j))

        s, j = req(admin, "POST", "/api/contacts", {
            "name": "Cliente Contract SA", "type": "company", "roles": ["cliente"],
            "doc_type": "rnc", "doc_number": "131234569", "email": "cliente@contract.do",
            "phone": "809-555-1010", "address": "Calle Cliente 5"})
        cli = _id(j, "contact")
        check("contacto cliente compartido", s == 201 and cli, (s, j))
        s, j = req(admin, "POST", "/api/products", {"name": "Producto Contract", "code": "CON-1", "unit_id": "uom_und"})
        prod = _id(j, "product")
        var = ((j.get("product") or {}).get("variants") or [{}])[0].get("id")
        s2, j2 = req(admin, "POST", "/api/products", {"name": "Servicio Contract", "code": "SRV-CON",
                                                      "type": "service", "unit_id": "uom_und"})
        prod_srv = _id(j2, "product")
        var_srv = ((j2.get("product") or {}).get("variants") or [{}])[0].get("id")
        check("productos compartidos", s == 201 and s2 == 201 and prod and var and prod_srv and var_srv, (s, j, s2, j2))
        s, j = req(admin, "POST", "/api/inventory/movements", {
            "variant_id": var, "warehouse_id": "wh_default", "movement_type": "in", "quantity": "100"})
        check("stock inicial para entregas", s == 201, (s, j))

        s, j = req(admin, "GET", "/api/sales/payment-methods")
        methods = j.get("payment_methods") or []
        pm_cash = next((m["id"] for m in methods if m.get("code") == "CASH"), None)
        pm_bank = next((m["id"] for m in methods if m.get("code") != "CASH"), None)
        check("metodos de pago semilla", s == 200 and pm_cash and pm_bank, (s, methods))

        s, j = req(admin, "POST", "/api/sales/fiscal-sequences", {
            "document_type": "B01", "prefix": "B01", "range_start": 1, "range_end": 100})
        seq_b01 = _id(j, "sequence")
        s2, j2 = req(admin, "POST", "/api/sales/fiscal-sequences", {
            "document_type": "NC", "prefix": "NC", "range_start": 1, "range_end": 50})
        seq_nc = _id(j2, "sequence")
        check("secuencias fiscales independientes B01/NC", s == 201 and s2 == 201 and seq_b01 and seq_nc, (s, j, s2, j2))

        # ---------------- modulos independientes y shell contable ----------------
        s, j = req(admin, "GET", "/api/modules")
        mods = {m.get("id"): m for m in (j.get("modules") or [])}
        check("cuatro modulos independientes registrados en orden",
              s == 200 and all(k in mods for k in ("ventas", "facturacion", "finanzas", "contabilidad"))
              and [mods[k].get("order") for k in ("ventas", "facturacion", "finanzas", "contabilidad")] == [24, 25, 26, 27],
              (s, sorted(mods.keys())))
        s, h = req(admin, "GET", "/api/health")
        check("health expone los modulos separados",
              s == 200 and all(k in (h.get("modules") or []) for k in ("ventas", "facturacion", "finanzas", "contabilidad")),
              h)
        icon512_hashes = {}
        for mid in ("ventas", "facturacion", "finanzas", "contabilidad"):
            st, hd, icon = req(admin, "GET", "/modules/%s/icon-512.png" % mid, raw=True)
            st2, hd2, icon192 = req(admin, "GET", "/modules/%s/icon-192.png" % mid, raw=True)
            dims512 = (int.from_bytes(icon[16:20], "big"), int.from_bytes(icon[20:24], "big")) if len(icon or b"") >= 24 else (0, 0)
            dims192 = (int.from_bytes(icon192[16:20], "big"), int.from_bytes(icon192[20:24], "big")) if len(icon192 or b"") >= 24 else (0, 0)
            icon512_hashes[mid] = hashlib.sha256(icon or b"").hexdigest()
            imod = mods.get(mid) or {}
            check("icono PNG valido de %s en 512 y 192 con dimensiones correctas" % mid,
                  st == 200 and st2 == 200
                  and "image/png" in (hd.get("Content-Type") or "") and "image/png" in (hd2.get("Content-Type") or "")
                  and (icon or b"")[:8] == b"\x89PNG\r\n\x1a\n" and (icon192 or b"")[:8] == b"\x89PNG\r\n\x1a\n"
                  and dims512 == (512, 512) and dims192 == (192, 192)
                  and ("/modules/%s/icon-512.png" % mid) in (imod.get("icon") or ""),
                  (mid, st, st2, hd.get("Content-Type"), len(icon or b""), dims512, dims192, imod.get("icon")))
        check("los cuatro modulos usan iconos 512 con contenido binario distinto",
              len(set(icon512_hashes.values())) == 4
              and all(icon512_hashes.values()), icon512_hashes)

        s, ventas_html = req(admin, "GET", "/modules/ventas/")
        check("Ventas: navegacion comercial sin Facturas/Cobros/Secuencias",
              s == 200 and isinstance(ventas_html, str)
              and all(k in ventas_html for k in ('data-tab-seg="resumen"', 'data-tab-seg="cotizaciones"',
                                                 'data-tab-seg="pedidos"', 'data-tab-seg="seguimiento"', 'id="btnMoreSections"'))
              and 'data-tab-seg="facturas"' not in ventas_html
              and 'data-tab-seg="cobros"' not in ventas_html
              and 'data-tab-seg="secuencias"' not in ventas_html,
              (s, ventas_html[:200] if isinstance(ventas_html, str) else ventas_html))
        s, fac_html = req(admin, "GET", "/modules/facturacion/")
        check("Facturacion: shell con Resumen/Facturas/Por facturar/Mas y FAB",
              s == 200 and isinstance(fac_html, str)
              and 'data-tab-seg="resumen"' in fac_html and 'data-tab-seg="facturas"' in fac_html
              and 'data-tab-seg="por-facturar"' in fac_html and 'id="fab"' in fac_html
              and 'sales-shared.js' in fac_html and 'kit-ds.js' in fac_html,
              s)
        s, fin_html = req(admin, "GET", "/modules/finanzas/")
        check("Finanzas: shell con cobros, cartera, anticipos, caja/bancos y Mas",
              s == 200 and isinstance(fin_html, str)
              and all(k in fin_html for k in ('data-tab-seg="cobros"', 'data-tab-seg="cartera"',
                                              'data-tab-seg="caja-bancos"', 'id="btnMoreSections"'))
              and 'sales-shared.js' in fin_html,
              s)
        s, con_html = req(admin, "GET", "/modules/contabilidad/")
        check("Contabilidad: shell con puntos de integracion y alcance declarado",
              s == 200 and isinstance(con_html, str)
              and "fuera del alcance" in con_html
              and all(k in con_html for k in ('data-integration="facturacion"', 'data-integration="finanzas"',
                                              'data-integration="ventas"', 'data-integration="compras"')),
              s)

        # ---------------- permisos granulares y overrides auditados ----------------
        s, j = req(admin, "GET", "/api/sales/me/permissions")
        admin_perms = j.get("permissions") or []
        catalog = {p["permission"] for p in (j.get("catalog") or [])}
        required_perms = {
            "sales.invoices.discount.apply", "sales.invoices.discount.special",
            "sales.invoices.download", "sales.invoices.void", "sales.fiscal_sequences.manage",
            "sales.credit_notes.issue", "sales.credit_notes.void", "sales.permissions.manage",
            "sales.finance.accounts.manage", "sales.payments.void", "sales.history.view"}
        check("catalogo granular incluye permisos independientes y admin tiene bypass total",
              s == 200 and j.get("is_admin") and required_perms <= set(admin_perms) and required_perms <= catalog,
              (s, sorted(required_perms - set(admin_perms)), sorted(required_perms - catalog)))

        s, j = req(member, "GET", "/api/sales/me/permissions")
        mp = set(j.get("permissions") or [])
        check("member conserva defaults compatibles sin permisos especiales",
              s == 200 and not j.get("is_admin")
              and {"sales.invoices.view", "sales.invoices.manage", "sales.invoices.issue",
                   "sales.invoices.discount.apply", "sales.invoices.download", "sales.history.view",
                   "sales.finance.view", "sales.payments.post"} <= mp
              and not ({"sales.invoices.discount.special", "sales.invoices.void",
                        "sales.invoices.fiscal_status", "sales.fiscal_sequences.manage",
                        "sales.permissions.manage", "sales.finance.accounts.manage",
                        "sales.payments.void"} & mp),
              (s, sorted(mp)))

        s, j = req(member, "POST", "/api/sales/fiscal-sequences", {
            "document_type": "B02", "prefix": "B02", "range_start": 1, "range_end": 20})
        check("member sin sales.fiscal_sequences.manage no crea secuencias -> 403", s == 403, (s, j))
        s, j = req(member, "GET", "/api/sales/fiscal-sequences")
        check("member con sales.fiscal_documents.view consulta secuencias -> 200", s == 200, (s, j))
        s, j = req(member, "PATCH", "/api/sales/permissions/" + mem_id, {
            "sales.invoices.discount.special": True, "sales.quotes.manage": False,
            "sales.history.view": False, "sales.invoices.download": False, "sales.payments.void": True})
        check("solo admin/permiso gestiona overrides; member no -> 403", s == 403, (s, j))
        s, j = req(admin, "PATCH", "/api/sales/permissions/" + mem_id, {
            "sales.invoices.discount.special": True, "sales.quotes.manage": False,
            "sales.history.view": False, "sales.invoices.download": False, "sales.payments.void": True})
        check("admin aplica overrides granulares auditados",
              s == 200 and any(o["permission"] == "sales.invoices.discount.special" and o["allowed"]
                               for o in (j.get("overrides") or []))
              and wait_audit(audit_db, "sales.permissions_update") >= 1, (s, j))
        s, j = req(member, "GET", "/api/sales/me/permissions")
        mp2 = set(j.get("permissions") or [])
        check("override por usuario se refleja en /me/permissions",
              s == 200 and "sales.invoices.discount.special" in mp2 and "sales.payments.void" in mp2
              and "sales.quotes.manage" not in mp2 and "sales.history.view" not in mp2
              and "sales.invoices.download" not in mp2, (s, sorted(mp2)))
        s, j = req(member, "POST", "/api/sales/quotes", {
            "contact_id": cli, "lines": [{"product_id": prod, "variant_id": var, "quantity": "1",
                                          "unit_price": 1000, "tax_rate": "0"}]})
        check("override denegado bloquea cotizacion -> 403", s == 403 and j.get("code") == "permission_denied", (s, j))
        s, j = req(member, "GET", "/api/sales/customers/%s/history" % cli)
        check("override denegado bloquea historial de cliente -> 403", s == 403 and j.get("code") == "permission_denied", (s, j))
        check("denegaciones registran auditoria sales.permission_denied",
              wait_audit(audit_db, "sales.permission_denied", 2) >= 2, audit_count(audit_db, "sales.permission_denied"))

        s, j = req(admin, "PATCH", "/api/sales/permissions/" + mem_id, {
            "sales.invoices.discount.special": None, "sales.quotes.manage": None,
            "sales.history.view": None, "sales.invoices.download": None, "sales.payments.void": None})
        check("admin restaura overrides a defaults", s == 200, (s, j))

        # ---------------- descuentos autorizados y prorrateo global ----------------
        line_disc = {"product_id": prod, "variant_id": var, "quantity": "2", "unit_price": 10000,
                     "discount_amount": 1000, "tax_rate": "0.18"}
        line_srv = {"product_id": prod_srv, "variant_id": var_srv, "quantity": "1", "unit_price": 5000,
                    "tax_rate": "0.18"}
        s, j = req(admin, "POST", "/api/sales/invoices", {
            "contact_id": cli, "branch_id": "br_default", "global_discount": 2400,
            "lines": [line_disc, line_srv]})
        inv_disc = _id(j, "invoice")
        invd = j.get("invoice") or {}
        dlines = invd.get("lines") or []
        check("descuento global prorrateado deterministico con base de linea preservada",
              s == 201 and inv_disc and invd.get("subtotal_cents") == 25000
              and invd.get("discount_total_cents") == 3400 and invd.get("global_discount_cents") == 2400
              and invd.get("tax_total_cents") == 3888 and invd.get("grand_total_cents") == 25488
              and len(dlines) == 2
              and dlines[0].get("base_discount_amount_cents") == 1000
              and dlines[0].get("discount_amount_cents") == 2900
              and dlines[0].get("line_total_cents") == 20178
              and dlines[1].get("base_discount_amount_cents") == 0
              and dlines[1].get("discount_amount_cents") == 500
              and dlines[1].get("line_total_cents") == 5310, (s, invd))
        s, j = req(admin, "PATCH", "/api/sales/invoices/" + inv_disc, {
            "global_discount": 1000})
        upd = j.get("invoice") or {}
        check("editar descuento global recalcula lineas e impuestos sin perder base de linea",
              s == 200 and upd.get("global_discount_cents") == 1000
              and upd.get("discount_total_cents") == 2000 and upd.get("tax_total_cents") == 4140
              and upd.get("grand_total_cents") == 27140
              and (upd.get("lines") or [{}])[0].get("base_discount_amount_cents") == 1000
              and (upd.get("lines") or [{}])[0].get("discount_amount_cents") == 1792
              and (upd.get("lines") or [{}])[1].get("discount_amount_cents") == 208, (s, upd))
        s, j = req(admin, "PATCH", "/api/sales/invoices/" + inv_disc, {"global_discount": 999999})
        check("descuento global mayor al subtotal -> 400", s == 400 and j.get("code") == "global_discount_exceeds_subtotal", (s, j))

        s, j = req(member, "POST", "/api/sales/invoices", {
            "contact_id": cli, "branch_id": "br_default", "lines": [line_disc]})
        check("member con discount.apply crea factura con descuento de linea", s == 201, (s, j))
        s, j = req(member, "POST", "/api/sales/invoices", {
            "contact_id": cli, "branch_id": "br_default", "global_discount": 100, "lines": [line_srv]})
        check("member sin special no aplica descuento global -> 403", s == 403 and j.get("code") == "permission_denied", (s, j))
        s, j = req(member, "POST", "/api/sales/invoices", {
            "contact_id": cli, "branch_id": "br_default", "global_discount": 100, "lines": [line_srv]})
        # sigue denegado mientras no se concede override; ya validado arriba
        s, j = req(admin, "PATCH", "/api/sales/permissions/" + mem_id, {"sales.invoices.discount.special": True})
        s, j = req(member, "POST", "/api/sales/invoices", {
            "contact_id": cli, "branch_id": "br_default", "global_discount": 100, "lines": [line_srv]})
        check("override sales.invoices.discount.special habilita descuento global", s == 201, (s, j))
        s, j = req(admin, "PATCH", "/api/sales/permissions/" + mem_id, {
            "sales.invoices.discount.special": None, "sales.quotes.manage": None,
            "sales.history.view": None, "sales.invoices.download": None, "sales.payments.void": None})
        s, j = req(member, "GET", "/api/sales/me/permissions")
        mp3 = set(j.get("permissions") or [])
        check("quitar overrides restaura defaults de member",
              s == 200 and "sales.quotes.manage" in mp3 and "sales.history.view" in mp3
              and "sales.invoices.download" in mp3 and "sales.invoices.discount.special" not in mp3
              and "sales.payments.void" not in mp3, (s, sorted(mp3)))

        # ---------------- representacion canonica, historial congelado y PDF ----------------
        s, j = req(admin, "PATCH", "/api/sales/billing-settings", {
            "template": "modern", "color": "#123456", "show_logo": True,
            "footer": "Pie historico Contract", "contact": "contacto@contract.do",
            "terms": "Pago a 30 dias"})
        check("configuracion de plantilla y personalizacion empresarial", s == 200
              and (j.get("settings") or {}).get("template") == "modern"
              and (j.get("settings") or {}).get("color") == "#123456"
              and ((j.get("settings") or {}).get("issuer") or {}).get("legal_name") == "Contract SRL", (s, j))

        s, j = req(admin, "POST", "/api/sales/invoices", {
            "contact_id": cli, "branch_id": "br_default", "template_key": "modern",
            "commercial_reference": "REF-CONTRACT", "payment_terms": "Credito 30 dias",
            "notes": "Factura de contrato", "lines": [
                {"product_id": prod, "variant_id": var, "quantity": "2", "unit_price": 10000, "tax_rate": "0.18"}]})
        inv_rep = _id(j, "invoice")
        inv = j.get("invoice") or {}
        check("borrador: estados documental/fiscal/financiero separados",
              s == 201 and inv.get("document_status") == "draft"
              and inv.get("fiscal_status") == "not_applicable"
              and inv.get("financial_status") == "not_applicable", (s, inv))
        s, rep_draft = req(admin, "GET", "/api/sales/invoices/%s/representation?template=minimal" % inv_rep)
        rpd = rep_draft.get("representation") or {}
        check("vista previa de borrador usa representacion canonica y permite plantilla de vista",
              s == 200 and rpd.get("schema") == "erp.invoice.representation.v1"
              and rpd.get("immutable") is False and rpd.get("template") == "minimal"
              and rpd.get("branding", {}).get("color") == "#123456"
              and rpd.get("issuer", {}).get("legal_name") == "Contract SRL"
              and rpd.get("customer", {}).get("name") == "Cliente Contract SA"
              and len(rpd.get("lines") or []) == 1, (s, rpd))

        s, j = req(member, "POST", "/api/sales/invoices/%s/issue" % inv_rep, {
            "fiscal_sequence_id": seq_b01, "idempotency_key": "contract-issue-1"})
        inv_iss = j.get("invoice") or {}
        check("emitir con secuencia fija estado fiscal pendiente y financiero impagado",
              s == 200 and inv_iss.get("document_status") == "issued"
              and inv_iss.get("fiscal_status") == "pending"
              and inv_iss.get("financial_status") == "unpaid"
              and inv_iss.get("fiscal_document_number") == "B011"
              and inv_iss.get("has_representation_snapshot") is True, (s, inv_iss))

        s, rep1 = req(admin, "GET", "/api/sales/invoices/%s/representation" % inv_rep)
        rep1 = rep1.get("representation") or {}
        check("factura emitida congela representacion historica",
              s == 200 and rep1.get("schema") == "erp.invoice.representation.v1"
              and rep1.get("immutable") is True and rep1.get("document_status") == "issued"
              and rep1.get("template") == "modern"
              and rep1.get("branding", {}).get("footer") == "Pie historico Contract"
              and rep1.get("invoice", {}).get("number") == inv_iss.get("number")
              and rep1.get("invoice", {}).get("commercial_reference") == "REF-CONTRACT"
              and rep1.get("invoice", {}).get("fiscal_document_number") == "B011"
              and rep1.get("fiscal", {}).get("status") == "pending"
              and rep1.get("totals", {}).get("grand_total_cents") == 23600, (s, rep1))
        s, rep_override = req(admin, "GET", "/api/sales/invoices/%s/representation?template=minimal" % inv_rep)
        check("representacion emitida ignora cambio de plantilla en consulta",
              s == 200 and (rep_override.get("representation") or {}) == rep1, (s, rep_override))
        s, j = req(admin, "PATCH", "/api/sales/billing-settings", {
            "template": "minimal", "color": "#abcdef", "footer": "Pie nuevo posterior",
            "contact": "nuevo@contract.do"})
        check("cambio posterior de plantilla/color/pie se guarda", s == 200 and (j.get("settings") or {}).get("template") == "minimal", (s, j))
        s, rep2 = req(admin, "GET", "/api/sales/invoices/%s/representation" % inv_rep)
        check("cambio posterior de plantilla/logo/color/pie no altera factura emitida",
              s == 200 and (rep2.get("representation") or {}) == rep1, (s, rep2))

        s, hdrs, pdf = req(admin, "GET", "/api/sales/invoices/%s/pdf" % inv_rep, raw=True)
        check("PDF backend generado desde la representacion canonica congelada",
              s == 200 and pdf[:5] == b"%PDF-" and (hdrs.get("Content-Type") or "").startswith("application/pdf")
              and "no-store" in (hdrs.get("Cache-Control") or "")
              and b"Contract SRL" in pdf and inv_iss.get("number", "").encode() in pdf
              and b"Cliente Contract SA" in pdf and b"Pie historico Contract" in pdf
              and b"Pie nuevo posterior" not in pdf and b"TOTAL: RD$ 236.00" in pdf,
              (s, hdrs.get("Content-Type"), len(pdf or b""), (pdf or b"")[:80]))
        check("descarga PDF auditada para factura emitida", wait_audit(audit_db, "sales.invoice_download") >= 1)

        s, _hd, pdf_draft = req(admin, "GET", "/api/sales/invoices/%s/pdf" % inv_disc, raw=True)
        check("PDF de borrador marca BORRADOR y usa plantilla vigente",
              s == 200 and b"BORRADOR - no constituye comprobante fiscal emitido" in pdf_draft
              and b"Contract SRL" in pdf_draft and b"Pie nuevo posterior" in pdf_draft,
              (s, len(pdf_draft or b""), (pdf_draft or b"")[-300:]))

        s, j = req(admin, "PATCH", "/api/sales/invoices/" + inv_rep, {"notes": "hack"})
        check("factura emitida inmutable: PATCH -> 409", s == 409 and j.get("code") == "immutable", (s, j))
        s, j = req(admin, "DELETE", "/api/sales/invoices/" + inv_rep)
        check("factura emitida inmutable: DELETE -> 409", s == 409 and j.get("code") == "immutable", (s, j))

        # ---------------- estados fiscal y financiero ----------------
        s, j = req(admin, "POST", "/api/sales/invoices/%s/fiscal-status" % inv_rep, {
            "status": "accepted", "reason": "integracion de prueba"})
        invf = j.get("invoice") or {}
        check("estado fiscal se actualiza como integracion sin alterar documental/financiero",
              s == 200 and invf.get("fiscal_status") == "accepted"
              and invf.get("document_status") == "issued"
              and invf.get("financial_status") == "unpaid" and invf.get("balance_due_cents") == 23600, (s, invf))
        s, j = req(admin, "POST", "/api/sales/invoices/%s/fiscal-status" % inv_rep, {"status": "invalido"})
        check("estado fiscal invalido -> 400", s == 400, (s, j))
        s, j = req(member, "POST", "/api/sales/invoices/%s/fiscal-status" % inv_rep, {"status": "accepted"})
        check("member sin sales.invoices.fiscal_status no actualiza estado fiscal -> 403", s == 403, (s, j))

        # ---------------- finanzas: cuentas, cobros, aplicaciones, anticipos, sobrepago y reversiones ----------------
        s, j = req(admin, "GET", "/api/sales/finance/accounts")
        accts = {a["id"]: a for a in (j.get("accounts") or [])}
        check("cuentas financieras base sembradas fa_cash/fa_bank",
              s == 200 and "fa_cash" in accts and "fa_bank" in accts
              and accts["fa_cash"]["type"] == "cash" and accts["fa_bank"]["type"] == "bank"
              and accts["fa_cash"]["active"] and accts["fa_bank"]["active"], (s, j))
        s, j = req(member, "POST", "/api/sales/finance/accounts", {"name": "Caja No Permitida", "type": "cash"})
        check("member sin accounts.manage no crea cuenta -> 403", s == 403, (s, j))
        s, j = req(admin, "POST", "/api/sales/finance/accounts", {"name": "Caja Contract", "type": "cash"})
        acc_cash2 = _id(j, "account")
        check("admin crea cuenta de caja/banco", s == 201 and acc_cash2, (s, j))
        s, j = req(admin, "GET", "/api/sales/finance/accounts")
        check("cuenta nueva listada", s == 200 and any(a["id"] == acc_cash2 for a in (j.get("accounts") or [])), (s, j))

        s, j = req(admin, "POST", "/api/sales/payments", {
            "contact_id": cli, "payment_method_id": pm_cash, "amount": 1000, "account_id": "fa_nope"})
        check("cuenta financiera inexistente -> 404", s == 404, (s, j))

        # cobro parcial aplicado: banco por defecto para metodo no efectivo
        s, j = req(member, "POST", "/api/sales/payments", {
            "contact_id": cli, "payment_method_id": pm_bank, "amount": 10000,
            "reference": "TRANSF-1", "post": True, "idempotency_key": "contract-pay-1",
            "allocations": [{"invoice_id": inv_rep, "amount": 10000}]})
        pay1 = _id(j, "payment")
        p1 = j.get("payment") or {}
        ftx1 = p1.get("financial_transaction") or {}
        check("cobro parcial contabilizado con cuenta bancaria y transaccion unica",
              s == 201 and pay1 and p1.get("status") == "posted"
              and p1.get("account_id") == "fa_bank"
              and ftx1.get("account_id") == "fa_bank"
              and ftx1.get("amount_cents") == 10000 and ftx1.get("direction") == "in"
              and ftx1.get("status") == "posted"
              and len(p1.get("allocations") or []) == 1
              and (p1.get("allocations") or [{}])[0].get("amount_cents") == 10000, (s, p1))
        s, j = req(admin, "GET", "/api/sales/invoices/" + inv_rep)
        inv_pay = j.get("invoice") or {}
        check("estado financiero derivado de asignaciones: partially_paid",
              s == 200 and inv_pay.get("financial_status") == "partially_paid"
              and inv_pay.get("paid_total_cents") == 10000
              and inv_pay.get("balance_due_cents") == 13600
              and inv_pay.get("document_status") == "issued", (s, inv_pay))

        # sobrepago: pago con aplicacion mayor al saldo -> 409 y no persiste pago
        s, j = req(admin, "GET", "/api/sales/payments?limit=200")
        count_before = len(j.get("payments") or [])
        s, j = req(admin, "POST", "/api/sales/payments", {
            "contact_id": cli, "payment_method_id": pm_cash, "amount": 20000,
            "post": True, "idempotency_key": "contract-overpay",
            "allocations": [{"invoice_id": inv_rep, "amount": 20000}]})
        s2, j2 = req(admin, "GET", "/api/sales/payments?limit=200")
        check("sobrepago rechazado -> 409 allocation_exceeds_balance sin crear pago",
              s == 409 and j.get("code") == "allocation_exceeds_balance"
              and len(j2.get("payments") or []) == count_before, (s, j, len(j2.get("payments") or []), count_before))

        # anticipo contabilizado sin aplicar (efectivo -> caja) y aplicacion posterior
        s, j = req(admin, "POST", "/api/sales/payments", {
            "contact_id": cli, "payment_method_id": pm_cash, "amount": 20000,
            "reference": "ANTICIPO-1", "post": True, "idempotency_key": "contract-adv-1"})
        pay_adv = _id(j, "payment")
        pa = j.get("payment") or {}
        check("anticipo contabilizado sin aplicaciones usa caja por defecto",
              s == 201 and pay_adv and pa.get("status") == "posted" and pa.get("account_id") == "fa_cash"
              and pa.get("allocations") == [] and pa.get("unapplied_cents") == 20000, (s, pa))
        s, j = req(admin, "GET", "/api/sales/finance/advances")
        check("anticipo disponible aparece en cartera de anticipos",
              s == 200 and any(x["id"] == pay_adv and x.get("unapplied_cents") == 20000
                               for x in (j.get("advances") or []))
              and (j.get("total_available_cents") or 0) >= 20000, (s, j))
        s, j = req(admin, "POST", "/api/sales/payment-allocations", {
            "payment_id": pay_adv, "invoice_id": inv_rep, "amount": 20000})
        check("aplicacion mayor al saldo de factura rechazada -> 409", s == 409 and j.get("code") == "allocation_exceeds_balance", (s, j))
        s, j = req(admin, "POST", "/api/sales/payment-allocations", {
            "payment_id": pay_adv, "invoice_id": inv_rep, "amount": 5000})
        check("aplicacion parcial de anticipo permitida",
              s == 201 and (j.get("payment") or {}).get("allocated_cents") == 5000
              and (j.get("payment") or {}).get("unapplied_cents") == 15000, (s, j))
        s, j = req(admin, "GET", "/api/sales/invoices/" + inv_rep)
        inv_pay2 = j.get("invoice") or {}
        check("factura refleja pagos aplicados de cobro y anticipo",
              s == 200 and inv_pay2.get("paid_total_cents") == 15000
              and inv_pay2.get("balance_due_cents") == 8600
              and inv_pay2.get("financial_status") == "partially_paid", (s, inv_pay2))
        s, j = req(admin, "POST", "/api/sales/payment-allocations", {
            "payment_id": pay_adv, "invoice_id": inv_rep, "amount": 9000})
        check("aplicacion excede saldo restante -> 409", s == 409 and j.get("code") == "allocation_exceeds_balance", (s, j))
        s, j = req(admin, "POST", "/api/sales/payment-allocations", {
            "payment_id": pay_adv, "invoice_id": inv_rep, "amount": 8600})
        check("aplicacion final salda factura y estado paid",
              s == 201 and (j.get("payment") or {}).get("unapplied_cents") == 6400, (s, j))
        s, j = req(admin, "GET", "/api/sales/invoices/" + inv_rep)
        check("factura paid con saldo cero derivado de Finanzas",
              s == 200 and (j.get("invoice") or {}).get("financial_status") == "paid"
              and (j.get("invoice") or {}).get("balance_due_cents") == 0
              and (j.get("invoice") or {}).get("paid_total_cents") == 23600, (s, j))
        s, j = req(admin, "POST", "/api/sales/payment-allocations", {
            "payment_id": pay_adv, "invoice_id": inv_rep, "amount": 1})
        check("aplicar a factura pagada -> 409 sin sobrepago", s == 409, (s, j))

        # resumen financiero y cartera
        s, j = req(admin, "GET", "/api/sales/finance/summary")
        check("resumen financiero expone cartera, vencidos, pendientes fiscales y cuentas",
              s == 200 and "receivables_total_cents" in j and "open_invoices" in j
              and "overdue_total_cents" in j and "overdue_invoices" in j
              and "fiscal_pending_count" in j
              and any(a["id"] == "fa_bank" and a.get("balance_in_cents", 0) >= 10000 for a in (j.get("accounts") or []))
              and (j.get("payables_integration") == "purchases_pending"), (s, j))
        s, j = req(admin, "GET", "/api/sales/finance/receivables?limit=200")
        check("cartera por cobrar expone items con saldo y moneda",
              s == 200 and "receivables" in j and "total_balance_cents" in j, (s, j))
        s, j = req(admin, "GET", "/api/sales/finance/payables")
        check("cuentas por pagar queda como integracion pendiente",
              s == 200 and j.get("payables") == [] and (j.get("integration") or {}).get("status") == "pending", (s, j))

        # movimientos de caja/banco y reversiones auditadas
        s, j = req(admin, "GET", "/api/sales/finance/transactions?limit=200")
        txs = j.get("transactions") or []
        check("movimientos financieros consultables con cuenta y estado",
              s == 200 and any(t.get("source_id") == pay1 and t.get("account_id") == "fa_bank" for t in txs)
              and any(t.get("source_id") == pay_adv and t.get("account_id") == "fa_cash" for t in txs), (s, txs[:2]))
        s, j = req(member, "POST", "/api/sales/payments/%s/void" % pay1, {"reason": "no permitido aun"})
        check("member sin sales.payments.void no anula cobro -> 403", s == 403, (s, j))
        s, j = req(admin, "PATCH", "/api/sales/permissions/" + mem_id, {"sales.payments.void": True})
        s, j = req(admin, "POST", "/api/sales/payments/%s/void" % pay1, {"reason": "reversion de contrato"})
        pv = j.get("payment") or {}
        check("anulacion de cobro genera reversion auditada y anula transaccion",
              s == 200 and pv.get("status") == "voided" and pv.get("void_reason") == "reversion de contrato"
              and (pv.get("financial_transaction") or {}).get("status") == "voided"
              and wait_audit(audit_db, "sales.payment_void") >= 1, (s, pv))
        s, j = req(admin, "GET", "/api/sales/invoices/" + inv_rep)
        check("reversion restaura saldo de la factura y estado financiero",
              s == 200 and (j.get("invoice") or {}).get("paid_total_cents") == 13600
              and (j.get("invoice") or {}).get("balance_due_cents") == 10000
              and (j.get("invoice") or {}).get("financial_status") == "partially_paid", (s, j))
        s, j = req(admin, "GET", "/api/sales/finance/reversals")
        revs = j.get("reversals") or []
        check("listado de reversiones incluye motivo, usuario y cuenta",
              s == 200 and any(r.get("payment_id") == pay1 and r.get("void_reason") == "reversion de contrato"
                               and r.get("voided_by") for r in revs), (s, revs))
        s, j = req(admin, "GET", "/api/sales/finance/reversals")
        check("cobro anulado ya no figura como reversible",
              s == 200 and not any(x.get("id") == pay1 for x in (j.get("reversible_payments") or [])), (s, j))
        s, j = req(admin, "GET", "/api/sales/finance/transactions?limit=200&status=voided")
        check("movimientos filtran por estado voided",
              s == 200 and all(t.get("status") == "voided" for t in (j.get("transactions") or []))
              and any(t.get("source_id") == pay1 for t in (j.get("transactions") or [])), (s, j))

        # ---------------- notas de credito: estado fiscal y saldo financiero ----------------
        s, j = req(admin, "POST", "/api/sales/invoices", {
            "contact_id": cli, "branch_id": "br_default", "lines": [
                {"product_id": prod, "variant_id": var, "quantity": "2", "unit_price": 10000, "tax_rate": "0.18"}]})
        inv_cn_src = _id(j, "invoice")
        req(admin, "POST", "/api/sales/invoices/%s/issue" % inv_cn_src, {
            "fiscal_sequence_id": seq_b01, "idempotency_key": "contract-cn-invoice-issue"})
        s, j = req(admin, "GET", "/api/sales/invoices/" + inv_cn_src)
        inv_line = ((j.get("invoice") or {}).get("lines") or [{}])[0]
        s, j = req(admin, "POST", "/api/sales/credit-notes", {
            "invoice_id": inv_cn_src, "reason": "Ajuste de contrato", "issue_date": "2026-01-02",
            "lines": [{"invoice_line_id": inv_line.get("id"), "quantity": "0.5"}]})
        cn_id = _id(j, "credit_note")
        check("nota de credito borrador no modifica saldo financiero", s == 201 and cn_id, (s, j))
        s, j = req(member, "POST", "/api/sales/credit-notes/%s/issue" % cn_id, {
            "issue_date": "2026-01-02", "fiscal_sequence_id": seq_nc, "idempotency_key": "contract-cn-1"})
        cnd = j.get("credit_note") or {}
        check("nota de credito emitida con secuencia fiscal pendiente y credito aplicado",
              s == 200 and cnd.get("status") == "issued" and cnd.get("fiscal_status") == "pending"
              and cnd.get("fiscal_document_number") == "NC1" and cnd.get("grand_total_cents") == 5900, (s, cnd))
        s, j = req(admin, "GET", "/api/sales/invoices/" + inv_cn_src)
        inv_cn = j.get("invoice") or {}
        check("factura refleja credito y saldo financiero derivado",
              s == 200 and inv_cn.get("credited_total_cents") == 5900
              and inv_cn.get("balance_due_cents") == 17700
              and inv_cn.get("financial_status") == "unpaid", (s, inv_cn))

        # anulacion de factura sin pagos/creditos -> estados documental/fiscal/financiero
        s, j = req(admin, "POST", "/api/sales/invoices", {
            "contact_id": cli, "branch_id": "br_default", "lines": [
                {"product_id": prod, "variant_id": var, "quantity": "1", "unit_price": 1000, "tax_rate": "0"}]})
        inv_void = _id(j, "invoice")
        req(admin, "POST", "/api/sales/invoices/%s/issue" % inv_void, {
            "fiscal_sequence_id": seq_b01, "idempotency_key": "contract-void-issue"})
        s, j = req(member, "POST", "/api/sales/invoices/%s/void" % inv_void, {"reason": "no permitido"})
        check("member sin sales.invoices.void no anula factura -> 403", s == 403, (s, j))
        s, j = req(admin, "POST", "/api/sales/invoices/%s/void" % inv_void, {"reason": "duplicada"})
        invv = j.get("invoice") or {}
        invv_fin = invv.get("financial") or {}
        check("anulacion de factura separa documental voided, fiscal cancelled y financiero voided sin saldo",
              s == 200 and invv.get("document_status") == "voided"
              and invv.get("fiscal_status") == "cancelled"
              and invv.get("financial_status") == "voided"
              and invv.get("balance_due_cents") == 0, (s, invv))
        s, j = req(admin, "GET", "/api/sales/finance/receivables?limit=200")
        check("factura anulada no figura en cartera por cobrar",
              s == 200 and not any(x.get("id") == inv_void for x in (j.get("receivables") or [])), (s, j))

        # ---------------- preferencias UI por usuario/empresa ----------------
        s, j = req(admin, "GET", "/api/prefs")
        check("preferencias inician vacias", s == 200 and j.get("prefs") == {}, (s, j))
        s, j = req(admin, "PATCH", "/api/prefs", {"prefs": {
            "ui.facturacion.invoices.view": "table", "ui.finanzas.tab": "cobros",
            "ui.boolean": True, "no.ui": "oculta"}})
        check("preferencias UI se persisten por usuario", s == 200 and j.get("ok") is True, (s, j))
        s, j = req(admin, "GET", "/api/prefs")
        prefs = j.get("prefs") or {}
        check("GET /api/prefs devuelve solo claves ui.* con tipos preservados",
              s == 200 and prefs.get("ui.facturacion.invoices.view") == "table"
              and prefs.get("ui.finanzas.tab") == "cobros" and prefs.get("ui.boolean") is True
              and "no.ui" not in prefs, (s, prefs))
        s, j = req(member, "GET", "/api/prefs")
        check("preferencias aisladas por usuario", s == 200 and j.get("prefs") == {}, (s, j))
        s, j = req(member, "PATCH", "/api/prefs", {"ui.facturacion.invoices.view": "cards"})
        s, j = req(admin, "GET", "/api/prefs")
        check("preferencia de otro usuario no pisa la propia",
              s == 200 and (j.get("prefs") or {}).get("ui.facturacion.invoices.view") == "table", (s, j))
        s, j = req(admin, "PATCH", "/api/prefs", {"prefs": {"ui.grande": "x" * 4100}})
        check("preferencia demasiado grande -> 400", s == 400, (s, j))
        s, j = req(admin, "PATCH", "/api/prefs", {"prefs": ["no", "objeto"]})
        check("preferencias con forma invalida -> 400", s == 400, (s, j))

        # ---------------- origenes: pedido y entrega con cantidades pendientes ----------------
        s, j = req(admin, "POST", "/api/sales/orders", {
            "contact_id": cli, "branch_id": "br_default", "lines": [
                {"product_id": prod, "variant_id": var, "quantity": "5", "unit_price": 10000, "tax_rate": "0.18"}]})
        order_id = _id(j, "order")
        order_line = ((j.get("order") or {}).get("lines") or [{}])[0].get("id")
        req(admin, "POST", "/api/sales/orders/%s/confirm" % order_id, {"idempotency_key": "contract-o-conf"})
        s, j = req(admin, "POST", "/api/sales/orders/%s/dispatch" % order_id, {
            "warehouse_id": "wh_default", "idempotency_key": "contract-disp-1",
            "lines": [{"order_line_id": order_line, "quantity": "3"}]})
        dispatch_id = _id(j, "dispatch")
        dispatch_line = ((j.get("dispatch") or {}).get("lines") or [{}])[0].get("id")
        check("pedido confirmado y entrega parcial creada sobre inventario",
              s == 201 and order_id and order_line and dispatch_id and dispatch_line, (s, j))
        s, j = req(admin, "GET", "/api/sales/pending-billing?source=order")
        order_pending = next((x for x in (j.get("items") or []) if x.get("source_id") == order_id), None)
        s2, j2 = req(admin, "GET", "/api/sales/pending-billing?source=delivery")
        del_pending = next((x for x in (j2.get("items") or []) if x.get("source_id") == dispatch_id), None)
        check("por facturar lista pedido (5) y entrega (3) con cantidades pendientes",
              s == 200 and s2 == 200 and order_pending and del_pending
              and order_pending.get("lines") and del_pending.get("lines")
              and del_pending.get("lines")[0].get("quantity_pending") in ("3", 3), (s, j, s2, j2))

        s, j = req(admin, "POST", "/api/sales/invoices", {
            "sales_dispatch_id": dispatch_id, "issue_date": "2026-01-02",
            "fiscal_sequence_id": seq_b01, "template_key": "modern"})
        inv_del = _id(j, "invoice")
        inv_del_d = j.get("invoice") or {}
        check("factura desde entrega enlaza linea de despacho y toma cantidades pendientes",
              s == 201 and inv_del and inv_del_d.get("sales_dispatch_id") == dispatch_id
              and inv_del_d.get("sales_order_id") == order_id
              and inv_del_d.get("grand_total_cents") == 35400
              and (inv_del_d.get("lines") or [{}])[0].get("sales_dispatch_line_id") == dispatch_line
              and (inv_del_d.get("lines") or [{}])[0].get("quantity") == "3", (s, inv_del_d))
        s, j = req(admin, "POST", "/api/sales/invoices/%s/issue" % inv_del, {
            "fiscal_sequence_id": seq_b01, "idempotency_key": "contract-del-issue"})
        check("emitir factura de entrega avanza numero fiscal y estado financiero unpaid",
              s == 200 and (j.get("invoice") or {}).get("fiscal_document_number")
              and (j.get("invoice") or {}).get("financial_status") == "unpaid", (s, j))
        s, j = req(admin, "POST", "/api/sales/invoices", {"sales_dispatch_id": dispatch_id})
        check("entrega totalmente facturada no permite nueva factura -> 409", s == 409, (s, j))
        s, j = req(admin, "POST", "/api/sales/invoices", {
            "sales_order_id": order_id, "lines": [{"order_line_id": order_line, "quantity": "3"}]})
        check("no permite facturar mas de lo pendiente del pedido -> 409",
              s == 409 and j.get("code") == "invoice_exceeds_order", (s, j))
        s, j = req(admin, "POST", "/api/sales/invoices", {"sales_order_id": order_id})
        inv_ord = _id(j, "invoice")
        check("factura desde pedido toma el remanente pendiente",
              s == 201 and inv_ord and (j.get("invoice") or {}).get("grand_total_cents") == 23600
              and (j.get("invoice") or {}).get("sales_order_id") == order_id
              and (j.get("invoice") or {}).get("lines") is not None, (s, j))

        # ---------------- devolucion comercial no duplica nota de credito ----------------
        s, j = req(admin, "GET", "/api/sales/invoices/" + inv_del)
        del_line_id = ((j.get("invoice") or {}).get("lines") or [{}])[0].get("id")
        s, j = req(admin, "POST", "/api/sales/returns", {
            "invoice_id": inv_del, "reason": "Devolucion comercial contrato",
            "lines": [{"invoice_line_id": del_line_id, "quantity": "1",
                       "condition": "good", "disposition": "restock"}]})
        ret_id = _id(j, "return")
        s, j = req(admin, "POST", "/api/sales/returns/%s/approve" % ret_id, {})
        s, j = req(admin, "GET", "/api/sales/invoices/" + inv_del)
        inv_ret = j.get("invoice") or {}
        check("devolucion comercial aprobada no altera credito financiero ni genera nota de credito",
              s == 200 and ret_id and inv_ret.get("credited_total_cents") == 0
              and inv_ret.get("financial_status") == "unpaid"
              and (inv_ret.get("lines") or [{}])[0].get("returned_quantity") == "1", (s, inv_ret))

        # ---------------- contabilidad: shell sin operaciones duplicadas ----------------
        c = sqlite3.connect(db_path)
        tabs = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        c.close()
        check("contabilidad no crea diarios/asientos ni modulos duplican tablas de Ventas",
              "journal_entries" not in tabs and "journal_entry_lines" not in tabs
              and "sales_invoices" in tabs and "sales_payments" in tabs and "finance_accounts" in tabs,
              sorted(t for t in tabs if t.startswith(("journal", "conta"))))
        s, j = req(admin, "GET", "/api/modules")
        cm = {m.get("id"): m for m in (j.get("modules") or [])}.get("contabilidad") or {}
        check("modulo Contabilidad es shell sin rutas de escritura",
              s == 200 and cm and cm.get("routes") == 0 and cm.get("enabled") is True, (s, cm))

        # ---------------- migracion v10 -> v11 conservando datos ----------------
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
        proc = None
        spec = importlib.util.spec_from_file_location("contract_server", os.path.join(work, "server.py"))
        srv = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(srv)
        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row
        srv.discover_modules(conn)
        before = {
            "invoices": conn.execute("SELECT COUNT(*) FROM sales_invoices").fetchone()[0],
            "lines": conn.execute("SELECT COUNT(*) FROM sales_invoice_lines").fetchone()[0],
            "payments": conn.execute("SELECT COUNT(*) FROM sales_payments").fetchone()[0],
            "tx": conn.execute("SELECT COUNT(*) FROM financial_transactions").fetchone()[0],
            "credits": conn.execute("SELECT COUNT(*) FROM sales_credit_notes").fetchone()[0],
        }
        inv_numbers = [r[0] for r in conn.execute("SELECT number FROM sales_invoices ORDER BY number")]
        pay_numbers = [r[0] for r in conn.execute("SELECT number FROM sales_payments ORDER BY number")]
        conn.execute("PRAGMA foreign_keys=OFF")
        for idx in ("idx_sinvoice_document_status", "idx_sinvoice_fiscal_status",
                    "idx_sinvoice_dispatch", "idx_sinvoicel_dispatchline"):
            conn.execute("DROP INDEX IF EXISTS " + idx)
        drops = [
            ("financial_transactions", "account_id"), ("sales_payments", "account_id"),
            ("sales_invoices", "document_status"), ("sales_invoices", "fiscal_status"),
            ("sales_invoices", "global_discount_cents"), ("sales_invoices", "payment_terms"),
            ("sales_invoices", "commercial_reference"), ("sales_invoices", "template_key"),
            ("sales_invoices", "representation_snapshot"), ("sales_invoices", "sales_dispatch_id"),
            ("sales_invoice_lines", "base_discount_amount_cents"),
            ("sales_invoice_lines", "sales_dispatch_line_id"),
            ("sales_dispatch_lines", "invoiced_quantity"),
            ("sales_credit_notes", "fiscal_status"),
        ]
        for table, col in drops:
            cols = {r[1] for r in conn.execute("PRAGMA table_info(%s)" % table).fetchall()}
            if col in cols:
                conn.execute("ALTER TABLE %s DROP COLUMN %s" % (table, col))
        conn.execute("DROP TABLE IF EXISTS finance_accounts")
        conn.execute("DROP TABLE IF EXISTS sales_permission_grants")
        conn.execute("DELETE FROM schema_versions WHERE scope='core' AND version=11")
        conn.commit()
        conn.close()
        # reaplicar migracion v11 sobre los datos v10
        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row
        srv._init_tenant(conn, co1)
        conn.commit()
        v11_tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        v11_cols = lambda t: {r[1] for r in conn.execute("PRAGMA table_info(%s)" % t).fetchall()}
        versions = {r[0]: r[1] for r in conn.execute(
            "SELECT scope, MAX(version) FROM schema_versions GROUP BY scope")}
        check("migracion v10->v11 registra core 11 y crea cuentas/permisos",
              versions.get("core") == 11 and "finance_accounts" in v11_tables
              and "sales_permission_grants" in v11_tables, (versions,))
        check("migracion v11 agrega columnas aditivas esperadas",
              {"document_status", "fiscal_status", "representation_snapshot", "global_discount_cents",
               "template_key", "sales_dispatch_id"} <= v11_cols("sales_invoices")
              and {"base_discount_amount_cents", "sales_dispatch_line_id"} <= v11_cols("sales_invoice_lines")
              and "invoiced_quantity" in v11_cols("sales_dispatch_lines")
              and "account_id" in v11_cols("financial_transactions")
              and "account_id" in v11_cols("sales_payments")
              and "fiscal_status" in v11_cols("sales_credit_notes"))
        after = {
            "invoices": conn.execute("SELECT COUNT(*) FROM sales_invoices").fetchone()[0],
            "lines": conn.execute("SELECT COUNT(*) FROM sales_invoice_lines").fetchone()[0],
            "payments": conn.execute("SELECT COUNT(*) FROM sales_payments").fetchone()[0],
            "tx": conn.execute("SELECT COUNT(*) FROM financial_transactions").fetchone()[0],
            "credits": conn.execute("SELECT COUNT(*) FROM sales_credit_notes").fetchone()[0],
        }
        check("migracion v10->v11 conserva facturas, lineas, cobros, movimientos y notas",
              after == before
              and [r[0] for r in conn.execute("SELECT number FROM sales_invoices ORDER BY number")] == inv_numbers
              and [r[0] for r in conn.execute("SELECT number FROM sales_payments ORDER BY number")] == pay_numbers,
              (before, after))
        fin_accs = {r["id"] for r in conn.execute("SELECT id FROM finance_accounts").fetchall()}
        check("migracion siembra cuentas base idempotentes", fin_accs == {"fa_cash", "fa_bank"}, fin_accs)
        acc_map = {r["number"]: r["account_id"] for r in conn.execute(
            "SELECT p.number, p.account_id FROM sales_payments p").fetchall()}
        tx_bad = conn.execute(
            "SELECT COUNT(*) FROM financial_transactions WHERE COALESCE(account_id,'')=''").fetchone()[0]
        check("migracion asigna cuentas a cobros y transacciones existentes",
              tx_bad == 0 and all(v in ("fa_cash", "fa_bank") for v in acc_map.values()), (tx_bad, acc_map))
        statuses = {r["document_status"] for r in conn.execute("SELECT document_status FROM sales_invoices").fetchall()}
        fiscal = {r["fiscal_status"] for r in conn.execute("SELECT fiscal_status FROM sales_invoices").fetchall()}
        check("migracion deriva estados documentales y fiscales desde v10",
              statuses <= {"draft", "issued", "voided"} and "issued" in statuses and "voided" in statuses
              and fiscal <= {"not_applicable", "pending", "cancelled", "accepted", "attention",
                             "in_process", "rejected"} and "pending" in fiscal and "cancelled" in fiscal,
              (statuses, fiscal))
        issued = conn.execute(
            "SELECT id, representation_snapshot, template_key FROM sales_invoices WHERE document_status='issued'").fetchall()
        rep_ok = True
        rep_example = None
        for r in issued:
            try:
                rep_example = json.loads(r["representation_snapshot"] or "{}")
            except Exception:
                rep_ok = False
                break
            if (rep_example or {}).get("schema") != "erp.invoice.representation.v1":
                rep_ok = False
                break
        check("migracion genera snapshot historico v1 para facturas ya emitidas",
              bool(issued) and rep_ok and (rep_example or {}).get("immutable") is True, (len(issued), rep_example))
        base_preserved = conn.execute(
            "SELECT COUNT(*) FROM sales_invoice_lines WHERE discount_amount_cents<>0 "
            "AND COALESCE(base_discount_amount_cents,0)=0").fetchone()[0]
        check("migracion conserva descuentos previos como base_discount_amount_cents",
              base_preserved == 0, base_preserved)
        cn_fiscal = {r["fiscal_status"] for r in conn.execute("SELECT fiscal_status FROM sales_credit_notes").fetchall()}
        check("migracion deriva estado fiscal de notas de credito", "pending" in cn_fiscal, cn_fiscal)
        # idempotencia: segunda pasada no duplica cuentas ni datos
        srv._init_tenant(conn, co1)
        conn.commit()
        check("migracion v11 idempotente en segunda ejecucion",
              conn.execute("SELECT COUNT(*) FROM finance_accounts").fetchone()[0] == 2
              and conn.execute("SELECT COUNT(*) FROM sales_invoices").fetchone()[0] == before["invoices"]
              and conn.execute("SELECT COUNT(*) FROM sales_payments").fetchone()[0] == before["payments"])
        fk = conn.execute("PRAGMA foreign_key_check").fetchall()
        check("migracion v11 foreign_key_check limpio", not fk, fk[:3])
        conn.close()

        print("FALLOS:", fails if fails else "ninguno")
        return 1 if fails else 0
    finally:
        if proc is not None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except Exception:
                proc.kill()


if __name__ == "__main__":
    raise SystemExit(main())
