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


A11Y_JS = r"""
() => {
  const root = document.getElementById('frameRoot') || document.body;
  const issues = [];
  const visible = (el) => {
    if (!el.getClientRects().length) return false;
    const s = getComputedStyle(el);
    return s.visibility !== 'hidden' && s.display !== 'none' && !el.closest('.hidden') && !el.closest('[aria-hidden="true"]');
  };
  const nameOf = (el) => {
    const a = el.getAttribute('aria-label'); if (a && a.trim()) return a.trim();
    const lb = el.getAttribute('aria-labelledby');
    if (lb) { const t = lb.split(/\s+/).map(id => { const n = document.getElementById(id); return n ? n.textContent.trim() : ''; }).join(' ').trim(); if (t) return t; }
    if (el.labels && el.labels.length) { const t = Array.from(el.labels).map(l => l.textContent.trim()).join(' ').trim(); if (t) return t; }
    const txt = (el.innerText || el.textContent || '').trim(); if (txt) return txt;
    if (el.getAttribute('title')) return el.getAttribute('title').trim();
    if (el.tagName === 'INPUT' && ['submit','button','reset'].includes(el.type)) return el.value || '';
    return '';
  };
  root.querySelectorAll('button, a[href], input:not([type=hidden]), select, textarea, [role="button"], [role="tab"], [role="option"], [role="menuitem"], [tabindex]:not([tabindex="-1"])').forEach(el => {
    if (visible(el) && !nameOf(el)) issues.push({kind:'name', tag: el.tagName, cls: String(el.className||'').slice(0,60)});
  });
  const ids = {}; root.querySelectorAll('[id]').forEach(el => { ids[el.id] = (ids[el.id] || 0) + 1; });
  Object.keys(ids).forEach(id => { if (ids[id] > 1) issues.push({kind:'duplicate-id', id}); });
  root.querySelectorAll('[aria-expanded]').forEach(el => { const v = el.getAttribute('aria-expanded'); if (!['true','false'].includes(v)) issues.push({kind:'aria-expanded', value: v}); });
  root.querySelectorAll('[role="tab"]').forEach(el => { if (!el.hasAttribute('aria-selected')) issues.push({kind:'tab-selected'}); });
  root.querySelectorAll('[role="option"]').forEach(el => { if (!el.hasAttribute('aria-selected')) issues.push({kind:'option-selected'}); });
  root.querySelectorAll('[role="combobox"]').forEach(el => { if (!el.hasAttribute('aria-expanded')) issues.push({kind:'combobox-expanded'}); });
  const parse = (c) => { const m = c.match(/rgba?\(([^)]+)\)/); if (!m) return null; const p = m[1].split(',').map(x => parseFloat(x)); return {r:p[0], g:p[1], b:p[2], a:p.length > 3 ? p[3] : 1}; };
  const lum = (c) => { const f = [c.r,c.g,c.b].map(v => { v/=255; return v <= .03928 ? v/12.92 : Math.pow((v+.055)/1.055,2.4); }); return .2126*f[0]+.7152*f[1]+.0722*f[2]; };
  const ratio = (a,b) => { const l1=lum(a), l2=lum(b); return (Math.max(l1,l2)+.05)/(Math.min(l1,l2)+.05); };
  const bgOf = (el) => {
    const stack = []; let node = el;
    while (node && node.nodeType === 1) {
      const s = getComputedStyle(node);
      if (s.backgroundImage && s.backgroundImage !== 'none') return null;
      const c = parse(s.backgroundColor);
      if (c && c.a > 0) { stack.push(c); if (c.a >= .995) break; }
      node = node.parentElement;
    }
    let base = null;
    if (stack.length && stack[stack.length-1].a >= .995) base = stack.pop();
    else { const b = parse(getComputedStyle(document.body).backgroundColor); base = b && b.a >= .995 ? b : {r:244,g:246,b:245,a:1}; }
    while (stack.length) { const c = stack.pop(); base = {r:c.r*c.a+base.r*(1-c.a), g:c.g*c.a+base.g*(1-c.a), b:c.b*c.a+base.b*(1-c.a), a:1}; }
    return base;
  };
  const seen = new Set();
  root.querySelectorAll('p, span, strong, small, a, button, label, output, li, h1, h2, h3, h4, td, th, dt, dd, code, time, legend, div').forEach(el => {
    if (!visible(el) || (el.closest('button, [role="button"]') && el.tagName !== 'BUTTON')) return;
    if (!Array.from(el.childNodes).some(n => n.nodeType === 3 && n.textContent.trim().length > 1)) return;
    if (el.closest('[disabled], [aria-disabled="true"]')) return;
    const s = getComputedStyle(el); if (parseFloat(s.opacity) < .5) return;
    const fg = parse(s.color), bg = bgOf(el); if (!fg || !bg) return;
    const fg2 = {r:fg.r*fg.a+bg.r*(1-fg.a), g:fg.g*fg.a+bg.g*(1-fg.a), b:fg.b*fg.a+bg.b*(1-fg.a), a:1};
    const r = ratio(fg2, bg), size = parseFloat(s.fontSize), weight = parseInt(s.fontWeight) || 400;
    const need = (size >= 24 || (size >= 18.66 && weight >= 700)) ? 3 : 4.5;
    if (r < need) {
      const key = (el.innerText||'').trim().slice(0,30) + '|' + s.color + '|' + r.toFixed(1);
      if (!seen.has(key)) { seen.add(key); issues.push({kind:'contrast', ratio: Math.round(r*100)/100, need, text:(el.innerText||'').trim().slice(0,40), cls:String(el.className||'').slice(0,50)}); }
    }
  });
  return issues;
}
"""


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
            failed_mounts, a11y_issues = [], []
            for cid in comps:
                page.goto(B + "/ui-kit#c=" + cid, wait_until="domcontentloaded"); page.wait_for_timeout(500)
                fr = [x for x in page.frames if x != page.main_frame][0]
                if fr.locator(".demo-mount, .demo-compare-grid").count() == 0 or fr.locator("[data-lab-error]").count() > 0:
                    failed_mounts.append(cid)
                for issue in fr.evaluate(A11Y_JS):
                    a11y_issues.append({"comp": cid, **issue})
            check("los 40 componentes montan en el frame aislado", not failed_mounts, failed_mounts)
            check("accesibilidad clara: nombres, IDs, ARIA y contraste", not a11y_issues, a11y_issues[:3])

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

            f = open_comp("dates")
            f.locator("[data-from]").focus(); page.keyboard.press("Enter"); page.wait_for_timeout(160)
            check("date picker teclado: Enter abre y enfoca un día", f.locator(".cal-anchor .cal-day[data-day]").count() > 0 and page.frames[1].evaluate("!!document.activeElement.closest('.cal-anchor')"), "foco en calendario")
            page.keyboard.press("Escape"); page.wait_for_timeout(120)
            check("date picker teclado: Escape cierra y devuelve foco", f.locator(".cal-anchor").count() == 0 and page.frames[1].evaluate("document.activeElement.hasAttribute('data-from')"), "foco al input")
            f.locator("[data-from]").click(); page.wait_for_timeout(120)
            f.locator(".cal-anchor [data-day='2026-12-10']").click(); page.wait_for_timeout(100)
            check("date picker: selección actualiza y cierra", f.locator("[data-from]").input_value() == "2026-12-10" and f.locator(".cal-anchor").count() == 0, f.locator("[data-from]").input_value())

            f = open_comp("floating")
            f.locator("[data-menu]").click(); page.wait_for_timeout(150)
            check("dropdown: abre con foco en item", f.locator(".popover [role=menuitem]").count() == 4 and page.frames[1].evaluate("document.activeElement.classList.contains('menu-item')"), "foco en menú")
            page.keyboard.press("Escape"); page.wait_for_timeout(100)
            f.locator("[data-menu]").click(); page.wait_for_timeout(120)
            check("dropdown: tras Escape el mismo ancla vuelve a abrir", f.locator(".popover").count() == 1, f.locator(".popover").count())
            f.locator("[data-menu]").click(); page.wait_for_timeout(100)
            check("dropdown: segundo clic en ancla cierra", f.locator(".popover").count() == 0, f.locator(".popover").count())

            f = open_comp("pagination")
            f.locator("[data-tab='pending']").click(); page.wait_for_timeout(100)
            f.locator("[role='tab'][aria-selected='true']").focus(); page.keyboard.press("ArrowRight"); page.wait_for_timeout(120)
            check("tabs teclado: flecha derecha cambia y enfoca", "Pagados" in f.locator("[role='tab'][aria-selected='true']").inner_text() and page.frames[1].evaluate("document.activeElement.getAttribute('role') === 'tab'"), f.locator("[role='tab'][aria-selected='true']").inner_text())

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
            # Bottom sheet con barra fija inferior (patron de formulario de cotizacion)
            f.locator("[data-sheet-footer]").click(); page.wait_for_timeout(240)
            check("bottom sheet pie fijo: abre con cabecera, cuerpo desplazable y barra inferior fija",
                  f.locator("#demo-lab-sheet-footer:not(.hidden) .sheet.has-footer").count() == 1
                  and f.locator("#demo-lab-sheet-footer .sheet-footer[role=group]").count() == 1
                  and f.locator("#demo-lab-sheet-footer .sheet-footer button").count() == 2
                  and f.locator("#demo-lab-sheet-footer .sheet-footer [data-sheet-footer-cancel]").inner_text() == "Cancelar"
                  and f.locator("#demo-lab-sheet-footer .sheet-footer [data-sheet-footer-save]").inner_text() == "Guardar",
                  f.locator("#demo-lab-sheet-footer .sheet").inner_text()[:220])
            _sfoot = f.locator("#demo-lab-sheet-footer .sheet-footer").bounding_box()
            _sbody = f.locator("#demo-lab-sheet-footer .sheet-body")
            _sscroll = _sbody.evaluate("(el) => { el.scrollTop = el.scrollHeight; return {sh: el.scrollHeight, ch: el.clientHeight, top: el.scrollTop}; }")
            page.wait_for_timeout(120)
            _sfoot2 = f.locator("#demo-lab-sheet-footer .sheet-footer").bounding_box()
            check("bottom sheet pie fijo: el cuerpo se desplaza y la barra inferior permanece fija",
                  _sscroll["sh"] > _sscroll["ch"] and _sscroll["top"] > 0
                  and abs((_sfoot or {}).get("y", 0) - (_sfoot2 or {}).get("y", 0)) < 2
                  and f.locator("#demo-lab-sheet-footer .sheet-footer").is_visible(),
                  (_sscroll, _sfoot, _sfoot2))
            f.locator('#demo-lab-sheet-footer [name="sheet_name"]').fill("")
            f.locator("#demo-lab-sheet-footer [data-sheet-footer-save]").click(); page.wait_for_timeout(140)
            check("bottom sheet pie fijo: Guardar valida sin cerrar ni perder datos",
                  f.locator("#demo-lab-sheet-footer:not(.hidden)").count() == 1
                  and f.locator("#demo-lab-sheet-footer [data-sheet-footer-error]").is_visible()
                  and "obligatorio" in f.locator("#demo-lab-sheet-footer [data-sheet-footer-error]").inner_text()
                  and f.locator('#demo-lab-sheet-footer [name="sheet_name"]').input_value() == "",
                  f.locator("#demo-lab-sheet-footer [data-sheet-footer-error]").inner_text() if f.locator("#demo-lab-sheet-footer [data-sheet-footer-error]").count() else "sin error")
            f.locator('#demo-lab-sheet-footer [name="sheet_name"]').fill("Registro bottom sheet demo")
            f.locator("#demo-lab-sheet-footer [data-sheet-footer-save]").click(); page.wait_for_timeout(200)
            check("bottom sheet pie fijo: Guardar cierra y devuelve resultado",
                  f.locator("#demo-lab-sheet-footer.hidden").count() == 1
                  and "Bottom sheet guardado: Registro bottom sheet demo" in f.locator(".demo-output").inner_text(),
                  f.locator(".demo-output").inner_text())
            f.locator("[data-sheet-footer]").click(); page.wait_for_timeout(180)
            f.locator("#demo-lab-sheet-footer [data-sheet-footer-cancel]").click(); page.wait_for_timeout(180)
            check("bottom sheet pie fijo: Cancelar cierra sin guardar",
                  f.locator("#demo-lab-sheet-footer.hidden").count() == 1
                  and "cancelado" in f.locator(".demo-output").inner_text().lower(),
                  f.locator(".demo-output").inner_text())
            f.locator("[data-sheet-footer]").click(); page.wait_for_timeout(180)
            page.keyboard.press("Escape"); page.wait_for_timeout(180)
            check("bottom sheet pie fijo: Escape cierra y devuelve foco al disparador",
                  f.locator("#demo-lab-sheet-footer.hidden").count() == 1
                  and page.frames[1].evaluate("document.activeElement.hasAttribute('data-sheet-footer')"),
                  page.frames[1].evaluate("document.activeElement.outerHTML.slice(0,120)"))
            f.locator("[data-left]").click(); page.wait_for_timeout(150)
            check("drawer no modal: no bloquea scroll", not page.frames[1].evaluate("document.body.classList.contains('erp-modal-open')"), "modal-open")
            page.keyboard.press("Escape"); page.wait_for_timeout(100)
            f.locator("[data-right]").click(); page.wait_for_timeout(150)
            check("drawer modal: bloquea y atrapa", page.frames[1].evaluate("document.body.classList.contains('erp-modal-open')"), "sin modal")
            page.keyboard.press("Escape"); page.wait_for_timeout(120)
            # Drawer modal con barra fija inferior (patron de formulario de cotizacion)
            f.locator("[data-right-footer]").click(); page.wait_for_timeout(220)
            check("drawer pie fijo: abre modal con cabecera, cuerpo y barra inferior fija de acciones",
                  f.locator(".drawer.has-footer").count() == 1
                  and f.locator(".drawer.has-footer .drawer-footer[role=group]").count() == 1
                  and f.locator(".drawer.has-footer [data-drawer-action]").count() == 2
                  and f.locator(".drawer-footer [data-drawer-action]").nth(0).inner_text() == "Cancelar"
                  and f.locator(".drawer-footer [data-drawer-action]").nth(1).inner_text() == "Guardar",
                  f.locator(".drawer.has-footer").inner_text()[:220])
            _foot = f.locator(".drawer.has-footer .drawer-footer").bounding_box()
            _body = f.locator(".drawer.has-footer .drawer-body")
            _scrollable = _body.evaluate("(el) => { el.scrollTop = el.scrollHeight; return {sh: el.scrollHeight, ch: el.clientHeight, top: el.scrollTop}; }")
            page.wait_for_timeout(120)
            _foot2 = f.locator(".drawer.has-footer .drawer-footer").bounding_box()
            check("drawer pie fijo: el cuerpo se desplaza y la barra inferior permanece fija",
                  _scrollable["sh"] > _scrollable["ch"] and _scrollable["top"] > 0
                  and abs((_foot or {}).get("y", 0) - (_foot2 or {}).get("y", 0)) < 2
                  and f.locator(".drawer-footer").is_visible(),
                  (_scrollable, _foot, _foot2))
            f.locator('.drawer.has-footer [name="drawer_name"]').fill("")
            f.locator('.drawer-footer [data-drawer-action="1"]').click(); page.wait_for_timeout(150)
            check("drawer pie fijo: Guardar valida sin cerrar ni perder datos",
                  f.locator(".drawer.has-footer").count() == 1
                  and f.locator("[data-drawer-error]").is_visible()
                  and "obligatorio" in f.locator("[data-drawer-error]").inner_text()
                  and f.locator('.drawer.has-footer [name="drawer_name"]').input_value() == "",
                  f.locator("[data-drawer-error]").inner_text() if f.locator("[data-drawer-error]").count() else "sin error")
            f.locator('.drawer.has-footer [name="drawer_name"]').fill("Registro guardado demo")
            f.locator('.drawer-footer [data-drawer-action="1"]').click(); page.wait_for_timeout(180)
            check("drawer pie fijo: Guardar cierra y devuelve resultado",
                  f.locator(".drawer.has-footer").count() == 0
                  and "Drawer guardado: Registro guardado demo" in f.locator(".demo-output").inner_text(),
                  f.locator(".demo-output").inner_text())
            f.locator("[data-right-footer]").click(); page.wait_for_timeout(180)
            f.locator('.drawer-footer [data-drawer-action="0"]').click(); page.wait_for_timeout(150)
            check("drawer pie fijo: Cancelar cierra sin guardar",
                  f.locator(".drawer.has-footer").count() == 0
                  and "cancelado" in f.locator(".demo-output").inner_text().lower(),
                  f.locator(".demo-output").inner_text())
            f.locator("[data-right-footer]").click(); page.wait_for_timeout(180)
            page.keyboard.press("Escape"); page.wait_for_timeout(180)
            check("drawer pie fijo: Escape cierra y devuelve foco al disparador",
                  f.locator(".drawer.has-footer").count() == 0
                  and page.frames[1].evaluate("document.activeElement.hasAttribute('data-right-footer')"),
                  page.frames[1].evaluate("document.activeElement.outerHTML.slice(0,120)"))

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

            # Accesibilidad en modo oscuro para las familias con color semántico/estado
            dc = browser.new_context(viewport={"width": 1280, "height": 900}, color_scheme="dark", service_workers="block")
            dc.request.post(B + "/api/login", data={"username": "admin@ui.test", "password": "admin12345"}, headers={"X-ERP-Request": "1"})
            dp = dc.new_page()
            dark_issues = []
            for cid in ("button", "text", "choices", "feedback", "chips", "icons", "states", "actions", "picker", "floating"):
                dp.goto(B + "/ui-kit#c=" + cid, wait_until="domcontentloaded"); dp.wait_for_timeout(480)
                dfr = [x for x in dp.frames if x != dp.main_frame][0]
                for issue in dfr.evaluate(A11Y_JS):
                    dark_issues.append({"comp": cid, **issue})
            check("accesibilidad oscura: contraste y ARIA", not dark_issues, dark_issues[:3])
            dc.close()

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
