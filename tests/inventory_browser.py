#!/usr/bin/env python3
"""Pruebas de navegador del modulo Inventario (Playwright/Chromium).

Sobre una copia aislada del ERP (datos ficticios):
carga sin errores JS, icono propio, cards compactas del UIKit con avatar,
estado y menu vertical, busqueda/filtros/estado vacio, movimientos de entrada,
salida, validacion de stock insuficiente y motivo obligatorio en ajustes,
transferencias atomicas en UI, reservas (crear, liberar, consumir con
confirmacion), conteos (borrador, cerrar con motivo y ajuste, cancelar),
verificacion de saldos admin, estados de error/reintento, responsive
320/390/768/1280 sin desbordamiento, navegacion por pestanas/teclado/Escape y
permisos admin vs member con y sin acceso a almacen.

Uso:  python3 tests/inventory_browser.py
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
PORT = 18186
B = "http://127.0.0.1:%d/erp" % PORT
fails = []


def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else " :: " + str(extra)[:300]))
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
        "name": "Admin Inventario", "username": "admin@inv.test", "password": "admin12345",
        "company": "Inventario Test SRL"})
    assert s in (200, 201), (s, j)
    # segundo almacen
    s, j = req(admin, "POST", "/erp/api/org/branches", {"name": "Sucursal Norte", "code": "SN"})
    br2 = _id(j, "branch")
    s, j = req(admin, "POST", "/erp/api/org/warehouses", {"branch_id": br2, "name": "Almacén Norte", "code": "AN"})
    wh2 = _id(j, "warehouse")
    assert s == 201 and wh2, (s, j)
    wh1 = "wh_default"
    locs = {}
    for wid, code, name, key in ((wh1, "A", "Ubicación A", "a"), (wh1, "B", "Ubicación B", "b"),
                                 (wh1, "C", "Ubicación C", "c"), (wh2, "N", "Ubicación Norte", "n")):
        st, jj = req(admin, "POST", "/erp/api/org/warehouses/%s/locations" % wid,
                     {"name": name, "code": code})
        assert st == 201, (st, jj)
        locs[key] = _id(jj, "location")
    # miembros: con acceso a ambos almacenes y sin acceso
    s, j = req(admin, "POST", "/erp/api/users", {
        "name": "Miembro Inventario", "username": "member@inv.test", "password": "member123", "role": "member"})
    uid_wh = (j.get("user") or {}).get("id")
    s, j = req(admin, "POST", "/erp/api/users", {
        "name": "Miembro Sin Almacen", "username": "noaccess@inv.test", "password": "member123", "role": "member"})
    uid_no = (j.get("user") or {}).get("id")
    assert uid_wh and uid_no, (uid_wh, uid_no)
    for bid in ("br_default", br2):
        assert req(admin, "POST", "/erp/api/org/users/%s/branch-access" % uid_wh, {"branch_id": bid})[0] == 200
    for wid in (wh1, wh2):
        assert req(admin, "POST", "/erp/api/org/users/%s/warehouse-access" % uid_wh, {"warehouse_id": wid})[0] == 200
    # catalogo
    variants = {}
    for name, code, ptype in (("Harina", "HAR-UI", "product"), ("Aceite", "ACE-UI", "product"),
                              ("Instalacion", "SRV-UI", "service")):
        s, j = req(admin, "POST", "/erp/api/products", {
            "name": name, "code": code, "type": ptype, "unit_id": "uom_und"})
        assert s == 201, (name, s, j)
        variants[name] = ((j.get("product") or {}).get("variants") or [{}])[0].get("id")
    # saldos iniciales via API en ubicaciones distintas (Harina en dos ubicaciones de wh1)
    for name, wh, loc, qty in (("Harina", wh1, locs["a"], "10"), ("Harina", wh1, locs["c"], "2"),
                               ("Harina", wh2, locs["n"], "3"), ("Aceite", wh1, locs["b"], "5")):
        s, j = req(admin, "POST", "/erp/api/inventory/movements", {
            "variant_id": variants[name], "warehouse_id": wh, "location_id": loc,
            "movement_type": "in", "quantity": qty, "reason": "carga inicial"})
        assert s == 201, (name, wh, loc, s, j)
    return admin, variants, wh1, wh2, locs


def main():
    try:
        from playwright.sync_api import sync_playwright
    except Exception:
        print("SKIP inventory_browser: Playwright no instalado.")
        return 0
    tmp = tempfile.mkdtemp(prefix="erp-inv-e2e-")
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
        admin, variants, wh1, wh2, locs = seed()
        var_h = variants["Harina"]
        var_a = variants["Aceite"]
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1280, "height": 900}, service_workers="block")
            ctx.request.post(B + "/api/login", data={"username": "admin@inv.test", "password": "admin12345"},
                             headers={"X-ERP-Request": "1"})
            page = ctx.new_page()
            errors, pageerrors = [], []
            page.on("console", lambda m: errors.append(m.text[:200]) if m.type == "error" else None)
            page.on("pageerror", lambda e: pageerrors.append(str(e)[:200]))

            def goto_inventory():
                page.goto(B + "/modules/inventario/", wait_until="networkidle")
                page.wait_for_timeout(500)

            goto_inventory()
            check("modulo carga con existencias y sin errores JS",
                  page.locator("#view-inventario").is_visible()
                  and page.locator("#balList .item.compact").count() == 4
                  and not pageerrors, (errors[:2], pageerrors[:2]))
            check("pestanas Existencias/Movimientos/Transferencias/Reservas/Conteos visibles",
                  all(page.locator('.seg [data-tab-seg="%s"]' % t).is_visible()
                      for t in ("existencias", "movimientos", "transferencias", "reservas", "conteos")))
            _bal = page.locator("#balList .item.compact.iv-bal-item").first
            check("existencias usan cards compactas con avatar, cantidad, estado y menu vertical",
                  page.locator("#balList .item.compact.iv-bal-item").count() == 4
                  and _bal.locator(".avatar.iv-avatar").count() == 1
                  and _bal.locator(".iv-qty").count() == 1
                  and _bal.locator(".badge", has_text="Con stock").count() == 1
                  and _bal.locator(".icon-btn[data-bal-menu] svg circle").count() == 3,
                  _bal.inner_html()[:300])
            _ico = ctx.request.get(B + "/modules/inventario/icon-512.png")
            check("icono propio de Inventario carga como PNG",
                  _ico.ok and "image/png" in (_ico.headers.get("content-type") or "") and len(_ico.body()) > 1500,
                  (_ico.status, _ico.headers.get("content-type")))
            check("botones de operacion y verificacion visibles para admin",
                  page.locator("#btnBalNewMovement").is_visible() and page.locator("#btnVerifyBalances").is_visible())

            # --- busqueda / filtros / vacio ---
            page.fill("#balSearch", "Aceite")
            page.wait_for_timeout(550)
            titles = page.locator("#balList .item-title").all_inner_texts()
            check("busqueda filtra existencias", len(titles) == 1 and "Aceite" in titles[0], titles)
            page.fill("#balSearch", "zzzz-no-existe")
            page.wait_for_timeout(550)
            empty = page.locator("#balList .empty")
            check("busqueda sin resultados muestra estado vacio",
                  empty.count() == 1 and empty.is_visible() and "Sin resultados" in empty.inner_text(),
                  empty.inner_text() if empty.count() else "sin empty")
            page.fill("#balSearch", "")
            page.wait_for_timeout(450)
            page.select_option("#balWarehouseFilter", wh2)
            page.wait_for_timeout(450)
            titles = page.locator("#balList .item-title").all_inner_texts()
            check("filtro por almacen restringe existencias y balances",
                  len(titles) == 1 and "Harina" in titles[0]
                  and "Almacén Norte" in page.locator("#balList .item.compact").first.inner_text(), titles)
            page.select_option("#balWarehouseFilter", "")
            page.wait_for_timeout(450)
            check("existencias muestran ubicacion real en cada card",
                  any("Ubicación A" in t for t in page.locator("#balList .item.compact").all_inner_texts())
                  and any("Ubicación C" in t for t in page.locator("#balList .item.compact").all_inner_texts()),
                  page.locator("#balList").inner_text()[:300])
            page.select_option("#balLocationFilter", locs["a"])
            page.wait_for_timeout(450)
            _lt = page.locator("#balList .item.compact")
            check("filtro por ubicacion muestra solo el bucket de esa ubicacion",
                  _lt.count() == 1 and "Harina" in _lt.first.inner_text()
                  and "Ubicación A" in _lt.first.inner_text()
                  and "10 UND" in _lt.first.inner_text(), _lt.first.inner_text() if _lt.count() else "vacio")
            page.select_option("#balLocationFilter", "")
            page.wait_for_timeout(350)
            page.select_option("#balWarehouseFilter", wh1)
            page.select_option("#balAggregateFilter", "warehouse")
            page.fill("#balSearch", "Harina")
            page.wait_for_timeout(550)
            _ag = page.locator("#balList .item.compact")
            check("consolidado por almacen suma ubicaciones (Harina wh1 = 10+2 = 12, 2 ubicaciones)",
                  _ag.count() == 1 and "12 UND" in _ag.first.inner_text()
                  and "2 ubicación(es)" in _ag.first.inner_text(), _ag.first.inner_text() if _ag.count() else "vacio")
            page.select_option("#balAggregateFilter", "")
            page.select_option("#balWarehouseFilter", "")
            page.fill("#balSearch", "")
            page.wait_for_timeout(500)
            # verificacion admin
            page.click("#btnVerifyBalances")
            page.wait_for_timeout(500)
            check("verificar saldos admin confirma consistencia", "consistentes" in page.locator("#toast").inner_text().lower(),
                  page.locator("#toast").inner_text())

            # --- movimientos: listado, detalle, teclado/Escape ---
            page.click('.seg [data-tab-seg="movimientos"]')
            page.wait_for_timeout(500)
            _mc1 = page.locator("#movList .item.compact.iv-mov-item").count()
            _mc2 = page.locator("#movList .item.compact.iv-mov-item .avatar.iv-avatar").count()
            _mc3 = page.locator("#movList [data-mov-menu]").first.locator("svg circle").count()
            check("pestana movimientos lista cards compactas del UIKit con menu vertical",
                  _mc1 == 4 and _mc2 == 4 and _mc3 == 3, (_mc1, _mc2, _mc3, page.locator("#movList").inner_text()[:180]))
            page.locator("#movList [data-mov-open]").first.click()
            page.wait_for_timeout(250)
            check("detalle de movimiento abre modal del kit con inmutabilidad",
                  page.locator('.dialog[role="dialog"]').count() == 1
                  and "inmutables" in page.locator('.dialog[role="dialog"]').inner_text(), page.locator('.dialog').inner_text()[:200])
            page.keyboard.press("Escape")
            page.wait_for_timeout(200)
            check("Escape cierra el modal de detalle", page.locator('.dialog[role="dialog"]').count() == 0)
            page.select_option("#movTypeFilter", "out")
            page.wait_for_timeout(450)
            check("filtro por tipo sin resultados muestra vacio", page.locator("#movList .empty").count() == 1)
            page.select_option("#movTypeFilter", "")
            page.wait_for_timeout(450)

            # --- alta movimiento entrada/salida + validaciones ---
            page.click("#btnNewMovement")
            page.wait_for_timeout(250)
            mv_dlg = page.locator("#ivMovementForm")
            check("modal de movimiento abre con foco en el primer campo",
                  mv_dlg.count() == 1 and mv_dlg.is_visible()
                  and page.evaluate("document.activeElement && document.activeElement.getAttribute('name')") == "movement_type",
                  page.evaluate("document.activeElement && document.activeElement.outerHTML.slice(0,80)"))
            page.select_option('#ivMovementForm [name="movement_type"]', "out")
            page.select_option('#ivMovementForm [name="variant_id"]', var_h)
            page.select_option('#ivMovementForm [name="warehouse_id"]', wh1)
            page.select_option('#ivMovementForm [name="location_id"]', locs["a"])
            page.fill('#ivMovementForm [name="quantity"]', "2.5")
            page.fill('#ivMovementForm [name="reason"]', "venta mostrador")
            page.click('[data-form-save]:visible')
            page.wait_for_timeout(850)
            check("salida de movimiento se registra y refresca el listado",
                  page.locator("#ivMovementForm").count() == 0
                  and page.locator("#movList .item.compact").count() == 5
                  and "-2.5" in page.locator("#movList").inner_text(), page.locator("#movList").inner_text()[:300])
            # stock insuficiente -> error inline en modal
            page.click("#btnNewMovement")
            page.wait_for_timeout(200)
            page.select_option('#ivMovementForm [name="movement_type"]', "out")
            page.select_option('#ivMovementForm [name="variant_id"]', var_h)
            page.select_option('#ivMovementForm [name="warehouse_id"]', wh1)
            page.select_option('#ivMovementForm [name="location_id"]', locs["a"])
            page.fill('#ivMovementForm [name="quantity"]', "999")
            page.click('[data-form-save]:visible')
            page.wait_for_timeout(500)
            err = page.locator('#ivMovementForm [data-form-err]')
            check("salida sin stock muestra error y no cierra el modal",
                  page.locator("#ivMovementForm").is_visible() and err.count() == 1
                  and err.is_visible() and "insuficiente" in err.inner_text().lower(),
                  err.inner_text() if err.count() else "sin error")
            page.keyboard.press("Escape")
            page.wait_for_timeout(200)
            # ajuste sin motivo -> validacion cliente
            page.click("#btnNewMovement")
            page.wait_for_timeout(200)
            page.select_option('#ivMovementForm [name="movement_type"]', "adjustment")
            page.select_option('#ivMovementForm [name="variant_id"]', var_h)
            page.select_option('#ivMovementForm [name="warehouse_id"]', wh1)
            page.select_option('#ivMovementForm [name="location_id"]', locs["a"])
            page.fill('#ivMovementForm [name="quantity"]', "-1")
            page.click('[data-form-save]:visible')
            page.wait_for_timeout(250)
            err = page.locator('#ivMovementForm [data-form-err]')
            check("ajuste sin motivo muestra validacion inline",
                  err.count() == 1 and err.is_visible() and "motivo" in err.inner_text().lower(),
                  err.inner_text() if err.count() else "sin error")
            page.click('#ivMovementForm [data-form-cancel]')
            page.wait_for_timeout(200)

            # --- transferencias: borrador multi-linea, confirmar, cancelar ---
            page.click('.seg [data-tab-seg="transferencias"]')
            page.wait_for_timeout(500)
            check("transferencias vacio inicial", page.locator("#trfList .empty").count() == 1)
            page.click("#btnNewTransfer")
            page.wait_for_timeout(300)
            check("modal de transferencia multi-linea abre en borrador",
                  page.locator("#ivTransferForm").count() == 1
                  and page.locator("#ivTransferLines [data-tl-row]").count() == 1)
            page.select_option('#ivTransferForm [name="origin_warehouse_id"]', wh1)
            page.select_option('#ivTransferForm [name="destination_warehouse_id"]', wh2)
            page.fill('#ivTransferForm [name="reason"]', "reposicion norte")
            _row1 = page.locator("#ivTransferLines [data-tl-row]").nth(0)
            _row1.locator(".iv-tl-variant").select_option(var_h)
            _row1.locator(".iv-tl-qty").fill("1.5")
            _row1.locator(".iv-tl-oloc").select_option(locs["a"])
            _row1.locator(".iv-tl-dloc").select_option(locs["n"])
            page.click("#btnIvAddTransferLine")
            page.wait_for_timeout(100)
            _row2 = page.locator("#ivTransferLines [data-tl-row]").nth(1)
            _row2.locator(".iv-tl-variant").select_option(var_a)
            _row2.locator(".iv-tl-qty").fill("1")
            _row2.locator(".iv-tl-oloc").select_option(locs["b"])
            _row2.locator(".iv-tl-dloc").select_option(locs["n"])
            page.click('[data-form-save]:visible')
            page.wait_for_timeout(900)
            check("transferencia nace como borrador con 2 lineas",
                  page.locator("#ivTransferForm").count() == 0
                  and page.locator("#trfList .item.compact.iv-trf-item").count() == 1
                  and "Borrador" in page.locator("#trfList").inner_text()
                  and "2 línea(s)" in page.locator("#trfList").inner_text()
                  and "Almacén Norte" in page.locator("#trfList").inner_text(), page.locator("#trfList").inner_text()[:320])
            page.locator("#trfList [data-trf-open]").first.click()
            page.wait_for_timeout(500)
            _dlg = page.locator('.dialog[role="dialog"]')
            check("detalle de borrador muestra lineas y ubicaciones",
                  _dlg.count() == 1 and "Borrador" in _dlg.inner_text()
                  and "Ubicación A" in _dlg.inner_text() and "Ubicación Norte" in _dlg.inner_text()
                  and "1.5" in _dlg.inner_text() and "Aceite" in _dlg.inner_text(), _dlg.inner_text()[:320])
            page.keyboard.press("Escape")
            page.wait_for_timeout(200)
            # confirmar desde el menu contextual
            page.locator("#trfList [data-trf-menu]").first.click()
            page.wait_for_timeout(200)
            page.locator(".popover .menu-item", has_text="Confirmar transferencia").click()
            page.wait_for_timeout(250)
            page.click('.dialog-backdrop [data-dlg="ok"]')
            page.wait_for_timeout(900)
            check("confirmar transferencia actualiza estado a Confirmada",
                  "Confirmada" in page.locator("#trfList").inner_text()
                  and "Borrador" not in page.locator("#trfList").inner_text(), page.locator("#trfList").inner_text()[:250])
            page.locator("#trfList [data-trf-open]").first.click()
            page.wait_for_timeout(500)
            _dlg = page.locator('.dialog[role="dialog"]')
            check("detalle confirmado muestra movimientos de salida y entrada enlazados",
                  "Confirmada" in _dlg.inner_text() and "Salida" in _dlg.inner_text()
                  and "Entrada" in _dlg.inner_text()
                  and "Transferencia confirmada e inmutable" in _dlg.inner_text(), _dlg.inner_text()[:320])
            page.keyboard.press("Escape")
            page.wait_for_timeout(200)
            # borrador sin stock suficiente: confirmar falla y se cancela
            page.click("#btnNewTransfer")
            page.wait_for_timeout(250)
            page.select_option('#ivTransferForm [name="origin_warehouse_id"]', wh2)
            page.select_option('#ivTransferForm [name="destination_warehouse_id"]', wh1)
            page.fill('#ivTransferForm [name="reason"]', "sin stock")
            _r = page.locator("#ivTransferLines [data-tl-row]").nth(0)
            _r.locator(".iv-tl-variant").select_option(var_h)
            _r.locator(".iv-tl-qty").fill("50")
            _r.locator(".iv-tl-oloc").select_option(locs["n"])
            _r.locator(".iv-tl-dloc").select_option(locs["a"])
            page.click('[data-form-save]:visible')
            page.wait_for_timeout(850)
            _draft_row = page.locator("#trfList .item.compact.iv-trf-item", has_text="Borrador").first
            _draft_row.locator("[data-trf-menu]").click()
            page.wait_for_timeout(200)
            page.locator(".popover .menu-item", has_text="Confirmar transferencia").click()
            page.wait_for_timeout(250)
            page.click('.dialog-backdrop [data-dlg="ok"]')
            page.wait_for_timeout(850)
            check("confirmar transferencia sin stock muestra error y conserva borrador",
                  "insuficiente" in page.locator("#toast").inner_text().lower()
                  and page.locator("#trfList .item.compact.iv-trf-item", has_text="Borrador").count() == 1,
                  (page.locator("#toast").inner_text(), page.locator("#trfList").inner_text()[:220]))
            _draft_row = page.locator("#trfList .item.compact.iv-trf-item", has_text="Borrador").first
            _draft_row.locator("[data-trf-menu]").click()
            page.wait_for_timeout(200)
            page.locator(".popover .menu-item", has_text="Cancelar transferencia").click()
            page.wait_for_timeout(250)
            page.click('.dialog-backdrop [data-dlg="ok"]')
            page.wait_for_timeout(750)
            check("cancelar borrador queda Cancelada sin movimientos",
                  "Cancelada" in page.locator("#trfList").inner_text()
                  and page.locator("#trfList .item.compact.iv-trf-item").count() == 2,
                  page.locator("#trfList").inner_text()[:260])

            # --- reservas: crear, liberar, consumir ---
            page.click('.seg [data-tab-seg="reservas"]')
            page.wait_for_timeout(450)
            check("reservas vacio inicial", page.locator("#resList .empty").count() == 1)
            page.click("#btnNewReservation")
            page.wait_for_timeout(200)
            page.select_option('#ivReservationForm [name="variant_id"]', var_h)
            page.select_option('#ivReservationForm [name="warehouse_id"]', wh1)
            page.select_option('#ivReservationForm [name="location_id"]', locs["a"])
            page.fill('#ivReservationForm [name="quantity"]', "1")
            page.fill('#ivReservationForm [name="reason"]', "apartado 1")
            page.click('[data-form-save]:visible')
            page.wait_for_timeout(850)
            check("reserva creada y listada activa con menu",
                  page.locator("#ivReservationForm").count() == 0
                  and page.locator("#resList .item.compact.iv-res-item").count() == 1
                  and "Activa" in page.locator("#resList").inner_text()
                  and page.locator("#resList [data-res-menu] svg circle").count() == 3
                  and "Ubicación A" in page.locator("#resList").inner_text(),
                  page.locator("#resList").inner_text()[:250])
            # liberar via menu
            page.locator("#resList [data-res-menu]").first.click()
            page.wait_for_timeout(200)
            page.locator(".popover .menu-item", has_text="Liberar reserva").click()
            page.wait_for_timeout(250)
            page.click('.dialog-backdrop [data-dlg="ok"]')
            page.wait_for_timeout(750)
            check("liberar reserva actualiza estado a Liberada",
                  page.locator("#resList .item.compact.iv-res-item").count() == 1
                  and "Liberada" in page.locator("#resList").inner_text(), page.locator("#resList").inner_text()[:250])
            # segunda reserva para consumir
            page.click("#btnNewReservation")
            page.wait_for_timeout(200)
            page.select_option('#ivReservationForm [name="variant_id"]', var_h)
            page.select_option('#ivReservationForm [name="warehouse_id"]', wh1)
            page.select_option('#ivReservationForm [name="location_id"]', locs["a"])
            page.fill('#ivReservationForm [name="quantity"]', "1.5")
            page.fill('#ivReservationForm [name="reason"]', "apartado 2")
            page.click('[data-form-save]:visible')
            page.wait_for_timeout(800)
            # verificar en existencias que el disponible bajo (fisico intacto)
            page.click('.seg [data-tab-seg="existencias"]')
            page.wait_for_timeout(500)
            _harina_card = page.locator("#balList .item.compact.iv-bal-item", has_text="Harina").filter(has_text="Almacén principal").first
            check("reserva activa reduce disponible sin alterar existencia fisica",
                  "6" in _harina_card.locator(".iv-qty").inner_text()
                  and "Reservado 1.5" in _harina_card.inner_text(), _harina_card.inner_text())
            # una salida que consumiria la reserva activa se rechaza desde la UI
            page.click("#btnBalNewMovement")
            page.wait_for_timeout(250)
            page.select_option('#ivMovementForm [name="movement_type"]', "out")
            page.select_option('#ivMovementForm [name="variant_id"]', var_h)
            page.select_option('#ivMovementForm [name="warehouse_id"]', wh1)
            page.select_option('#ivMovementForm [name="location_id"]', locs["a"])
            page.fill('#ivMovementForm [name="quantity"]', "5")
            page.click('[data-form-save]:visible')
            page.wait_for_timeout(500)
            _rerr = page.locator('#ivMovementForm [data-form-err]')
            check("salida que consumiria reserva activa muestra error inline (insufficient_available)",
                  page.locator("#ivMovementForm").is_visible() and _rerr.is_visible()
                  and ("reserva" in _rerr.inner_text().lower() or "disponible" in _rerr.inner_text().lower()),
                  _rerr.inner_text() if _rerr.count() else "sin error")
            page.click('#ivMovementForm [data-form-cancel]')
            page.wait_for_timeout(200)
            page.click('.seg [data-tab-seg="reservas"]')
            page.wait_for_timeout(450)
            _active = page.locator("#resList .item.compact.iv-res-item", has_text="apartado 2").first
            _active.locator("[data-res-menu]").click()
            page.wait_for_timeout(200)
            page.locator(".popover .menu-item", has_text="Consumir reserva").click()
            page.wait_for_timeout(250)
            page.click('.dialog-backdrop [data-dlg="ok"]')
            page.wait_for_timeout(850)
            check("consumir reserva actualiza estado y lista consumida",
                  "Consumida" in page.locator("#resList").inner_text()
                  and page.locator("#resList .item.compact.iv-res-item").count() == 2,
                  page.locator("#resList").inner_text()[:250])

            # --- conteos: borrador, cerrar con motivo, ajuste, cancelar ---
            page.click('.seg [data-tab-seg="conteos"]')
            page.wait_for_timeout(450)
            check("conteos vacio inicial", page.locator("#cntList .empty").count() == 1)
            page.click("#btnNewCount")
            page.wait_for_timeout(300)
            check("modal de conteo abre con una linea inicial",
                  page.locator("#ivCountForm").count() == 1
                  and page.locator("#ivCountLines [data-cl-row]").count() == 1)
            page.select_option('#ivCountForm [name="warehouse_id"]', wh1)
            page.fill('#ivCountForm [name="note"]', "conteo UI")
            # primera linea Harina en Ubicación A contada 5 (saldo 4.5 -> +0.5)
            _r0 = page.locator("#ivCountLines [data-cl-row]").nth(0)
            _r0.locator(".iv-cl-variant").select_option(var_h)
            _r0.locator(".iv-cl-loc").select_option(locs["a"])
            _r0.locator(".iv-cl-qty").fill("5")
            page.click("#btnIvAddCountLine")
            page.wait_for_timeout(100)
            rows = page.locator("#ivCountLines [data-cl-row]")
            rows.nth(1).locator(".iv-cl-variant").select_option(var_a)
            rows.nth(1).locator(".iv-cl-loc").select_option(locs["b"])
            rows.nth(1).locator(".iv-cl-qty").fill("4")
            page.click('[data-form-save]:visible')
            page.wait_for_timeout(850)
            check("conteo borrador creado y listado con 2 lineas",
                  page.locator("#ivCountForm").count() == 0
                  and page.locator("#cntList .item.compact.iv-cnt-item").count() == 1
                  and "Borrador" in page.locator("#cntList").inner_text()
                  and "2 línea(s)" in page.locator("#cntList").inner_text(), page.locator("#cntList").inner_text()[:250])
            # abrir detalle y cerrar desde menu
            page.locator("#cntList [data-cnt-menu]").first.click()
            page.wait_for_timeout(200)
            page.locator(".popover .menu-item", has_text="Cerrar conteo").click()
            page.wait_for_timeout(250)
            check("modal de cierre exige motivo", page.locator("#ivCountCloseForm").count() == 1)
            page.fill('#ivCountCloseForm [name="reason"]', "conteo fisico UI")
            page.click('[data-form-save]:visible')
            page.wait_for_timeout(900)
            check("conteo cerrado con 1 ajuste y estado Cerrado",
                  page.locator("#ivCountCloseForm").count() == 0
                  and "Cerrado" in page.locator("#cntList").inner_text()
                  and "Conteo cerrado. Ajustes generados: 1" in page.locator("#toast").inner_text(),
                  (page.locator("#toast").inner_text(), page.locator("#cntList").inner_text()[:200]))
            # el saldo de Harina wh1 debe ser ahora 5
            page.click('.seg [data-tab-seg="existencias"]')
            page.wait_for_timeout(500)
            _harina_card = page.locator("#balList .item.compact.iv-bal-item", has_text="Harina").filter(has_text="Almacén principal").first
            check("ajuste de conteo actualiza la existencia a 5",
                  _harina_card.locator(".iv-qty").inner_text().strip() == "5 UND",
                  _harina_card.locator(".iv-qty").inner_text())
            # crear otro conteo y cancelarlo
            page.click('.seg [data-tab-seg="conteos"]')
            page.wait_for_timeout(450)
            page.click("#btnNewCount")
            page.wait_for_timeout(250)
            page.select_option('#ivCountForm [name="warehouse_id"]', wh1)
            page.select_option('#ivCountLines [data-cl-row] .iv-cl-variant', var_a)
            page.select_option('#ivCountLines [data-cl-row] .iv-cl-loc', locs["b"])
            page.fill('#ivCountLines [data-cl-row] .iv-cl-qty', "0")
            page.click('[data-form-save]:visible')
            page.wait_for_timeout(750)
            page.locator("#cntList .item.compact.iv-cnt-item", has_text="Borrador").first.locator("[data-cnt-menu]").click()
            page.wait_for_timeout(200)
            page.locator(".popover .menu-item", has_text="Cancelar conteo").click()
            page.wait_for_timeout(250)
            page.fill('#ivCountCancelForm [name="reason"]', "duplicado UI")
            page.click('[data-form-save]:visible')
            page.wait_for_timeout(750)
            check("cancelar conteo sin movimientos queda Cancelado",
                  "Cancelado" in page.locator("#cntList").inner_text()
                  and page.locator("#cntList .item.compact.iv-cnt-item").count() == 2,
                  page.locator("#cntList").inner_text()[:240])

            # --- conteo desactualizado: rechazo y reconciliacion en UI ---
            s, j = req(admin, "POST", "/erp/api/inventory/counts",
                       {"warehouse_id": wh1, "note": "conteo stale UI",
                        "lines": [{"variant_id": var_h, "location_id": locs["a"], "counted_quantity": "5"}]})
            cnt_stale = _id(j, "count")
            s, j = req(admin, "POST", "/erp/api/inventory/movements",
                       {"variant_id": var_h, "warehouse_id": wh1, "location_id": locs["a"],
                        "movement_type": "in", "quantity": "1", "reason": "posterior al conteo"})
            check("conteo stale: movimiento posterior creado mientras el conteo esta abierto",
                  bool(cnt_stale) and s == 201, (cnt_stale, s, j))
            page.click('.seg [data-tab-seg="existencias"]')
            page.wait_for_timeout(350)
            page.click('.seg [data-tab-seg="conteos"]')
            page.wait_for_timeout(500)
            _stale_card = page.locator("#cntList .item.compact.iv-cnt-item", has_text="Borrador").first
            _stale_card.locator("[data-cnt-menu]").click()
            page.wait_for_timeout(200)
            page.locator(".popover .menu-item", has_text="Cerrar conteo").click()
            page.wait_for_timeout(250)
            page.fill('#ivCountCloseForm [name="reason"]', "intento con conteo viejo")
            page.click('[data-form-save]:visible')
            page.wait_for_timeout(650)
            _err = page.locator('#ivCountCloseForm [data-form-err]')
            check("conteo stale: cierre rechazado inline con movimientos posteriores",
                  page.locator("#ivCountCloseForm").is_visible() and _err.is_visible()
                  and "desactualizado" in _err.inner_text().lower(),
                  _err.inner_text() if _err.count() else "sin error")
            page.click('#ivCountCloseForm [data-form-cancel]')
            page.wait_for_timeout(200)
            # reconciliar editando el borrador y guardando (recaptura referencia actual = 6)
            _stale_card = page.locator("#cntList .item.compact.iv-cnt-item", has_text="Borrador").first
            _stale_card.locator("[data-cnt-menu]").click()
            page.wait_for_timeout(200)
            page.locator(".popover .menu-item", has_text="Editar borrador").click()
            page.wait_for_timeout(350)
            _cr = page.locator("#ivCountLines [data-cl-row]").nth(0)
            _cr.locator(".iv-cl-qty").fill("6")
            page.click('[data-form-save]:visible')
            page.wait_for_timeout(750)
            check("conteo stale: borrador reconciliado guarda nueva referencia",
                  page.locator("#ivCountForm").count() == 0
                  and "Borrador" in page.locator("#cntList").inner_text())
            _stale_card = page.locator("#cntList .item.compact.iv-cnt-item", has_text="Borrador").first
            _stale_card.locator("[data-cnt-menu]").click()
            page.wait_for_timeout(200)
            page.locator(".popover .menu-item", has_text="Cerrar conteo").click()
            page.wait_for_timeout(250)
            page.fill('#ivCountCloseForm [name="reason"]', "conteo reconciliado")
            page.click('[data-form-save]:visible')
            page.wait_for_timeout(850)
            check("conteo stale: tras reconciliar cierra sin ajustes (contado = saldo actual 6)",
                  page.locator("#ivCountCloseForm").count() == 0
                  and "Conteo cerrado. Ajustes generados: 0" in page.locator("#toast").inner_text(),
                  page.locator("#toast").inner_text())

            # --- configuracion de inventario negativo en UI ---
            page.click('.seg [data-tab-seg="existencias"]')
            page.wait_for_timeout(400)
            check("configuracion de inventario: boton admin visible", page.locator("#btnInvSettings").is_visible())
            page.click("#btnInvSettings")
            page.wait_for_timeout(300)
            _cb = page.locator('#ivSettingsForm [name="allow_negative_inventory"]')
            check("configuracion inventario: modal con politica desactivada por defecto",
                  page.locator("#ivSettingsForm").count() == 1 and not _cb.is_checked())
            _cb.check()
            page.click('#ivSettingsForm [data-form-save]:visible')
            page.wait_for_timeout(650)
            s, j = req(admin, "GET", "/erp/api/inventory/settings")
            check("configuracion inventario: activar desde UI persiste en el tenant",
                  s == 200 and j.get("allow_negative_inventory") is True
                  and "guardada" in page.locator("#toast").inner_text().lower(), (s, j, page.locator("#toast").inner_text()))
            page.click("#btnInvSettings")
            page.wait_for_timeout(300)
            _cb = page.locator('#ivSettingsForm [name="allow_negative_inventory"]')
            check("configuracion inventario: reabre reflejando valor activo", _cb.is_checked())
            _cb.uncheck()
            page.click('#ivSettingsForm [data-form-save]:visible')
            page.wait_for_timeout(650)
            s, j = req(admin, "GET", "/erp/api/inventory/settings")
            check("configuracion inventario: desactivar desde UI restaura false",
                  s == 200 and j.get("allow_negative_inventory") is False, (s, j))

            # --- responsive + mobile tabbar ---
            for w in (320, 390, 768, 1280):
                page.set_viewport_size({"width": w, "height": 900})
                page.wait_for_timeout(200)
                ok_w = page.evaluate("Math.max(document.documentElement.scrollWidth, document.body.scrollWidth) <= window.innerWidth + 1")
                check("responsive %d px sin desbordamiento horizontal" % w, ok_w,
                      page.evaluate("[document.documentElement.scrollWidth, document.body.scrollWidth, window.innerWidth]"))
            page.set_viewport_size({"width": 390, "height": 844})
            page.wait_for_timeout(200)
            check("movil: seg oculto y tabbar con 5 secciones visible",
                  not page.locator('.seg [data-tab-seg="existencias"]').is_visible()
                  and page.locator("#moduleTabbar").is_visible()
                  and page.locator("#moduleTabbar [data-mtab]").count() == 5,
                  page.locator("#moduleTabbar").inner_text())
            page.click('#moduleTabbar [data-mtab="movimientos"]')
            page.wait_for_timeout(500)
            check("movil: tabbar cambia a panel movimientos", page.locator("#ivPanelMovimientos").is_visible())
            page.set_viewport_size({"width": 1280, "height": 900})
            page.wait_for_timeout(200)

            # --- estado error / reintento ---
            _fail = {"on": True}

            def _fail_bal(route):
                if _fail["on"]:
                    route.fulfill(status=500, content_type="application/json", body='{"error":"fallo simulado"}')
                else:
                    route.continue_()

            page.route("**/erp/api/inventory/balances*", _fail_bal)
            page.reload(wait_until="networkidle")
            page.wait_for_timeout(550)
            banner = page.locator("#balBanner")
            check("error de carga muestra banner con Reintentar",
                  banner.is_visible() and banner.locator("[data-retry]").count() == 1
                  and "fallo simulado" in banner.inner_text(), banner.inner_text() if banner.count() else "sin banner")
            _fail["on"] = False
            page.unroute("**/erp/api/inventory/balances*")
            banner.locator("[data-retry]").click()
            page.wait_for_timeout(600)
            check("Reintentar recupera el listado de existencias",
                  page.locator("#balList .item.compact").count() >= 3
                  and not page.locator("#balBanner").is_visible(),
                  page.locator("#balList").inner_text()[:160])

            # --- miembro con acceso: ve y puede operar; sin acceso: vacio sin botones ---
            ctx_m = browser.new_context(viewport={"width": 390, "height": 844}, service_workers="block")
            ctx_m.request.post(B + "/api/login", data={"username": "member@inv.test", "password": "member123"},
                               headers={"X-ERP-Request": "1"})
            pm = ctx_m.new_page()
            errs_m = []
            pm.on("pageerror", lambda e: errs_m.append(str(e)[:200]))
            pm.goto(B + "/modules/inventario/", wait_until="networkidle")
            pm.wait_for_timeout(550)
            check("member con acceso ve existencias y botones operativos",
                  pm.locator("#balList .item.compact").count() >= 3
                  and pm.locator("#btnBalNewMovement").is_visible()
                  and pm.locator(".iv-admin").first.is_hidden()
                  and not errs_m, (errs_m[:2], pm.locator("#balList").inner_text()[:120]))
            check("member no ve acciones administrativas (verificar saldos oculto)",
                  pm.locator("#btnVerifyBalances").is_hidden())
            ctx_m.close()

            ctx_n = browser.new_context(viewport={"width": 1280, "height": 900}, service_workers="block")
            ctx_n.request.post(B + "/api/login", data={"username": "noaccess@inv.test", "password": "member123"},
                               headers={"X-ERP-Request": "1"})
            pn = ctx_n.new_page()
            errs_n = []
            pn.on("pageerror", lambda e: errs_n.append(str(e)[:200]))
            pn.goto(B + "/modules/inventario/", wait_until="networkidle")
            pn.wait_for_timeout(550)
            check("member sin acceso ve estado vacio de almacenes y sin botones de operacion",
                  pn.locator("#balList .empty").count() == 1 and "No tienes acceso" in pn.locator("#balList").inner_text()
                  and pn.locator("#btnBalNewMovement").is_hidden()
                  and pn.locator("#btnNewMovement").is_hidden()
                  and not errs_n, (errs_n[:2], pn.locator("#balList").inner_text()[:160]))
            ctx_n.close()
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
