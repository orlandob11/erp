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
import hashlib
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
            "order_line": order_line, "dispatch_id": dispatch_id, "member_id": uid}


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
            errors, pageerrors, requested_urls = [], [], []
            page.on("console", lambda m: errors.append(m.text[:200]) if m.type == "error" else None)
            page.on("pageerror", lambda e: pageerrors.append(str(e)[:200]))
            page.on("request", lambda r: requested_urls.append(r.url))

            def goto(path, wait=500):
                page.goto(B + path, wait_until="networkidle")
                page.wait_for_timeout(wait)

            def read_toast():
                loc = page.locator("#toast:visible")
                return loc.last.inner_text().strip() if loc.count() else ""

            def wait_toast(contains="", timeout=5000):
                end = time.time() + timeout / 1000.0
                while time.time() < end:
                    t = read_toast()
                    if t and (not contains or contains.lower() in t.lower()):
                        return t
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

            def open_inv_menu(which, label=None, target=None):
                pg = target or page
                btn = pg.locator('.fac-detail [data-inv-menu="%s"]' % which).first
                if btn.get_attribute("aria-expanded") != "true":
                    btn.click()
                menu = pg.locator('.popover[role="menu"]')
                menu.wait_for(state="visible", timeout=4000)
                if label:
                    menu.locator(".menu-item", has_text=label).first.click()
                    pg.wait_for_timeout(180)
                return menu

            # ================= Home: cuatro modulos independientes =================
            goto("/", 700)
            tiles = page.locator(".app-tile")
            tile_ids = [tiles.nth(i).get_attribute("data-module") for i in range(tiles.count())]
            check("Home muestra Ventas, Facturacion, Finanzas y Contabilidad como modulos independientes",
                  all(k in tile_ids for k in ("ventas", "facturacion", "finanzas", "contabilidad")),
                  tile_ids)
            check("iconos de los cuatro modulos cargan sin errores JS",
                  not pageerrors and not errors, (errors[:2], pageerrors[:2]))
            icon_hashes = {}
            icon_srcs = {}
            for mid in ("ventas", "facturacion", "finanzas", "contabilidad"):
                ticon = page.locator('.app-tile[data-module="%s"] img.app-icon-img' % mid)
                icon_srcs[mid] = ticon.get_attribute("src") or ""
                nw = ticon.evaluate("(el) => el.complete ? el.naturalWidth : 0")
                icon_hashes[mid] = icon_srcs[mid]
            check("Home: cada modulo muestra su propio icono visible y diferenciado",
                  len({v for v in icon_hashes.values() if v}) == 4
                  and all(("/modules/%s/" % k) in v for k, v in icon_hashes.items())
                  and page.evaluate("() => Array.from(document.querySelectorAll('.app-tile[data-module] img.app-icon-img')).every(i => i.complete && i.naturalWidth > 0)"),
                  icon_hashes)
            for mid in ("ventas", "facturacion", "finanzas", "contabilidad"):
                r512 = ctx.request.get(B + "/modules/%s/icon-512.png" % mid)
                r192 = ctx.request.get(B + "/modules/%s/icon-192.png" % mid)
                check("icono %s descargable en 512 y 192 como PNG" % mid,
                      r512.ok and r192.ok and "image/png" in (r512.headers.get("content-type") or "")
                      and "image/png" in (r192.headers.get("content-type") or "")
                      and r512.body()[:8] == b"\x89PNG\r\n\x1a\n"
                      and r192.body()[:8] == b"\x89PNG\r\n\x1a\n",
                      (mid, r512.status, r192.status))
                # dimensiones reales desde cabecera IHDR (bytes 16..24)
                def _dims(raw):
                    return (int.from_bytes(raw[16:20], "big"), int.from_bytes(raw[20:24], "big"))
                check("icono %s mantiene dimensiones 512x512 y 192x192" % mid,
                      _dims(r512.body()) == (512, 512) and _dims(r192.body()) == (192, 192),
                      (mid, _dims(r512.body()), _dims(r192.body())))
            check("los cuatro iconos 512 tienen contenido binario distinto",
                  len({hashlib.sha256(ctx.request.get(B + "/modules/%s/icon-512.png" % mid).body()).hexdigest()
                       for mid in ("ventas", "facturacion", "finanzas", "contabilidad")}) == 4)
            goto("/modules/ventas/", 600)
            page.click("#btnHome")
            page.locator('.app-tile[data-module="ventas"]').wait_for(state="visible", timeout=6000)
            page.locator('.app-tile[data-module="ventas"]').click()
            page.locator("#view-ventas:visible").wait_for(state="visible", timeout=6000)
            page.wait_for_timeout(500)
            check("SPA navega de Home a Ventas sin recargar y conserva shell",
                  "/modules/ventas/" in page.url and page.locator("#view-ventas").is_visible())

            # ================= Ventas comercial =================
            check("Ventas carga sin errores JS y sin banner de datos base",
                  page.locator("#view-ventas").is_visible() and not pageerrors
                  and page.locator("#venLookupsBanner").is_hidden()
                  and read_toast() == "",
                  (errors[:2], pageerrors[:2], page.locator("#venLookupsBanner").inner_text(), read_toast()))
            check("Ventas no consulta payment-methods (lookups sin indice fuera de rango)",
                  not any("/api/sales/payment-methods" in u for u in requested_urls),
                  [u for u in requested_urls if "payment-methods" in u])
            seg_labels = page.locator(".ven-seg button").all_inner_texts()
            check("Ventas: navegacion comercial Resumen/Cotizaciones/Pedidos/Seguimiento/Mas sin facturacion/cobros/secuencias",
                  seg_labels == ["Resumen", "Cotizaciones", "Pedidos", "Seguimiento", "Más"]
                  and "Facturas" not in " ".join(seg_labels)
                  and page.locator("#moduleTabbar.ven-tabbar").is_hidden(), seg_labels)
            check("Ventas: resumen sin botones rapidos individuales y con FAB compartido visible",
                  page.locator(".ven-quick").count() == 0
                  and page.locator("#btnQuickQuote, #btnQuickOrder, #btnQuickTracking").count() == 0
                  and page.locator("#fab").is_visible()
                  and page.locator("#fab").get_attribute("aria-haspopup") == "menu"
                  and page.locator("#fab").get_attribute("aria-expanded") == "false",
                  (page.locator(".ven-quick").count(), page.locator("#fab").is_visible()))
            page.click('.ven-seg [data-tab-seg="cotizaciones"]')
            page.wait_for_timeout(280)
            _q_btn_ok = page.locator("#btnNewQuote").is_visible()
            page.click('.ven-seg [data-tab-seg="pedidos"]')
            page.wait_for_timeout(280)
            _o_btn_ok = page.locator("#btnNewOrder").is_visible()
            page.click("#btnMoreSections")
            page.locator("#venMoreSectionsPanel").wait_for(state="visible", timeout=4000)
            page.locator("#venMoreSectionsPanel [data-more-section='devoluciones']").click()
            page.wait_for_timeout(360)
            _r_btn_ok = page.locator("#btnNewReturn").is_visible()
            page.click('.ven-seg [data-tab-seg="resumen"]')
            page.wait_for_timeout(300)
            check("Ventas: accesos de creacion por seccion disponibles para admin",
                  _q_btn_ok and _o_btn_ok and _r_btn_ok,
                  (_q_btn_ok, _o_btn_ok, _r_btn_ok))
            # FAB: acciones contextuales, ARIA, teclado y cierre con foco
            page.locator("#fab").click()
            fab_menu = page.locator('.popover[role="menu"]')
            fab_menu.wait_for(state="visible", timeout=4000)
            page.wait_for_timeout(180)
            fab_labels = fab_menu.locator(".menu-item").all_inner_texts()
            check("Ventas FAB: menu contextual con Nueva cotizacion/Nuevo pedido/Nueva devolucion",
                  fab_labels == ["Nueva cotización", "Nuevo pedido", "Nueva devolución"]
                  and page.locator("#fab").get_attribute("aria-expanded") == "true",
                  (fab_labels, page.locator("#fab").get_attribute("aria-expanded")))
            check("Ventas FAB: menu recibe foco en el primer item y navega con teclado",
                  page.evaluate("() => document.activeElement && document.activeElement.classList.contains('menu-item')"),
                  page.evaluate("document.activeElement ? document.activeElement.textContent : ''"))
            page.keyboard.press("ArrowDown")
            check("Ventas FAB: ArrowDown mueve foco al segundo item",
                  page.evaluate("document.activeElement ? document.activeElement.textContent : ''") == "Nuevo pedido",
                  page.evaluate("document.activeElement ? document.activeElement.textContent : ''"))
            page.keyboard.press("Escape")
            page.wait_for_timeout(200)
            check("Ventas FAB: Escape cierra menu, actualiza aria-expanded y devuelve foco",
                  page.locator(".popover[role='menu']").count() == 0
                  and page.locator("#fab").get_attribute("aria-expanded") == "false"
                  and page.evaluate("document.activeElement.id || ''") == "fab",
                  (page.locator(".popover[role='menu']").count(),
                   page.locator("#fab").get_attribute("aria-expanded"),
                   page.evaluate("document.activeElement.id || ''")))
            # Cada accion contextual abre su flujo correspondiente
            page.locator("#fab").click()
            fab_menu.locator(".menu-item", has_text="Nuevo pedido").first.wait_for(state="visible", timeout=3000)
            fab_menu.locator(".menu-item", has_text="Nuevo pedido").first.click()
            page.locator("#venOrderForm").wait_for(state="visible", timeout=5000)
            page.locator("#venOrderForm [data-form-cancel]").click()
            page.locator("#venOrderForm").wait_for(state="detached", timeout=5000)
            page.locator("#fab").click()
            fab_menu.locator(".menu-item", has_text="Nueva devolución").first.wait_for(state="visible", timeout=3000)
            fab_menu.locator(".menu-item", has_text="Nueva devolución").first.click()
            page.locator("#venReturnForm").wait_for(state="visible", timeout=5000)
            page.locator("#venReturnForm [data-form-cancel]").click()
            page.locator("#venReturnForm").wait_for(state="detached", timeout=5000)
            check("Ventas FAB: acciones Nuevo pedido y Nueva devolucion abren sus modales",
                  page.locator("#venOrderForm, #venReturnForm").count() == 0)
            page.locator("#fab").click()
            fab_menu.locator(".menu-item", has_text="Nueva cotización").first.wait_for(state="visible", timeout=3000)
            fab_menu.locator(".menu-item", has_text="Nueva cotización").first.click()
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

            # ================= Ventas: apertura tolerante a fallos de lookups =================
            fctx = browser.new_context(viewport={"width": 1280, "height": 900}, service_workers="block")
            fresp = fctx.request.post(B + "/api/login", data={"username": "admin@ven.test", "password": "admin12345"},
                                      headers={"X-ERP-Request": "1"})
            check("login contexto de fallos de lookups", fresp.ok, fresp.status)
            fpage = fctx.new_page()
            fpage_errors = []
            fpage.on("pageerror", lambda e: fpage_errors.append(str(e)[:200]))

            # consulta opcional falla (500): el modulo abre y no bloquea
            fpage.route("**/api/org/warehouses**", lambda route: route.fulfill(
                status=500, content_type="application/json", body='{"error":"fallo simulado de almacenes"}'))
            fpage.goto(B + "/modules/ventas/", wait_until="networkidle")
            fpage.wait_for_timeout(700)
            check("Ventas: fallo de consulta opcional (almacenes) no impide abrir ni lanza JS",
                  fpage.locator("#view-ventas").is_visible() and not fpage_errors
                  and fpage.locator("#venLookupsBanner").is_hidden(),
                  (fpage_errors, fpage.locator("#venLookupsBanner").inner_text()))
            fpage.unroute("**/api/org/warehouses**")

            # respuesta valida vacia (variantes): abre normalmente
            fpage.route("**/api/sales/variants**", lambda route: route.fulfill(
                status=200, content_type="application/json", body='{"variants":[]}'))
            fpage.goto(B + "/modules/ventas/", wait_until="networkidle")
            fpage.wait_for_timeout(700)
            check("Ventas: respuesta vacia valida (variantes=[]) abre sin excepciones",
                  fpage.locator("#view-ventas").is_visible() and not fpage_errors
                  and fpage.locator("#venLookupsBanner").is_hidden(), fpage_errors)
            fpage.unroute("**/api/sales/variants**")

            # estructura inesperada en consulta indispensable: mensaje comprensible + reintento
            fpage.route("**/api/org/branches**", lambda route: route.fulfill(
                status=200, content_type="application/json", body='{"branches":"estructura-inesperada"}'))
            fpage.goto(B + "/modules/ventas/", wait_until="networkidle")
            fpage.wait_for_timeout(700)
            fpage.locator("#venLookupsBanner").wait_for(state="visible", timeout=5000)
            check("Ventas: estructura inesperada muestra mensaje recuperable sin excepcion JS",
                  fpage.locator("#view-ventas").is_visible() and not fpage_errors
                  and "No se pudieron cargar los datos base de Ventas" in fpage.locator("#venLookupsBanner").inner_text()
                  and fpage.locator("#venLookupsBanner [data-retry]").is_visible(),
                  (fpage_errors, fpage.locator("#venLookupsBanner").inner_text()))
            fpage.unroute("**/api/org/branches**")
            fpage.locator("#venLookupsBanner [data-retry]").click()
            fpage.locator("#venLookupsBanner").wait_for(state="hidden", timeout=5000)
            fpage.wait_for_timeout(500)
            check("Ventas: Reintentar recupera la carga normal tras corregir la respuesta",
                  fpage.locator("#venLookupsBanner").is_hidden() and not fpage_errors,
                  fpage_errors)

            # fallo de consulta indispensable (contactos 500): mensaje y recuperacion
            fpage.route("**/api/contacts**", lambda route: route.fulfill(
                status=500, content_type="application/json", body='{"error":"fallo simulado de contactos"}'))
            fpage.goto(B + "/modules/ventas/", wait_until="networkidle")
            fpage.wait_for_timeout(700)
            fpage.locator("#venLookupsBanner").wait_for(state="visible", timeout=5000)
            check("Ventas: fallo de consulta indispensable muestra banner comprensible sin excepcion JS",
                  fpage.locator("#view-ventas").is_visible() and not fpage_errors
                  and fpage.locator("#venLookupsBanner [data-retry]").is_visible()
                  and "clientes, sucursales o productos" in fpage.locator("#venLookupsBanner").inner_text(),
                  (fpage_errors, fpage.locator("#venLookupsBanner").inner_text()))
            fpage.unroute("**/api/contacts**")
            fpage.locator("#venLookupsBanner [data-retry]").click()
            fpage.locator("#venLookupsBanner").wait_for(state="hidden", timeout=5000)
            check("Ventas: reintento de contactos restaura banner y permite continuar",
                  not fpage_errors and fpage.locator("#venLookupsBanner").is_hidden(), fpage_errors)
            fctx.close()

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

            # Detalle: dos dropdowns Acciones / Exportar con ARIA y teclado
            check("facturacion: detalle agrupa acciones en dos controles Acciones y Exportar",
                  page.locator(".fac-detail [data-inv-menu]").count() == 2
                  and page.locator('.fac-detail [data-inv-menu="actions"]').inner_text().strip() == "Acciones"
                  and page.locator('.fac-detail [data-inv-menu="export"]').inner_text().strip() == "Exportar"
                  and page.locator('.fac-detail [data-inv-menu="actions"]').get_attribute("aria-haspopup") == "menu"
                  and page.locator('.fac-detail [data-inv-menu="actions"]').get_attribute("aria-expanded") == "false",
                  page.locator(".fac-detail [data-inv-menu]").all_inner_texts())
            actions_trig = page.locator('.fac-detail [data-inv-menu="actions"]')
            actions_trig.focus()
            page.keyboard.press("Enter")
            amenu = page.locator('.popover[role="menu"]')
            amenu.wait_for(state="visible", timeout=4000)
            page.wait_for_timeout(150)
            expected_actions = ["Cobrar en Finanzas", "Crear nota de crédito", "Consultar estado fiscal", "Anular factura"]
            check("facturacion: menu Acciones de factura emitida muestra solo acciones compatibles",
                  amenu.locator(".menu-item").all_inner_texts() == expected_actions
                  and actions_trig.get_attribute("aria-expanded") == "true"
                  and page.evaluate("() => document.activeElement && document.activeElement.classList.contains('menu-item')"),
                  (amenu.locator(".menu-item").all_inner_texts(), actions_trig.get_attribute("aria-expanded")))
            page.keyboard.press("ArrowDown")
            check("facturacion: menu Acciones navega con flecha",
                  page.evaluate("document.activeElement ? document.activeElement.textContent.trim() : ''") == "Crear nota de crédito",
                  page.evaluate("document.activeElement ? document.activeElement.textContent : ''"))
            page.keyboard.press("Escape")
            page.wait_for_timeout(180)
            check("facturacion: Escape cierra menu Acciones, actualiza ARIA y devuelve foco",
                  page.locator('.popover[role="menu"]').count() == 0
                  and actions_trig.get_attribute("aria-expanded") == "false"
                  and page.evaluate("() => document.activeElement && document.activeElement.getAttribute('data-inv-menu')") == "actions",
                  (page.locator('.popover[role="menu"]').count(), actions_trig.get_attribute("aria-expanded")))
            export_trig = page.locator('.fac-detail [data-inv-menu="export"]')
            export_trig.click()
            emenu = page.locator('.popover[role="menu"]')
            emenu.wait_for(state="visible", timeout=4000)
            page.wait_for_timeout(150)
            expected_exports = ["Descargar PDF", "Imprimir", "Preparar correo", "Preparar WhatsApp"]
            check("facturacion: menu Exportar muestra PDF/Imprimir/Correo/WhatsApp",
                  emenu.locator(".menu-item").all_inner_texts() == expected_exports
                  and export_trig.get_attribute("aria-expanded") == "true",
                  emenu.locator(".menu-item").all_inner_texts())
            # cierre por clic exterior
            page.locator("#facDetailRep").click(position={"x": 5, "y": 5})
            page.wait_for_timeout(180)
            check("facturacion: clic exterior cierra Exportar y sincroniza aria-expanded",
                  page.locator('.popover[role="menu"]').count() == 0
                  and export_trig.get_attribute("aria-expanded") == "false")
            # descarga PDF desde dropdown
            with page.expect_download(timeout=8000) as dl:
                open_inv_menu("export", "Descargar PDF")
            _dl = dl.value
            _pdf_path = _dl.path()
            _pdf_bytes = open(_pdf_path, "rb").read() if _pdf_path else b""
            check("facturacion: Exportar > Descargar PDF descarga archivo PDF valido",
                  _dl.suggested_filename.endswith(".pdf") and _pdf_bytes[:5] == b"%PDF-",
                  (_dl.suggested_filename, len(_pdf_bytes), _pdf_bytes[:10]))
            open_inv_menu("export", "Imprimir")
            page.locator("#facPrintArea .invoice-rep").wait_for(state="visible", timeout=4000)
            check("facturacion: Exportar > Imprimir usa la representacion canonica",
                  page.locator("#facPrintArea .invoice-rep.rep-modern").count() == 1
                  and "Pie creado en browser" in page.locator("#facPrintArea").inner_text())
            page.locator("[data-print-close]").click()
            page.wait_for_timeout(200)
            open_inv_menu("export", "Preparar correo")
            page.locator("#facMsgText").wait_for(state="visible", timeout=4000)
            check("facturacion: Exportar > Preparar correo no simula envio",
                  ("Factura " + issued["number"]) in page.locator("#facMsgText").input_value()
                  and "no envía" in page.locator(".dialog").last.inner_text().lower()
                  and page.locator('a[href^="mailto:"]').count() == 1)
            page.locator('.dialog [data-form-cancel]').last.click()
            page.wait_for_timeout(200)
            open_inv_menu("export", "Preparar WhatsApp")
            page.locator("#facMsgText").wait_for(state="visible", timeout=4000)
            check("facturacion: Exportar > Preparar WhatsApp no simula integracion",
                  issued["number"] in page.locator("#facMsgText").input_value()
                  and "no envía" in page.locator(".dialog").last.inner_text().lower()
                  and page.locator('a[href^="mailto:"]').count() == 0)
            page.locator('.dialog [data-form-cancel]').last.click()
            page.wait_for_timeout(200)

            # estado fiscal como punto de integracion desde menu Acciones
            open_inv_menu("actions", "Consultar estado fiscal")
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

            # nota de credito desde detalle (menu Acciones)
            page.wait_for_timeout(300)
            page.locator("#invoicesList [data-fac-open]").first.click()
            page.locator(".fac-detail").wait_for(state="visible", timeout=5000)
            page.wait_for_timeout(200)
            open_inv_menu("actions", "Crear nota de crédito")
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

            # Menus contextuales por estado: factura acreditada, borrador y anulada
            goto("/modules/facturacion/?vista=facturas&q=" + urllib.parse.quote(issued["number"]), 700)
            page.locator("#invoicesList [data-fac-open]").first.click()
            page.locator(".fac-detail").wait_for(state="visible", timeout=5000)
            page.wait_for_timeout(250)
            open_inv_menu("actions")
            _credited_actions = page.locator('.popover[role="menu"] .menu-item').all_inner_texts()
            check("facturacion: factura con credito aplicado ya no ofrece Anular",
                  "Anular factura" not in _credited_actions
                  and "Crear nota de crédito" in _credited_actions
                  and "Cobrar en Finanzas" in _credited_actions, _credited_actions)
            page.keyboard.press("Escape")
            page.keyboard.press("Escape")
            page.wait_for_timeout(250)
            _st, _draft_list = req(d["admin"], "GET", "/erp/api/sales/invoices?document_status=draft&limit=20")
            _draft_inv = next((x for x in (_draft_list.get("invoices") or []) if x.get("number") == "FAC-000001"), None)
            if _draft_inv:
                goto("/modules/facturacion/?vista=facturas&q=FAC-000001", 700)
                page.locator("#invoicesList [data-fac-open]").first.click()
                page.locator(".fac-detail").wait_for(state="visible", timeout=5000)
                page.wait_for_timeout(200)
                open_inv_menu("actions")
                _draft_actions = page.locator('.popover[role="menu"] .menu-item').all_inner_texts()
                page.keyboard.press("Escape")
                page.wait_for_timeout(150)
                open_inv_menu("export")
                _draft_exports = page.locator('.popover[role="menu"] .menu-item').all_inner_texts()
                check("facturacion: borrador muestra Editar/Emitir/Eliminar y Exportar solo PDF",
                      _draft_actions == ["Editar borrador", "Emitir factura", "Eliminar borrador"]
                      and _draft_exports == ["Descargar PDF"],
                      (_draft_actions, _draft_exports))
                page.keyboard.press("Escape")
                page.keyboard.press("Escape")
                page.wait_for_timeout(200)
            # factura anulada sin acciones compatibles
            _st, _vi = req(d["admin"], "POST", "/erp/api/sales/invoices", {
                "contact_id": d["cli"], "branch_id": "br_default",
                "lines": [{"product_id": d["prod"], "variant_id": d["var"], "quantity": "1",
                           "unit_price": 1000, "tax_rate": "0"}]})
            _vid = _id(_vi, "invoice")
            req(d["admin"], "POST", "/erp/api/sales/invoices/%s/issue" % _vid, {
                "idempotency_key": "browser-void-menu-issue"})
            req(d["admin"], "POST", "/erp/api/sales/invoices/%s/void" % _vid, {"reason": "Prueba de menu anulada"})
            _st, _vd = req(d["admin"], "GET", "/erp/api/sales/invoices/" + _vid)
            _vnum = (_vd.get("invoice") or {}).get("number")
            goto("/modules/facturacion/?vista=facturas&q=" + urllib.parse.quote(_vnum or ""), 700)
            page.locator("#invoicesList [data-fac-open]").first.click()
            page.locator(".fac-detail").wait_for(state="visible", timeout=5000)
            page.wait_for_timeout(200)
            check("facturacion: factura anulada no muestra boton Acciones incompatible",
                  page.locator('.fac-detail [data-inv-menu="actions"]').count() == 0)
            open_inv_menu("export")
            _void_exports = page.locator('.popover[role="menu"] .menu-item').all_inner_texts()
            check("facturacion: factura anulada solo permite Exportar PDF e Imprimir",
                  _void_exports == ["Descargar PDF", "Imprimir"], _void_exports)
            page.keyboard.press("Escape")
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
            open_inv_menu("actions", "Cobrar en Finanzas")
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

            # ================= Tabla de detalle de factura: descripciones y columnas =================
            _st, _tinv = req(d["admin"], "POST", "/erp/api/sales/invoices", {
                "contact_id": d["cli"], "branch_id": "br_default",
                "issue_date": "2026-12-02", "due_date": "2026-12-20",
                "lines": [
                    {"description_snapshot": "Descripción corta", "sku_snapshot": "SKU-CORTO",
                     "quantity": "1", "unit_price": 12500, "tax_rate": "0.18"},
                    {"description_snapshot": "Servicio integral de instalación, configuración y soporte técnico especializado para infraestructura empresarial",
                     "sku_snapshot": "SKU-LARGO-2026-001", "quantity": "2", "unit_price": 25000, "tax_rate": "0.18"},
                    {"product_id": d["prod"], "variant_id": d["var"], "quantity": "3",
                     "unit_price": 10000, "tax_rate": "0.18"}]})
            table_inv_id = _id(_tinv, "invoice")
            req(d["admin"], "POST", "/api/sales/invoices/%s/issue" % table_inv_id, {
                "issue_date": "2026-12-02", "due_date": "2026-12-20", "idempotency_key": "browser-table-detail"})
            _st, _tdet = req(d["admin"], "GET", "/api/sales/invoices/" + table_inv_id)
            table_inv = _tdet.get("invoice") or {}
            check("datos de tabla de factura: lineas corta/larga, SKU, unidad y multiples filas",
                  table_inv_id and table_inv.get("lines") and len(table_inv.get("lines")) == 3
                  and (table_inv.get("lines") or [{}])[0].get("sku_snapshot") == "SKU-CORTO"
                  and (table_inv.get("lines") or [{}])[1].get("sku_snapshot") == "SKU-LARGO-2026-001",
                  table_inv.get("lines"))
            _pdfr = ctx.request.get(B + "/api/sales/invoices/%s/pdf" % table_inv_id)
            _praw = _pdfr.body() if _pdfr.ok else b""
            check("PDF de factura conserva descripcion larga y SKU de la representacion",
                  _pdfr.ok and _praw[:5] == b"%PDF-" and b"SKU-LARGO-2026-001" in _praw
                  and b"infraestructura" in _praw and b"empresarial" in _praw,
                  (_pdfr.status, len(_praw)))
            table_geo = {}
            for tw in (1280, 390):
                page.set_viewport_size({"width": tw, "height": 900 if tw > 430 else 844})
                goto("/modules/facturacion/?vista=facturas&q=" + urllib.parse.quote(table_inv["number"]), 700)
                if page.locator("#viewCardsBtn").get_attribute("aria-pressed") != "true":
                    page.locator("#viewCardsBtn").click()
                    page.wait_for_timeout(350)
                page.locator("#invoicesList [data-fac-open]").first.click()
                page.locator(".fac-detail .rep-table").wait_for(state="visible", timeout=6000)
                page.wait_for_timeout(250)
                g = page.evaluate("""() => {
                  const detail = document.querySelector('.fac-detail');
                  const dialog = detail ? detail.closest('.dialog') : null;
                  const wrap = detail ? detail.querySelector('.rep-table-wrap') : null;
                  const table = detail ? detail.querySelector('.rep-table') : null;
                  if (!dialog || !wrap || !table) return {ok:false, reason:'sin tabla'};
                  const R = (el) => { const b = el.getBoundingClientRect(); return {left:b.left,right:b.right,top:b.top,bottom:b.bottom,width:b.width,height:b.height}; };
                  const heads = Array.from(table.querySelectorAll('thead th'));
                  const rows = Array.from(table.querySelectorAll('tbody tr'));
                  const descCell = rows[1] && rows[1].querySelector('.rep-desc-cell');
                  const longDesc = rows[1] && rows[1].querySelector('.rep-desc');
                  const descWidth = descCell ? descCell.getBoundingClientRect().width : 0;
                  const numericWidths = heads.slice(2).map((h) => h.getBoundingClientRect().width);
                  const ts = getComputedStyle(table), ds = getComputedStyle(longDesc);
                  let wordRects = [];
                  if (longDesc && longDesc.firstChild && longDesc.firstChild.nodeType === 3) {
                    const txt = longDesc.firstChild.textContent || '';
                    const word = 'especializado';
                    const pos = txt.indexOf(word);
                    if (pos >= 0) {
                      const range = document.createRange();
                      range.setStart(longDesc.firstChild, pos); range.setEnd(longDesc.firstChild, pos + word.length);
                      wordRects = Array.from(range.getClientRects()).filter((r) => r.width > 0)
                        .map((r) => ({left:r.left,right:r.right,top:r.top,bottom:r.bottom,width:r.width}));
                    }
                  }
                  let lineRects = [];
                  if (longDesc) {
                    const lr = document.createRange(); lr.selectNodeContents(longDesc);
                    lineRects = Array.from(lr.getClientRects()).filter((r) => r.width > 1 && r.height > 1);
                  }
                  const skuEls = Array.from(table.querySelectorAll('.rep-sub')).map((el) => ({
                    text:(el.textContent || '').trim(), ...R(el),
                    clipped: el.scrollWidth > el.clientWidth + 1 || el.scrollHeight > el.clientHeight + 1,
                    wordBreak: getComputedStyle(el).wordBreak, overflowWrap: getComputedStyle(el).overflowWrap
                  }));
                  const units = Array.from(table.querySelectorAll('.rep-unit')).map((el) => ({text:(el.textContent || '').trim(), ...R(el)}));
                  const numericCells = Array.from(table.querySelectorAll('tbody td.rep-right'));
                  const rightAligned = numericCells.length > 0 && numericCells.every((el) => {
                    const a = getComputedStyle(el).textAlign; return a === 'right' || a === 'end';
                  });
                  const rowHeight = rows[1] ? rows[1].getBoundingClientRect().height : 0;
                  return {
                    ok:true, vw:window.innerWidth,
                    dialog:R(dialog), wrap:R(wrap), table:R(table), heads:heads.map((h) => R(h)),
                    descWidth, numericWidths, tableFontSize:parseFloat(ts.fontSize),
                    descFont:parseFloat(ds.fontSize), descWordBreak:ds.wordBreak, descOverflowWrap:ds.overflowWrap,
                    descHyphens:ds.hyphens, wordRects, wordOk:wordRects.length === 1,
                    lineCount:lineRects.length, longDescHeight:longDesc ? longDesc.getBoundingClientRect().height : 0,
                    rowHeight, rows:rows.length, skuEls, units, rightAligned,
                    wrapOverflowX:getComputedStyle(wrap).overflowX,
                    wrapScrollable:wrap.scrollWidth > wrap.clientWidth + 1,
                    wrapOverflow:wrap.scrollWidth > wrap.clientWidth + 1,
                    tableOverflow:table.scrollWidth > table.clientWidth + 1,
                    docOverflow:document.documentElement.scrollWidth > window.innerWidth + 1,
                    dialogInside: dialog.getBoundingClientRect().left >= -1 && dialog.getBoundingClientRect().right <= window.innerWidth + 1,
                    tableInsideWrap: table.getBoundingClientRect().left >= wrap.getBoundingClientRect().left - 1
                      && table.getBoundingClientRect().right <= wrap.getBoundingClientRect().right + 1 || wrap.scrollWidth > wrap.clientWidth
                  };
                }""")
                table_geo[tw] = g
                check("tabla factura %d px: columna Descripcion amplia y columnas numericas equilibradas" % tw,
                      g.get("ok") and g.get("descWidth", 0) >= 220
                      and g.get("descWidth", 0) / max(1, g.get("table", {}).get("width", 1)) >= 0.30
                      and all(40 <= nw <= 125 for nw in g.get("numericWidths") or [])
                      and g.get("rightAligned") and g.get("rows") == 3
                      and not g.get("docOverflow") and g.get("dialogInside"),
                      {k: g.get(k) for k in ("descWidth", "numericWidths", "table", "wrap", "dialog",
                                             "rows", "rightAligned", "docOverflow", "dialogInside")})
                check("tabla factura %d px: descripcion larga con salto natural sin fragmentacion letra a letra" % tw,
                      g.get("wordOk") and isinstance(g.get("wordRects"), list)
                      and len(g.get("wordRects") or []) == 1
                      and (g.get("wordRects") or [{}])[0].get("width", 0) > 30
                      and g.get("descWordBreak") == "normal"
                      and g.get("descOverflowWrap") == "break-word" and g.get("descHyphens") == "none"
                      and g.get("lineCount") >= 2 and g.get("longDescHeight", 0) >= 24
                      and g.get("descFont", 0) >= 10.5,
                      {k: g.get(k) for k in ("wordRects", "wordOk", "lineCount", "longDescHeight",
                                             "descWordBreak", "descOverflowWrap", "descHyphens", "descFont")})
                sku_ok = (len(g.get("skuEls") or []) >= 2
                          and any(x["text"] == "SKU SKU-CORTO" and not x["clipped"] for x in g["skuEls"])
                          and any(x["text"] == "SKU SKU-LARGO-2026-001" and not x["clipped"] for x in g["skuEls"])
                          and all(x["wordBreak"] != "break-all" and x["overflowWrap"] != "anywhere" for x in g["skuEls"]))
                units_ok = (len(g.get("units") or []) >= 1
                            and any(x["text"] and x["width"] > 0 and x["height"] > 0 for x in g["units"]))
                check("tabla factura %d px: SKU y unidades legibles sin recorte" % tw,
                      sku_ok and units_ok and g.get("wrapOverflowX") in ("auto", "scroll")
                      and not g.get("tableOverflow"),
                      {k: g.get(k) for k in ("skuEls", "units", "wrapOverflowX", "tableOverflow")})
                if tw == 1280:
                    check("tabla factura escritorio: contenedor sin desplazamiento horizontal innecesario",
                          not g.get("wrapScrollable"), (g.get("wrap"), g.get("table")))
                    open_inv_menu("export", "Imprimir")
                    page.locator("#facPrintArea .rep-table").wait_for(state="visible", timeout=4000)
                    check("tabla factura: impresion conserva descripcion larga, SKU y tres filas",
                          page.locator("#facPrintArea .rep-table tbody tr").count() == 3
                          and "infraestructura empresarial" in page.locator("#facPrintArea").inner_text()
                          and "SKU SKU-LARGO-2026-001" in page.locator("#facPrintArea").inner_text())
                    page.locator("[data-print-close]").click()
                    page.wait_for_timeout(200)
                else:
                    check("tabla factura movil: desplazamiento horizontal contenido dentro del modal",
                          g.get("wrapScrollable") and g.get("wrapOverflowX") == "auto"
                          and not g.get("docOverflow"), (g.get("wrap"), g.get("table")))
                page.keyboard.press("Escape")
                page.wait_for_timeout(250)
            print("MEDIDAS tabla factura:", json.dumps({str(k): {kk: v.get(kk) for kk in
                ("descWidth", "numericWidths", "table", "lineCount", "descFont", "wrapScrollable", "docOverflow")}
                for k, v in table_geo.items()}, ensure_ascii=False))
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
            seguir = page.locator('#moduleTabbar.ven-tabbar [data-mtab="seguimiento"]')
            seguir_ico = seguir.locator("svg.ico")
            seguir_box = seguir_ico.bounding_box() if seguir_ico.count() else None
            check("movil Ventas: icono de Seguimiento (truck) se renderiza visible y reconocible",
                  seguir.is_visible() and seguir_ico.count() == 1
                  and seguir_ico.locator("path,circle").count() >= 2
                  and bool(seguir_box) and seguir_box["width"] >= 18 and seguir_box["height"] >= 18
                  and seguir.locator(".nav-ico").inner_html().find("M10 17h4") >= 0,
                  (seguir_box, seguir.locator(".nav-ico").inner_html()[:120] if seguir.count() else ""))
            mob_fab = page.evaluate("""() => {
              const vis = (el) => { const cs = getComputedStyle(el), r = el.getBoundingClientRect();
                return cs.display !== 'none' && cs.visibility !== 'hidden' && r.width > 0 && r.height > 0; };
              const fabs = Array.from(document.querySelectorAll('#fab')).filter(vis);
              const bars = Array.from(document.querySelectorAll('#moduleTabbar')).filter(vis);
              if (fabs.length !== 1 || bars.length !== 1) return {ok:false, fabs:fabs.length, bars:bars.length};
              const fab = fabs[0], bar = bars[0];
              const f = fab.getBoundingClientRect(), b = bar.getBoundingClientRect();
              return {ok:true, visible: true, count: fabs.length,
                fab:[f.left,f.top,f.right,f.bottom], bar:[b.left,b.top,b.right,b.bottom],
                vw:innerWidth, vh:innerHeight};
            }""")
            check("movil Ventas: FAB unico, dentro del viewport y por encima del Tab bar",
                  mob_fab.get("ok") and mob_fab.get("visible") and mob_fab.get("count") == 1
                  and mob_fab["fab"][0] >= 0 and mob_fab["fab"][2] <= mob_fab["vw"] + 1
                  and mob_fab["fab"][1] >= 0 and mob_fab["fab"][3] <= mob_fab["bar"][1] + 1,
                  mob_fab)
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

            # ================= Auditoria visual responsive Ventas y Facturacion =================
            _st, _lq = req(d["admin"], "POST", "/api/sales/quotes", {
                "contact_id": long_cli, "branch_id": "br_default",
                "lines": [{"product_id": d["prod"], "variant_id": d["var"], "quantity": "3",
                           "unit_price": 123456789, "tax_rate": "0.18"}]})
            long_quote = _lq.get("quote") or {}
            check("datos de auditoria Ventas: cotizacion con cliente largo e importe alto",
                  long_quote.get("id") and long_quote.get("number")
                  and long_quote.get("grand_total_cents") == 437037033,
                  long_quote)
            audit_widths = (320, 360, 390, 430, 768, 1024, 1280)
            audit_summary = []
            audit_js = """(sel) => {
              const root = document.querySelector(sel);
              if (!root) return {ok:false, reason:'sin vista'};
              const vw = window.innerWidth, vh = window.innerHeight;
              const visible = (el) => {
                const cs = getComputedStyle(el), r = el.getBoundingClientRect();
                return cs.display !== 'none' && cs.visibility !== 'hidden' && r.width > 0 && r.height > 0;
              };
              const scrollAncestor = (el) => !!el.closest('.ven-seg,.fac-seg,.fac-table-wrap,.rep-table-wrap,.popover,.dialog-backdrop,.module-tabbar,#fab');
              const docOverflow = document.documentElement.scrollWidth > vw + 1;
              const rootR = root.getBoundingClientRect();
              const bad = [];
              root.querySelectorAll('button,a,input,select,textarea').forEach((el) => {
                if (!visible(el) || scrollAncestor(el)) return;
                const r = el.getBoundingClientRect();
                if (r.left < -1 || r.right > vw + 1) {
                  bad.push(((el.id ? '#' + el.id : el.tagName) + ':' + (el.textContent || el.getAttribute('aria-label') || '').trim().slice(0, 22)
                    + ':' + Math.round(r.left) + '-' + Math.round(r.right)));
                }
              });
              const fixed = Array.from(document.querySelectorAll('#fab, #moduleTabbar'))
                .filter((el) => visible(el) && el.getBoundingClientRect().width > 0);
              const fixedRects = fixed.map((el) => ({id:el.id, r:el.getBoundingClientRect()}));
              const overlap = (a, b) => Math.min(a.right, b.right) - Math.max(a.left, b.left) > 1
                && Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top) > 1;
              const hiddenByFixed = [];
              Array.from(root.querySelectorAll('button,a,input,select,textarea')).forEach((el) => {
                if (!visible(el) || scrollAncestor(el)) return;
                const r = el.getBoundingClientRect();
                fixedRects.forEach((f) => { if (overlap(r, f.r)) hiddenByFixed.push(((el.id ? '#' + el.id : el.tagName) + ':' + (el.textContent || '').trim().slice(0, 22))); });
              });
              return {ok:true, docOverflow, rootOverflow: rootR.right > vw + 1 || rootR.left < -1,
                bad:bad.slice(0, 6), hiddenByFixed:hiddenByFixed.slice(0, 6),
                fixed:fixedRects.map((f) => ({id:f.id, left:Math.round(f.r.left), right:Math.round(f.r.right),
                  top:Math.round(f.r.top), bottom:Math.round(f.r.bottom)}))};
            }"""
            def audit_view(sel):
                page.evaluate("() => window.scrollTo(0, document.documentElement.scrollHeight)")
                page.wait_for_timeout(90)
                res = page.evaluate(audit_js, sel)
                page.evaluate("() => window.scrollTo(0, 0)")
                page.wait_for_timeout(50)
                return res
            for aw in audit_widths:
                page.set_viewport_size({"width": aw, "height": 900 if aw > 430 else 844})
                # Ventas: todas las vistas principales
                goto("/modules/ventas/?vista=resumen", 650)
                v_fail = []
                tab_labels = page.evaluate("""() => {
                  const nav = document.querySelector('#moduleTabbar.ven-tabbar');
                  if (!nav) return {visible:false, ok:true};
                  const r = nav.getBoundingClientRect();
                  const visible = getComputedStyle(nav).display !== 'none' && r.width > 0 && r.height > 0;
                  if (!visible) return {visible:false, ok:true};
                  const items = Array.from(nav.querySelectorAll('.nav-btn')).map((b) => {
                    const sp = b.lastElementChild;
                    const sb = sp ? sp.getBoundingClientRect() : null;
                    const cs = sp ? getComputedStyle(sp) : null;
                    const br = b.getBoundingClientRect();
                    return {text:(sp ? sp.textContent : '').trim(), btnW:br.width, labelW:sb ? sb.width : 0,
                      labelH:sb ? sb.height : 0, scrollW:sp ? sp.scrollWidth : 0, clientW:sp ? sp.clientWidth : 0,
                      whiteSpace:cs ? cs.whiteSpace : '', overflowWrap:cs ? cs.overflowWrap : '',
                      fontSize:cs ? parseFloat(cs.fontSize) : 0, lineHeight:cs ? parseFloat(cs.lineHeight) : 0};
                  });
                  const ok = items.length === 5 && items.every((it) =>
                    it.text && it.scrollW <= it.clientW + 1 && it.labelH <= it.lineHeight * 1.8 + 2
                    && it.labelW > 0 && it.whiteSpace === 'nowrap' && it.overflowWrap !== 'anywhere');
                  return {visible:true, ok, items};
                }""")
                if not tab_labels.get("ok"):
                    v_fail.append({"view": "tabbar-labels", "geo": tab_labels})
                # Ventas: todas las vistas principales
                for v in ("resumen", "cotizaciones", "pedidos", "seguimiento", "devoluciones"):
                    page.evaluate("(id) => { if (window.ERP && ERP.setActiveTab) ERP.setActiveTab(id); }", v)
                    page.wait_for_timeout(420)
                    g = audit_view("#view-ventas")
                    if (not g.get("ok") or g.get("docOverflow") or g.get("rootOverflow")
                            or g.get("bad") or g.get("hiddenByFixed")):
                        v_fail.append({"view": v, "geo": g})
                # modal de cotizacion: dentro del viewport, sin desbordamiento interno
                page.evaluate("() => { if (window.ERP && ERP.setActiveTab) ERP.setActiveTab('resumen'); }")
                page.wait_for_timeout(300)
                page.locator("#fab").click()
                page.locator('.popover[role="menu"] .menu-item', has_text="Nueva cotización").first.wait_for(state="visible", timeout=4000)
                page.locator('.popover[role="menu"] .menu-item', has_text="Nueva cotización").first.click()
                page.locator("#venQuoteForm").wait_for(state="visible", timeout=5000)
                page.wait_for_timeout(260)
                qgeo = page.evaluate("""() => {
                  const dlg = document.querySelector('.dialog-backdrop .ven-quote-modal') || document.querySelector('.ven-quote-modal');
                  if (!dlg) return {ok:false};
                  const r = dlg.getBoundingClientRect();
                  const sc = dlg.querySelector('.ven-quote-scroll');
                  const ft = dlg.querySelector('.ven-quote-footer');
                  const fr = ft ? ft.getBoundingClientRect() : null;
                  return {ok:true, left:r.left, right:r.right, top:r.top, bottom:r.bottom,
                    vw:innerWidth, vh:innerHeight,
                    inside:r.left >= -1 && r.right <= innerWidth + 1 && r.top >= -1 && r.bottom <= innerHeight + 1,
                    scrollOverflow: sc ? sc.scrollWidth > sc.clientWidth + 2 : false,
                    footerVisible: fr ? (fr.top >= 0 && fr.bottom <= innerHeight + 1) : false,
                    docOverflow: document.documentElement.scrollWidth > innerWidth + 1};
                }""")
                if not (qgeo.get("ok") and qgeo.get("inside") and not qgeo.get("scrollOverflow")
                        and qgeo.get("footerVisible") and not qgeo.get("docOverflow")):
                    v_fail.append({"modal": "cotizacion", "geo": qgeo})
                page.keyboard.press("Escape")
                page.locator("#venQuoteForm").wait_for(state="detached", timeout=4000)
                # listado Ventas con nombre largo e importe alto
                goto("/modules/ventas/?vista=cotizaciones&q=" + urllib.parse.quote(long_quote["number"]), 650)
                page.locator("#quotesList .ven-item").first.wait_for(state="visible", timeout=5000)
                page.wait_for_timeout(200)
                lqgeo = page.evaluate("""(args) => {
                  const [num, client] = args;
                  const card = document.querySelector('#quotesList .ven-item');
                  if (!card) return {ok:false};
                  const R = (el) => { const b = el.getBoundingClientRect(); return {left:b.left,right:b.right,top:b.top,bottom:b.bottom,width:b.width,height:b.height}; };
                  const open = card.querySelector('.ven-open'), title = card.querySelector('.item-title');
                  const side = card.querySelector('.item-side'), amount = card.querySelector('.ven-amount');
                  const more = card.querySelector('.ven-more'), badge = card.querySelector('.badge');
                  const c = R(card), o = R(open), t = R(title), sd = R(side), am = R(amount), mr = R(more);
                  const overlap = (a, b) => Math.min(a.right, b.right) - Math.max(a.left, b.left) > 1
                    && Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top) > 1;
                  const tn = title.firstChild;
                  let wordRects = [];
                  if (tn && tn.nodeType === 3) {
                    const txt = tn.textContent || '', word = 'Corporación', pos = txt.indexOf(word);
                    if (pos >= 0) { const range = document.createRange(); range.setStart(tn, pos); range.setEnd(tn, pos + word.length);
                      wordRects = Array.from(range.getClientRects()).filter((r) => r.width > 0).map((r) => ({width:r.width})); }
                  }
                  const csT = getComputedStyle(title);
                  return {ok:true, vw:innerWidth, card:c, open:o, title:t, side:sd, amount:am, more:mr,
                    titleText:(title.textContent || ''), hasClient:(title.textContent || '').includes(client),
                    hasNumber:(title.textContent || '').includes(num),
                    amountText:(amount.textContent || '').trim(),
                    wordRects, wordOk:wordRects.length === 1,
                    titleOverflow:title.scrollWidth > title.clientWidth + 1,
                    cardOverflow:card.scrollWidth > card.clientWidth + 1,
                    docOverflow:document.documentElement.scrollWidth > innerWidth + 1,
                    inside:[open, side, more].every((el) => { const r = R(el); return r.width > 0 && r.left >= c.left - 1 && r.right <= c.right + 1; }),
                    overlaps: overlap(o, sd) || overlap(o, mr),
                    wordBreak:csT.wordBreak, overflowWrap:csT.overflowWrap,
                    sideBelowOpen:sd.top >= o.bottom - 1,
                    badgeText: badge ? badge.textContent.trim() : '', badgeVisible: badge ? R(badge).width > 0 : false};
                }""", [long_quote["number"], long_client_name])
                min_title = 170 if aw <= 430 else 250
                lq_ok = (lqgeo.get("ok") and lqgeo.get("hasClient") and lqgeo.get("hasNumber")
                         and lqgeo.get("title", {}).get("width", 0) >= min_title
                         and lqgeo.get("wordOk") and not lqgeo.get("titleOverflow")
                         and not lqgeo.get("cardOverflow") and not lqgeo.get("docOverflow")
                         and lqgeo.get("inside") and not lqgeo.get("overlaps")
                         and lqgeo.get("wordBreak") != "break-all"
                         and lqgeo.get("overflowWrap") != "anywhere"
                         and lqgeo.get("amountText") == "RD$ 4,370,370.33"
                         and lqgeo.get("badgeVisible")
                         and (aw > 720 or (lqgeo.get("sideBelowOpen")
                              and lqgeo.get("more", {}).get("width", 0) >= 44
                              and lqgeo.get("more", {}).get("height", 0) >= 44)))
                lq_title = round(lqgeo.get("title", {}).get("width", 0), 1)
                if not lq_ok:
                    v_fail.append({"view": "cotizacion-cliente-largo", "geo": lqgeo})
                check("auditoria visual %d px: Ventas sin desbordes, solapamientos ni contenido bajo FAB/Tab bar" % aw,
                      not v_fail, v_fail)
                # Facturacion: vistas principales cards/tabla y modal de detalle
                goto("/modules/facturacion/?vista=resumen", 650)
                f_fail = []
                for fv in ("resumen", "facturas", "por-facturar", "notas-credito", "documentos-fiscales"):
                    page.evaluate("(id) => { if (window.ERP && ERP.setActiveTab) ERP.setActiveTab(id); }", fv)
                    page.wait_for_timeout(480)
                    if fv == "facturas":
                        if page.locator("#viewCardsBtn").get_attribute("aria-pressed") != "true":
                            page.locator("#viewCardsBtn").click(); page.wait_for_timeout(300)
                        g = audit_view("#view-facturacion")
                        if (not g.get("ok") or g.get("docOverflow") or g.get("rootOverflow")
                                or g.get("bad") or g.get("hiddenByFixed")):
                            f_fail.append({"view": "facturas-cards", "geo": g})
                        page.locator("#viewTableBtn").click(); page.wait_for_timeout(320)
                        gt = audit_view("#view-facturacion")
                        twrap = page.evaluate("""() => {
                          const w = document.querySelector('.fac-table-wrap');
                          if (!w) return {ok:false};
                          const r = w.getBoundingClientRect();
                          return {ok:true, inside:r.left >= -1 && r.right <= innerWidth + 1,
                            overflowX:getComputedStyle(w).overflowX, scrollable:w.scrollWidth > w.clientWidth + 1};
                        }""")
                        if (not gt.get("ok") or gt.get("docOverflow") or gt.get("rootOverflow")
                                or gt.get("bad") or gt.get("hiddenByFixed")
                                or not (twrap.get("ok") and twrap.get("inside") and twrap.get("overflowX") in ("auto", "scroll"))):
                            f_fail.append({"view": "facturas-tabla", "geo": gt, "table": twrap})
                        page.locator("#viewCardsBtn").click(); page.wait_for_timeout(240)
                    else:
                        g = audit_view("#view-facturacion")
                        if (not g.get("ok") or g.get("docOverflow") or g.get("rootOverflow")
                                or g.get("bad") or g.get("hiddenByFixed")):
                            f_fail.append({"view": fv, "geo": g})
                # modal de detalle con tabla y dropdowns en cada ancho
                goto("/modules/facturacion/?vista=facturas&q=" + urllib.parse.quote(table_inv["number"]), 650)
                if page.locator("#viewCardsBtn").get_attribute("aria-pressed") != "true":
                    page.locator("#viewCardsBtn").click(); page.wait_for_timeout(280)
                page.locator("#invoicesList [data-fac-open]").first.click()
                page.locator(".fac-detail .rep-table").wait_for(state="visible", timeout=5000)
                page.wait_for_timeout(220)
                dgeo = page.evaluate("""() => {
                  const dlg = document.querySelector('.fac-detail').closest('.dialog');
                  const r = dlg.getBoundingClientRect();
                  const btns = Array.from(document.querySelectorAll('.fac-detail [data-inv-menu], .fac-detail .fac-menu-trigger'));
                  const touch = btns.every((b) => { const x = b.getBoundingClientRect(); return x.width > 0 && x.height >= 43.5; });
                  return {ok:true, inside:r.left >= -1 && r.right <= innerWidth + 1 && r.top >= -1 && r.bottom <= innerHeight + 1,
                    docOverflow:document.documentElement.scrollWidth > innerWidth + 1,
                    right:r.right, left:r.left, vw:innerWidth, touch: touch,
                    triggers:btns.map((b) => ({t:b.textContent.trim(), h:b.getBoundingClientRect().height,
                      w:b.getBoundingClientRect().width}))};
                }""")
                open_inv_menu("export")
                mgeo = page.evaluate("""() => {
                  const p = document.querySelector('.popover[role="menu"]');
                  if (!p) return {ok:false};
                  const r = p.getBoundingClientRect();
                  return {ok:true, inside:r.left >= -1 && r.right <= innerWidth + 1 && r.top >= -1 && r.bottom <= innerHeight + 1,
                    left:r.left, right:r.right, top:r.top, bottom:r.bottom, vw:innerWidth, vh:innerHeight};
                }""")
                if not (dgeo.get("ok") and dgeo.get("inside") and not dgeo.get("docOverflow")
                        and dgeo.get("touch") and mgeo.get("ok") and mgeo.get("inside")):
                    f_fail.append({"modal": "detalle-factura", "detail": dgeo, "menu": mgeo})
                page.keyboard.press("Escape")
                page.wait_for_timeout(120)
                page.keyboard.press("Escape")
                page.wait_for_timeout(180)
                # editor de factura a una pantalla: modal y acciones accesibles
                goto("/modules/facturacion/?accion=factura", 650)
                page.locator("#facInvoiceForm").wait_for(state="visible", timeout=5000)
                page.wait_for_timeout(220)
                egeo = page.evaluate("""() => {
                  const dlg = document.querySelector('.dialog-backdrop .dialog');
                  const form = dlg ? dlg.querySelector('#facInvoiceForm') : null;
                  const actions = form ? form.querySelector('.fac-editor-actions') : null;
                  if (!dlg || !form || !actions) return {ok:false};
                  const dR = dlg.getBoundingClientRect(), aR = actions.getBoundingClientRect();
                  const btns = Array.from(actions.querySelectorAll('button'));
                  const bInfo = btns.map((b) => { const r = b.getBoundingClientRect();
                    return {text:b.textContent.trim(), h:r.height, w:r.width, left:r.left, right:r.right, top:r.top, bottom:r.bottom}; })
                    .filter((b) => b.w > 0 && b.h > 0);
                  return {ok:true,
                    dialogInside: dR.left >= -1 && dR.right <= innerWidth + 1 && dR.top >= -1 && dR.bottom <= innerHeight + 1,
                    actionsInside: aR.top >= dR.top - 1 && aR.bottom <= dR.bottom + 1 && aR.bottom <= innerHeight + 1,
                    buttonsInside: bInfo.length >= 3 && bInfo.every((b) => b.w > 0 && b.h >= 43.5
                      && b.left >= dR.left - 1 && b.right <= dR.right + 1 && b.top >= dR.top - 1 && b.bottom <= dR.bottom + 1),
                    docOverflow: document.documentElement.scrollWidth > innerWidth + 1,
                    formOverflow: form.scrollWidth > form.clientWidth + 2,
                    dialog:{left:dR.left,right:dR.right,top:dR.top,bottom:dR.bottom},
                    actions:{left:aR.left,right:aR.right,top:aR.top,bottom:aR.bottom},
                    buttons:bInfo};
                }""")
                if not (egeo.get("ok") and egeo.get("dialogInside") and egeo.get("actionsInside")
                        and egeo.get("buttonsInside") and not egeo.get("docOverflow") and not egeo.get("formOverflow")):
                    f_fail.append({"modal": "editor-factura", "geo": egeo})
                page.locator("#facInvoiceForm [data-form-cancel]").click()
                page.locator("#facInvoiceForm").wait_for(state="detached", timeout=4000)
                check("auditoria visual %d px: Facturacion sin desbordes, tabla contenida, dropdowns y modal dentro del viewport" % aw,
                      not f_fail, f_fail)
                audit_summary.append({"width": aw, "ventas_fail": len(v_fail), "facturacion_fail": len(f_fail),
                                      "venta_titulo_largo": lq_title})
            print("RESUMEN auditoria visual:", json.dumps(audit_summary, ensure_ascii=False))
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
            open_inv_menu("actions", target=mpage)
            ma = mpage.locator('.popover[role="menu"] .menu-item').all_inner_texts()
            check("member Facturacion: menu Acciones oculta estado fiscal/anular y conserva cobrar/nota",
                  "Consultar estado fiscal" not in ma and "Anular factura" not in ma
                  and "Cobrar en Finanzas" in ma and "Crear nota de crédito" in ma
                  and not mpageerrors, (ma, merrors[:2], mpageerrors[:2]))
            mpage.keyboard.press("Escape")
            mpage.wait_for_timeout(150)
            open_inv_menu("export", target=mpage)
            me = mpage.locator('.popover[role="menu"] .menu-item').all_inner_texts()
            check("member Facturacion: menu Exportar conserva PDF/Imprimir/Correo/WhatsApp",
                  me == ["Descargar PDF", "Imprimir", "Preparar correo", "Preparar WhatsApp"]
                  and not mpageerrors, (me, mpageerrors[:2]))
            mpage.keyboard.press("Escape")
            mpage.wait_for_timeout(150)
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
            check("member Ventas: carga sin errores y navegacion comercial con FAB compartido",
                  mpage.locator("#view-ventas").is_visible() and not mpageerrors
                  and "Facturas" not in mpage.locator(".ven-seg").inner_text()
                  and mpage.locator("#fab").is_visible(),
                  (merrors[:2], mpageerrors[:2]))
            mpage.locator("#fab").click()
            mpage.locator('.popover[role="menu"]').wait_for(state="visible", timeout=4000)
            mpage.wait_for_timeout(150)
            mlabels = mpage.locator('.popover[role="menu"] .menu-item').all_inner_texts()
            check("member Ventas: FAB muestra solo acciones permitidas (defaults comerciales)",
                  mlabels == ["Nueva cotización", "Nuevo pedido", "Nueva devolución"], mlabels)
            mpage.keyboard.press("Escape")
            mpage.wait_for_timeout(150)
            mpage.locator("#fab").click()
            mpage.locator('.popover[role="menu"] .menu-item', has_text="Nueva cotización").first.click()
            mpage.locator(".ven-quote-modal").wait_for(state="visible", timeout=4000)
            mpage.wait_for_timeout(350)
            mline = mpage.locator(".ven-quote-line").first.locator(".ven-line-product-picker")
            mline.locator("[data-picker-create]").click()
            mpage.wait_for_timeout(450)
            check("member Ventas: alta rapida de producto respeta permisos sin abrir formulario",
                  mpage.locator("#venQuickProductForm").count() == 0
                  and "Solo administradores" in mpage.locator("#toast:visible").last.inner_text(),
                  (mpage.locator("#venQuickProductForm").count(), mpage.locator("#toast:visible").last.inner_text()))
            mpage.keyboard.press("Escape")
            mpage.locator(".ven-quote-modal").wait_for(state="detached", timeout=4000)
            # permisos granulares: acciones del FAB y botones de seccion se ocultan
            _st, _po = req(d["admin"], "PATCH", "/erp/api/sales/permissions/" + d["member_id"], {
                "sales.orders.manage": False, "sales.returns.manage": False})
            mpage.reload(wait_until="networkidle")
            mpage.wait_for_timeout(700)
            mpage.click('.ven-seg [data-tab-seg="cotizaciones"]')
            mpage.wait_for_timeout(280)
            _mq_ok = mpage.locator("#btnNewQuote").is_visible()
            mpage.click('.ven-seg [data-tab-seg="pedidos"]')
            mpage.wait_for_timeout(280)
            _mo_hidden = mpage.locator("#btnNewOrder").is_hidden()
            mpage.click("#btnMoreSections")
            mpage.locator("#venMoreSectionsPanel").wait_for(state="visible", timeout=4000)
            mpage.locator("#venMoreSectionsPanel [data-more-section='devoluciones']").click()
            mpage.wait_for_timeout(340)
            _mr_hidden = mpage.locator("#btnNewReturn").is_hidden()
            check("member Ventas: permisos denegados ocultan accesos de pedido/devolucion",
                  _st == 200 and _mo_hidden and _mr_hidden and _mq_ok
                  and mpage.locator("#fab").is_visible(),
                  (_po, _mq_ok, _mo_hidden, _mr_hidden))
            mpage.click('.ven-seg [data-tab-seg="cotizaciones"]')
            mpage.wait_for_timeout(280)
            mpage.locator("#fab").click()
            mpage.locator('.popover[role="menu"]').wait_for(state="visible", timeout=4000)
            mpage.wait_for_timeout(150)
            check("member Ventas: FAB filtra acciones por permisos",
                  mpage.locator('.popover[role="menu"] .menu-item').all_inner_texts() == ["Nueva cotización"],
                  mpage.locator('.popover[role="menu"] .menu-item').all_inner_texts())
            mpage.keyboard.press("Escape")
            mpage.wait_for_timeout(150)
            req(d["admin"], "PATCH", "/erp/api/sales/permissions/" + d["member_id"], {"sales.quotes.manage": False})
            mpage.reload(wait_until="networkidle")
            mpage.wait_for_timeout(700)
            check("member Ventas: sin permisos de creacion el FAB desaparece",
                  mpage.locator("#fab").is_hidden() and mpage.locator("#btnNewQuote").is_hidden()
                  and mpage.locator("#btnNewOrder").is_hidden() and mpage.locator("#btnNewReturn").is_hidden())
            req(d["admin"], "PATCH", "/erp/api/sales/permissions/" + d["member_id"], {
                "sales.quotes.manage": None, "sales.orders.manage": None, "sales.returns.manage": None})
            mpage.reload(wait_until="networkidle")
            mpage.wait_for_timeout(700)
            mpage.click('.ven-seg [data-tab-seg="cotizaciones"]')
            mpage.wait_for_timeout(280)
            check("member Ventas: al restaurar permisos reaparece el FAB con sus acciones",
                  mpage.locator("#fab").is_visible()
                  and mpage.locator("#btnNewQuote").is_visible())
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
