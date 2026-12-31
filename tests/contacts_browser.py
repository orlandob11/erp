#!/usr/bin/env python3
"""Pruebas de navegador del modulo Contactos (Playwright/Chromium).

Sobre una copia aislada del ERP (datos ficticios, nunca bases reales):
carga sin errores de consola, pestanas Todos/Clientes/Proveedores, busqueda
y estado vacio, paginacion real, alta en sheet con validacion, detalle,
edicion en ERP.modal, menu contextual y acciones (admin y miembro),
direcciones/personas/perfil fiscal, loading/error/reintento, responsive
320/390/768/1280 sin desbordamiento horizontal, teclado/foco/Escape.

Uso:  python3 tests/contacts_browser.py
Si Playwright/Chromium no estan instalados, se omite (codigo 0), igual que
tests/ui_kit_browser.py.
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
PORT = 18179
B = "http://127.0.0.1:%d/erp" % PORT
fails = []


def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else " :: " + str(extra)[:260]))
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
        return e.code, e.read().decode("utf-8", "replace")[:300]


def seed():
    admin = {}
    s, j = req(admin, "POST", "/erp/api/setup", {
        "name": "Admin Contactos", "username": "admin@ct.test", "password": "admin12345", "company": "Contactos Test SRL"})
    assert s == 201, (s, j)
    s, j = req(admin, "POST", "/erp/api/users", {
        "name": "Miembro Contactos", "username": "member@ct.test", "password": "member123", "role": "member"})
    assert s == 201, (s, j)
    s, prov = req(admin, "POST", "/erp/api/contacts", {
        "name": "Proveedor Demo SRL", "type": "company", "doc_type": "rnc", "doc_number": "101000007",
        "roles": ["proveedor"], "email": "proveedor@demo.do", "phone": "809-555-0001"})
    assert s == 201, (s, prov)
    s, cli = req(admin, "POST", "/erp/api/contacts", {
        "name": "Cliente Demo SA", "type": "company", "roles": ["cliente"]})
    assert s == 201, (s, cli)
    s, per = req(admin, "POST", "/erp/api/contacts", {
        "name": "Persona Demo", "type": "person", "doc_type": "cedula", "doc_number": "00112345673",
        "roles": ["cliente", "proveedor"]})
    assert s == 201, (s, per)
    for i in range(1, 56):
        s, _ = req(admin, "POST", "/erp/api/contacts", {"name": "Contacto Paginado %03d" % i, "roles": ["otro"]})
        assert s == 201, s
    return admin, (prov.get("contact") or {}).get("id"), (cli.get("contact") or {}).get("id")


def main():
    try:
        from playwright.sync_api import sync_playwright
    except Exception:
        print("SKIP contacts_browser: Playwright no instalado.")
        return 0
    tmp = tempfile.mkdtemp(prefix="erp-ct-e2e-")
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
        s, _ = req({}, "GET", "/erp/api/health")
        admin, prov_id, cli_id = seed()
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1280, "height": 900}, service_workers="block")
            ctx.request.post(B + "/api/login", data={"username": "admin@ct.test", "password": "admin12345"},
                             headers={"X-ERP-Request": "1"})
            page = ctx.new_page()
            errors, pageerrors = [], []
            page.on("console", lambda m: errors.append(m.text[:200]) if m.type == "error" else None)
            page.on("pageerror", lambda e: pageerrors.append(str(e)[:200]))

            def goto_contacts():
                page.goto(B + "/modules/contactos/", wait_until="networkidle")
                page.wait_for_timeout(450)

            goto_contacts()
            check("modulo carga y lista contactos sin errores JS",
                  page.locator("#view-contactos").is_visible() and page.locator("#contactList .item").count() > 0
                  and not pageerrors, (errors[:2], pageerrors[:2]))
            check("pestanas Todos/Clientes/Proveedores visibles",
                  page.locator('.seg [data-tab-seg="todos"]').is_visible()
                  and page.locator('.seg [data-tab-seg="clientes"]').is_visible()
                  and page.locator('.seg [data-tab-seg="proveedores"]').is_visible())
            check("paginacion real en Todos (55+ registros)",
                  "Página 1 de 2" in page.locator('[data-tab-panel="todos"] .pager-info').inner_text(),
                  page.locator('[data-tab-panel="todos"] .pager-info').inner_text())

            # --- filtros por rol ---
            page.click('.seg [data-tab-seg="clientes"]')
            page.wait_for_timeout(450)
            cli_titles = page.locator("#contactListClientes .item-title").all_inner_texts()
            check("tab Clientes filtra y muestra solo clientes",
                  any("Cliente Demo SA" in t for t in cli_titles) and not any("Proveedor Demo SRL" in t for t in cli_titles),
                  cli_titles[:5])
            page.click('.seg [data-tab-seg="proveedores"]')
            page.wait_for_timeout(450)
            prov_titles = page.locator("#contactListProveedores .item-title").all_inner_texts()
            check("tab Proveedores filtra y muestra solo proveedores",
                  any("Proveedor Demo SRL" in t for t in prov_titles) and not any("Cliente Demo SA" in t for t in prov_titles),
                  prov_titles[:5])
            page.click('.seg [data-tab-seg="todos"]')
            page.wait_for_timeout(450)

            # --- busqueda y vacio ---
            page.fill("#ctSearch", "Proveedor Demo")
            page.wait_for_timeout(450)
            titles = page.locator("#contactList .item-title").all_inner_texts()
            check("busqueda filtra resultados",
                  len(titles) == 1 and "Proveedor Demo SRL" in titles[0], titles)
            page.fill("#ctSearch", "zzzz-sin-resultados")
            page.wait_for_timeout(450)
            empty = page.locator("#contactList .empty")
            check("busqueda sin resultados muestra estado vacio",
                  empty.count() == 1 and empty.is_visible() and "Sin resultados" in empty.inner_text(), empty.inner_text() if empty.count() else "sin empty")
            page.fill("#ctSearch", "")
            page.wait_for_timeout(500)
            check("limpiar busqueda restaura la lista", page.locator("#contactList .item").count() == 50)

            # --- paginacion cambio de pagina ---
            first_page = page.locator("#contactList .item-title").first.inner_text()
            page.click('[data-tab-panel="todos"] [data-page="next"]')
            page.wait_for_timeout(450)
            info = page.locator('[data-tab-panel="todos"] .pager-info').inner_text()
            second_page_first = page.locator("#contactList .item-title").first.inner_text()
            check("cambio a pagina 2 con registros distintos",
                  "Página 2 de 2" in info and second_page_first != first_page and page.locator("#contactList .item").count() > 0,
                  (info, first_page, second_page_first))
            page.click('[data-tab-panel="todos"] [data-page="prev"]')
            page.wait_for_timeout(450)
            check("volver a pagina 1", "Página 1 de 2" in page.locator('[data-tab-panel="todos"] .pager-info').inner_text())

            # --- alta de contacto (sheet) + error de validacion ---
            page.click("#btnNewContact")
            page.wait_for_timeout(200)
            check("alta abre sheet modal con foco inicial",
                  page.locator("#contactSheet").is_visible()
                  and page.evaluate("document.activeElement && document.activeElement.id") == "ctName",
                  page.evaluate("document.activeElement && document.activeElement.id"))
            page.fill("#ctName", "Error RNC SRL")
            page.select_option("#ctType", "company")
            page.select_option("#ctDocType", "rnc")
            page.fill("#ctDoc", "101000008")
            page.click("#contactCreateForm button[type=submit]")
            page.wait_for_timeout(450)
            check("alta con RNC invalido muestra error y no cierra",
                  page.locator("#contactSheet").is_visible() and page.locator("#ctSheetErr").is_visible(),
                  page.locator("#ctSheetErr").inner_text() if page.locator("#ctSheetErr").count() else "")
            page.fill("#ctDoc", "102345678")
            page.fill("#ctName", "AAA Nuevo SRL")
            page.select_option("#ctRole", "proveedor")
            page.fill("#ctRegime", "Crédito fiscal")
            page.fill("#ctEmail", "nuevo@demo.do")
            page.fill("#ctPhone", "809-555-0100")
            page.click("#contactCreateForm button[type=submit]")
            page.wait_for_timeout(650)
            check("alta valida cierra sheet y crea contacto",
                  not page.locator("#contactSheet").is_visible()
                  and "AAA Nuevo SRL" in page.locator("#contactList .item-title").first.inner_text(),
                  page.locator("#contactList .item-title").all_inner_texts()[:3])

            # --- detalle ---
            row = page.locator("#contactList .item", has_text="AAA Nuevo SRL").first
            row.locator("[data-ct-detail]").click()
            page.wait_for_timeout(500)
            check("detalle abre sheet con titulo y secciones",
                  page.locator("#contactDetailSheet").is_visible()
                  and page.locator("#contactDetailTitle").inner_text() == "AAA Nuevo SRL"
                  and page.locator("#ctDetailBody h5").count() == 3
                  and "proveedor" in page.locator("#ctDetailBody .ct-roles-line").inner_text(),
                  page.locator("#contactDetailTitle").inner_text())

            # --- direcciones, personas y perfil fiscal ---
            page.select_option('#ctDetailBody [id^="cta-kind-"]', "fiscal")
            page.fill('#ctDetailBody [id^="cta-line1-"]', "Calle Prueba 123")
            page.check('#ctDetailBody [id^="cta-def-"]')
            page.click('#ctDetailBody [data-cta-addaddr]')
            page.wait_for_timeout(650)
            lines = page.locator("#ctDetailBody .ct-line").all_inner_texts()
            check("direccion agregada con predeterminada por tipo",
                  any("Calle Prueba 123" in t and "predeterminada" in t for t in lines), lines[:4])
            page.fill('#ctDetailBody [id^="ctp-name-"]', "Persona Demo Dos")
            page.fill('#ctDetailBody [id^="ctp-title-"]', "Gerente")
            page.check('#ctDetailBody [id^="ctp-primary-"]')
            page.click('#ctDetailBody [data-ctp-add]')
            page.wait_for_timeout(650)
            lines = page.locator("#ctDetailBody .ct-line").all_inner_texts()
            check("persona agregada como principal",
                  any("Persona Demo Dos" in t and "principal" in t for t in lines), lines[:5])
            page.fill('#ctDetailBody [id^="cttp-rnc-"]', "102345678")
            page.fill('#ctDetailBody [id^="cttp-regime-"]', "Crédito fiscal")
            page.check('#ctDetailBody [id^="cttp-wa-"]')
            page.click('#ctDetailBody [data-cttp-save]')
            page.wait_for_timeout(700)
            check("perfil fiscal de tercero persiste tras recargar detalle",
                  page.input_value('#ctDetailBody [id^="cttp-regime-"]') == "Crédito fiscal"
                  and page.locator('#ctDetailBody [id^="cttp-wa-"]').is_checked(),
                  page.input_value('#ctDetailBody [id^="cttp-regime-"]'))

            # --- edicion mediante ERP.modal ---
            page.click('#ctDetailBody [data-cta-edit]')
            page.wait_for_timeout(250)
            dlg = page.locator('.dialog[role="dialog"][aria-modal="true"]', has=page.locator("#ctEditForm"))
            check("editar abre ERP.modal con formulario y foco",
                  dlg.count() == 1 and dlg.is_visible() and page.locator("#ctEditForm").is_visible(), dlg.count())
            page.click("[data-ct-edit-cancel]")
            page.wait_for_timeout(200)
            check("cancelar cierra el modal de edicion sin cambios",
                  page.locator("#ctEditForm").count() == 0, page.locator("#ctEditForm").count())
            page.click('#ctDetailBody [data-cta-edit]')
            page.wait_for_timeout(250)
            page.fill('#ctEditForm input[name="name"]', "AAA Nuevo Editado")
            page.click("[data-ct-edit-save]")
            page.wait_for_timeout(750)
            check("guardar modal actualiza contacto y detalle",
                  page.locator("#ctEditForm").count() == 0
                  and page.locator("#contactDetailTitle").inner_text() == "AAA Nuevo Editado"
                  and "AAA Nuevo Editado" in page.locator("#contactList .item-title").first.inner_text(),
                  page.locator("#contactDetailTitle").inner_text())

            # --- cerrar detalle con Escape y devolver foco ---
            page.keyboard.press("Escape")
            page.wait_for_timeout(250)
            check("Escape cierra el detalle", not page.locator("#contactDetailSheet").is_visible())

            # --- menu contextual y acciones ---
            mrow = page.locator("#contactList .item", has_text="AAA Nuevo Editado").first
            mrow.locator("[data-ct-menu]").click()
            page.wait_for_timeout(200)
            pop = page.locator(".popover[role=menu]")
            items = pop.locator(".menu-item").all_inner_texts() if pop.count() else []
            check("menu contextual abre con acciones de admin y foco",
                  pop.count() == 1 and pop.is_visible()
                  and all(any(x in i for i in items) for x in ("Editar", "Agregar rol", "Ver detalle", "Desactivar"))
                  and page.evaluate("document.activeElement && document.activeElement.classList.contains('menu-item')"),
                  items)
            page.keyboard.press("Escape")
            page.wait_for_timeout(150)
            check("Escape cierra el menu contextual", page.locator(".popover").count() == 0)
            # editar desde el menu
            mrow.locator("[data-ct-menu]").click()
            page.wait_for_timeout(150)
            page.locator(".popover .menu-item", has_text="Editar").click()
            page.wait_for_timeout(250)
            check("Editar desde menu abre modal", page.locator("#ctEditForm").count() == 1)
            page.keyboard.press("Escape")
            page.wait_for_timeout(200)
            # desactivar y reactivar desde el menu (admin)
            mrow.locator("[data-ct-menu]").click()
            page.wait_for_timeout(150)
            page.locator(".popover .menu-item", has_text="Desactivar").click()
            page.wait_for_timeout(250)
            check("desactivar pide confirmacion", page.locator('.dialog [data-dlg="ok"]').count() == 1)
            page.click('.dialog [data-dlg="ok"]')
            page.wait_for_timeout(700)
            # Al desactivarse pasa a la pagina 2 (activos primero): se busca.
            page.fill("#ctSearch", "AAA Nuevo Editado")
            page.wait_for_timeout(500)
            row_now = page.locator("#contactList .item", has_text="AAA Nuevo Editado").first
            check("contacto queda inactivo tras confirmar",
                  "inactivo" in row_now.locator(".item-title").inner_text(), row_now.locator(".item-title").inner_text())
            row_now.locator("[data-ct-menu]").click()
            page.wait_for_timeout(150)
            page.locator(".popover .menu-item", has_text="Activar").click()
            page.wait_for_timeout(700)
            row_now = page.locator("#contactList .item", has_text="AAA Nuevo Editado").first
            check("reactivar desde menu quita marca inactivo",
                  "inactivo" not in row_now.locator(".item-title").inner_text(), row_now.locator(".item-title").inner_text())
            page.fill("#ctSearch", "")
            page.wait_for_timeout(500)

            # --- loading, error y reintento ---
            p3 = ctx.new_page()
            p3.add_init_script("""(() => {
              const orig = window.fetch.bind(window);
              window.fetch = function (u, o) {
                if (String(u).includes('/api/contacts')) return new Promise((res) => setTimeout(() => res(orig(u, o)), 900));
                return orig(u, o);
              };
            })();""")
            p3.goto(B + "/modules/contactos/", wait_until="domcontentloaded")
            p3.wait_for_timeout(350)
            skel = p3.locator("#contactList .skel-card").count()
            check("carga inicial muestra skeletons", skel >= 1, skel)
            p3.wait_for_selector("#contactList .item", timeout=5000)
            check("carga lenta termina con datos", p3.locator("#contactList .item").count() > 0)
            p3.close()
            page.click('.seg [data-tab-seg="todos"]')
            page.wait_for_timeout(450)
            errors.clear()
            page.route("**/api/contacts?*", lambda route: route.abort())
            page.fill("#ctSearch", "Proveedor")
            page.wait_for_timeout(450)
            banner = page.locator("#ctBanner")
            check("fallo de carga muestra banner de error con Reintentar",
                  banner.is_visible() and "Reintentar" in banner.inner_text(), banner.inner_text() if banner.count() else "")
            page.unroute("**/api/contacts?*")
            page.click("#ctRetry")
            page.wait_for_timeout(600)
            check("reintentar recupera la lista y oculta banner",
                  (not banner.is_visible()) and page.locator("#contactList .item").count() == 1,
                  (banner.is_visible(), page.locator("#contactList .item").count()))
            errors.clear()  # el console.error fue el fallo de red simulado a proposito
            page.fill("#ctSearch", "")
            page.wait_for_timeout(450)

            # --- responsive 320/390/768/1280 sin overflow ---
            for w in (320, 390, 768, 1280):
                page.set_viewport_size({"width": w, "height": 860})
                goto_contacts()
                over = page.evaluate("document.documentElement.scrollWidth - window.innerWidth")
                wrap_ok = page.evaluate("(() => { const r = document.querySelector('.wrap').getBoundingClientRect(); return r.width <= window.innerWidth + 1 && r.left >= -1; })()")
                if w >= 900:
                    nav_ok = page.locator('.seg [data-tab-seg="todos"]').is_visible()
                else:
                    nav_ok = page.locator("#moduleTabbar").is_visible() and page.locator("#moduleTabbar .tab-item, #moduleTabbar button").count() >= 3
                controls = page.locator("#ctSearch").is_visible() and page.locator("#btnNewContact").is_visible() and nav_ok
                check("responsive %dpx sin desbordamiento horizontal" % w,
                      over <= 0 and wrap_ok and controls, (over, wrap_ok, controls))
            page.set_viewport_size({"width": 1280, "height": 900})
            goto_contacts()

            # --- teclado, foco, cierre de overlays ---
            page.focus("#btnNewContact")
            page.keyboard.press("Enter")
            page.wait_for_timeout(200)
            check("teclado abre sheet de alta y enfoca el primer campo",
                  page.locator("#contactSheet").is_visible()
                  and page.evaluate("document.activeElement && document.activeElement.id") == "ctName",
                  page.evaluate("document.activeElement && document.activeElement.id"))
            page.keyboard.press("Escape")
            page.wait_for_timeout(200)
            check("Escape cierra sheet de alta y devuelve foco al boton",
                  not page.locator("#contactSheet").is_visible()
                  and page.evaluate("document.activeElement && document.activeElement.id") == "btnNewContact",
                  page.evaluate("document.activeElement && document.activeElement.id"))
            page.fill("#ctSearch", "Proveedor Demo SRL")
            page.wait_for_timeout(500)
            drow = page.locator("#contactList .item", has_text="Proveedor Demo SRL").first
            drow.locator("[data-ct-detail]").click()
            page.wait_for_timeout(400)
            page.keyboard.press("Escape")
            page.wait_for_timeout(200)
            check("Escape cierra el detalle y devuelve foco al disparador",
                  not page.locator("#contactDetailSheet").is_visible()
                  and page.evaluate("document.activeElement && document.activeElement.hasAttribute('data-ct-detail')"),
                  page.evaluate("document.activeElement && document.activeElement.outerHTML.slice(0,120)"))
            mrow2 = page.locator("#contactList .item", has_text="Proveedor Demo SRL").first
            btn = mrow2.locator("[data-ct-menu]")
            btn.focus()
            page.keyboard.press("Enter")
            page.wait_for_timeout(200)
            check("teclado abre menu contextual con foco en un item",
                  page.locator(".popover[role=menu]").count() == 1
                  and page.evaluate("document.activeElement && document.activeElement.classList.contains('menu-item')"))
            page.keyboard.press("Escape")
            page.wait_for_timeout(150)
            check("sin errores JS durante los flujos normales", not pageerrors, pageerrors[:3])

            # --- miembro: sin controles de admin ---
            ctx2 = browser.new_context(viewport={"width": 1280, "height": 900}, service_workers="block")
            r2 = ctx2.request.post(B + "/api/login", data={"username": "member@ct.test", "password": "member123"},
                                   headers={"X-ERP-Request": "1"})
            check("login de miembro en contexto separado", r2.ok, r2.status)
            page2 = ctx2.new_page()
            perr = []
            page2.on("pageerror", lambda e: perr.append(str(e)[:200]))
            page2.goto(B + "/modules/contactos/", wait_until="networkidle")
            page2.wait_for_timeout(450)
            page2.fill("#ctSearch", "Proveedor Demo SRL")
            page2.wait_for_timeout(500)
            mrow = page2.locator("#contactList .item", has_text="Proveedor Demo SRL").first
            mrow.locator("[data-ct-menu]").click()
            page2.wait_for_timeout(200)
            mitems = page2.locator(".popover[role=menu] .menu-item").all_inner_texts()
            check("miembro: menu sin acciones de administrador",
                  len(mitems) == 3 and not any("Desactivar" in i or "Activar" in i for i in mitems), mitems)
            page2.keyboard.press("Escape")
            page2.wait_for_timeout(150)
            mrow.locator("[data-ct-detail]").click()
            page2.wait_for_timeout(450)
            check("miembro: detalle sin boton Activar/Desactivar",
                  page2.locator("#contactDetailSheet").is_visible()
                  and page2.locator("#ctDetailBody [data-cta-active]").count() == 0
                  and page2.locator("#ctDetailBody [data-cta-edit]").count() == 1,
                  page2.locator("#ctDetailBody .ct-actions").inner_text() if page2.locator("#ctDetailBody .ct-actions").count() else "")
            resp = ctx2.request.patch(B + "/api/contacts/" + prov_id, data={"active": False},
                                      headers={"X-ERP-Request": "1"})
            check("miembro: backend rechaza cambiar active (403)", resp.status == 403, resp.status)
            ctx2.close()

            check("sin errores de consola ni pageerrors al final del recorrido", not errors and not pageerrors and not perr,
                  (errors[:3], pageerrors[:3], perr[:2]))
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
