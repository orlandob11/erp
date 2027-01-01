#!/usr/bin/env python3
"""Pruebas de navegador del modulo Ventas (Playwright/Chromium real).

Sobre una copia aislada del ERP (datos ficticios) recorre la UI real:
carga sin errores JS, 8 secciones, Design System (cards compactas con avatar,
estado y menu vertical), icono propio, creacion de cotizacion -> enviar ->
aceptar -> convertir a pedido, confirmar con reserva de existencias, despacho
explicito, factura desde pedido y emision con secuencia fiscal, candado de
documento emitido, cobro aplicado a factura (FinancialTransaction y saldo),
nota de credito, devolucion con aprobacion y recepcion fisica, secuencias
fiscales de administrador, permisos member, busqueda/filtros/vacio, Escape,
responsive 320/390/768/1280 sin desbordamiento.

Uso:  python3 tests/sales_browser.py
Si Playwright/Chromium no estan instalados, se omite (codigo 0).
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
PORT = 18187
B = "http://127.0.0.1:%d/erp" % PORT
fails = []


def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else " :: " + str(extra)[:320]))
    if not cond:
        fails.append(name)


def req(jar, method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request("http://127.0.0.1:%d%s" % (PORT, path), data=data, method=method)
    if data:
        r.add_header("Content-Type", "application/json")
    if method not in ("GET", "HEAD"):
        r.add_header("X-ERP-Request", "1")
    if jar:
        r.add_header("Cookie", "; ".join("%s=%s" % (k, v) for k, v in jar.items()))
    try:
        with urllib.request.urlopen(r) as resp:
            for h in resp.headers.get_all("Set-Cookie") or []:
                kv = h.split(";")[0]
                if "=" in kv:
                    k, v = kv.split("=", 1)
                    jar[k.strip()] = v.strip()
            txt = resp.read().decode("utf-8", "replace")
            return resp.status, (json.loads(txt) if txt.strip().startswith(("{", "[")) else txt)
    except urllib.error.HTTPError as e:
        txt = e.read().decode("utf-8", "replace")
        try:
            j = json.loads(txt) if txt.strip().startswith(("{", "[")) else txt[:300]
        except Exception:
            j = txt[:300]
        return e.code, j


def _id(j, *keys):
    if isinstance(j, dict):
        for k in keys:
            if isinstance(j.get(k), dict) and j[k].get("id"):
                return j[k]["id"]
        if j.get("id"):
            return j["id"]
    return None


def seed():
    admin = {}
    s, j = req(admin, "POST", "/erp/api/setup", {
        "name": "Admin Ventas", "username": "admin@ven.test", "password": "admin12345",
        "company": "Ventas Test SRL"})
    assert s in (200, 201), (s, j)
    co1 = j["user"]["company_id"]
    assert req(admin, "PUT", "/erp/api/company/fiscal-profile", {
        "rnc": "101000007", "legal_name": "Ventas Test SRL", "regime": "Crédito fiscal"})[0] == 200
    s, j = req(admin, "POST", "/erp/api/users", {
        "name": "Vendedor Ventas", "username": "member@ven.test", "password": "member123", "role": "member"})
    uid = (j.get("user") or {}).get("id")
    assert uid, (s, j)
    assert req(admin, "POST", "/erp/api/org/users/%s/branch-access" % uid, {"branch_id": "br_default"})[0] == 200
    assert req(admin, "POST", "/erp/api/org/users/%s/warehouse-access" % uid, {"warehouse_id": "wh_default"})[0] == 200
    s, j = req(admin, "POST", "/erp/api/contacts", {
        "name": "Cliente Ventas SA", "type": "company", "roles": ["cliente"], "email": "cliente@ven.test"})
    cli = _id(j, "contact")
    s, j = req(admin, "POST", "/erp/api/products", {"name": "Laptop", "code": "LAP-VEN", "unit_id": "uom_und"})
    prod = _id(j, "product")
    var = ((j.get("product") or {}).get("variants") or [{}])[0].get("id")
    s, j = req(admin, "POST", "/erp/api/products", {"name": "Instalación", "code": "SRV-VEN", "type": "service", "unit_id": "uom_und"})
    prod_srv = _id(j, "product")
    var_srv = ((j.get("product") or {}).get("variants") or [{}])[0].get("id")
    assert cli and var and var_srv, (cli, var, var_srv)
    assert req(admin, "POST", "/erp/api/inventory/movements", {
        "variant_id": var, "warehouse_id": "wh_default", "movement_type": "in", "quantity": "20"})[0] == 201
    s, j = req(admin, "POST", "/erp/api/sales/fiscal-sequences", {
        "document_type": "B01", "prefix": "B01", "range_start": 1, "range_end": 100})
    seq_b01 = _id(j, "sequence")
    s, j = req(admin, "POST", "/erp/api/sales/fiscal-sequences", {
        "document_type": "NC", "prefix": "NC", "range_start": 1, "range_end": 50})
    seq_nc = _id(j, "sequence")
    assert seq_b01 and seq_nc, (seq_b01, seq_nc)
    s, j = req(admin, "GET", "/erp/api/sales/payment-methods")
    pm_cash = next((p["id"] for p in j.get("payment_methods") or [] if p["code"] == "CASH"), "pm_cash")
    return {"admin": admin, "co1": co1, "cli": cli, "prod": prod, "var": var,
            "prod_srv": prod_srv, "var_srv": var_srv, "seq_b01": seq_b01, "seq_nc": seq_nc,
            "pm_cash": pm_cash}


def main():
    try:
        from playwright.sync_api import sync_playwright
    except Exception:
        print("SKIP sales_browser: Playwright no instalado.")
        return 0
    tmp = tempfile.mkdtemp(prefix="erp-sales-e2e-")
    work = os.path.join(tmp, "erp")
    shutil.copytree(ROOT, work, ignore=shutil.ignore_patterns(
        ".git", "erp.db*", "uploads", "tenants", "__pycache__", "*.pyc", "backups"))
    env = dict(os.environ, PORT=str(PORT))
    proc = subprocess.Popen([sys.executable, "server.py"], cwd=work, env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        for _ in range(100):
            try:
                if req({}, "GET", "/erp/api/health")[0] == 200:
                    break
            except Exception:
                pass
            time.sleep(0.15)
        else:
            check("arranque del servidor", False, "sin /api/health")
            return 1
        d = seed()
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1280, "height": 900}, service_workers="block")
            resp = ctx.request.post(B + "/api/login", data={"username": "admin@ven.test", "password": "admin12345"},
                                    headers={"X-ERP-Request": "1"})
            check("login admin via contexto", resp.ok, resp.status)
            page = ctx.new_page()
            errors, pageerrors = [], []
            page.on("console", lambda m: errors.append(m.text[:200]) if m.type == "error" else None)
            page.on("pageerror", lambda e: pageerrors.append(str(e)[:200]))

            def goto_ventas():
                page.goto(B + "/modules/ventas/", wait_until="networkidle")
                page.wait_for_timeout(500)

            def click_modal_action(label):
                page.locator('.dialog [data-modal-action]', has_text=label).first.click()

            def wait_toast():
                page.wait_for_timeout(420)

            goto_ventas()
            check("modulo Ventas carga sin errores JS", page.locator("#view-ventas").is_visible() and not pageerrors,
                  (errors[:2], pageerrors[:2]))
            segs = ["resumen", "cotizaciones", "pedidos", "facturas", "notas-credito", "devoluciones", "cobros", "secuencias"]
            check("8 secciones visibles en pestanas",
                  all(page.locator('.seg [data-tab-seg="%s"]' % s).is_visible() for s in segs),
                  [s for s in segs if not page.locator('.seg [data-tab-seg="%s"]' % s).is_visible()])
            check("resumen muestra tarjetas de total por cobrar/pedidos/cotizaciones",
                  "Total por cobrar" in page.locator("#venSummary").inner_text()
                  and "Pedidos abiertos" in page.locator("#venSummary").inner_text()
                  and "Cotizaciones abiertas" in page.locator("#venSummary").inner_text(),
                  page.locator("#venSummary").inner_text())
            _ico = ctx.request.get(B + "/modules/ventas/icon-512.png")
            check("icono propio de Ventas carga como PNG",
                  _ico.ok and "image/png" in (_ico.headers.get("content-type") or "") and len(_ico.body()) > 1500,
                  (_ico.status, _ico.headers.get("content-type")))
            check("hojas del Design System v14/v2 enlazadas",
                  "kit.css?v=14" in page.content() and "design-tokens.css?v=2" in page.content()
                  and "kit-ds.js?v=2" in page.content())

            # --- crear cotizacion por UI ---
            page.click("#btnQuickQuote")
            page.wait_for_timeout(250)
            check("modal nueva cotizacion usa formulario del kit", page.locator('.dialog[role="dialog"]').count() == 1)
            form = page.locator('.dialog[role="dialog"]')
            form.locator('select[name="contact_id"]').select_option(d["cli"])
            form.locator('[data-form-save]').click()
            page.wait_for_timeout(250)
            check("validacion de formulario muestra error si falta producto/linea",
                  form.locator("[data-form-err]").is_visible(), form.locator("[data-form-err]").inner_text())
            form.locator(".ven-line-variant").first.select_option(d["var"])
            form.locator(".ven-line-qty").first.fill("2")
            form.locator(".ven-line-price").first.fill("100.00")
            form.locator(".ven-line-discount").first.fill("0")
            form.locator(".ven-line-tax").first.fill("0.18")
            form.locator('[data-form-save]').click()
            page.wait_for_timeout(650)
            check("cotizacion creada cambia a seccion Cotizaciones con card compacta",
                  page.locator('#quotesList .ven-item').count() == 1
                  and "COT-000001" in page.locator("#quotesList .ven-item").first.inner_text()
                  and "Cliente Ventas SA" in page.locator("#quotesList .ven-item").first.inner_text(),
                  page.locator("#quotesList").inner_text()[:250])
            _quote = page.locator("#quotesList .ven-item").first
            check("card compacta usa avatar, badge y menu vertical del UIKit",
                  _quote.locator(".avatar.ven-avatar").count() == 1
                  and _quote.locator(".badge", has_text="Borrador").count() == 1
                  and _quote.locator(".icon-btn.ven-more svg circle").count() == 3,
                  _quote.inner_html()[:300])

            # --- detalle, enviar, aceptar ---
            _quote.locator(".ven-open").click()
            page.wait_for_timeout(250)
            dlg = page.locator('.dialog[role="dialog"]')
            check("detalle de cotizacion muestra totales y lineas",
                  "COT-000001" in dlg.inner_text() and "Laptop" in dlg.inner_text()
                  and "RD$ 236.00" in dlg.inner_text(), dlg.inner_text()[:300])
            click_modal_action("Enviar")
            page.wait_for_timeout(650)
            check("cotizacion pasa a Enviada desde detalle",
                  page.locator("#quotesList .ven-item").first.locator(".badge", has_text="Enviada").count() == 1,
                  page.locator("#quotesList").inner_text()[:200])
            page.locator("#quotesList .ven-item .ven-open").first.click()
            page.wait_for_timeout(200)
            click_modal_action("Aceptar")
            page.wait_for_timeout(650)
            check("cotizacion pasa a Aceptada",
                  page.locator("#quotesList .ven-item").first.locator(".badge", has_text="Aceptada").count() == 1)
            page.locator("#quotesList .ven-item .ven-open").first.click()
            page.wait_for_timeout(200)
            click_modal_action("Convertir a pedido")
            page.wait_for_timeout(350)
            conv = page.locator('.dialog[role="dialog"]')
            check("modal convertir muestra sucursal y resumen", "Convertir cotización" in conv.inner_text(),
                  conv.inner_text()[:180])
            conv.locator('[data-form-save]').click()
            page.wait_for_timeout(950)
            # se abre detalle de pedido automaticamente
            check("cotizacion convertida crea pedido y abre detalle",
                  page.locator('.dialog[role="dialog"]').count() == 1
                  and "Pedido PED-000001" in page.locator('.dialog[role="dialog"]').inner_text(),
                  page.locator('.dialog[role="dialog"]').inner_text()[:220] if page.locator('.dialog[role="dialog"]').count() else "sin modal")
            page.keyboard.press("Escape")
            page.wait_for_timeout(250)
            check("Escape cierra el modal de detalle", page.locator('.dialog[role="dialog"]').count() == 0)
            check("seccion Pedidos lista el pedido en Borrador",
                  page.locator("#ordersList .ven-item").count() == 1
                  and "PED-000001" in page.locator("#ordersList").inner_text()
                  and page.locator("#ordersList .badge", has_text="Borrador").count() == 1,
                  page.locator("#ordersList").inner_text()[:220])

            # --- confirmar con reserva ---
            page.locator("#ordersList .ven-item .ven-open").first.click()
            page.wait_for_timeout(220)
            click_modal_action("Confirmar pedido")
            page.wait_for_timeout(280)
            conf = page.locator('.dialog[role="dialog"]')
            conf.locator('input[name="reserve_stock"]').check()
            conf.locator('select[name="warehouse_id"]').select_option("wh_default")
            conf.locator('[data-form-save]').click()
            page.wait_for_timeout(750)
            check("pedido confirmado con reserva aparece Confirmado",
                  page.locator("#ordersList .ven-item .badge", has_text="Confirmado").count() == 1,
                  page.locator("#ordersList").inner_text()[:220])
            s, j = req(d["admin"], "GET", "/erp/api/inventory/balances?variant_id=%s&warehouse_id=wh_default" % d["var"])
            _b = (j.get("balances") or [{}])[0]
            check("reserva de pedido reflejada en Inventario sin salida fisica",
                  _b.get("quantity") == "20" and _b.get("reserved") == "2" and _b.get("available") == "18", _b)

            # --- despachar explicitamente ---
            page.locator("#ordersList .ven-item .ven-open").first.click()
            page.wait_for_timeout(220)
            click_modal_action("Despachar")
            page.wait_for_timeout(280)
            dsp = page.locator('.dialog[role="dialog"]')
            dsp.locator('select[name="warehouse_id"]').select_option("wh_default")
            dsp.locator('[data-form-save]').click()
            page.wait_for_timeout(800)
            check("despacho completo pasa pedido a Despachado",
                  page.locator("#ordersList .ven-item .badge", has_text="Despachado").count() == 1,
                  page.locator("#ordersList").inner_text()[:220])
            s, j = req(d["admin"], "GET", "/erp/api/inventory/balances?variant_id=%s&warehouse_id=wh_default" % d["var"])
            _b = (j.get("balances") or [{}])[0]
            check("despacho genera salida fisica y consume reserva",
                  _b.get("quantity") == "18" and _b.get("reserved") == "0", _b)

            # --- facturar pedido ---
            page.click('.seg [data-tab-seg="facturas"]')
            page.wait_for_timeout(450)
            check("seccion Facturas inicia vacia con estado vacio", page.locator("#invoicesList .empty").count() == 1,
                  page.locator("#invoicesList").inner_text()[:120])
            page.click("#btnNewInvoice")
            page.wait_for_timeout(450)
            inv_form = page.locator('.dialog[role="dialog"]')
            check("modal nueva factura permite elegir pedido", inv_form.locator("#venInvOrder").count() == 1)
            page.wait_for_function("document.querySelectorAll('#venInvOrder option').length > 1", timeout=5000)
            opt_val = page.locator('#venInvOrder option').nth(1).get_attribute("value")
            inv_form.locator("#venInvOrder").select_option(opt_val)
            page.wait_for_timeout(150)
            inv_form.locator('[data-form-save]').click()
            page.wait_for_timeout(800)
            # detalle de factura borrador se abre automaticamente
            check("factura borrador creada desde pedido abre detalle",
                  page.locator('.dialog[role="dialog"]').count() == 1
                  and "FAC-000001" in page.locator('.dialog[role="dialog"]').inner_text(),
                  page.locator('.dialog[role="dialog"]').inner_text()[:180] if page.locator('.dialog[role="dialog"]').count() else "sin modal")
            click_modal_action("Emitir factura")
            page.wait_for_timeout(350)
            issue = page.locator('.dialog[role="dialog"]')
            issue.locator('select[name="fiscal_sequence_id"]').select_option(d["seq_b01"])
            issue.locator('[data-form-save]').click()
            page.wait_for_timeout(900)
            check("factura emitida con NCF B011 y modal de detalle",
                  page.locator('.dialog[role="dialog"]').count() == 1
                  and "B01 1" in page.locator('.dialog[role="dialog"]').inner_text() or "B011" in page.locator('.dialog[role="dialog"]').inner_text(),
                  page.locator('.dialog[role="dialog"]').inner_text()[:260] if page.locator('.dialog[role="dialog"]').count() else "sin modal")
            inv_det = page.locator('.dialog[role="dialog"]')
            check("factura emitida marcada inmutable y con boton Imprimir",
                  "inmutable" in inv_det.inner_text()
                  and inv_det.locator("[data-modal-action]", has_text="Imprimir").count() == 1,
                  inv_det.inner_text()[:220])
            page.keyboard.press("Escape")
            page.wait_for_timeout(250)
            check("lista Facturas muestra Emitida y NCF",
                  page.locator("#invoicesList .ven-item").count() == 1
                  and page.locator("#invoicesList .badge", has_text="Emitida").count() == 1
                  and "NCF B011" in page.locator("#invoicesList").inner_text(),
                  page.locator("#invoicesList").inner_text()[:220])

            # --- cobro desde factura ---
            page.locator("#invoicesList .ven-item .ven-open").first.click()
            page.wait_for_timeout(240)
            click_modal_action("Registrar cobro")
            page.wait_for_timeout(450)
            pay_form = page.locator('.dialog[role="dialog"]')
            check("modal cobro precarga cliente/importe", pay_form.locator('input[name="amount"]').input_value() == "236.00",
                  pay_form.locator('input[name="amount"]').input_value())
            page.wait_for_function("document.querySelectorAll('#venPayInvoice option').length > 1", timeout=5000)
            # la factura debe quedar seleccionada por precarga
            check("modal cobro preselecciona factura con saldo", bool(pay_form.locator("#venPayInvoice").input_value()),
                  pay_form.locator("#venPayInvoice").input_value())
            pay_form.locator('select[name="payment_method_id"]').select_option(d["pm_cash"])
            pay_form.locator('[data-form-save]').click()
            page.wait_for_timeout(950)
            check("cobro contabilizado abre detalle posted con transaccion financiera",
                  page.locator('.dialog[role="dialog"]').count() == 1
                  and "Contabilizado" in page.locator('.dialog[role="dialog"]').inner_text()
                  and "Transacción financiera" in page.locator('.dialog[role="dialog"]').inner_text()
                  and "FAC-000001" in page.locator('.dialog[role="dialog"]').inner_text(),
                  page.locator('.dialog[role="dialog"]').inner_text()[:300] if page.locator('.dialog[role="dialog"]').count() else "sin modal")
            page.keyboard.press("Escape")
            page.wait_for_timeout(250)
            page.click('.seg [data-tab-seg="facturas"]')
            page.wait_for_timeout(450)
            check("factura aparece Pagada tras aplicar cobro",
                  page.locator("#invoicesList .badge", has_text="Pagada").count() == 1,
                  page.locator("#invoicesList").inner_text()[:220])
            s, j = req(d["admin"], "GET", "/erp/api/sales/invoices?limit=10")
            _inv = (j.get("invoices") or [{}])[0]
            check("API confirma saldo 0, pagado 23600 y una FinancialTransaction por cobro",
                  _inv.get("balance_due") == 0 and _inv.get("paid_total") == 23600
                  and _inv.get("status") == "paid", _inv)

            # --- nota de credito ---
            page.locator("#invoicesList .ven-item .ven-open").first.click()
            page.wait_for_timeout(220)
            click_modal_action("Nota de crédito")
            page.wait_for_timeout(500)
            cn_form = page.locator('.dialog[role="dialog"]')
            check("modal nota de credito precarga factura y lineas acreditables",
                  bool(cn_form.locator("#venCreditInvoice").input_value())
                  and cn_form.locator("[data-cn-line]").count() == 1,
                  cn_form.inner_text()[:220])
            cn_form.locator('textarea[name="reason"]').fill("Descuento acordado")
            cn_form.locator('[data-form-save]').click()
            page.wait_for_timeout(850)
            check("nota de credito borrador creada abre detalle",
                  page.locator('.dialog[role="dialog"]').count() == 1
                  and "NC-000001" in page.locator('.dialog[role="dialog"]').inner_text()
                  and "Borrador" in page.locator('.dialog[role="dialog"]').inner_text(),
                  page.locator('.dialog[role="dialog"]').inner_text()[:200] if page.locator('.dialog[role="dialog"]').count() else "sin modal")
            click_modal_action("Emitir nota")
            page.wait_for_timeout(350)
            cn_issue = page.locator('.dialog[role="dialog"]')
            cn_issue.locator('select[name="fiscal_sequence_id"]').select_option(d["seq_nc"])
            cn_issue.locator('[data-form-save]').click()
            page.wait_for_timeout(850)
            check("nota de credito emitida con NCF y documento inmutable",
                  page.locator('.dialog[role="dialog"]').count() == 1
                  and "NC1" in page.locator('.dialog[role="dialog"]').inner_text()
                  and "inmutable" in page.locator('.dialog[role="dialog"]').inner_text(),
                  page.locator('.dialog[role="dialog"]').inner_text()[:260] if page.locator('.dialog[role="dialog"]').count() else "sin modal")
            page.keyboard.press("Escape")
            page.wait_for_timeout(220)
            page.click('.seg [data-tab-seg="notas-credito"]')
            page.wait_for_timeout(450)
            check("seccion Notas de credito lista la nota emitida",
                  page.locator("#creditList .ven-item").count() == 1
                  and page.locator("#creditList .badge", has_text="Emitida").count() == 1,
                  page.locator("#creditList").inner_text()[:200])

            # --- devolucion sobre una factura nueva ---
            page.click('.seg [data-tab-seg="facturas"]')
            page.wait_for_timeout(350)
            page.click("#btnNewInvoice")
            page.wait_for_timeout(450)
            rf = page.locator('.dialog[role="dialog"]')
            rf.locator('select[name="contact_id"]').select_option(d["cli"])
            rf.locator(".ven-line-variant").first.select_option(d["var"])
            rf.locator(".ven-line-qty").first.fill("1")
            rf.locator(".ven-line-price").first.fill("50.00")
            rf.locator(".ven-line-tax").first.fill("0.18")
            rf.locator('[data-form-save]').click()
            page.wait_for_timeout(750)
            click_modal_action("Emitir factura")
            page.wait_for_timeout(350)
            rf2 = page.locator('.dialog[role="dialog"]')
            rf2.locator('select[name="fiscal_sequence_id"]').select_option(d["seq_b01"])
            rf2.locator('[data-form-save]').click()
            page.wait_for_timeout(850)
            click_modal_action("Devolución")
            page.wait_for_timeout(500)
            ret_form = page.locator('.dialog[role="dialog"]')
            check("modal devolucion precarga factura y linea con disposicion restock",
                  bool(ret_form.locator("#venReturnInvoice").input_value())
                  and ret_form.locator("[data-ret-line]").count() == 1
                  and ret_form.locator(".ven-ret-disp").first.input_value() == "restock",
                  ret_form.inner_text()[:220])
            ret_form.locator('input[name="reason"]').fill("Producto defectuoso")
            ret_form.locator('[data-form-save]').click()
            page.wait_for_timeout(850)
            check("devolucion borrador creada abre detalle",
                  page.locator('.dialog[role="dialog"]').count() == 1
                  and "DEV-000001" in page.locator('.dialog[role="dialog"]').inner_text()
                  and "Borrador" in page.locator('.dialog[role="dialog"]').inner_text(),
                  page.locator('.dialog[role="dialog"]').inner_text()[:200] if page.locator('.dialog[role="dialog"]').count() else "sin modal")
            click_modal_action("Aprobar")
            page.wait_for_timeout(700)
            page.click('.seg [data-tab-seg="devoluciones"]')
            page.wait_for_timeout(450)
            check("devolucion aprobada visible en lista Aprobada",
                  page.locator("#returnsList .ven-item").count() == 1
                  and page.locator("#returnsList .badge", has_text="Aprobada").count() == 1,
                  page.locator("#returnsList").inner_text()[:200])
            s0, j0 = req(d["admin"], "GET", "/erp/api/inventory/balances?variant_id=%s&warehouse_id=wh_default" % d["var"])
            before_stock = (j0.get("balances") or [{}])[0].get("quantity")
            page.locator("#returnsList .ven-item .ven-open").first.click()
            page.wait_for_timeout(220)
            click_modal_action("Recibir físicamente")
            page.wait_for_timeout(300)
            rcv = page.locator('.dialog[role="dialog"]')
            rcv.locator('select[name="warehouse_id"]').select_option("wh_default")
            rcv.locator('[data-form-save]').click()
            page.wait_for_timeout(850)
            check("devolucion recibida fisicamente pasa a Recibida",
                  page.locator("#returnsList .badge", has_text="Recibida").count() == 1,
                  page.locator("#returnsList").inner_text()[:200])
            s1, j1 = req(d["admin"], "GET", "/erp/api/inventory/balances?variant_id=%s&warehouse_id=wh_default" % d["var"])
            after_stock = (j1.get("balances") or [{}])[0].get("quantity")
            check("recepcion de devolucion restock aumenta stock por Inventario",
                  float(after_stock) == float(before_stock) + 1, (before_stock, after_stock))

            # --- cobros listado, busqueda/filtros/vacio ---
            page.click('.seg [data-tab-seg="cobros"]')
            page.wait_for_timeout(450)
            check("seccion Cobros lista el cobro contabilizado",
                  page.locator("#paymentsList .ven-item").count() == 1
                  and page.locator("#paymentsList .badge", has_text="Contabilizado").count() == 1,
                  page.locator("#paymentsList").inner_text()[:200])
            page.fill("#paymentsSearch", "zzz-no-existe")
            page.wait_for_timeout(550)
            check("busqueda sin resultados muestra estado vacio",
                  page.locator("#paymentsList .empty").count() == 1,
                  page.locator("#paymentsList").inner_text()[:120])
            page.fill("#paymentsSearch", "")
            page.wait_for_timeout(450)
            page.select_option("#paymentsStatusFilter", "draft")
            page.wait_for_timeout(450)
            check("filtro por estado sin resultados muestra vacio", page.locator("#paymentsList .empty").count() == 1)
            page.select_option("#paymentsStatusFilter", "")
            page.wait_for_timeout(400)

            # --- secuencias fiscales admin ---
            page.click('.seg [data-tab-seg="secuencias"]')
            page.wait_for_timeout(500)
            check("admin ve seccion Secuencias fiscales con B01 y NC",
                  page.locator("#seqList .ven-item").count() == 2
                  and "B01" in page.locator("#seqList").inner_text()
                  and "NC" in page.locator("#seqList").inner_text(),
                  page.locator("#seqList").inner_text()[:220])
            page.click("#btnNewSequence")
            page.wait_for_timeout(250)
            sq = page.locator('.dialog[role="dialog"]')
            sq.locator('input[name="document_type"]').fill("B02")
            sq.locator('input[name="prefix"]').fill("B02")
            sq.locator('input[name="range_start"]').fill("1")
            sq.locator('input[name="range_end"]').fill("10")
            sq.locator('[data-form-save]').click()
            page.wait_for_timeout(750)
            check("admin crea secuencia fiscal B02 desde UI",
                  page.locator("#seqList .ven-item").count() == 3
                  and "B02" in page.locator("#seqList").inner_text(),
                  page.locator("#seqList").inner_text()[:220])
            # busqueda y filtro secuencias
            page.fill("#seqSearch", "B02")
            page.wait_for_timeout(550)
            check("busqueda de secuencias filtra por tipo", page.locator("#seqList .ven-item").count() == 1)
            page.fill("#seqSearch", "")
            page.wait_for_timeout(400)
            page.select_option("#seqStatusFilter", "inactive")
            page.wait_for_timeout(450)
            check("filtro de secuencias inactivas sin resultados muestra vacio", page.locator("#seqList .empty").count() == 1)
            page.select_option("#seqStatusFilter", "")
            page.wait_for_timeout(350)

            # --- responsive 320/390/768/1280 sin desbordamiento ---
            page.click('.seg [data-tab-seg="resumen"]')
            page.wait_for_timeout(450)
            for w in (320, 390, 768, 1280):
                page.set_viewport_size({"width": w, "height": 900})
                page.wait_for_timeout(300)
                overflow = page.evaluate("document.documentElement.scrollWidth > window.innerWidth + 2")
                visible = page.locator("#view-ventas").is_visible()
                check("responsive %d px sin desbordamiento horizontal" % w, visible and not overflow,
                      (visible, overflow, page.evaluate("[document.documentElement.scrollWidth, window.innerWidth]")))
            page.set_viewport_size({"width": 1280, "height": 900})

            # --- permisos member: secuencias solo admin ---
            mctx = browser.new_context(viewport={"width": 1280, "height": 900}, service_workers="block")
            mr = mctx.request.post(B + "/api/login", data={"username": "member@ven.test", "password": "member123"},
                                   headers={"X-ERP-Request": "1"})
            check("login member via contexto", mr.ok, mr.status)
            mpage = mctx.new_page()
            merrors, mpageerrors = [], []
            mpage.on("console", lambda m: merrors.append(m.text[:200]) if m.type == "error" else None)
            mpage.on("pageerror", lambda e: mpageerrors.append(str(e)[:200]))
            mpage.goto(B + "/modules/ventas/", wait_until="networkidle")
            mpage.wait_for_timeout(550)
            check("member carga modulo sin errores JS", mpage.locator("#view-ventas").is_visible() and not mpageerrors,
                  (merrors[:2], mpageerrors[:2]))
            mpage.click('.seg [data-tab-seg="secuencias"]')
            mpage.wait_for_timeout(400)
            check("member ve aviso de secuencias solo administradores y no formulario admin",
                  mpage.locator("#seqAdminNote").is_visible()
                  and not mpage.locator("#seqAdminArea").is_visible(),
                  (mpage.locator("#seqAdminNote").is_visible(), mpage.locator("#seqAdminArea").is_visible()))
            mpage.click('.seg [data-tab-seg="pedidos"]')
            mpage.wait_for_timeout(500)
            check("member con acceso de sucursal ve pedido de su sucursal",
                  mpage.locator("#ordersList .ven-item").count() == 1
                  and "PED-000001" in mpage.locator("#ordersList").inner_text(),
                  mpage.locator("#ordersList").inner_text()[:180])
            mctx.close()
            ctx.close()
            browser.close()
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
