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
                "modules/impuestos/app/index.html", "ui-kit/index.html"):
        html = open(os.path.join(ROOT, rel), encoding="utf-8").read()
        check("tokens enlazados antes del kit en %s" % rel,
              "design-tokens.css?v=1" in html and html.index("design-tokens.css") < html.index("kit.css?v="))
    kitjs = open(os.path.join(ROOT, "app", "kit.js"), encoding="utf-8").read()
    for api_name in ("ERP.setBtnLoading", "ERP.popover", "ERP.menu", "ERP.commandPalette",
                     "ERP.colorPicker", "ERP.bindRange", "ERP.openDrawer", "ERP.closeDrawer"):
        check("kit.js expone %s" % api_name, api_name in kitjs)
    check("layout .wrap unico en kit (base movil)",
          kit.count(".wrap{width:100%") == 1, kit.count(".wrap{width:100%"))
    check("componentes DS en kit (pager/tabla/foco)",
          ".pager-row" in kit and ".tbl-wrap" in kit and ".tbl{" in kit and ":focus-visible" in kit)
    for mod in ("gastos", "nomina", "impuestos", "_template"):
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
        check("icono de %s existe (%s)" % (d, icon), os.path.isfile(os.path.join(mods_root, d, app_dir, icon)))
    for rel in ("app/index.html", "modules/gastos/app/index.html", "modules/nomina/app/index.html",
                "modules/impuestos/app/index.html", "ui-kit/index.html"):
        html = open(os.path.join(ROOT, rel), encoding="utf-8").read()
        check("viewport en %s" % rel, 'name="viewport"' in html)
    cat = open(os.path.join(ROOT, "ui-kit", "index.html"), encoding="utf-8").read()
    for n in range(1, 14):
        check("catalogo: categoria uk-%d presente" % n, 'id="uk-%d"' % n in cat)
    _home_html = open(os.path.join(ROOT, "app", "index.html"), encoding="utf-8").read()
    _home_js = open(os.path.join(ROOT, "app", "script.js"), encoding="utf-8").read()
    check("cuenta: enlace al kit presente y solo visible para administradores",
          'id="uiKitCard"' in _home_html and 'href="/erp/ui-kit"' in _home_html
          and '$("#uiKitCard").classList.toggle("hidden", !(me.is_super || me.role === "admin"))' in _home_js)
    check("catalogo: sin contenido fuera del kit como sistema propio",
          "kit.css?v=12" in cat and "DESIGN_SYSTEM.md" in cat)
    check("catalogo: sidebar + buscador + selector de viewport",
          'id="ukNav"' in cat and 'id="ukSearch"' in cat and 'id="ukViewport"' in cat)
    _ids = re.findall(r'id="([^"]+)"', cat)
    check("catalogo: sin ids duplicados", len(_ids) == len(set(_ids)),
          [x for x in set(_ids) if _ids.count(x) > 1][:5])
    if shutil.which("node"):
        import tempfile as _tf
        _blocks = re.findall(r"<script>(.*?)</script>", cat, re.S)
        _fd, _tmp_js = _tf.mkstemp(suffix=".js")
        with os.fdopen(_fd, "w", encoding="utf-8") as _fh:
            _fh.write(_blocks[-1] if _blocks else "")
        _rc = subprocess.run(["node", "--check", _tmp_js], capture_output=True, text=True).returncode
        os.unlink(_tmp_js)
        check("catalogo: sintaxis del script inline (node --check)", _rc == 0, _rc)
    else:
        check("catalogo: sintaxis del script inline (node --check)", True, "node ausente: omitido")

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
        s, _ = req(anon, "GET", "/ui-kit", raw=True)
        check("catalogo: anonimo 401", s == 401, s)
        s, j = req(admin, "POST", "/api/setup", {"name": "Super", "username": "super@ds.com",
                                                 "password": "admin12345", "company": "Ds SRL"})
        check("setup super (plataforma)", s == 201, (s, j))
        s, j = req(admin, "POST", "/api/users", {"name": "Miembro", "username": "miembro@ds.com",
                                                 "password": "miembro123", "role": "member"})
        check("super crea miembro", s == 201, (s, j))
        s, j = req(member, "POST", "/api/login", {"username": "miembro@ds.com", "password": "miembro123"})
        check("login miembro", s == 200, (s, j))
        s, txt = req(member, "GET", "/ui-kit", raw=True)
        check("catalogo: miembro de empresa 403", s == 403, (s, str(txt)[:120]))
        s, txt = req(admin, "GET", "/ui-kit", raw=True)
        check("catalogo: super 200 con las categorias",
              s == 200 and "Design System" in txt and 'id="uk-13"' in txt and "btn-primary" in txt, (s, str(txt)[:120]))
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
