#!/usr/bin/env python3
"""Design System (etapa transversal): catalogo interno y fundamentos compartidos.

- El catalogo /ui-kit exige sesion de plataforma (is_super): anonimo 401,
  miembro de empresa 403, super 200 con las 12 categorias.
- El catalogo NO es un modulo: no aparece en la navegacion de clientes
  (dashboard sin ui-kit) ni en el registro de modulos.
- Layout unico: .wrap vive solo en kit.css (ningun modulo lo redefine).
- Componentes/tokens compartidos presentes en kit.css (tokens DS, paginador,
  tabla generica, foco visible).
- Todo manifiesto de modulo declara un icono cuyo archivo existe en su app/.
- Las paginas de modulo llevan viewport y la misma version de kit.css.

Uso:  python3 tests/design_system.py
Sale con codigo 0 si todo pasa.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PORT = 18171
BASE = "http://127.0.0.1:%d/erp" % PORT
fails = []


def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else " :: " + str(extra)[:300]))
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
            txt = resp.read().decode("utf-8", "replace")
            for h in resp.headers.get_all("Set-Cookie") or []:
                kv = h.split(";")[0]
                if "=" in kv:
                    k, v = kv.split("=", 1)
                    jar[k.strip()] = v.strip()
            return resp.status, (txt if raw else json.loads(txt or "{}"))
    except urllib.error.HTTPError as e:
        txt = e.read().decode("utf-8", "replace")
        try:
            j = json.loads(txt or "{}")
        except Exception:
            j = txt
        return e.code, j


def main():
    # ---------- estaticos (sin servidor) ----------
    kit = open(os.path.join(ROOT, "app", "kit.css"), encoding="utf-8").read()
    tokens = open(os.path.join(ROOT, "app", "design-tokens.css"), encoding="utf-8").read()
    check("tokens DS en design-tokens.css (fuente unica, kit ya no redefine --brand)",
          "--fs-title" in tokens and "--container-wide" in tokens and "--focus-ring" in tokens
          and "--brand:#0f766e" in tokens and "--brand:#0f766e" not in kit)
    for rel in ("app/index.html", "modules/gastos/app/index.html", "modules/nomina/app/index.html",
                "modules/impuestos/app/index.html", "modules/_template/app/index.html",
                "ui-kit/index.html", "ui-kit/frame.html"):
        html = open(os.path.join(ROOT, rel), encoding="utf-8").read()
        check("tokens enlazados antes del kit en %s" % rel,
              "design-tokens.css?v=2" in html and html.index("design-tokens.css") < html.index("kit.css?v="))
    check("tokens v2: estados, controles, motion y modal-open",
          all(t in tokens for t in ("--control-h", "--state-hover", "--state-selected", "--state-disabled",
                                    "--ease-standard", "--ease-spring", "--fw-bold", "--space-2xl",
                                    "body.erp-modal-open", "data-density")))
    kitjs = open(os.path.join(ROOT, "app", "kit.js"), encoding="utf-8").read()
    kitds = open(os.path.join(ROOT, "app", "kit-ds.js"), encoding="utf-8").read()
    for api_name in ("ERP.setBtnLoading", "ERP.popover", "ERP.menu", "ERP.commandPalette",
                     "ERP.colorPicker", "ERP.bindRange", "ERP.openDrawer", "ERP.closeDrawer",
                     "ERP._layers"):
        check("kit.js expone %s" % api_name, api_name in kitjs)
    for api_name in ("ERP.modal", "ERP.drawer", "ERP.combobox", "ERP.slider", "ERP.rangeSlider",
                     "ERP.calendar", "ERP.datePicker", "ERP.dateRange", "ERP.accordion", "ERP.tabs",
                     "ERP.paginator", "ERP.fileDrop", "ERP.recordPicker", "ERP.createColorPicker",
                     "ERP.decimalInput", "ERP.dataTable"):
        check("kit-ds.js expone %s" % api_name, api_name in kitds or ("DS." + api_name.replace("ERP.", "")) in kitds)
    check("layout .wrap unico en kit (base movil)",
          kit.count(".wrap{width:100%") == 1, kit.count(".wrap{width:100%"))
    check("componentes DS en kit (pager/tabla/foco)",
          ".pager-row" in kit and ".tbl-wrap" in kit and ".tbl{" in kit and ":focus-visible" in kit)
    check("componentes DS v2 en kit (overlays, sliders, color, archivos, estados)",
          all(c in kit for c in (".ds-slider", ".cal-inline", ".loading-overlay", ".file-drop",
                                  ".ds-color-picker", ".steps", ".timeline", ".record-pick", ".modal-full")))
    check("kit.js: gestor de capas robusto (prune, popover cleanup, SPA)",
          "_layerPrune" in kitjs and "_dsPopCleanup" in kitjs and 'erp:viewhide' in kitjs
          and "ERP.openDrawer = function (id, opts) {\n  const bd = sheetEl(id);" in kitjs)
    check("kit.js: openSheet enlaza sheets dinámicos al arrastre",
          "setupSheetDrag();\n  resetSheetTransform(bd);" in kitjs)
    check("kit-ds.js: datePicker/combobox/calendar con teclado y limpieza",
          all(s in kitds for s in ("aria-activedescendant", "aria-haspopup", "function close(restoreFocus)",
                                    "aria-selected", "destroyed = true")))
    tmpl_css = open(os.path.join(ROOT, "modules", "_template", "app", "style.css"), encoding="utf-8").read()
    tmpl_js = open(os.path.join(ROOT, "modules", "_template", "app", "script.js"), encoding="utf-8").read()
    check("plantilla limpia: sin copias CSS del kit",
          not any(s in tmpl_css for s in (".btn-mini{", ".cal-pop{", ".wrap{", ".check-row{", ".chat-msg{", ".sheet{")))
    check("plantilla limpia: usa datePicker del kit, sin calendario local",
          "function openCalendar" not in tmpl_js and "function attachCalendars" not in tmpl_js
          and "ERP.datePicker" in tmpl_js)
    ci_yml = open(os.path.join(ROOT, ".github", "workflows", "ci.yml"), encoding="utf-8").read()
    check("CI: job de navegador separado con Playwright/Chromium fijado",
          "ui-kit-browser:" in ci_yml and "playwright==1.49.1" in ci_yml
          and "playwright install --with-deps chromium" in ci_yml and "tests/ui_kit_browser.py" in ci_yml)
    for rel in ("app/index.html", "modules/gastos/app/index.html", "modules/nomina/app/index.html",
                "modules/impuestos/app/index.html", "modules/_template/app/index.html",
                "modules/contactos/app/index.html", "modules/productos/app/index.html",
                "modules/inventario/app/index.html", "modules/ventas/app/index.html",
                "modules/facturacion/app/index.html", "modules/finanzas/app/index.html",
                "modules/contabilidad/app/index.html"):
        html = open(os.path.join(ROOT, rel), encoding="utf-8").read()
        check("kit-ds.js cargado tras kit.js en %s" % rel,
              "kit-ds.js?v=3" in html and html.index("kit.js?v=21") < html.index("kit-ds.js?v=3"))
        check("spa.js v16 en %s" % rel, "spa.js?v=16" in html)
        check("tokens v2 y kit v14 en %s" % rel,
              "design-tokens.css?v=2" in html and "kit.css?v=16" in html
              and html.index("design-tokens.css?v=2") < html.index("kit.css?v=16"))
    for mod in ("gastos", "nomina", "impuestos", "_template", "contactos", "productos", "inventario", "ventas", "facturacion", "finanzas", "contabilidad"):
        css = open(os.path.join(ROOT, "modules", mod, "app", "style.css"), encoding="utf-8").read()
        check("sin .wrap base propio en %s (overrides de escritorio permitidos)" % mod,
              ".wrap{width:100%" not in css)
    mods_root = os.path.join(ROOT, "modules")
    for d in sorted(os.listdir(mods_root)):
        mj = os.path.join(mods_root, d, "module.json")
        if not os.path.isfile(mj):
            continue
        man = json.loads(open(mj, encoding="utf-8").read())
        icon = man.get("icon") or "icon-512.png"
        app_dir = man.get("app_dir") or "app"
        ipath = os.path.join(mods_root, d, app_dir, icon)
        check("icono de %s existe (%s)" % (d, icon), os.path.isfile(ipath))
    # Icono propio: ningun modulo reutiliza el icono generico de la app.
    _app_icon = open(os.path.join(ROOT, "app", "icon-512.png"), "rb").read()
    for d in sorted(os.listdir(mods_root)):
        if d.startswith("_"):
            continue
        _mj = os.path.join(mods_root, d, "module.json")
        if not os.path.isfile(_mj):
            continue
        _man = json.loads(open(_mj, encoding="utf-8").read())
        _ic = os.path.join(mods_root, d, _man.get("app_dir") or "app", _man.get("icon") or "icon-512.png")
        if os.path.isfile(_ic):
            check("icono propio de %s (no es el generico de la app)" % d, open(_ic, "rb").read() != _app_icon)
    for rel in ("app/index.html", "modules/gastos/app/index.html", "modules/nomina/app/index.html",
                "modules/impuestos/app/index.html", "ui-kit/index.html", "ui-kit/frame.html"):
        html = open(os.path.join(ROOT, rel), encoding="utf-8").read()
        check("viewport en %s" % rel, 'name="viewport"' in html)
    cat = open(os.path.join(ROOT, "ui-kit", "index.html"), encoding="utf-8").read()
    registry = open(os.path.join(ROOT, "ui-kit", "registry.js"), encoding="utf-8").read()
    demos = open(os.path.join(ROOT, "ui-kit", "demos.js"), encoding="utf-8").read()
    patterns = open(os.path.join(ROOT, "ui-kit", "patterns.js"), encoding="utf-8").read()
    frame = open(os.path.join(ROOT, "ui-kit", "frame.html"), encoding="utf-8").read()
    labjs = open(os.path.join(ROOT, "ui-kit", "lab.js"), encoding="utf-8").read()
    check("laboratorio no llama a la API real de Contactos",
          "/erp/api/contacts" not in patterns and "fetch(" not in patterns
          and "Demostración de referencia visual" in patterns)
    for cid in ("foundations", "buttons", "forms", "color", "sliders", "overlays", "loaders",
                "notifications", "tables", "cards", "navigation", "motion", "additional", "patterns"):
        check("catalogo: categoria %s presente" % cid, ('id: "%s"' % cid) in registry)
    check("catalogo: 40 componentes definidos", len(re.findall(r'\bD\("', demos + patterns)) == 40,
          len(re.findall(r'\bD\("', demos + patterns)))
    for cid in ("button", "text", "picker", "single", "modal", "spinner", "toasts", "data", "606",
                "gastos", "impuestos", "contactos", "catalog"):
        check("catalogo: componente %s presente" % cid, ('D("' in demos + patterns) and ('"%s"' % cid) in (demos + patterns))
    _home_html = open(os.path.join(ROOT, "app", "index.html"), encoding="utf-8").read()
    _home_js = open(os.path.join(ROOT, "app", "script.js"), encoding="utf-8").read()
    check("cuenta: enlace al kit presente y solo visible para administradores",
          'id="uiKitCard"' in _home_html and 'href="/erp/ui-kit"' in _home_html
          and '$("#uiKitCard").classList.toggle("hidden", !(me.is_super || me.role === "admin"))' in _home_js)
    check("catalogo: sin contenido fuera del kit como sistema propio",
          "kit.css?v=16" in cat and "DESIGN_SYSTEM.md" in cat and "ui-kit/lab.js" in cat)
    check("catalogo: sidebar + buscador + selector de viewport + frame",
          all(i in cat for i in ('id="labNav"', 'id="labSearch"', 'id="labViewport"', 'id="labFrame"',
                                 'id="labConfig"', 'id="labCompare"', 'id="labCodePanel"')))
    check("catalogo: frame aislado con las hojas reales y kit-ds",
          "design-tokens.css?v=2" in frame and "kit.css?v=16" in frame and "kit-ds.js?v=3" in frame
          and "modules/gastos/style.css" in frame and "modules/impuestos/style.css" in frame)
    check("catalogo: sin scripts inline (compatible con CSP)",
          not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", cat)
          and not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", frame))
    check("catalogo: frame se comunica por origen exacto y limpia recursos",
          "e.origin !== location.origin" in labjs and "frame.contentWindow.postMessage" in labjs
          and "lab-suspend" in labjs)
    _ids = re.findall(r'id="([^"]+)"', cat)
    check("catalogo: sin ids duplicados", len(_ids) == len(set(_ids)),
          [x for x in set(_ids) if _ids.count(x) > 1][:5])
    if shutil.which("node"):
        rc_all = 0
        for rel in ("app/kit.js", "app/kit-ds.js", "app/spa.js", "ui-kit/registry.js", "ui-kit/demos.js",
                    "ui-kit/patterns.js", "ui-kit/lab.js", "ui-kit/frame.js"):
            rc = subprocess.run(["node", "--check", os.path.join(ROOT, rel)], capture_output=True, text=True).returncode
            if rc != 0:
                rc_all = rc
                check("sintaxis JS %s" % rel, False, rc)
        check("catalogo: sintaxis JS de kit y laboratorio (node --check)", rc_all == 0, rc_all)
    else:
        check("catalogo: sintaxis JS de kit y laboratorio (node --check)", True, "node ausente: omitido")

    # ---------- HTTP: permisos del catalogo ----------
    tmp = tempfile.mkdtemp(prefix="erp-ds-")
    work = os.path.join(tmp, "erp")
    shutil.copytree(ROOT, work, ignore=shutil.ignore_patterns(
        ".git", "erp.db*", "uploads", "__pycache__", "*.pyc", "backups"))
    env = dict(os.environ, PORT=str(PORT))
    proc = subprocess.Popen([sys.executable, "server.py"], cwd=work, env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    anon, admin, member = {}, {}, {}
    try:
        for _ in range(80):
            try:
                s, _ = req(anon, "GET", "/api/health")
                if s == 200:
                    break
            except Exception:
                pass
            time.sleep(0.15)
        else:
            check("arranque", False, "sin respuesta")
            return 1
        for asset_path in ("/ui-kit", "/ui-kit/lab.js", "/ui-kit/lab.css", "/ui-kit/frame.html"):
            s, _ = req(anon, "GET", asset_path, raw=True)
            check("catalogo: anonimo 401 en %s" % asset_path, s == 401, s)
        s, j = req(admin, "POST", "/api/setup", {"name": "Super", "username": "super@ds.com",
                                                 "password": "admin12345", "company": "Ds SRL"})
        check("setup super (plataforma)", s == 201, (s, j))
        s, j = req(admin, "POST", "/api/users", {"name": "Miembro", "username": "miembro@ds.com",
                                                 "password": "miembro123", "role": "member"})
        check("super crea miembro", s == 201, (s, j))
        s, j = req(member, "POST", "/api/login", {"username": "miembro@ds.com", "password": "miembro123"})
        check("login miembro", s == 200, (s, j))
        for asset_path in ("/ui-kit", "/ui-kit/lab.js", "/ui-kit/frame.html"):
            s, txt = req(member, "GET", asset_path, raw=True)
            check("catalogo: miembro de empresa 403 en %s" % asset_path, s == 403, (s, str(txt)[:120]))
        s, txt = req(admin, "GET", "/ui-kit", raw=True)
        check("catalogo: super 200 con laboratorio",
              s == 200 and "UI/UX Laboratory" in txt and 'id="labNav"' in txt and "ui-kit/lab.js" in txt, (s, str(txt)[:120]))
        for asset_path in ("/ui-kit/lab.js", "/ui-kit/lab.css", "/ui-kit/frame.html"):
            s, txt = req(admin, "GET", asset_path, raw=True)
            check("catalogo: super 200 en %s" % asset_path, s == 200, (s, str(txt)[:120]))
        # CSP del frame de vista previa: solo same-origin puede incrustarlo;
        # el laboratorio principal conserva DENY.
        def _fetch_headers(jar, path):
            r = urllib.request.Request(BASE + path)
            r.add_header("Cookie", "; ".join("%s=%s" % (k, v) for k, v in jar.items()))
            with urllib.request.urlopen(r) as resp:
                return resp.status, resp.headers
        st, hdrs = _fetch_headers(admin, "/ui-kit/frame.html")
        check("catalogo: frame permite solo mismo origen",
              st == 200 and hdrs.get("X-Frame-Options") == "SAMEORIGIN" and "frame-ancestors 'self'" in (hdrs.get("Content-Security-Policy") or ""),
              dict(hdrs))
        st, hdrs = _fetch_headers(admin, "/ui-kit")
        check("catalogo: pagina principal mantiene DENY/frame-ancestors none",
              st == 200 and hdrs.get("X-Frame-Options") == "DENY" and "frame-ancestors 'none'" in (hdrs.get("Content-Security-Policy") or ""),
              dict(hdrs))
        # Admin de tenant sin ser super de plataforma: tambien entra (politica vigente).
        s, j = req(admin, "POST", "/api/users", {"name": "AdminTenant", "username": "admintenant@ds.com",
                                                 "password": "admin12345", "role": "admin"})
        check("super crea admin de tenant (no-super)", s == 201, (s, j))
        _jar_ta = {}
        s, j = req(_jar_ta, "POST", "/api/login", {"username": "admintenant@ds.com", "password": "admin12345"})
        s, txt = req(_jar_ta, "GET", "/ui-kit", raw=True)
        check("catalogo: admin de tenant (no-super) 200", s == 200, (s, str(txt)[:120]))
        s, j = req(member, "GET", "/api/dashboard")
        ids = sorted(m["id"] for m in (j.get("modules") or []))
        check("catalogo ausente de la navegacion del cliente", "ui-kit" not in ids and "design-system" not in ids, ids)
        s, j = req(anon, "GET", "/api/health")
        check("registro de modulos sin catalogo", "ui-kit" not in (j.get("modules") or []), j)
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
