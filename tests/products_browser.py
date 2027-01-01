#!/usr/bin/env python3
"""Pruebas de navegador del modulo Productos (Playwright/Chromium).

Sobre una copia aislada del ERP (datos ficticios):
acceso al modulo sin errores JS, listado/busqueda/filtros, alta/edicion de
productos (bottom sheet), FAB movil, variantes con atributos, precios por lista
con vigencia y error de solapamiento, categorias (crear/editar/borrado
protegido), unidades con conversor, listas de precios, estados
vacios/error/reintento, icono propio, imagen principal y galeria (carga desde
formulario y detalle, cambio de principal, eliminacion con promocion, miniatura
en avatar del listado compacto del UIKit y lectura para miembros), responsive 320/390/768/1280 sin
desbordamiento horizontal, navegacion movil/escritorio, teclado/foco/Escape y
permisos admin vs miembro.

Uso:  python3 tests/products_browser.py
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
PORT = 18182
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


def _png_bytes(rgb=(15, 118, 110), w=8, h=8):
    import struct
    import zlib

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xffffffff)

    raw = b"".join(b"\x00" + bytes(rgb) * w for _ in range(h))
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def seed():
    admin = {}
    s, j = req(admin, "POST", "/erp/api/setup", {
        "name": "Admin Productos", "username": "admin@pr.test", "password": "admin12345", "company": "Productos Test SRL"})
    assert s in (200, 201), (s, j)
    s, j = req(admin, "POST", "/erp/api/users", {
        "name": "Miembro Productos", "username": "member@pr.test", "password": "member123", "role": "member"})
    assert s == 201, (s, j)
    s, cat = req(admin, "POST", "/erp/api/products/categories", {"name": "Accesorios", "description": "Periféricos y más"})
    cat_id = (cat.get("category") or {}).get("id")
    assert s == 201, (s, cat)
    for name, code, ptype, cid in [
        ("Teclado Mecánico", "TEC-01", "product", cat_id),
        ("Monitor 24\"", "MON-24", "product", ""),
        ("Soporte Técnico", "SRV-01", "service", ""),
    ]:
        s, j = req(admin, "POST", "/erp/api/products", {
            "name": name, "code": code, "type": ptype, "category_id": cid, "unit_id": "uom_und"})
        assert s == 201, (name, s, j)
    s, j = req(admin, "POST", "/erp/api/products/units", {
        "code": "TER", "name": "Tercio", "dimension": "cantidad", "factor_to_base": "3"})
    assert s == 201, (s, j)
    return admin, cat_id


def main():
    try:
        from playwright.sync_api import sync_playwright
    except Exception:
        print("SKIP products_browser: Playwright no instalado.")
        return 0
    tmp = tempfile.mkdtemp(prefix="erp-prd-e2e-")
    work = os.path.join(tmp, "erp")
    img_a = os.path.join(tmp, "mouse-frontal.png")
    img_b = os.path.join(tmp, "mouse-lateral.png")
    img_c = os.path.join(tmp, "mouse-extra.png")
    for _p, _rgb in ((img_a, (15, 118, 110)), (img_b, (196, 120, 20)), (img_c, (45, 90, 180))):
        with open(_p, "wb") as _fh:
            _fh.write(_png_bytes(_rgb))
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
        admin, cat_id = seed()
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1280, "height": 900}, service_workers="block")
            ctx.request.post(B + "/api/login", data={"username": "admin@pr.test", "password": "admin12345"},
                             headers={"X-ERP-Request": "1"})
            page = ctx.new_page()
            errors, pageerrors = [], []
            page.on("console", lambda m: errors.append(m.text[:200]) if m.type == "error" else None)
            page.on("pageerror", lambda e: pageerrors.append(str(e)[:200]))

            def goto_products():
                page.goto(B + "/modules/productos/", wait_until="networkidle")
                page.wait_for_timeout(450)

            goto_products()
            check("modulo carga con lista y sin errores JS",
                  page.locator("#view-productos").is_visible() and page.locator("#prodList .item").count() == 3
                  and not pageerrors, (errors[:2], pageerrors[:2]))
            check("pestanas Productos/Categorias/Unidades/Listas visibles",
                  all(page.locator('.seg [data-tab-seg="%s"]' % t).is_visible() for t in ("productos", "categorias", "unidades", "listas")))
            check("producto simple muestra variante interna y metadatos",
                  "1 variante(s)" in page.locator("#prodList .item", has_text="Teclado Mecánico").first.inner_text(),
                  page.locator("#prodList .item", has_text="Teclado Mecánico").first.inner_text())
            _compact = page.locator("#prodList .item.compact.pr-prod-item")
            _teclado = _compact.filter(has_text="Teclado Mecánico").first
            check("listado usa cards compactos del UIKit con avatar, estado y menu vertical",
                  _compact.count() == 3
                  and _teclado.locator(".avatar.pr-avatar").count() == 1
                  and _teclado.locator(".avatar.pr-avatar").inner_text().strip() == "TM"
                  and _teclado.locator(".item-side .badge.success", has_text="Activo").count() == 1
                  and _teclado.locator(".item-side .icon-btn[data-prod-menu] svg circle").count() == 3,
                  _teclado.inner_html()[:300])
            _ico = ctx.request.get(B + "/modules/productos/icon-512.png")
            check("imagen/icono propio de Productos carga como PNG",
                  _ico.ok and "image/png" in (_ico.headers.get("content-type") or "") and len(_ico.body()) > 1500,
                  (_ico.status, _ico.headers.get("content-type")))
            check("FAB oculto en escritorio; alta usa boton de cabecera",
                  page.locator("#btnNewProduct").is_visible() and not page.locator("#btnFabProduct").is_visible())

            # --- busqueda y filtros ---
            page.fill("#prodSearch", "Monitor")
            page.wait_for_timeout(450)
            titles = page.locator("#prodList .item-title").all_inner_texts()
            check("busqueda filtra por nombre", len(titles) == 1 and "Monitor" in titles[0], titles)
            page.fill("#prodSearch", "zzzz-no-existe")
            page.wait_for_timeout(450)
            emp = page.locator("#prodList .empty")
            check("busqueda sin resultados muestra estado vacio",
                  emp.count() == 1 and emp.is_visible() and "Sin resultados" in emp.inner_text(), emp.inner_text() if emp.count() else "sin empty")
            page.fill("#prodSearch", "")
            page.wait_for_timeout(450)
            page.select_option("#prodTypeFilter", "service")
            page.wait_for_timeout(450)
            t2 = page.locator("#prodList .item-title").all_inner_texts()
            check("filtro tipo servicio", len(t2) == 1 and "Soporte Técnico" in t2[0], t2)
            page.select_option("#prodTypeFilter", "")
            page.select_option("#prodCategoryFilter", cat_id)
            page.wait_for_timeout(450)
            t3 = page.locator("#prodList .item-title").all_inner_texts()
            check("filtro por categoria", len(t3) == 1 and "Teclado" in t3[0], t3)
            page.select_option("#prodCategoryFilter", "")
            page.wait_for_timeout(450)

            # --- alta de producto en bottom sheet ---
            page.click("#btnNewProduct")
            page.wait_for_timeout(250)
            prod_dlg = page.locator('#prodFormSheet .sheet[role="dialog"]')
            check("alta abre sheet (no dialogo clasico) con foco en el primer campo",
                  prod_dlg.count() == 1 and prod_dlg.is_visible()
                  and page.locator('#prProdForm').is_visible()
                  and page.locator('.dialog-backdrop .dialog[role="dialog"]', has=page.locator("#prProdForm")).count() == 0
                  and page.evaluate("document.activeElement && document.activeElement.getAttribute('name')") == "name",
                  page.evaluate("document.activeElement && document.activeElement.outerHTML.slice(0,100)"))
            page.fill('#prProdForm [name="name"]', "Mouse Inalámbrico")
            page.fill('#prProdForm [name="code"]', "MOU-01")
            page.select_option('#prProdForm [name="category_id"]', cat_id)
            page.select_option('#prProdForm [name="unit_id"]', "uom_und")
            page.locator("#prProdImageInput").set_input_files([img_a, img_b])
            page.wait_for_timeout(500)
            check("alta: formulario muestra vistas previas y marca primera principal",
                  page.locator("#prProdImagePreviews .pr-image-preview").count() == 2
                  and page.locator("#prProdImagePreviews .pr-image-preview").first.locator(".pr-image-badge").count() == 1
                  and "2 de 10 imágenes" in page.locator("#prProdImageHint").inner_text(),
                  page.locator("#prProdImageHint").inner_text())
            page.click('[data-form-save]:visible')
            page.wait_for_timeout(1100)
            check("alta crea producto y abre su detalle",
                  page.locator("#prodDetailSheet").is_visible()
                  and page.locator("#prodDetailTitle").inner_text() == "Mouse Inalámbrico", page.locator("#prodDetailTitle").inner_text())
            _main_ok = page.evaluate("(() => { const im = document.querySelector('#prodDetailBody [data-pd-main-image]'); return !!(im && im.complete && im.naturalWidth > 0); })()")
            check("alta: detalle muestra imagen principal y galeria de 2",
                  _main_ok and page.locator("#prodDetailBody .pr-gallery-item").count() == 2
                  and page.locator("#prodDetailBody .pr-gallery-item.is-primary").count() == 1,
                  (_main_ok, page.locator("#prodDetailBody .pr-gallery-item").count()))

            # --- variante con atributos ---
            page.click("[data-pd-addvar]")
            page.wait_for_timeout(250)
            check("variante abre modal", page.locator("#prVarForm").count() == 1)
            page.fill('#prVarForm [name="name"]', "Negro")
            page.fill('#prVarForm [name="sku"]', "MOU-BK")
            page.fill(".pr-attr-k", "color")
            page.fill(".pr-attr-v", "Negro")
            page.click('[data-form-save]:visible')
            page.wait_for_timeout(700)
            vtxt = page.locator("#prodDetailBody .pr-variant").all_inner_texts()
            check("variante creada con atributo visible en detalle",
                  any("Negro" in t and "SKU MOU-BK" in t and "color: Negro" in t for t in vtxt), vtxt[:2])
            # error de atributos duplicados en la UI
            page.click("[data-pd-addvar]")
            page.wait_for_timeout(200)
            page.fill('#prVarForm [name="name"]', "Dup")
            page.fill(".pr-attr-k", "color")
            page.fill(".pr-attr-v", "Negro")
            page.click('[data-form-save]:visible')
            page.wait_for_timeout(500)
            check("variante duplicada muestra error en el modal y no cierra",
                  page.locator("#prVarForm").count() == 1 and page.locator("#prVarForm [data-form-err]").is_visible(),
                  page.locator("#prVarForm [data-form-err]").inner_text() if page.locator("#prVarForm").count() else "")
            page.keyboard.press("Escape")
            page.wait_for_timeout(200)

            # --- precio por lista y vigencia ---
            page.click("[data-pd-addprice]")
            page.wait_for_timeout(250)
            check("precio abre modal con variantes y listas",
                  page.locator("#prPriceForm").count() == 1
                  and page.locator('#prPriceForm [name="variant_id"] option').count() >= 2
                  and page.locator('#prPriceForm [name="price_list_id"] option').count() >= 1)
            page.fill('#prPriceForm [name="price"]', "1500.50")
            page.fill('#prPriceForm [name="valid_from"]', "2026-01-01")
            page.click('[data-form-save]:visible')
            page.wait_for_timeout(700)
            check("precio creado visible formateado en el detalle",
                  "1,500.50" in page.locator("#prodDetailBody .pr-price-row").first.inner_text()
                  and "Minorista" in page.locator("#prodDetailBody .pr-price-row").first.inner_text(),
                  page.locator("#prodDetailBody .pr-price-row").first.inner_text())
            page.click("[data-pd-addprice]")
            page.wait_for_timeout(200)
            page.fill('#prPriceForm [name="price"]', "1600.00")
            page.click('[data-form-save]:visible')
            page.wait_for_timeout(500)
            check("precio solapado muestra error en modal y no cierra",
                  page.locator("#prPriceForm").count() == 1 and page.locator("#prPriceForm [data-form-err]").is_visible(),
                  page.locator("#prPriceForm [data-form-err]").inner_text() if page.locator("#prPriceForm").count() else "")
            page.keyboard.press("Escape")
            page.wait_for_timeout(200)

            # editar variante
            page.locator("[data-var-edit]").last.click()
            page.wait_for_timeout(250)
            page.fill('#prVarForm [name="name"]', "Negro Mate")
            page.click('[data-form-save]:visible')
            page.wait_for_timeout(700)
            check("editar variante actualiza detalle",
                  "Negro Mate" in page.locator("#prodDetailBody").inner_text())
            # --- galeria en detalle: cambiar principal, subir y eliminar ---
            before_main = page.locator("#prodDetailBody [data-pd-main-image]").get_attribute("src")
            page.locator("#prodDetailBody [data-pd-img-primary]").first.click()
            page.wait_for_timeout(800)
            after_main = page.locator("#prodDetailBody [data-pd-main-image]").get_attribute("src")
            check("detalle: hacer principal cambia imagen principal y galeria",
                  bool(after_main) and after_main != before_main
                  and page.locator("#prodDetailBody .pr-gallery-item.is-primary").count() == 1
                  and page.locator("#prodDetailBody .pr-gallery-item.is-primary [data-pd-img-primary]").count() == 0,
                  (before_main, after_main))
            page.locator("#pdImageInput").set_input_files(img_c)
            page.wait_for_timeout(900)
            check("detalle: admin agrega imagen a la galeria",
                  page.locator("#prodDetailBody .pr-gallery-item").count() == 3
                  and page.locator("#prodDetailBody .pr-gallery-item.is-primary").count() == 1,
                  page.locator("#prodDetailBody .pr-gallery-item").count())
            page.locator("#prodDetailBody [data-pd-img-del]").first.click()
            page.wait_for_timeout(200)
            check("detalle: eliminar imagen pide confirmacion", page.locator('.dialog [data-dlg="ok"]').count() == 1)
            page.click('.dialog [data-dlg="ok"]')
            page.wait_for_timeout(1000)
            check("detalle: eliminar principal promueve otra y actualiza galeria",
                  page.locator("#prodDetailBody .pr-gallery-item").count() == 2
                  and page.locator("#prodDetailBody .pr-gallery-item.is-primary").count() == 1
                  and page.locator("#prodDetailBody [data-pd-main-image]").count() == 1,
                  page.locator("#prodDetailBody .pr-gallery-item").count())
            page.keyboard.press("Escape")
            page.wait_for_timeout(200)
            check("Escape cierra el detalle", not page.locator("#prodDetailSheet").is_visible())

            # --- editar producto y menu contextual ---
            row = page.locator("#prodList .item", has_text="Mouse Inalámbrico").first
            check("menu de producto usa boton icon-btn con tres puntos verticales (sin texto)",
                  row.locator(".item-side .icon-btn[data-prod-menu]").count() == 1
                  and row.locator(".item-side .icon-btn[data-prod-menu] svg circle").count() == 3
                  and row.locator(".item-side .icon-btn[data-prod-menu]").inner_text().strip() == "",
                  row.locator(".item-side").inner_html()[:220])
            row.locator("[data-prod-menu]").click()
            page.wait_for_timeout(200)
            mitems = page.locator(".popover[role=menu] .menu-item").all_inner_texts()
            check("menu de producto abre con Editar/Ver detalle/Desactivar",
                  page.locator(".popover[role=menu]").count() == 1
                  and all(any(x in i for i in mitems) for x in ("Editar", "Ver detalle", "Desactivar")), mitems)
            page.locator(".popover .menu-item", has_text="Editar").click()
            page.wait_for_timeout(300)
            check("editar producto reutiliza el bottom sheet con datos cargados",
                  page.locator('#prodFormSheet .sheet').is_visible()
                  and page.locator("#prodFormTitle").inner_text() == "Editar producto"
                  and page.locator('#prProdForm [name="name"]').input_value() == "Mouse Inalámbrico")
            check("editar producto carga imagenes existentes en el formulario",
                  page.locator('#prProdImagePreviews .pr-image-preview').count() == 2
                  and "2 de 10 imágenes" in page.locator("#prProdImageHint").inner_text(),
                  page.locator("#prProdImageHint").inner_text())
            page.fill('#prProdForm [name="name"]', "Mouse Inalámbrico Pro")
            page.click('[data-form-save]:visible')
            page.wait_for_timeout(700)
            check("editar producto desde menu actualiza lista",
                  "Mouse Inalámbrico Pro" in page.locator("#prodList .item-title").first.inner_text()
                  or any("Mouse Inalámbrico Pro" in t for t in page.locator("#prodList .item-title").all_inner_texts()),
                  page.locator("#prodList .item-title").all_inner_texts()[:4])
            _row_img = page.locator("#prodList .item", has_text="Mouse Inalámbrico Pro").first
            _thumb = _row_img.locator(".avatar.pr-avatar img.pr-thumb")
            check("listado: producto con imagen muestra miniatura principal en avatar compacto",
                  _thumb.count() == 1 and _thumb.evaluate("el => !!(el.complete && el.naturalWidth > 0)"),
                  _thumb.count())

            # --- categorias ---
            page.click('.seg [data-tab-seg="categorias"]')
            page.wait_for_timeout(500)
            check("categorias lista la existente", "Accesorios" in page.locator("#catList").inner_text())
            page.click("#btnNewCategory")
            page.wait_for_timeout(250)
            page.fill('#prCatForm [name="name"]', "Periféricos")
            page.click('[data-form-save]:visible')
            page.wait_for_timeout(600)
            check("crear categoria aparece en lista", any(t.strip() == "Periféricos" for t in page.locator("#catList .item-title").all_inner_texts()))
            # eliminar categoria en uso -> error
            page.locator("#catList .item", has_text="Accesorios").first.locator("[data-cat-del]").click()
            page.wait_for_timeout(200)
            check("eliminar categoria pide confirmacion", page.locator('.dialog [data-dlg="ok"]').count() == 1)
            page.click('.dialog [data-dlg="ok"]')
            page.wait_for_timeout(600)
            check("categoria en uso no se elimina (sigue en la lista y avisa)",
                  "Accesorios" in page.locator("#catList").inner_text())
            # eliminar categoria vacia
            page.locator("#catList .item").filter(has=page.locator(".item-title", has_text="Periféricos")).first.locator("[data-cat-del]").click()
            page.wait_for_timeout(200)
            page.click('.dialog [data-dlg="ok"]')
            page.wait_for_timeout(900)
            check("categoria vacia se elimina", not any(t.strip() == "Periféricos" for t in page.locator("#catList .item-title").all_inner_texts()),
                  page.locator("#catList .item-title").all_inner_texts())

            # --- unidades + conversor ---
            page.click('.seg [data-tab-seg="unidades"]')
            page.wait_for_timeout(500)
            utxt = page.locator("#unitList").inner_text()
            check("unidades lista semillas (Sexagesimal no existe; KG/G)", "Kilogramo" in utxt and "Gramo" in utxt)
            page.fill("#convQty", "1")
            page.select_option("#convFrom", label="Kilogramo (KG · masa)")
            page.select_option("#convTo", label="Gramo (G · masa)")
            page.click("#btnConvert")
            page.wait_for_timeout(400)
            check("conversor compatible exacto (1 KG = 1000 G)", "1000" in page.locator("#convResult").inner_text() and "G" in page.locator("#convResult").inner_text(),
                  page.locator("#convResult").inner_text())
            page.select_option("#convFrom", label="Unidad (UND · cantidad)")
            page.select_option("#convTo", label="Tercio (TER · cantidad)")
            page.click("#btnConvert")
            page.wait_for_timeout(400)
            check("conversor periodico exacto (1 UND = 1/3 TER)",
                  "1/3" in page.locator("#convResult").inner_text() and "TER" in page.locator("#convResult").inner_text(),
                  page.locator("#convResult").inner_text())
            page.select_option("#convFrom", label="Caja (CJ · empaque)")
            page.select_option("#convTo", label="Unidad (UND · cantidad)")
            page.click("#btnConvert")
            page.wait_for_timeout(400)
            check("conversor incompatible muestra error",
                  "incompatibles" in page.locator("#convResult").inner_text(), page.locator("#convResult").inner_text())
            page.click("#btnNewUnit")
            page.wait_for_timeout(250)
            page.fill('#prUnitForm [name="code"]', "DOC")
            page.fill('#prUnitForm [name="name"]', "Docena")
            page.fill('#prUnitForm [name="dimension"]', "cantidad")
            page.fill('#prUnitForm [name="factor_to_base"]', "12")
            page.click('[data-form-save]:visible')
            page.wait_for_timeout(600)
            check("crear unidad DOC visible", "Docena" in page.locator("#unitList").inner_text())
            page.locator("#unitList .item", has_text="Docena").first.locator("[data-unit-edit]").click()
            page.wait_for_timeout(250)
            check("editar unidad bloquea factor y dimension",
                  page.locator('#prUnitForm [name="factor_to_base"]').is_disabled()
                  and page.locator('#prUnitForm [name="dimension"]').is_disabled())
            page.fill('#prUnitForm [name="name"]', "Docena (12 u.)")
            page.click('[data-form-save]:visible')
            page.wait_for_timeout(600)
            check("editar unidad actualiza nombre", "Docena (12 u.)" in page.locator("#unitList").inner_text())
            page.locator("#unitList .item", has_text="Docena (12 u.)").first.locator("[data-unit-del]").click()
            page.wait_for_timeout(200)
            page.click('.dialog [data-dlg="ok"]')
            page.wait_for_timeout(600)
            check("eliminar unidad sin uso", "Docena (12 u.)" not in page.locator("#unitList").inner_text())

            # --- listas de precios ---
            page.click('.seg [data-tab-seg="listas"]')
            page.wait_for_timeout(500)
            check("listas muestra Minorista predeterminada",
                  "Minorista" in page.locator("#plList").inner_text() and "predeterminada" in page.locator("#plList").inner_text())
            page.click("#btnNewPriceList")
            page.wait_for_timeout(250)
            page.fill('#prPlForm [name="name"]', "Mayorista")
            page.click('[data-form-save]:visible')
            page.wait_for_timeout(600)
            check("crear lista Mayorista", "Mayorista" in page.locator("#plList").inner_text())
            page.locator("#plList .item", has_text="Mayorista").first.locator("[data-pl-del]").click()
            page.wait_for_timeout(200)
            page.click('.dialog [data-dlg="ok"]')
            page.wait_for_timeout(600)
            check("eliminar lista sin precios", "Mayorista" not in page.locator("#plList").inner_text())

            # --- error de carga y reintento en productos ---
            page.click('.seg [data-tab-seg="productos"]')
            page.wait_for_timeout(500)
            errors.clear()
            page.route("**/api/products?*", lambda route: route.abort())
            page.fill("#prodSearch", "Mouse")
            page.wait_for_timeout(500)
            banner = page.locator("#prodBanner")
            check("fallo de carga muestra banner con Reintentar",
                  banner.is_visible() and "Reintentar" in banner.inner_text(), banner.inner_text() if banner.count() else "")
            page.unroute("**/api/products?*")
            page.click("#prodBanner [data-retry]")
            page.wait_for_timeout(600)
            check("reintentar recupera la lista y oculta banner",
                  (not banner.is_visible()) and page.locator("#prodList .item").count() >= 1,
                  (banner.is_visible(), page.locator("#prodList .item").count()))
            errors.clear()
            page.fill("#prodSearch", "")
            page.wait_for_timeout(450)

            # --- responsive 320/390/768/1280 ---
            for w in (320, 390, 768, 1280):
                page.set_viewport_size({"width": w, "height": 860})
                goto_products()
                over = page.evaluate("document.documentElement.scrollWidth - window.innerWidth")
                wrap_ok = page.evaluate("(() => { const r = document.querySelector('.wrap').getBoundingClientRect(); return r.width <= window.innerWidth + 1 && r.left >= -1; })()")
                if w >= 900:
                    nav_ok = page.locator('.seg [data-tab-seg="productos"]').is_visible()
                    add_ok = page.locator("#btnNewProduct").is_visible() and not page.locator("#btnFabProduct").is_visible()
                else:
                    nav_ok = page.locator("#moduleTabbar").is_visible() and page.locator("#moduleTabbar button, #moduleTabbar .tab-item").count() >= 4
                    add_ok = page.locator("#btnFabProduct").is_visible() and not page.locator("#btnNewProduct").is_visible()
                controls = page.locator("#prodSearch").is_visible() and add_ok and nav_ok
                check("responsive %dpx sin desbordamiento horizontal" % w, over <= 0 and wrap_ok and controls, (over, wrap_ok, controls))
            # --- movil 320: detalle con imagen principal/galeria sin desbordar ---
            page.set_viewport_size({"width": 320, "height": 780})
            goto_products()
            page.locator("#prodList .item", has_text="Mouse Inalámbrico Pro").first.locator("[data-prod-detail]").click()
            page.wait_for_timeout(600)
            _mg = page.evaluate("""() => {
                const bd = document.querySelector('#prodDetailSheet');
                const s = bd && bd.querySelector('.sheet');
                const items = Array.from(document.querySelectorAll('#prodDetailBody .pr-gallery-item'));
                if (!s || !items.length) return null;
                const sr = s.getBoundingClientRect();
                return {over: document.documentElement.scrollWidth - innerWidth,
                        sheetRight: sr.right, sheetLeft: sr.left, vw: innerWidth,
                        maxRight: Math.max.apply(null, items.map(x => x.getBoundingClientRect().right)),
                        items: items.length,
                        sheetScroll: s.scrollWidth - s.clientWidth};
            }""")
            check("movil 320: detalle con imagen y galeria sin desbordamiento",
                  _mg and _mg["over"] <= 0 and _mg["sheetLeft"] >= -1 and _mg["sheetRight"] <= _mg["vw"] + 1
                  and _mg["maxRight"] <= _mg["vw"] + 1 and _mg["items"] == 2 and _mg["sheetScroll"] <= 1,
                  _mg)
            page.keyboard.press("Escape")
            page.wait_for_timeout(200)
            # --- movil: FAB abre bottom sheet anclado abajo ---
            page.set_viewport_size({"width": 390, "height": 780})
            goto_products()
            page.click("#btnFabProduct")
            page.wait_for_timeout(350)
            m = page.evaluate("""() => {
                const bd = document.querySelector('#prodFormSheet');
                const s = bd && bd.querySelector('.sheet');
                if (!s) return null;
                const r = s.getBoundingClientRect();
                const cs = getComputedStyle(s);
                return {visible: !bd.classList.contains('hidden'), top: r.top, bottom: r.bottom,
                        left: r.left, width: r.width, vh: innerHeight, vw: innerWidth,
                        radiusBottom: cs.borderBottomLeftRadius, radiusTop: cs.borderTopLeftRadius,
                        active: document.activeElement && document.activeElement.id};
            }""")
            check("movil: FAB abre bottom sheet anclado al borde inferior",
                  m and m["visible"] and abs(m["bottom"] - m["vh"]) <= 2
                  and m["width"] >= m["vw"] - 2 and m["left"] <= 1
                  and m["radiusBottom"] == "0px" and m["radiusTop"] != "0px"
                  and m["active"] == "prProdName", m)
            page.keyboard.press("Escape")
            page.wait_for_timeout(200)
            check("Escape cierra el bottom sheet movil", not page.locator("#prodFormSheet").is_visible())
            # en otra pestana el FAB de producto no estorba
            page.locator("#moduleTabbar button, #moduleTabbar .tab-item", has_text="Categorías").first.click()
            page.wait_for_timeout(300)
            check("FAB solo aparece en la pestana Productos del movil", not page.locator("#btnFabProduct").is_visible())
            page.set_viewport_size({"width": 1280, "height": 900})
            goto_products()
            check("sin errores JS durante los flujos de admin", not pageerrors, pageerrors[:3])

            # --- teclado/foco/Escape ---
            page.focus("#btnNewProduct")
            page.keyboard.press("Enter")
            page.wait_for_timeout(300)
            check("teclado abre el sheet de producto con foco en nombre",
                  page.locator('#prodFormSheet .sheet').is_visible()
                  and page.evaluate("document.activeElement && document.activeElement.getAttribute('name')") == "name")
            page.keyboard.press("Escape")
            page.wait_for_timeout(200)
            check("Escape cierra el sheet y devuelve foco al boton",
                  not page.locator("#prodFormSheet").is_visible()
                  and page.evaluate("document.activeElement && document.activeElement.id") == "btnNewProduct",
                  page.evaluate("document.activeElement && document.activeElement.outerHTML.slice(0,100)"))
            row = page.locator("#prodList .item").first
            det = row.locator("[data-prod-detail]")
            det.click()
            page.wait_for_timeout(500)
            page.keyboard.press("Escape")
            page.wait_for_timeout(250)
            check("Escape cierra detalle y devuelve foco al disparador",
                  not page.locator("#prodDetailSheet").is_visible()
                  and page.evaluate("document.activeElement && document.activeElement.hasAttribute('data-prod-detail')"),
                  page.evaluate("document.activeElement && document.activeElement.outerHTML.slice(0,100)"))

            # --- miembro: solo lectura ---
            ctx2 = browser.new_context(viewport={"width": 1280, "height": 900}, service_workers="block")
            r2 = ctx2.request.post(B + "/api/login", data={"username": "member@pr.test", "password": "member123"},
                                   headers={"X-ERP-Request": "1"})
            check("login de miembro", r2.ok, r2.status)
            page2 = ctx2.new_page()
            perr = []
            page2.on("pageerror", lambda e: perr.append(str(e)[:200]))
            page2.goto(B + "/modules/productos/", wait_until="networkidle")
            page2.wait_for_timeout(450)
            check("miembro ve el catalogo pero sin botones de administracion",
                  page2.locator("#prodList .item").count() >= 3
                  and not page2.locator("#btnNewProduct").is_visible()
                  and page2.locator("#btnFabProduct").evaluate("el => el.classList.contains('hidden')")
                  and page2.locator("#prodList [data-prod-menu]").count() == 0
                  and not page2.locator("#btnNewCategory").is_visible()
                  and not page2.locator("#btnNewUnit").is_visible()
                  and not page2.locator("#btnNewPriceList").is_visible(), perr[:2])
            page2.locator("#prodList .item", has_text="Mouse Inalámbrico Pro").first.locator("[data-prod-detail]").click()
            page2.wait_for_timeout(600)
            check("miembro: detalle sin acciones de edicion",
                  page2.locator("#prodDetailSheet").is_visible()
                  and page2.locator("#prodDetailBody [data-pd-edit]").count() == 0
                  and page2.locator("#prodDetailBody [data-pd-addvar]").count() == 0
                  and page2.locator("#prodDetailBody [data-pd-addprice]").count() == 0)
            check("miembro: ve imagen principal y galeria sin controles de imagen",
                  page2.locator("#prodDetailBody [data-pd-main-image]").count() == 1
                  and page2.locator("#prodDetailBody .pr-gallery-item").count() == 2
                  and page2.locator("#prodDetailBody [data-pd-addimg]").count() == 0
                  and page2.locator("#prodDetailBody [data-pd-img-primary]").count() == 0
                  and page2.locator("#prodDetailBody [data-pd-img-del]").count() == 0,
                  page2.locator("#prodDetailBody .pr-gallery-item").count())
            s, j = req({}, "GET", "/erp/api/health")
            # backend: miembro no puede mutar (403) con su sesion real de navegador
            pid = None
            resp = ctx2.request.get(B + "/api/products?q=Teclado")
            if resp.ok:
                _pl = resp.json()
                pid = ((_pl.get("products") or [{}])[0]).get("id")
            if pid:
                rp = ctx2.request.patch(B + "/api/products/" + pid, data={"name": "Hackeado"},
                                        headers={"X-ERP-Request": "1"})
                check("miembro: backend rechaza editar producto (403)", rp.status == 403, rp.status)
            else:
                check("miembro: backend rechaza editar producto (403)", False, "sin producto")
            ctx2.close()

            check("sin errores JS al final del recorrido", not errors and not pageerrors and not perr,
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
