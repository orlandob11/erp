#!/usr/bin/env python3
"""Suite del modulo Impuestos (606): copia el arbol a un temporal, levanta
el servidor en un puerto libre y ejercita el flujo completo del 606
(validaciones RNC, CRUD, 409, bulk, export/import, DGII, escaneo remoto,
colaboracion, respaldo) y, si esta disponible ../606-v2, la paridad
dorada de la exportacion TXT contra la app original.

Uso:  python3 tests/impuestos606.py
Sale con codigo 0 si todo pasa.
"""
import hashlib
import io
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PORT = 18098
BASE = "http://127.0.0.1:%d/erp" % PORT
API = "/api/modules/impuestos/606"
cookies = {}
fails = []

T = time.gmtime()
PERIOD = "%04d%02d" % (T.tm_year, T.tm_mon)
TODAY = "%04d-%02d-%02d" % (T.tm_year, T.tm_mon, T.tm_mday)
TAX = "131715796"


def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else " :: " + str(extra)[:400]))
    if not cond:
        fails.append(name)


def req(method, path, body=None, raw=False, no_cookies=False):
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(BASE + path, data=data, method=method)
    if data:
        r.add_header("Content-Type", "application/json")
    if method not in ("GET", "HEAD"):
        r.add_header("X-ERP-Request", "1")
    if cookies and not no_cookies:
        r.add_header("Cookie", "; ".join("%s=%s" % (k, v) for k, v in cookies.items()))
    try:
        with urllib.request.urlopen(r) as resp:
            txt = resp.read().decode("utf-8", "replace")
            for h in resp.headers.get_all("Set-Cookie") or []:
                kv = h.split(";")[0]
                if "=" in kv:
                    k, v = kv.split("=", 1)
                    cookies[k.strip()] = v.strip()
            return resp.status, resp.headers, (txt if raw else json.loads(txt or "{}"))
    except urllib.error.HTTPError as e:
        txt = e.read().decode("utf-8", "replace")
        try:
            j = json.loads(txt)
        except Exception:
            j = txt
        return e.code, e.headers, j


def login_as(email, password):
    cookies.clear()
    s, _h, j = req("POST", "/api/login", {"username": email, "password": password})
    return s, j


def golden_check():
    """Si existe la app original ../606-v2, compara la exportacion TXT/CSV
    de los datos reales migrados contra una replica fiel de export606()."""
    src_db = os.path.join(os.path.dirname(ROOT), "606-v2", "606.db")
    if not os.path.isfile(src_db):
        print("SKIP golden: sin ../606-v2/606.db")
        return
    import importlib.util
    spec = importlib.util.spec_from_file_location("imp_golden", os.path.join(ROOT, "modules", "impuestos", "module.py"))
    imp = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(imp)
    spec2 = importlib.util.spec_from_file_location("imp_exp606", os.path.join(ROOT, "import_existing.py"))
    ie = importlib.util.module_from_spec(spec2)
    sys.path.insert(0, ROOT)
    spec2.loader.exec_module(ie)
    # --dry-run realmente de solo lectura: no toca el archivo ni crea tablas
    _fd, _tmpf = tempfile.mkstemp(suffix=".db")
    os.close(_fd)
    _c0 = sqlite3.connect(_tmpf)
    _c0.execute("CREATE TABLE centinela(x)")
    _c0.execute("INSERT INTO centinela VALUES(1)")
    _c0.commit()
    _c0.close()
    _before = hashlib.sha256(open(_tmpf, "rb").read()).hexdigest()
    _ro = sqlite3.connect("file:%s?mode=ro" % _tmpf, uri=True)
    _dst = ie.import_606(_ro, os.path.dirname(ROOT), dry=True)
    _ro.close()
    _after = hashlib.sha256(open(_tmpf, "rb").read()).hexdigest()
    _roc = sqlite3.connect("file:%s?mode=ro" % _tmpf, uri=True)
    _tabs = [r[0] for r in _roc.execute("SELECT name FROM sqlite_master WHERE type='table'")]
    _roc.close()
    os.unlink(_tmpf)
    check("importer: --dry-run/606 no modifica destino ni crea tablas",
          _before == _after and not any(t.startswith("f606") for t in _tabs) and _dst.get("facturas_snapshot", 0) >= 761,
          (_dst, _tabs))

    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute("CREATE TABLE settings(key TEXT PRIMARY KEY,value TEXT)")
    ie.import_606(conn, os.path.dirname(ROOT))

    src = sqlite3.connect("file:%s?mode=ro" % src_db, uri=True)
    snap = json.loads(src.execute("SELECT value FROM snapshots LIMIT 1").fetchone()[0])
    TB = imp.TIPO_BIENES_OPCIONES
    FP = imp.FORMA_PAGO_OPCIONES

    def fmt(n):
        return format(round(float(n or 0), 2), ",.2f")

    def nf(v):
        return "" if v in (None, "") else fmt(v)

    def rec_subtotal(x):
        if x.get("subtotal") not in (None, ""):
            return float(x["subtotal"])
        return float(x.get("montoTotal") or 0) - float(x.get("itbis") or 0)

    def ymd(fecha, period):
        fb = {"ym": period, "day": "01"} if period else {"ym": "", "day": ""}
        if not fecha:
            return fb
        t = [s.strip() for s in re.split(r"[/\-.]", str(fecha))]
        if len(t) < 3:
            return fb
        year = t[0] if len(t[0]) == 4 else (t[2] if len(t[2]) == 4 else "")
        if not year:
            return fb
        day = (t[2] if len(t[0]) == 4 else t[0]).zfill(2)
        return {"ym": year.zfill(4)[:4] + t[1].zfill(2), "day": day}

    def orig_csv(rep):
        rows = []
        for i, x in enumerate(rep["records"]):
            base = rec_subtotal(x)
            itbis_fact = 0 if x.get("exento") else float(x.get("itbis") or 0)
            has_srv = x.get("montoServicios") not in (None, "")
            has_bien = x.get("montoBienes") not in (None, "")
            srv = float(x["montoServicios"]) if has_srv else (0 if has_bien else base)
            bien = float(x["montoBienes"]) if has_bien else ""
            tid = str(x["tipoId"])[0] if x.get("tipoId") else ("2" if len(re.sub(r"\D", "", str(x.get("rncEmisor") or ""))) == 11 else "1")
            m = re.match(r"^\d{2}", str(x.get("tipoBienServicio") or ""))
            tb_val = next((o for o in TB if m and o[:2] == m.group(0)), TB[1])
            fp_raw = imp.FORMA_PAGO_MAP.get(x.get("formaPago") or "", x.get("formaPago") or "01 - EFECTIVO")
            m2 = re.match(r"^\d+", str(fp_raw))
            fp_num = (m2.group(0) if m2 else "").zfill(2)
            fp_val = next((o for o in FP if o[:2] == fp_num), fp_raw)
            fd = ymd(x.get("fechaEmision"), rep.get("period"))
            rows.append([i + 1, x.get("rncEmisor") or "", tid, tb_val, x.get("encf") or "",
                         x.get("ncfModificado") or "", fd["ym"], fd["day"], fd["ym"], fd["day"],
                         fmt(srv), nf(bien) if bien != "" else "", fmt(base), fmt(itbis_fact),
                         nf(x.get("itbisRetenido")), nf(x.get("itbisProporcional")), nf(x.get("itbisCosto")),
                         fmt(itbis_fact), nf(x.get("itbisPercibido")), x.get("tipoRetencionIsr") or "",
                         nf(0 if x.get("montoRetencionRenta") in (None, "") else x.get("montoRetencionRenta")),
                         nf(x.get("isrPercibido")), nf(x.get("isc")), nf(x.get("otrosImpuestos")),
                         nf(x.get("propinaLegal")), fp_val])
        text_cols = {"RNC o Cédula", "NCF"}
        out = []
        for row in [imp.EXPORT_HEADERS] + rows:
            cells = []
            for idx, c in enumerate(row):
                s = "" if c is None else str(c)
                if imp.EXPORT_HEADERS[idx] in text_cols and re.match(r"^\d+$", s) and s:
                    s = "\t" + s
                if re.search(r'[",\n]', s):
                    s = '"' + s.replace('"', '""') + '"'
                cells.append(s)
            out.append(",".join(cells))
        return "\r\n".join(out)

    all_ok = True
    total_recs = 0
    for rep in snap.get("reports") or []:
        dbrep = conn.execute("SELECT * FROM f606_reports WHERE period=? ORDER BY created_at LIMIT 1",
                             (rep["period"],)).fetchone()
        recs = conn.execute("SELECT * FROM f606_invoices WHERE report_id=? ORDER BY rowid", (dbrep["id"],)).fetchall()
        total_recs += len(recs)
        if imp._export_csv_text(recs, dbrep, "txt") != orig_csv(rep):
            all_ok = False
            print("  golden difiere en", rep["period"])
    check("golden: exportacion byte-identica a la app original (%d facturas)" % total_recs, all_ok)


def share_unit_check():
    """Difusion en proceso: broadcast_report_op debe llegar a los clientes
    SSE de share (_conns) y de escaneo (clients)."""
    import importlib.util
    import queue as _queue
    spec = importlib.util.spec_from_file_location(
        "imp_unit", os.path.join(ROOT, "modules", "impuestos", "module.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    class _Ctx(object):
        def tenant_id(self, c):
            return "co_unit"

    mod._CTXS[0] = _Ctx()
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    now = time.time()
    sess = {"code": "ABCD", "tenant": "co_unit", "report_id": "r1", "host_id": "u1",
            "host_name": "Host", "guests": {}, "clients": [], "_conns": [],
            "created": now, "exp": now + 600}
    mod.SHARE_SESSIONS["co_unit:ABCD"] = sess
    q = _queue.Queue()
    sess["_conns"].append((q, "g1"))
    s2 = {"id": "s1", "tenant": "co_unit", "report_id": "r1", "created": now,
          "exp": now + 600, "clients": []}
    mod.SCAN_SESSIONS["co_unit:s1"] = s2
    q2 = _queue.Queue()
    s2["clients"].append(q2)
    mod.broadcast_report_op(conn, "r1", {"type": "record_added", "report_id": "r1",
                                         "record_id": "x1", "record": {"id": "x1"}})
    try:
        m1 = q.get(timeout=2)
        ok1 = m1.get("type") == "op" and m1["op"]["record_id"] == "x1"
    except Exception:
        ok1 = False
    try:
        m2 = q2.get(timeout=2)
        ok2 = m2.get("type") == "scan"
    except Exception:
        ok2 = False
    check("share unit: broadcast llega a clientes _conns", ok1)
    check("share unit: broadcast de escaneo llega a clients", ok2)


def tool_unit_check():
    """Herramienta IA de crear reporte: crea vacio, idempotente y valida periodo."""
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "imp_tool", os.path.join(ROOT, "modules", "impuestos", "module.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    class _Ctx(object):
        def tenant_id(self, c):
            return "co_tool"

        def setting(self, c, k, d=""):
            return d

    mod._CTXS[0] = _Ctx()
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute("CREATE TABLE settings(key TEXT PRIMARY KEY,value TEXT)")
    mod.init_db(conn)
    user = {"id": "u1"}
    per = "%04d%02d" % (time.gmtime().tm_year, time.gmtime().tm_mon)
    names = [t["name"] for t in mod.TOOLS]
    r1 = mod.tool_crear_reporte(_Ctx(), conn, user, {"periodo": per[:4] + "-" + per[4:]})
    r2 = mod.tool_crear_reporte(_Ctx(), conn, user, {"periodo": per})
    r3 = mod.tool_crear_reporte(_Ctx(), conn, user, {"periodo": "209912"})
    r4 = mod.tool_crear_reporte(_Ctx(), conn, user, {"periodo": "202613"})
    n = conn.execute("SELECT COUNT(*) c FROM f606_reports WHERE period=?", (per,)).fetchone()["c"]
    check("tool: registrada impuestos_606_crear_reporte", "impuestos_606_crear_reporte" in names, names)
    check("tool: crea reporte vacio del periodo", r1.get("creado") is True and n == 1, (r1, n))
    check("tool: idempotente si ya existe", r2.get("existe") is True and r2.get("id") == r1.get("id") and n == 1, (r2, n))
    check("tool: periodo futuro rechazado", bool(r3.get("error")), r3)
    check("tool: periodo invalido rechazado", bool(r4.get("error")), r4)


def export_unit_check():
    """CSV protege contra formulas; el TXT oficial conserva el formato exacto."""
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "imp_exp", os.path.join(ROOT, "modules", "impuestos", "module.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute("CREATE TABLE settings(key TEXT PRIMARY KEY,value TEXT)")
    mod.init_db(conn)
    ts = mod.now_iso()
    conn.execute("INSERT INTO f606_reports VALUES('r1','202601','202601','u1',?,?)", (ts, ts))
    conn.commit()
    evil = mod.normalize_fields({"encf": "=2+5+cmd", "rnc_emisor": "101234567", "fecha": "2026-01-15",
                                 "monto_total": 118, "itbis": 18, "tipo_bien": "@evil",
                                 "forma_pago": "+cmd", "ncf_modificado": "=mod"})
    mod.insert_record(conn, "r1", evil, "u1")
    legit = mod.normalize_fields({"encf": "00123", "rnc_emisor": "00123456789", "fecha": "2026-01-16",
                                  "monto_total": 236, "itbis": 36})
    mod.insert_record(conn, "r1", legit, "u1")
    conn.commit()
    report = conn.execute("SELECT * FROM f606_reports WHERE id='r1'").fetchone()
    recs = conn.execute("SELECT * FROM f606_invoices ORDER BY rowid").fetchall()
    csv_txt = mod._export_csv_text(recs, report, "csv")
    txt_txt = mod._export_csv_text(recs, report, "txt")
    check("csv: neutraliza formulas (=, +, @)", "'=2+5+cmd" in csv_txt and "'@evil" in csv_txt and "'+cmd" in csv_txt and "'=mod" in csv_txt, csv_txt[:400])
    check("csv: conserva ceros iniciales (tab de texto)", "\t00123456789" in csv_txt, csv_txt[:400])
    check("txt oficial: sin neutralizar (formato intacto)", "=2+5+cmd" in txt_txt and "'=2+5" not in txt_txt and "@evil" in txt_txt, txt_txt[:400])
    _vec = [("=1+1", "'=1+1"), ("+1+1", "'+1+1"), ("-1+1", "'-1+1"), ("@SUM(A1)", "'@SUM(A1)"),
            ("\t=cmd", "'=cmd"), ("\r=cmd", "'=cmd"), ("\n=cmd", "'=cmd"), ("  =cmd", "'=cmd"),
            ("\x01=cmd", "'=cmd"), ("00123", "00123"), ("-1,234.00", "-1,234.00"),
            ("2026-01-15", "2026-01-15"), ("-abc", "'-abc"), ("B0100000001", "B0100000001")]
    _bad_vec = [(raw, mod._csv_safe_cell(raw), exp) for raw, exp in _vec if mod._csv_safe_cell(raw) != exp]
    check("csv: vectores formula/legitimos de _csv_safe_cell", not _bad_vec, _bad_vec)
    check("import: fecha 2 digitos (impNormFecha original)", mod.parse_date_iso("15/01/26") == "2026-01-15" and mod.parse_date_iso("2026-02-03") == "2026-02-03")
    check("import: montos con $ y RD$ (impParseNum original)", mod.money_to_cents("$1,180.00") == 118000 and mod.money_to_cents("RD$ 590") == 59000)


def dgii_unit_check():
    """Proxy DGII: rechaza respuestas enormes y no bloquea con timeouts largos."""
    import http.server
    import importlib.util
    import threading
    spec = importlib.util.spec_from_file_location(
        "imp_dgii", os.path.join(ROOT, "modules", "impuestos", "module.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    class _H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            if self.path == "/big":
                body = b"x" * (3 * 1024 * 1024)
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            elif self.path == "/drip":
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                try:
                    for _i in range(10):
                        self.wfile.write(b"x")
                        self.wfile.flush()
                        time.sleep(0.6)
                except Exception:
                    pass
            elif self.path == "/lie":
                self.send_response(200)
                self.send_header("Content-Length", str(3 * 1024 * 1024))
                self.end_headers()
                try:
                    self.wfile.write(b"ok")
                except Exception:
                    pass
            elif self.path == "/slowheaders":
                time.sleep(2)
                self.send_response(200)
                self.send_header("Content-Length", "2")
                self.end_headers()
                try:
                    self.wfile.write(b"ok")
                except Exception:
                    pass
            elif self.path == "/nobody":
                self.send_response(200)
                self.send_header("Content-Length", "10")
                self.end_headers()
                time.sleep(3)
            elif self.path == "/slow":
                time.sleep(2)
                self.send_response(200)
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"ok")
            else:
                self.send_response(404)
                self.end_headers()

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _H)
    port = srv.server_address[1]
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    big_err = slow_err = port_err = drip_err = None
    try:
        try:
            mod.dgii_fetch("http://127.0.0.1:%d/big" % port, timeout=5)
        except Exception as e:
            big_err = e
        try:
            mod.dgii_fetch("http://127.0.0.1:%d/slow" % port, timeout=1)
        except Exception as e:
            slow_err = e
        try:
            mod.dgii_fetch("https://ecf.dgii.gov.do:8443/ecf/ConsultaTimbre?x=1", timeout=2)
        except Exception as e:
            port_err = e
        _t0 = time.time()
        try:
            mod.dgii_fetch("http://127.0.0.1:%d/drip" % port, timeout=5, total_timeout=1)
        except Exception as e:
            drip_err = e
        drip_elapsed = time.time() - _t0
    finally:
        srv.shutdown()
    check("dgii: respuesta >2MB rechazada", big_err is not None and "grande" in str(big_err), big_err)
    check("dgii: timeout de lectura aplicado", slow_err is not None, slow_err)
    check("dgii: puerto HTTPS distinto de 443 rechazado", port_err is not None and "puerto" in str(port_err), port_err)
    check("dgii: deadline total aplicado (goteo lento)", drip_err is not None and "tiempo" in str(drip_err) and drip_elapsed < 2.5, (drip_err, drip_elapsed))
    # Servidor fresco para el resto (el de prueba de arriba queda tras el goteo)
    srv.shutdown()
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _H)
    port = srv.server_address[1]
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    # Content-Length mentiroso (>2MB declarados): se rechaza ANTES de leer el cuerpo
    _t0 = time.time()
    lie_err = None
    try:
        mod.dgii_fetch("http://127.0.0.1:%d/lie" % port, timeout=5, total_timeout=5)
    except Exception as e:
        lie_err = e
    _lie_elapsed = time.time() - _t0
    check("dgii: Content-Length >2MB rechazado antes de leer", lie_err is not None and "grande" in str(lie_err) and _lie_elapsed < 2.5, (lie_err, _lie_elapsed))
    # Cabeceras lentas y cuerpo ausente: el deadline total acota la espera (~1s + margen)
    for _path, _label in (("/slowheaders", "cabeceras lentas"), ("/nobody", "cuerpo ausente")):
        _t0 = time.time()
        _err = None
        try:
            mod.dgii_fetch("http://127.0.0.1:%d%s" % (port, _path), timeout=5, total_timeout=1)
        except Exception as e:
            _err = e
        _elapsed = time.time() - _t0
        check("dgii: %s acotado por deadline total" % _label, _err is not None and _elapsed < 2.5, (_err, _elapsed))


def main():
    tmp = tempfile.mkdtemp(prefix="erp-imp606-")
    work = os.path.join(tmp, "erp")
    shutil.copytree(ROOT, work, ignore=shutil.ignore_patterns(
        ".git", "erp.db*", "tenants", "uploads", "__pycache__", "*.pyc", "backups"))
    env = dict(os.environ, PORT=str(PORT), ERP_BACKUP_HMAC_KEY="test-hmac-secret-606")
    proc = subprocess.Popen([sys.executable, "server.py"], cwd=work, env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        up = False
        for _ in range(60):
            try:
                s, _, _j = req("GET", "/api/health")
                if s == 200:
                    up = True
                    break
            except Exception:
                pass
            time.sleep(0.15)
        check("arranque", up)
        if not up:
            return 1

        s, _, j = req("GET", API + "/meta", no_cookies=True)
        check("sin sesion: 401", s == 401, (s, j))

        s, _, j = req("POST", "/api/setup", {"name": "Admin", "username": "admin@imp606.com",
                                             "password": "admin12345", "company": "Imp606 SRL"})
        check("setup", s == 201, (s, j))

        s, _, j = req("GET", API + "/meta")
        check("meta: catalogos + settings por defecto",
              s == 200 and j["settings"]["retencion_pct"] == 30 and len(j["tipo_bien_opciones"]) == 11
              and j["tipo_bien_default"].startswith("02"), (s, str(j)[:300]))

        s, _, j = req("POST", API + "/settings", {"tax_id": TAX, "allow_past_dates": True,
                                                  "allowed_ncf_prefixes": "E31,B01,E34,E41,E43", "retencion_pct": 30})
        check("settings: guardar", s == 200 and j["tax_id"] == TAX, (s, j))

        # Reportes: periodo futuro / invalido / valido
        s, _, j = req("POST", API + "/reports", {"period": "209912"})
        check("reporte: periodo futuro rechazado", s == 400, (s, j))
        s, _, j = req("POST", API + "/reports", {"period": "202613"})
        check("reporte: mes invalido rechazado", s == 400, (s, j))
        s, _, j = req("POST", API + "/reports", {"period": PERIOD})
        check("reporte: creado", s == 201, (s, j))
        rid = j["id"]

        rec_url = API + "/reports/%s/records" % rid
        base_rec = {"encf": "B0100000001", "rnc_emisor": "101234567", "fecha": TODAY,
                    "monto_total": 1180.00, "itbis": 180.00}
        s, _, j = req("POST", rec_url, dict(base_rec))
        check("registro: crear manual (subtotal derivado, rnc_comprador=tax)",
              s == 201 and j["subtotal"] == 1000.0 and j["rnc_comprador"] == TAX, (s, j))
        rec1 = j["id"]

        s, _, j = req("POST", rec_url, dict(base_rec))
        check("registro: e-NCF duplicado rechazado", s == 400 and "ya está registrado" in j.get("error", ""), (s, j))

        s, _, j = req("POST", rec_url, {"encf": "B0100000002", "rnc_emisor": TAX, "fecha": TODAY,
                                        "monto_total": 100, "itbis": 18})
        check("regla RNC: emisor == empresa bloqueado", s == 400 and j.get("code") == "rnc_blocked", (s, j))

        s, _, j = req("POST", rec_url, {"encf": "E410000000001", "rnc_emisor": TAX, "fecha": TODAY,
                                        "monto_total": 100, "itbis": 18})
        check("regla RNC: E41 pide cedula", s == 400 and j.get("code") == "ask_cedula", (s, j))

        s, _, j = req("POST", rec_url, {"encf": "E430000000001", "rnc_emisor": TAX, "fecha": TODAY,
                                        "monto_total": 59, "itbis": 9})
        check("regla RNC: E43 permite RNC de la empresa", s == 201, (s, j))
        rec_e43 = j["id"]

        s, _, j = req("POST", rec_url, {"encf": "A0200000001", "rnc_emisor": "101234567", "fecha": TODAY,
                                        "monto_total": 100, "itbis": 18})
        check("validacion: prefijo NCF no permitido", s == 400 and "no permitido" in j.get("error", "").lower(), (s, j))

        s, _, j = req("POST", rec_url, {"encf": "B0100000003", "rnc_emisor": "101234567", "fecha": "2001-01-15",
                                        "monto_total": 118, "itbis": 18})
        check("validacion: fecha pasada permitida (allowPast)", s == 201, (s, j))
        rec_old = j["id"]

        req("POST", API + "/settings", {"allow_past_dates": False})
        s, _, j = req("POST", rec_url, {"encf": "B0100000004", "rnc_emisor": "101234567", "fecha": "2001-01-15",
                                        "monto_total": 118, "itbis": 18})
        check("validacion: fecha pasada bloqueada sin allowPast", s == 400 and "anterior" in j.get("error", ""), (s, j))
        req("POST", API + "/settings", {"allow_past_dates": True})

        s, _, j = req("POST", rec_url, {"encf": "E310000000001", "rnc_emisor": "130042144", "fecha": TODAY,
                                        "monto_total": 350.93, "itbis": 53.53, "tipo_retencion_isr": "02 - HONORARIOS POR SERVICIOS"})
        check("retencion ISR: tipo sin monto rechazado", s == 400 and "monto_retencion_renta" in (j.get("errors") or {}), (s, j))
        s, _, j = req("POST", rec_url, {"encf": "E310000000001", "rnc_emisor": "130042144", "fecha": TODAY,
                                        "monto_total": 350.93, "itbis": 53.53,
                                        "tipo_retencion_isr": "02 - HONORARIOS POR SERVICIOS", "monto_retencion_renta": 0})
        check("retencion ISR: con monto 0 aceptado", s == 201, (s, j))
        rec2 = j["id"]

        # PATCH con conflicto 409
        s, _, cur = req("GET", API + "/records/" + rec1)
        s, _, j = req("PATCH", API + "/records/" + rec1, {"itbis": 90, "base_updated_at": "1999-01-01T00:00:00"})
        check("409: base_updated_at viejo", s == 409 and j.get("code") == "conflict" and j["record"]["id"] == rec1, (s, j))
        s, _, j = req("PATCH", API + "/records/" + rec1, {"itbis": 180, "base_updated_at": cur["updated_at"]})
        check("PATCH: con base vigente", s == 200, (s, j))

        # Edicion rapida (tabla): sin _source aplica la regla RNC; con _source=quickedit no revalida (como saveEdit original)
        s, _, j = req("PATCH", API + "/records/" + rec_e43, {"encf": "B0100000050"})
        check("quickedit: PATCH manual sigue bloqueando RNC", s == 400 and j.get("code") == "rnc_blocked", (s, j))
        s, _, j = req("PATCH", API + "/records/" + rec_e43, {"encf": "B0100000050", "_source": "quickedit"})
        check("quickedit: _source=quickedit guarda", s == 200 and j.get("encf") == "B0100000050", (s, j))
        s, _, j = req("POST", rec_url, {"encf": "E3100000999", "rnc_emisor": "101234567", "fecha": TODAY,
                                        "monto_total": 118, "itbis": 18})
        check("regla E: e-NCF electronico de 11 rechazado", s == 400 and "electr" in j.get("error", ""), (s, j))
        s, _, j = req("POST", rec_url, {"encf": "E310000000900", "rnc_emisor": "101234567", "fecha": TODAY,
                                        "monto_total": 118, "itbis": 18})
        check("regla E: e-NCF electronico de 13 aceptado", s == 201, (s, j))
        s, _, j = req("POST", rec_url, {"_source": "scan", "encf": "E3100000888", "rnc_emisor": "101234567",
                                        "fecha": TODAY, "monto_total": 118, "itbis": 18})
        check("regla E: escaneo E-11 rechazado", s == 400 and "electr" in j.get("error", ""), (s, j))
        # Historico E-11 (via restore legado): editable si el e-NCF no cambia; si cambia a otro E-11, no
        _leg = {"confirm_legacy": True, "storage": {"dgii-reportes": {"reports": [
            {"id": "r_leg1", "period": "202001", "name": "202001", "createdAt": "2020-02-01T00:00:00",
             "records": [{"id": "f_leg1", "encf": "E3100000999", "rncEmisor": "101234567", "rncComprador": TAX,
                          "fechaEmision": "15/01/2020", "montoTotal": 1180, "itbis": 180, "subtotal": 1000,
                          "exento": False}]}]}}}
        s, _, j = req("POST", API + "/backup/import", _leg)
        check("regla E: historico E-11 se restaura tal cual", s == 200 and j.get("records") == 1, (s, j))
        s, _, j = req("PATCH", API + "/records/f_leg1", {"monto_total": 1200, "_source": "quickedit"})
        check("regla E: historico editable sin cambiar e-NCF", s == 200, (s, j))
        s, _, j = req("PATCH", API + "/records/f_leg1", {"encf": "E3100000888", "_source": "quickedit"})
        check("regla E: cambiar a otro E-11 rechazado", s == 400 and "electr" in j.get("error", ""), (s, j))
        s, _, j = req("PATCH", API + "/records/" + rec_e43, {"encf": "B01", "_source": "quickedit"})
        check("quickedit: e-NCF 11/13 exigido (saveEdit original)", s == 400 and "encf" in (j.get("errors") or {}), (s, j))
        s, _, j = req("POST", rec_url, {"_source": "scan", "encf": "E410000000900", "rnc_emisor": TAX,
                                        "fecha": TODAY, "monto_total": 118, "itbis": 18})
        check("scan: E41 con RNC propio pide cedula", s == 400 and j.get("code") == "ask_cedula", (s, j))
        s, _, j = req("POST", rec_url, {"_source": "scan", "encf": "B0100000900", "rnc_emisor": TAX,
                                        "fecha": TODAY, "monto_total": 118, "itbis": 18})
        check("scan: RNC propio bloqueado (como la original)", s == 400 and j.get("code") == "rnc_blocked", (s, j))

        # Toggle Exento/Retencion de la tabla (PATCH _source=toggle)
        s, _, j = req("PATCH", API + "/records/" + rec1, {"exento": True, "itbis": 0, "_source": "toggle"})
        check("toggle: exento se activa", s == 200 and j.get("exento") is True and j.get("itbis") == 0.0, (s, j))
        s, _, j = req("PATCH", API + "/records/" + rec1, {"exento": False, "itbis": 180, "_source": "toggle"})
        check("toggle: exento se revierte", s == 200 and j.get("exento") is False and j.get("itbis") == 180.0, (s, j))

        # Bulk extras sobre dos registros + borrado masivo
        s, _, j = req("POST", API + "/records/bulk", {"ids": [rec1, rec2], "fields": {"forma_pago": "02 - CHEQUES/TRANSFERENCIAS/DEPÓSITO"}})
        check("bulk: extras a 2 registros", s == 200 and len(j.get("updated") or []) == 2 and not j.get("errors"), (s, j))
        s, _, j = req("POST", API + "/records/bulk", {"ids": [rec_old], "delete": True})
        check("bulk: borrado devuelve eliminados (undo)", s == 200 and len(j.get("deleted") or []) == 1, (s, j))
        s, _, j = req("GET", API + "/records/" + rec_old)
        check("bulk: borrado efectivo", s == 404, (s, j))

        # Exportaciones
        s, hdrs, txt = req("GET", API + "/reports/%s/export?fmt=txt" % rid, raw=True)
        check("export txt: cabecera + tab en RNC + fila",
              s == 200 and txt.startswith("Líneas,RNC o Cédula") and "\t101234567,1," in txt and "B0100000001" in txt, (s, txt[:200]))
        # Golden byte-compatible (cierre Etapa 3): reporte determinista propio
        # (periodo fijo, sin depender de la fecha de corrida) comparado byte a
        # byte contra tests/golden/. Regenerar con ERP_GOLDEN_WRITE=1 SOLO tras
        # revisar el diff y justificarlo expresamente en el commit.
        s, _, _gj = req("POST", API + "/reports", {"period": "202001", "name": "Golden606"})
        _grid = (_gj.get("report") or _gj).get("id")
        _rs1, _, _rj1 = req("POST", API + "/reports/%s/records" % _grid, {"encf": "B0100000777", "rnc_emisor": "101234567", "fecha": "2020-01-15", "monto_total": 1180, "itbis": 180})
        check("golden: registro 1 creado", _rs1 == 201, (_rs1, _rj1))
        _rs2, _, _rj2 = req("POST", API + "/reports/%s/records" % _grid, {"encf": "B0100000778", "rnc_emisor": "00112345673", "fecha": "2020-01-16", "monto_total": 590.50, "itbis": 90.25, "exento": 10, "forma_pago": "01 - EFECTIVO"})
        check("golden: registro 2 creado", _rs2 == 201, (_rs2, _rj2))
        for _fmt in ("txt", "csv"):
            s, _, _raw = req("GET", API + "/reports/%s/export?fmt=%s" % (_grid, _fmt), raw=True)
            _gp = os.path.join(ROOT, "tests", "golden", "606-export." + _fmt)
            if os.environ.get("ERP_GOLDEN_WRITE"):
                if not isinstance(_raw, str):
                    check("golden %s: export no devolvio texto" % _fmt, False, (s, str(_raw)[:250], _grid))
                    continue
                os.makedirs(os.path.dirname(_gp), exist_ok=True)
                with open(_gp, "wb") as _fh:
                    _fh.write(_raw.encode("utf-8"))
                check("golden %s: fixture regenerado" % _fmt, s == 200, s)
            else:
                with open(_gp, "rb") as _fh:
                    _exp = _fh.read().decode("utf-8")
                check("golden %s: exportacion byte-identica" % _fmt, s == 200 and _raw == _exp, (s, (_raw[:150], _exp[:150])))
        # XLSX en bytes crudos (no texto)
        xr = urllib.request.Request(BASE + API + "/reports/%s/export?fmt=xlsx" % rid)
        xr.add_header("Cookie", "; ".join("%s=%s" % (k, v) for k, v in cookies.items()))
        with urllib.request.urlopen(xr) as xresp:
            xlsx_bytes = xresp.read()
            x_status = xresp.status
        ok_x = False
        try:
            z = zipfile.ZipFile(io.BytesIO(xlsx_bytes))
            sheet = z.read("xl/worksheets/sheet1.xml").decode("utf-8", "replace")
            ok_x = "B0100000001" in sheet and "inlineStr" in sheet
        except Exception:
            ok_x = False
        check("export xlsx: zip valido con hoja 606", x_status == 200 and ok_x, x_status)

        # Importacion TXT oficial (1 duplicado + 1 nuevo)
        y, m = PERIOD[:4], PERIOD[4:6]
        detail_new = "|".join(["101234567", "1", "02", "B0100000099", "", "%s%s15" % (y, m), "15",
                               "1000.00", "", "1000.00", "180.00", "", "", "", "", "", "", "", "", "", "", "", "01"])
        detail_dup = "|".join(["101234567", "1", "02", "B0100000001", "", "%s%s15" % (y, m), "15",
                               "1000.00", "", "1000.00", "180.00", "", "", "", "", "", "", "", "", "", "", "", "01"])
        txt_body = "606|%s|%s\n%s\n%s\n" % (TAX, PERIOD, detail_new, detail_dup)
        s, _, j = req("POST", API + "/import/txt", {"text": txt_body, "preview": True})
        check("import txt: preview sin mismatch", s == 200 and j.get("stage") == "preview" and not j.get("rnc_mismatch"), (s, j))
        s, _, j = req("POST", API + "/import/txt", {"text": txt_body, "force_rnc": True})
        check("import txt: 1 nuevo + 1 duplicado omitido", s == 200 and j.get("imported") == 1 and j.get("skipped") == 1, (s, j))
        check("import txt: estado partial (mezcla)", j.get("status") == "partial", (s, j))

        # Importacion CSV (filas mapeadas)
        s, _, j = req("POST", API + "/import/csv", {"report_id": rid, "rows": [
            {"encf": "B0100000100", "rnc_emisor": "101234567", "fecha": TODAY, "monto_total": 236, "itbis": 36},
            {"encf": "B0100000100", "rnc_emisor": "101234567", "fecha": TODAY, "monto_total": 236, "itbis": 36},
        ]})
        check("import csv: 1 + duplicado omitido", s == 200 and j.get("imported") == 1 and j.get("skipped") == 1, (s, j))
        check("import csv: estado partial (mezcla)", j.get("status") == "partial", (s, j))
        s, _, j = req("POST", API + "/import/csv", {"report_id": rid, "rows": [
            {"encf": "B0100000100", "rnc_emisor": "101234567", "fecha": TODAY, "monto_total": 236, "itbis": 36}]})
        check("import csv: todo duplicado = complete sin errores", s == 200 and j.get("imported") == 0 and j.get("skipped") == 1 and j.get("status") == "complete", (s, j))
        s, _, j = req("POST", API + "/import/csv", {"report_id": rid, "rows": [
            {"encf": "B0100001", "rnc_emisor": "101234567", "fecha": TODAY, "monto_total": 118, "itbis": 18}]})
        check("import csv: e-NCF 11/13 exigido", s == 200 and j.get("imported") == 0 and j.get("errors") == 1, (s, j))
        _big_rows = [{"encf": "B0100000400", "rnc_emisor": "101234567", "fecha": TODAY, "monto_total": 118, "itbis": 18}] * 5001
        s, _, j = req("POST", API + "/import/csv", {"report_id": rid, "rows": _big_rows})
        check("import csv: >5000 filas rechazado sin truncar", s == 400 and "5000" in j.get("error", ""), (s, str(j)[:200]))
        _big_txt = "606|%s|%s\n" % (TAX, PERIOD) + ("101234567|1|02|B0100000999||20260115|15|1000.00||1000.00|180.00|||||||||01\n" * 5001)
        s, _, j = req("POST", API + "/import/txt", {"text": _big_txt, "force_rnc": True})
        check("import txt: >5000 lineas rechazado sin importar", s == 400 and "5000" in j.get("error", ""), (s, str(j)[:200]))
        s, _, j = req("POST", API + "/import/csv", {"report_id": rid, "rows": [
            {"encf": "B0100000401", "rnc_emisor": "101234567", "fecha": "2099-01-15", "monto_total": 118, "itbis": 18}]})
        check("import csv: periodo posterior rechazado por fila", s == 200 and j.get("imported") == 0 and j.get("errors") == 1, (s, j))
        check("import csv: estado rejected si nada se importo", j.get("status") == "rejected", (s, j))

        # DGII lookup (parseo de URL, sin fetch)
        s, _, j = req("POST", API + "/dgii-lookup", {"url": "https://ecf.dgii.gov.do/ecf/ConsultaTimbre?ENCF=E310000000777&RncEmisor=101234567&FechaEmision=%s&MontoTotal=1180.00" % TODAY})
        check("dgii-lookup: parsea URL y calcula ITBIS", s == 200 and j["fields"]["encf"] == "E310000000777"
              and j["fields"]["monto_total"] == 1180.0 and j["fields"]["itbis"] == 180.0, (s, j))

        # Escaneo remoto: sesion + push QR + duplicado
        s, _, j = req("POST", API + "/scan-session", {"report_id": rid})
        check("scan: sesion creada", s == 200 and bool(j.get("id")), (s, j))
        check("scan: id de sesion >=128 bits", len(j.get("id") or "") >= 32, (s, j))
        sid = j["id"]
        raw_qr = "https://ecf.dgii.gov.do/ecf/ConsultaTimbre?ENCF=E310000000888&RncEmisor=101234567&RncComprador=%s&FechaEmision=%s&MontoTotal=590.00" % (TAX, TODAY)
        s, _, j = req("POST", API + "/scan-session/%s/scan" % sid, {"raw": raw_qr})
        check("scan: push QR crea registro", s == 201 and j["record"]["encf"] == "E310000000888", (s, j))
        s, _, j = req("POST", API + "/scan-session/%s/scan" % sid, {"raw": raw_qr})
        check("scan: push duplicado rechazado", s == 400, (s, j))
        s, _, j = req("DELETE", API + "/scan-session/%s" % sid)
        check("scan: sesion cerrada", s == 200, (s, j))

        # Colaboracion (share): el guest_id lo genera el servidor y queda
        # ligado al usuario de sesion; otro usuario no puede usarlo.
        s, _, j = req("POST", "/api/users", {"name": "Miembro", "email": "miembro@imp606.com",
                                             "password": "miembro123", "role": "member"})
        check("miembro: creado por el admin", s == 201, (s, j))
        admin_cookies = dict(cookies)
        s, _, j = req("POST", API + "/share", {"report_id": rid})
        check("share: crear", s == 200 and bool(j.get("code")), (s, j))
        check("share: codigo con entropia >=128 bits", len(j.get("code") or "") >= 32, (s, j))
        code = j["code"]
        s, _, j = req("POST", API + "/share/%s/join" % code, {"guest_id": "g_falso"})
        gid_admin = j.get("guest_id") or ""
        check("share: guest_id lo genera el servidor (ignora el del cliente)",
              s == 200 and gid_admin.startswith("g_") and gid_admin != "g_falso", (s, j))
        s, j = login_as("miembro@imp606.com", "miembro123")
        check("miembro: login", s == 200, (s, j))
        s, _, j = req("POST", API + "/share/%s/join" % code, {})
        gid_m = j.get("guest_id") or ""
        check("share: miembro se une con su propio guest_id", s == 200 and bool(gid_m) and gid_m != gid_admin, (s, j))
        s, _, j = req("GET", API + "/share/%s/events?me=%s" % (code, gid_admin))
        check("share: leer eventos con guest_id ajeno -> 403", s == 403, (s, j))
        s, _, j = req("GET", API + "/share/%s/events?me=g_inexistente" % code)
        check("share: leer eventos sin union -> 403", s == 403, (s, j))
        s, _, j = req("POST", API + "/share/%s/leave" % code, {"guest_id": gid_admin})
        check("share: retirar a otro participante -> 403", s == 403, (s, j))
        s, _, j = req("POST", API + "/share/%s/op" % code, {"me": gid_admin, "op": {"type": "record_changed"}})
        check("share: op suplantando guest_id -> 403", s == 403, (s, j))
        s, _, j = req("POST", API + "/share/%s/op" % code, {"me": gid_m, "op": {"type": "record_changed"}})
        check("share: op con guest propio -> 200", s == 200, (s, j))
        s, _, j = req("POST", API + "/share/%s/leave" % code, {"guest_id": gid_m})
        check("share: salir con guest propio -> 200", s == 200, (s, j))
        cookies.clear()
        cookies.update(admin_cookies)
        s, _, j = req("POST", API + "/share/%s/close" % code, {})
        check("share: cerrar (host)", s == 200, (s, j))
        _rl_last = None
        for _i in range(10):
            _rl_last, _, _rj = req("POST", API + "/share/%s/join" % (code + "0"), {})
        check("share: 10 joins con codigo invalido -> 404 generico", _rl_last == 404, _rl_last)
        s, _, j = req("POST", API + "/share/%s/join" % code, {})
        check("share: tras 10 fallos -> 429 (rate limit)", s == 429, (s, j))

        # Autorizacion: el miembro no puede ejecutar operaciones administrativas
        s, j = login_as("miembro@imp606.com", "miembro123")
        s, _, j = req("POST", API + "/settings", {"tax_id": "999999999"})
        check("authz: miembro no cambia configuracion fiscal", s == 403, (s, j))
        s, _, j = req("DELETE", API + "/records/" + rec1)
        check("authz: miembro no elimina facturas", s == 403, (s, j))
        s, _, j = req("POST", API + "/records/bulk", {"ids": [rec1], "delete": True})
        check("authz: miembro no borra en masa", s == 403, (s, j))
        s, _, j = req("GET", API + "/backup")
        check("authz: miembro no exporta respaldo completo", s == 403, (s, j))
        s, _, j = req("POST", API + "/backup/import", {"storage": {"dgii-reportes": {"reports": []}}})
        check("authz: miembro no restaura respaldos", s == 403, (s, j))
        s, _, j = req("DELETE", API + "/reports/" + rid)
        check("authz: miembro no elimina reportes", s == 403, (s, j))
        s, _, j = req("POST", rec_url, {"encf": "B0100000301", "rnc_emisor": "101234567", "fecha": TODAY,
                                        "monto_total": 590, "itbis": 90})
        check("authz: miembro si puede crear facturas (operacion)", s == 201, (s, j))
        s, _, j = req("GET", API + "/reports")
        check("authz: miembro si puede leer reportes", s == 200 and bool(j.get("reports")), (s, str(j)[:200]))
        cookies.clear()
        cookies.update(admin_cookies)

        # Aislamiento entre tenants: otra empresa no ve ni toca estos datos
        s, _, comp = req("POST", "/api/companies", {"name": "Otra SRL", "slug": "otra"})
        check("tenant2: empresa creada", s == 201, (s, comp))
        cid2 = comp["company"]["id"]
        s, _, j = req("POST", "/api/users", {"name": "Admin2", "email": "admin2@otra.com",
                                             "password": "admin12345", "role": "admin", "company_id": cid2})
        check("tenant2: usuario creado", s == 201, (s, j))
        s, j = login_as("admin2@otra.com", "admin12345")
        s, _, j = req("GET", API + "/reports")
        check("tenant2: no ve reportes de la otra empresa", s == 200 and j.get("reports") == [], (s, j))
        s, _, j = req("POST", API + "/share/%s/join" % code, {})
        check("tenant2: codigo share de otra empresa -> 404", s == 404, (s, j))
        s, _, j = req("DELETE", API + "/records/" + rec1)
        check("tenant2: factura ajena no existe en su tenant", s == 404, (s, j))
        cookies.clear()
        cookies.update(admin_cookies)

        # Busqueda + dashboard
        s, _, j = req("GET", API + "/search?q=B0100000001")
        check("search: encuentra por e-NCF", s == 200 and any(r["encf"] == "B0100000001" for r in j.get("records") or []), (s, str(j)[:300]))
        s, _, j = req("GET", "/api/dashboard")
        imp_mod = [m for m in j.get("modules") or [] if m["id"] == "impuestos"]
        check("dashboard: modulo impuestos con badge", imp_mod and (imp_mod[0].get("badge") or 0) >= 1, j)

        # Respaldo: semilla historica (E41 con RNC propio y fecha fuera de las
        # reglas actuales) debe restaurarse tal cual, sin revalidar captura.
        hist_payload = {"confirm_legacy": True, "storage": {"dgii-reportes": {"reports": [
            {"id": "r_hist1", "period": "202001", "name": "202001", "createdAt": "2020-02-01T00:00:00",
             "records": [{"id": "f_hist1", "encf": "E410000000777", "rncEmisor": TAX, "rncComprador": TAX,
                          "fechaEmision": "15/01/2020", "montoTotal": 1180, "itbis": 180, "subtotal": 1000,
                          "exento": False, "tipoId": "1. RNC",
                          "tipoBienServicio": "02-GASTOS POR TRABAJOS, SUMINISTROS Y SERVICIOS",
                          "formaPago": "01 - EFECTIVO"}]}]}}}
        s, _, j = req("POST", API + "/backup/import", hist_payload)
        check("backup: restaura registro historico sin revalidar captura",
              s == 200 and j.get("reports") == 1 and j.get("records") == 1 and j.get("verified") is False, (s, j))
        # Respaldo: exportar, borrar reporte, reimportar (round-trip)
        s, _, backup = req("GET", API + "/backup")
        check("backup: exporta JSON con reportes", s == 200 and bool((((backup.get("storage") or {}).get("dgii-reportes") or {}).get("reports"))), (s, str(backup)[:200]))
        check("backup: export firmado HMAC", len(((backup.get("meta") or {}).get("hmac") or "")) == 64, str(backup.get("meta"))[:200])
        s, _, j = req("DELETE", API + "/reports/" + rid)
        check("reporte: eliminar (cascada)", s == 200 and len(j.get("deleted_records") or []) >= 5, (s, j))
        _tampered = json.loads(json.dumps(backup))
        for _r in _tampered["storage"]["dgii-reportes"]["reports"]:
            if _r.get("id") == rid and _r.get("records"):
                _r["records"][0]["montoTotal"] = 999999
        s, _, j = req("POST", API + "/backup/import", _tampered)
        check("backup: manipulado (monto alterado) -> firma invalida", s == 400 and "firma" in j.get("error", ""), (s, j))
        s, _, j = req("GET", API + "/reports/" + rid)
        check("backup: manipulado no restaura nada", s == 404, (s, j))
        s, _, j = req("POST", API + "/backup/import", backup)
        check("backup: reimporta verificado", s == 200 and j.get("records", 0) >= 5 and j.get("verified") is True, (s, j))
        s, _, j = req("GET", API + "/reports/r_hist1")
        _hrec = (j.get("records") or [{}])[0]
        check("backup: historico conserva campos tras round-trip",
              s == 200 and _hrec.get("encf") == "E410000000777" and _hrec.get("rnc_emisor") == TAX and _hrec.get("monto_total") == 1180,
              (s, str(j)[:300]))
        # 2) Restaurar el mismo backup otra vez: idempotente, sin duplicar
        s, _, _before = req("GET", API + "/reports/" + rid)
        _n0 = len(_before.get("records") or [])
        s, _, j = req("POST", API + "/backup/import", backup)
        check("restore2: segundo restore no importa nada", s == 200 and j.get("records") == 0 and j.get("reports") == 0, (s, j))
        s, _, _after = req("GET", API + "/reports/" + rid)
        check("restore2: conteo intacto tras re-restaurar", len(_after.get("records") or []) == _n0, (_n0, len(_after.get("records") or [])))
        # 3+4) Faltan facturas (borrar dos): el restore las reincorpora sin duplicar el resto
        _del2 = [r["id"] for r in (_after.get("records") or [])[:2]]
        for _did in _del2:
            req("DELETE", API + "/records/" + _did)
        s, _, j = req("POST", API + "/backup/import", backup)
        check("restore3: reincorpora solo las facturas faltantes", s == 200 and j.get("records") == 2, (s, j))
        s, _, _after2 = req("GET", API + "/reports/" + rid)
        _encfs = [r["encf"] for r in (_after2.get("records") or [])]
        check("restore3: total restaurado y sin duplicados", len(_encfs) == _n0 and len(set(e.upper() for e in _encfs)) == _n0, (_n0, len(_encfs)))
        # 5) No sobrescribe: cambiar un monto y re-restaurar el backup viejo
        _target = (_after2.get("records") or [])[2]
        s, _, j = req("PATCH", API + "/records/" + _target["id"], {"monto_total": 9999})
        check("restore4: cambio posterior aplicado", s == 200 and j.get("monto_total") == 9999, (s, j))
        s, _, j = req("POST", API + "/backup/import", backup)
        s, _, _chk = req("GET", API + "/records/" + _target["id"])
        check("restore4: el restore no sobrescribe lo existente", s == 200 and j.get("records") == 0 and _chk.get("monto_total") == 9999, (s, _chk))
        # Conflicto de periodo: mismo id de reporte, otro periodo -> 400 sin tocar nada
        _bad = json.loads(json.dumps(backup))
        del _bad["meta"]  # sin firma (legado confirmado): debe disparar el conflicto de periodo, no HMAC
        _bad["confirm_legacy"] = True
        for _r in _bad["storage"]["dgii-reportes"]["reports"]:
            if _r.get("id") == rid:
                _r["period"] = "202001"
        s, _, j = req("POST", API + "/backup/import", _bad)
        check("restore5: conflicto de periodo aborta sin escribir", s == 400 and "conflicto" in j.get("error", ""), (s, j))
        s, _, _after3 = req("GET", API + "/reports/" + rid)
        check("restore5: datos intactos tras el conflicto", len(_after3.get("records") or []) == _n0, (s, len(_after3.get("records") or [])))
        # Conflicto de id de factura: mismo id con otro e-NCF -> 400
        _bad2 = json.loads(json.dumps(backup))
        del _bad2["meta"]  # sin firma (legado confirmado): debe disparar el conflicto de id
        _bad2["confirm_legacy"] = True
        for _r in _bad2["storage"]["dgii-reportes"]["reports"]:
            if _r.get("id") == "r_hist1" and _r.get("records"):
                _r["records"][0]["encf"] = "E410000000778"
        s, _, j = req("POST", API + "/backup/import", _bad2)
        check("restore5: conflicto de id aborta sin escribir", s == 400 and "conflicto" in j.get("error", ""), (s, j))

        # Pagina del modulo
        with urllib.request.urlopen(BASE + "/modules/impuestos/") as resp:
            page = resp.read().decode("utf-8", "replace")
        check("pagina: se sirve bajo /erp/modules/impuestos/ con hub de submódulos",
              "Impuestos" in page and "scanSheet" in page and 'id="hubView"' in page
              and 'id="btnOpen606"' in page and 'data-tab-panel="inicio"' in page
              and 'id="view606Reports"' in page and 'id="btnBackReports"' in page
              and "‹ Volver a reportes" in page and "‹ Volver a impuestos" in page
              and 'id="btnNewReport"' not in page and 'id="btnAddRecordFab"' in page
              and 'id="invTable"' in page and 'id="invTableBody"' in page and 'id="selectAll"' in page
              and 'id="exportMenu"' in page and 'id="actionsMenu"' in page and 'id="btnShare"' not in page
              and 'id="btnImportTxtList"' in page
              and 'id="addInvoiceMenuSheet"' in page and 'data-add-action="manual"' in page
              and 'data-add-action="scan"' in page and 'data-add-action="import"' in page, page[:200])

        with urllib.request.urlopen(BASE + "/modules/impuestos/style.css") as resp:
            css_txt = resp.read().decode("utf-8", "replace")
        with urllib.request.urlopen(BASE + "/app/kit.css") as resp:
            kit_txt = resp.read().decode("utf-8", "replace")
        check("css: familia .item (cards) y .field-error definidas",
              ".item{display:flex" in kit_txt and ".field-error{" in css_txt and ".check-row{" in css_txt
              and ".back-btn{" in css_txt, css_txt[:120])

        golden_check()
        share_unit_check()
        tool_unit_check()
        export_unit_check()
        dgii_unit_check()
        return 1 if fails else 0
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
        shutil.rmtree(tmp, ignore_errors=True)
        print("\n%d fallo(s)" % len(fails))
        if fails:
            print("Fallaron:", ", ".join(fails))


if __name__ == "__main__":
    raise SystemExit(main())
