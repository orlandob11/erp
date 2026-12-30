"""Modulo Nomina (independiente del nucleo ERP).

El nucleo descubre este modulo desde modules/nomina/module.json, ejecuta
init_db() y monta las rutas de register(). No importa nada del nucleo:
recibe `ctx` y el handler `h` por ruta (h.json, h.body, h.require_auth,
h.db, h.setting...).

Tablas propias: pay_employees, pay_contracts, pay_periods, pay_entries, pay_deductions,
pay_special_payments,
pay_holidays. Tasas en la tabla settings del tenant con namespace propio
(claves nomina_dias_mes, nomina_horas_jornada, nomina_rec_extra,
nomina_rec_100, nomina_rec_noct, nomina_vacation_policy; lectura de
compatibilidad de las claves legadas sin prefijo en tenants v1), igual que en las versiones
anteriores, para conservar los datos ya importados.
API propia:     /api/modules/nomina/*
Pagina propia:  /modules/nomina/  (app/)

Calculo (el mismo de Nóminapp): sueldo quincenal = mensual/2; valor hora =
(mensual/dias_mes)/horas_jornada; cada recargo se aplica sobre el valor
hora. Domingos y feriados: toda hora trabajada va al 100%.
"""
import base64
import csv
import io
import struct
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
    conn.execute("""CREATE TABLE IF NOT EXISTS pay_contracts (
        id TEXT PRIMARY KEY, empleado_id TEXT NOT NULL REFERENCES pay_employees(id) ON DELETE CASCADE,
        salario_cents INTEGER NOT NULL DEFAULT 0, puesto TEXT NOT NULL DEFAULT '',
        inicio TEXT NOT NULL DEFAULT '', fin TEXT NOT NULL DEFAULT '',
        tipo_salida TEXT NOT NULL DEFAULT '', motivo_salida TEXT NOT NULL DEFAULT '',
        nota TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_pay_contracts_emp ON pay_contracts(empleado_id, inicio)")
    conn.execute("""CREATE TABLE IF NOT EXISTS pay_special_payments (
        id TEXT PRIMARY KEY, empleado_id TEXT NOT NULL REFERENCES pay_employees(id) ON DELETE CASCADE,
        period_id TEXT NOT NULL DEFAULT '', tipo TEXT NOT NULL DEFAULT 'bonificacion', concepto TEXT NOT NULL DEFAULT '',
        monto_cents INTEGER NOT NULL DEFAULT 0, fecha TEXT NOT NULL DEFAULT '',
        nota TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_pay_special_emp ON pay_special_payments(empleado_id, fecha)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_pay_special_period ON pay_special_payments(period_id)")
    conn.execute("""CREATE TABLE IF NOT EXISTS pay_periods (
        id TEXT PRIMARY KEY, year INTEGER NOT NULL, month INTEGER NOT NULL, half INTEGER NOT NULL,
        pagada INTEGER NOT NULL DEFAULT 0, fecha_pago TEXT NOT NULL DEFAULT '',
        tipo TEXT NOT NULL DEFAULT 'nomina', titulo TEXT NOT NULL DEFAULT '',
        fecha TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL)""")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_pay_periods_nomina ON pay_periods(year,month,half) WHERE tipo='nomina'")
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


def _pay_periods_rebuild(conn, source):
    """Recrea pay_periods con la forma vigente copiando desde la tabla legacy
    indicada ('pay_periods' forma v1 o 'pay_periods_legacy_tipo' si un intento
    anterior interrumpido ya la renombro). Reanudable: si el proceso muere a
    mitad, la siguiente corrida encuentra la tabla legacy y completa la copia
    sin perder filas. Nombres de tabla fijos internos, nunca entrada externa."""
    conn.commit()  # PRAGMA foreign_keys es no-op dentro de una transaccion
    conn.execute("PRAGMA foreign_keys=OFF")
    conn.execute("PRAGMA legacy_alter_table=ON")
    try:
        if source == "pay_periods":
            conn.execute("ALTER TABLE pay_periods RENAME TO pay_periods_legacy_tipo")
            source = "pay_periods_legacy_tipo"
        conn.execute("""CREATE TABLE pay_periods (
            id TEXT PRIMARY KEY, year INTEGER NOT NULL, month INTEGER NOT NULL, half INTEGER NOT NULL,
            pagada INTEGER NOT NULL DEFAULT 0, fecha_pago TEXT NOT NULL DEFAULT '',
            tipo TEXT NOT NULL DEFAULT 'nomina', titulo TEXT NOT NULL DEFAULT '',
            fecha TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL)""")
        conn.execute("INSERT INTO pay_periods (id,year,month,half,pagada,fecha_pago,tipo,titulo,fecha,created_at) "
                     "SELECT id,year,month,half,pagada,fecha_pago,'nomina','','',created_at FROM " + source)
        conn.execute("DROP TABLE " + source)
    finally:
        conn.execute("PRAGMA legacy_alter_table=OFF")
        conn.execute("PRAGMA foreign_keys=ON")


def migrate_v2(conn):
    """v1 -> v2: formaliza los dos arreglos que vivian embebidos en init_db
    (nunca corrian en tenants ya registrados en v1). Idempotente: en una BD
    creada por el init_db vigente no cambia nada; en una BD v1 vieja agrega
    pay_special_payments.period_id y reconstruye pay_periods con tipo."""
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='pay_special_payments'").fetchone():
        _sp_cols = {r[1] for r in conn.execute("PRAGMA table_info(pay_special_payments)")}
        if "period_id" not in _sp_cols:
            conn.execute("ALTER TABLE pay_special_payments ADD COLUMN period_id TEXT NOT NULL DEFAULT ''")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_pay_special_emp ON pay_special_payments(empleado_id, fecha)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_pay_special_period ON pay_special_payments(period_id)")
    _per_cols = [r[1] for r in conn.execute("PRAGMA table_info(pay_periods)")]
    _legacy_cols = [r[1] for r in conn.execute("PRAGMA table_info(pay_periods_legacy_tipo)")]
    if _per_cols and "tipo" not in _per_cols:
        _pay_periods_rebuild(conn, "pay_periods")
    elif not _per_cols and _legacy_cols:
        _pay_periods_rebuild(conn, "pay_periods_legacy_tipo")
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='pay_periods'").fetchone():
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_pay_periods_nomina ON pay_periods(year,month,half) WHERE tipo='nomina'")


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
        # Namespace propio (nomina_*); fallback de lectura a la clave legada
        # sin prefijo en tenants v1 hasta que un admin guarde tasas.
        raw = ctx.setting(conn, "nomina_" + k, None)
        if raw is None:
            raw = ctx.setting(conn, k, str(d))
        try:
            return float(raw)
        except (TypeError, ValueError):
            return d
    return {"dias_mes": fnum("dias_mes", 23.83) or 23.83, "horas_jornada": fnum("horas_jornada", 8) or 8,
            "rec_extra": fnum("rec_extra", 35), "rec_100": fnum("rec_100", 100), "rec_noct": fnum("rec_noct", 54),
            "vacation_policy": _vacation_policy(ctx, conn)}


def _vacation_policy(ctx, conn):
    """Politica de anticipos por empresa: 'strict' (defecto) o 'advance'."""
    try:
        v = (ctx.setting(conn, "nomina_vacation_policy", None) or ctx.setting(conn, "vacation_policy", "strict")) if ctx else "strict"
    except Exception:
        v = "strict"
    return v if v in ("strict", "advance") else "strict"


def _period_end_iso(period):
    import calendar as _cal
    return "%d-%02d-%02d" % (int(period["year"]), int(period["month"]),
                            _cal.monthrange(int(period["year"]), int(period["month"]))[1])


def eff_contract(conn, emp_id, period=None):
    """Contrato vigente (como la app original): el de inicio mas reciente ya
    iniciado al cierre del periodo; sin periodo, el mas reciente en general."""
    rows = conn.execute("SELECT * FROM pay_contracts WHERE empleado_id=? AND inicio<>'' ORDER BY inicio, rowid", (emp_id,)).fetchall()
    if not rows:
        return None
    if period:
        end = _period_end_iso(period)
        started = [r for r in rows if r["inicio"] <= end]
        pool = started or rows
    else:
        pool = rows
    return pool[-1]


def emp_eff(conn, emp_row, period=None):
    """(salario_cents, puesto, contrato) efectivos: manda el contrato vigente,
    sin contratos se usa el salario/puesto base del empleado."""
    c = eff_contract(conn, emp_row["id"], period)
    salario, puesto = emp_row["salario_cents"], emp_row["puesto"]
    if c:
        if c["salario_cents"]:
            salario = c["salario_cents"]
        if c["puesto"]:
            puesto = c["puesto"]
    return salario, puesto, c


SPECIAL_TIPOS = ("regalia", "bonificacion", "gratificacion", "otro")


def salary_year(conn, emp, year):
    """Promedio salarial del año calendario segun contratos, ponderado por
    tiempo (segmentos entre inicios de contrato). Regalía = un mes de ese
    promedio prorrateado: si trabajó fraccion del año, lo proporcional.
    Devuelve {avg_cents, regal_cents, days, days_in_year, segments}."""
    import datetime as _dt
    year = int(year)
    jan1 = _dt.date(year, 1, 1)
    next_jan1 = _dt.date(year + 1, 1, 1)
    days_in_year = (next_jan1 - jan1).days
    contracts = conn.execute("SELECT * FROM pay_contracts WHERE empleado_id=? AND inicio<>'' ORDER BY inicio, rowid", (emp["id"],)).fetchall()
    cstarts = []
    for c in contracts:
        try:
            cstarts.append(_dt.date.fromisoformat(c["inicio"]))
        except Exception:
            pass
    start = jan1
    ingreso = iso_from_any(emp["fecha_ingreso"] or "")
    if ingreso:
        try:
            start = max(start, _dt.date.fromisoformat(ingreso))
        except Exception:
            pass
    elif cstarts:
        start = max(start, min(cstarts))
    # si el contrato vigente al cierre ya terminó ese año, el tiempo cesa ahí
    end_limit = next_jan1
    vig_cierre = eff_contract(conn, emp["id"], {"year": year, "month": 12})
    if vig_cierre and vig_cierre["fin"]:
        try:
            fin_d = _dt.date.fromisoformat(vig_cierre["fin"])
            if fin_d < next_jan1 - _dt.timedelta(days=1):
                end_limit = fin_d + _dt.timedelta(days=1)
        except Exception:
            pass
    if start >= end_limit:
        return {"avg_cents": 0, "regal_cents": 0, "days": 0, "days_in_year": days_in_year, "segments": []}
    cuts = sorted({start} | {d for d in cstarts if start < d < end_limit} | {end_limit})
    total_sal_dias, total_dias, segments = 0, 0, []
    for a, b in zip(cuts, cuts[1:]):
        dias = (b - a).days
        if dias <= 0:
            continue
        # salario/puesto vigentes al inicio del segmento (base si aun no hay contrato)
        sal, pue = emp["salario_cents"], emp["puesto"]
        started = [c for c in contracts if c["inicio"] <= a.isoformat()]
        if started:
            c = started[-1]
            if c["salario_cents"]:
                sal = c["salario_cents"]
            if c["puesto"]:
                pue = c["puesto"]
        segments.append({"desde": a.isoformat(), "hasta": (b - _dt.timedelta(days=1)).isoformat(),
                         "dias": dias, "salario_cents": sal, "puesto": pue})
        total_sal_dias += sal * dias
        total_dias += dias
    avg = int(round(total_sal_dias / total_dias)) if total_dias else 0
    regal = int(round(total_sal_dias / days_in_year)) if days_in_year else 0
    return {"avg_cents": avg, "regal_cents": regal, "days": total_dias, "days_in_year": days_in_year, "segments": segments}


TIPOS_SALIDA = ("Renuncia", "Despido", "Fin de contrato", "Abandono", "Robo", "Reducción", "Fallecimiento", "Otro")


def public_contract(row):
    return {"id": row["id"], "empleado_id": row["empleado_id"], "salario_cents": row["salario_cents"],
            "salario": money(row["salario_cents"]), "puesto": row["puesto"], "inicio": row["inicio"],
            "fin": row["fin"], "tipo_salida": row["tipo_salida"], "motivo_salida": row["motivo_salida"],
            "nota": row["nota"], "created_at": row["created_at"], "updated_at": row["updated_at"]}


def public_employee(row, conn=None, period=None):
    salario, puesto, contrato = row["salario_cents"], row["puesto"], None
    salida = {"tipo_salida": "", "fin": "", "motivo_salida": ""}
    tiene = False
    if conn is not None:
        salario, puesto, contrato = emp_eff(conn, row, period)
        tiene = conn.execute("SELECT 1 FROM pay_contracts WHERE empleado_id=? LIMIT 1", (row["id"],)).fetchone() is not None
        xc = None
        for r in conn.execute("SELECT * FROM pay_contracts WHERE empleado_id=? AND inicio<>'' ORDER BY inicio DESC, rowid DESC", (row["id"],)).fetchall():
            if r["fin"] or r["tipo_salida"] or r["motivo_salida"]:
                xc = r
                break
        if xc:
            salida = {"tipo_salida": xc["tipo_salida"], "fin": xc["fin"], "inicio": xc["inicio"], "motivo_salida": xc["motivo_salida"] or xc["nota"]}
    return {"id": row["id"], "nombre": row["nombre"], "cedula": row["cedula"], "telefono": row["telefono"],
            "puesto": puesto, "puesto_base": row["puesto"], "salario_cents": salario, "salario": money(salario),
            "salario_base_cents": row["salario_cents"],
            "banco": row["banco"], "cuenta": row["cuenta"], "fecha_nacimiento": row["fecha_nacimiento"],
            "fecha_ingreso": row["fecha_ingreso"], "estado": row["estado"],
            "tiene_contratos": tiene, "contrato_vigente_id": contrato["id"] if contrato else "",
            "salida": salida,
            "created_at": row["created_at"], "updated_at": row["updated_at"]}


def calc_pay(conn, period, emp, settings):
    s = settings
    _sal, _pue, _ct = emp_eff(conn, emp, period)
    mensual = _sal / 100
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


def period_tipo(row):
    keys = row.keys() if hasattr(row, "keys") else []
    return row["tipo"] if "tipo" in keys and row["tipo"] else "nomina"


def public_period(row, conn=None, ctx=None):
    tipo = period_tipo(row)
    keys = row.keys() if hasattr(row, "keys") else []
    out = {"id": row["id"], "year": row["year"], "month": row["month"], "half": row["half"],
           "pagada": bool(row["pagada"]), "fecha_pago": row["fecha_pago"], "created_at": row["created_at"],
           "tipo": tipo, "titulo": row["titulo"] if "titulo" in keys else "",
           "fecha": row["fecha"] if "fecha" in keys else ""}
    if conn is not None:
        if tipo == "nomina":
            s = pay_settings(conn, ctx)
            emps = conn.execute("SELECT * FROM pay_employees WHERE estado='activo' ORDER BY nombre").fetchall()
            out["total_cents"] = sum(calc_pay(conn, row, e, s)["total_cents"] for e in emps)
            out["employees"] = len(emps)
        else:
            agg = conn.execute("SELECT COALESCE(SUM(monto_cents),0) t, COUNT(DISTINCT empleado_id) n FROM pay_special_payments WHERE period_id=?",
                               (row["id"],)).fetchone()
            out["total_cents"] = agg["t"]
            out["employees"] = agg["n"]
    return out


def dashboard(conn, ctx):
    pend = conn.execute("SELECT COUNT(*) c FROM pay_periods WHERE pagada=0").fetchone()["c"]
    active = conn.execute("SELECT COUNT(*) c FROM pay_employees WHERE estado='activo'").fetchone()["c"]
    return {"badge": pend,
            "sub": ("%d quincena(s) pendiente(s)" % pend) if pend else ("%d empleado(s) activo(s)" % active)}


# ---- PDF minimo (tira 80mm), sin dependencias ----
def _pdf_esc(s):
    return str(s).replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _pdf_txt(s):
    return _pdf_esc(s).encode("latin-1", "replace")


def _jpeg_size(raw):
    """Dimensiones de un JPEG (SOF0/SOF2)."""
    i = 2
    while i < len(raw) - 8:
        if raw[i] != 0xFF:
            i += 1
            continue
        marker = raw[i + 1]
        if marker in (0xC0, 0xC2):
            h, w = struct.unpack(">HH", raw[i + 5:i + 9])
            ncomp = raw[i + 9]
            return w, h, ncomp
        if marker in (0xD8, 0xD9) or (0xD0 <= marker <= 0xD7) or marker == 0x01:
            i += 2
        else:
            i += 2 + struct.unpack(">H", raw[i + 2:i + 4])[0]
    raise ValueError("JPEG sin SOF")


def _money(v):
    neg = v < -0.0049
    s = "RD$ %s" % format(abs(v), ",.2f")
    return ("-" + s) if neg else s


def build_volante_pdf(company_name, logo_dataurl, period_label, emp, calc, encabezado="VOLANTE DE PAGO QUINCENAL", mostrar_fijo=True, manual_prefix="DESC: "):
    W_PT = 226.77  # 80mm
    ML, MR, MT, MB = 12, 12, 12, 14
    usable = W_PT - ML - MR
    lines = []  # (kind, ...) kind: logo|center|row|dash|total
    if logo_dataurl:
        lines.append(("logo", logo_dataurl))
    lines.append(("center_b", company_name or ""))
    lines.append(("center_b", encabezado))
    lines.append(("center", period_label))
    lines.append(("center", emp.get("nombre", "")))
    lines.append(("dash",))
    if mostrar_fijo:
        lines.append(("row", "SUELDO FIJO", calc["fijo"]))
    if calc["e35"] > 0:
        lines.append(("row", "H.EXTRA %.2fh x %s" % (calc["e35"], _money(calc["vExtra"])), calc["mExtra"]))
    if calc["e100"] > 0:
        lines.append(("row", "H.100%% %.2fh x %s" % (calc["e100"], _money(calc["v100"])), calc["m100"]))
    if calc["noct"] > 0:
        lines.append(("row", "H.NOCT %.2fh x %s" % (calc["noct"], _money(calc["vNoct"])), calc["mNoct"]))
    if calc["aus"] > 0:
        lines.append(("row", "NO TRAB %.2fh" % calc["aus"], -calc["mAus"]))
    for d in calc["manual"]:
        lines.append(("row", (manual_prefix + d["concepto"])[:28], d["monto"]))
    lines.append(("dash",))
    lines.append(("total", "TOTAL PAGADO", calc["total"]))
    lines.append(("center", "Imp: " + time.strftime("%d/%m/%Y %H:%M")))

    LH = 11.5
    height = MT + MB
    img_obj = None
    for kind, *rest in lines:
        if kind == "logo":
            try:
                import base64
                raw = base64.b64decode(rest[0].split(",", 1)[1])
                w, h, ncomp = _jpeg_size(raw)
                dw = min(usable, 70.0 * w / h)
                dh = dw * h / w
                height += dh + 8
                img_obj = (raw, w, h, ncomp, dw, dh)
            except Exception:
                img_obj = None
        elif kind in ("center_b",):
            height += 13
        else:
            height += LH
    H_PT = height

    def text_op(x, y, font, size, s):
        return b"BT /%s %.1f Tf 1 0 0 1 %.1f %.1f Tm (%s) Tj ET\n" % (
            font, size, x, y, _pdf_txt(s))

    def centered(y, font, size, s, cw=0.6):
        w = len(str(s)) * size * (0.55 if font == b"F1" else cw)
        return text_op(ML + max(0, (usable - w) / 2), y, font, size, s)

    content = b""
    y = H_PT - MT
    for kind, *rest in lines:
        if kind == "logo":
            if img_obj:
                raw, w, h, ncomp, dw, dh = img_obj
                y -= dh
                x = ML + (usable - dw) / 2
                content += b"q %.2f 0 0 %.2f %.2f %.2f cm /Im0 Do Q\n" % (dw, dh, x, y)
                y -= 6
            continue
        if kind == "center_b":
            y -= 13
            content += centered(y, b"F2", 10, rest[0])
        elif kind == "center":
            y -= LH
            content += centered(y, b"F1", 8.5, rest[0])
        elif kind == "dash":
            y -= LH
            content += text_op(ML, y, b"F3", 8.5, "-" * 44)
        elif kind == "row":
            label, val = rest
            y -= LH
            content += text_op(ML, y, b"F1", 8.5, label[:30])
            amt = _money(val)
            content += text_op(ML + usable - len(amt) * 8.5 * 0.6, y, b"F3", 8.5, amt)
        elif kind == "total":
            label, val = rest
            y -= 13
            content += text_op(ML, y, b"F2", 10, label)
            amt = _money(val)
            content += text_op(ML + usable - len(amt) * 10 * 0.6, y, b"F2", 10, amt)

    objs = []
    objs.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objs.append(b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>")
    objs.append(b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %.2f %.2f] /Resources << /Font << /F1 5 0 R /F2 6 0 R /F3 7 0 R >>%s >> /Contents 4 0 R >>" % (
        W_PT, H_PT, (b" /XObject << /Im0 8 0 R >>" if img_obj else b"")))
    objs.append(b"<< /Length %d >>\nstream\n" % len(content) + content + b"endstream")
    objs.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    objs.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold >>")
    objs.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier >>")
    if img_obj:
        raw, w, h, ncomp, dw, dh = img_obj
        cs = b"/DeviceRGB" if ncomp >= 3 else b"/DeviceGray"
        objs.append(b"<< /Type /XObject /Subtype /Image /Width %d /Height %d /ColorSpace %s /BitsPerComponent 8 /Filter /DCTDecode /Length %d >>\nstream\n" % (
            w, h, cs, len(raw)) + raw + b"\nendstream")

    pdf = b"%PDF-1.4\n"
    offsets = []
    for i, body in enumerate(objs, start=1):
        offsets.append(len(pdf))
        pdf += b"%d 0 obj\n" % i + body + b"\nendobj\n"
    xref = len(pdf)
    pdf += b"xref\n0 %d\n" % (len(objs) + 1)
    pdf += b"0000000000 65535 f \n"
    for off in offsets:
        pdf += b"%010d 00000 n \n" % off
    pdf += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF" % (len(objs) + 1, xref)
    return bytes(pdf)


def _assemble_pdf(pages_content, extra_objs):
    """Ensambla objetos PDF con varias páginas. pages_content: [(w,h,content,res_extra)]."""
    # 1 Catalog, 2 Pages, 3-6 fuentes, luego por página: dict + contenido, al final extras
    objs = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        None,  # 2 Pages (se completa abajo)
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold >>",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Courier >>",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Courier-Bold >>",
    ]
    kids = []
    for i, (w, h, content, res_extra) in enumerate(pages_content):
        d_no = 7 + i * 2
        c_no = 8 + i * 2
        kids.append("%d 0 R" % d_no)
        objs.append(("<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %.2f %.2f] /Resources << /Font << /F1 3 0 R /F2 4 0 R /F3 5 0 R /F4 6 0 R >>%s >> /Contents %d 0 R >>" % (
            w, h, res_extra, c_no)).encode("latin-1"))
        objs.append(("<< /Length %d >>\nstream\n" % len(content)).encode("latin-1") + content + b"endstream")
    objs[1] = "<< /Type /Pages /Kids [%s] /Count %d >>" % (" ".join(kids), len(pages_content))
    objs.extend(extra_objs)
    pdf = b"%PDF-1.4\n"
    offsets = []
    for i, body in enumerate(objs, start=1):
        if isinstance(body, str):
            body = body.encode("latin-1")
        offsets.append(len(pdf))
        pdf += b"%d 0 obj\n" % i + body + b"\nendobj\n"
    xref = len(pdf)
    pdf += b"xref\n0 %d\n" % (len(objs) + 1)
    pdf += b"0000000000 65535 f \n"
    for off in offsets:
        pdf += b"%010d 00000 n \n" % off
    pdf += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF" % (len(objs) + 1, xref)
    return bytes(pdf)


def build_table_pdf(company_name, logo_dataurl, title, subtitle, columns, rows, total_row=None):
    """PDF Carta vertical con logo para reportes tabulares (vacaciones).
    columns: [(header, peso, 'l'|'r')]; rows: [[str, ...]] (como en la app original)."""
    W_PT, H_PT = 612.0, 792.0
    ML, MR, MT, MB = 36, 36, 40, 36
    usable = W_PT - ML - MR
    weights = [c[1] for c in columns]
    tot_w = sum(weights) or 1
    widths = [usable * w / tot_w for w in weights]
    LH = 13.0

    def text_op(x, y, font, size, txt):
        return b"BT /%s %.1f Tf 1 0 0 1 %.1f %.1f Tm (%s) Tj ET\n" % (font, size, x, y, _pdf_txt(txt))

    def right(x_right, y, font, size, txt):
        return text_op(x_right - len(str(txt)) * size * 0.6, y, font, size, txt)

    def trunc(txt, w):
        txt = str(txt)
        mx = max(4, int(w / 4.8))
        return txt if len(txt) <= mx else txt[:max(1, mx - 3)] + "..."

    img_obj = None
    if logo_dataurl:
        try:
            import base64 as _b64
            raw = _b64.b64decode(str(logo_dataurl).split(",", 1)[1])
            w, h, ncomp = _jpeg_size(raw)
            img_obj = (raw, w, h, ncomp)
        except Exception:
            img_obj = None

    def capacity(first):
        top = H_PT - MT
        if first:
            if img_obj:
                top -= 92
            top -= 58
        return max(5, int((top - MB - 30) // LH))

    rows = list(rows)
    chunks, idx, first = [], 0, True
    while True:
        cap = capacity(first)
        chunk = rows[idx:idx + cap]
        chunks.append(chunk)
        idx += len(chunk)
        first = False
        if idx >= len(rows):
            break
    if not chunks:
        chunks = [[]]

    extra_objs, img_ref = [], ""
    if img_obj:
        img_no = 7 + 2 * len(chunks)
        img_ref = " /XObject << /Im0 %d 0 R >>" % img_no
        raw, w, h, ncomp = img_obj
        cs = b"/DeviceRGB" if ncomp >= 3 else b"/DeviceGray"
        extra_objs.append(b"<< /Type /XObject /Subtype /Image /Width %d /Height %d /ColorSpace %s /BitsPerComponent 8 /Filter /DCTDecode /Length %d >>\nstream\n" % (w, h, cs, len(raw)) + raw + b"\nendstream")

    pages = []
    for pi, chunk in enumerate(chunks):
        c = b""
        y = H_PT - MT
        if pi == 0:
            if img_obj:
                raw, w, h, ncomp = img_obj
                dw, dh = 152, 152 * h / w
                if dh > 80:
                    dh, dw = 80, 80 * w / h
                y -= dh
                c += b"q %.2f 0 0 %.2f %.2f %.2f cm /Im0 Do Q\n" % (dw, dh, ML, y)
                y -= 8
            y -= 15
            c += b"BT /F2 13 Tf 1 0 0 1 %.1f %.1f Tm (%s) Tj ET\n" % (ML, y, _pdf_txt(company_name or ""))
            y -= 14
            c += b"BT /F2 11 Tf 1 0 0 1 %.1f %.1f Tm (%s) Tj ET\n" % (ML, y, _pdf_txt(title or ""))
            y -= 13
            c += b"BT /F1 9 Tf 1 0 0 1 %.1f %.1f Tm (%s) Tj ET\n" % (ML, y, _pdf_txt(subtitle or ""))
            y -= 10
        x = ML
        for i, (hdr, _w, align) in enumerate(columns):
            if align == "r":
                c += right(x + widths[i], y, b"F2", 8, trunc(hdr, widths[i]))
            else:
                c += text_op(x, y, b"F2", 8, trunc(hdr, widths[i]))
            x += widths[i]
        y -= 4
        c += b"%.1f %.1f m %.1f %.1f l S\n" % (ML, y, ML + usable, y)
        if not chunk:
            y -= LH
            c += text_op(ML, y, b"F1", 8.5, "(sin registros)")
        for r in chunk:
            y -= LH
            x = ML
            for i, (_hdr, _w, align) in enumerate(columns):
                val = trunc(r[i] if i < len(r) else "", widths[i])
                if align == "r":
                    c += right(x + widths[i], y, b"F3", 8, val)
                else:
                    c += text_op(x, y, b"F1", 8, val)
                x += widths[i]
        if pi == len(chunks) - 1 and total_row:
            y -= 6
            c += b"%.1f %.1f m %.1f %.1f l S\n" % (ML, y, ML + usable, y)
            y -= LH
            x = ML
            for i, (_hdr, _w, align) in enumerate(columns):
                val = trunc(total_row[i] if i < len(total_row) else "", widths[i])
                if align == "r":
                    c += right(x + widths[i], y, b"F4", 8.5, val)
                elif val:
                    c += text_op(x, y, b"F2", 8.5, val)
                x += widths[i]
        y = MB - 4
        c += b"BT /F1 7 Tf 1 0 0 1 %.1f %.1f Tm (Pag. %d de %d) Tj ET\n" % (ML, y, pi + 1, len(chunks))
        pages.append((W_PT, H_PT, c, img_ref if pi == 0 else ""))
    return _assemble_pdf(pages, extra_objs)



def build_nomina_pdf(company_name, logo_dataurl, period_label, rows, rec_extra=35):
    """Reporte de nómina del periodo en Carta apaisada (792x612).
    rows: [(nombre, base, mExtra, m100, mNoct, mAus, desc, total)]"""
    W_PT, H_PT = 792.0, 612.0
    ML, MR, MT, MB = 36, 36, 40, 36
    usable = W_PT - ML - MR
    widths = [220, 75, 75, 75, 70, 70, 60, 75]
    scale = usable / sum(widths)
    widths = [w * scale for w in widths]
    try:
        _p = float(rec_extra)
    except (TypeError, ValueError):
        _p = 0
    _p = int(_p) if float(_p).is_integer() else _p
    headers = ["EMPLEADO", "BASE", ("EXT %s%%" % _p) if _p > 0 else "EXTRA", "100%", "NOCT", "AUSENC", "DESCTOS", "TOTAL"]
    LH = 13

    def text_op(x, y, font, size, s):
        return b"BT /%s %.1f Tf 1 0 0 1 %.1f %.1f Tm (%s) Tj ET\n" % (
            font, size, x, y, _pdf_txt(s))

    def right(x_right, y, font, size, s):
        return text_op(x_right - len(str(s)) * size * 0.6, y, font, size, s)

    pages = []
    img_obj = None
    if logo_dataurl:
        try:
            import base64
            raw = base64.b64decode(logo_dataurl.split(",", 1)[1])
            w, h, ncomp = _jpeg_size(raw)
            img_obj = (raw, w, h, ncomp)
        except Exception:
            img_obj = None

    per_page = 30
    chunks = [rows[i:i + per_page] for i in range(0, max(1, len(rows)), per_page)] or [[]]
    extra_objs = []
    img_ref = ""
    if img_obj:
        img_no = 7 + 2 * len(chunks)
        img_ref = " /XObject << /Im0 %d 0 R >>" % img_no
        raw, w, h, ncomp = img_obj
        cs = b"/DeviceRGB" if ncomp >= 3 else b"/DeviceGray"
        extra_objs.append(b"<< /Type /XObject /Subtype /Image /Width %d /Height %d /ColorSpace %s /BitsPerComponent 8 /Filter /DCTDecode /Length %d >>\nstream\n" % (
            w, h, cs, len(raw)) + raw + b"\nendstream")

    totals = [0.0] * 7
    for r in rows:
        for i, v in enumerate(r[1:]):
            totals[i] += v

    for pi, chunk in enumerate(chunks):
        c = b""
        y = H_PT - MT
        if img_obj:
            raw, w, h, ncomp = img_obj
            dw, dh = 152, 152 * h / w
            if dh > 110:
                dh, dw = 110, 110 * w / h
            y -= dh
            c += b"q %.2f 0 0 %.2f %.2f %.2f cm /Im0 Do Q\n" % (dw, dh, ML, y)
            y -= 8
        y -= 15
        c += b"BT /F2 13 Tf 1 0 0 1 %.1f %.1f Tm (%s) Tj ET\n" % (ML, y, _pdf_txt(company_name or ""))
        y -= 14
        c += b"BT /F2 10 Tf 1 0 0 1 %.1f %.1f Tm (NOMINA QUINCENAL - %s) Tj ET\n" % (ML, y, _pdf_txt(period_label))
        y -= 12
        c += b"BT /F1 8 Tf 1 0 0 1 %.1f %.1f Tm (Emitido: %s) Tj ET\n" % (ML, y, _pdf_txt(time.strftime("%d/%m/%Y %H:%M")))
        y -= 16
        x = ML
        for i, htxt in enumerate(headers):
            if i == 0:
                c += text_op(x, y, b"F2", 8, htxt)
            else:
                c += right(x + widths[i], y, b"F2", 8, htxt)
            x += widths[i]
        y -= 4
        c += b"%.1f %.1f m %.1f %.1f l S\n" % (ML, y, ML + usable, y)
        for r in chunk:
            y -= LH
            vals = [r[0][:26]] + [_money(v) for v in r[1:]]
            x = ML
            c += text_op(x, y, b"F1", 8, vals[0])
            x += widths[0]
            for i, v in enumerate(vals[1:], start=1):
                c += right(x + widths[i], y, b"F3", 8, v)
                x += widths[i]
        y -= 6
        c += b"%.1f %.1f m %.1f %.1f l S\n" % (ML, y, ML + usable, y)
        if pi == len(chunks) - 1:
            y -= LH
            x = ML
            c += text_op(x, y, b"F2", 8.5, "TOTALES (%d)" % len(rows))
            x += widths[0]
            for i, v in enumerate(totals):
                c += right(x + widths[i + 1], y, b"F4", 8.5, _money(v))
                x += widths[i + 1]
        y = MB - 4
        c += b"BT /F1 7 Tf 1 0 0 1 %.1f %.1f Tm (Pag. %d de %d) Tj ET\n" % (ML, y, pi + 1, len(chunks))
        pages.append((W_PT, H_PT, c, img_ref if pi == 0 else ""))
    return _assemble_pdf(pages, extra_objs)


def build_detalle_pdf(company_name, logo_dataurl, period_label, emp, rates, entries, totals, rec_extra=35):
    """Detalle de horas por día del empleado en Carta vertical (612x792).
    entries: [(fecha, dow, e35, mExtra, e100, m100, noct, mNoct, aus, nota, total)]
    totals: dict con te35, mextra, te100, m100, tnoct, mnoct, taus, total"""
    W_PT, H_PT = 612.0, 792.0
    ML, MR, MT, MB = 40, 40, 44, 40
    usable = W_PT - ML - MR
    widths = [62, 34, 130, 70, 236]
    scale = usable / sum(widths)
    widths = [w * scale for w in widths]
    headers = ["FECHA", "DIA", "DETALLE", "MONTO", "NOTA / CONCEPTO"]
    LH = 13

    def text_op(x, y, font, size, s):
        return b"BT /%s %.1f Tf 1 0 0 1 %.1f %.1f Tm (%s) Tj ET\n" % (
            font, size, x, y, _pdf_txt(s))

    def right(x_right, y, font, size, s):
        return text_op(x_right - len(str(s)) * size * 0.6, y, font, size, s)

    pages = []
    extra_objs = []
    img_ref = ""
    img_obj = None
    if logo_dataurl:
        try:
            import base64
            raw = base64.b64decode(logo_dataurl.split(",", 1)[1])
            w, h, ncomp = _jpeg_size(raw)
            img_obj = (raw, w, h, ncomp)
        except Exception:
            img_obj = None

    def head_block(c, y, pageno, npages):
        if img_obj:
            raw, w, h, ncomp = img_obj
            dw, dh = 154, 154 * h / w
            if dh > 112:
                dh, dw = 112, 112 * w / h
            y[0] -= dh
            c += b"q %.2f 0 0 %.2f %.2f %.2f cm /Im0 Do Q\n" % (dw, dh, ML, y[0])
            y[0] -= 8
        y[0] -= 15
        c += b"BT /F2 13 Tf 1 0 0 1 %.1f %.1f Tm (%s) Tj ET\n" % (ML, y[0], _pdf_txt(company_name or ""))
        y[0] -= 14
        c += b"BT /F2 10 Tf 1 0 0 1 %.1f %.1f Tm (DETALLE DE HORAS - %s) Tj ET\n" % (ML, y[0], _pdf_txt(period_label))
        y[0] -= 12
        c += b"BT /F1 8.5 Tf 1 0 0 1 %.1f %.1f Tm (%s) Tj ET\n" % (ML, y[0], _pdf_txt(emp.get("nombre", "")))
        y[0] -= 18
        x = ML
        for i, htxt in enumerate(headers):
            if i in (0, 1, 2):
                c += text_op(x, y[0], b"F2", 8, htxt)
            elif i == 3:
                c += right(x + widths[i] - 10, y[0], b"F2", 8, htxt)
            else:
                c += text_op(x + 12, y[0], b"F2", 8, htxt)
            x += widths[i]
        y[0] -= 4
        c += b"%.1f %.1f m %.1f %.1f l S\n" % (ML, y[0], ML + usable, y[0])
        return c

    per_page = 38
    chunks = [entries[i:i + per_page] for i in range(0, max(1, len(entries)), per_page)] or [[]]
    if img_obj:
        img_ref = " /XObject << /Im0 %d 0 R >>" % (7 + 2 * len(chunks))
        raw, w, h, ncomp = img_obj
        cs = b"/DeviceRGB" if ncomp >= 3 else b"/DeviceGray"
        extra_objs.append(b"<< /Type /XObject /Subtype /Image /Width %d /Height %d /ColorSpace %s /BitsPerComponent 8 /Filter /DCTDecode /Length %d >>\nstream\n" % (
            w, h, cs, len(raw)) + raw + b"\nendstream")
    for pi, chunk in enumerate(chunks):
        c = b""
        y = [H_PT - MT]
        c = head_block(c, y, pi, len(chunks))
        for e in chunk:
            y[0] -= LH
            x = ML
            c += text_op(x, y[0], b"F1", 8, e[0])
            x += widths[0]
            c += text_op(x, y[0], b"F1", 8, e[1])
            x += widths[1]
            c += text_op(x, y[0], b"F1", 7.5, e[2][:30])
            x += widths[2]
            c += right(x + widths[3], y[0], b"F3", 8, e[3])
            x += widths[3]
            c += text_op(x + 12, y[0], b"F1", 7.5, e[4][:48])
            y[0] -= 2
        y[0] -= 4
        c += b"%.1f %.1f m %.1f %.1f l S\n" % (ML, y[0], ML + usable, y[0])
        if pi == len(chunks) - 1:
            try:
                _re = float(rec_extra)
            except (TypeError, ValueError):
                _re = 0
            _rl = ("Horas extra %s%%" % (int(_re) if float(_re).is_integer() else _re)) if _re > 0 else "Horas extra"
            summary = [
                ("%s: %.2fh" % (_rl, totals["te35"]), totals["mextra"]),
                ("Horas 100%%: %.2fh" % totals["te100"], totals["m100"]),
                ("Horas nocturnas: %.2fh" % totals["tnoct"], totals["mnoct"]),
                ("Ausencias: %.2fh" % totals["taus"], None),
            ]
            for label, val in summary:
                y[0] -= LH
                c += text_op(ML, y[0], b"F1", 8.5, label)
                if val is not None:
                    c += right(ML + usable, y[0], b"F3", 8.5, _money(val))
            y[0] -= 13
            c += text_op(ML, y[0], b"F2", 10, "TOTAL HORAS EXTRA")
            c += right(ML + usable, y[0], b"F2", 10, _money(totals["total"]))
        yy = MB - 4
        c += b"BT /F1 7 Tf 1 0 0 1 %.1f %.1f Tm (Pag. %d de %d) Tj ET\n" % (ML, yy, pi + 1, len(chunks))
        pages.append((W_PT, H_PT, c, img_ref if pi == 0 else ""))
    return _assemble_pdf(pages, extra_objs)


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


def _anniversary(ing, offset=1):
    """Fecha en que se cumplen `offset` anos de servicio desde el ingreso.

    Criterio 29 de febrero: en anos no bisiestos el aniversario es el 28 de
    febrero (mismo criterio en devengo, disponibilidad y anos cumplidos)."""
    y = ing.year + int(offset)
    try:
        return _date(y, ing.month, ing.day)
    except ValueError:
        return _date(y, 2, 28)  # solo posible si ing es 29-feb y el ano destino no es bisiesto


def service_years(fecha_ingreso_iso, ref=None):
    a = _date_of(fecha_ingreso_iso)
    if not a:
        return 0
    t = ref or _date.today()
    n = 0
    while _anniversary(a, n + 1) <= t:
        n += 1
    return n


def _round_half(x):
    return round(float(x or 0) * 2) / 2


def _fifo_allocate(emp, taken_rows, payout_rows, holidays, policy="strict"):
    """Asignacion FIFO acumulativa de dias de vacaciones por año de servicio.

    Parte de los saldos devengados (14/ano) y procesa TODOS los movimientos
    (disfrutados y pagados) en orden cronologico ascendente (desempate por id):
    cada movimiento descuenta primero del año mas antiguo con saldo y sigue
    con los siguientes al agotarlo. Un ano solo es consumible desde su
    aniversario (disponibilidad historica): los movimientos anteriores a ese
    aniversario no tocan ese saldo. Ningun dia se asigna dos veces.

    Politica 'strict' (defecto): lo que excede el saldo devengado en la fecha
    del movimiento queda sin_asignar.
    Politica 'advance': ese excedente queda como anticipo (cola FIFO por
    movimiento); al devengarse cada año nuevo, absorbe primero los anticipos
    pendientes mas antiguos, con trazabilidad movimiento -> año que lo absorbio.
    Devuelve (asignaciones, balances) con anticipado/anticipos_absorbidos/anticipado_pendiente por movimiento."""
    from datetime import timedelta
    advance = (policy == "advance")
    movs = []
    for v in taken_rows or []:
        dias = vacation_workdays(v["inicio"], v["fin"], holidays) if v["fin"] else _round_half(v["dias"])
        movs.append((v["inicio"] or "", str(v["id"]), "vacation", v["id"], float(dias or 0)))
    for p in payout_rows or []:
        movs.append((p["fecha"] or "", str(p["id"]), "payout", p["id"], float(_round_half(p["dias"]))))
    movs.sort(key=lambda t: (t[0], t[1]))

    def _entry(parts, sin_asignar, anticipado=0.0):
        return {"asignaciones": parts, "sin_asignar": _round_half(sin_asignar),
                "anticipado": _round_half(anticipado), "anticipos_absorbidos": [],
                "anticipado_pendiente": _round_half(anticipado if advance else 0.0)}

    ing = _date_of(emp["fecha_ingreso"]) if emp else None
    if not ing:
        return {(k, r): _entry([], d, anticipado=(d if advance else 0.0)) for _f, _s, k, r, d in movs}, []
    years = service_years(emp["fecha_ingreso"])
    buckets = []
    for y in range(years):
        start = _anniversary(ing, y)
        avail = _anniversary(ing, y + 1)
        end = avail - timedelta(days=1)
        buckets.append({"year": y + 1, "accrued": 14.0, "remaining": 14.0, "available_from": avail,
                        "start": start.isoformat(), "end": end.isoformat()})
    alloc = {}
    pending = []  # cola FIFO de anticipos: {"entry": alloc-entry, "remaining": float}
    activated = 0

    def _activate(bucket):
        if not advance:
            return
        for adv in pending:
            if adv["remaining"] <= 0 or bucket["remaining"] <= 0:
                continue
            take = _round_half(min(bucket["remaining"], adv["remaining"]))
            if take > 0:
                bucket["remaining"] = _round_half(bucket["remaining"] - take)
                adv["remaining"] = _round_half(adv["remaining"] - take)
                adv["entry"]["anticipos_absorbidos"].append({"year": bucket["year"], "days": take})

    for _fecha, _sid, kind, rid, dias in movs:
        fdate = _date_of(_fecha)
        while activated < len(buckets) and fdate is not None and buckets[activated]["available_from"] <= fdate:
            _activate(buckets[activated])
            activated += 1
        rem = _round_half(dias)
        parts = []
        for b in buckets[:activated]:
            if rem <= 0:
                break
            take = _round_half(min(b["remaining"], rem))
            if take > 0:
                parts.append({"year": b["year"], "days": take})
                b["remaining"] = _round_half(b["remaining"] - take)
                rem = _round_half(rem - take)
        if advance and rem > 0:
            entry = _entry(parts, rem, anticipado=rem)
            alloc[(kind, rid)] = entry
            pending.append({"entry": entry, "remaining": rem})
        else:
            alloc[(kind, rid)] = _entry(parts, rem)
    while activated < len(buckets):
        _activate(buckets[activated])
        activated += 1
    if advance:
        for adv in pending:
            adv["entry"]["anticipado_pendiente"] = _round_half(adv["remaining"])
            adv["entry"]["sin_asignar"] = _round_half(adv["remaining"])
    balances = [{"year": b["year"], "accrued": 14.0, "taken": _round_half(14.0 - b["remaining"]),
                 "balance": _round_half(b["remaining"]), "start": b["start"], "end": b["end"],
                 "available_from": b["available_from"].isoformat()} for b in buckets]
    return alloc, balances

def vacation_assignments(emp, taken_rows, payout_rows, holidays, policy="strict"):
    """Balances por año tras consumir todos los movimientos en FIFO (ver _fifo_allocate)."""
    _alloc, balances = _fifo_allocate(emp, taken_rows, payout_rows, holidays, policy)
    return balances

def vacation_balance(conn, ctx, emp):
    holidays = {r["fecha"] for r in conn.execute("SELECT fecha FROM pay_holidays").fetchall()}
    taken_rows = conn.execute("SELECT * FROM pay_vacations WHERE empleado_id=? ORDER BY inicio", (emp["id"],)).fetchall()
    payout_rows = conn.execute("SELECT * FROM pay_vacation_payouts WHERE empleado_id=? ORDER BY fecha", (emp["id"],)).fetchall()
    _policy = _vacation_policy(ctx, conn)
    alloc, balances = _fifo_allocate(emp, taken_rows, payout_rows, holidays, _policy)
    accrued = sum(b["accrued"] for b in balances)
    taken = sum((vacation_workdays(v["inicio"], v["fin"], holidays) if v["fin"] else _round_half(v["dias"])) for v in taken_rows)
    paid = sum(_round_half(p["dias"]) for p in payout_rows)
    balance = sum(b["balance"] for b in balances)
    ant_pend = sum(e.get("anticipado_pendiente") or 0 for e in alloc.values())
    ant_abs = sum(sum(a["days"] for a in e.get("anticipos_absorbidos") or []) for e in alloc.values())
    return {"years": len(balances), "accrued": accrued, "taken": _round_half(taken),
            "paid": _round_half(paid), "balance": _round_half(balance), "year_balances": balances,
            "policy": _policy, "anticipado_pendiente": _round_half(ant_pend), "anticipado_absorbido": _round_half(ant_abs)}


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


def _fmt_days(n):
    n = float(n or 0)
    return str(int(n)) if float(n).is_integer() else ("%g" % n)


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
        h.json({"employees": [public_employee(r, conn) for r in rows]})
    finally:
        conn.close()


def post_employee(h, m, q):
    if not h.require_admin():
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
        h.audit("nomina.employee_create", row["id"])
        h.json({"employee": public_employee(row, conn)}, 201)
    finally:
        conn.close()


def patch_employee(h, m, q):
    if not h.require_admin():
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
        h.audit("nomina.employee_update", r2["id"])
        h.json({"employee": public_employee(r2, conn)})
    finally:
        conn.close()


def delete_employee(h, m, q):
    if not h.require_admin():
        return
    conn = h.db()
    try:
        used = conn.execute("SELECT COUNT(*) c FROM pay_entries WHERE empleado_id=?", (m.group(1),)).fetchone()["c"]
        if used:
            conn.execute("UPDATE pay_employees SET estado='inactivo', updated_at=? WHERE id=?", (now_iso(), m.group(1)))
            conn.commit()
            h.audit("nomina.employee_delete", m.group(1), {"deactivated": True})
            h.json({"ok": True, "deactivated": True})
        else:
            conn.execute("DELETE FROM pay_contracts WHERE empleado_id=?", (m.group(1),))
            conn.execute("DELETE FROM pay_employees WHERE id=?", (m.group(1),))
            conn.commit()
            h.audit("nomina.employee_delete", m.group(1), {"deactivated": False})
            h.json({"ok": True})
    finally:
        conn.close()



def _parse_contract(data):
    salario = money_cents(data, "salario_cents", "salario")
    if salario is None or salario <= 0:
        return None, "El salario debe ser mayor a 0."
    inicio = iso_from_any(clean_str(data.get("inicio"), 20))
    if not inicio:
        return None, "Indica la fecha de inicio."
    tipo = clean_str(data.get("tipo_salida") or data.get("tipoSalida"), 40)
    return {"salario_cents": salario, "puesto": clean_str(data.get("puesto"), 80), "inicio": inicio,
            "fin": iso_from_any(clean_str(data.get("fin"), 20)),
            "tipo_salida": tipo if tipo in TIPOS_SALIDA else "",
            "motivo_salida": clean_str(data.get("motivo_salida") or data.get("motivoSalida"), 200),
            "nota": clean_str(data.get("nota"), 200)}, ""


def get_contracts(h, m, q):
    if not h.require_auth():
        return
    conn = h.db()
    try:
        emp = conn.execute("SELECT * FROM pay_employees WHERE id=?", (m.group(1),)).fetchone()
        if not emp:
            return h.json({"error": "empleado no encontrado"}, 404)
        rows = conn.execute("SELECT * FROM pay_contracts WHERE empleado_id=? ORDER BY inicio DESC, rowid DESC", (emp["id"],)).fetchall()
        vig = eff_contract(conn, emp["id"])
        h.json({"contracts": [public_contract(r) for r in rows], "vigente_id": vig["id"] if vig else "",
                "empleado": public_employee(emp, conn)})
    finally:
        conn.close()


def post_contract(h, m, q):
    if not h.require_admin():
        return
    data = h.body()
    if data is None:
        return h.json({"error": "datos invalidos"}, 400)
    vals, err = _parse_contract(data)
    if err:
        return h.json({"error": err}, 400)
    conn = h.db()
    try:
        emp = conn.execute("SELECT * FROM pay_employees WHERE id=?", (m.group(1),)).fetchone()
        if not emp:
            return h.json({"error": "empleado no encontrado"}, 404)
        cid, ts = new_id("ct_"), now_iso()
        conn.execute("""INSERT INTO pay_contracts (id,empleado_id,salario_cents,puesto,inicio,fin,tipo_salida,motivo_salida,nota,created_at,updated_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                     (cid, emp["id"], vals["salario_cents"], vals["puesto"], vals["inicio"], vals["fin"],
                      vals["tipo_salida"], vals["motivo_salida"], vals["nota"], ts, ts))
        conn.commit()
        h.audit("nomina.contract_create", cid, {"empleado_id": m.group(1)})
        h.json({"contract": public_contract(conn.execute("SELECT * FROM pay_contracts WHERE id=?", (cid,)).fetchone())}, 201)
    finally:
        conn.close()


def patch_contract(h, m, q):
    if not h.require_admin():
        return
    data = h.body()
    if data is None:
        return h.json({"error": "datos invalidos"}, 400)
    vals, err = _parse_contract(data)
    if err:
        return h.json({"error": err}, 400)
    conn = h.db()
    try:
        row = conn.execute("SELECT * FROM pay_contracts WHERE id=? AND empleado_id=?", (m.group(2), m.group(1))).fetchone()
        if not row:
            return h.json({"error": "contrato no encontrado"}, 404)
        conn.execute("""UPDATE pay_contracts SET salario_cents=?, puesto=?, inicio=?, fin=?,
            tipo_salida=?, motivo_salida=?, nota=?, updated_at=? WHERE id=?""",
                     (vals["salario_cents"], vals["puesto"], vals["inicio"], vals["fin"],
                      vals["tipo_salida"], vals["motivo_salida"], vals["nota"], now_iso(), row["id"]))
        conn.commit()
        h.audit("nomina.contract_update", row["id"], {"empleado_id": m.group(1)})
        h.json({"contract": public_contract(conn.execute("SELECT * FROM pay_contracts WHERE id=?", (row["id"],)).fetchone())})
    finally:
        conn.close()


def delete_contract(h, m, q):
    if not h.require_admin():
        return
    conn = h.db()
    try:
        row = conn.execute("SELECT * FROM pay_contracts WHERE id=? AND empleado_id=?", (m.group(2), m.group(1))).fetchone()
        if not row:
            return h.json({"error": "contrato no encontrado"}, 404)
        conn.execute("DELETE FROM pay_contracts WHERE id=?", (row["id"],))
        conn.commit()
        h.audit("nomina.contract_delete", m.group(2), {"empleado_id": m.group(1)})
        h.json({"ok": True})
    finally:
        conn.close()



def public_special(conn, row):
    emp = conn.execute("SELECT nombre FROM pay_employees WHERE id=?", (row["empleado_id"],)).fetchone()
    return {"id": row["id"], "empleado_id": row["empleado_id"], "period_id": row["period_id"] if "period_id" in row.keys() else "", "empleado_nombre": emp["nombre"] if emp else "",
            "tipo": row["tipo"], "concepto": row["concepto"], "monto_cents": row["monto_cents"],
            "monto": money(row["monto_cents"]), "fecha": row["fecha"], "nota": row["nota"],
            "created_at": row["created_at"], "updated_at": row["updated_at"]}


def _special_year(data, fecha):
    try:
        return int(data.get("year") or (fecha[:4] if fecha else 0)) or _date.today().year
    except (TypeError, ValueError):
        return _date.today().year


def get_specials(h, m, q):
    if not h.require_auth():
        return
    conn = h.db()
    try:
        emp_id = clean_str((q.get("empleado_id") or [""])[0], 40)
        tipo = clean_str((q.get("tipo") or [""])[0], 30)
        sql, args = "SELECT * FROM pay_special_payments WHERE 1=1", []
        if emp_id:
            sql += " AND empleado_id=?"
            args.append(emp_id)
        if tipo in SPECIAL_TIPOS:
            sql += " AND tipo=?"
            args.append(tipo)
        if (q.get("sin_periodo") or [""])[0] in ("1", "true"):
            sql += " AND (period_id IS NULL OR period_id='')"
        rows = conn.execute(sql + " ORDER BY fecha DESC, rowid DESC LIMIT 200", args).fetchall()
        total = sum(r["monto_cents"] for r in rows)
        h.json({"payments": [public_special(conn, r) for r in rows], "total_cents": total})
    finally:
        conn.close()


def get_special_preview(h, m, q):
    if not h.require_auth():
        return
    conn = h.db()
    try:
        emp_id = clean_str((q.get("empleado_id") or [""])[0], 40)
        emp = conn.execute("SELECT * FROM pay_employees WHERE id=?", (emp_id,)).fetchone()
        if not emp:
            return h.json({"error": "empleado no encontrado"}, 404)
        try:
            year = int((q.get("year") or [""])[0] or _date.today().year)
        except ValueError:
            year = _date.today().year
        calc = salary_year(conn, emp, year)
        h.json({"year": year, "empleado_id": emp_id, **calc})
    finally:
        conn.close()


def post_special(h, m, q):
    if not h.require_admin():
        return
    data = h.body()
    if data is None:
        return h.json({"error": "datos invalidos"}, 400)
    tipo = clean_str(data.get("tipo"), 30)
    if tipo not in SPECIAL_TIPOS:
        return h.json({"error": "tipo de pago invalido"}, 400)
    conn = h.db()
    try:
        emp_id = clean_str(data.get("empleado_id"), 40)
        emp = conn.execute("SELECT * FROM pay_employees WHERE id=?", (emp_id,)).fetchone()
        if not emp:
            return h.json({"error": "empleado no encontrado"}, 400)
        fecha = iso_from_any(clean_str(data.get("fecha"), 20)) or now_iso()[:10]
        monto = money_cents(data, "monto_cents", "monto")
        if tipo == "regalia" and monto is None:
            monto = salary_year(conn, emp, _special_year(data, fecha))["regal_cents"]
        if monto is None or monto < 0:
            return h.json({"error": "indica el monto del pago"}, 400)
        concepto = clean_str(data.get("concepto"), 160)
        if not concepto:
            concepto = {"regalia": "Regalia de Navidad %d" % _special_year(data, fecha), "bonificacion": "Bonificacion",
                        "gratificacion": "Gratificacion", "otro": "Pago especial"}[tipo]
        period_id = clean_str(data.get("period_id"), 40)
        if period_id and not conn.execute("SELECT 1 FROM pay_periods WHERE id=?", (period_id,)).fetchone():
            return h.json({"error": "corrida de pago no encontrada"}, 400)
        pid, ts = new_id("sp_"), now_iso()
        conn.execute("""INSERT INTO pay_special_payments (id,empleado_id,period_id,tipo,concepto,monto_cents,fecha,nota,created_at,updated_at)
            VALUES (?,?,?,?,?,?,?,?,?,?)""",
                     (pid, emp_id, period_id, tipo, concepto, monto, fecha, clean_str(data.get("nota"), 200), ts, ts))
        conn.commit()
        h.audit("nomina.special_create", pid, {"tipo": data.get("tipo"), "monto": data.get("monto")})
        h.json({"payment": public_special(conn, conn.execute("SELECT * FROM pay_special_payments WHERE id=?", (pid,)).fetchone())}, 201)
    finally:
        conn.close()


def post_regalia_all(h, m, q):
    """Regalia de Navidad para todos los activos: promedio del año segun
    contratos, prorrateado si trabajó menos del año. Omite a quien ya la tenga ese año."""
    if not h.require_admin():
        return
    data = h.body() or {}
    conn = h.db()
    try:
        fecha = iso_from_any(clean_str(data.get("fecha"), 20)) or now_iso()[:10]
        year = _special_year(data, fecha)
        fecha_use = fecha if fecha[:4] == str(year) else ("%d-12-20" % year)
        created, skipped, total = 0, 0, 0
        ts = now_iso()
        for emp in conn.execute("SELECT * FROM pay_employees WHERE estado='activo' ORDER BY nombre").fetchall():
            ya = conn.execute("SELECT id, period_id FROM pay_special_payments WHERE empleado_id=? AND tipo='regalia' AND substr(fecha,1,4)=? ORDER BY rowid LIMIT 1",
                              (emp["id"], str(year))).fetchone()
            if ya:
                _pid = clean_str(data.get("period_id"), 40)
                if _pid and not (ya["period_id"] or ""):
                    conn.execute("UPDATE pay_special_payments SET period_id=? WHERE id=?", (_pid, ya["id"]))
                    created += 1
                    total += conn.execute("SELECT monto_cents FROM pay_special_payments WHERE id=?", (ya["id"],)).fetchone()[0]
                else:
                    skipped += 1
                continue
            calc = salary_year(conn, emp, year)
            if calc["regal_cents"] <= 0:
                skipped += 1
                continue
            conn.execute("""INSERT INTO pay_special_payments (id,empleado_id,period_id,tipo,concepto,monto_cents,fecha,nota,created_at,updated_at)
                VALUES (?,?,?, 'regalia', ?, ?, ?, '', ?, ?)""",
                         (new_id("sp_"), emp["id"], clean_str(data.get("period_id"), 40), "Regalia de Navidad %d" % year, calc["regal_cents"], fecha_use, ts, ts))
            created += 1
            total += calc["regal_cents"]
        conn.commit()
        h.audit("nomina.regalia_all", "", {"created": created, "skipped": skipped, "total_cents": total, "year": year})
        h.json({"created": created, "skipped": skipped, "total_cents": total, "year": year})
    finally:
        conn.close()


def patch_special(h, m, q):
    if not h.require_admin():
        return
    data = h.body()
    if data is None:
        return h.json({"error": "datos invalidos"}, 400)
    conn = h.db()
    try:
        row = conn.execute("SELECT * FROM pay_special_payments WHERE id=?", (m.group(1),)).fetchone()
        if not row:
            return h.json({"error": "pago no encontrado"}, 404)
        tipo = clean_str(data.get("tipo", row["tipo"]), 30)
        if tipo not in SPECIAL_TIPOS:
            return h.json({"error": "tipo de pago invalido"}, 400)
        monto = money_cents(data, "monto_cents", "monto")
        if monto is None:
            monto = row["monto_cents"]
        if monto < 0:
            return h.json({"error": "monto invalido"}, 400)
        conn.execute("""UPDATE pay_special_payments SET tipo=?, concepto=?, monto_cents=?, fecha=?, nota=?, updated_at=? WHERE id=?""",
                     (tipo, clean_str(data.get("concepto", row["concepto"]), 160), monto,
                      iso_from_any(clean_str(data.get("fecha", row["fecha"]), 20)) or row["fecha"],
                      clean_str(data.get("nota", row["nota"]), 200), now_iso(), row["id"]))
        conn.commit()
        h.audit("nomina.special_update", row["id"], {"monto": data.get("monto")})
        h.json({"payment": public_special(conn, conn.execute("SELECT * FROM pay_special_payments WHERE id=?", (row["id"],)).fetchone())})
    finally:
        conn.close()


def delete_special(h, m, q):
    if not h.require_admin():
        return
    conn = h.db()
    try:
        conn.execute("DELETE FROM pay_special_payments WHERE id=?", (m.group(1),))
        conn.commit()
        h.audit("nomina.special_delete", m.group(1))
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
    if not h.require_admin():
        return
    data = h.body()
    if data is None:
        return h.json({"error": "datos invalidos"}, 400)
    tipo = clean_str(data.get("tipo"), 30) or "nomina"
    if tipo not in ("nomina",) + SPECIAL_TIPOS:
        return h.json({"error": "tipo de pago invalido"}, 400)
    conn = h.db()
    try:
        pid = new_id("per_")
        if tipo == "nomina":
            try:
                year, month, half = int(data.get("year")), int(data.get("month")), int(data.get("half"))
            except (TypeError, ValueError):
                return h.json({"error": "quincena invalida"}, 400)
            if not (2000 <= year <= 2100 and 1 <= month <= 12 and half in (1, 2)):
                return h.json({"error": "quincena invalida"}, 400)
            if conn.execute("SELECT id FROM pay_periods WHERE tipo='nomina' AND year=? AND month=? AND half=?", (year, month, half)).fetchone():
                return h.json({"error": "esa quincena ya existe"}, 409)
            conn.execute("INSERT INTO pay_periods (id,year,month,half,tipo,created_at) VALUES (?,?,?,?,?,?)",
                         (pid, year, month, half, "nomina", now_iso()))
        else:
            fecha = iso_from_any(clean_str(data.get("fecha"), 20)) or now_iso()[:10]
            titulo = clean_str(data.get("titulo"), 120)
            if not titulo:
                _lbl = {"regalia": "Regalia de Navidad", "bonificacion": "Bonificacion", "gratificacion": "Gratificacion", "otro": "Pago especial"}[tipo]
                titulo = "%s %s" % (_lbl, fecha[:4])
            conn.execute("INSERT INTO pay_periods (id,year,month,half,tipo,titulo,fecha,created_at) VALUES (?,?,?,?,?,?,?,?)",
                         (pid, int(fecha[:4]), int(fecha[5:7]), 1, tipo, titulo, fecha, now_iso()))
        conn.commit()
        row = conn.execute("SELECT * FROM pay_periods WHERE id=?", (pid,)).fetchone()
        h.audit("nomina.period_create", row["id"], {"tipo": period_tipo(row)})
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
        if period_tipo(row) != "nomina":
            pagos = []
            for r in conn.execute("SELECT * FROM pay_special_payments WHERE period_id=? ORDER BY fecha, rowid", (row["id"],)).fetchall():
                emp = conn.execute("SELECT * FROM pay_employees WHERE id=?", (r["empleado_id"],)).fetchone()
                pagos.append({"pago_id": r["id"], "empleado_id": r["empleado_id"],
                              "empleado": public_employee(emp, conn, row) if emp else None,
                              "concepto": r["concepto"], "tipo": r["tipo"], "fecha": r["fecha"],
                              "nota": r["nota"], "monto_cents": r["monto_cents"]})
            return h.json({"period": per, "lines": pagos, "payments": pagos, "entries": [], "deductions": [], "settings": s})
        lines = []
        for e in conn.execute("SELECT * FROM pay_employees WHERE estado='activo' ORDER BY nombre").fetchall():
            c = calc_pay(conn, row, e, s)
            c["empleado"] = public_employee(e, conn, row)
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
    if not h.require_admin():
        return
    data = h.body()
    if data is None:
        return h.json({"error": "datos invalidos"}, 400)
    conn = h.db()
    try:
        row = conn.execute("SELECT * FROM pay_periods WHERE id=?", (m.group(1),)).fetchone()
        if not row:
            return h.json({"error": "quincena no encontrada"}, 404)
        if "pagada" in data:
            pagada = 1 if data.get("pagada") else 0
            fecha_pago = iso_from_any(clean_str(data.get("fecha_pago", ""), 20)) if pagada else ""
            if pagada and not fecha_pago:
                fecha_pago = now_iso()[:10]
        else:
            pagada, fecha_pago = row["pagada"], row["fecha_pago"]
        titulo = clean_str(data.get("titulo", row["titulo"]), 120) if period_tipo(row) != "nomina" else row["titulo"]
        fecha = (iso_from_any(clean_str(data.get("fecha", row["fecha"]), 20)) or row["fecha"]) if period_tipo(row) != "nomina" else row["fecha"]
        conn.execute("UPDATE pay_periods SET pagada=?, fecha_pago=?, titulo=?, fecha=? WHERE id=?", (pagada, fecha_pago, titulo, fecha, row["id"]))
        conn.commit()
        if "pagada" in data:
            h.audit("nomina.period_paid" if pagada else "nomina.period_reopened", row["id"], {"tipo": period_tipo(row)})
        else:
            h.audit("nomina.period_update", row["id"], {"titulo": titulo, "fecha": fecha})
        r2 = conn.execute("SELECT * FROM pay_periods WHERE id=?", (row["id"],)).fetchone()
        h.json({"period": public_period(r2, conn, _CTX[0])})
    finally:
        conn.close()


def delete_period(h, m, q):
    if not h.require_admin():
        return
    conn = h.db()
    try:
        conn.execute("DELETE FROM pay_special_payments WHERE period_id=?", (m.group(1),))
        conn.execute("DELETE FROM pay_periods WHERE id=?", (m.group(1),))
        conn.commit()
        h.audit("nomina.period_delete", m.group(1))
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
        h.audit("nomina.entry_create", m.group(1), {"empleado_id": data.get("empleado_id"), "fecha": data.get("fecha")})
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
        h.audit("nomina.entry_update", m.group(1))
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
        h.audit("nomina.entry_delete", m.group(1))
        h.json({"ok": True})
    finally:
        conn.close()


def post_deduction(h, m, q):
    if not h.require_admin():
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
        h.audit("nomina.deduction_create", m.group(1), {"empleado_id": data.get("empleado_id"), "monto": data.get("monto")})
        h.json({"ok": True}, 201)
    finally:
        conn.close()


def delete_deduction(h, m, q):
    if not h.require_admin():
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
        h.audit("nomina.deduction_delete", m.group(1))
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
    if not h.require_admin():
        return
    data = h.body()
    if data is None:
        return h.json({"error": "datos invalidos"}, 400)
    conn = h.db()
    try:
        ctx = _CTX[0]
        for k in ("dias_mes", "horas_jornada", "rec_extra", "rec_100", "rec_noct"):
            if k in data:
                ctx.set_setting(conn, "nomina_" + k, clean_str(data.get(k), 12))
                conn.execute("DELETE FROM settings WHERE key=?", (k,))  # cierra la clave legada
        if data.get("vacation_policy") in ("strict", "advance"):
            ctx.set_setting(conn, "nomina_vacation_policy", data["vacation_policy"])
            conn.execute("DELETE FROM settings WHERE key='vacation_policy'")
        conn.commit()
        h.audit("nomina.settings_update", "settings", {"keys": sorted(data.keys())})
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
    if not h.require_admin():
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
        h.audit("nomina.holiday_create", "", {"fecha": data.get("fecha")})
        h.json({"ok": True})
    finally:
        conn.close()


def delete_holiday(h, m, q):
    if not h.require_admin():
        return
    conn = h.db()
    try:
        conn.execute("DELETE FROM pay_holidays WHERE id=?", (m.group(1),))
        conn.commit()
        h.audit("nomina.holiday_delete", m.group(1))
        h.json({"ok": True})
    finally:
        conn.close()


def get_period_csv(h, m, q):
    if not h.require_admin():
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
            w.writerow([e["nombre"], emp_eff(conn, e, row)[1], "%.2f" % (c["fijo_cents"] / 100), c["horas"]["e35"],
                        "%.2f" % (c["m_extra_cents"] / 100), c["horas"]["e100"], "%.2f" % (c["m100_cents"] / 100),
                        c["horas"]["noct"], "%.2f" % (c["m_noct_cents"] / 100), c["horas"]["aus"],
                        "%.2f" % (c["m_aus_cents"] / 100), "%.2f" % (c["otros_desc_cents"] / 100),
                        "%.2f" % (c["total_cents"] / 100), e["banco"], e["cuenta"]])
        h.audit("nomina.export_csv", row["id"])
        h.send_bytes(buf.getvalue().encode("utf-8-sig"), "text/csv; charset=utf-8",
                     "nomina_%s%s_%s.csv" % (row["year"], str(row["month"]).zfill(2), row["half"]))
    finally:
        conn.close()


def get_period_bhd(h, m, q):
    if not h.require_admin():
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
        h.audit("nomina.export_bhd", row["id"])
        h.send_bytes(("\r\n".join(lines) + ("\r\n" if lines else "")).encode("utf-8"),
                     "text/plain; charset=utf-8",
                     "nomina_bhd_%s%s_%s.txt" % (row["year"], str(row["month"]).zfill(2), row["half"]))
    finally:
        conn.close()



def _special_rows(conn, row):
    return conn.execute("""SELECT sp.*, e.nombre AS emp_nombre, e.puesto AS emp_puesto, e.banco AS emp_banco, e.cuenta AS emp_cuenta
        FROM pay_special_payments sp JOIN pay_employees e ON e.id=sp.empleado_id
        WHERE sp.period_id=? ORDER BY e.nombre, sp.fecha""", (row["id"],)).fetchall()


def get_special_csv(h, m, q):
    if not h.require_admin():
        return
    conn = h.db()
    try:
        row = _period_or_none(conn, m.group(1))
        if not row or period_tipo(row) == "nomina":
            return h.json({"error": "pago especial no encontrado"}, 404)
        ctx = _CTX[0]
        cur = ctx.setting(conn, "currency", "RD$")
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow([_period_label(row)])
        w.writerow(["Empleado", "Puesto", "Concepto", "Fecha", "Monto (%s)" % cur, "Banco", "Cuenta"])
        for r in _special_rows(conn, row):
            _emp = conn.execute("SELECT * FROM pay_employees WHERE id=?", (r["empleado_id"],)).fetchone()
            _pue = emp_eff(conn, _emp, row)[1] if _emp else r["emp_puesto"]
            w.writerow([r["emp_nombre"], _pue,
                        r["concepto"], _dmy(r["fecha"]), "%.2f" % (r["monto_cents"] / 100), r["emp_banco"], r["emp_cuenta"]])
        h.audit("nomina.special_export_csv", row["id"], {"tipo": period_tipo(row)})
        h.send_bytes(buf.getvalue().encode("utf-8-sig"), "text/csv; charset=utf-8",
                     "pago_especial_%s.csv" % re.sub(r"[^A-Za-z0-9]+", "_", _period_label(row))[:50])
    finally:
        conn.close()


def get_special_bhd(h, m, q):
    if not h.require_admin():
        return
    conn = h.db()
    try:
        row = _period_or_none(conn, m.group(1))
        if not row or period_tipo(row) == "nomina":
            return h.json({"error": "pago especial no encontrado"}, 404)
        agg = {}
        for r in _special_rows(conn, row):
            if "bhd" not in (r["emp_banco"] or "").lower():
                continue
            a = agg.setdefault(r["empleado_id"], {"cuenta": r["emp_cuenta"] or "", "nombre": r["emp_nombre"], "monto": 0})
            a["monto"] += r["monto_cents"]
        lines = [";".join([a["cuenta"], a["nombre"], "1", "%.2f" % (a["monto"] / 100), (_period_label(row)[:40])]) for a in agg.values()]
        h.audit("nomina.special_export_bhd", row["id"], {"tipo": period_tipo(row)})
        h.send_bytes(("\r\n".join(lines) + ("\r\n" if lines else "")).encode("utf-8"),
                     "text/plain; charset=utf-8",
                     "pago_especial_bhd_%s.txt" % re.sub(r"[^A-Za-z0-9]+", "_", _period_label(row))[:50])
    finally:
        conn.close()


def get_special_pdf(h, m, q):
    if not h.require_admin():
        return
    conn = h.db()
    try:
        row = _period_or_none(conn, m.group(1))
        if not row or period_tipo(row) == "nomina":
            return h.json({"error": "pago especial no encontrado"}, 404)
        ctx = _CTX[0]
        s = pay_settings(conn, ctx)
        agg = {}
        for r in _special_rows(conn, row):
            a = agg.setdefault(r["empleado_id"], [r["emp_nombre"], 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0])
            a[7] += r["monto_cents"] / 100
        rows = [tuple(v) for v in agg.values()]
        pdf = build_nomina_pdf(ctx.setting(conn, "company", ""), _logo_dataurl(conn), _period_label(row), rows, s["rec_extra"])
        h.audit("nomina.special_export_pdf", row["id"], {"tipo": period_tipo(row)})
        h.send_bytes(pdf, "application/pdf", "pago_especial_%s.pdf" % re.sub(r"[^A-Za-z0-9]+", "_", _period_label(row))[:50])
    finally:
        conn.close()


def get_special_volante(h, m, q):
    if not h.require_admin():
        return
    pago_id = clean_str((q.get("pago_id") or [""])[0], 40)
    conn = h.db()
    try:
        row = _period_or_none(conn, m.group(1))
        sp = conn.execute("SELECT * FROM pay_special_payments WHERE id=? AND period_id=?", (pago_id, m.group(1))).fetchone() if pago_id else None
        if not row or period_tipo(row) == "nomina" or not sp:
            return h.json({"error": "pago no encontrado"}, 404)
        emp = conn.execute("SELECT * FROM pay_employees WHERE id=?", (sp["empleado_id"],)).fetchone()
        ctx = _CTX[0]
        puesto = emp_eff(conn, emp, row)[1] if emp else ""
        monto = sp["monto_cents"] / 100
        calc = {"fijo": 0.0, "e35": 0, "vExtra": 0.0, "mExtra": 0.0, "e100": 0, "v100": 0.0, "m100": 0.0,
                "noct": 0, "vNoct": 0.0, "mNoct": 0.0, "aus": 0, "mAus": 0.0,
                "manual": [{"concepto": sp["concepto"], "monto": monto}], "total": monto}
        pdf = build_volante_pdf(ctx.setting(conn, "company", ""), _logo_dataurl(conn), _period_label(row),
                                {"nombre": emp["nombre"] if emp else "", "puesto": puesto}, calc,
                                encabezado="VOLANTE DE PAGO ESPECIAL", mostrar_fijo=False, manual_prefix="")
        h.audit("nomina.special_export_volante", row["id"], {"pago_id": sp["id"], "tipo": period_tipo(row)})
        h.send_bytes(pdf, "application/pdf", _pdf_filename("volante", row, emp["nombre"] if emp else "pago"))
    finally:
        conn.close()


def _vac_record_rows(conn, emp_id=None):
    """Filas de registros (disfrutadas + pagadas) como en la app original."""
    sql = "SELECT v.*, e.nombre AS emp_nombre FROM pay_vacations v JOIN pay_employees e ON e.id=v.empleado_id"
    args = []
    if emp_id:
        sql += " WHERE v.empleado_id=?"
        args.append(emp_id)
    rows = []
    holidays = {r["fecha"] for r in conn.execute("SELECT fecha FROM pay_holidays").fetchall()}
    for v in conn.execute(sql + " ORDER BY v.inicio", args).fetchall():
        dias = vacation_workdays(v["inicio"], v["fin"], holidays) if v["fin"] else _round_half(v["dias"])
        per = (_dmy(v["inicio"]) if v["inicio"] else "-") + ((" → " + _dmy(v["fin"])) if v["fin"] else "")
        rows.append(["Disfrutadas", v["emp_nombre"], _fmt_days(dias), per, "", v["nota"] or ""])
    sql2 = "SELECT p.*, e.nombre AS emp_nombre FROM pay_vacation_payouts p JOIN pay_employees e ON e.id=p.empleado_id"
    args2 = []
    if emp_id:
        sql2 += " WHERE p.empleado_id=?"
        args2.append(emp_id)
    for p in conn.execute(sql2 + " ORDER BY p.fecha", args2).fetchall():
        rows.append(["Pagados", p["emp_nombre"], _fmt_days(p["dias"]), _dmy(p["fecha"]) if p["fecha"] else "-",
                     _money(p["monto_cents"] / 100), p["nota"] or ""])
    return rows


def get_vacations_pdf(h, m, q):
    if not h.require_admin():
        return
    emp_id = clean_str((q.get("empleado_id") or q.get("emp") or ["all"])[0], 40) or "all"
    conn = h.db()
    try:
        ctx = _CTX[0]
        company = ctx.setting(conn, "company", "")
        logo = _logo_dataurl(conn)
        if emp_id != "all":
            emp = conn.execute("SELECT * FROM pay_employees WHERE id=?", (emp_id,)).fetchone()
            if not emp:
                return h.json({"error": "empleado no encontrado"}, 404)
            b = vacation_balance(conn, ctx, emp)
            subtitle = "%s · Corresp. %s · Tomados %s · Pagados %s · Saldo %s" % (
                emp["nombre"] or "-", _fmt_days(b["accrued"]), _fmt_days(b["taken"]), _fmt_days(b["paid"]), _fmt_days(b["balance"]))
            if b.get("anticipado_pendiente"):
                subtitle += " · Anticipo pend. %s" % _fmt_days(b["anticipado_pendiente"])
            columns = [("TIPO", 1.2, "l"), ("EMPLEADO", 2, "l"), ("DIAS", 0.7, "r"),
                       ("FECHA/PERIODO", 1.8, "l"), ("MONTO", 1.1, "r"), ("NOTA", 2, "l")]
            rows = _vac_record_rows(conn, emp["id"])
            fname = "vacaciones_%s.pdf" % re.sub(r"[^A-Za-z0-9]+", "_", emp["nombre"] or "empleado")[:40]
            h.audit("nomina.export_vacations_pdf", emp["id"], {"empleado": emp["nombre"]})
        else:
            show_inactive = (q.get("show_inactive") or ["0"])[0] in ("1", "true")
            emps = conn.execute("SELECT * FROM pay_employees ORDER BY nombre").fetchall()
            rows = []
            for e in emps:
                if not show_inactive and e["estado"] == "inactivo":
                    continue
                b = vacation_balance(conn, ctx, e)
                rows.append([e["nombre"] or "-", _fmt_days(b["accrued"]), _fmt_days(b["taken"]), _fmt_days(b["paid"]), _fmt_days(b.get("anticipado_pendiente") or 0), _fmt_days(b["balance"])])
            columns = [("EMPLEADO", 2.4, "l"), ("CORRESP.", 1, "r"), ("TOMADOS", 1, "r"), ("PAGADOS", 1, "r"), ("ANTICIP.", 1, "r"), ("SALDO", 1, "r")]
            subtitle = "14 días por año cumplido · Saldo = corresp. - tomados - pagados"
            fname = "vacaciones.pdf"
            h.audit("nomina.export_vacations_pdf", "all")
        pdf = build_table_pdf(company, logo, "VACACIONES" if emp_id != "all" else "BALANCE DE VACACIONES", subtitle, columns, rows, None)
        h.send_bytes(pdf, "application/pdf", fname)
    finally:
        conn.close()


def get_vacations_csv(h, m, q):
    if not h.require_admin():
        return
    emp_id = clean_str((q.get("empleado_id") or q.get("emp") or ["all"])[0], 40) or "all"
    conn = h.db()
    try:
        ctx = _CTX[0]
        policy = _vacation_policy(ctx, conn)
        holidays = {r["fecha"] for r in conn.execute("SELECT fecha FROM pay_holidays").fetchall()}
        emps = conn.execute("SELECT * FROM pay_employees ORDER BY nombre").fetchall()
        if emp_id != "all":
            emps = [e for e in emps if e["id"] == emp_id]
            if not emps:
                return h.json({"error": "empleado no encontrado"}, 404)

        def _asig_txt(parts):
            return ", ".join("%d\u00b0 a\u00f1o: %sd" % (a["year"], _fmt_days(a["days"])) for a in parts or [])

        def _fila(tipo, emp, dias, periodo, monto, nota, a):
            return [tipo, emp["nombre"] or "-", _fmt_days(dias), periodo, monto, nota or "",
                    _asig_txt(a.get("asignaciones")), _fmt_days(a.get("anticipado") or 0),
                    _asig_txt(a.get("anticipos_absorbidos")), _fmt_days(a.get("anticipado_pendiente") or 0),
                    _fmt_days(a.get("sin_asignar") or 0)]

        rows = []
        for emp in emps:
            taken_rows = conn.execute("SELECT * FROM pay_vacations WHERE empleado_id=? ORDER BY inicio, id", (emp["id"],)).fetchall()
            payout_rows = conn.execute("SELECT * FROM pay_vacation_payouts WHERE empleado_id=? ORDER BY fecha, id", (emp["id"],)).fetchall()
            alloc, _yb = _fifo_allocate(emp, taken_rows, payout_rows, holidays, policy)
            for v in taken_rows:
                dias = vacation_workdays(v["inicio"], v["fin"], holidays) if v["fin"] else _round_half(v["dias"])
                per = (_dmy(v["inicio"]) if v["inicio"] else "-") + ((" \u2192 " + _dmy(v["fin"])) if v["fin"] else "")
                a = alloc.get(("vacation", v["id"]), {"asignaciones": [], "sin_asignar": dias, "anticipado": 0.0, "anticipos_absorbidos": [], "anticipado_pendiente": 0.0})
                rows.append(_fila("Disfrutadas", emp, dias, per, "", v["nota"] or "", a))
            for p in payout_rows:
                a = alloc.get(("payout", p["id"]), {"asignaciones": [], "sin_asignar": _round_half(p["dias"]), "anticipado": 0.0, "anticipos_absorbidos": [], "anticipado_pendiente": 0.0})
                rows.append(_fila("Pagados", emp, p["dias"], _dmy(p["fecha"]) if p["fecha"] else "-", _money(p["monto_cents"] / 100), p["nota"] or "", a))
        h.audit("nomina.export_vacations_csv", emp_id)
        buf = io.StringIO()
        w = csv.writer(buf, delimiter=";")
        w.writerow(["Tipo", "Empleado", "Dias", "Fecha/Periodo", "Monto (RD$)", "Nota",
                    "Asignado (devengado)", "Anticipado", "Absorbido por", "Anticipo pendiente", "Sin asignar"])
        for r in rows:
            w.writerow(r)
        h.send_bytes(buf.getvalue().encode("utf-8-sig"), "text/csv; charset=utf-8", "vacaciones.csv")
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
            out.append({"empleado": public_employee(e, conn), "years": b["years"], "accrued": b["accrued"],
                        "taken": b["taken"], "paid": b["paid"], "balance": b["balance"],
                        "anticipado_pendiente": b.get("anticipado_pendiente") or 0,
                        "anticipado_absorbido": b.get("anticipado_absorbido") or 0,
                        "policy": b.get("policy") or "strict"})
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
        taken_rows = conn.execute("SELECT * FROM pay_vacations WHERE empleado_id=? ORDER BY inicio, id", (emp["id"],)).fetchall()
        payout_rows = conn.execute("SELECT * FROM pay_vacation_payouts WHERE empleado_id=? ORDER BY fecha, id", (emp["id"],)).fetchall()
        alloc, _yb = _fifo_allocate(emp, taken_rows, payout_rows, holidays, _vacation_policy(ctx, conn))
        vacs = []
        for v in taken_rows:
            item = public_vacation(v)
            item["dias_taken"] = vacation_workdays(v["inicio"], v["fin"], holidays) if v["fin"] else _round_half(v["dias"])
            item["status"] = vacation_status(v["inicio"], v["fin"], v["dias"])
            _a = alloc.get(("vacation", v["id"]), {"asignaciones": [], "sin_asignar": item["dias_taken"], "anticipado": 0.0, "anticipos_absorbidos": [], "anticipado_pendiente": 0.0})
            item["asignaciones"] = _a["asignaciones"]
            item["sin_asignar"] = _a["sin_asignar"]
            item["anticipado"] = _a.get("anticipado", 0.0)
            item["anticipos_absorbidos"] = _a.get("anticipos_absorbidos", [])
            item["anticipado_pendiente"] = _a.get("anticipado_pendiente", 0.0)
            vacs.append(item)
        pays = []
        for p in payout_rows:
            item = public_payout(p)
            item["status"] = vacation_status(p["fecha"], p["fecha"], p["dias"])
            _a = alloc.get(("payout", p["id"]), {"asignaciones": [], "sin_asignar": _round_half(p["dias"]), "anticipado": 0.0, "anticipos_absorbidos": [], "anticipado_pendiente": 0.0})
            item["asignaciones"] = _a["asignaciones"]
            item["sin_asignar"] = _a["sin_asignar"]
            item["anticipado"] = _a.get("anticipado", 0.0)
            item["anticipos_absorbidos"] = _a.get("anticipos_absorbidos", [])
            item["anticipado_pendiente"] = _a.get("anticipado_pendiente", 0.0)
            pays.append(item)
        h.json({"empleado": public_employee(emp, conn), "balance": b, "vacations": vacs, "payouts": pays})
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
        h.audit("nomina.vacation_create", vid, {"empleado_id": data.get("empleado_id")})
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
        h.audit("nomina.vacation_update", row["id"])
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
        h.audit("nomina.vacation_delete", m.group(1))
        h.json({"ok": True})
    finally:
        conn.close()


def post_payout(h, m, q):
    if not h.require_admin():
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
        diario_cents = (emp_eff(conn, emp)[0] / 100) / s["dias_mes"] * 100
        monto_cents = int(round(dias * diario_cents))
        fecha = iso_from_any(clean_str(data.get("fecha"), 20)) or now_iso()[:10]
        pid, ts = new_id("vp_"), now_iso()
        conn.execute("INSERT INTO pay_vacation_payouts (id,empleado_id,fecha,dias,monto_cents,nota,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?)",
                     (pid, emp_id, fecha, dias, monto_cents, clean_str(data.get("nota"), 200), ts, ts))
        conn.commit()
        h.audit("nomina.payout_create", pid, {"empleado_id": data.get("empleado_id"), "dias": data.get("dias")})
        h.json({"payout": public_payout(conn.execute("SELECT * FROM pay_vacation_payouts WHERE id=?", (pid,)).fetchone())}, 201)
    finally:
        conn.close()


def patch_payout(h, m, q):
    if not h.require_admin():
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
        diario_cents = (emp_eff(conn, emp)[0] / 100) / s["dias_mes"] * 100
        monto_cents = int(round(dias * diario_cents))
        fecha = iso_from_any(clean_str(data.get("fecha", row["fecha"]), 20)) or row["fecha"]
        conn.execute("UPDATE pay_vacation_payouts SET fecha=?, dias=?, monto_cents=?, nota=?, updated_at=? WHERE id=?",
                     (fecha, dias, monto_cents, clean_str(data.get("nota", row["nota"]), 200), now_iso(), row["id"]))
        conn.commit()
        h.audit("nomina.payout_update", row["id"])
        h.json({"payout": public_payout(conn.execute("SELECT * FROM pay_vacation_payouts WHERE id=?", (row["id"],)).fetchone())})
    finally:
        conn.close()


def delete_payout(h, m, q):
    if not h.require_admin():
        return
    conn = h.db()
    try:
        conn.execute("DELETE FROM pay_vacation_payouts WHERE id=?", (m.group(1),))
        conn.commit()
        h.audit("nomina.payout_delete", m.group(1))
        h.json({"ok": True})
    finally:
        conn.close()


def _dmy(iso):
    iso = iso_from_any(iso or "")
    if not iso:
        return str(iso or "")
    return "%s/%s/%s" % (iso[8:10], iso[5:7], iso[0:4])


def _period_label(row):
    if period_tipo(row) != "nomina":
        return (row["titulo"] if "titulo" in row.keys() and row["titulo"] else "Pago especial") + (" · " + _dmy(row["fecha"]) if "fecha" in row.keys() and row["fecha"] else "")
    return "%s %02d/%d" % ("1ra Quincena" if row["half"] == 1 else "2da Quincena", int(row["month"]), int(row["year"]))


def _rates_for(conn, ctx, emp, period=None):
    s = pay_settings(conn, ctx)
    _sal, _pue, _ct = emp_eff(conn, emp, period)
    hora = ((_sal / 100) / s["dias_mes"] / s["horas_jornada"]) if s["dias_mes"] and s["horas_jornada"] else 0.0
    return s, {"vExtra": hora * (1 + s["rec_extra"] / 100), "v100": hora * (1 + s["rec_100"] / 100), "vNoct": hora * (1 + s["rec_noct"] / 100), "hora": hora}


def _logo_dataurl(conn):
    try:
        return _CTX[0].logo_dataurl(conn)
    except Exception:
        return ""


def _pdf_filename(prefix, row, emp_nombre=None):
    raw = emp_nombre or "empleado"
    raw = raw.replace("Ñ", "N").replace("ñ", "n")
    return "%s_%d%02d_Q%d_%s.pdf" % (prefix, row["year"], row["month"], row["half"], re.sub(r"[^A-Za-z0-9]+", "_", raw)[:30])


def get_volante_pdf(h, m, q):
    if not h.require_admin():
        return
    emp_id = (q.get("empleado_id") or [""])[0]
    conn = h.db()
    try:
        ctx = _CTX[0]
        row = _period_or_none(conn, m.group(1))
        emp = conn.execute("SELECT * FROM pay_employees WHERE id=?", (emp_id,)).fetchone()
        if not row or not emp:
            return h.json({"error": "quincena o empleado no encontrado"}, 404)
        s, rates = _rates_for(conn, ctx, emp, row)
        _sal, _pue, _ct = emp_eff(conn, emp, row)
        c = calc_pay(conn, row, emp, s)
        manual = [{"concepto": (d["nota"] or "Descuento"), "monto": -d["monto_cents"] / 100}
                  for d in conn.execute("SELECT * FROM pay_deductions WHERE period_id=? AND empleado_id=? ORDER BY created_at", (row["id"], emp["id"])).fetchall()]
        calc = {"fijo": c["fijo_cents"] / 100, "e35": c["horas"]["e35"], "vExtra": rates["vExtra"], "mExtra": c["m_extra_cents"] / 100,
                "e100": c["horas"]["e100"], "v100": rates["v100"], "m100": c["m100_cents"] / 100,
                "noct": c["horas"]["noct"], "vNoct": rates["vNoct"], "mNoct": c["m_noct_cents"] / 100,
                "aus": c["horas"]["aus"], "mAus": c["m_aus_cents"] / 100, "manual": manual, "total": c["total_cents"] / 100}
        try:
            pdf = build_volante_pdf(ctx.setting(conn, "company", ""), _logo_dataurl(conn), _period_label(row),
                                    {"nombre": emp["nombre"], "puesto": _pue}, calc)
        except Exception:
            return h.json({"error": "no se pudo generar el PDF"}, 500)
        h.audit("nomina.export_volante", row["id"], {"empleado_id": emp["id"]})
        h.send_bytes(pdf, "application/pdf", _pdf_filename("volante", row, emp["nombre"]))
    finally:
        conn.close()


def get_detalle_pdf(h, m, q):
    if not h.require_admin():
        return
    emp_id = (q.get("empleado_id") or [""])[0]
    conn = h.db()
    try:
        ctx = _CTX[0]
        row = _period_or_none(conn, m.group(1))
        emp = conn.execute("SELECT * FROM pay_employees WHERE id=?", (emp_id,)).fetchone()
        if not row or not emp:
            return h.json({"error": "quincena o empleado no encontrado"}, 404)
        s, rates = _rates_for(conn, ctx, emp, row)
        holidays = {r["fecha"] for r in conn.execute("SELECT fecha FROM pay_holidays").fetchall()}
        WD = ["LUN", "MAR", "MIE", "JUE", "VIE", "SAB", "DOM"]
        det_rows = []
        te35 = te100 = tnoct = taus = mextra = m100 = mnoct = 0.0
        for en in conn.execute("SELECT * FROM pay_entries WHERE period_id=? AND empleado_id=? ORDER BY fecha", (row["id"], emp["id"])).fetchall():
            d = _date_of(en["fecha"])
            if not d:
                continue
            fecha_dmy = "%02d/%02d/%d" % (d.day, d.month, d.year)
            dbl = en["fecha"] in holidays or d.weekday() == 6
            a35, a100, an, aa = en["extra35"] or 0, en["extra100"] or 0, en["noct"] or 0, en["aus_horas"] or 0
            if dbl:
                e100 = a35 + a100 + an
                m_e, m_1, m_n = 0.0, e100 * rates["v100"], 0.0
                te100 += e100
                m100 += m_1
            else:
                m_e, m_1, m_n = a35 * rates["vExtra"], a100 * rates["v100"], an * rates["vNoct"]
                te35 += a35
                te100 += a100
                tnoct += an
                mextra += m_e
                m100 += m_1
                mnoct += m_n
            taus += aa
            parts = []
            if a35:
                parts.append("%.2fh%s" % (a35, "100" if dbl else "ext"))
            if a100:
                parts.append("%.2fh100" % a100)
            if an:
                parts.append("%.2fh%s" % (an, "100" if dbl else "noct"))
            if aa:
                parts.append("aus %.2fh" % aa)
            det_rows.append((fecha_dmy, WD[d.weekday()], " + ".join(parts) or "-",
                             _money(m_e + m_1 + m_n), str(en["nota"] or "")))
        totals = {"te35": te35, "mextra": mextra, "te100": te100, "m100": m100,
                  "tnoct": tnoct, "mnoct": mnoct, "taus": taus, "total": mextra + m100 + mnoct}
        try:
            pdf = build_detalle_pdf(ctx.setting(conn, "company", ""), _logo_dataurl(conn), _period_label(row),
                                    {"nombre": emp["nombre"]}, {"vExtra": rates["vExtra"], "v100": rates["v100"], "vNoct": rates["vNoct"]},
                                    det_rows, totals, s["rec_extra"])
        except Exception:
            return h.json({"error": "no se pudo generar el PDF"}, 500)
        h.audit("nomina.export_detalle", row["id"], {"empleado_id": emp["id"]})
        h.send_bytes(pdf, "application/pdf", _pdf_filename("detalle", row, emp["nombre"]))
    finally:
        conn.close()


def get_nomina_pdf(h, m, q):
    if not h.require_admin():
        return
    conn = h.db()
    try:
        ctx = _CTX[0]
        row = _period_or_none(conn, m.group(1))
        if not row:
            return h.json({"error": "quincena no encontrada"}, 404)
        s = pay_settings(conn, ctx)
        rows = []
        for e in conn.execute("SELECT * FROM pay_employees WHERE estado='activo' ORDER BY nombre").fetchall():
            c = calc_pay(conn, row, e, s)
            rows.append((e["nombre"], c["fijo_cents"] / 100, c["m_extra_cents"] / 100, c["m100_cents"] / 100,
                         c["m_noct_cents"] / 100, c["m_aus_cents"] / 100, c["otros_desc_cents"] / 100, c["total_cents"] / 100))
        try:
            pdf = build_nomina_pdf(ctx.setting(conn, "company", ""), _logo_dataurl(conn), _period_label(row), rows, s["rec_extra"])
        except Exception:
            return h.json({"error": "no se pudo generar el PDF"}, 500)
        h.audit("nomina.export_pdf", row["id"])
        h.send_bytes(pdf, "application/pdf", "nomina_%d%02d_Q%d.pdf" % (row["year"], row["month"], row["half"]))
    finally:
        conn.close()


ROUTES = [
    ("GET", r"^/api/modules/nomina/employees$", get_employees),
    ("POST", r"^/api/modules/nomina/employees$", post_employee),
    ("PATCH", r"^/api/modules/nomina/employees/([A-Za-z0-9_]+)$", patch_employee),
    ("DELETE", r"^/api/modules/nomina/employees/([A-Za-z0-9_]+)$", delete_employee),
    ("GET", r"^/api/modules/nomina/employees/([A-Za-z0-9_]+)/contracts$", get_contracts),
    ("POST", r"^/api/modules/nomina/employees/([A-Za-z0-9_]+)/contracts$", post_contract),
    ("PATCH", r"^/api/modules/nomina/employees/([A-Za-z0-9_]+)/contracts/([A-Za-z0-9_]+)$", patch_contract),
    ("DELETE", r"^/api/modules/nomina/employees/([A-Za-z0-9_]+)/contracts/([A-Za-z0-9_]+)$", delete_contract),
    ("GET", r"^/api/modules/nomina/special-payments$", get_specials),
    ("GET", r"^/api/modules/nomina/special-payments/preview$", get_special_preview),
    ("POST", r"^/api/modules/nomina/special-payments$", post_special),
    ("POST", r"^/api/modules/nomina/special-payments/regalia$", post_regalia_all),
    ("PATCH", r"^/api/modules/nomina/special-payments/([A-Za-z0-9_]+)$", patch_special),
    ("DELETE", r"^/api/modules/nomina/special-payments/([A-Za-z0-9_]+)$", delete_special),
    ("GET", r"^/api/modules/nomina/periods$", get_periods),
    ("POST", r"^/api/modules/nomina/periods$", post_period),
    ("GET", r"^/api/modules/nomina/periods/([A-Za-z0-9_]+)$", get_period),
    ("PATCH", r"^/api/modules/nomina/periods/([A-Za-z0-9_]+)$", patch_period),
    ("DELETE", r"^/api/modules/nomina/periods/([A-Za-z0-9_]+)$", delete_period),
    ("GET", r"^/api/modules/nomina/periods/([A-Za-z0-9_]+)/csv$", get_period_csv),
    ("GET", r"^/api/modules/nomina/periods/([A-Za-z0-9_]+)/bhd$", get_period_bhd),
    ("GET", r"^/api/modules/nomina/periods/([A-Za-z0-9_]+)/volante-pdf$", get_volante_pdf),
    ("GET", r"^/api/modules/nomina/periods/([A-Za-z0-9_]+)/detalle-pdf$", get_detalle_pdf),
    ("GET", r"^/api/modules/nomina/periods/([A-Za-z0-9_]+)/nomina-pdf$", get_nomina_pdf),
    ("GET", r"^/api/modules/nomina/periods/([A-Za-z0-9_]+)/special-csv$", get_special_csv),
    ("GET", r"^/api/modules/nomina/periods/([A-Za-z0-9_]+)/special-bhd$", get_special_bhd),
    ("GET", r"^/api/modules/nomina/periods/([A-Za-z0-9_]+)/special-pdf$", get_special_pdf),
    ("GET", r"^/api/modules/nomina/periods/([A-Za-z0-9_]+)/volante-especial$", get_special_volante),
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
    ("GET", r"^/api/modules/nomina/vacations/pdf$", get_vacations_pdf),
    ("GET", r"^/api/modules/nomina/vacations/csv$", get_vacations_csv),
    ("GET", r"^/api/modules/nomina/vacations/employees/([A-Za-z0-9_]+)$", get_vacation_detail),
    ("POST", r"^/api/modules/nomina/vacations$", post_vacation),
    ("PATCH", r"^/api/modules/nomina/vacations/([A-Za-z0-9_]+)$", patch_vacation),
    ("DELETE", r"^/api/modules/nomina/vacations/([A-Za-z0-9_]+)$", delete_vacation),
    ("POST", r"^/api/modules/nomina/vacation-payouts$", post_payout),
    ("PATCH", r"^/api/modules/nomina/vacation-payouts/([A-Za-z0-9_]+)$", patch_payout),
    ("DELETE", r"^/api/modules/nomina/vacation-payouts/([A-Za-z0-9_]+)$", delete_payout),
]

_CTX = [None]


def _fmt_money(ctx, conn, cents):
    cur = ctx.setting(conn, "currency", "RD$") if ctx else "RD$"
    return "%s %s" % (cur, format((cents or 0) / 100, ",.2f"))


def tool_resumen(ctx, conn, user, args):
    activos = conn.execute("SELECT COUNT(*) c FROM pay_employees WHERE estado='activo'").fetchone()["c"]
    pend = conn.execute("SELECT COUNT(*) c FROM pay_periods WHERE pagada=0").fetchone()["c"]
    last = conn.execute("SELECT * FROM pay_periods WHERE tipo='nomina' ORDER BY year DESC, month DESC, half DESC LIMIT 1").fetchone()
    ultima = None
    if last:
        s = pay_settings(conn, ctx)
        total = sum(calc_pay(conn, last, e, s)["total_cents"]
                    for e in conn.execute("SELECT * FROM pay_employees WHERE estado='activo'").fetchall())
        ultima = {"periodo": "%s %02d/%d" % ("1ra Quincena" if last["half"] == 1 else "2da Quincena", last["month"], last["year"]),
                  "pagada": bool(last["pagada"]), "total": _fmt_money(ctx, conn, total)}
    esp = conn.execute("SELECT COUNT(*) c, COALESCE(SUM(monto_cents),0) t FROM pay_special_payments").fetchone()
    return {"empleados_activos": activos, "quincenas_pendientes": pend, "ultima_quincena": ultima,
            "pagos_especiales": {"cantidad": esp["c"], "total": _fmt_money(ctx, conn, esp["t"])}}


def tool_empleados(ctx, conn, user, args):
    rows = conn.execute("SELECT * FROM pay_employees WHERE estado='activo' ORDER BY nombre").fetchall()
    return {"empleados": [{"nombre": r["nombre"], "puesto": emp_eff(conn, r)[1], "salario_mensual": _fmt_money(ctx, conn, emp_eff(conn, r)[0]),
                            "banco": r["banco"]} for r in rows]}


def tool_crear_empleado(ctx, conn, user, args):
    args = args or {}
    nombre = clean_str(args.get("nombre"), 120)
    salario = money_cents(args, "salario_cents", "salario")
    if not nombre or salario is None or salario < 0:
        return {"error": "nombre y salario mensual requeridos"}
    eid, ts = new_id("emp_"), now_iso()
    conn.execute("""INSERT INTO pay_employees (id,nombre,cedula,telefono,puesto,salario_cents,banco,cuenta,fecha_nacimiento,fecha_ingreso,estado,created_at,updated_at)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                 (eid, nombre, clean_str(args.get("cedula"), 20), clean_str(args.get("telefono"), 30),
                  clean_str(args.get("puesto"), 80), salario, clean_str(args.get("banco"), 40),
                  clean_str(args.get("cuenta"), 40), "", iso_from_any(clean_str(args.get("fecha_ingreso"), 20)), "activo", ts, ts))
    conn.commit()
    return {"ok": True, "id": eid, "nombre": nombre, "salario_mensual": _fmt_money(ctx, conn, salario)}


def tool_pagos_especiales(ctx, conn, user, args):
    """Pagos especiales registrados en el ERP (regalia, bonificaciones...)."""
    args = args or {}
    tipo = clean_str(args.get("tipo"), 30)
    sql = """SELECT sp.*, e.nombre AS emp_nombre FROM pay_special_payments sp
             JOIN pay_employees e ON e.id=sp.empleado_id WHERE 1=1"""
    params = []
    if tipo in SPECIAL_TIPOS:
        sql += " AND sp.tipo=?"
        params.append(tipo)
    try:
        year = int(args.get("year") or 0) or None
    except (TypeError, ValueError):
        year = None
    if year:
        sql += " AND substr(sp.fecha,1,4)=?"
        params.append(str(year))
    emp_q = clean_str(args.get("empleado"), 80)
    if emp_q:
        sql += " AND e.nombre LIKE ?"
        params.append("%" + emp_q + "%")
    rows = conn.execute(sql + " ORDER BY sp.fecha DESC, sp.rowid DESC LIMIT 50", params).fetchall()
    total = sum(r["monto_cents"] for r in rows)
    return {"cantidad": len(rows), "total": _fmt_money(ctx, conn, total),
            "pagos": [{"empleado": r["emp_nombre"], "tipo": r["tipo"], "concepto": r["concepto"],
                       "fecha": r["fecha"], "monto": _fmt_money(ctx, conn, r["monto_cents"])} for r in rows]}


def tool_regalia(ctx, conn, user, args):
    """Regalia calculada desde contratos (promedio del año ponderado, prorrateada)
    y lo que ya hay registrado para ese empleado/año."""
    args = args or {}
    emp_id = clean_str(args.get("empleado_id"), 40)
    emp = conn.execute("SELECT * FROM pay_employees WHERE id=?", (emp_id,)).fetchone() if emp_id else None
    if not emp:
        nombre = clean_str(args.get("empleado") or args.get("nombre"), 80)
        if not nombre:
            return {"error": "indica el empleado (nombre)"}
        matches = conn.execute("SELECT * FROM pay_employees WHERE nombre LIKE ? ORDER BY nombre", ("%" + nombre + "%",)).fetchall()
        if not matches:
            return {"error": "empleado no encontrado: " + nombre}
        if len(matches) > 1:
            return {"error": "hay varios empleados con ese nombre", "nombres": [m["nombre"] for m in matches]}
        emp = matches[0]
    try:
        year = int(args.get("year") or _date.today().year)
    except (TypeError, ValueError):
        year = _date.today().year
    calc = salary_year(conn, emp, year)
    reg = conn.execute("SELECT COALESCE(SUM(monto_cents),0) t, COUNT(*) c FROM pay_special_payments WHERE empleado_id=? AND tipo='regalia' AND substr(fecha,1,4)=?",
                       (emp["id"], str(year))).fetchone()
    return {"empleado": emp["nombre"], "year": year,
            "promedio_salarial": _fmt_money(ctx, conn, calc["avg_cents"]),
            "dias_trabajados": calc["days"], "dias_del_anio": calc["days_in_year"],
            "prorrateado": calc["days"] < calc["days_in_year"],
            "regalia_calculada": _fmt_money(ctx, conn, calc["regal_cents"]),
            "regalia_registrada": _fmt_money(ctx, conn, reg["t"]) if reg["c"] else None,
            "segmentos": [{"desde": sg["desde"], "hasta": sg["hasta"], "dias": sg["dias"],
                           "salario": _fmt_money(ctx, conn, sg["salario_cents"])} for sg in calc["segments"]]}


def _find_emp_tool(conn, args):
    """Empleado por id o nombre parcial unico. Devuelve (emp, error_dict|None)."""
    args = args or {}
    emp_id = clean_str(args.get("empleado_id"), 40)
    emp = conn.execute("SELECT * FROM pay_employees WHERE id=?", (emp_id,)).fetchone() if emp_id else None
    if emp:
        return emp, None
    nombre = clean_str(args.get("empleado") or args.get("nombre"), 80)
    if not nombre:
        return None, {"error": "indica el empleado (nombre)"}
    matches = conn.execute("SELECT * FROM pay_employees WHERE nombre LIKE ? ORDER BY nombre", ("%" + nombre + "%",)).fetchall()
    if not matches:
        return None, {"error": "empleado no encontrado: " + nombre}
    if len(matches) > 1:
        return None, {"error": "hay varios empleados con ese nombre", "nombres": [mm["nombre"] for mm in matches]}
    return matches[0], None


def _period_summary(ctx, conn, row):
    pub = public_period(row, conn, ctx)
    return {"id": row["id"], "tipo": pub["tipo"], "titulo": _period_label(row), "pagada": bool(row["pagada"]),
            "fecha_pago": row["fecha_pago"] or None, "total": _fmt_money(ctx, conn, pub.get("total_cents") or 0),
            "empleados": pub.get("employees")}


def _period_for_fecha(conn, fecha_iso, crear=False):
    """Quincena (tipo nomina) que contiene la fecha. None si no existe y crear=False."""
    y, m, d = int(fecha_iso[:4]), int(fecha_iso[5:7]), int(fecha_iso[8:10])
    half = 1 if d <= 15 else 2
    row = conn.execute("SELECT * FROM pay_periods WHERE tipo='nomina' AND year=? AND month=? AND half=?", (y, m, half)).fetchone()
    if row or not crear:
        return row, False
    pid = new_id("per_")
    conn.execute("INSERT INTO pay_periods (id,year,month,half,tipo,created_at) VALUES (?,?,?,?,?,?)",
                 (pid, y, m, half, "nomina", now_iso()))
    return conn.execute("SELECT * FROM pay_periods WHERE id=?", (pid,)).fetchone(), True


def tool_corridas(ctx, conn, user, args):
    """Lista las corridas de pago (nominas quincenales y especiales) del ERP."""
    args = args or {}
    tipo = clean_str(args.get("tipo"), 30)
    sql, params = "SELECT * FROM pay_periods WHERE 1=1", []
    if tipo in ("nomina",) + SPECIAL_TIPOS:
        sql += " AND tipo=?"
        params.append(tipo)
    try:
        year = int(args.get("year") or 0) or None
    except (TypeError, ValueError):
        year = None
    if year:
        sql += " AND year=?"
        params.append(year)
    rows = conn.execute(sql + " ORDER BY year DESC, month DESC, half DESC, created_at DESC LIMIT 20", params).fetchall()
    return {"corridas": [_period_summary(ctx, conn, r) for r in rows]}


def tool_detalle_corrida(ctx, conn, user, args):
    """Detalle por empleado de una corrida (quincena: calculo; especial: pagos)."""
    args = args or {}
    pid = clean_str(args.get("id"), 40)
    row = conn.execute("SELECT * FROM pay_periods WHERE id=?", (pid,)).fetchone() if pid else None
    if not row:
        return {"error": "corrida no encontrada; primero lista las corridas con nomina_corridas para obtener su id"}
    out = _period_summary(ctx, conn, row)
    if period_tipo(row) == "nomina":
        s = pay_settings(conn, ctx)
        lines = []
        for e in conn.execute("SELECT * FROM pay_employees WHERE estado='activo' ORDER BY nombre").fetchall():
            c = calc_pay(conn, row, e, s)
            lines.append({"empleado": e["nombre"], "sueldo_fijo": _fmt_money(ctx, conn, c["fijo_cents"]),
                          "horas_extra": c["horas"]["e35"], "horas_100": c["horas"]["e100"],
                          "nocturnas": c["horas"]["noct"], "ausencias": c["horas"]["aus"],
                          "descuentos": _fmt_money(ctx, conn, c["otros_desc_cents"]),
                          "total": _fmt_money(ctx, conn, c["total_cents"])})
        out["lineas"] = lines
    else:
        out["pagos"] = [{"empleado": r["emp_nombre"], "concepto": r["concepto"], "fecha": r["fecha"],
                         "monto": _fmt_money(ctx, conn, r["monto_cents"])} for r in _special_rows(conn, row)]
    return out


def tool_agregar_horas(ctx, conn, user, args):
    """Agrega horas (extra35/extra100/nocturnas/ausencia) a un empleado en una fecha.
    Crea la quincena si no existe; si ya hay registro ese dia, suma."""
    args = args or {}
    emp, err = _find_emp_tool(conn, args)
    if err:
        return err
    fecha = iso_from_any(clean_str(args.get("fecha"), 20))
    if not fecha:
        return {"error": "indica la fecha (AAAA-MM-DD)"}
    tipo_h = clean_str(args.get("tipo_horas") or args.get("tipo"), 20)
    campo = {"extra35": "extra35", "extra": "extra35", "extra100": "extra100", "100": "extra100",
             "nocturnas": "noct", "noct": "noct", "ausencia": "aus_horas", "ausencia_pagada": "aus_horas"}.get(tipo_h)
    if not campo:
        return {"error": "tipo_horas invalido (usa extra35, extra100, nocturnas o ausencia)"}
    try:
        horas = _round_half(args.get("horas"))
    except Exception:
        horas = 0
    if not horas or horas <= 0:
        return {"error": "indica las horas (mayor a 0)"}
    row, creada = _period_for_fecha(conn, fecha, crear=True)
    if row["pagada"]:
        return {"error": "la quincena de esa fecha esta pagada/bloqueada"}
    ex = conn.execute("SELECT * FROM pay_entries WHERE period_id=? AND empleado_id=? AND fecha=?", (row["id"], emp["id"], fecha)).fetchone()
    ts = now_iso()
    nota = clean_str(args.get("nota"), 200)
    if ex:
        nuevo = _round_half((ex[campo] or 0) + horas)
        sets = "%s=?" % campo
        aus_flag = ", aus_pagadas=?" if campo == "aus_horas" else ""
        vals = [nuevo] + ([1 if (tipo_h == "ausencia_pagada" or args.get("aus_pagadas")) else ex["aus_pagadas"]] if aus_flag else []) + [ts, ex["id"]]
        conn.execute("UPDATE pay_entries SET %s%s, nota=CASE WHEN ?<>'' THEN ? ELSE nota END, updated_at=? WHERE id=?" % (sets, aus_flag),
                     tuple(vals[:-2] + [nota, nota] + vals[-2:]))
    else:
        vals = {"extra35": 0.0, "extra100": 0.0, "noct": 0.0, "aus_horas": 0.0}
        vals[campo] = horas
        conn.execute("""INSERT INTO pay_entries (id,period_id,empleado_id,fecha,extra35,extra100,noct,aus_horas,aus_pagadas,nota,created_at,updated_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                     (new_id("en_"), row["id"], emp["id"], fecha, vals["extra35"], vals["extra100"], vals["noct"], vals["aus_horas"],
                      1 if (tipo_h == "ausencia_pagada" or args.get("aus_pagadas")) else 0, nota, ts, ts))
    conn.commit()
    en = conn.execute("SELECT * FROM pay_entries WHERE period_id=? AND empleado_id=? AND fecha=?", (row["id"], emp["id"], fecha)).fetchone()
    return {"ok": True, "empleado": emp["nombre"], "fecha": fecha, "quincena": _period_label(row),
            "periodo_creado": creada,
            "registro": {"extra35": en["extra35"], "extra100": en["extra100"], "nocturnas": en["noct"], "ausencia": en["aus_horas"]}}


def tool_agregar_descuento(ctx, conn, user, args):
    """Agrega un descuento manual a un empleado en la quincena de una fecha."""
    args = args or {}
    emp, err = _find_emp_tool(conn, args)
    if err:
        return err
    monto = money_cents(args, "monto_cents", "monto")
    if monto is None or monto <= 0:
        return {"error": "indica el monto del descuento (mayor a 0)"}
    fecha = iso_from_any(clean_str(args.get("fecha"), 20)) or now_iso()[:10]
    row, creada = _period_for_fecha(conn, fecha, crear=True)
    if row["pagada"]:
        return {"error": "la quincena de esa fecha esta pagada/bloqueada"}
    conn.execute("INSERT INTO pay_deductions (id,period_id,empleado_id,monto_cents,nota,created_at) VALUES (?,?,?,?,?,?)",
                 (new_id("dd_"), row["id"], emp["id"], monto, clean_str(args.get("concepto") or args.get("nota"), 200), now_iso()))
    conn.commit()
    return {"ok": True, "empleado": emp["nombre"], "monto": _fmt_money(ctx, conn, monto),
            "quincena": _period_label(row), "periodo_creado": creada}


def tool_crear_corrida(ctx, conn, user, args):
    """Crea una corrida de pago: nomina quincenal (year/month/half) o especial (tipo+titulo+fecha)."""
    args = args or {}
    tipo = clean_str(args.get("tipo"), 30) or "nomina"
    if tipo not in ("nomina",) + SPECIAL_TIPOS:
        return {"error": "tipo invalido"}
    pid = new_id("per_")
    if tipo == "nomina":
        try:
            year, month, half = int(args.get("year")), int(args.get("month")), int(args.get("half"))
        except (TypeError, ValueError):
            return {"error": "para tipo nomina indica year, month (1-12) y half (1 o 2)"}
        if not (2000 <= year <= 2100 and 1 <= month <= 12 and half in (1, 2)):
            return {"error": "quincena invalida"}
        if conn.execute("SELECT 1 FROM pay_periods WHERE tipo='nomina' AND year=? AND month=? AND half=?", (year, month, half)).fetchone():
            return {"error": "esa quincena ya existe"}
        conn.execute("INSERT INTO pay_periods (id,year,month,half,tipo,created_at) VALUES (?,?,?,?,?,?)",
                     (pid, year, month, half, "nomina", now_iso()))
    else:
        fecha = iso_from_any(clean_str(args.get("fecha"), 20)) or now_iso()[:10]
        titulo = clean_str(args.get("titulo"), 120) or ("%s %s" % ({"regalia": "Regalia de Navidad", "bonificacion": "Bonificacion", "gratificacion": "Gratificacion", "otro": "Pago especial"}[tipo], fecha[:4]))
        conn.execute("INSERT INTO pay_periods (id,year,month,half,tipo,titulo,fecha,created_at) VALUES (?,?,?,?,?,?,?,?)",
                     (pid, int(fecha[:4]), int(fecha[5:7]), 1, tipo, titulo, fecha, now_iso()))
    conn.commit()
    row = conn.execute("SELECT * FROM pay_periods WHERE id=?", (pid,)).fetchone()
    out = _period_summary(ctx, conn, row)
    out["ok"] = True
    return out


def tool_marcar_pagada(ctx, conn, user, args):
    """Marca una corrida como pagada (o la reabre con pagada=false)."""
    args = args or {}
    pid = clean_str(args.get("id"), 40)
    row = conn.execute("SELECT * FROM pay_periods WHERE id=?", (pid,)).fetchone() if pid else None
    if not row:
        return {"error": "corrida no encontrada; lista primero con nomina_corridas"}
    pagada = 1 if args.get("pagada", True) else 0
    fecha_pago = iso_from_any(clean_str(args.get("fecha_pago"), 20))
    if pagada and not fecha_pago:
        fecha_pago = now_iso()[:10]
    if not pagada:
        fecha_pago = ""
    conn.execute("UPDATE pay_periods SET pagada=?, fecha_pago=? WHERE id=?", (pagada, fecha_pago, row["id"]))
    conn.commit()
    r2 = conn.execute("SELECT * FROM pay_periods WHERE id=?", (row["id"],)).fetchone()
    out = _period_summary(ctx, conn, r2)
    out["ok"] = True
    return out


def tool_feriados(ctx, conn, user, args):
    """Dias feriados registrados en el ERP (filtran el calculo domingo/feriado 100%)."""
    args = args or {}
    sql, params = "SELECT * FROM pay_holidays WHERE 1=1", []
    try:
        year = int(args.get("year") or 0) or None
    except (TypeError, ValueError):
        year = None
    if year:
        sql += " AND substr(fecha,1,4)=?"
        params.append(str(year))
    dias = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
    rows = conn.execute(sql + " ORDER BY fecha LIMIT 100", params).fetchall()
    return {"feriados": [{"fecha": r["fecha"], "nombre": r["nombre"] or "Feriado",
                          "dia_semana": dias[_date.fromisoformat(r["fecha"]).weekday()] if r["fecha"] else ""} for r in rows]}


def tool_agregar_feriado(ctx, conn, user, args):
    """Registra un dia feriado (afecta el pago 100% de ese dia en las nominas)."""
    args = args or {}
    fecha = iso_from_any(clean_str(args.get("fecha"), 20))
    if not valid_date(fecha):
        return {"error": "indica la fecha del feriado (AAAA-MM-DD)"}
    nombre = clean_str(args.get("nombre"), 80) or "Feriado"
    conn.execute("INSERT OR REPLACE INTO pay_holidays (id,fecha,nombre) VALUES (?,?,?)", (new_id("hol_"), fecha, nombre))
    conn.commit()
    return {"ok": True, "fecha": fecha, "nombre": nombre}


def tool_vacaciones(ctx, conn, user, args):
    """Saldos de vacaciones calculados (FIFO por año de servicio, como la app)."""
    args = args or {}
    def resumen(emp):
        b = vacation_balance(conn, ctx, emp)
        return {"empleado": emp["nombre"], "estado": emp["estado"],
                "anios_cumplidos": b["years"], "corresponde": _fmt_days(b["accrued"]),
                "tomados": _fmt_days(b["taken"]), "pagados": _fmt_days(b["paid"]),
                "disponibles": _fmt_days(b["balance"]),
                "por_anio": [{"anio": y["year"], "corresponde": _fmt_days(y["accrued"]),
                              "tomados": _fmt_days(y["taken"]), "saldo": _fmt_days(y["balance"])} for y in b["year_balances"]]}
    if args.get("empleado") or args.get("empleado_id") or args.get("nombre"):
        emp, err = _find_emp_tool(conn, args)
        if err:
            return err
        out = resumen(emp)
        holidays = {r["fecha"] for r in conn.execute("SELECT fecha FROM pay_holidays").fetchall()}
        out["vacaciones_recientes"] = [
            {"desde": v["inicio"], "hasta": v["fin"] or None, "dias": _fmt_days(vacation_workdays(v["inicio"], v["fin"], holidays) if v["fin"] else _round_half(v["dias"]))}
            for v in conn.execute("SELECT * FROM pay_vacations WHERE empleado_id=? ORDER BY inicio DESC LIMIT 5", (emp["id"],)).fetchall()]
        out["pagos_recientes"] = [
            {"fecha": p["fecha"], "dias": _fmt_days(p["dias"]), "monto": _fmt_money(ctx, conn, p["monto_cents"])}
            for p in conn.execute("SELECT * FROM pay_vacation_payouts WHERE empleado_id=? ORDER BY fecha DESC LIMIT 5", (emp["id"],)).fetchall()]
        return out
    incluir = bool(args.get("incluir_inactivos"))
    emps = conn.execute("SELECT * FROM pay_employees ORDER BY nombre").fetchall()
    return {"empleados": [resumen(e) for e in emps if incluir or e["estado"] == "activo"]}


TOOLS = [
    {"name": "nomina_resumen", "label": "Resumen de nómina", "description": "Empleados activos, quincenas pendientes y total de la última quincena. Sin parametros.",
     "parameters": {"type": "object", "properties": {}}, "handler": tool_resumen},
    {"name": "nomina_empleados", "label": "Listar empleados", "description": "Empleados activos con puesto, salario mensual y banco. Sin parametros.",
     "parameters": {"type": "object", "properties": {}}, "handler": tool_empleados},
    {"name": "nomina_pagos_especiales", "label": "Pagos especiales", "description": "Lista los pagos especiales registrados en el ERP (regalia de Navidad, bonificaciones, gratificaciones y otros) con empleado, concepto, fecha y monto. Parametros opcionales: tipo (regalia|bonificacion|gratificacion|otro), year (ej. 2026), empleado (parte del nombre). Usala para responder cuanto se pago de regalia o bonificaciones; no calcules montos a mano.",
     "parameters": {"type": "object", "properties": {
         "tipo": {"type": "string", "description": "regalia, bonificacion, gratificacion u otro"},
         "year": {"type": "integer", "description": "año, ej. 2026"},
         "empleado": {"type": "string", "description": "parte del nombre del empleado"}}},
     "handler": tool_pagos_especiales},
    {"name": "nomina_regalia", "label": "Calcular regalía", "description": "Calcula la regalia de Navidad de un empleado desde el ERP: promedio salarial del año ponderado por sus contratos y prorrateado si trabajo menos del año. Tambien dice cuanto tiene ya registrado ese año. Parametros: empleado (nombre, puede ser parcial) y year opcional (por defecto el año actual). Usala siempre que pregunten cuanto le toca de regalia a alguien; no la calcules a mano.",
     "parameters": {"type": "object", "properties": {
         "empleado": {"type": "string", "description": "nombre del empleado (puede ser parcial)"},
         "empleado_id": {"type": "string"},
         "year": {"type": "integer", "description": "año, por defecto el actual"}}, "required": ["empleado"]},
     "handler": tool_regalia},
    {"name": "nomina_corridas", "label": "Listar corridas de pago", "description": "Lista las corridas de pago del ERP: nominas quincenales (tipo nomina) y pagos especiales (regalia, bonificacion, gratificacion, otro), con titulo, estado pagada/pendiente y total. Parametros opcionales: tipo y year. Devuelve ids para usar en nomina_detalle_corrida y nomina_marcar_pagada.",
     "parameters": {"type": "object", "properties": {
         "tipo": {"type": "string", "description": "nomina, regalia, bonificacion, gratificacion u otro"},
         "year": {"type": "integer"}}},
     "handler": tool_corridas},
    {"name": "nomina_detalle_corrida", "label": "Detalle de una corrida", "description": "Detalle por empleado de una corrida por su id: en una nomina quincenal trae sueldo fijo, horas extra/100/nocturnas/ausencias, descuentos y total por empleado; en una especial trae sus pagos con concepto y monto.",
     "parameters": {"type": "object", "properties": {
         "id": {"type": "string", "description": "id de la corrida (de nomina_corridas)"}}, "required": ["id"]},
     "handler": tool_detalle_corrida},
    {"name": "nomina_agregar_horas", "label": "Agregar horas a un empleado", "destructive": True,
     "description": "Agrega horas a un empleado en una fecha: tipo_horas extra35 (extra), extra100 (al 100%), nocturnas o ausencia, y cantidad en horas. Crea la quincena si no existe y suma si ya hay registro ese dia. Requiere confirmacion del usuario en el chat.",
     "parameters": {"type": "object", "properties": {
         "empleado": {"type": "string", "description": "nombre del empleado (puede ser parcial)"},
         "fecha": {"type": "string", "description": "AAAA-MM-DD"},
         "tipo_horas": {"type": "string", "description": "extra35, extra100, nocturnas, ausencia o ausencia_pagada"},
         "horas": {"type": "number"},
         "nota": {"type": "string"}}, "required": ["empleado", "fecha", "tipo_horas", "horas"]},
     "handler": tool_agregar_horas},
    {"name": "nomina_agregar_descuento", "label": "Agregar descuento manual", "destructive": True, "admin": True,
     "description": "Agrega un descuento manual a un empleado en la quincena de la fecha indicada (la crea si no existe). Requiere confirmacion del usuario en el chat.",
     "parameters": {"type": "object", "properties": {
         "empleado": {"type": "string"},
         "monto": {"type": "number", "description": "monto en RD$"},
         "concepto": {"type": "string"},
         "fecha": {"type": "string", "description": "AAAA-MM-DD (por defecto hoy)"}}, "required": ["empleado", "monto"]},
     "handler": tool_agregar_descuento},
    {"name": "nomina_crear_corrida", "label": "Crear corrida de pago", "destructive": True, "admin": True,
     "description": "Crea una corrida de pago vacia. Tipo nomina: year, month y half (1 o 2). Tipo especial (regalia/bonificacion/gratificacion/otro): titulo y fecha. Requiere confirmacion del usuario en el chat.",
     "parameters": {"type": "object", "properties": {
         "tipo": {"type": "string", "description": "nomina (defecto), regalia, bonificacion, gratificacion u otro"},
         "year": {"type": "integer"}, "month": {"type": "integer", "description": "1-12"},
         "half": {"type": "integer", "description": "1 o 2"},
         "titulo": {"type": "string"}, "fecha": {"type": "string", "description": "AAAA-MM-DD"}}},
     "handler": tool_crear_corrida},
    {"name": "nomina_marcar_pagada", "label": "Marcar corrida pagada", "destructive": True, "admin": True,
     "description": "Marca una corrida como pagada (cierra la quincena en solo lectura) o la reabre si pagada=false. Requiere confirmacion del usuario en el chat.",
     "parameters": {"type": "object", "properties": {
         "id": {"type": "string", "description": "id de la corrida"},
         "pagada": {"type": "boolean", "description": "true por defecto; false para reabrir"},
         "fecha_pago": {"type": "string", "description": "AAAA-MM-DD (por defecto hoy)"}}, "required": ["id"]},
     "handler": tool_marcar_pagada},
    {"name": "nomina_feriados", "label": "Listar feriados", "description": "Lista los dias feriados registrados en el ERP (con fecha, nombre y dia de semana). Parametro opcional year. Los feriados hacen que las horas trabajadas ese dia se paguen al 100%.",
     "parameters": {"type": "object", "properties": {
         "year": {"type": "integer", "description": "año, ej. 2026"}}},
     "handler": tool_feriados},
    {"name": "nomina_agregar_feriado", "label": "Registrar feriado", "destructive": True, "admin": True,
     "description": "Registra un dia feriado en el ERP (fecha AAAA-MM-DD y nombre, ej. Navidad). Si ya existe ese dia, actualiza su nombre. Requiere confirmacion del usuario en el chat.",
     "parameters": {"type": "object", "properties": {
         "fecha": {"type": "string", "description": "AAAA-MM-DD"},
         "nombre": {"type": "string", "description": "nombre del feriado"}}, "required": ["fecha"]},
     "handler": tool_agregar_feriado},
    {"name": "nomina_vacaciones", "label": "Vacaciones y saldo", "description": "Consulta los dias de vacaciones del ERP: saldo disponible por empleado (corresponde, tomados, pagados y disponibles, calculado por año de servicio con la misma logica de la app), con desglose por año y movimientos recientes. Sin parametros lista a los empleados activos; con empleado (nombre parcial) o empleado_id da el detalle de esa persona. Usala siempre que pregunten cuantos dias de vacaciones tiene alguien o quien tiene saldo pendiente; no calcules a mano.",
     "parameters": {"type": "object", "properties": {
         "empleado": {"type": "string", "description": "nombre del empleado (puede ser parcial)"},
         "empleado_id": {"type": "string"},
         "incluir_inactivos": {"type": "boolean", "description": "incluir empleados inactivos en el listado (por defecto solo activos)"}}},
     "handler": tool_vacaciones},
    {"name": "nomina_crear_empleado", "label": "Crear empleado", "destructive": True, "admin": True,
     "description": "Crea un empleado activo. Requiere nombre y salario mensual numerico; puesto, cedula, banco y cuenta opcionales.",
     "parameters": {"type": "object", "properties": {
         "nombre": {"type": "string"}, "salario": {"type": "number"}, "puesto": {"type": "string"},
         "cedula": {"type": "string"}, "banco": {"type": "string"}, "cuenta": {"type": "string"},
         "fecha_ingreso": {"type": "string"}}, "required": ["nombre", "salario"]},
     "handler": tool_crear_empleado},
]


def search(ctx, conn, user, q):
    from urllib.parse import quote as _q
    q = (q or "").strip()
    if not q:
        return []
    items = []
    like = "%" + q + "%"
    for r in conn.execute("SELECT * FROM pay_employees WHERE nombre LIKE ? OR cedula LIKE ? ORDER BY nombre LIMIT 5", (like, like)).fetchall():
        _sal, _pue, _ct = emp_eff(conn, r)
        items.append({"title": r["nombre"],
                      "subtitle": "%s · %s" % (_fmt_money(ctx, conn, _sal) + "/mes" if _sal else "Sin salario", r["estado"]),
                      "icon": "users", "url": "/erp/modules/nomina/?accion=empleados&q=" + _q(q)})
    meses = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"]
    ql = q.lower()
    for r in conn.execute("SELECT * FROM pay_periods ORDER BY year DESC, month DESC, half DESC LIMIT 24").fetchall():
        label = "%s %02d/%d" % ("1ra Quincena" if r["half"] == 1 else "2da Quincena", r["month"], r["year"])
        if ql in label.lower() or meses[r["month"] - 1] in ql or ql in str(r["year"]):
            items.append({"title": label, "subtitle": "Pagada" if r["pagada"] else "Pendiente",
                          "icon": "calendar", "url": "/erp/modules/nomina/?accion=quincenas"})
            if len(items) >= 8:
                break
    return items


def register(ctx):
    _CTX[0] = ctx
    return {"init_db": init_db, "routes": ROUTES, "dashboard": dashboard, "tools": TOOLS, "search": search,
            "schema_version": 2, "migrations": {2: migrate_v2}}
