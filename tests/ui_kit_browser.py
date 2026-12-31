#!/usr/bin/env python3
"""Pruebas de navegador del laboratorio UI Kit (opcional: requiere Playwright).

Levanta una copia aislada del ERP, siembra datos ficticios y ejercita los
componentes interactivos, viewport real, foco de overlays y la integración
desde Cuenta. Si Playwright/Chromium no están instalados, se omite (código 0)
para no introducir infraestructura de CI no justificada.

Uso:  python3 tests/ui_kit_browser.py
"""
import json, os, shutil, subprocess, sys, tempfile, time, urllib.request, urllib.error

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PORT = 18178
B = "http://127.0.0.1:%d/erp" % PORT
fails = []


def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else " :: " + str(extra)[:240]))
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
                    k, v = kv.split("=", 1); jar[k.strip()] = v.strip()
            txt = resp.read().decode("utf-8", "replace")
            return resp.status, (json.loads(txt) if txt.strip().startswith(("{", "[")) else txt)
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")[:200]


def drag_vertical(page, locator, dy):
    box = locator.bounding_box()
    x = box["x"] + box["width"] / 2
    y = box["y"] + box["height"] / 2
    page.mouse.move(x, y); page.mouse.down()
    for i in range(1, 9):
        page.mouse.move(x, y + dy * i / 8); page.wait_for_timeout(15)
    page.mouse.up(); page.wait_for_timeout(350)


def seed():
    admin, member = {}, {}
    req(admin, "POST", "/erp/api/setup", {"name": "Admin Demos", "username": "admin@ui.test", "password": "admin12345", "company": "Demos SRL"})
    req(admin, "POST", "/erp/api/users", {"name": "Miembro", "username": "member@ui.test", "password": "member123", "role": "member"})
    req(admin, "POST", "/erp/api/modules/gastos/expenses", {"date": "2026-12-02", "description": "Almuerzo", "vendor": "Restaurante", "amount": 2450.5})
    req(admin, "POST", "/erp/api/modules/nomina/employees", {"nombre": "Empleado Demo", "salario": 42000, "banco": "BHD", "cuenta": "111"})
    s, rep = req(admin, "POST", "/erp/api/modules/impuestos/606/reports", {"name": "Compras", "period": "202612"})
    rid = (rep.get("report") or rep).get("id") if isinstance(rep, dict) else None
    if rid:
        req(admin, "POST", "/erp/api/modules/impuestos/606/reports/%s/records" % rid,
            {"rnc_emisor": "131246796", "encf": "E310000000101", "fecha": "2026-12-02", "monto_total": 11800, "itbis": 1800})
    return admin, member


def main():
    try:
        from playwright.sync_api import sync_playwright
    except Exception:
        print("SKIP ui_kit_browser: Playwright no instalado (no es requisito de CI).")
        return 0
    tmp = tempfile.mkdtemp(prefix="erp-uitest-")
    work = os.path.join(tmp, "erp")
    shutil.copytree(ROOT, work, ignore=shutil.ignore_patterns(".git", "erp.db*", "uploads", "tenants", "__pycache__", "*.pyc", "backups"))
    env = dict(os.environ, PORT=str(PORT))
    proc = subprocess.Popen([sys.executable, "server.py"], cwd=work, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        for _ in range(80):
            try:
                if req({}, "GET", "/erp/api/health")[0] == 200:
                    break
            except Exception:
                pass
            time.sleep(0.15)
        else:
            check("arranque del servidor", False, "sin /api/health")
            return 1
        admin, member = seed()
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 1000}, service_workers="block")
            ctx.request.post(B + "/api/login", data={"username": "admin@ui.test", "password": "admin12345"}, headers={"X-ERP-Request": "1"})
            page = ctx.new_page()
            errors = []
            page.on("console", lambda m: errors.append(m.text[:200]) if m.type == "error" else None)
            page.on("pageerror", lambda e: errors.append(str(e)[:200]))
            page.goto(B + "/ui-kit", wait_until="networkidle"); page.wait_for_timeout(700)
            check("laboratorio monta sin errores CSP/JS", page.locator("#labTitle").inner_text() == "Button Playground" and not errors, errors)
            comps = page.evaluate("LAB.list.map(d=>d.id)")
            check("catálogo con 40 componentes", len(comps) == 40, len(comps))
            failed_mounts = []
            for cid in comps:
                page.goto(B + "/ui-kit#c=" + cid, wait_until="domcontentloaded"); page.wait_for_timeout(500)
                fr = [x for x in page.frames if x != page.main_frame][0]
                if fr.locator(".demo-mount, .demo-compare-grid").count() == 0 or fr.locator("[data-lab-error]").count() > 0:
                    failed_mounts.append(cid)
            check("los 40 componentes montan en el frame aislado", not failed_mounts, failed_mounts)

            def open_comp(cid, wait=650):
                page.goto(B + "/ui-kit#c=" + cid, wait_until="domcontentloaded")
                page.wait_for_function("(id)=>location.hash==='#c='+id", arg=cid)
                page.wait_for_timeout(wait)
                page.evaluate("document.getElementById('labFrame').scrollIntoView({block:'center'})")
                return page.frame_locator("#labFrame")

            f = open_comp("button")
            page.select_option('[data-config="variant"]', "danger"); page.fill('[data-config="label"]', "Eliminar"); page.wait_for_timeout(550)
            check("button playground: variante y texto en vivo", "btn-danger" in f.locator("[data-main-btn]").get_attribute("class") and "Eliminar" in f.locator("[data-main-btn]").inner_text(), f.locator("[data-main-btn]").inner_text())
            f.locator("[data-main-btn]").click(); page.wait_for_timeout(100)
            check("button: acción real", "Eliminar" in f.locator(".demo-output").inner_text(), f.locator(".demo-output").inner_text())
            page.check('[data-config="loading"]'); page.wait_for_timeout(450)
            check("button: loading real", f.locator("[data-main-btn]").is_disabled() and f.locator(".btn-spin").count() == 1, "sin spinner")

            f = open_comp("picker")
            f.locator(".cp-hex").fill("#15803d"); f.locator(".cp-hex").press("Tab"); page.wait_for_timeout(120)
            check("color picker: HEX/RGB/HSL", "rgb(21, 128, 61)" in f.locator("[data-color-out]").inner_text(), f.locator("[data-color-out]").inner_text())
            f.locator(".cp-alpha-range").fill("50"); page.wait_for_timeout(100)
            check("color picker: alpha", len(f.locator(".cp-hex").input_value()) == 9, f.locator(".cp-hex").input_value())
            f.locator("[data-cp-reset]").click(); page.wait_for_timeout(100)
            check("color picker: restablecer", f.locator(".cp-hex").input_value() == "#0f766e", f.locator(".cp-hex").input_value())

            f = open_comp("single")
            f.locator(".ds-slider input[type=range]").fill("75"); page.wait_for_timeout(100)
            check("slider: valor y número sincronizados", f.locator(".slider-number").input_value() == "75" and "75" in f.locator(".demo-output").inner_text(), f.locator(".slider-number").input_value())
            f = open_comp("range")
            rs = f.locator(".ds-slider input[type=range]"); rs.nth(0).fill("9000"); page.wait_for_timeout(100)
            check("doble rango: no se cruza", int(rs.nth(0).input_value()) <= int(rs.nth(1).input_value()), (rs.nth(0).input_value(), rs.nth(1).input_value()))

            f = open_comp("modal")
            f.locator("[data-open]").click(); page.wait_for_timeout(200)
            check("modal: foco atrapado", page.frames[1].evaluate("!!document.activeElement.closest('.dialog')"), page.frames[1].evaluate("document.activeElement.tagName"))
            page.keyboard.press("Escape"); page.wait_for_timeout(150)
            check("modal: Escape y retorno de foco", f.locator(".dialog").count() == 0 and page.frames[1].evaluate("document.activeElement.hasAttribute('data-open')"), "foco no vuelve")
            page.select_option('[data-config="type"]', "form"); page.wait_for_timeout(450)
            f.locator("[data-open]").click(); page.wait_for_timeout(200)
            f.locator('[name="concept"]').fill(""); f.locator('[data-modal-action="1"]').click(); page.wait_for_timeout(100)
            check("modal formulario: valida", f.locator("[data-error]").is_visible(), "sin error")
            f.locator('[name="concept"]').fill("Compra demo"); f.locator('[data-modal-action="1"]').click(); page.wait_for_timeout(150)
            check("modal formulario: guarda y cierra", f.locator(".dialog").count() == 0 and "Compra demo" in f.locator(".demo-output").inner_text(), f.locator(".demo-output").inner_text())

            f = open_comp("sheets")
            f.locator("[data-sheet]").click(); page.wait_for_timeout(300)
            check("sheet: abre", f.locator("#demo-lab-sheet:not(.hidden)").count() == 1, "oculto")
            drag_vertical(page, f.locator("#demo-lab-sheet .sheet-grip"), -150)
            check("bottom sheet: arrastrar arriba amplía", page.frames[1].evaluate("document.querySelector('#demo-lab-sheet .sheet').classList.contains('expanded')"), "no expandió")
            drag_vertical(page, f.locator("#demo-lab-sheet .sheet-grip"), 180)
            check("bottom sheet: arrastrar abajo cierra", f.locator("#demo-lab-sheet.hidden").count() == 1, "no cerró")
            f.locator("[data-sheet]").click(); page.wait_for_timeout(300)
            page.keyboard.press("Escape"); page.wait_for_timeout(150)
            f.locator("[data-left]").click(); page.wait_for_timeout(150)
            check("drawer no modal: no bloquea scroll", not page.frames[1].evaluate("document.body.classList.contains('erp-modal-open')"), "modal-open")
            page.keyboard.press("Escape"); page.wait_for_timeout(100)
            f.locator("[data-right]").click(); page.wait_for_timeout(150)
            check("drawer modal: bloquea y atrapa", page.frames[1].evaluate("document.body.classList.contains('erp-modal-open')"), "sin modal")
            page.keyboard.press("Escape"); page.wait_for_timeout(120)

            f = open_comp("data")
            check("tabla: filtro, orden y paginación", f.locator("tbody tr").count() == 6 and "de 28" in f.locator(".pager-info").inner_text(), f.locator(".pager-info").inner_text())
            f.locator("[data-table-select]").first.check(); page.wait_for_timeout(100)
            f.locator("[data-table-bulk]").click(); page.wait_for_timeout(80)
            check("tabla: selección + acción masiva", "1 filas marcadas" in f.locator(".demo-output").inner_text(), f.locator(".demo-output").inner_text())
            page.select_option('[data-config="density"]', "dense"); page.wait_for_timeout(400)
            check("tabla: densidad", "dense" in f.locator(".tbl").get_attribute("class"), f.locator(".tbl").get_attribute("class"))

            f = open_comp("gastos")
            f.locator("[data-g-select]").click(); f.locator("[data-g-check]").first.check(); page.wait_for_timeout(100)
            f.locator("[data-g-report]").click(); page.wait_for_timeout(150)
            f.locator("[data-modal-action='1']").click(); page.wait_for_timeout(180)
            check("patrón Gastos: reporte local cambia estado", f.locator(".expense-item").count() == 2, f.locator(".expense-item").count())
            f = open_comp("impuestos")
            before = f.locator("[data-606-itbis]").inner_text()
            f.locator("[data-exempt]").nth(1).check(); page.wait_for_timeout(120)
            check("patrón 606: exento recalcula", before != f.locator("[data-606-itbis]").inner_text(), before)
            f = open_comp("contactos")
            f.locator("[data-c-new]").click(); page.wait_for_timeout(150)
            f.locator('[name="name"]').fill("Proveedor Nuevo SRL"); f.locator("[data-modal-action='1']").click(); page.wait_for_timeout(180)
            check("patrón Contactos: alta local", "9" in f.locator("[data-c-info]").inner_text(), f.locator("[data-c-info]").inner_text())

            page.goto(B + "/ui-kit#c=button", wait_until="networkidle"); page.wait_for_timeout(650)
            page.select_option("#labViewport", "390"); page.wait_for_timeout(500)
            check("viewport real 390 en iframe", abs(page.eval_on_selector("#labFrame", "e=>e.getBoundingClientRect().width") - 390) < 3, page.eval_on_selector("#labFrame", "e=>e.getBoundingClientRect().width"))
            page.click("#labCompare"); page.fill('[data-config="label"]', "Comparar"); page.wait_for_timeout(500)
            check("comparar variantes", page.locator("#labCompare").get_attribute("aria-pressed") == "true" and page.frames[1].evaluate("document.querySelectorAll('.demo-compare-item').length") > 1, "sin comparación")
            page.click("#labCompare"); page.click("#labCode"); page.wait_for_timeout(100)
            check("código de uso visible y real", "ERP" in page.locator("#labCodeText").inner_text() and page.locator("#labCodePanel").is_visible(), "vacío")
            page.click("#labCode"); page.click("#labReset"); page.wait_for_timeout(400)
            check("restablecer demostración", page.input_value('[data-config="label"]') == "Guardar cambios", page.input_value('[data-config="label"]'))
            page.click("#labFavorite"); page.wait_for_timeout(80)
            check("favoritos", page.locator("#labFavCount").inner_text() != "0", page.locator("#labFavCount").inner_text())
            page.click("#labExpand"); page.wait_for_timeout(150)
            check("vista previa ampliada", page.locator("#labPreviewWrap.is-expanded").count() == 1, "no expandida")
            page.keyboard.press("Escape"); page.wait_for_timeout(150)
            page.set_viewport_size({"width": 320, "height": 800}); page.wait_for_timeout(200)
            check("laboratorio responsive 320 sin overflow", page.evaluate("document.documentElement.scrollWidth - window.innerWidth") == 0, page.evaluate("document.documentElement.scrollWidth - window.innerWidth"))
            page.set_viewport_size({"width": 1440, "height": 1000}); page.wait_for_timeout(150)
            page.click("#labSearch"); page.fill("#labSearch", "modal"); page.wait_for_timeout(100)
            hits = page.locator(".lab-nav-item").count()
            check("buscador de componentes", 1 <= hits < 40 and "Modal Playground" in page.locator("#labNav").inner_text(), hits)

            # Integración Cuenta -> UI Kit y regresiones del shell/overlays
            p2 = ctx.new_page()
            p2.on("console", lambda m: errors.append(m.text[:200]) if m.type == "error" else None)
            p2.goto(B + "/?view=cuenta", wait_until="networkidle"); p2.wait_for_timeout(500)
            check("Cuenta: tarjeta UI Kit visible para admin", p2.locator("#uiKitCard").is_visible(), "oculta")
            p2.click("#uiKitCard a"); p2.wait_for_timeout(1500)
            check("Cuenta -> UI Kit por SPA monta laboratorio", p2.url.endswith("/erp/ui-kit") and p2.locator("#labTitle").inner_text() == "Button Playground", (p2.url, p2.locator("#labTitle").inner_text()))
            check("SPA conserva tokens del ERP", p2.evaluate("getComputedStyle(document.documentElement).getPropertyValue('--brand').trim()") == "#0f766e", p2.evaluate("getComputedStyle(document.documentElement).getPropertyValue('--brand').trim()"))
            p2.goto(B + "/modules/gastos/", wait_until="networkidle"); p2.wait_for_timeout(600)
            p2.click("#btnNewExpense"); p2.wait_for_timeout(200)
            p2.keyboard.press("Shift+Tab")
            check("regresión: sheet atrapa foco en Gastos", p2.evaluate("!!document.activeElement.closest('#expenseSheet')"), "foco escapa")
            p2.keyboard.press("Escape"); p2.wait_for_timeout(150)
            check("regresión: sheet devuelve foco al botón", p2.evaluate("document.activeElement.id") == "btnNewExpense", p2.evaluate("document.activeElement.id"))
            check("sin errores de consola en todo el recorrido", not errors, errors[:3])

            cm = browser.new_context(viewport={"width": 390, "height": 844}, service_workers="block")
            cm.request.post(B + "/api/login", data={"username": "member@ui.test", "password": "member123"}, headers={"X-ERP-Request": "1"})
            pm = cm.new_page(); pm.goto(B + "/?view=cuenta", wait_until="networkidle"); pm.wait_for_timeout(500)
            check("Cuenta: tarjeta oculta a miembro", pm.locator("#uiKitCard").is_hidden(), "visible")
            check("miembro: /erp/ui-kit responde 403 en navegador", pm.goto(B + "/ui-kit").status == 403, pm.url)
            cm.close()
            # Motor WebKit (Safari/iOS): el iframe puede cargar antes que lab.js;
            # comprobar el handshake de montaje y una interacción real.
            try:
                wb = p.webkit.launch()
            except Exception as e:
                wb = None
                print("SKIP webkit (no disponible): " + str(e)[:100])
            if wb:
                wc = wb.new_context(viewport={"width": 390, "height": 844}, service_workers="block",
                    user_agent="Mozilla/5.0 (iPhone; CPU iPhone OS 16_6 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/16.6 Mobile/15E148 Safari/604.1")
                wc.request.post(B + "/api/login", data={"username": "admin@ui.test", "password": "admin12345"}, headers={"X-ERP-Request": "1"})
                wp = wc.new_page(); werrs = []
                wp.on("console", lambda m: werrs.append(m.text[:200]) if m.type == "error" else None)
                wp.on("pageerror", lambda e: werrs.append(str(e)[:200]))
                wp.goto(B + "/ui-kit", wait_until="networkidle"); wp.wait_for_timeout(900)
                wf = wp.frame_locator("#labFrame")
                check("WebKit/Safari móvil: shell, 40 componentes y frame montado",
                      wp.locator("#labTitle").inner_text() == "Button Playground" and wp.locator(".lab-nav-item").count() == 40
                      and wf.locator("[data-main-btn]").count() == 1, (wp.locator("#labTitle").inner_text(), wp.locator(".lab-nav-item").count()))
                wf.locator("[data-main-btn]").click(); wp.wait_for_timeout(120)
                check("WebKit/Safari: interacción real dentro del frame", "Acción ejecutada" in wf.locator(".demo-output").inner_text(), wf.locator(".demo-output").inner_text())
                check("WebKit/Safari: wrap con padding móvil y sin overflow",
                      wp.eval_on_selector(".lab-shell", "e=>getComputedStyle(e).paddingLeft") == "14px"
                      and wp.evaluate("document.documentElement.scrollWidth - window.innerWidth") == 0, wp.eval_on_selector(".lab-shell", "e=>getComputedStyle(e).padding"))
                wp.goto(B + "/ui-kit#c=sheets", wait_until="domcontentloaded"); wp.wait_for_timeout(900)
                wfs = wp.frame_locator("#labFrame")
                wfs.locator("[data-sheet]").click(); wp.wait_for_timeout(350)
                drag_vertical(wp, wfs.locator("#demo-lab-sheet .sheet-grip"), -150)
                check("WebKit/Safari: sheet arrastra arriba y amplía", wp.frames[1].evaluate("document.querySelector('#demo-lab-sheet .sheet').classList.contains('expanded')"), "no expandió")
                drag_vertical(wp, wfs.locator("#demo-lab-sheet .sheet-grip"), 180)
                check("WebKit/Safari: sheet arrastra abajo y cierra", wfs.locator("#demo-lab-sheet.hidden").count() == 1, "no cerró")
                check("WebKit/Safari: sin errores de consola", not werrs, werrs[:2])
                wc.close(); wb.close()
            browser.close()
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
    print("FALLOS:", fails if fails else "ninguno")
    return 1 if fails else 0


if __name__ == "__main__":
    raise SystemExit(main())
