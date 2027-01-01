#!/usr/bin/env python3
"""Pruebas de navegador del modulo Ventas (Playwright/Chromium real).

Cubre la correccion de auditoria de la Etapa 6 sobre una copia aislada:
- Buscador remoto de clientes (nombre, RNC/cedula, correo/telefono), ARIA,
  teclado, debounce, respuestas fuera de orden, error de red y reintento.
- Buscador remoto de productos/servicios por nombre/SKU, imagen, variantes,
  paginacion remota y seleccion de variante especifica.
- Creacion rapida de cliente y de producto/servicio desde la cotizacion con
  APIs oficiales, seleccion automatica y proteccion contra doble submit.
- Formulario de cotizacion responsive (tarjetas, modal de altura completa en
  movil, acciones inferiores, errores visibles sin perder datos) en 320, 360,
  390, 430, 768 y 1280 px.
- Navegacion principal de 5 accesos (4 secciones + Mas), panel Mas con
  secciones completas y Secuencias fiscales solo admin, teclado/Escape, SPA,
  parametros vista y busqueda global.
- Flujo funcional existente (pedido/reserva/despacho/factura/cobro/NC/
  devolucion) y permisos member.

Uso:  python3 tests/sales_browser.py
Si Playwright/Chromium no estan instalados, se omite (codigo 0).
"""
import base64
import io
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
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else " :: " + str(extra)[:340]))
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


def _png_data_url():
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (16, 16), (15, 118, 110)).save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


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
        "name": "Cliente Ventas SA", "type": "company", "roles": ["cliente"],
        "email": "cliente@ven.test", "phone": "809-555-1111"})
    cli = _id(j, "contact")
    s, j = req(admin, "POST", "/erp/api/contacts", {
        "name": "Cliente RNC Auditoria SRL", "type": "company", "roles": ["cliente"],
        "doc_type": "rnc", "doc_number": "131234569", "email": "rnc@audit.do", "phone": "809-555-2222"})
    cli_doc = _id(j, "contact")
    s, j = req(admin, "POST", "/erp/api/contacts", {
        "name": "Cliente Cedula SRL", "type": "company", "roles": ["cliente"],
        "doc_type": "cedula", "doc_number": "00112345673", "email": "cedula@audit.do"})
    cli_ced = _id(j, "contact")
    s, j = req(admin, "POST", "/erp/api/contacts", {
        "name": "Cliente Busqueda Lenta", "type": "company", "roles": ["cliente"]})
    cli_slow = _id(j, "contact")
    s, j = req(admin, "POST", "/erp/api/contacts", {
        "name": "Cliente Busqueda Rapida", "type": "company", "roles": ["cliente"]})
    cli_fast = _id(j, "contact")
    assert cli and cli_doc and cli_ced and cli_slow and cli_fast, (cli, cli_doc, cli_ced, cli_slow, cli_fast)

    s, j = req(admin, "POST", "/erp/api/products", {"name": "Laptop", "code": "LAP-VEN", "unit_id": "uom_und"})
    prod = _id(j, "product")
    var = ((j.get("product") or {}).get("variants") or [{}])[0].get("id")
    s, j = req(admin, "POST", "/erp/api/products/%s/variants" % prod, {
        "name": "16GB", "sku": "SKU-AUDIT-16", "attributes": {"ram": "16GB"}})
    var_multi = _id(j, "variant")
    s, j = req(admin, "POST", "/erp/api/products", {"name": "Mouse", "code": "MOU-VEN", "unit_id": "uom_und"})
    prod2 = _id(j, "product"); var2 = ((j.get("product") or {}).get("variants") or [{}])[0].get("id")
    s, j = req(admin, "POST", "/erp/api/products", {
        "name": "Instalación", "code": "SRV-VEN", "type": "service", "unit_id": "uom_und"})
    prod_srv = _id(j, "product")
    var_srv = ((j.get("product") or {}).get("variants") or [{}])[0].get("id")
    assert prod and var and var_multi and prod2 and var2 and prod_srv and var_srv, (prod, var, var_multi)
    st, jj = req(admin, "POST", "/erp/api/products/%s/images" % prod,
                 {"data": _png_data_url(), "filename": "laptop.png"})
    assert st == 201, (st, jj)
    # productos extra para probar paginacion remota en el buscador
    for i in range(1, 11):
        st, jj = req(admin, "POST", "/erp/api/products", {
            "name": "Producto Paginado %02d" % i, "code": "PAG-%02d" % i, "unit_id": "uom_und"})
        assert st == 201, (st, jj)
    for vv in (var, var_multi):
        assert req(admin, "POST", "/erp/api/inventory/movements", {
            "variant_id": vv, "warehouse_id": "wh_default", "movement_type": "in", "quantity": "20"})[0] == 201
    s, j = req(admin, "POST", "/erp/api/sales/fiscal-sequences", {
        "document_type": "B01", "prefix": "B01", "range_start": 1, "range_end": 100})
    seq_b01 = _id(j, "sequence")
    s, j = req(admin, "POST", "/erp/api/sales/fiscal-sequences", {
        "document_type": "NC", "prefix": "NC", "range_start": 1, "range_end": 50})
    seq_nc = _id(j, "sequence")
    assert seq_b01 and seq_nc, (seq_b01, seq_nc)
    s, j = req(admin, "GET", "/erp/api/sales/payment-methods")
    pm_cash = next((p["id"] for p in j.get("payment_methods") or [] if p["code"] == "CASH"), "pm_cash")
    return {"admin": admin, "co1": co1, "cli": cli, "cli_doc": cli_doc, "cli_ced": cli_ced,
            "cli_slow": cli_slow, "cli_fast": cli_fast, "prod": prod, "var": var,
            "var_multi": var_multi, "prod2": prod2, "var2": var2,
            "prod_srv": prod_srv, "var_srv": var_srv, "seq_b01": seq_b01,
            "seq_nc": seq_nc, "pm_cash": pm_cash}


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

            def client_scope():
                return page.locator("#venQuoteClientPicker")

            def line_scope(i=0):
                return page.locator(".ven-quote-line").nth(i).locator(".ven-line-product-picker")

            def search_picker(scope, term, expect=None, empty=False, error=False, timeout=6000):
                inp = scope.locator(".ven-picker-input").first
                inp.fill(term)
                if error:
                    scope.locator(".ven-picker-error").wait_for(timeout=timeout)
                elif empty:
                    scope.locator(".ven-picker-empty").wait_for(timeout=timeout)
                elif expect:
                    scope.locator(".ven-picker-option", has_text=expect).first.wait_for(timeout=timeout)
                else:
                    scope.locator(".ven-picker-option").first.wait_for(timeout=timeout)
                page.wait_for_timeout(120)

            def pick_option(scope, text):
                scope.locator(".ven-picker-option", has_text=text).first.click()
                page.wait_for_timeout(180)

            def wait_until(fn, timeout=6000):
                end = time.time() + timeout / 1000.0
                while time.time() < end:
                    try:
                        if fn():
                            return True
                    except Exception:
                        pass
                    page.wait_for_timeout(100)
                return False

            def open_more_panel():
                if page.locator("#btnMoreSections:visible").count():
                    page.click("#btnMoreSections:visible")
                else:
                    page.click('#moduleTabbar:visible [data-mtab="mas"]')
                page.locator("#venMoreSectionsPanel").wait_for(state="visible", timeout=4000)
                page.wait_for_timeout(150)

            def go_secondary(label, panel_selector):
                open_more_panel()
                page.locator("#venMoreSectionsPanel [data-more-section]").filter(has_text=label).first.click()
                page.locator(panel_selector).wait_for(state="visible", timeout=4000)
                page.wait_for_timeout(420)

            def go_main(tab):
                if page.locator('.seg [data-tab-seg="%s"]' % tab).is_visible():
                    page.click('.seg [data-tab-seg="%s"]' % tab)
                else:
                    page.click('#moduleTabbar [data-mtab="%s"]' % tab)
                page.wait_for_timeout(420)

            goto_ventas()
            check("modulo Ventas carga sin errores JS", page.locator("#view-ventas").is_visible() and not pageerrors,
                  (errors[:2], pageerrors[:2]))
            check("escritorio: barra principal con 5 accesos y sin barra inferior duplicada",
                  page.locator(".seg button").all_inner_texts() == ["Resumen", "Cotizaciones", "Pedidos", "Facturas", "Más"]
                  and page.locator(".seg").is_visible()
                  and not page.locator("#moduleTabbar.ven-tabbar").is_visible(),
                  (page.locator(".seg button").all_inner_texts(), page.locator("#moduleTabbar.ven-tabbar").is_visible()))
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

            # ---------- Navegacion: panel Mas, teclado, Escape, estado activo ----------
            _top_more = page.locator("#btnMoreSections")
            _bot_more = page.locator('#moduleTabbar [data-mtab="mas"]')
            check("escritorio: botones Mas (superior e inferior) exponen aria-haspopup=dialog y aria-expanded=false",
                  _top_more.get_attribute("aria-haspopup") == "dialog"
                  and _top_more.get_attribute("aria-expanded") == "false"
                  and _bot_more.get_attribute("aria-haspopup") == "dialog"
                  and _bot_more.get_attribute("aria-expanded") == "false",
                  (_top_more.get_attribute("aria-haspopup"), _top_more.get_attribute("aria-expanded"),
                   _bot_more.get_attribute("aria-haspopup"), _bot_more.get_attribute("aria-expanded")))
            open_more_panel()
            check("escritorio: abrir panel actualiza aria-expanded=true en boton superior y barra inferior",
                  _top_more.get_attribute("aria-expanded") == "true"
                  and _bot_more.get_attribute("aria-expanded") == "true",
                  (_top_more.get_attribute("aria-expanded"), _bot_more.get_attribute("aria-expanded")))
            labels_more = page.locator("#venMoreSectionsPanel .ven-more-item strong").all_inner_texts()
            check("panel Mas muestra nombres completos de las cuatro secciones secundarias",
                  labels_more == ["Notas de crédito", "Devoluciones", "Cobros", "Secuencias fiscales"],
                  labels_more)
            check("panel Mas usa iconos consistentes y enfoca el primer acceso",
                  page.locator("#venMoreSectionsPanel .ven-more-item-ico svg").count() == 4
                  and page.evaluate("document.activeElement.dataset.moreSection || ''") == "notas-credito",
                  page.evaluate("document.activeElement.outerHTML.slice(0,120)"))
            page.keyboard.press("ArrowDown")
            check("panel Mas navega con teclado (ArrowDown)",
                  page.evaluate("document.activeElement.dataset.moreSection || ''") == "devoluciones",
                  page.evaluate("document.activeElement.dataset.moreSection || ''"))
            page.keyboard.press("Escape")
            page.wait_for_timeout(250)
            check("panel Mas se cierra con Escape y devuelve aria-expanded=false y foco al boton superior",
                  page.locator("#venMoreSectionsPanel").count() == 0
                  and _top_more.get_attribute("aria-expanded") == "false"
                  and _bot_more.get_attribute("aria-expanded") == "false"
                  and page.evaluate("document.activeElement.id || ''") == "btnMoreSections",
                  (_top_more.get_attribute("aria-expanded"), _bot_more.get_attribute("aria-expanded"),
                   page.evaluate("document.activeElement.id || ''")))
            open_more_panel()
            page.keyboard.press("ArrowDown")
            page.keyboard.press("Enter")
            page.locator("#venPanelDevoluciones").wait_for(state="visible", timeout=4000)
            page.wait_for_timeout(350)
            check("seleccionar seccion secundaria la abre, cierra panel y marca Mas activo",
                  page.locator("#venPanelDevoluciones").is_visible()
                  and page.locator("#venMoreSectionsPanel").count() == 0
                  and page.locator("#btnMoreSections").get_attribute("aria-selected") == "true",
                  (page.locator("#venPanelDevoluciones").is_visible(),
                   page.locator("#btnMoreSections").get_attribute("aria-selected")))
            page.click('.seg [data-tab-seg="resumen"]')
            page.wait_for_timeout(350)
            check("volver a seccion principal limpia estado activo de Mas",
                  page.locator("#btnMoreSections").get_attribute("aria-selected") == "false"
                  and page.locator("#venPanelResumen").is_visible())

            # ---------- Formulario de cotizacion: buscadores remotos + alta rapida ----------
            page.click("#btnQuickQuote")
            page.wait_for_timeout(350)
            check("modal de cotizacion abre con clase responsive del Design System",
                  page.locator(".ven-quote-modal").count() == 1
                  and page.locator("#venQuoteClientPicker .ven-picker-input").is_visible())
            client = client_scope()
            line0 = line_scope(0)

            # Busqueda cliente por nombre y seleccion
            search_picker(client, "Cliente Ventas", expect="Cliente Ventas SA")
            _copt = client.locator(".ven-picker-option", has_text="Cliente Ventas SA").first
            check("cliente: resultado muestra nombre y datos relevantes",
                  "Empresa" in _copt.inner_text() and "cliente@ven.test" in _copt.inner_text()
                  and "809-555-1111" in _copt.inner_text(), _copt.inner_text())
            pick_option(client, "Cliente Ventas SA")
            check("cliente: seleccionado se muestra claramente con acciones Cambiar/Quitar",
                  "Cliente Ventas SA" in client.locator(".ven-picker-selected-card").inner_text()
                  and client.locator("[data-picker-change]").count() == 1
                  and client.locator("[data-picker-clear]").count() == 1,
                  client.inner_text()[:220])
            check("cliente: combobox usa ARIA y seleccion visible",
                  client.locator(".ven-picker-input").is_hidden()
                  and client.locator(".ven-picker-selected").get_attribute("aria-live") == "polite"
                  and client.locator(".ven-picker-selected").is_visible())
            # Cambiar seleccion y buscar por RNC con teclado
            client.locator("[data-picker-change]").click()
            page.wait_for_timeout(200)
            search_picker(client, "131234569", expect="Cliente RNC Auditoria SRL")
            _inp = client.locator(".ven-picker-input")
            check("cliente: combobox ARIA expandido y listbox conectado",
                  _inp.get_attribute("role") == "combobox" and _inp.get_attribute("aria-expanded") == "true"
                  and bool(_inp.get_attribute("aria-controls"))
                  and client.locator(".ven-picker-results[role=listbox]").count() == 1,
                  {k: _inp.get_attribute(k) for k in ("role", "aria-expanded", "aria-controls")})
            page.keyboard.press("ArrowDown")
            active_desc = _inp.get_attribute("aria-activedescendant")
            check("cliente: teclado ArrowDown marca opcion activa con aria-activedescendant",
                  bool(active_desc) and client.locator("#" + active_desc).get_attribute("role") == "option",
                  active_desc)
            page.keyboard.press("Enter")
            page.wait_for_timeout(200)
            check("cliente: Enter selecciona por teclado (busqueda por RNC)",
                  "Cliente RNC Auditoria SRL" in client.locator(".ven-picker-selected-card").inner_text()
                  and "131234569" in client.locator(".ven-picker-selected-card").inner_text(),
                  client.locator(".ven-picker-selected-card").inner_text())
            # Buscar por cedula y por telefono/correo
            client.locator("[data-picker-change]").click(); page.wait_for_timeout(150)
            search_picker(client, "00112345673", expect="Cliente Cedula SRL")
            check("cliente: busqueda remota por cedula", client.locator(".ven-picker-option", has_text="Cliente Cedula SRL").count() == 1)
            client.locator(".ven-picker-input").fill("809-555-2222")
            client.locator(".ven-picker-option", has_text="Cliente RNC Auditoria SRL").first.wait_for(timeout=5000)
            check("cliente: busqueda remota por telefono", True)
            client.locator(".ven-picker-input").fill("rnc@audit.do")
            client.locator(".ven-picker-option", has_text="Cliente RNC Auditoria SRL").first.wait_for(timeout=5000)
            check("cliente: busqueda remota por correo", True)
            # Estado sin resultados
            search_picker(client, "zzzz-no-existe-cliente", empty=True)
            check("cliente: estado sin resultados visible",
                  "Sin resultados" in client.locator(".ven-picker-empty").inner_text(),
                  client.locator(".ven-picker-empty").inner_text())
            # Error de red + reintento
            def fail_contacts(route):
                route.fulfill(status=503, content_type="application/json",
                              body=json.dumps({"error": "Fallo simulado de red"}))
            page.route("**/erp/api/contacts?*", fail_contacts)
            search_picker(client, "Cliente Ventas", error=True)
            check("cliente: error de red muestra estado de error y Reintentar",
                  "Fallo simulado de red" in client.locator(".ven-picker-error").inner_text()
                  and client.locator("[data-picker-retry]").count() == 1,
                  client.locator(".ven-picker-error").inner_text())
            page.unroute("**/erp/api/contacts?*", fail_contacts)
            client.locator("[data-picker-retry]").click()
            client.locator(".ven-picker-option", has_text="Cliente Ventas SA").first.wait_for(timeout=5000)
            check("cliente: reintento tras error recupera resultados",
                  client.locator(".ven-picker-error").count() == 0
                  and client.locator(".ven-picker-option", has_text="Cliente Ventas SA").count() >= 1)
            # Respuestas asincronas fuera de orden
            client.locator(".ven-picker-input").fill("")
            page.evaluate("""() => {
              if (window.__venOrigFetch) return;
              window.__venOrigFetch = window.fetch;
              window.fetch = function(url, opts) {
                const u = String(url || "");
                if (u.includes("/api/contacts?") && decodeURIComponent(u).includes("Lenta")) {
                  return new Promise((resolve, reject) => {
                    setTimeout(() => window.__venOrigFetch(url, opts).then(resolve, reject), 900);
                  });
                }
                return window.__venOrigFetch(url, opts);
              };
            }""")
            client.locator(".ven-picker-input").fill("Cliente Busqueda Lenta")
            page.wait_for_timeout(420)
            check("cliente: estado de carga visible durante busqueda remota",
                  client.locator(".ven-picker-status", has_text="Buscando").is_visible(),
                  client.locator(".ven-picker-results").inner_text()[:120])
            client.locator(".ven-picker-input").fill("Cliente Busqueda Rapida")
            client.locator(".ven-picker-option", has_text="Cliente Busqueda Rapida").first.wait_for(timeout=5000)
            page.wait_for_timeout(1050)
            check("cliente: respuesta asincrona obsoleta no sobrescribe la busqueda vigente",
                  client.locator(".ven-picker-option", has_text="Cliente Busqueda Rapida").count() == 1
                  and client.locator(".ven-picker-option", has_text="Cliente Busqueda Lenta").count() == 0,
                  client.locator(".ven-picker-results").inner_text()[:200])
            page.evaluate("() => { if (window.__venOrigFetch) { window.fetch = window.__venOrigFetch; delete window.__venOrigFetch; } }")
            pick_option(client, "Cliente Busqueda Rapida")
            # Limpiar seleccion
            client.locator("[data-picker-clear]").click()
            page.wait_for_timeout(200)
            check("cliente: Quitar seleccion restaura campo de busqueda vacio",
                  client.locator(".ven-picker-input").is_visible()
                  and client.locator(".ven-picker-input").input_value() == ""
                  and client.locator(".ven-picker-selected").is_hidden())
            # Buscar producto por nombre (con imagen) y variantes
            search_picker(line0, "Laptop", expect="Laptop")
            _lopt = line0.locator(".ven-picker-option", has_text="16GB").first
            check("producto: resultado muestra imagen, nombre, tipo y variante",
                  line0.locator(".ven-picker-option .ven-picker-product-thumb img").count() >= 2
                  and line0.locator(".ven-picker-option", has_text="Laptop").count() == 2
                  and "Laptop" in _lopt.inner_text() and "16GB" in _lopt.inner_text()
                  and "Producto" in _lopt.inner_text(), _lopt.inner_text())
            check("producto: identifica producto con multiples variantes",
                  line0.locator(".ven-picker-option .badge", has_text="2 variantes").count() >= 1,
                  line0.locator(".ven-picker-option").first.inner_text())
            pick_option(line0, "16GB")
            check("producto: seleccion compacta muestra variante especifica y SKU",
                  "Laptop" in line0.locator(".ven-picker-selected-card").inner_text()
                  and "16GB" in line0.locator(".ven-picker-selected-card").inner_text()
                  and "SKU-AUDIT-16" in line0.locator(".ven-picker-selected-card").inner_text()
                  and line0.locator(".ven-picker-selected-card .ven-picker-product-thumb img").count() == 1,
                  line0.locator(".ven-picker-selected-card").inner_text())
            # Cambiar producto: buscar por SKU y seleccionar por teclado
            line0.locator("[data-picker-change]").click(); page.wait_for_timeout(180)
            search_picker(line0, "SKU-AUDIT-16", expect="16GB")
            _linp = line0.locator(".ven-picker-input")
            page.keyboard.press("ArrowDown")
            page.keyboard.press("Enter")
            page.wait_for_timeout(180)
            check("producto: busqueda por SKU y seleccion por teclado",
                  "SKU-AUDIT-16" in line0.locator(".ven-picker-selected-card").inner_text())
            # Quitar y buscar sin resultados
            line0.locator("[data-picker-clear]").click(); page.wait_for_timeout(180)
            search_picker(line0, "zzzz-no-producto", empty=True)
            check("producto: estado sin resultados visible",
                  "Sin resultados" in line0.locator(".ven-picker-empty").inner_text())
            # Paginacion remota: 10 productos paginados, limit 8 -> cargar mas
            search_picker(line0, "Producto Paginado", expect="Producto Paginado 01")
            cnt_page1 = line0.locator(".ven-picker-option").count()
            check("producto: busqueda remota paginada (8 resultados + Cargar mas)",
                  cnt_page1 == 8 and line0.locator("[data-picker-more]").is_visible()
                  and "Producto Paginado 10" not in line0.locator(".ven-picker-results").inner_text(),
                  (cnt_page1, line0.locator(".ven-picker-results").inner_text()[:180]))
            line0.locator("[data-picker-more]").click()
            line0.locator(".ven-picker-option", has_text="Producto Paginado 10").wait_for(timeout=5000)
            page.wait_for_timeout(200)
            check("producto: Cargar mas pagina y completa los 10 resultados",
                  line0.locator(".ven-picker-option").count() == 10)
            # Dejar seleccionado Laptop 16GB y llenar linea 1
            search_picker(line0, "SKU-AUDIT-16", expect="16GB")
            pick_option(line0, "16GB")
            page.locator(".ven-quote-line").nth(0).locator(".ven-line-qty").fill("2")
            page.locator(".ven-quote-line").nth(0).locator(".ven-line-price").fill("100.00")
            page.locator(".ven-quote-line").nth(0).locator(".ven-line-discount").fill("0")
            page.locator(".ven-quote-line").nth(0).locator(".ven-line-tax").fill("0.18")
            page.locator(".ven-quote-form input[name=notes]").fill("cotizacion auditoria")
            page.wait_for_timeout(150)
            check("linea 1: total calculado visible (RD$ 236.00)",
                  "236.00" in page.locator(".ven-quote-line").nth(0).locator("[data-line-total]").inner_text(),
                  page.locator(".ven-quote-line").nth(0).locator("[data-line-total]").inner_text())

            # ---------- Creacion rapida de cliente desde la cotizacion ----------
            client.locator("[data-picker-create]").click()
            page.locator("#venQuickClientForm").wait_for(state="visible", timeout=4000)
            qc = page.locator("#venQuickClientForm")
            qc.locator('input[name="name"]').fill("Cliente Creado Rapido SRL")
            qc.locator('select[name="doc_type"]').select_option("rnc")
            qc.locator('input[name="doc_number"]').fill("123")
            qc.locator('input[name="email"]').fill("rapido@audit.do")
            qc.locator('input[name="phone"]').fill("809-555-3333")
            qc.locator("[data-form-save]").click()
            qc.locator("[data-form-err]").wait_for(state="visible", timeout=4000)
            check("alta cliente: error de validacion del backend visible sin perder datos",
                  "documento" in qc.locator("[data-form-err]").inner_text().lower()
                  and qc.locator('input[name="name"]').input_value() == "Cliente Creado Rapido SRL"
                  and qc.locator('input[name="email"]').input_value() == "rapido@audit.do",
                  (qc.locator("[data-form-err]").inner_text(), qc.locator('input[name="name"]').input_value()))
            qc.locator('input[name="doc_number"]').fill("130123454")
            page.evaluate("""() => {
              const f = document.querySelector('#venQuickClientForm');
              if (!f) return;
              f.dispatchEvent(new Event('submit', {bubbles: true, cancelable: true}));
              f.dispatchEvent(new Event('submit', {bubbles: true, cancelable: true}));
            }""")
            page.locator("#venQuickClientForm").wait_for(state="detached", timeout=6000)
            page.wait_for_timeout(300)
            check("alta cliente: cierra modal y selecciona automaticamente el cliente creado",
                  "Cliente Creado Rapido SRL" in client.locator(".ven-picker-selected-card").inner_text()
                  and "130123454" in client.locator(".ven-picker-selected-card").inner_text(),
                  client.locator(".ven-picker-selected-card").inner_text())
            _st, _j = req(d["admin"], "GET", "/erp/api/contacts?role=cliente&q=" + urllib.parse.quote("Cliente Creado Rapido SRL"))
            _rows = [c for c in (_j.get("contacts") or []) if c["name"] == "Cliente Creado Rapido SRL"]
            check("alta cliente: API oficial Contactos crea exactamente uno (doble submit protegido)",
                  len(_rows) == 1 and _rows[0]["id"] and "cliente" in (_rows[0].get("roles") or []),
                  _rows)
            new_client_id = _rows[0]["id"] if _rows else ""
            check("alta cliente: conserva la linea y notas de la cotizacion",
                  page.locator(".ven-quote-line").nth(0).locator(".ven-line-price").input_value() == "100.00"
                  and page.locator(".ven-quote-form input[name=notes]").input_value() == "cotizacion auditoria")

            # ---------- Creacion rapida de producto/servicio y segunda linea ----------
            page.click("#venQuoteAddLine")
            page.wait_for_timeout(300)
            check("agregar linea crea segunda tarjeta y mueve el foco al nuevo buscador",
                  page.locator(".ven-quote-line").count() == 2
                  and page.evaluate("!!document.activeElement.closest('.ven-quote-line')"),
                  page.evaluate("document.activeElement.className"))
            line1 = line_scope(1)
            line1.locator("[data-picker-create]").click()
            page.locator("#venQuickProductForm").wait_for(state="visible", timeout=4000)
            wait_until(lambda: page.locator("#venQuickUnit").is_enabled())
            qp = page.locator("#venQuickProductForm")
            qp.locator('input[name="name"]').fill("Servicio Soporte Auditoria")
            qp.locator('select[name="type"]').select_option("service")
            qp.locator('input[name="code"]').fill("SRV-AUD-1")
            qp.locator('select[name="unit_id"]').select_option("uom_und")
            page.evaluate("""() => {
              const f = document.querySelector('#venQuickProductForm');
              if (!f) return;
              f.dispatchEvent(new Event('submit', {bubbles: true, cancelable: true}));
              f.dispatchEvent(new Event('submit', {bubbles: true, cancelable: true}));
            }""")
            page.locator("#venQuickProductForm").wait_for(state="detached", timeout=6000)
            page.wait_for_timeout(320)
            check("alta producto/servicio: cierra modal y selecciona variante predeterminada en la linea actual",
                  "Servicio Soporte Auditoria" in line1.locator(".ven-picker-selected-card").inner_text()
                  and "Servicio" in line1.locator(".ven-picker-selected-card").inner_text()
                  and "Predeterminada" in line1.locator(".ven-picker-selected-card").inner_text(),
                  line1.locator(".ven-picker-selected-card").inner_text())
            _st, _j = req(d["admin"], "GET", "/erp/api/products?q=SRV-AUD-1&active=true")
            _prows = _j.get("products") or []
            check("alta producto/servicio: API oficial Productos crea uno con variante predeterminada (doble submit protegido)",
                  len(_prows) == 1 and _prows[0]["name"] == "Servicio Soporte Auditoria"
                  and _prows[0]["type"] == "service" and _prows[0].get("default_variant"),
                  _prows)
            new_prod_id = _prows[0]["id"] if _prows else ""
            new_var_id = ((_prows[0].get("default_variant") or {}).get("id") if _prows else "")
            page.locator(".ven-quote-line").nth(1).locator(".ven-line-qty").fill("1")
            page.locator(".ven-quote-line").nth(1).locator(".ven-line-price").fill("50.00")
            page.locator(".ven-quote-line").nth(1).locator(".ven-line-tax").fill("0.18")
            page.wait_for_timeout(150)
            check("alta producto/servicio: conserva datos de la cotizacion y calcula linea 2",
                  "59.00" in page.locator(".ven-quote-line").nth(1).locator("[data-line-total]").inner_text()
                  and page.locator(".ven-quote-form input[name=notes]").input_value() == "cotizacion auditoria")
            check("linea 2: muestra accion eliminar con area tactil y total visible",
                  page.locator(".ven-quote-line").nth(1).locator(".ven-line-remove").count() == 1)
            # Validacion sin perder datos: quitar cliente
            # (no se quita el cliente al final; probamos error de linea temporalmente)
            page.locator(".ven-quote-line").nth(1).locator(".ven-line-price").fill("")
            page.locator(".ven-quote-form [data-form-save]").click()
            page.wait_for_timeout(250)
            check("validacion: error junto a la linea y datos previos se conservan",
                  page.locator(".ven-quote-line").nth(1).locator(".ven-line-error").is_visible()
                  and page.locator(".ven-quote-form input[name=notes]").input_value() == "cotizacion auditoria"
                  and "Servicio Soporte Auditoria" in line1.locator(".ven-picker-selected-card").inner_text(),
                  page.locator(".ven-quote-line").nth(1).locator(".ven-line-error").inner_text())
            page.locator(".ven-quote-line").nth(1).locator(".ven-line-price").fill("50.00")
            page.wait_for_timeout(120)
            page.locator(".ven-quote-form [data-form-save]").click()
            page.wait_for_timeout(950)
            check("cotizacion con dos lineas guardada y lista en Cotizaciones",
                  page.locator(".ven-quote-modal").count() == 0
                  and page.locator("#quotesList .ven-item").count() == 1
                  and "COT-000001" in page.locator("#quotesList .ven-item").first.inner_text()
                  and "295.00" in page.locator("#quotesList .ven-item").first.inner_text(),
                  page.locator("#quotesList").inner_text()[:260])
            _st, _qlist = req(d["admin"], "GET", "/erp/api/sales/quotes?q=COT-000001")
            _qid = (_qlist.get("quotes") or [{}])[0].get("id")
            _st, _qdet = req(d["admin"], "GET", "/erp/api/sales/quotes/" + str(_qid))
            _q = _qdet.get("quote") or {}
            _qlines = _q.get("lines") or []
            check("cotizacion guardada: dos lineas, cliente nuevo, variantes exactas y total backend",
                  _q.get("contact_id") == new_client_id and _q.get("grand_total") == 29500
                  and len(_qlines) == 2 and _qlines[0].get("variant_id") == d["var_multi"]
                  and _qlines[1].get("product_id") == new_prod_id and _qlines[1].get("variant_id") == new_var_id,
                  (_q.get("contact_id"), new_client_id, _q.get("grand_total"), _qlines))

            # ---------- Flujo funcional existente ----------
            page.locator("#quotesList .ven-item .ven-open").first.click()
            page.wait_for_timeout(250)
            click_modal_action("Enviar"); page.wait_for_timeout(650)
            page.locator("#quotesList .ven-item .ven-open").first.click(); page.wait_for_timeout(200)
            click_modal_action("Aceptar"); page.wait_for_timeout(650)
            page.locator("#quotesList .ven-item .ven-open").first.click(); page.wait_for_timeout(200)
            click_modal_action("Convertir a pedido"); page.wait_for_timeout(350)
            page.locator('.dialog[role="dialog"] [data-form-save]').click()
            page.wait_for_timeout(950)
            check("cotizacion convertida crea pedido y abre detalle",
                  page.locator('.dialog[role="dialog"]').count() == 1
                  and "Pedido PED-000001" in page.locator('.dialog[role="dialog"]').inner_text(),
                  page.locator('.dialog[role="dialog"]').inner_text()[:220] if page.locator('.dialog[role="dialog"]').count() else "sin modal")
            page.keyboard.press("Escape"); page.wait_for_timeout(250)
            check("seccion Pedidos lista el pedido en Borrador",
                  page.locator("#ordersList .ven-item").count() == 1
                  and "PED-000001" in page.locator("#ordersList").inner_text()
                  and page.locator("#ordersList .badge", has_text="Borrador").count() == 1)
            page.locator("#ordersList .ven-item .ven-open").first.click(); page.wait_for_timeout(220)
            click_modal_action("Confirmar pedido"); page.wait_for_timeout(300)
            conf = page.locator('.dialog[role="dialog"]')
            conf.locator('input[name="reserve_stock"]').check()
            conf.locator('select[name="warehouse_id"]').select_option("wh_default")
            conf.locator('[data-form-save]').click(); page.wait_for_timeout(800)
            check("pedido confirmado con reserva aparece Confirmado",
                  page.locator("#ordersList .ven-item .badge", has_text="Confirmado").count() == 1,
                  page.locator("#ordersList").inner_text()[:220])
            page.locator("#ordersList .ven-item .ven-open").first.click(); page.wait_for_timeout(220)
            click_modal_action("Despachar"); page.wait_for_timeout(300)
            dsp = page.locator('.dialog[role="dialog"]')
            dsp.locator('select[name="warehouse_id"]').select_option("wh_default")
            dsp.locator('[data-form-save]').click(); page.wait_for_timeout(850)
            check("despacho completo pasa pedido a Despachado",
                  page.locator("#ordersList .ven-item .badge", has_text="Despachado").count() == 1,
                  page.locator("#ordersList").inner_text()[:220])
            go_main("facturas")
            page.click("#btnNewInvoice"); page.wait_for_timeout(450)
            inv_form = page.locator('.dialog[role="dialog"]')
            wait_until(lambda: page.locator("#venInvOrder option").count() > 1)
            opt_val = page.locator('#venInvOrder option').nth(1).get_attribute("value")
            inv_form.locator("#venInvOrder").select_option(opt_val)
            page.wait_for_timeout(150)
            inv_form.locator('[data-form-save]').click(); page.wait_for_timeout(850)
            check("factura borrador creada desde pedido abre detalle",
                  page.locator('.dialog[role="dialog"]').count() == 1
                  and "FAC-000001" in page.locator('.dialog[role="dialog"]').inner_text())
            click_modal_action("Emitir factura"); page.wait_for_timeout(350)
            issue = page.locator('.dialog[role="dialog"]')
            issue.locator('select[name="fiscal_sequence_id"]').select_option(d["seq_b01"])
            issue.locator('[data-form-save]').click(); page.wait_for_timeout(900)
            check("factura emitida con NCF B011, inmutable y con boton Imprimir",
                  page.locator('.dialog[role="dialog"]').count() == 1
                  and "B011" in page.locator('.dialog[role="dialog"]').inner_text()
                  and "inmutable" in page.locator('.dialog[role="dialog"]').inner_text()
                  and page.locator('.dialog[role="dialog"] [data-modal-action]', has_text="Imprimir").count() == 1)
            page.keyboard.press("Escape"); page.wait_for_timeout(250)
            page.locator("#invoicesList .ven-item .ven-open").first.click(); page.wait_for_timeout(240)
            click_modal_action("Registrar cobro"); page.wait_for_timeout(500)
            pay_form = page.locator('.dialog[role="dialog"]')
            wait_until(lambda: page.locator("#venPayInvoice option").count() > 1)
            pay_form.locator('select[name="payment_method_id"]').select_option(d["pm_cash"])
            pay_form.locator('[data-form-save]').click(); page.wait_for_timeout(950)
            check("cobro contabilizado abre detalle posted con transaccion financiera",
                  page.locator('.dialog[role="dialog"]').count() == 1
                  and "Contabilizado" in page.locator('.dialog[role="dialog"]').inner_text()
                  and "Transacción financiera" in page.locator('.dialog[role="dialog"]').inner_text())
            page.keyboard.press("Escape"); page.wait_for_timeout(250)
            go_main("facturas")
            check("factura aparece Pagada tras aplicar cobro",
                  page.locator("#invoicesList .badge", has_text="Pagada").count() == 1)
            page.locator("#invoicesList .ven-item .ven-open").first.click(); page.wait_for_timeout(240)
            click_modal_action("Nota de crédito"); page.wait_for_timeout(520)
            cn_form = page.locator('.dialog[role="dialog"]')
            cn_form.locator('textarea[name="reason"]').fill("Descuento acordado")
            cn_form.locator('[data-form-save]').click(); page.wait_for_timeout(850)
            click_modal_action("Emitir nota"); page.wait_for_timeout(350)
            cn_issue = page.locator('.dialog[role="dialog"]')
            cn_issue.locator('select[name="fiscal_sequence_id"]').select_option(d["seq_nc"])
            cn_issue.locator('[data-form-save]').click(); page.wait_for_timeout(850)
            check("nota de credito emitida con NCF y documento inmutable",
                  page.locator('.dialog[role="dialog"]').count() == 1
                  and "NC1" in page.locator('.dialog[role="dialog"]').inner_text()
                  and "inmutable" in page.locator('.dialog[role="dialog"]').inner_text())
            page.keyboard.press("Escape"); page.wait_for_timeout(220)
            go_secondary("Notas de crédito", "#venPanelNotasCredito")
            check("seccion Notas de credito abre desde Mas y lista la nota emitida",
                  page.locator("#creditList .ven-item").count() == 1
                  and page.locator("#creditList .badge", has_text="Emitida").count() == 1,
                  page.locator("#creditList").inner_text()[:200])
            # Devolucion
            go_main("facturas")
            page.click("#btnNewInvoice"); page.wait_for_timeout(450)
            rf = page.locator('.dialog[role="dialog"]')
            rf.locator('select[name="contact_id"]').select_option(d["cli"])
            rf.locator(".ven-line-variant").first.select_option(d["var"])
            rf.locator(".ven-line-qty").first.fill("1")
            rf.locator(".ven-line-price").first.fill("50.00")
            rf.locator(".ven-line-tax").first.fill("0.18")
            rf.locator('[data-form-save]').click(); page.wait_for_timeout(750)
            click_modal_action("Emitir factura"); page.wait_for_timeout(350)
            rf2 = page.locator('.dialog[role="dialog"]')
            rf2.locator('select[name="fiscal_sequence_id"]').select_option(d["seq_b01"])
            rf2.locator('[data-form-save]').click(); page.wait_for_timeout(850)
            click_modal_action("Devolución"); page.wait_for_timeout(500)
            ret_form = page.locator('.dialog[role="dialog"]')
            ret_form.locator('input[name="reason"]').fill("Producto defectuoso")
            ret_form.locator('[data-form-save]').click(); page.wait_for_timeout(850)
            click_modal_action("Aprobar"); page.wait_for_timeout(700)
            go_secondary("Devoluciones", "#venPanelDevoluciones")
            check("devolucion aprobada visible en lista Aprobada",
                  page.locator("#returnsList .ven-item").count() == 1
                  and page.locator("#returnsList .badge", has_text="Aprobada").count() == 1)
            page.locator("#returnsList .ven-item .ven-open").first.click(); page.wait_for_timeout(220)
            click_modal_action("Recibir físicamente"); page.wait_for_timeout(300)
            rcv = page.locator('.dialog[role="dialog"]')
            rcv.locator('select[name="warehouse_id"]').select_option("wh_default")
            rcv.locator('[data-form-save]').click(); page.wait_for_timeout(850)
            check("devolucion recibida fisicamente pasa a Recibida",
                  page.locator("#returnsList .badge", has_text="Recibida").count() == 1)
            go_secondary("Cobros", "#venPanelCobros")
            check("seccion Cobros abre desde Mas y lista el cobro contabilizado",
                  page.locator("#paymentsList .ven-item").count() == 1
                  and page.locator("#paymentsList .badge", has_text="Contabilizado").count() == 1)

            # ---------- Busqueda global y parametro vista ----------
            _st, _sr = req(d["admin"], "GET", "/erp/api/search?q=" + urllib.parse.quote("COT-000001"))
            _hit = next((i for i in (_sr.get("items") or []) if "/modules/ventas/" in str(i.get("url", ""))), None)
            check("buscador global devuelve enlace de Ventas con vista y q",
                  _hit is not None and "vista=cotizaciones" in _hit["url"] and "q=COT-000001" in _hit["url"],
                  _sr.get("items"))
            if _hit:
                page.goto("http://127.0.0.1:%d%s" % (PORT, _hit["url"]), wait_until="networkidle")
                page.wait_for_timeout(600)
                check("navegacion por parametro vista+q abre Cotizaciones y aplica busqueda",
                      page.locator("#venPanelCotizaciones").is_visible()
                      and page.locator("#quotesSearch").input_value() == "COT-000001"
                      and page.locator("#quotesList .ven-item").count() == 1,
                      (page.locator("#venPanelCotizaciones").is_visible(), page.locator("#quotesSearch").input_value()))

            # ---------- SPA: ir al inicio y regresar a Ventas ----------
            page.goto(B + "/modules/ventas/", wait_until="networkidle")
            page.wait_for_timeout(500)
            page.click("#btnHome")
            page.locator('.app-tile[data-module="ventas"]').wait_for(state="visible", timeout=6000)
            page.wait_for_timeout(400)
            page.locator('.app-tile[data-module="ventas"]').click()
            page.locator("#view-ventas:visible").wait_for(state="visible", timeout=6000)
            page.wait_for_timeout(700)
            open_more_panel()
            check("regreso por SPA conserva navegacion de Ventas y abre Mas",
                  page.locator("#venMoreSectionsPanel").is_visible()
                  and page.locator("#venMoreSectionsPanel .ven-more-item").count() == 4,
                  page.locator("#venMoreSectionsPanel").inner_text()[:180])
            page.keyboard.press("Escape"); page.wait_for_timeout(220)

            # ---------- Ciclo de vida de los buscadores de cotizacion ----------
            go_main("resumen")
            page.evaluate("""() => {
              if (window.__venLcInstalled) return;
              const origAdd = Document.prototype.addEventListener;
              const origRemove = Document.prototype.removeEventListener;
              const origFetch = window.fetch;
              const rec = {added: [], active: 0, urls: [], origAdd: origAdd, origRemove: origRemove, origFetch: origFetch};
              Document.prototype.addEventListener = function(type, fn, opts) {
                if (this === document && type === "click" && opts === false) {
                  rec.added.push(fn); rec.active = rec.added.length;
                }
                return origAdd.call(this, type, fn, opts);
              };
              Document.prototype.removeEventListener = function(type, fn, opts) {
                if (this === document && type === "click" && opts === false) {
                  const i = rec.added.indexOf(fn);
                  if (i > -1) { rec.added.splice(i, 1); rec.active = rec.added.length; }
                }
                return origRemove.call(this, type, fn, opts);
              };
              window.fetch = function(url, opts) {
                rec.urls.push(String(url || ""));
                if (String(url || "").includes("/api/contacts?")
                    && decodeURIComponent(String(url || "").replace(/\+/g, " ")).includes("Cliente Pendiente")) {
                  return new Promise((resolve, reject) => {
                    setTimeout(() => origFetch.call(window, url, opts).then(resolve, reject), 800);
                  });
                }
                return origFetch.call(window, url, opts);
              };
              window.__venLcInstalled = true;
              window.__venLc = rec;
            }""")
            _lc_base = page.evaluate("window.__venLc.active")
            for _ci in range(4):
                page.click("#btnQuickQuote")
                page.locator(".ven-quote-modal").wait_for(state="visible", timeout=4000)
                page.wait_for_timeout(120)
                _open_listeners = page.evaluate("window.__venLc.active")
                if _ci == 0:
                    page.locator("#venQuoteClientPicker input").fill("Cliente Timer")
                    page.wait_for_timeout(60)
                    page.locator(".ven-quote-modal [data-form-cancel]").click()
                    page.wait_for_timeout(450)
                    _timer_reqs = page.evaluate("window.__venLc.urls.filter(u => decodeURIComponent(String(u).replace(/\+/g, ' ')).includes('Cliente Timer')).length")
                    check("ciclo de vida: cerrar modal cancela debounce pendiente sin lanzar busqueda",
                          _timer_reqs == 0, _timer_reqs)
                elif _ci == 1:
                    page.locator("#venQuoteClientPicker input").fill("Cliente Pendiente")
                    page.wait_for_timeout(360)
                    page.evaluate("""() => {
                      const r = document.querySelector('#venQuoteClientPicker .ven-picker');
                      window.__closedPickerRoot = r;
                      window.__closedPickerHTML = r ? r.innerHTML : '';
                    }""")
                    page.locator(".ven-quote-modal [data-form-cancel]").click()
                    page.wait_for_timeout(1150)
                    _late = page.evaluate("""() => ({
                      disconnected: !window.__closedPickerRoot.isConnected,
                      unchanged: window.__closedPickerRoot.innerHTML === window.__closedPickerHTML,
                      pendingUrl: window.__venLc.urls.filter(u => decodeURIComponent(String(u).replace(/\+/g, ' ')).includes('Cliente Pendiente')).length
                    })""")
                    check("ciclo de vida: respuesta asincrona pendiente se invalida y no actualiza el buscador destruido",
                          _late["disconnected"] and _late["unchanged"] and _late["pendingUrl"] == 1, _late)
                else:
                    page.locator(".ven-quote-modal [data-form-cancel]").click()
                    page.wait_for_timeout(160)
                page.wait_for_timeout(120)
                check("ciclo de vida %d: abrir/cerrar destruye clientPicker y linePickers sin acumular listeners" % (_ci + 1),
                      page.locator(".ven-quote-modal").count() == 0
                      and page.evaluate("window.__venLc.active") == _lc_base
                      and _open_listeners >= _lc_base + 2,
                      (page.locator(".ven-quote-modal").count(), page.evaluate("window.__venLc.active"),
                       _lc_base, _open_listeners))
            page.evaluate("""() => {
              const rec = window.__venLc;
              if (rec) {
                Document.prototype.addEventListener = rec.origAdd;
                Document.prototype.removeEventListener = rec.origRemove;
                if (rec.origFetch) window.fetch = rec.origFetch;
                delete window.__venLc; delete window.__venLcInstalled;
                delete window.__closedPickerRoot; delete window.__closedPickerHTML;
              }
            }""")
            # tras varios ciclos, reabrir sigue funcionando
            page.click("#btnQuickQuote")
            page.locator(".ven-quote-modal").wait_for(state="visible", timeout=4000)
            page.wait_for_timeout(200)
            check("ciclo de vida: tras varios ciclos el formulario reabre con un cliente y una linea funcionales",
                  page.locator("#venQuoteClientPicker .ven-picker-input").is_visible()
                  and page.locator(".ven-quote-line").count() == 1
                  and page.locator("#venQuoteClientPicker").count() == 1)
            page.locator(".ven-quote-modal [data-form-cancel]").click()
            page.wait_for_timeout(220)

            # ---------- Responsive real del formulario de cotizacion ----------
            def quote_geometry():
                return page.evaluate("""() => {
                  const m = document.querySelector('.ven-quote-modal');
                  if (!m) return {ok:false, reason:'sin modal'};
                  const r = m.getBoundingClientRect();
                  const vw = window.innerWidth, vh = window.innerHeight;
                  const docOverflow = document.documentElement.scrollWidth > vw + 2;
                  const modalOverflow = m.scrollWidth > m.clientWidth + 2;
                  const scroll = m.querySelector('.ven-quote-scroll');
                  const scrollOverflow = scroll ? scroll.scrollWidth > scroll.clientWidth + 2 : false;
                  const controls = Array.from(m.querySelectorAll('input,select,textarea,button,.ven-picker,.ven-quote-line'))
                    .filter(el => { const b = el.getBoundingClientRect(); return b.width > 0 && b.height > 0; });
                  const sr = scroll ? scroll.getBoundingClientRect() : r;
                  const outside = controls.filter(el => {
                    const b = el.getBoundingClientRect();
                    const inScroll = !!(scroll && scroll.contains(el));
                    const hBad = inScroll ? (b.left < sr.left - 1 || b.right > sr.right + 1)
                                          : (b.left < r.left - 1 || b.right > r.right + 1);
                    const vBad = inScroll ? false : (b.top < r.top - 1 || b.bottom > r.bottom + 1);
                    return hBad || vBad;
                  }).map(el => el.tagName + '.' + (el.className || ''));
                  const footer = m.querySelector('.ven-quote-footer');
                  const fr = footer ? footer.getBoundingClientRect() : null;
                  const footerVisible = !!fr && fr.top >= r.top - 1 && fr.bottom <= vh + 1 && fr.bottom <= r.bottom + 1;
                  const smallButtons = Array.from(m.querySelectorAll('.ven-line-remove,#venQuoteAddLine,.ven-quote-footer .btn,[data-picker-create]'))
                    .filter(el => { const b = el.getBoundingClientRect(); return b.width > 0 && b.height > 0 && b.height < 43.5; })
                    .map(el => (el.id || el.className) + ':' + el.getBoundingClientRect().height);
                  const smallLabels = Array.from(m.querySelectorAll('label,.ven-field-label'))
                    .filter(el => { const b = el.getBoundingClientRect(); return b.width > 0 && b.height > 0 && parseFloat(getComputedStyle(el).fontSize) < 10.5; })
                    .map(el => (el.textContent || '').trim().slice(0, 20) + ':' + getComputedStyle(el).fontSize);
                  const overlaps = [];
                  m.querySelectorAll('.ven-ql-fields').forEach(g => {
                    const kids = Array.from(g.children).map(el => el.getBoundingClientRect());
                    for (let i = 0; i < kids.length; i++) for (let j = i + 1; j < kids.length; j++) {
                      const a = kids[i], b = kids[j];
                      if (a.left < b.right - 1 && b.left < a.right - 1 && a.top < b.bottom - 1 && b.top < a.bottom - 1) overlaps.push([i, j]);
                    }
                  });
                  const lines = Array.from(m.querySelectorAll('.ven-quote-line')).map(el => getComputedStyle(el).gridTemplateColumns);
                  return {ok: !docOverflow && !modalOverflow && !scrollOverflow && outside.length === 0 && footerVisible
                    && smallButtons.length === 0 && smallLabels.length === 0 && overlaps.length === 0,
                    vw, vh, modal:[r.left, r.top, r.right, r.bottom], docOverflow, modalOverflow, scrollOverflow,
                    outside: outside.slice(0, 6), footerVisible, smallButtons: smallButtons.slice(0, 6),
                    smallLabels: smallLabels.slice(0, 6), overlaps, lines};
                }""")

            for w in (320, 360, 390, 430, 768, 1280):
                page.set_viewport_size({"width": w, "height": 820})
                page.wait_for_timeout(220)
                page.evaluate("() => { if (window.ERP && ERP.setActiveTab) ERP.setActiveTab('resumen'); }")
                page.wait_for_timeout(300)
                page.click("#btnQuickQuote")
                page.locator(".ven-quote-modal").wait_for(state="visible", timeout=4000)
                page.wait_for_timeout(260)
                g = quote_geometry()
                check("responsive cotizacion %d px: sin desbordamiento, controles dentro, etiquetas y tactil" % w,
                      g.get("ok"), g)
                if w <= 430:
                    _mr = g.get("modal") or [0, 0, 0, 0]
                    check("responsive cotizacion %d px: modal de altura completa y acciones inferiores visibles" % w,
                          g.get("footerVisible") and (_mr[3] - _mr[1]) >= 760,
                          (g.get("modal"), g.get("footerVisible")))
                if w == 1280:
                    check("escritorio conserva distribucion eficiente (linea en columnas, campos en fila)",
                          len((g.get("lines") or [""])[0].split()) >= 3,
                          g.get("lines"))
                if w == 320:
                    page.locator(".ven-quote-form input[name=notes]").fill("no perder en movil")
                    page.click("#venQuoteAddLine")
                    page.wait_for_timeout(250)
                    check("movil: agregar linea mantiene foco y permite varias tarjetas",
                          page.locator(".ven-quote-line").count() == 2
                          and page.evaluate("!!document.activeElement.closest('.ven-quote-line')"),
                          page.locator(".ven-quote-line").count())
                    page.locator(".ven-quote-line").nth(1).locator(".ven-line-remove").click()
                    page.wait_for_timeout(250)
                    check("movil: quitar linea no pierde foco ni datos",
                          page.locator(".ven-quote-line").count() == 1
                          and page.locator(".ven-quote-form input[name=notes]").input_value() == "no perder en movil"
                          and page.evaluate("!!document.activeElement.closest('.ven-quote-modal')"),
                          page.locator(".ven-quote-line").count())
                    page.locator(".ven-quote-form [data-form-save]").click()
                    page.wait_for_timeout(250)
                    g2 = quote_geometry()
                    check("movil: validacion visible sin perder datos ni desbordar",
                          page.locator("[data-client-error]").is_visible()
                          and page.locator(".ven-quote-line .ven-line-error").is_visible()
                          and page.locator(".ven-quote-form input[name=notes]").input_value() == "no perder en movil"
                          and g2.get("ok"), (g2, page.locator(".ven-quote-form [data-form-err]").inner_text()))
                    page.keyboard.press("Escape")
                else:
                    page.locator(".ven-quote-modal [data-form-cancel]").click()
                page.wait_for_timeout(220)

            # ---------- Navegacion movil: 5 accesos, etiquetas completas, Mas ----------
            page.set_viewport_size({"width": 390, "height": 820})
            page.wait_for_timeout(280)
            check("movil: barra superior oculta y barra inferior con 5 accesos (sin duplicar)",
                  not page.locator(".seg").is_visible()
                  and page.locator("#moduleTabbar.ven-tabbar").is_visible()
                  and page.locator("#moduleTabbar.ven-tabbar [data-mtab]").count() == 5,
                  page.locator("#moduleTabbar.ven-tabbar").inner_text())
            _mt = page.locator("#moduleTabbar.ven-tabbar [data-mtab] > span:last-child").all_inner_texts()
            _trunc = page.evaluate("""() => Array.from(document.querySelectorAll('#moduleTabbar.ven-tabbar [data-mtab] > span:last-child'))
              .map(el => ({t: el.textContent, sw: el.scrollWidth, cw: el.clientWidth}))
              .filter(x => x.sw > x.cw + 1)""")
            check("movil: etiquetas completas sin truncar en barra principal",
                  _mt == ["Resumen", "Cotizaciones", "Pedidos", "Facturas", "Más"] and not _trunc,
                  (_mt, _trunc))
            _m_more = page.locator('#moduleTabbar [data-mtab="mas"]')
            check("movil: boton Mas tiene aria-haspopup=dialog y aria-expanded=false inicial",
                  _m_more.get_attribute("aria-haspopup") == "dialog"
                  and _m_more.get_attribute("aria-expanded") == "false",
                  (_m_more.get_attribute("aria-haspopup"), _m_more.get_attribute("aria-expanded")))
            _m_more.click()
            page.locator("#venMoreSectionsPanel").wait_for(state="visible", timeout=4000)
            check("movil: abrir panel desde barra inferior actualiza aria-expanded=true",
                  _m_more.get_attribute("aria-expanded") == "true"
                  and _m_more.get_attribute("aria-current") == "page",
                  (_m_more.get_attribute("aria-expanded"), _m_more.get_attribute("aria-current")))
            page.keyboard.press("Escape")
            page.wait_for_timeout(260)
            check("movil: Escape cierra panel, aria-expanded=false y devuelve foco al boton Mas",
                  page.locator("#venMoreSectionsPanel").count() == 0
                  and _m_more.get_attribute("aria-expanded") == "false"
                  and page.evaluate("document.activeElement.dataset.mtab || ''") == "mas",
                  (_m_more.get_attribute("aria-expanded"), page.evaluate("document.activeElement.dataset.mtab || ''")))
            _m_more.click()
            page.locator("#venMoreSectionsPanel").wait_for(state="visible", timeout=4000)
            check("movil: Mas abre panel con secciones completas",
                  page.locator("#venMoreSectionsPanel .ven-more-item strong").all_inner_texts()
                  == ["Notas de crédito", "Devoluciones", "Cobros", "Secuencias fiscales"])
            page.locator('#venMoreSectionsPanel [data-more-section="cobros"]').click()
            page.locator("#venPanelCobros").wait_for(state="visible", timeout=4000)
            page.wait_for_timeout(350)
            check("movil: seleccionar Cobros cierra panel, aria-expanded=false y estado activo queda en Mas",
                  page.locator("#venMoreSectionsPanel").count() == 0
                  and page.locator('#moduleTabbar [data-mtab="mas"].active').count() == 1
                  and page.locator('#moduleTabbar [data-mtab="mas"]').get_attribute("aria-expanded") == "false"
                  and page.locator('#moduleTabbar [data-mtab="mas"]').get_attribute("aria-current") == "page",
                  (page.locator('#moduleTabbar [data-mtab="mas"]').get_attribute("aria-expanded"),
                   page.locator('#moduleTabbar [data-mtab="mas"]').get_attribute("aria-current")))
            page.click('#moduleTabbar [data-mtab="resumen"]')
            page.wait_for_timeout(350)
            check("movil: volver a Resumen restaura estado activo principal",
                  page.locator("#venPanelResumen").is_visible()
                  and page.locator('#moduleTabbar [data-mtab="resumen"].active').count() == 1)
            page.set_viewport_size({"width": 1280, "height": 900})
            ctx.close()

            # ---------- Permisos member: Sin Secuencias en Mas, alta producto 403 ----------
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
            mpage.click("#btnMoreSections")
            mpage.locator("#venMoreSectionsPanel").wait_for(state="visible", timeout=4000)
            _mlabels = mpage.locator("#venMoreSectionsPanel .ven-more-item strong").all_inner_texts()
            check("member: panel Mas no muestra Secuencias fiscales",
                  _mlabels == ["Notas de crédito", "Devoluciones", "Cobros"]
                  and "Secuencias fiscales" not in mpage.locator("#venMoreSectionsPanel").inner_text(),
                  _mlabels)
            mpage.keyboard.press("Escape"); mpage.wait_for_timeout(250)
            mpage.click("#btnQuickQuote")
            mpage.locator(".ven-quote-modal").wait_for(state="visible", timeout=4000)
            mpage.wait_for_timeout(400)
            mline = mpage.locator('.ven-quote-line').nth(0).locator('.ven-line-product-picker')
            mline.locator("[data-picker-create]").click()
            mpage.wait_for_timeout(400)
            check("member: accion crear producto permanece visible pero respeta permisos sin abrir alta",
                  mline.locator("[data-picker-create]").is_visible()
                  and mpage.locator("#venQuickProductForm").count() == 0
                  and "Solo administradores" in mpage.locator("#toast").inner_text(),
                  (mpage.locator("#venQuickProductForm").count(), mpage.locator("#toast").inner_text()))
            _st_api, _ = req({}, "POST", "/erp/api/login", {"username": "member@ven.test", "password": "member123"})
            _mj = {}
            _st, _ = req(_mj, "POST", "/erp/api/login", {"username": "member@ven.test", "password": "member123"})
            _st, _pj_attempt = req(_mj, "POST", "/erp/api/products", {
                "name": "Producto No Autorizado", "code": "NOAUTH-1", "unit_id": "uom_und"})
            check("member: API oficial Productos rechaza creacion (403)", _st == 403, (_st, _pj_attempt))
            _st, _pj = req(d["admin"], "GET", "/erp/api/products?q=NOAUTH-1&active=true")
            check("member: producto no fue creado", len(_pj.get("products") or []) == 0, _pj)
            mpage.keyboard.press("Escape"); mpage.wait_for_timeout(200)
            mpage.keyboard.press("Escape"); mpage.wait_for_timeout(200)
            mpage.click('.seg [data-tab-seg="pedidos"]')
            _end = time.time() + 6
            while time.time() < _end and mpage.locator("#ordersList .ven-item").count() == 0:
                mpage.wait_for_timeout(100)
            check("member con acceso de sucursal ve pedido de su sucursal",
                  mpage.locator("#ordersList .ven-item").count() == 1
                  and "PED-000001" in mpage.locator("#ordersList").inner_text(),
                  (mpage.locator("#ordersList").inner_text()[:180], merrors[:2]))
            mctx.close()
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
