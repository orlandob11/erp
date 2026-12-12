"""Modulo Nomina (independiente del nucleo ERP).

El nucleo descubre este modulo desde modules/nomina/module.json, ejecuta
init_db() y monta las rutas de register(). No importa nada del nucleo:
recibe `ctx` y el handler `h` por ruta (h.json, h.body, h.require_auth,
h.db, h.setting...).

Tablas propias: pay_employees, pay_periods, pay_entries, pay_deductions,
pay_holidays. Tasas en la tabla settings del nucleo (claves dias_mes,
horas_jornada, rec_extra, rec_100, rec_noct), igual que en las versiones
anteriores, para conservar los datos ya importados.
API propia:     /api/modules/nomina/*
Pagina propia:  /modules/nomina/  (app/)

Calculo (el mismo de Nóminapp): sueldo quincenal = mensual/2; valor hora =
(mensual/dias_mes)/horas_jornada; cada recargo se aplica sobre el valor
hora. Domingos y feriados: toda hora trabajada va al 100%.
"""
import csv
import io
import os
import re
import secrets
import time
from datetime import date as _date

BASE = os.path.dirname(os.path.abspath(__file__))
DATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")


def init_db(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS pay_employees (
        id TEXT PRIMARY KEY, nombre TEXT NOT NULL DEFAULT '', cedula TEXT NOT NULL DEFAULT '',
        telefono TEXT NOT NULL DEFAULT '', puesto TEXT NOT NULL DEFAULT '',
        salario_cents INTEGER NOT NULL DEFAULT 0, banco TEXT NOT NULL DEFAULT '',
        cuenta TEXT NOT NULL DEFAULT '', fecha_nacimiento TEXT NOT NULL DEFAULT '',
        fecha_ingreso TEXT NOT NULL DEFAULT '', estado TEXT NOT NULL DEFAULT 'activo',
        created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS pay_periods (
        id TEXT PRIMARY KEY, year INTEGER NOT NULL, month INTEGER NOT NULL, half INTEGER NOT NULL,
        pagada INTEGER NOT NULL DEFAULT 0, fecha_pago TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL, UNIQUE(year, month, half))""")
    conn.execute("""CREATE TABLE IF NOT EXISTS pay_entries (
        id TEXT PRIMARY KEY, period_id TEXT NOT NULL REFERENCES pay_periods(id) ON DELETE CASCADE,
        empleado_id TEXT NOT NULL REFERENCES pay_employees(id) ON DELETE CASCADE,
        fecha TEXT NOT NULL DEFAULT '', extra35 REAL NOT NULL DEFAULT 0,
        extra100 REAL NOT NULL DEFAULT 0, noct REAL NOT NULL DEFAULT 0,
        aus_horas REAL NOT NULL DEFAULT 0, aus_pagadas INTEGER NOT NULL DEFAULT 0,
        nota TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
        UNIQUE(period_id, empleado_id, fecha))""")
    conn.execute("""CREATE TABLE IF NOT EXISTS pay_deductions (
        id TEXT PRIMARY KEY, period_id TEXT NOT NULL REFERENCES pay_periods(id) ON DELETE CASCADE,
        empleado_id TEXT NOT NULL REFERENCES pay_employees(id) ON DELETE CASCADE,
        monto_cents INTEGER NOT NULL DEFAULT 0, nota TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS pay_holidays (
        id TEXT PRIMARY KEY, fecha TEXT NOT NULL UNIQUE, nombre TEXT NOT NULL DEFAULT '')""")
    conn.execute("""CREATE TABLE IF NOT EXISTS pay_vacations (
        id TEXT PRIMARY KEY, empleado_id TEXT NOT NULL REFERENCES pay_employees(id) ON DELETE CASCADE,
        inicio TEXT NOT NULL DEFAULT '', fin TEXT NOT NULL DEFAULT '',
        dias REAL NOT NULL DEFAULT 0, nota TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS pay_vacation_payouts (
        id TEXT PRIMARY KEY, empleado_id TEXT NOT NULL REFERENCES pay_employees(id) ON DELETE CASCADE,
        fecha TEXT NOT NULL DEFAULT '', dias REAL NOT NULL DEFAULT 0,
        monto_cents INTEGER NOT NULL DEFAULT 0, nota TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""")
    conn.commit()


def now_iso():
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime())


def new_id(prefix):
    return prefix + secrets.token_hex(8)


def clean_str(v, maxlen):
    return str(v or "").strip()[:maxlen]


def valid_date(s):
    m = DATE_RE.match(str(s or ""))
    if not m:
        return False
    try:
        d = _date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return False
    return 2000 <= d.year <= 2100


def iso_from_any(s):
    s = str(s or "").strip()
    if valid_date(s):
        return s
    m = re.match(r"^(\d{1,2})[/\-.](\d{1,2})[/\-.](\d{4})$", s)
    if m:
        cand = "%s-%s-%s" % (m.group(3), m.group(2).zfill(2), m.group(1).zfill(2))
        return cand if valid_date(cand) else ""
    m = re.match(r"^(\d{4})(\d{2})(\d{2})$", s)
    if m:
        cand = "%s-%s-%s" % (m.group(1), m.group(2), m.group(3))
        return cand if valid_date(cand) else ""
    return ""


def is_sunday(iso):
    if not valid_date(iso):
        return False
    y, m, d = (int(x) for x in iso.split("-"))
    return _date(y, m, d).weekday() == 6


def money_cents(data, *names):
    for n in names:
        if data.get(n) is not None and data.get(n) != "":
            try:
                raw = float(str(data[n]).replace(",", ""))
            except (TypeError, ValueError):
                return None
            return int(round(raw)) if n.endswith("_cents") else int(round(raw * 100))
    return None


def money(s):
    return (s or 0) / 100


# ---- tasas y calculo ----
def pay_settings(conn, ctx):
    def fnum(k, d):
        try:
            return float(ctx.setting(conn, k, str(d)))
        except (TypeError, ValueError):
            return d
    return {"dias_mes": fnum("dias_mes", 23.83) or 23.83, "horas_jornada": fnum("horas_jornada", 8) or 8,
            "rec_extra": fnum("rec_extra", 35), "rec_100": fnum("rec_100", 100), "rec_noct": fnum("rec_noct", 54)}


def public_employee(row):
    return {"id": row["id"], "nombre": row["nombre"], "cedula": row["cedula"], "telefono": row["telefono"],
            "puesto": row["puesto"], "salario_cents": row["salario_cents"], "salario": money(row["salario_cents"]),
            "banco": row["banco"], "cuenta": row["cuenta"], "fecha_nacimiento": row["fecha_nacimiento"],
            "fecha_ingreso": row["fecha_ingreso"], "estado": row["estado"],
            "created_at": row["created_at"], "updated_at": row["updated_at"]}


def calc_pay(conn, period, emp, settings):
    s = settings
    mensual = emp["salario_cents"] / 100
    diario = mensual / s["dias_mes"]
    hora = diario / s["horas_jornada"]
    rates = {"mensual": mensual, "hora": hora,
             "v_extra": hora * (1 + s["rec_extra"] / 100), "v_100": hora * (1 + s["rec_100"] / 100),
             "v_noct": hora * (1 + s["rec_noct"] / 100)}
    holidays = {r["fecha"] for r in conn.execute("SELECT fecha FROM pay_holidays").fetchall()}
    e35 = e100 = noct = aus = 0.0
    for en in conn.execute("SELECT * FROM pay_entries WHERE period_id=? AND empleado_id=?", (period["id"], emp["id"])).fetchall():
        fecha = en["fecha"]
        if is_sunday(fecha) or fecha in holidays:
            e100 += (en["extra35"] or 0) + (en["extra100"] or 0) + (en["noct"] or 0)
        else:
            e35 += en["extra35"] or 0
            e100 += en["extra100"] or 0
            noct += en["noct"] or 0
        if not en["aus_pagadas"]:
            aus += en["aus_horas"] or 0
    desc = conn.execute("SELECT COALESCE(SUM(monto_cents),0) t FROM pay_deductions WHERE period_id=? AND empleado_id=?",
                        (period["id"], emp["id"])).fetchone()["t"]
    fijo = mensual / 2
    m_extra, m100, mnoct, maus = e35 * rates["v_extra"], e100 * rates["v_100"], noct * rates["v_noct"], aus * hora
    total = fijo + m_extra + m100 + mnoct - maus - desc / 100
    return {"empleado_id": emp["id"], "fijo_cents": int(round(fijo * 100)),
            "horas": {"e35": e35, "e100": e100, "noct": noct, "aus": aus},
            "m_extra_cents": int(round(m_extra * 100)), "m100_cents": int(round(m100 * 100)),
            "m_noct_cents": int(round(mnoct * 100)), "m_aus_cents": int(round(maus * 100)),
            "otros_desc_cents": desc, "total_cents": int(round(total * 100))}


def public_period(row, conn=None, ctx=None):
    out = {"id": row["id"], "year": row["year"], "month": row["month"], "half": row["half"],
           "pagada": bool(row["pagada"]), "fecha_pago": row["fecha_pago"], "created_at": row["created_at"]}
    if conn is not None:
        s = pay_settings(conn, ctx)
        emps = conn.execute("SELECT * FROM pay_employees WHERE estado='activo' ORDER BY nombre").fetchall()
        out["total_cents"] = sum(calc_pay(conn, row, e, s)["total_cents"] for e in emps)
        out["employees"] = len(emps)
    return out


def dashboard(conn, ctx):
    pend = conn.execute("SELECT COUNT(*) c FROM pay_periods WHERE pagada=0").fetchone()["c"]
    active = conn.execute("SELECT COUNT(*) c FROM pay_employees WHERE estado='activo'").fetchone()["c"]
    return {"badge": pend,
            "sub": ("%d quincena(s) pendiente(s)" % pend) if pend else ("%d empleado(s) activo(s)" % active)}


# ---- vacaciones (misma logica que la app original) ----
def _date_of(iso):
    if not valid_date(iso):
        return None
    y, m, d = (int(x) for x in iso.split("-"))
    return _date(y, m, d)


def vacation_workdays(inicio_iso, fin_iso, holidays):
    a, b = _date_of(inicio_iso), _date_of(fin_iso)
    if not a or not b or b < a:
        return 0.0
    total = 0.0
    cur = a
    while cur <= b:
        dow = cur.weekday()  # lun=0 ... dom=6
        iso = cur.isoformat()
        if dow != 6 and iso not in holidays:
            total += 0.5 if dow == 5 else 1.0
        cur = _date.fromordinal(cur.toordinal() + 1)
    return round(total * 2) / 2


def service_years(fecha_ingreso_iso, ref=None):
    a = _date_of(fecha_ingreso_iso)
    if not a:
        return 0
    t = ref or _date.today()
    y = t.year - a.year
    if (t.month, t.day) < (a.month, a.day):
        y -= 1
    return max(0, y)


def _round_half(x):
    return round(float(x or 0) * 2) / 2


def vacation_assignments(emp, taken_rows, payout_rows, holidays):
    """FIFO por año de servicio (14 dias/ano): devuelve balances por año."""
    ing = _date_of(emp["fecha_ingreso"]) if emp else None
    if not ing:
        return []
    years = service_years(emp["fecha_ingreso"])
    used = 0.0
    for v in taken_rows:
        used += vacation_workdays(v["inicio"], v["fin"], holidays) if v["fin"] else _round_half(v["dias"])
    for p in payout_rows:
        used += _round_half(p["dias"])
    out = []
    remaining = used
    for y in range(years):
        from datetime import timedelta
        start = _date(ing.year + y, ing.month, ing.day)
        end = _date(ing.year + y + 1, ing.month, ing.day) - timedelta(days=1)
        take = min(14.0, remaining)
        remaining -= take
        out.append({"year": y + 1, "accrued": 14.0, "taken": _round_half(take),
                    "balance": _round_half(14.0 - take), "start": start.isoformat(), "end": end.isoformat()})
    return out


def vacation_balance(conn, ctx, emp):
    holidays = {r["fecha"] for r in conn.execute("SELECT fecha FROM pay_holidays").fetchall()}
    taken_rows = conn.execute("SELECT * FROM pay_vacations WHERE empleado_id=? ORDER BY inicio", (emp["id"],)).fetchall()
    payout_rows = conn.execute("SELECT * FROM pay_vacation_payouts WHERE empleado_id=? ORDER BY fecha", (emp["id"],)).fetchall()
    balances = vacation_assignments(emp, taken_rows, payout_rows, holidays)
    accrued = sum(b["accrued"] for b in balances)
    taken = sum((vacation_workdays(v["inicio"], v["fin"], holidays) if v["fin"] else _round_half(v["dias"])) for v in taken_rows)
    paid = sum(_round_half(p["dias"]) for p in payout_rows)
    balance = sum(b["balance"] for b in balances)
    return {"years": len(balances), "accrued": accrued, "taken": _round_half(taken),
            "paid": _round_half(paid), "balance": _round_half(balance), "year_balances": balances}


def vacation_status(inicio_iso, fin_iso, dias):
    ini = _date_of(inicio_iso)
    if not ini:
        return {"key": "tomada", "label": "Tomada", "color": "#6B6B70"}
    if fin_iso and valid_date(fin_iso):
        fin = _date_of(fin_iso)
    else:
        from datetime import timedelta
        fin = ini + timedelta(days=max(1, int(float(dias or 1))) - 1)
    today = _date.today()
    if today < ini:
        return {"key": "planificada", "label": "Planificada", "color": "#0A84FF"}
    if ini <= today <= fin:
        return {"key": "en-curso", "label": "En curso", "color": "#FF9500"}
    return {"key": "tomada", "label": "Tomada", "color": "#27864A"}


def public_vacation(row):
    return {"id": row["id"], "empleado_id": row["empleado_id"], "inicio": row["inicio"],
            "fin": row["fin"], "dias": row["dias"], "nota": row["nota"],
            "created_at": row["created_at"], "updated_at": row["updated_at"]}


def public_payout(row):
    return {"id": row["id"], "empleado_id": row["empleado_id"], "fecha": row["fecha"],
            "dias": row["dias"], "monto_cents": row["monto_cents"], "monto": money(row["monto_cents"]),
            "nota": row["nota"], "created_at": row["created_at"], "updated_at": row["updated_at"]}


# ---- rutas ----
def get_employees(h, m, q):
    if not h.require_auth():
        return
    search = (q.get("q") or [""])[0].strip()
    conn = h.db()
    try:
        if search:
            rows = conn.execute("SELECT * FROM pay_employees WHERE nombre LIKE ? OR cedula LIKE ? ORDER BY nombre",
                                ("%" + search + "%", "%" + search + "%")).fetchall()
        else:
            rows = conn.execute("SELECT * FROM pay_employees ORDER BY estado DESC, nombre").fetchall()
        h.json({"employees": [public_employee(r) for r in rows]})
    finally:
        conn.close()


def post_employee(h, m, q):
    if not h.require_auth():
        return
    data = h.body()
    if data is None:
        return h.json({"error": "datos invalidos"}, 400)
    nombre = clean_str(data.get("nombre") or data.get("name"), 120)
    salario = money_cents(data, "salario_cents", "salario", "salario_mensual")
    if not nombre or salario is None or salario < 0:
        return h.json({"error": "nombre y salario mensual requeridos"}, 400)
    conn = h.db()
    try:
        eid, ts = new_id("emp_"), now_iso()
        conn.execute("""INSERT INTO pay_employees (id,nombre,cedula,telefono,puesto,salario_cents,banco,cuenta,fecha_nacimiento,fecha_ingreso,estado,created_at,updated_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                     (eid, nombre, clean_str(data.get("cedula"), 20), clean_str(data.get("telefono"), 30),
                      clean_str(data.get("puesto"), 80), salario, clean_str(data.get("banco"), 40),
                      clean_str(data.get("cuenta"), 40), iso_from_any(clean_str(data.get("fecha_nacimiento"), 20)),
                      iso_from_any(clean_str(data.get("fecha_ingreso"), 20)),
                      "inactivo" if data.get("estado") == "inactivo" else "activo", ts, ts))
        conn.commit()
        row = conn.execute("SELECT * FROM pay_employees WHERE id=?", (eid,)).fetchone()
        h.json({"employee": public_employee(row)}, 201)
    finally:
        conn.close()


def patch_employee(h, m, q):
    if not h.require_auth():
        return
    data = h.body()
    if data is None:
        return h.json({"error": "datos invalidos"}, 400)
    conn = h.db()
    try:
        row = conn.execute("SELECT * FROM pay_employees WHERE id=?", (m.group(1),)).fetchone()
        if not row:
            return h.json({"error": "empleado no encontrado"}, 404)
        salario = money_cents(data, "salario_cents", "salario")
        if salario is None:
            salario = row["salario_cents"]
        conn.execute("""UPDATE pay_employees SET nombre=?, cedula=?, telefono=?, puesto=?, salario_cents=?,
            banco=?, cuenta=?, fecha_nacimiento=?, fecha_ingreso=?, estado=?, updated_at=? WHERE id=?""",
                     (clean_str(data.get("nombre", row["nombre"]), 120), clean_str(data.get("cedula", row["cedula"]), 20),
                      clean_str(data.get("telefono", row["telefono"]), 30), clean_str(data.get("puesto", row["puesto"]), 80),
                      salario, clean_str(data.get("banco", row["banco"]), 40), clean_str(data.get("cuenta", row["cuenta"]), 40),
                      iso_from_any(clean_str(data.get("fecha_nacimiento", row["fecha_nacimiento"]), 20)),
                      iso_from_any(clean_str(data.get("fecha_ingreso", row["fecha_ingreso"]), 20)),
                      "inactivo" if data.get("estado", row["estado"]) == "inactivo" else "activo",
                      now_iso(), row["id"]))
        conn.commit()
        r2 = conn.execute("SELECT * FROM pay_employees WHERE id=?", (row["id"],)).fetchone()
        h.json({"employee": public_employee(r2)})
    finally:
        conn.close()


def delete_employee(h, m, q):
    if not h.require_auth():
        return
    conn = h.db()
    try:
        used = conn.execute("SELECT COUNT(*) c FROM pay_entries WHERE empleado_id=?", (m.group(1),)).fetchone()["c"]
        if used:
            conn.execute("UPDATE pay_employees SET estado='inactivo', updated_at=? WHERE id=?", (now_iso(), m.group(1)))
            conn.commit()
            h.json({"ok": True, "deactivated": True})
        else:
            conn.execute("DELETE FROM pay_employees WHERE id=?", (m.group(1),))
            conn.commit()
            h.json({"ok": True})
    finally:
        conn.close()


def get_periods(h, m, q):
    if not h.require_auth():
        return
    conn = h.db()
    try:
        rows = conn.execute("SELECT * FROM pay_periods ORDER BY year DESC, month DESC, half DESC").fetchall()
        ctx = _CTX[0]
        h.json({"periods": [public_period(r, conn, ctx) for r in rows]})
    finally:
        conn.close()


def post_period(h, m, q):
    if not h.require_auth():
        return
    data = h.body()
    if data is None:
        return h.json({"error": "datos invalidos"}, 400)
    try:
        year, month, half = int(data.get("year")), int(data.get("month")), int(data.get("half"))
    except (TypeError, ValueError):
        return h.json({"error": "quincena invalida"}, 400)
    if not (2000 <= year <= 2100 and 1 <= month <= 12 and half in (1, 2)):
        return h.json({"error": "quincena invalida"}, 400)
    conn = h.db()
    try:
        if conn.execute("SELECT id FROM pay_periods WHERE year=? AND month=? AND half=?", (year, month, half)).fetchone():
            return h.json({"error": "esa quincena ya existe"}, 409)
        pid = new_id("per_")
        conn.execute("INSERT INTO pay_periods (id,year,month,half,created_at) VALUES (?,?,?,?,?)",
                     (pid, year, month, half, now_iso()))
        conn.commit()
        row = conn.execute("SELECT * FROM pay_periods WHERE id=?", (pid,)).fetchone()
        h.json({"period": public_period(row, conn, _CTX[0])}, 201)
    finally:
        conn.close()


def get_period(h, m, q):
    if not h.require_auth():
        return
    conn = h.db()
    try:
        row = conn.execute("SELECT * FROM pay_periods WHERE id=?", (m.group(1),)).fetchone()
        if not row:
            return h.json({"error": "quincena no encontrada"}, 404)
        ctx = _CTX[0]
        s = pay_settings(conn, ctx)
        per = public_period(row, conn, ctx)
        lines = []
        for e in conn.execute("SELECT * FROM pay_employees WHERE estado='activo' ORDER BY nombre").fetchall():
            c = calc_pay(conn, row, e, s)
            c["empleado"] = public_employee(e)
            lines.append(c)
        entries = [{"id": r["id"], "period_id": r["period_id"], "empleado_id": r["empleado_id"],
                    "fecha": r["fecha"], "extra35": r["extra35"], "extra100": r["extra100"],
                    "noct": r["noct"], "aus_horas": r["aus_horas"], "aus_pagadas": bool(r["aus_pagadas"]),
                    "nota": r["nota"]} for r in conn.execute(
            "SELECT * FROM pay_entries WHERE period_id=? ORDER BY fecha, empleado_id", (row["id"],)).fetchall()]
        deds = [{"id": r["id"], "empleado_id": r["empleado_id"], "monto_cents": r["monto_cents"],
                 "amount": r["monto_cents"] / 100, "nota": r["nota"]} for r in conn.execute(
            "SELECT * FROM pay_deductions WHERE period_id=? ORDER BY created_at", (row["id"],)).fetchall()]
        h.json({"period": per, "lines": lines, "entries": entries, "deductions": deds, "settings": s})
    finally:
        conn.close()


def patch_period(h, m, q):
    if not h.require_auth():
        return
    data = h.body()
    if data is None:
        return h.json({"error": "datos invalidos"}, 400)
    conn = h.db()
    try:
        row = conn.execute("SELECT * FROM pay_periods WHERE id=?", (m.group(1),)).fetchone()
        if not row:
            return h.json({"error": "quincena no encontrada"}, 404)
        pagada = 1 if data.get("pagada") else 0
        fecha_pago = iso_from_any(clean_str(data.get("fecha_pago", ""), 20)) if pagada else ""
        if pagada and not fecha_pago:
            fecha_pago = now_iso()[:10]
        conn.execute("UPDATE pay_periods SET pagada=?, fecha_pago=? WHERE id=?", (pagada, fecha_pago, row["id"]))
        conn.commit()
        r2 = conn.execute("SELECT * FROM pay_periods WHERE id=?", (row["id"],)).fetchone()
        h.json({"period": public_period(r2, conn, _CTX[0])})
    finally:
        conn.close()


def delete_period(h, m, q):
    if not h.require_auth():
        return
    conn = h.db()
    try:
        conn.execute("DELETE FROM pay_periods WHERE id=?", (m.group(1),))
        conn.commit()
        h.json({"ok": True})
    finally:
        conn.close()


def _period_or_none(conn, pid):
    return conn.execute("SELECT * FROM pay_periods WHERE id=?", (pid,)).fetchone()


def post_entry(h, m, q):
    if not h.require_auth():
        return
    data = h.body()
    if data is None:
        return h.json({"error": "datos invalidos"}, 400)
    conn = h.db()
    try:
        per = _period_or_none(conn, m.group(1))
        if not per:
            return h.json({"error": "quincena no encontrada"}, 404)
        if per["pagada"]:
            return h.json({"error": "quincena pagada (solo lectura)"}, 409)
        emp_id = clean_str(data.get("empleado_id"), 40)
        if not conn.execute("SELECT id FROM pay_employees WHERE id=?", (emp_id,)).fetchone():
            return h.json({"error": "empleado no encontrado"}, 400)
        fecha = iso_from_any(clean_str(data.get("fecha"), 20)) or clean_str(data.get("fecha"), 10)
        if not valid_date(fecha):
            return h.json({"error": "fecha invalida"}, 400)

        existing = conn.execute("SELECT * FROM pay_entries WHERE period_id=? AND empleado_id=? AND fecha=?",
                                (per["id"], emp_id, fecha)).fetchone()

        def hrs(k):
            if k not in data and existing:
                return existing[k] or 0.0
            try:
                return max(0.0, float(data.get(k) or 0))
            except (TypeError, ValueError):
                return 0.0
        vals = (hrs("extra35"), hrs("extra100"), hrs("noct"), hrs("aus_horas"),
                (1 if data.get("aus_pagadas") else 0) if ("aus_pagadas" in data or not existing) else existing["aus_pagadas"],
                clean_str(data.get("nota", existing["nota"] if existing else ""), 200))
        ts = now_iso()
        cur = conn.execute("""UPDATE pay_entries SET extra35=?, extra100=?, noct=?, aus_horas=?, aus_pagadas=?, nota=?, updated_at=?
            WHERE period_id=? AND empleado_id=? AND fecha=?""",
                           vals + (ts, per["id"], emp_id, fecha))
        if not cur.rowcount:
            conn.execute("""INSERT INTO pay_entries (id,period_id,empleado_id,fecha,extra35,extra100,noct,aus_horas,aus_pagadas,nota,created_at,updated_at)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                         (new_id("en_"), per["id"], emp_id, fecha) + vals + (ts, ts))
        conn.commit()
        h.json({"ok": True})
    finally:
        conn.close()


def patch_entry(h, m, q):
    if not h.require_auth():
        return
    data = h.body()
    if data is None:
        return h.json({"error": "datos invalidos"}, 400)
    conn = h.db()
    try:
        row = conn.execute("SELECT * FROM pay_entries WHERE id=?", (m.group(1),)).fetchone()
        if not row:
            return h.json({"error": "registro no encontrado"}, 404)
        per = conn.execute("SELECT pagada FROM pay_periods WHERE id=?", (row["period_id"],)).fetchone()
        if per and per["pagada"]:
            return h.json({"error": "quincena pagada (solo lectura)"}, 409)

        def hrs(k, old):
            if k not in data:
                return old
            try:
                return max(0.0, float(data.get(k) or 0))
            except (TypeError, ValueError):
                return old
        conn.execute("""UPDATE pay_entries SET fecha=?, extra35=?, extra100=?, noct=?, aus_horas=?, aus_pagadas=?, nota=?, updated_at=? WHERE id=?""",
                     (iso_from_any(clean_str(data.get("fecha", row["fecha"]), 20)) or row["fecha"],
                      hrs("extra35", row["extra35"]), hrs("extra100", row["extra100"]),
                      hrs("noct", row["noct"]), hrs("aus_horas", row["aus_horas"]),
                      1 if data.get("aus_pagadas", row["aus_pagadas"]) else 0,
                      clean_str(data.get("nota", row["nota"]), 200), now_iso(), row["id"]))
        conn.commit()
        h.json({"ok": True})
    finally:
        conn.close()


def delete_entry(h, m, q):
    if not h.require_auth():
        return
    conn = h.db()
    try:
        row = conn.execute("SELECT period_id FROM pay_entries WHERE id=?", (m.group(1),)).fetchone()
        if row:
            per = conn.execute("SELECT pagada FROM pay_periods WHERE id=?", (row["period_id"],)).fetchone()
            if per and per["pagada"]:
                return h.json({"error": "quincena pagada (solo lectura)"}, 409)
        conn.execute("DELETE FROM pay_entries WHERE id=?", (m.group(1),))
        conn.commit()
        h.json({"ok": True})
    finally:
        conn.close()


def post_deduction(h, m, q):
    if not h.require_auth():
        return
    data = h.body()
    if data is None:
        return h.json({"error": "datos invalidos"}, 400)
    cents = money_cents(data, "monto_cents", "monto", "amount")
    conn = h.db()
    try:
        per = _period_or_none(conn, m.group(1))
        if not per:
            return h.json({"error": "quincena no encontrada"}, 404)
        if per["pagada"]:
            return h.json({"error": "quincena pagada (solo lectura)"}, 409)
        emp_id = clean_str(data.get("empleado_id"), 40)
        if cents is None or cents <= 0:
            return h.json({"error": "monto invalido"}, 400)
        if not conn.execute("SELECT id FROM pay_employees WHERE id=?", (emp_id,)).fetchone():
            return h.json({"error": "empleado no encontrado"}, 400)
        conn.execute("INSERT INTO pay_deductions (id,period_id,empleado_id,monto_cents,nota,created_at) VALUES (?,?,?,?,?,?)",
                     (new_id("d_"), per["id"], emp_id, cents, clean_str(data.get("nota"), 200), now_iso()))
        conn.commit()
        h.json({"ok": True}, 201)
    finally:
        conn.close()


def delete_deduction(h, m, q):
    if not h.require_auth():
        return
    conn = h.db()
    try:
        row = conn.execute("SELECT period_id FROM pay_deductions WHERE id=?", (m.group(1),)).fetchone()
        if row:
            per = conn.execute("SELECT pagada FROM pay_periods WHERE id=?", (row["period_id"],)).fetchone()
            if per and per["pagada"]:
                return h.json({"error": "quincena pagada (solo lectura)"}, 409)
        conn.execute("DELETE FROM pay_deductions WHERE id=?", (m.group(1),))
        conn.commit()
        h.json({"ok": True})
    finally:
        conn.close()


def get_settings_route(h, m, q):
    if not h.require_auth():
        return
    conn = h.db()
    try:
        h.json({"pay": pay_settings(conn, _CTX[0])})
    finally:
        conn.close()


def post_settings_route(h, m, q):
    if not h.require_auth():
        return
    data = h.body()
    if data is None:
        return h.json({"error": "datos invalidos"}, 400)
    conn = h.db()
    try:
        ctx = _CTX[0]
        for k in ("dias_mes", "horas_jornada", "rec_extra", "rec_100", "rec_noct"):
            if k in data:
                ctx.set_setting(conn, k, clean_str(data.get(k), 12))
        conn.commit()
        h.json({"ok": True, "pay": pay_settings(conn, ctx)})
    finally:
        conn.close()


def get_holidays(h, m, q):
    if not h.require_auth():
        return
    conn = h.db()
    try:
        rows = conn.execute("SELECT * FROM pay_holidays ORDER BY fecha").fetchall()
        h.json({"holidays": [{"id": r["id"], "fecha": r["fecha"], "nombre": r["nombre"]} for r in rows]})
    finally:
        conn.close()


def post_holiday(h, m, q):
    if not h.require_auth():
        return
    data = h.body()
    if data is None:
        return h.json({"error": "datos invalidos"}, 400)
    fecha = iso_from_any(clean_str(data.get("fecha"), 20))
    if not valid_date(fecha):
        return h.json({"error": "fecha invalida"}, 400)
    conn = h.db()
    try:
        conn.execute("INSERT OR REPLACE INTO pay_holidays (id,fecha,nombre) VALUES (?,?,?)",
                     (new_id("hol_"), fecha, clean_str(data.get("nombre"), 80)))
        conn.commit()
        h.json({"ok": True})
    finally:
        conn.close()


def delete_holiday(h, m, q):
    if not h.require_auth():
        return
    conn = h.db()
    try:
        conn.execute("DELETE FROM pay_holidays WHERE id=?", (m.group(1),))
        conn.commit()
        h.json({"ok": True})
    finally:
        conn.close()


def get_period_csv(h, m, q):
    if not h.require_auth():
        return
    conn = h.db()
    try:
        row = _period_or_none(conn, m.group(1))
        if not row:
            return h.json({"error": "quincena no encontrada"}, 404)
        ctx = _CTX[0]
        s = pay_settings(conn, ctx)
        cur = ctx.setting(conn, "currency", "RD$")
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["Nomina %s-%s quincena %s" % (row["year"], str(row["month"]).zfill(2), row["half"])])
        w.writerow(["Empleado", "Puesto", "Sueldo fijo (%s)" % cur, "Horas extra", "Monto extra",
                    "Horas 100%", "Monto 100%", "Nocturnas", "Monto noct.", "Ausencias h", "Monto aus.",
                    "Descuentos", "Total (%s)" % cur, "Banco", "Cuenta"])
        for e in conn.execute("SELECT * FROM pay_employees WHERE estado='activo' ORDER BY nombre").fetchall():
            c = calc_pay(conn, row, e, s)
            w.writerow([e["nombre"], e["puesto"], "%.2f" % (c["fijo_cents"] / 100), c["horas"]["e35"],
                        "%.2f" % (c["m_extra_cents"] / 100), c["horas"]["e100"], "%.2f" % (c["m100_cents"] / 100),
                        c["horas"]["noct"], "%.2f" % (c["m_noct_cents"] / 100), c["horas"]["aus"],
                        "%.2f" % (c["m_aus_cents"] / 100), "%.2f" % (c["otros_desc_cents"] / 100),
                        "%.2f" % (c["total_cents"] / 100), e["banco"], e["cuenta"]])
        h.send_bytes(buf.getvalue().encode("utf-8-sig"), "text/csv; charset=utf-8",
                     "nomina_%s%s_%s.csv" % (row["year"], str(row["month"]).zfill(2), row["half"]))
    finally:
        conn.close()


def get_period_bhd(h, m, q):
    if not h.require_auth():
        return
    conn = h.db()
    try:
        row = _period_or_none(conn, m.group(1))
        if not row:
            return h.json({"error": "quincena no encontrada"}, 404)
        s = pay_settings(conn, _CTX[0])
        lines = []
        for e in conn.execute("SELECT * FROM pay_employees WHERE estado='activo' ORDER BY nombre").fetchall():
            if "bhd" not in (e["banco"] or "").lower():
                continue
            c = calc_pay(conn, row, e, s)
            lines.append(";".join([e["cuenta"] or "", e["nombre"], "1", "%.2f" % (c["total_cents"] / 100), "Pago quincena"]))
        h.send_bytes(("\r\n".join(lines) + ("\r\n" if lines else "")).encode("utf-8"),
                     "text/plain; charset=utf-8",
                     "nomina_bhd_%s%s_%s.txt" % (row["year"], str(row["month"]).zfill(2), row["half"]))
    finally:
        conn.close()


def get_vacation_balances(h, m, q):
    if not h.require_auth():
        return
    show_inactive = (q.get("show_inactive") or ["0"])[0] in ("1", "true")
    emp_filter = (q.get("empleado_id") or [""])[0]
    conn = h.db()
    try:
        ctx = _CTX[0]
        emps = conn.execute("SELECT * FROM pay_employees ORDER BY nombre").fetchall()
        out = []
        for e in emps:
            if emp_filter and e["id"] != emp_filter:
                continue
            if not show_inactive and e["estado"] == "inactivo":
                continue
            b = vacation_balance(conn, ctx, e)
            out.append({"empleado": public_employee(e), "years": b["years"], "accrued": b["accrued"],
                        "taken": b["taken"], "paid": b["paid"], "balance": b["balance"]})
        h.json({"balances": out})
    finally:
        conn.close()


def get_vacation_detail(h, m, q):
    if not h.require_auth():
        return
    conn = h.db()
    try:
        ctx = _CTX[0]
        emp = conn.execute("SELECT * FROM pay_employees WHERE id=?", (m.group(1),)).fetchone()
        if not emp:
            return h.json({"error": "empleado no encontrado"}, 404)
        holidays = {r["fecha"] for r in conn.execute("SELECT fecha FROM pay_holidays").fetchall()}
        b = vacation_balance(conn, ctx, emp)
        vacs = []
        for v in conn.execute("SELECT * FROM pay_vacations WHERE empleado_id=? ORDER BY inicio", (emp["id"],)).fetchall():
            item = public_vacation(v)
            item["dias_taken"] = vacation_workdays(v["inicio"], v["fin"], holidays) if v["fin"] else _round_half(v["dias"])
            item["status"] = vacation_status(v["inicio"], v["fin"], v["dias"])
            vacs.append(item)
        pays = []
        for p in conn.execute("SELECT * FROM pay_vacation_payouts WHERE empleado_id=? ORDER BY fecha", (emp["id"],)).fetchall():
            item = public_payout(p)
            item["status"] = vacation_status(p["fecha"], p["fecha"], p["dias"])
            pays.append(item)
        h.json({"empleado": public_employee(emp), "balance": b, "vacations": vacs, "payouts": pays})
    finally:
        conn.close()


def post_vacation(h, m, q):
    if not h.require_auth():
        return
    data = h.body()
    if data is None:
        return h.json({"error": "datos invalidos"}, 400)
    inicio = iso_from_any(clean_str(data.get("inicio"), 20))
    fin = iso_from_any(clean_str(data.get("fin"), 20))
    if not inicio:
        return h.json({"error": "Indica la fecha de inicio"}, 400)
    if fin and fin < inicio:
        return h.json({"error": "La fecha de fin es anterior al inicio"}, 400)
    conn = h.db()
    try:
        emp_id = clean_str(data.get("empleado_id"), 40)
        emp = conn.execute("SELECT * FROM pay_employees WHERE id=?", (emp_id,)).fetchone()
        if not emp:
            return h.json({"error": "empleado no encontrado"}, 400)
        holidays = {r["fecha"] for r in conn.execute("SELECT fecha FROM pay_holidays").fetchall()}
        if fin:
            dias = vacation_workdays(inicio, fin, holidays)
            if not dias > 0:
                return h.json({"error": "El rango no incluye dias laborables"}, 400)
        else:
            return h.json({"error": "Indica la fecha de fin"}, 400)
        vid, ts = new_id("vac_"), now_iso()
        conn.execute("INSERT INTO pay_vacations (id,empleado_id,inicio,fin,dias,nota,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?)",
                     (vid, emp_id, inicio, fin, dias, clean_str(data.get("nota"), 200), ts, ts))
        conn.commit()
        h.json({"vacation": public_vacation(conn.execute("SELECT * FROM pay_vacations WHERE id=?", (vid,)).fetchone())}, 201)
    finally:
        conn.close()


def patch_vacation(h, m, q):
    if not h.require_auth():
        return
    data = h.body()
    if data is None:
        return h.json({"error": "datos invalidos"}, 400)
    conn = h.db()
    try:
        row = conn.execute("SELECT * FROM pay_vacations WHERE id=?", (m.group(1),)).fetchone()
        if not row:
            return h.json({"error": "vacaciones no encontradas"}, 404)
        inicio = iso_from_any(clean_str(data.get("inicio", row["inicio"]), 20)) or row["inicio"]
        fin_raw = data.get("fin", row["fin"])
        fin = iso_from_any(clean_str(fin_raw, 20)) if fin_raw else ""
        if fin and fin < inicio:
            return h.json({"error": "La fecha de fin es anterior al inicio"}, 400)
        holidays = {r["fecha"] for r in conn.execute("SELECT fecha FROM pay_holidays").fetchall()}
        if fin:
            dias = vacation_workdays(inicio, fin, holidays)
            if not dias > 0:
                return h.json({"error": "El rango no incluye dias laborables"}, 400)
        else:
            dias = _round_half(row["dias"])
        conn.execute("UPDATE pay_vacations SET inicio=?, fin=?, dias=?, nota=?, updated_at=? WHERE id=?",
                     (inicio, fin, dias, clean_str(data.get("nota", row["nota"]), 200), now_iso(), row["id"]))
        conn.commit()
        h.json({"vacation": public_vacation(conn.execute("SELECT * FROM pay_vacations WHERE id=?", (row["id"],)).fetchone())})
    finally:
        conn.close()


def delete_vacation(h, m, q):
    if not h.require_auth():
        return
    conn = h.db()
    try:
        conn.execute("DELETE FROM pay_vacations WHERE id=?", (m.group(1),))
        conn.commit()
        h.json({"ok": True})
    finally:
        conn.close()


def post_payout(h, m, q):
    if not h.require_auth():
        return
    data = h.body()
    if data is None:
        return h.json({"error": "datos invalidos"}, 400)
    dias = _round_half(data.get("dias"))
    if not dias > 0:
        return h.json({"error": "Indica los dias a pagar"}, 400)
    conn = h.db()
    try:
        ctx = _CTX[0]
        emp_id = clean_str(data.get("empleado_id"), 40)
        emp = conn.execute("SELECT * FROM pay_employees WHERE id=?", (emp_id,)).fetchone()
        if not emp:
            return h.json({"error": "empleado no encontrado"}, 400)
        b = vacation_balance(conn, ctx, emp)
        if dias > b["balance"]:
            return h.json({"error": "Solo tiene %s dia(s) disponibles" % b["balance"]}, 400)
        s = pay_settings(conn, ctx)
        diario_cents = (emp["salario_cents"] / 100) / s["dias_mes"] * 100
        monto_cents = int(round(dias * diario_cents))
        fecha = iso_from_any(clean_str(data.get("fecha"), 20)) or now_iso()[:10]
        pid, ts = new_id("vp_"), now_iso()
        conn.execute("INSERT INTO pay_vacation_payouts (id,empleado_id,fecha,dias,monto_cents,nota,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?)",
                     (pid, emp_id, fecha, dias, monto_cents, clean_str(data.get("nota"), 200), ts, ts))
        conn.commit()
        h.json({"payout": public_payout(conn.execute("SELECT * FROM pay_vacation_payouts WHERE id=?", (pid,)).fetchone())}, 201)
    finally:
        conn.close()


def patch_payout(h, m, q):
    if not h.require_auth():
        return
    data = h.body()
    if data is None:
        return h.json({"error": "datos invalidos"}, 400)
    conn = h.db()
    try:
        ctx = _CTX[0]
        row = conn.execute("SELECT * FROM pay_vacation_payouts WHERE id=?", (m.group(1),)).fetchone()
        if not row:
            return h.json({"error": "pago no encontrado"}, 404)
        emp = conn.execute("SELECT * FROM pay_employees WHERE id=?", (row["empleado_id"],)).fetchone()
        dias = _round_half(data.get("dias", row["dias"]))
        if not dias > 0:
            return h.json({"error": "Indica los dias a pagar"}, 400)
        b = vacation_balance(conn, ctx, emp)
        available = _round_half(b["balance"] + _round_half(row["dias"]))
        if dias > available:
            return h.json({"error": "Solo tiene %s dia(s) disponibles" % available}, 400)
        s = pay_settings(conn, ctx)
        diario_cents = (emp["salario_cents"] / 100) / s["dias_mes"] * 100
        monto_cents = int(round(dias * diario_cents))
        fecha = iso_from_any(clean_str(data.get("fecha", row["fecha"]), 20)) or row["fecha"]
        conn.execute("UPDATE pay_vacation_payouts SET fecha=?, dias=?, monto_cents=?, nota=?, updated_at=? WHERE id=?",
                     (fecha, dias, monto_cents, clean_str(data.get("nota", row["nota"]), 200), now_iso(), row["id"]))
        conn.commit()
        h.json({"payout": public_payout(conn.execute("SELECT * FROM pay_vacation_payouts WHERE id=?", (row["id"],)).fetchone())})
    finally:
        conn.close()


def delete_payout(h, m, q):
    if not h.require_auth():
        return
    conn = h.db()
    try:
        conn.execute("DELETE FROM pay_vacation_payouts WHERE id=?", (m.group(1),))
        conn.commit()
        h.json({"ok": True})
    finally:
        conn.close()


ROUTES = [
    ("GET", r"^/api/modules/nomina/employees$", get_employees),
    ("POST", r"^/api/modules/nomina/employees$", post_employee),
    ("PATCH", r"^/api/modules/nomina/employees/([A-Za-z0-9_]+)$", patch_employee),
    ("DELETE", r"^/api/modules/nomina/employees/([A-Za-z0-9_]+)$", delete_employee),
    ("GET", r"^/api/modules/nomina/periods$", get_periods),
    ("POST", r"^/api/modules/nomina/periods$", post_period),
    ("GET", r"^/api/modules/nomina/periods/([A-Za-z0-9_]+)$", get_period),
    ("PATCH", r"^/api/modules/nomina/periods/([A-Za-z0-9_]+)$", patch_period),
    ("DELETE", r"^/api/modules/nomina/periods/([A-Za-z0-9_]+)$", delete_period),
    ("GET", r"^/api/modules/nomina/periods/([A-Za-z0-9_]+)/csv$", get_period_csv),
    ("GET", r"^/api/modules/nomina/periods/([A-Za-z0-9_]+)/bhd$", get_period_bhd),
    ("POST", r"^/api/modules/nomina/periods/([A-Za-z0-9_]+)/entries$", post_entry),
    ("POST", r"^/api/modules/nomina/periods/([A-Za-z0-9_]+)/deductions$", post_deduction),
    ("PATCH", r"^/api/modules/nomina/entries/([A-Za-z0-9_]+)$", patch_entry),
    ("DELETE", r"^/api/modules/nomina/entries/([A-Za-z0-9_]+)$", delete_entry),
    ("DELETE", r"^/api/modules/nomina/deductions/([A-Za-z0-9_]+)$", delete_deduction),
    ("GET", r"^/api/modules/nomina/settings$", get_settings_route),
    ("POST", r"^/api/modules/nomina/settings$", post_settings_route),
    ("GET", r"^/api/modules/nomina/holidays$", get_holidays),
    ("POST", r"^/api/modules/nomina/holidays$", post_holiday),
    ("DELETE", r"^/api/modules/nomina/holidays/([A-Za-z0-9_]+)$", delete_holiday),
    ("GET", r"^/api/modules/nomina/vacations/balance$", get_vacation_balances),
    ("GET", r"^/api/modules/nomina/vacations/employees/([A-Za-z0-9_]+)$", get_vacation_detail),
    ("POST", r"^/api/modules/nomina/vacations$", post_vacation),
    ("PATCH", r"^/api/modules/nomina/vacations/([A-Za-z0-9_]+)$", patch_vacation),
    ("DELETE", r"^/api/modules/nomina/vacations/([A-Za-z0-9_]+)$", delete_vacation),
    ("POST", r"^/api/modules/nomina/vacation-payouts$", post_payout),
    ("PATCH", r"^/api/modules/nomina/vacation-payouts/([A-Za-z0-9_]+)$", patch_payout),
    ("DELETE", r"^/api/modules/nomina/vacation-payouts/([A-Za-z0-9_]+)$", delete_payout),
]

_CTX = [None]


def register(ctx):
    _CTX[0] = ctx
    return {"init_db": init_db, "routes": ROUTES, "dashboard": dashboard}
