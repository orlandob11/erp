#!/usr/bin/env python3
"""Pruebas de navegador (Playwright/Chromium real) del contrato v11.

Cubre sobre una copia aislada del ERP:
- Navegacion principal con cuatro modulos independientes: Ventas,
  Facturacion, Finanzas y Contabilidad.
- Ventas comercial: Resumen/Cotizaciones/Pedidos/Seguimiento/Mas
  (Devoluciones), buscadores remotos con teclado/ARIA, creacion de
  cotizacion y redirecciones legacy a Facturacion/Finanzas.
- Facturacion: Resumen/Facturas/Por facturar/Mas, FAB, plantillas y
  personalizacion, editor en una pantalla (dos columnas con vista previa
  en escritorio; una columna y accion de vista previa en movil), alta
  rapida de cliente y producto, lineas y totales, emision, representacion
  congelada tras cambiar plantilla, PDF/impresion/correo/WhatsApp,
  estado fiscal, nota de credito, vista tarjetas/tabla persistida y
  facturacion desde entrega.
- Finanzas: cobro precargado desde factura, rechazo de sobrepago en UI,
  cobro parcial, anticipo, aplicacion, cartera, caja/bancos, movimientos
  y reversion auditada.
- Contabilidad: shell con puntos de integracion y alcance declarado.
- Permisos member: acciones granulares ocultas en la UI.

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
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PORT = 18187
B = "http://127.0.0.1:%d/erp" % PORT
fails = []


def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else " :: " + str(extra)[:360]))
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
        "rnc": "101000007", "legal_name": "Ventas Test SRL", "regime": "Crédito fiscal",
        "email": "facturas@ven.test", "phone": "809-555-0000"})[0] == 200
    s, j = req(admin, "POST", "/erp/api/users", {
        "name": "Vendedor Ventas", "username": "member@ven.test", "password": "member123", "role": "member"})
    uid = (j.get("user") or {}).get("id")
    assert uid, (s, j)
    req(admin, "POST", "/erp/api/org/users/%s/branch-access" % uid, {"branch_id": "br_default"})
    req(admin, "POST", "/erp/api/org/users/%s/warehouse-access" % uid, {"warehouse_id": "wh_default"})
    s, j = req(admin, "POST", "/erp/api/contacts", {
        "name": "Cliente Ventas SA", "type": "company", "roles": ["cliente"],
        "doc_type": "rnc", "doc_number": "131234569",
        "email": "cliente@ven.test", "phone": "809-555-1111"})
    cli = _id(j, "contact")
    s, j = req(admin, "POST", "/erp/api/contacts", {
        "name": "Cliente Dos SRL", "type": "company", "roles": ["cliente"],
        "email": "dos@ven.test", "phone": "809-555-2222"})
    cli2 = _id(j, "contact")
    assert cli and cli2, (cli, cli2)
    s, j = req(admin, "POST", "/erp/api/products", {"name": "Laptop", "code": "LAP-VEN", "unit_id": "uom_und"})
    prod = _id(j, "product"); var = ((j.get("product") or {}).get("variants") or [{}])[0].get("id")
    s2, j2 = req(admin, "POST", "/erp/api/products", {"name": "Servicio Soporte", "code": "SRV-VEN",
                                                      "type": "service", "unit_id": "uom_und"})
    prod_srv = _id(j2, "product"); var_srv = ((j2.get("product") or {}).get("variants") or [{}])[0].get("id")
    assert prod and var and prod_srv and var_srv, (j, j2)
    assert req(admin, "POST", "/erp/api/inventory/movements", {
        "variant_id": var, "warehouse_id": "wh_default", "movement_type": "in", "quantity": "30"})[0] == 201
    s, j = req(admin, "POST", "/erp/api/sales/fiscal-sequences", {
        "document_type": "B01", "prefix": "B01", "range_start": 1, "range_end": 100})
    seq_b01 = _id(j, "sequence")
    s, j = req(admin, "POST", "/erp/api/sales/fiscal-sequences", {
        "document_type": "NC", "prefix": "NC", "range_start": 1, "range_end": 50})
    seq_nc = _id(j, "sequence")
    assert seq_b01 and seq_nc, (seq_b01, seq_nc)
    s, j = req(admin, "GET", "/erp/api/sales/payment-methods")
    methods = j.get("payment_methods") or []
    pm_cash = next((p["id"] for p in methods if p.get("code") == "CASH"), None)
    pm_bank = next((p["id"] for p in methods if p.get("code") != "CASH"), None)
    assert pm_cash and pm_bank, methods
    # pedido confirmado con despacho parcial para "Por facturar" y origen entrega
    s, j = req(admin, "POST", "/erp/api/sales/orders", {
        "contact_id": cli, "branch_id": "br_default",
        "lines": [{"product_id": prod, "variant_id": var, "quantity": "5",
                   "unit_price": 10000, "tax_rate": "0.18"}]})
    order_id = _id(j, "order"); order_line = ((j.get("order") or {}).get("lines") or [{}])[0].get("id")
    assert order_id and order_line, (s, j)
    assert req(admin, "POST", "/erp/api/sales/orders/%s/confirm" % order_id, {"idempotency_key": "b-conf"})[0] == 200
    s, j = req(admin, "POST", "/erp/api/sales/orders/%s/dispatch" % order_id, {
        "warehouse_id": "wh_default", "idempotency_key": "b-disp",
        "lines": [{"order_line_id": order_line, "quantity": "3"}]})
    dispatch_id = _id(j, "dispatch")
    assert dispatch_id, (s, j)
    return {"admin": admin, "co1": co1, "cli": cli, "cli2": cli2, "prod": prod, "var": var,
            "prod_srv": prod_srv, "var_srv": var_srv, "seq_b01": seq_b01, "seq_nc": seq_nc,
            "pm_cash": pm_cash, "pm_bank": pm_bank, "order_id": order_id,
            "order_line": order_line, "dispatch_id": dispatch_id}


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
            ctx = browser.new_context(viewport={"width": 1280, "height": 900},
                                      service_workers="block", accept_downloads=True)
            resp = ctx.request.post(B + "/api/login", data={"username": "admin@ven.test", "password": "admin12345"},
                                    headers={"X-ERP-Request": "1"})
            check("login admin via contexto", resp.ok, resp.status)
            page = ctx.new_page()
            errors, pageerrors = [], []
            page.on("console", lambda m: errors.append(m.text[:200]) if m.type == "error" else None)
            page.on("pageerror", lambda e: pageerrors.append(str(e)[:200]))

            def goto(path, wait=500):
                page.goto(B + path, wait_until="networkidle")
                page.wait_for_timeout(wait)

            def wait_toast(contains="", timeout=5000):
                end = time.time() + timeout / 1000.0
                while time.time() < end:
                    try:
                        t = page.locator("#toast").inner_text().strip()
                        if t and (not contains or contains.lower() in t.lower()):
                            return t
                    except Exception:
                        pass
                    page.wait_for_timeout(80)
                return ""

            def pick_option(scope, term, expect=None):
                inp = scope.locator(".ven-picker-input").first
                inp.fill(term)
                if expect:
                    scope.locator(".ven-picker-option", has_text=expect).first.wait_for(timeout=6000)
                else:
                    scope.locator(".ven-picker-option:visible").first.wait_for(timeout=6000)
                page.wait_for_timeout(150)

            def click_option(scope, expect=None):
                opt = (scope.locator(".ven-picker-option", has_text=expect).first if expect
                       else scope.locator(".ven-picker-option:visible").first)
                opt.click()
                page.wait_for_timeout(180)

            # ================= Home: cuatro modulos independientes =================
            goto("/", 700)
            tiles = page.locator(".app-tile")
            tile_ids = [tiles.nth(i).get_attribute("data-module") for i in range(tiles.count())]
            check("Home muestra Ventas, Facturacion, Finanzas y Contabilidad como modulos independientes",
                  all(k in tile_ids for k in ("ventas", "facturacion", "finanzas", "contabilidad")),
                  tile_ids)
            check("iconos de los cuatro modulos cargan sin errores JS",
                  not pageerrors and not errors, (errors[:2], pageerrors[:2]))
            goto("/modules/ventas/", 600)
            page.click("#btnHome")
            page.locator('.app-tile[data-module="ventas"]').wait_for(state="visible", timeout=6000)
            page.locator('.app-tile[data-module="ventas"]').click()
            page.locator("#view-ventas:visible").wait_for(state="visible", timeout=6000)
            page.wait_for_timeout(500)
            check("SPA navega de Home a Ventas sin recargar y conserva shell",
                  "/modules/ventas/" in page.url and page.locator("#view-ventas").is_visible())

            # ================= Ventas comercial =================
            check("Ventas carga sin errores JS", page.locator("#view-ventas").is_visible() and not pageerrors,
                  (errors[:2], pageerrors[:2]))
            seg_labels = page.locator(".ven-seg button").all_inner_texts()
            check("Ventas: navegacion comercial Resumen/Cotizaciones/Pedidos/Seguimiento/Mas sin facturacion/cobros/secuencias",
                  seg_labels == ["Resumen", "Cotizaciones", "Pedidos", "Seguimiento", "Más"]
                  and "Facturas" not in " ".join(seg_labels)
                  and page.locator("#moduleTabbar.ven-tabbar").is_hidden(), seg_labels)
            page.click("#btnQuickQuote")
            page.locator(".ven-quote-modal").wait_for(state="visible", timeout=5000)
            page.wait_for_timeout(350)
            client = page.locator("#venQuoteClientPicker")
            inp = client.locator(".ven-picker-input")
            inp.fill("131234569")
            client.locator(".ven-picker-option", has_text="Cliente Ventas SA").first.wait_for(timeout=6000)
            check("cotizacion: buscador remoto de clientes por RNC con ARIA combobox/listbox",
                  inp.get_attribute("role") == "combobox"
                  and client.locator(".ven-picker-results[role=listbox]").count() == 1,
                  inp.get_attribute("role"))
            page.keyboard.press("ArrowDown")
            check("cotizacion: teclado marca opcion activa con aria-activedescendant",
                  bool(inp.get_attribute("aria-activedescendant")),
                  inp.get_attribute("aria-activedescendant"))
            page.keyboard.press("Enter")
            page.wait_for_timeout(200)
            check("cotizacion: Enter selecciona cliente remoto",
                  "Cliente Ventas SA" in client.locator(".ven-picker-selected-card").inner_text(),
                  client.locator(".ven-picker-selected-card").inner_text())
            line0 = page.locator(".ven-quote-line").nth(0)
            lpicker = line0.locator(".ven-line-product-picker")
            pick_option(lpicker, "Laptop", "Laptop")
            click_option(lpicker, "Laptop")
            line0.locator(".ven-line-qty").fill("2")
            line0.locator(".ven-line-price").fill("100.00")
            line0.locator(".ven-line-tax").fill("0.18")
            page.locator(".ven-quote-form input[name=notes]").fill("cotizacion browser")
            page.wait_for_timeout(200)
            check("cotizacion: linea calcula total e impuesto visibles",
                  "236.00" in line0.locator("[data-line-total]").inner_text(),
                  line0.locator("[data-line-total]").inner_text())
            page.locator(".ven-quote-form [data-form-save]").click()
            page.locator(".ven-quote-modal").wait_for(state="detached", timeout=6000)
            page.wait_for_timeout(450)
            check("cotizacion borrador se guarda y aparece en Cotizaciones",
                  page.locator("#quotesList .ven-item").count() >= 1
                  and "COT-000001" in page.locator("#quotesList").inner_text(),
                  page.locator("#quotesList").inner_text()[:220])
            _st, _ql = req(d["admin"], "GET", "/erp/api/sales/quotes?q=COT-000001")
            _q0 = (_ql.get("quotes") or [{}])[0]
            _st, _qd = req(d["admin"], "GET", "/erp/api/sales/quotes/" + str(_q0.get("id")))
            _qq = _qd.get("quote") or {}
            check("cotizacion persistida en backend conserva cliente, linea y total",
                  _qq.get("contact_id") == d["cli"] and _qq.get("grand_total") == 23600
                  and len(_qq.get("lines") or []) == 1, (_qq.get("grand_total"), _qq.get("lines")))

            # Mas: solo Devoluciones, teclado/Escape
            page.click("#btnMoreSections")
            page.locator("#venMoreSectionsPanel").wait_for(state="visible", timeout=4000)
            page.wait_for_timeout(180)
            check("Ventas: panel Mas contiene solo Devoluciones",
                  page.locator("#venMoreSectionsPanel .ven-more-item strong").all_inner_texts() == ["Devoluciones"],
                  page.locator("#venMoreSectionsPanel").inner_text())
            page.keyboard.press("Escape")
            page.wait_for_timeout(220)
            check("Ventas: panel Mas se cierra con Escape y devuelve aria-expanded=false",
                  page.locator("#venMoreSectionsPanel").count() == 0
                  and page.locator("#btnMoreSections").get_attribute("aria-expanded") == "false")

            # Redirecciones legacy Ventas -> modulos independientes
            for src, frag in (
                ("/modules/ventas/?vista=facturas", "/modules/facturacion/?vista=facturas"),
                ("/modules/ventas/?vista=por-facturar", "/modules/facturacion/?vista=por-facturar"),
                ("/modules/ventas/?vista=secuencias", "/modules/facturacion/?vista=documentos-fiscales"),
                ("/modules/ventas/?vista=cobros", "/modules/finanzas/?vista=cobros"),
                ("/modules/ventas/?accion=factura", "/modules/facturacion/?accion=factura"),
            ):
                goto(src, 650)
                check("redireccion legacy %s -> %s" % (src, frag), frag in page.url, page.url)

            # ================= Facturacion =================
            goto("/modules/facturacion/?accion=factura", 900)
            check("Facturacion abre editor de factura en una pantalla desde accion=factura",
                  page.locator("#facInvoiceForm").is_visible() and page.locator(".fac-editor-grid").count() == 1)
            geo = page.evaluate("""() => {
              const col = document.querySelector('.fac-editor-col');
              const pane = document.querySelector('.fac-preview-pane');
              if (!col || !pane) return {ok:false};
              const c = col.getBoundingClientRect(), p = pane.getBoundingClientRect();
              return {ok: p.width > 0 && p.left >= c.right - 2, col:[c.left,c.right], pane:[p.left,p.right]};
            }""")
            check("editor factura escritorio: dos columnas con vista previa al costado",
                  geo.get("ok"), geo)
            # alta rapida de cliente desde el editor
            cp = page.locator("#facClientPicker")
            cp.locator("[data-picker-create]").click()
            page.locator("#venQuickClientForm").wait_for(state="visible", timeout=5000)
            qc = page.locator("#venQuickClientForm")
            qc.locator('input[name="name"]').fill("Cliente Factura Browser SRL")
            qc.locator('select[name="doc_type"]').select_option("rnc")
            qc.locator('input[name="doc_number"]').fill("130123454")
            qc.locator('input[name="email"]').fill("factura@browser.do")
            qc.locator('input[name="phone"]').fill("809-555-4444")
            qc.locator("[data-form-save]").click()
            page.locator("#venQuickClientForm").wait_for(state="detached", timeout=6000)
            page.wait_for_timeout(300)
            check("factura: alta rapida de cliente oficial y seleccion automatica",
                  "Cliente Factura Browser SRL" in cp.locator(".ven-picker-selected-card").inner_text(),
                  cp.locator(".ven-picker-selected-card").inner_text())
            # alta rapida de producto/servicio
            lscope = page.locator("#facLines .fac-line").first.locator(".fac-line-product-picker")
            lscope.locator("[data-picker-create]").click()
            page.locator("#venQuickProductForm").wait_for(state="visible", timeout=5000)
            page.wait_for_function("() => { const u = document.querySelector('#venQuickUnit'); return u && !u.disabled; }", timeout=5000)
            qp = page.locator("#venQuickProductForm")
            qp.locator('input[name="name"]').fill("Servicio Factura Browser")
            qp.locator('select[name="type"]').select_option("service")
            qp.locator('input[name="code"]').fill("SRV-FAC-BR")
            qp.locator('select[name="unit_id"]').select_option("uom_und")
            qp.locator("[data-form-save]").click()
            page.locator("#venQuickProductForm").wait_for(state="detached", timeout=6000)
            page.wait_for_timeout(300)
            check("factura: alta rapida de producto/servicio oficial y seleccion en linea",
                  "Servicio Factura Browser" in lscope.locator(".ven-picker-selected-card").inner_text(),
                  lscope.locator(".ven-picker-selected-card").inner_text())
            line = page.locator("#facLines .fac-line").first
            line.locator(".ven-line-qty").fill("1")
            line.locator(".ven-line-price").fill("200.00")
            line.locator(".ven-line-tax").fill("0.18")
            page.wait_for_timeout(250)
            page.locator("[data-form-save]").click()
            page.locator("#facInvoiceForm").wait_for(state="detached", timeout=6000)
            toast = wait_toast("borrador")
            page.wait_for_timeout(300)
            _st, _invl = req(d["admin"], "GET", "/erp/api/sales/invoices?document_status=draft&limit=20")
            draft = next((x for x in (_invl.get("invoices") or []) if x.get("number") == "FAC-000001"), None)
            check("factura borrador guardada desde editor con cliente/linea y total backend",
                  draft is not None and draft.get("grand_total_cents") == 23600, (draft, _invl))
            check("facturacion: icono/FAB presente y shell con pestanas requeridas",
                  page.locator("#fab").count() == 1
                  and "Facturas" in page.locator(".fac-seg").inner_text()
                  and "Por facturar" in page.locator(".fac-seg").inner_text())

            # plantillas y personalizacion
            goto("/modules/facturacion/", 700)
            page.locator("#btnQuickSettings").click()
            page.locator("#facSettingsForm").wait_for(state="visible", timeout=4000)
            page.locator('[data-tpl-opt="modern"]').click()
            page.locator('#facSettingsForm input[name="color"]').fill("#123456")
            page.locator('#facSettingsForm input[name="footer"]').fill("Pie creado en browser")
            page.locator('#facSettingsForm input[name="contact"]').fill("contacto@ven.test")
            page.locator('#facSettingsForm [data-form-save]').click()
            page.locator("#facSettingsForm").wait_for(state="detached", timeout=6000)
            wait_toast("configuración")
            _st, _bs = req(d["admin"], "GET", "/erp/api/sales/billing-settings")
            _bs = _bs.get("settings") or {}
            check("facturacion: plantilla moderna, color, pie y contacto guardados",
                  _bs.get("template") == "modern" and _bs.get("color") == "#123456"
                  and _bs.get("footer") == "Pie creado en browser"
                  and ((_bs.get("issuer") or {}).get("legal_name") == "Ventas Test SRL"), _bs)

            # nueva factura con vista previa modern y emision con secuencia
            goto("/modules/facturacion/?accion=factura", 800)
            cp = page.locator("#facClientPicker")
            pick_option(cp, "Cliente Ventas", "Cliente Ventas SA")
            click_option(cp, "Cliente Ventas SA")
            lscope = page.locator("#facLines .fac-line").first.locator(".fac-line-product-picker")
            pick_option(lscope, "Laptop", "Laptop")
            click_option(lscope, "Laptop")
            line = page.locator("#facLines .fac-line").first
            line.locator(".ven-line-qty").fill("1")
            line.locator(".ven-line-price").fill("200.00")
            line.locator(".ven-line-tax").fill("0.18")
            page.wait_for_timeout(280)
            check("facturacion: vista previa en vivo usa plantilla moderna y pie personalizado",
                  page.locator("#facPreviewBody .invoice-rep.rep-modern").count() == 1
                  and "Pie creado en browser" in page.locator("#facPreviewBody").inner_text()
                  and "Cliente Ventas SA" in page.locator("#facPreviewBody").inner_text()
                  and "Servicio Factura Browser" not in page.locator("#facPreviewBody").inner_text(),
                  page.locator("#facPreviewBody").inner_text()[:260])
            page.locator("[data-form-save-issue]").click()
            page.locator("#facIssueForm").wait_for(state="visible", timeout=5000)
            page.locator("#facIssueSeq").select_option(d["seq_b01"])
            page.locator("#facIssueForm [data-form-save]").click()
            page.locator(".fac-detail").wait_for(state="visible", timeout=6000)
            page.wait_for_timeout(350)
            check("facturacion: emitir factura con secuencia muestra detalle y representacion historica",
                  "congelada" in page.locator(".fac-detail").inner_text()
                  and "B011" in page.locator(".fac-detail").inner_text(),
                  page.locator(".fac-detail").inner_text()[:260])
            _st, _il = req(d["admin"], "GET", "/erp/api/sales/invoices?document_status=issued&limit=20")
            issued = next((x for x in (_il.get("invoices") or []) if x.get("number") == "FAC-000002"), None) \
                or next((x for x in (_il.get("invoices") or []) if x.get("document_status") == "issued"), None)
            issued_id = issued["id"] if issued else ""
            check("facturacion: backend confirma factura emitida con comprobante B011 y estado financiero impagado",
                  issued is not None and issued.get("fiscal_document_number") == "B011"
                  and issued.get("financial_status") == "unpaid", issued)

            # representacion congelada: cambiar plantilla despues de emitir
            _st, _rep0 = req(d["admin"], "GET", "/erp/api/sales/invoices/%s/representation" % issued_id)
            rep0 = _rep0.get("representation") or {}
            _st, _ = req(d["admin"], "PATCH", "/erp/api/sales/billing-settings", {
                "template": "minimal", "color": "#abcdef", "footer": "Pie nuevo posterior"})
            page.keyboard.press("Escape")
            page.wait_for_timeout(250)
            goto("/modules/facturacion/?vista=facturas&q=" + urllib.parse.quote(issued["number"]), 700)
            page.locator("#invoicesList [data-fac-open]").first.click()
            page.locator(".fac-detail").wait_for(state="visible", timeout=5000)
            page.wait_for_timeout(250)
            check("facturacion: factura emitida conserva representacion moderna congelada tras cambiar plantilla",
                  page.locator("#facDetailRep .invoice-rep.rep-modern").count() == 1
                  and "Pie creado en browser" in page.locator("#facDetailRep").inner_text()
                  and "Pie nuevo posterior" not in page.locator("#facDetailRep").inner_text(),
                  page.locator("#facDetailRep").inner_text()[:260])
            _st, _rep1 = req(d["admin"], "GET", "/erp/api/sales/invoices/%s/representation" % issued_id)
            check("representacion emitida identica antes/despues de cambio de plantilla",
                  (_rep1.get("representation") or {}) == rep0)

            # acciones de documento: PDF, impresion, correo, WhatsApp
            with page.expect_download(timeout=8000) as dl:
                page.locator('[data-inv-action="pdf"]').click()
            _dl = dl.value
            _pdf_path = _dl.path()
            _pdf_bytes = open(_pdf_path, "rb").read() if _pdf_path else b""
            check("facturacion: boton PDF descarga archivo PDF valido",
                  _dl.suggested_filename.endswith(".pdf") and _pdf_bytes[:5] == b"%PDF-",
                  (_dl.suggested_filename, len(_pdf_bytes), _pdf_bytes[:10]))
            page.locator('[data-inv-action="print"]').click()
            page.locator("#facPrintArea .invoice-rep").wait_for(state="visible", timeout=4000)
            check("facturacion: impresion usa la representacion canonica",
                  page.locator("#facPrintArea .invoice-rep.rep-modern").count() == 1
                  and "Pie creado en browser" in page.locator("#facPrintArea").inner_text())
            page.locator("[data-print-close]").click()
            page.wait_for_timeout(200)
            page.locator('[data-inv-action="email"]').click()
            page.locator("#facMsgText").wait_for(state="visible", timeout=4000)
            check("facturacion: correo prepara mensaje local con representacion y no simula envio",
                  ("Factura " + issued["number"]) in page.locator("#facMsgText").input_value()
                  and "no envía" in page.locator(".dialog").last.inner_text().lower()
                  and page.locator('a[href^="mailto:"]').count() == 1)
            page.locator('.dialog [data-form-cancel]').last.click()
            page.wait_for_timeout(200)
            page.locator('[data-inv-action="whatsapp"]').click()
            page.locator("#facMsgText").wait_for(state="visible", timeout=4000)
            check("facturacion: WhatsApp prepara mensaje local sin integracion simulada",
                  issued["number"] in page.locator("#facMsgText").input_value()
                  and "no envía" in page.locator(".dialog").last.inner_text().lower()
                  and page.locator('a[href^="mailto:"]').count() == 0)
            page.locator('.dialog [data-form-cancel]').last.click()
            page.wait_for_timeout(200)

            # estado fiscal como punto de integracion
            page.locator('[data-inv-action="fiscal"]').click()
            page.locator("#facFiscalForm").wait_for(state="visible", timeout=4000)
            page.locator('#facFiscalForm select[name="status"]').select_option("accepted")
            page.locator("#facFiscalForm [data-form-save]").click()
            page.locator("#facFiscalForm").wait_for(state="detached", timeout=5000)
            wait_toast("fiscal")
            _st, _fi = req(d["admin"], "GET", "/erp/api/sales/invoices/" + issued_id)
            _fi = _fi.get("invoice") or {}
            check("facturacion: estado fiscal actualizado sin tocar documental ni financiero",
                  _fi.get("fiscal_status") == "accepted" and _fi.get("document_status") == "issued"
                  and _fi.get("financial_status") == "unpaid", _fi)

            # nota de credito desde detalle
            page.wait_for_timeout(300)
            page.locator("#invoicesList [data-fac-open]").first.click()
            page.locator(".fac-detail").wait_for(state="visible", timeout=5000)
            page.wait_for_timeout(200)
            page.locator('[data-inv-action="credit"]').click()
            page.locator("#facCreditForm").wait_for(state="visible", timeout=5000)
            page.wait_for_timeout(500)
            page.locator('#facCreditForm input[name="reason"]').fill("Ajuste browser")
            page.locator(".fac-credit-qty").first.fill("0.5")
            page.locator("#facCreditForm [data-form-save]").click()
            page.locator(".fac-detail").wait_for(state="visible", timeout=6000)
            page.wait_for_timeout(350)
            page.locator('[data-cn-action="issue"]').click()
            page.locator("#facCreditIssueForm").wait_for(state="visible", timeout=5000)
            page.locator('#facCreditIssueForm select[name="fiscal_sequence_id"]').select_option(d["seq_nc"])
            page.locator("#facCreditIssueForm [data-form-save]").click()
            page.locator("#facCreditIssueForm").wait_for(state="detached", timeout=6000)
            page.wait_for_timeout(700)
            _st, _cns = req(d["admin"], "GET", "/erp/api/sales/credit-notes?limit=20")
            _cn = next((x for x in (_cns.get("credit_notes") or []) if x.get("reason") == "Ajuste browser"), None)
            _st, _inv_cn = req(d["admin"], "GET", "/erp/api/sales/invoices/" + issued_id)
            check("facturacion: nota de credito creada y emitida con secuencia NC acredita saldo",
                  _cn is not None and _cn.get("status") == "issued"
                  and _cn.get("fiscal_document_number") == "NC1"
                  and (_inv_cn.get("invoice") or {}).get("credited_total_cents") == 11800
                  and (_inv_cn.get("invoice") or {}).get("balance_due_cents") == 11800, (_cn, _inv_cn.get("invoice")))
            page.keyboard.press("Escape")
            page.wait_for_timeout(250)

            # preferencia de vista tarjetas/tabla persistida por usuario
            goto("/modules/facturacion/?vista=facturas", 800)
            page.locator("#viewTableBtn").click()
            page.wait_for_timeout(450)
            page.reload(wait_until="networkidle")
            page.wait_for_timeout(700)
            _st, _pf = req(d["admin"], "GET", "/erp/api/prefs")
            check("facturacion: preferencia tabla se guarda y recuerda tras recargar",
                  page.locator("#viewTableBtn").get_attribute("aria-pressed") == "true"
                  and "fac-view-table" in (page.locator("#invoicesList").get_attribute("class") or "")
                  and (_pf.get("prefs") or {}).get("ui.facturacion.invoices.view") == "table",
                  (_pf, page.locator("#invoicesList").get_attribute("class")))
            page.locator("#invoicesSearch").fill(issued["number"])
            page.wait_for_timeout(600)
            check("facturacion: busqueda y filtros del listado funcionan",
                  page.locator("#invoicesList tbody tr").count() == 1
                  and issued["number"] in page.locator("#invoicesList").inner_text(),
                  (page.locator("#invoicesList tbody tr").count(), page.locator("#invoicesList").inner_text()[:220]))
            page.locator("#invoicesSearch").fill("")
            page.wait_for_timeout(400)
            page.locator("#viewCardsBtn").click()
            page.wait_for_timeout(350)

            # documentos fiscales y secuencias en Mas
            goto("/modules/facturacion/?vista=secuencias", 900)
            check("facturacion: alias secuencias abre Documentos fiscales con secuencias y comprobantes",
                  page.locator("#facPanelDocumentosFiscales").is_visible()
                  and page.locator("#seqList [data-fac-seq]").count() >= 2
                  and "B011" in page.locator("#fiscalDocsList").inner_text(),
                  (page.locator("#seqList").inner_text()[:120], page.locator("#fiscalDocsList").inner_text()[:180]))

            # Por facturar -> facturar entrega -> emision
            goto("/modules/facturacion/?vista=por-facturar", 900)
            pend_items = page.locator("#pendingList .fac-item")
            check("facturacion: Por facturar lista pedido y entrega pendientes",
                  pend_items.count() >= 2
                  and "Entrega" in page.locator("#pendingList").inner_text()
                  and "Pedido" in page.locator("#pendingList").inner_text(),
                  page.locator("#pendingList").inner_text()[:220])
            page.locator('[data-fac-pending-open="delivery:%s"]' % d["dispatch_id"]).click()
            page.locator("#facInvoiceForm").wait_for(state="visible", timeout=6000)
            page.wait_for_timeout(400)
            check("facturacion: editor desde entrega muestra origen, entrega y linea pendiente",
                  "entrega" in page.locator("#facInvoiceForm").inner_text().lower()
                  and page.locator("#facLines .fac-line").count() == 1
                  and "Laptop" in page.locator("#facLines").inner_text(),
                  page.locator("#facInvoiceForm").inner_text()[:260])
            page.locator("[data-form-save-issue]").click()
            page.locator("#facIssueForm").wait_for(state="visible", timeout=5000)
            page.locator("#facIssueSeq").select_option(d["seq_b01"])
            page.locator("#facIssueForm [data-form-save]").click()
            page.locator(".fac-detail").wait_for(state="visible", timeout=6000)
            page.wait_for_timeout(450)
            _st, _il2 = req(d["admin"], "GET", "/erp/api/sales/invoices?sales_dispatch_id=" + d["dispatch_id"])
            del_inv = next((x for x in (_il2.get("invoices") or []) if x.get("sales_dispatch_id") == d["dispatch_id"]), None)
            check("facturacion: factura desde entrega emitida y enlazada al despacho",
                  del_inv is not None and del_inv.get("document_status") == "issued"
                  and del_inv.get("grand_total_cents") == 35400, del_inv)

            # ================= Finanzas =================
            page.locator('[data-inv-action="pay"]').click()
            page.wait_for_url("**/modules/finanzas/**", timeout=6000)
            page.wait_for_timeout(900)
            check("finanzas: cobro precargado desde factura abre formulario con factura y monto",
                  page.locator("#finPaymentForm").is_visible()
                  and "accion=cobro" in page.url and "invoice_id=" + del_inv["id"] in page.url
                  and "amount=354.00" in page.url
                  and page.locator("#finPayAmount").input_value() == "354.00",
                  (page.url, page.locator("#finPayAmount").input_value() if page.locator("#finPayAmount").count() else "sin campo"))
            # sobrepago: validacion UI antes de metodo de pago y sin crear pago
            _st, _pb = req(d["admin"], "GET", "/erp/api/sales/payments?limit=200")
            _cnt_before = len(_pb.get("payments") or [])
            page.locator("#finPayAmount").fill("9999.00")
            page.locator("#finPaymentForm [data-form-save-post]").click()
            page.wait_for_timeout(350)
            _err = page.locator("#finPaymentForm [data-form-err]").inner_text()
            _st, _pa = req(d["admin"], "GET", "/erp/api/sales/payments?limit=200")
            check("finanzas: sobrepago rechazado en UI antes de metodo de pago y no crea cobro",
                  ("sobrepago" in _err.lower() or "superar" in _err.lower())
                  and len(_pa.get("payments") or []) == _cnt_before,
                  (_err, len(_pa.get("payments") or []), _cnt_before))
            # cobro parcial valido
            page.locator("#finPayAmount").fill("177.00")
            page.locator('#finPaymentForm select[name="payment_method_id"]').select_option(d["pm_bank"])
            page.locator('#finPaymentForm select[name="account_id"]').select_option("fa_bank")
            page.locator("#finPaymentForm [data-form-save-post]").click()
            page.locator(".fin-detail").wait_for(state="visible", timeout=6000)
            page.wait_for_timeout(450)
            _st, _invs = req(d["admin"], "GET", "/erp/api/sales/invoices/" + del_inv["id"])
            _di = _invs.get("invoice") or {}
            check("finanzas: cobro parcial contabilizado deja factura parcialmente pagada",
                  _di.get("paid_total_cents") == 17700 and _di.get("balance_due_cents") == 17700
                  and _di.get("financial_status") == "partially_paid", _di)
            page.keyboard.press("Escape")
            page.wait_for_timeout(250)

            # anticipo
            goto("/modules/finanzas/?vista=cobros", 800)
            _st, _cobs = req(d["admin"], "GET", "/erp/api/sales/payments?limit=200")
            check("finanzas: listado de cobros muestra el cobro contabilizado",
                  page.locator("#paymentsList .fin-item").count() >= 1
                  and "PAG-" in page.locator("#paymentsList").inner_text(), page.locator("#paymentsList").inner_text()[:180])
            page.locator("#btnNewPayment").click()
            page.locator("#finPaymentForm").wait_for(state="visible", timeout=5000)
            page.wait_for_timeout(400)
            pick_option(page.locator("#finPaymentForm"), "Cliente Ventas", "Cliente Ventas SA")
            click_option(page.locator("#finPaymentForm"), "Cliente Ventas SA")
            page.locator('#finPaymentForm input[name="amount"]').fill("100.00")
            page.locator('#finPaymentForm select[name="payment_method_id"]').select_option(d["pm_cash"])
            page.locator('#finPaymentForm select[name="account_id"]').select_option("fa_bank")
            page.locator("#finPaymentForm [data-form-save-post]").click()
            page.locator(".fin-detail").wait_for(state="visible", timeout=6000)
            page.wait_for_timeout(350)
            check("finanzas: anticipo creado y contabilizado sin aplicacion",
                  "anticipo" in page.locator(".fin-detail").inner_text().lower(),
                  page.locator(".fin-detail").inner_text()[:220])
            page.keyboard.press("Escape")
            page.wait_for_timeout(250)

            # aplicar anticipo desde pestana Anticipos
            goto("/modules/finanzas/?vista=anticipos", 900)
            check("finanzas: anticipo disponible en pestana Anticipos",
                  page.locator("#advancesList .fin-item").count() >= 1
                  and "100.00" in page.locator("#advancesList").inner_text(),
                  page.locator("#advancesList").inner_text()[:200])
            page.locator("#advancesList [data-adv-apply]").first.click()
            page.locator("#finApplyForm").wait_for(state="visible", timeout=5000)
            page.wait_for_timeout(450)
            inv_sel = page.locator("#finApplyInvoice")
            inv_sel.select_option(del_inv["id"])
            page.wait_for_timeout(200)
            page.locator("#finApplyAmount").fill("100.00")
            page.locator("#finApplyForm [data-form-save]").click()
            page.wait_for_timeout(900)
            _st, _invs2 = req(d["admin"], "GET", "/erp/api/sales/invoices/" + del_inv["id"])
            _di2 = _invs2.get("invoice") or {}
            check("finanzas: aplicacion de anticipo reduce saldo de la factura",
                  _di2.get("paid_total_cents") == 27700 and _di2.get("balance_due_cents") == 7700
                  and _di2.get("financial_status") == "partially_paid", _di2)
            page.keyboard.press("Escape")
            page.wait_for_timeout(250)

            # cartera, caja/bancos, movimientos, reversiones y cuentas por pagar
            goto("/modules/finanzas/?vista=cartera", 900)
            check("finanzas: cartera muestra factura con saldo pendiente",
                  del_inv["number"] in page.locator("#receivablesList").inner_text()
                  and "77.00" in page.locator("#receivablesList").inner_text(),
                  page.locator("#receivablesList").inner_text()[:220])
            goto("/modules/finanzas/?vista=caja-bancos", 850)
            check("finanzas: caja y bancos lista cuentas base fa_cash/fa_bank",
                  "Caja general" in page.locator("#accountsList").inner_text()
                  and "Banco general" in page.locator("#accountsList").inner_text(),
                  page.locator("#accountsList").inner_text()[:200])
            page.locator("#btnNewAccount").click()
            page.locator("#finAccountForm").wait_for(state="visible", timeout=4000)
            page.locator('#finAccountForm input[name="name"]').fill("Caja Browser")
            page.locator('#finAccountForm select[name="type"]').select_option("cash")
            page.locator("#finAccountForm [data-form-save]").click()
            page.locator("#finAccountForm").wait_for(state="detached", timeout=5000)
            page.wait_for_timeout(650)
            check("finanzas: crear cuenta de caja desde UI",
                  "Caja Browser" in page.locator("#accountsList").inner_text(),
                  page.locator("#accountsList").inner_text()[:220])
            page.locator("#btnMoreSections").click()
            page.locator(".fin-more-list").wait_for(state="visible", timeout=4000)
            page.wait_for_timeout(180)
            more_labels = page.locator(".fin-more-list [data-more-section] strong").all_inner_texts()
            check("finanzas: panel Mas expone Movimientos, Reversiones y Cuentas por pagar",
                  all(x in " ".join(more_labels) for x in ("Movimientos", "Reversiones", "Cuentas por pagar")),
                  more_labels)
            page.locator('.fin-more-list [data-more-section="movimientos"]').click()
            page.locator("#finPanelMovimientos").wait_for(state="visible", timeout=5000)
            page.wait_for_timeout(700)
            check("finanzas: movimientos muestran transacciones con cuenta",
                  page.locator("#movementsList .fin-item").count() >= 1
                  and ("Banco general" in page.locator("#movementsList").inner_text()
                       or "Caja general" in page.locator("#movementsList").inner_text()),
                  page.locator("#movementsList").inner_text()[:220])
            goto("/modules/finanzas/?vista=reversiones", 850)
            rev_count = page.locator("#reversibleList [data-rev-void]").count()
            check("finanzas: reversiones lista cobros contabilizados anulables", rev_count >= 1, rev_count)
            page.locator("#reversibleList [data-rev-void]").first.click()
            page.locator("#finVoidPayForm").wait_for(state="visible", timeout=4000)
            page.locator('#finVoidPayForm textarea[name="reason"]').fill("Reversion browser")
            page.locator("#finVoidPayForm [data-form-save]").click()
            page.locator("#finVoidPayForm").wait_for(state="detached", timeout=5000)
            page.wait_for_timeout(850)
            _st, _rv = req(d["admin"], "GET", "/erp/api/sales/finance/reversals")
            check("finanzas: reversion auditada con motivo visible en historial",
                  any(x.get("void_reason") == "Reversion browser" for x in (_rv.get("reversals") or []))
                  and "Reversion browser" in page.locator("#reversalsList").inner_text(),
                  (_rv.get("reversals"), page.locator("#reversalsList").inner_text()[:200]))
            goto("/modules/finanzas/?vista=cuentas-por-pagar", 750)
            check("finanzas: cuentas por pagar declara integracion pendiente",
                  "Compras" in page.locator("#finPanelCuentasPorPagar").inner_text()
                  or "pendiente" in page.locator("#finPanelCuentasPorPagar").inner_text().lower(),
                  page.locator("#finPanelCuentasPorPagar").inner_text()[:220])

            # ================= Contabilidad =================
            goto("/modules/contabilidad/", 650)
            check("contabilidad: shell con cuatro puntos de integracion y alcance fuera de alcance",
                  page.locator("#view-contabilidad").is_visible()
                  and page.locator(".con-card").count() == 4
                  and "fuera del alcance" in page.locator("#view-contabilidad").inner_text()
                  and "No se duplican operaciones" in page.locator("#view-contabilidad").inner_text(),
                  page.locator("#view-contabilidad").inner_text()[:240])
            con_links = page.locator('#conIntegrationPoints a[href^="/erp/modules/"]')
            check("contabilidad: enlaces a Facturacion, Finanzas y Ventas",
                  con_links.count() >= 4
                  and any("/modules/facturacion/" in (con_links.nth(i).get_attribute("href") or "") for i in range(con_links.count()))
                  and any("/modules/finanzas/" in (con_links.nth(i).get_attribute("href") or "") for i in range(con_links.count())),
                  con_links.count())

            # ================= Tarjetas de Facturas responsive (320..1280) =================
            long_client_name = "Corporación Importadora y Distribuidora de Servicios Industriales del Caribe SRL"
            _st, _lc = req(d["admin"], "POST", "/erp/api/contacts", {
                "name": long_client_name, "type": "company", "roles": ["cliente"],
                "email": "corporacion.caribe@ven.test", "phone": "809-555-7777"})
            long_cli = _id(_lc, "contact")
            _st, _li = req(d["admin"], "POST", "/erp/api/sales/invoices", {
                "contact_id": long_cli, "branch_id": "br_default",
                "issue_date": "2026-12-01", "due_date": "2026-12-15",
                "lines": [{"product_id": d["prod"], "variant_id": d["var"], "quantity": "3",
                           "unit_price": 123456789, "tax_rate": "0.18"}]})
            long_inv_id = _id(_li, "invoice")
            _st, _iss_long = req(d["admin"], "POST", "/erp/api/sales/invoices/%s/issue" % long_inv_id, {
                "issue_date": "2026-12-01", "due_date": "2026-12-15",
                "fiscal_sequence_id": d["seq_b01"], "idempotency_key": "browser-card-long"})
            _st, _fs_long = req(d["admin"], "POST", "/erp/api/sales/invoices/%s/fiscal-status" % long_inv_id,
                                {"status": "attention", "reason": "Caso de prueba de tarjetas"})
            _st, _long_detail = req(d["admin"], "GET", "/erp/api/sales/invoices/" + long_inv_id)
            long_inv = _long_detail.get("invoice") or {}
            check("datos de prueba de tarjetas: cliente largo, importe alto y tres estados",
                  long_inv_id and long_cli and long_inv.get("number")
                  and long_inv.get("contact_name") == long_client_name
                  and long_inv.get("grand_total_cents") == 437037033
                  and long_inv.get("document_status") == "issued"
                  and long_inv.get("fiscal_status") == "attention"
                  and long_inv.get("financial_status") == "overdue",
                  (long_inv.get("number"), long_inv.get("contact_name"), long_inv.get("grand_total_cents"),
                   long_inv.get("document_status"), long_inv.get("fiscal_status"), long_inv.get("financial_status")))
            expected_badges = ["Emitida", "Fiscal: Requiere atención", "Vencida"]
            measurements = []
            for w in (320, 360, 390, 430, 768, 1280):
                page.set_viewport_size({"width": w, "height": 900 if w > 430 else 844})
                goto("/modules/facturacion/?vista=facturas&q=" + urllib.parse.quote(long_inv["number"]), 650)
                if page.locator("#viewCardsBtn").get_attribute("aria-pressed") != "true":
                    page.locator("#viewCardsBtn").click()
                    page.wait_for_timeout(350)
                card_sel = '#invoicesList .fac-item[data-fac-id="%s"]' % long_inv_id
                page.locator(card_sel).wait_for(state="visible", timeout=6000)
                page.wait_for_timeout(180)
                geo = page.evaluate("""(args) => {
                  const [id, clientName, word, expected] = args;
                  const card = document.querySelector('#invoicesList .fac-item[data-fac-id="' + id + '"]');
                  if (!card) return {ok:false, reason:'sin tarjeta'};
                  const q = (sel) => card.querySelector(sel);
                  const main = q('.fac-item-main'), body = q('.fac-item-body'), title = q('.fac-item-title');
                  const avatar = q('.fac-avatar'), side = q('.fac-item-side'), amount = q('.fac-amount');
                  const badges = q('.fac-badges'), menu = q('.fac-menu-btn');
                  const badgeEls = Array.from(badges.querySelectorAll('.badge'));
                  const R = (el) => { const b = el.getBoundingClientRect(); return {left:b.left,right:b.right,top:b.top,bottom:b.bottom,width:b.width,height:b.height}; };
                  const overlap = (a, b) => Math.min(a.right, b.right) - Math.max(a.left, b.left) > 1
                    && Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top) > 1;
                  const c = R(card), m = R(main), bd = R(body), t = R(title), av = R(avatar);
                  const sd = R(side), am = R(amount), bg = R(badges), mn = R(menu);
                  const csCard = getComputedStyle(card), csTitle = getComputedStyle(title);
                  const docOverflow = document.documentElement.scrollWidth > window.innerWidth + 1;
                  const cardOverflow = card.scrollWidth > card.clientWidth + 1;
                  const bodyOverflow = body.scrollWidth > body.clientWidth + 1;
                  const titleOverflow = title.scrollWidth > title.clientWidth + 1;
                  const inside = [main, side, menu, body, title, amount, badges].every((el) => {
                    const r = R(el); return r.width > 0 && r.height > 0 && r.left >= c.left - 1 && r.right <= c.right + 1;
                  });
                  const titleText = title.textContent || '';
                  const tn = title.firstChild;
                  let wordRects = [];
                  if (tn && tn.nodeType === 3) {
                    const pos = titleText.indexOf(word);
                    if (pos >= 0) {
                      const range = document.createRange();
                      range.setStart(tn, pos); range.setEnd(tn, pos + word.length);
                      wordRects = Array.from(range.getClientRects()).filter((r) => r.width > 0)
                        .map((r) => ({left:r.left, right:r.right, top:r.top, bottom:r.bottom, width:r.width, height:r.height}));
                    }
                  }
                  const badgeInfo = badgeEls.map((el) => {
                    const r = R(el), cs = getComputedStyle(el);
                    return {text:(el.textContent || '').trim(), ...r,
                      scrollW:el.scrollWidth, clientW:el.clientWidth, scrollH:el.scrollHeight, clientH:el.clientHeight,
                      overflow:cs.overflow, textOverflow:cs.textOverflow, whiteSpace:cs.whiteSpace,
                      fontSize:parseFloat(cs.fontSize), lineHeight:cs.lineHeight};
                  });
                  const badgeOverlaps = [];
                  for (let i = 0; i < badgeInfo.length; i++) for (let j = i + 1; j < badgeInfo.length; j++) {
                    if (overlap(badgeInfo[i], badgeInfo[j])) badgeOverlaps.push([i, j]);
                  }
                  const csBadges = getComputedStyle(badges);
                  const csAmount = getComputedStyle(amount);
                  return {
                    ok:true, vw:window.innerWidth, display:csCard.display,
                    card:c, main:m, body:bd, title:t, avatar:av, side:sd, amount:am, badges:bg, menu:mn,
                    bodyWidth:bd.width, titleWidth:t.width, titleOverflow,
                    wordRects:wordRects.length, wordRectsData:wordRects, wordOk:wordRects.length === 1,
                    docOverflow, cardOverflow, bodyOverflow, inside,
                    mainSideOverlap:overlap(m, sd), mainMenuOverlap:overlap(m, mn), sideMenuOverlap:overlap(sd, mn),
                    amountBadgesOverlap:overlap(am, bg),
                    badgeOverlaps, flexWrap:csBadges.flexWrap, badgeTexts:badgeInfo.map((x) => x.text),
                    badgeRows:new Set(badgeInfo.map((x) => Math.round(x.top))).size, badgeInfo,
                    expectedBadges:expected,
                    amountText:(amount.textContent || '').trim(), amountFont:parseFloat(csAmount.fontSize),
                    amountOverflow:amount.scrollWidth > amount.clientWidth + 1,
                    amountWhiteSpace:csAmount.whiteSpace,
                    titleWordBreak:csTitle.wordBreak, titleOverflowWrap:csTitle.overflowWrap,
                    sideBelowMain:sd.top >= m.bottom - 1,
                    badgesBelowAmount:bg.top >= am.bottom - 1,
                    sideFullWidth:sd.left <= c.left + 1 && sd.right >= c.right - 1,
                    desktopRow:sd.left >= m.right - 1 && mn.left >= sd.right - 1 && Math.abs(sd.top - m.top) <= 2,
                    menuTag:menu.tagName, menuAria:menu.getAttribute('aria-label') || '',
                    menuVisible:mn.width > 0 && mn.height > 0 && mn.right <= c.right + 1,
                    targetNumber:card.innerText
                  };
                }""", [long_inv_id, long_client_name, "Corporación", expected_badges])
                check("tarjetas factura %d px: tarjeta localizada y sin solapamientos ni desbordamiento horizontal" % w,
                      geo.get("ok") and geo.get("inside")
                      and not geo.get("docOverflow") and not geo.get("cardOverflow")
                      and not geo.get("bodyOverflow") and not geo.get("titleOverflow")
                      and not geo.get("mainSideOverlap") and not geo.get("mainMenuOverlap")
                      and not geo.get("sideMenuOverlap") and not geo.get("amountBadgesOverlap"),
                      geo)
                check("tarjetas factura %d px: area principal amplia y nombre largo sin fragmentacion letra a letra" % w,
                      geo.get("bodyWidth", 0) >= 130
                      and geo.get("wordOk") and geo.get("wordRects") == 1
                      and geo.get("titleWordBreak") != "break-all"
                      and geo.get("titleOverflowWrap") != "anywhere"
                      and len(geo.get("wordRectsData") or []) == 1
                      and (geo.get("wordRectsData") or [{}])[0].get("width", 0) > 30,
                      {k: geo.get(k) for k in ("bodyWidth", "titleWidth", "wordRects", "wordRectsData",
                                               "titleWordBreak", "titleOverflowWrap", "main", "side", "card")})
                badge_ok = (geo.get("badgeTexts") == expected_badges and len(geo.get("badgeInfo") or []) == 3
                            and geo.get("flexWrap") == "wrap" and not geo.get("badgeOverlaps"))
                for bi in geo.get("badgeInfo") or []:
                    badge_ok = badge_ok and bi.get("width", 0) > 0 and bi.get("height", 0) > 0
                    badge_ok = badge_ok and bi.get("scrollW", 0) <= bi.get("clientW", 0) + 1
                    badge_ok = badge_ok and bi.get("scrollH", 0) <= bi.get("clientH", 0) + 1
                    badge_ok = badge_ok and bi.get("overflow") != "hidden" and bi.get("textOverflow") != "ellipsis"
                    badge_ok = badge_ok and bi.get("fontSize", 0) >= 10.5
                    badge_ok = badge_ok and bi.get("left", 0) >= geo.get("card", {}).get("left", 0) - 1
                    badge_ok = badge_ok and bi.get("right", 0) <= geo.get("card", {}).get("right", 0) + 1
                check("tarjetas factura %d px: importe legible y tres estados completos que pueden envolver" % w,
                      geo.get("amountText") == "RD$ 4,370,370.33"
                      and geo.get("amountFont", 0) >= 14 and not geo.get("amountOverflow")
                      and geo.get("amount", {}).get("width", 0) > 0
                      and geo.get("amount", {}).get("left", 0) >= geo.get("card", {}).get("left", 0) - 1
                      and geo.get("amount", {}).get("right", 0) <= geo.get("card", {}).get("right", 0) + 1
                      and badge_ok,
                      {"amountText": geo.get("amountText"), "amountFont": geo.get("amountFont"),
                       "amount": geo.get("amount"), "badgeTexts": geo.get("badgeTexts"),
                       "badgeOverlaps": geo.get("badgeOverlaps"), "badges": geo.get("badges"),
                       "badgeInfo": geo.get("badgeInfo"), "flexWrap": geo.get("flexWrap")})
                menu_min_w = 44 if w <= 720 else 38
                check("tarjetas factura %d px: menu de acciones visible, accesible y con area tactil" % w,
                      geo.get("menuTag") == "BUTTON"
                      and long_inv["number"] in (geo.get("menuAria") or "")
                      and geo.get("menuVisible") and geo.get("menu", {}).get("width", 0) >= menu_min_w - 0.5
                      and geo.get("menu", {}).get("height", 0) >= 44,
                      {k: geo.get(k) for k in ("menuTag", "menuAria", "menuVisible", "menu")})
                if w <= 720:
                    check("tarjetas factura %d px: distribucion movil con estados en fila inferior independiente" % w,
                          geo.get("display") == "grid" and geo.get("sideBelowMain")
                          and geo.get("badgesBelowAmount") and geo.get("sideFullWidth")
                          and (w != 320 or geo.get("badgeRows", 0) >= 2),
                          {k: geo.get(k) for k in ("display", "sideBelowMain", "badgesBelowAmount",
                                                   "sideFullWidth", "badgeRows", "main", "side", "badges", "amount")})
                else:
                    check("tarjetas factura %d px: escritorio conserva distribucion en columnas" % w,
                          geo.get("display") == "flex" and geo.get("desktopRow"),
                          {k: geo.get(k) for k in ("display", "desktopRow", "main", "side", "menu")})
                measurements.append({
                    "width": w, "body": round(geo.get("bodyWidth", 0), 1),
                    "title": round(geo.get("titleWidth", 0), 1),
                    "card": round(geo.get("card", {}).get("width", 0), 1),
                    "amount": geo.get("amountText"), "amountFont": geo.get("amountFont"),
                    "badges": geo.get("badgeTexts"), "badgeWrap": geo.get("flexWrap"),
                    "badgeRows": geo.get("badgeRows"),
                    "menu": [round(geo.get("menu", {}).get("width", 0), 1), round(geo.get("menu", {}).get("height", 0), 1)],
                    "overflow": [geo.get("docOverflow"), geo.get("cardOverflow"), geo.get("bodyOverflow")],
                    "overlaps": [geo.get("mainSideOverlap"), geo.get("mainMenuOverlap"),
                                 geo.get("sideMenuOverlap"), geo.get("amountBadgesOverlap"), geo.get("badgeOverlaps")],
                    "sideBelowMain": geo.get("sideBelowMain"), "badgesBelowAmount": geo.get("badgesBelowAmount"),
                    "desktopRow": geo.get("desktopRow")})
            print("MEDIDAS tarjetas factura:", json.dumps(measurements, ensure_ascii=False))
            # El menu de acciones sigue siendo accesible en movil tras la nueva distribucion
            page.set_viewport_size({"width": 390, "height": 844})
            goto("/modules/facturacion/?vista=facturas&q=" + urllib.parse.quote(long_inv["number"]), 650)
            page.locator('#invoicesList .fac-item[data-fac-id="%s"] .fac-menu-btn' % long_inv_id).click()
            page.locator(".popover .menu-item", has_text="Ver detalle").first.wait_for(state="visible", timeout=4000)
            check("tarjetas factura 390 px: menu de acciones abre el menu contextual",
                  "Ver detalle" in page.locator(".popover").inner_text())
            page.keyboard.press("Escape")
            page.wait_for_timeout(200)
            page.set_viewport_size({"width": 1280, "height": 900})
            page.wait_for_timeout(200)

            # ================= Responsive / movil =================
            page.set_viewport_size({"width": 390, "height": 844})
            goto("/modules/ventas/", 700)
            check("movil Ventas: barra inferior con Resumen/Cotizaciones/Pedidos/Seguimiento/Mas y sin facturacion",
                  page.locator("#moduleTabbar.ven-tabbar").is_visible()
                  and page.locator(".ven-seg").is_hidden()
                  and all(x in page.locator("#moduleTabbar").inner_text() for x in
                          ("Resumen", "Cotizaciones", "Pedidos", "Seguimiento", "Más"))
                  and "Facturas" not in page.locator("#moduleTabbar").inner_text(),
                  page.locator("#moduleTabbar").inner_text())
            goto("/modules/facturacion/?accion=factura", 850)
            check("movil Facturacion: editor en una columna y accion de vista previa",
                  page.locator("#facInvoiceForm").is_visible()
                  and page.locator(".fac-preview-pane").is_hidden()
                  and page.locator("#facPreviewMobileBtn").is_visible()
                  and page.locator("#moduleTabbar.fac-tabbar").is_visible(),
                  (page.locator(".fac-preview-pane").is_visible(),
                   page.locator("#facPreviewMobileBtn").is_visible(),
                   page.locator("#moduleTabbar.fac-tabbar").is_visible()))
            page.locator("#facPreviewMobileBtn").click()
            page.locator(".fac-preview-modal #facPrintArea .invoice-rep").wait_for(state="visible", timeout=5000)
            check("movil Facturacion: vista previa movil usa representacion canonica y cierra",
                  page.locator(".fac-preview-modal .invoice-rep").count() == 1)
            page.locator("[data-mprev-close]").click()
            page.wait_for_timeout(250)
            page.locator("#facInvoiceForm [data-form-cancel]").click()
            page.wait_for_timeout(200)
            page.locator('#moduleTabbar [data-mtab="facturas"]').click()
            page.wait_for_timeout(700)
            check("movil Facturacion: barra inferior abre Facturas",
                  page.locator("#facPanelFacturas").is_visible()
                  and page.locator("#invoicesList .fac-item").count() >= 1,
                  page.locator("#invoicesList").inner_text()[:180])
            page.keyboard.press("Escape")
            page.locator('#moduleTabbar [data-mtab="mas"]').click()
            page.locator(".fac-more-list").wait_for(state="visible", timeout=4000)
            check("movil Facturacion: Mas muestra Notas de credito y Documentos fiscales",
                  "Notas de crédito" in page.locator(".fac-more-list").inner_text()
                  and "Documentos fiscales" in page.locator(".fac-more-list").inner_text())
            page.keyboard.press("Escape")
            page.wait_for_timeout(200)
            page.set_viewport_size({"width": 1280, "height": 900})
            page.wait_for_timeout(250)

            # ================= Permisos member en UI =================
            mctx = browser.new_context(viewport={"width": 1280, "height": 900}, service_workers="block")
            mr = mctx.request.post(B + "/api/login", data={"username": "member@ven.test", "password": "member123"},
                                   headers={"X-ERP-Request": "1"})
            check("login member via contexto", mr.ok, mr.status)
            mpage = mctx.new_page()
            merrors, mpageerrors = [], []
            mpage.on("console", lambda m: merrors.append(m.text[:200]) if m.type == "error" else None)
            mpage.on("pageerror", lambda e: mpageerrors.append(str(e)[:200]))
            mpage.goto(B + "/modules/facturacion/?vista=facturas&q=" + urllib.parse.quote(issued["number"]),
                       wait_until="networkidle")
            mpage.wait_for_timeout(800)
            mpage.locator("#invoicesList [data-fac-open]").first.click()
            mpage.locator(".fac-detail").wait_for(state="visible", timeout=6000)
            mpage.wait_for_timeout(250)
            ma = mpage.locator(".fac-detail [data-inv-action]").all_inner_texts()
            check("member Facturacion: acciones especiales (estado fiscal/anular) ocultas",
                  "Estado fiscal" not in ma and "Anular factura" not in ma
                  and "Descargar PDF" in ma and "Nota de crédito" in ma
                  and not mpageerrors, (ma, merrors[:2], mpageerrors[:2]))
            mpage.keyboard.press("Escape")
            mpage.wait_for_timeout(200)
            mpage.goto(B + "/modules/facturacion/", wait_until="networkidle")
            mpage.wait_for_timeout(700)
            mpage.locator("#btnQuickSettings").click()
            mpage.locator("#facSettingsForm").wait_for(state="visible", timeout=4000)
            check("member Facturacion: configuracion de plantillas solo lectura sin guardar",
                  mpage.locator('#facSettingsForm [data-form-save]').count() == 0)
            mpage.keyboard.press("Escape")
            mpage.wait_for_timeout(200)
            mpage.goto(B + "/modules/ventas/", wait_until="networkidle")
            mpage.wait_for_timeout(700)
            check("member Ventas: carga sin errores y navegacion comercial",
                  mpage.locator("#view-ventas").is_visible() and not mpageerrors
                  and "Facturas" not in mpage.locator(".ven-seg").inner_text(),
                  (merrors[:2], mpageerrors[:2]))
            mpage.click("#btnQuickQuote")
            mpage.locator(".ven-quote-modal").wait_for(state="visible", timeout=4000)
            mpage.wait_for_timeout(350)
            mline = mpage.locator(".ven-quote-line").first.locator(".ven-line-product-picker")
            mline.locator("[data-picker-create]").click()
            mpage.wait_for_timeout(450)
            check("member Ventas: alta rapida de producto respeta permisos sin abrir formulario",
                  mpage.locator("#venQuickProductForm").count() == 0
                  and "Solo administradores" in mpage.locator("#toast").inner_text(),
                  (mpage.locator("#venQuickProductForm").count(), mpage.locator("#toast").inner_text()))
            mpage.keyboard.press("Escape")
            mctx.close()

            check("paginas nuevas sin errores JS durante el recorrido",
                  not pageerrors and not errors, (errors[:4], pageerrors[:4]))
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
