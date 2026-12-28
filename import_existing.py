#!/usr/bin/env python3
"""Copia los datos de la app original de Gastos al modulo Gastos del ERP.

Solo LEE la base original (SQLite en modo read-only) y copia los archivos
de fotos: nunca escribe ni mueve nada en ../gastos/. Los datos quedan en
erp.db (tablas exp_*) y las fotos en modules/gastos/uploads/.

Uso (desde esta carpeta):
    python3 import_existing.py              # importa si el modulo esta vacio
    python3 import_existing.py --dry-run    # solo muestra conteos
    python3 import_existing.py --force      # borra los datos del modulo y reimporta

Si el ERP no tiene usuarios, se copia el usuario de Gastos (con la misma
clave) para que entres con tus credenciales de siempre.

Con --nomina-vacations importa ademas las vacaciones y los pagos de dias
desde el snapshot de la app original de Nomina a las tablas del modulo
de Nomina (requiere que los empleados ya esten en el ERP).

Con --606 importa los reportes del 606 a la PRIMERA empresa registrada
(su tenant por defecto; no hay opcion para elegir otra empresa) y
--dry-run no modifica la base destino ni crea tablas.
Con --nomina-contracts importa los contratos (salario/puesto por fecha)
del mismo snapshot a pay_contracts del tenant (requiere empleados ya
importados; se mapean por id, cedula o nombre). --force reemplaza.
"""
import argparse
import json
import os
import shutil
import sqlite3
import sys

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
import server  # noqa: E402

MOD_UPLOAD_DIR = os.path.join(BASE, "modules", "gastos", "uploads")
import re as _re
PHOTO_RE = _re.compile(r"^[a-f0-9]+\.(jpg|png|webp|gif|pdf)$")


def ro_conn(path):
    if not os.path.isfile(path):
        return None
    conn = sqlite3.connect("file:%s?mode=ro" % path, uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def table_exists(conn, name):
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None


def count(conn, table):
    if conn is None or not table_exists(conn, table):
        return 0
    return conn.execute('SELECT COUNT(*) c FROM "%s"' % table).fetchone()["c"]


def erp_counts(conn):
    return {
        "usuarios": count(conn, "users"),
        "gastos": count(conn, "exp_expenses"),
        "reportes": count(conn, "exp_reports"),
        "pagos": count(conn, "exp_payments"),
    }


def clear_module_data(conn):
    for t in ("exp_photos", "exp_expenses", "exp_payments", "exp_reports"):
        if table_exists(conn, t):
            conn.execute("DELETE FROM %s" % t)
    removed = 0
    if os.path.isdir(MOD_UPLOAD_DIR):
        for fn in os.listdir(MOD_UPLOAD_DIR):
            if PHOTO_RE.match(fn):
                try:
                    os.unlink(os.path.join(MOD_UPLOAD_DIR, fn))
                    removed += 1
                except OSError:
                    pass
    return removed


def import_gastos(conn, root, dry):
    src = ro_conn(os.path.join(root, "gastos", "gastos.db"))
    if src is None:
        print("  Gastos: no se encontro ../gastos/gastos.db, se omite")
        return {}
    stats = {"usuarios": 0, "gastos": 0, "reportes": 0, "pagos": 0, "fotos": 0}
    if dry:
        stats["usuarios"] = count(src, "users")
        stats["gastos"] = count(src, "expenses")
        stats["reportes"] = count(src, "reports")
        src.close()
        return stats
    user_map = {}
    cur_admin = conn.execute("SELECT id FROM users WHERE role='admin' AND active=1 LIMIT 1").fetchone()
    if count(conn, "users") == 0 and table_exists(src, "users"):
        for u in src.execute("SELECT * FROM users").fetchall():
            if conn.execute("SELECT id FROM users WHERE username=?", (u["username"],)).fetchone():
                continue
            conn.execute("INSERT INTO users (id,name,username,pw,role,active,created_at) VALUES (?,?,?,?,?,?,?)",
                         (u["id"], u["name"], u["username"], u["pw"], u["role"], u["active"], u["created_at"]))
            user_map[u["id"]] = u["id"]
            stats["usuarios"] += 1
    created_by = (cur_admin["id"] if cur_admin else (next(iter(user_map.values())) if user_map else ""))
    if table_exists(src, "settings"):
        row = src.execute("SELECT value FROM settings WHERE key='currency'").fetchone()
        if row:
            server.set_setting(conn, "currency", row["value"])
    sys.path.insert(0, os.path.join(BASE, "modules", "gastos"))
    import module as gastos_mod
    updir_src = os.path.join(root, "gastos", "uploads")
    rep_map = {}
    if table_exists(src, "reports"):
        for r in src.execute("SELECT * FROM reports ORDER BY created_at").fetchall():
            nid = gastos_mod.new_id("r_")
            rep_map[r["id"]] = nid
            keys = set(r.keys())
            paid_cents_src = r["paid_cents"] if "paid_cents" in keys else 0
            conn.execute("""INSERT INTO exp_reports (id,title,notes,status,period_start,period_end,submitted_at,paid_at,paid_note,paid_cents,created_by,created_at,updated_at)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                         (nid, r["title"], r["notes"], r["status"], r["period_start"], r["period_end"],
                          r["submitted_at"], r["paid_at"], r["paid_note"], paid_cents_src or 0,
                          user_map.get(r["created_by"], created_by), r["created_at"], r["updated_at"]))
            stats["reportes"] += 1
    if table_exists(src, "report_payments"):
        for p in src.execute("SELECT * FROM report_payments ORDER BY paid_at, created_at").fetchall():
            if p["report_id"] not in rep_map:
                continue
            pid = p["id"] if not conn.execute("SELECT 1 FROM exp_payments WHERE id=?", (p["id"],)).fetchone() else gastos_mod.new_id("p_")
            conn.execute("INSERT INTO exp_payments (id,report_id,amount_cents,paid_at,note,created_by,created_at) VALUES (?,?,?,?,?,?,?)",
                         (pid, rep_map[p["report_id"]], p["amount_cents"], p["paid_at"], p["note"],
                          user_map.get(p["created_by"], created_by), p["created_at"]))
            stats["pagos"] += 1
    photo_rows = {}
    if table_exists(src, "expense_photos"):
        for r in src.execute("SELECT expense_id, filename, ord FROM expense_photos ORDER BY expense_id, ord").fetchall():
            photo_rows.setdefault(r["expense_id"], []).append(r["filename"])
    if table_exists(src, "expenses"):
        for e in src.execute("SELECT * FROM expenses ORDER BY date, created_at").fetchall():
            nid = gastos_mod.new_id("e_")
            names = photo_rows.get(e["id"]) or ([e["photo"]] if e["photo"] else [])
            copied = []
            for fn in names:
                sp = os.path.join(updir_src, fn)
                if fn and PHOTO_RE.match(fn) and os.path.isfile(sp):
                    os.makedirs(MOD_UPLOAD_DIR, exist_ok=True)
                    dp = os.path.join(MOD_UPLOAD_DIR, fn)
                    if not os.path.exists(dp):
                        shutil.copy2(sp, dp)
                    copied.append(fn)
                    stats["fotos"] += 1
            conn.execute("""INSERT INTO exp_expenses (id,date,description,amount_cents,category,vendor,notes,photo,report_id,created_by,client_id,created_at,updated_at)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                         (nid, e["date"], e["description"], e["amount_cents"], e["category"], e["vendor"], e["notes"],
                          copied[0] if copied else "", rep_map.get(e["report_id"]) if e["report_id"] else None,
                          user_map.get(e["created_by"], created_by), "", e["created_at"], e["updated_at"]))
            conn.executemany("INSERT INTO exp_photos (expense_id,filename,ord) VALUES (?,?,?)",
                             [(nid, fn, i) for i, fn in enumerate(copied)])
            stats["gastos"] += 1
    for old_id, new_id in rep_map.items():
        srcrow = src.execute("SELECT status, paid_at, paid_note FROM reports WHERE id=?", (old_id,)).fetchone()
        if srcrow and srcrow["status"] == "paid":
            pagos = conn.execute("SELECT COALESCE(SUM(amount_cents),0) t FROM exp_payments WHERE report_id=?", (new_id,)).fetchone()["t"]
            total = conn.execute("SELECT COALESCE(SUM(amount_cents),0) t FROM exp_expenses WHERE report_id=?", (new_id,)).fetchone()["t"]
            if pagos < total:
                r2 = conn.execute("SELECT created_at FROM exp_reports WHERE id=?", (new_id,)).fetchone()
                conn.execute("INSERT INTO exp_payments (id,report_id,amount_cents,paid_at,note,created_by,created_at) VALUES (?,?,?,?,?,?,?)",
                             (gastos_mod.new_id("p_"), new_id, total - pagos, srcrow["paid_at"] or r2["created_at"][:10],
                              srcrow["paid_note"] or "", created_by, r2["created_at"]))
                stats["pagos"] += 1
            gastos_mod.sync_paid(conn, new_id)
    src.close()
    return stats


def _dmy_iso(s):
    s = str(s or "").strip()
    m = _re.match(r"^(\d{1,2})[/\-.](\d{1,2})[/\-.](\d{4})$", s)
    return "%s-%s-%s" % (m.group(3), m.group(2).zfill(2), m.group(1).zfill(2)) if m else (s if _re.match(r"^\d{4}-\d{2}-\d{2}$", s) else "")


def _load_impuestos_module():
    import importlib.util
    path = os.path.join(BASE, "modules", "impuestos", "module.py")
    spec = importlib.util.spec_from_file_location("erp_imp606_import", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def import_606(conn, root, dry=False):
    """Copia reportes/facturas/settings desde el snapshot de la app
    original 606-v2 (solo lectura) a f606_* del tenant destino.
    No se importan empresas/usuarios/planes de la original: eso lo pone
    el nucleo ERP (membresias + BD por tenant)."""
    src = ro_conn(os.path.join(root, "606-v2", "606.db"))
    if src is None or not table_exists(src, "snapshots"):
        print("  606: no se encontro snapshot en ../606-v2/606.db, se omite")
        if src:
            src.close()
        return {}
    row = src.execute("SELECT value FROM snapshots LIMIT 1").fetchone()
    src.close()
    if not row:
        return {}
    snap = json.loads(row[0])
    settings = snap.get("settings") or {}
    detected = {"reportes_snapshot": len(snap.get("reports") or []),
                "facturas_snapshot": sum(len(r.get("records") or []) for r in snap.get("reports") or [])}
    print("  606 snapshot: %s; taxId=%s; settings=%s" % (detected, snap.get("taxId") or "(sin)", settings))
    if dry:
        # Simulacion: no se ejecuta init_db ni ninguna escritura en el destino
        # (la conexion puede ser de solo lectura).
        return detected
    imp = _load_impuestos_module()
    imp.init_db(conn)

    def _set(key, value):
        conn.execute("INSERT OR REPLACE INTO settings(key, value) VALUES(?,?)", (key, str(value)))

    class _H(object):
        def setting(self, c, k, d=""):
            r = c.execute("SELECT value FROM settings WHERE key=?", (k,)).fetchone()
            return r[0] if r else d

    # Settings del snapshot -> settings del modulo en el tenant
    if snap.get("taxId"):
        _set("f606_tax_id", imp.digits(snap.get("taxId")))
    if "allowPastDates" in settings:
        _set("f606_allow_past", "0" if settings.get("allowPastDates") in (False, 0, "0") else "1")
    if settings.get("allowedNcfPrefixes") is not None:
        _set("f606_prefixes", str(settings.get("allowedNcfPrefixes") or ""))
    if settings.get("retencionPct") is not None:
        _set("f606_ret_pct", str(settings.get("retencionPct")))
    conn.commit()
    cfg = imp.get_cfg(_H(), conn)

    class _User(dict):
        pass

    user = _User(id="")
    stats = {"reportes": 0, "facturas": 0, "omitidas": 0, "errores": []}
    for rep in snap.get("reports") or []:
        if not isinstance(rep, dict):
            continue
        rid = str(rep.get("id") or "")
        period = str(rep.get("period") or "").strip()
        name = str(rep.get("name") or period)[:80] or period
        created = str(rep.get("createdAt") or "")[:19] or imp.now_iso()
        if not rid or conn.execute("SELECT 1 FROM f606_reports WHERE id=?", (rid,)).fetchone():
            report = imp.get_report_row(conn, rid) if rid else None
            if not report:
                continue
        else:
            conn.execute("INSERT OR IGNORE INTO f606_reports (id,period,name,created_by,created_at,updated_at) VALUES (?,?,?,?,?,?)",
                         (rid, period, name, "", created, created))
            report = imp.get_report_row(conn, rid)
        stats["reportes"] += 1
        snap_cents = 0
        for rec in rep.get("records") or []:
            if not isinstance(rec, dict):
                stats["omitidas"] += 1
                continue
            try:
                snap_cents += int(round(float(rec.get("montoTotal") or 0) * 100))
            except (TypeError, ValueError):
                pass
            payload = {
                "id": rec.get("id"), "encf": rec.get("encf"), "rncEmisor": rec.get("rncEmisor"),
                "rncComprador": rec.get("rncComprador"), "fechaEmision": rec.get("fechaEmision"),
                "montoTotal": rec.get("montoTotal"), "itbis": rec.get("itbis"),
                "subtotal": rec.get("subtotal"), "exento": rec.get("exento"),
                "fechaFirma": rec.get("fechaFirma"), "codigoSeguridad": rec.get("codigoSeguridad"),
                "tipoId": rec.get("tipoId"), "tipoBienServicio": rec.get("tipoBienServicio"),
                "montoServicios": rec.get("montoServicios"), "montoBienes": rec.get("montoBienes"),
                "ncfModificado": rec.get("ncfModificado"), "itbisRetenido": rec.get("itbisRetenido"),
                "itbisProporcional": rec.get("itbisProporcional"), "itbisCosto": rec.get("itbisCosto"),
                "itbisPercibido": rec.get("itbisPercibido"), "isc": rec.get("isc"),
                "otrosImpuestos": rec.get("otrosImpuestos"), "propinaLegal": rec.get("propinaLegal"),
                "tipoRetencionIsr": rec.get("tipoRetencionIsr"),
                "montoRetencionRenta": rec.get("montoRetencionRenta"),
                "isrPercibido": rec.get("isrPercibido"), "formaPago": rec.get("formaPago"),
                "_retencion_pct": cfg["retencion_pct"],
            }
            # "legacy": filas ya guardadas en la original (p. ej. E41 viejos
            # con el RNC de la empresa) se migran tal cual, sin revalidar la
            # regla RNC que llego despues; el resto de validaciones si aplica.
            out, errs, _code = imp._create_record_validated(conn, cfg, user, report, payload, source="legacy")
            if out:
                stats["facturas"] += 1
            else:
                stats["omitidas"] += 1
                if len(stats["errores"]) < 10:
                    stats["errores"].append("%s: %s" % (rec.get("encf") or "?", next(iter(errs.values())) if errs else "error"))
        dbrow = conn.execute("SELECT COUNT(*) c, COALESCE(SUM(monto_total_cents),0) s FROM f606_invoices WHERE report_id=?",
                             (report["id"],)).fetchone()
        print("  reporte %s: snapshot RD$ %.2f vs BD RD$ %.2f (%d facturas)" %
              (report["period"], snap_cents / 100, (dbrow["s"] or 0) / 100, dbrow["c"]))
    conn.commit()
    return stats


def import_nom_vacations(conn, root):
    """Copia vacaciones y pago de dias desde el snapshot de la app original
    de Nomina (solo lectura) a las tablas del modulo de Nomina."""
    src = ro_conn(os.path.join(root, "nominapp", "nomina.db"))
    if src is None or not table_exists(src, "snapshots"):
        print("  Nomina: no se encontro snapshot en ../nominapp/nomina.db, se omite")
        if src:
            src.close()
        return {}
    row = src.execute("SELECT value FROM snapshots LIMIT 1").fetchone()
    src.close()
    if not row:
        return {}
    snap = json.loads(row[0])
    sys.path.insert(0, os.path.join(BASE, "modules", "nomina"))
    import module as nom_mod
    nom_mod.init_db(conn)
    stats = {"vacaciones": 0, "pagos": 0, "omitidos": 0}
    if count(conn, "pay_vacations") or count(conn, "pay_vacation_payouts"):
        print("  Nomina: el modulo ya tiene vacaciones; usa --force para reemplazarlas.")
        return stats
    emp_by_id, emp_by_ced, emp_by_name = {}, {}, {}
    for e in conn.execute("SELECT id, cedula, nombre FROM pay_employees").fetchall():
        emp_by_id[e["id"]] = e["id"]
        if e["cedula"]:
            emp_by_ced[e["cedula"]] = e["id"]
        emp_by_name[e["nombre"].strip().lower()] = e["id"]

    def resolve(old_id):
        if old_id in emp_by_id:
            return emp_by_id[old_id]
        return None

    snap_emps = {e.get("id"): e for e in snap.get("employees") or []}
    def map_emp(old_id):
        got = resolve(old_id)
        if got:
            return got
        se = snap_emps.get(old_id) or {}
        if se.get("cedula") in emp_by_ced:
            return emp_by_ced[se["cedula"]]
        return emp_by_name.get(str(se.get("nombre") or "").strip().lower())

    ts = nom_mod.now_iso()
    for v in snap.get("vacations") or []:
        eid = map_emp(v.get("empleadoId"))
        inicio = _dmy_iso(v.get("inicio") or "")
        if not eid or not inicio:
            stats["omitidos"] += 1
            continue
        conn.execute("INSERT OR IGNORE INTO pay_vacations (id,empleado_id,inicio,fin,dias,nota,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?)",
                     (v.get("id") or nom_mod.new_id("vac_"), eid, inicio, _dmy_iso(v.get("fin") or ""),
                      float(v.get("dias") or 0), str(v.get("nota") or "")[:200], ts, ts))
        stats["vacaciones"] += 1
    for p in snap.get("vacationPayouts") or []:
        eid = map_emp(p.get("empleadoId"))
        fecha = _dmy_iso(p.get("fecha") or "")
        if not eid or not fecha:
            stats["omitidos"] += 1
            continue
        conn.execute("INSERT OR IGNORE INTO pay_vacation_payouts (id,empleado_id,fecha,dias,monto_cents,nota,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?)",
                     (p.get("id") or nom_mod.new_id("vp_"), eid, fecha, float(p.get("dias") or 0),
                      int(round(float(p.get("monto") or 0) * 100)), str(p.get("nota") or "")[:200], ts, ts))
        stats["pagos"] += 1
    return stats


def _tenant_conn():
    """Conexion a la BD de la primera empresa (los datos del modulo viven
    en tenants/<empresa>.db desde la multitenencia)."""
    core = server.get_db()
    try:
        crow = core.execute("SELECT id FROM companies ORDER BY created_at LIMIT 1").fetchone()
    finally:
        core.close()
    if not crow:
        return None
    return server.tenant_db(crow["id"])


def import_nom_contracts(conn, root):
    """Copia los contratos desde el snapshot de la app original de Nomina
    (solo lectura del origen) a pay_contracts del modulo."""
    src = ro_conn(os.path.join(root, "nominapp", "nomina.db"))
    if src is None or not table_exists(src, "snapshots"):
        print("  Nomina: no se encontro snapshot en ../nominapp/nomina.db, se omite")
        if src:
            src.close()
        return {}
    row = src.execute("SELECT value FROM snapshots LIMIT 1").fetchone()
    src.close()
    if not row:
        return {}
    snap = json.loads(row[0])
    sys.path.insert(0, os.path.join(BASE, "modules", "nomina"))
    import module as nom_mod
    nom_mod.init_db(conn)
    stats = {"contratos": 0, "omitidos": 0}
    if count(conn, "pay_contracts"):
        print("  Nomina: el modulo ya tiene contratos; usa --force para reemplazarlos.")
        return stats
    emp_by_id, emp_by_ced, emp_by_name = {}, {}, {}
    for e in conn.execute("SELECT id, cedula, nombre FROM pay_employees").fetchall():
        emp_by_id[e["id"]] = e["id"]
        if e["cedula"]:
            emp_by_ced[e["cedula"]] = e["id"]
        emp_by_name[e["nombre"].strip().lower()] = e["id"]
    snap_emps = {e.get("id"): e for e in snap.get("employees") or []}

    def map_emp(old_id):
        if old_id in emp_by_id:
            return emp_by_id[old_id]
        se = snap_emps.get(old_id) or {}
        if se.get("cedula") in emp_by_ced:
            return emp_by_ced[se["cedula"]]
        return emp_by_name.get(str(se.get("nombre") or "").strip().lower())

    ts = nom_mod.now_iso()
    for c in snap.get("contracts") or []:
        eid = map_emp(c.get("empleadoId"))
        inicio = _dmy_iso(c.get("inicio") or "")
        try:
            salario_cents = int(round(float(c.get("salario") or 0) * 100))
        except (TypeError, ValueError):
            salario_cents = 0
        if not eid or not inicio or salario_cents <= 0:
            stats["omitidos"] += 1
            continue
        conn.execute("""INSERT OR IGNORE INTO pay_contracts
            (id,empleado_id,salario_cents,puesto,inicio,fin,tipo_salida,motivo_salida,nota,created_at,updated_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                     (str(c.get("id") or nom_mod.new_id("ct_")), eid, salario_cents,
                      str(c.get("puesto") or "")[:80], inicio, _dmy_iso(c.get("fin") or ""),
                      str(c.get("tipoSalida") or "")[:40], str(c.get("motivoSalida") or "")[:200],
                      str(c.get("nota") or "")[:200], ts, ts))
        stats["contratos"] += 1
    return stats


def main():
    ap = argparse.ArgumentParser(description="Importa Gastos (modulo) al ERP (solo lectura de origen)")
    ap.add_argument("--root", default=os.path.dirname(BASE), help="carpeta con gastos/")
    ap.add_argument("--dry-run", action="store_true", help="solo mostrar conteos, no escribir")
    ap.add_argument("--force", action="store_true", help="borrar los datos del modulo Gastos y reimportar")
    ap.add_argument("--nomina-vacations", action="store_true", help="importar vacaciones/pagos desde la app original de Nomina y salir")
    ap.add_argument("--nomina-contracts", action="store_true", help="importar contratos desde la app original de Nomina y salir")
    ap.add_argument("--606", action="store_true", help="importar reportes/facturas 606 desde la app original al tenant y salir")
    args = ap.parse_args()

    conn = server.get_db()
    try:
        if args.__dict__.get("606"):
            # LIMITACION EXPLICITA: el importador 606 solo escribe en la PRIMERA
            # empresa registrada (tenant destino por defecto del ERP). No hay
            # parametro para elegir otra empresa; --dry-run no modifica nada.
            _core = server.get_db()
            try:
                _crow = _core.execute("SELECT id, name FROM companies ORDER BY created_at LIMIT 1").fetchone()
            finally:
                _core.close()
            if not _crow:
                print("  Sin empresas en el ERP: crea la primera empresa (setup) antes de importar el 606.")
                return 1
            print("Destino 606: primera empresa registrada = %s (%s)" % (_crow["name"], _crow["id"]))
            if args.dry_run:
                _tcp = os.path.join(BASE, "tenants", _crow["id"] + ".db")
                _ro = ro_conn(_tcp)
                _mem = None
                if _ro is None:
                    _mem = sqlite3.connect(":memory:")
                    _ro = _mem
                try:
                    print("Importando 606 en seco (dry-run, sin escrituras)...")
                    stats = import_606(_ro, args.root, dry=True)
                    print("  606 (dry-run): %s" % stats)
                finally:
                    _ro.close()
                return 0
            tconn = _tenant_conn()
            if tconn is None:
                print("  Sin empresas en el ERP: crea la primera empresa (setup) antes de importar el 606.")
                return 1
            try:
                imp = _load_impuestos_module()
                imp.init_db(tconn)
                if args.force:
                    tconn.execute("DELETE FROM f606_invoices")
                    tconn.execute("DELETE FROM f606_reports")
                    tconn.commit()
                print("Importando 606 (solo lectura del origen)...")
                stats = import_606(tconn, args.root, dry=False)
                print("  606: %s" % stats)
                tconn.commit()
                print("Listo. La app original 606-v2 no fue tocada (solo lectura).")
            finally:
                tconn.close()
            return 0
        if args.nomina_vacations or args.nomina_contracts:
            tconn = _tenant_conn()
            if tconn is None:
                print("  Sin empresas en el ERP: crea la primera empresa (setup) antes de importar Nomina.")
                return 1
            try:
                sys.path.insert(0, os.path.join(BASE, "modules", "nomina"))
                import module as _nom
                _nom.init_db(tconn)
                if args.nomina_contracts:
                    if args.force:
                        tconn.execute("DELETE FROM pay_contracts")
                        tconn.commit()
                    print("Importando contratos de Nomina (solo lectura del origen)...")
                    print("  Contratos Nomina: %s" % import_nom_contracts(tconn, args.root))
                else:
                    if args.force:
                        tconn.execute("DELETE FROM pay_vacation_payouts")
                        tconn.execute("DELETE FROM pay_vacations")
                        tconn.commit()
                    print("Importando vacaciones de Nomina (solo lectura del origen)...")
                    print("  Vacaciones Nomina: %s" % import_nom_vacations(tconn, args.root))
                tconn.commit()
            finally:
                tconn.close()
            return 0
        # asegura las tablas del modulo (su init_db es del modulo, no del nucleo)
        sys.path.insert(0, os.path.join(BASE, "modules", "gastos"))
        import module as gastos_mod
        gastos_mod.init_db(conn)
        actuales = erp_counts(conn)
        src = ro_conn(os.path.join(args.root, "gastos", "gastos.db"))
        origen = {"usuarios": count(src, "users"), "gastos": count(src, "expenses"), "reportes": count(src, "reports")}
        if src:
            src.close()
        print("ERP ahora (modulo Gastos): %s" % actuales)
        print("Origen Gastos: %s" % origen)
        if args.dry_run:
            print("\n(dry-run: no se escribio nada)")
            return 0
        if actuales["gastos"] and not args.force:
            print("\nEl modulo Gastos ya tiene datos. Usa --force para borrarlos y reimportar.")
            return 2
        if args.force:
            n = clear_module_data(conn)
            print("Datos del modulo Gastos borrados (%d foto(s) eliminadas). Los usuarios del ERP se conservan." % n)
            conn.commit()
        print("\nImportando Gastos...")
        s = import_gastos(conn, args.root, dry=False)
        print("  Gastos: %s" % s)
        conn.commit()
        print("\nERP despues de importar: %s" % erp_counts(conn))
        print("Listo. La app original de Gastos no fue tocada (solo lectura).")
        return 0
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
