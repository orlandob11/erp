"""Modulo Impuestos (submodulo 606 - Compras DGII) del ERP.

El nucleo descubre este modulo desde modules/impuestos/module.json,
ejecuta init_db() en la BD de cada empresa (tenant) y monta las rutas de
register(). Este archivo NO importa nada del nucleo: recibe un contexto
`ctx` (ver register) y usa el handler `h` que el nucleo pasa por ruta
(h.json, h.body, h.require_auth, h.db, h.setting, h.audit...).

La capa multi-tenant (empresas, usuarios, membresias, planes, sesiones)
es del nucleo ERP: este modulo solo trabaja sobre la BD del tenant en
sesion. Se portan todas las funciones de la app original 606-v2
(formularios, validaciones, escaneo QR local/remoto, consulta DGII por
URL, importacion TXT/CSV, exportacion TXT/CSV/XLSX, edicion masiva,
busqueda, colaboracion en vivo por enlace con SSE y guardarraíl 409)
adaptadas al modelo relacional. El OCR no se implementa (decision
cerrada: QR + consulta DGII cubren el escaneo).

Tablas propias (mismo DDL que ya existia en el ERP, sin cambios):
  f606_reports, f606_invoices
API propia:     /api/modules/impuestos/606/*
Pagina propia:  /modules/impuestos/  (app/, pestana interna 606)
"""
import hashlib
import hmac
import http.client
import json
import os
import queue
import re
import secrets
import threading
import time
import zipfile
import io
from datetime import date as _date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from urllib.parse import quote as _urlquote, urlparse, parse_qs

BASE = os.path.dirname(os.path.abspath(__file__))
DATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
PERIOD_RE = re.compile(r"^(\d{4})(\d{2})$")
CLIENT_ID_RE = re.compile(r"^[A-Za-z0-9_\-]{1,64}$")
UA = "Mozilla/5.0 (ERP Impuestos 606)"

# ---------------------------------------------------------------------------
# Catalogos DGII (los mismos de la app original)
# ---------------------------------------------------------------------------
FISCAL_TYPE_DEFAULT = "02-GASTOS POR TRABAJOS, SUMINISTROS Y SERVICIOS"
FISCAL_FORMULA_PAGO_DEFAULT = "01 - EFECTIVO"
FORMA_PAGO_OPCIONES = [
    "01 - EFECTIVO",
    "02 - CHEQUES/TRANSFERENCIAS/DEPÓSITO",
    "03 - TARJETA CRÉDITO/DÉBITO",
    "04 - COMPRA A CRÉDITO",
    "05 - PERMUTA",
    "06 - NOTAS DE CRÉDITO",
    "07 - MIXTO",
]
TIPO_BIENES_OPCIONES = [
    "01-GASTOS DE PERSONAL",
    "02-GASTOS POR TRABAJOS, SUMINISTROS Y SERVICIOS",
    "03-ARRENDAMIENTOS",
    "04-GASTOS DE ACTIVOS FIJOS",
    "05-GASTOS DE REPRESENTACIÓN",
    "06-OTRAS DEDUCCIONES ADMITIDAS",
    "07-GASTOS FINANCIEROS",
    "08-GASTOS EXTRAORDINARIOS",
    "09-COMPRAS Y GASTOS QUE FORMARÁN PARTE DEL COSTO DE VENTA",
    "10-ADQUISICIONES DE ACTIVOS",
    "11-GASTOS DE SEGUROS",
]
TIPO_ID_OPCIONES = ["1. RNC", "2. Cédula"]
TIPO_RETENCION_ISR_OPCIONES = [
    "01 - ALQUILERES",
    "02 - HONORARIOS POR SERVICIOS",
    "03 - OTRAS RENTAS",
    "04 - OTRAS RENTAS (Rentas Presuntas)",
    "05 - INTERESES PAGADOS A PERSONAS JURIDICAS RESIDENTES",
    "06 - INTERESES PAGADOS A PERSONAS FISICAS RESIDENTES",
    "07 - RETENCION POR PROVEEDORES DEL ESTADO",
    "08 - JUEGOS TELEFONICOS",
    "09 - RETENCIONES SUBSECTOR DE GANADERÍA DE CARNE BOVINA",
]
FORMA_PAGO_MAP = {
    "01 - EFECTIVO": "01 - EFECTIVO",
    "02 - CHEQUE": "02 - CHEQUES/TRANSFERENCIAS/DEPÓSITO",
    "03 - TARJETA CRÉDITO": "03 - TARJETA CRÉDITO/DÉBITO",
    "04 - TARJETA DÉBITO": "03 - TARJETA CRÉDITO/DÉBITO",
    "05 - TRANSFERENCIA BANCARIA": "02 - CHEQUES/TRANSFERENCIAS/DEPÓSITO",
    "06 - BILLETERA ELECTRÓNICA": "02 - CHEQUES/TRANSFERENCIAS/DEPÓSITO",
    "07 - GARANTÍA": "05 - PERMUTA",
    "08 - CRÉDITO": "04 - COMPRA A CRÉDITO",
    "09 - NOTA DE CRÉDITO": "06 - NOTAS DE CRÉDITO",
    "1. Efectivo": "01 - EFECTIVO",
    "2. Cheques/Transferencias/Depósito": "02 - CHEQUES/TRANSFERENCIAS/DEPÓSITO",
    "3. Tarjeta crédito/débito": "03 - TARJETA CRÉDITO/DÉBITO",
    "4. Compra a crédito": "04 - COMPRA A CRÉDITO",
    "5. Permuta": "05 - PERMUTA",
    "6. Notas de crédito": "06 - NOTAS DE CRÉDITO",
    "7. Mixto": "07 - MIXTO",
}
IMPORT_MAX_ROWS = 5000
EXPORT_HEADERS = ["Líneas", "RNC o Cédula", "Tipo Id", "Tipo Bienes y Servicios Comprados", "NCF",
                  "NCF ó Documento Modificado", "Fecha Comprobante", "", "Fecha Pago", "",
                  "Monto Facturado en Servicios", "Monto Facturado en Bienes", "Total Monto Facturado",
                  "ITBIS Facturado", "ITBIS Retenido", "ITBIS sujeto a Proporcionalidad (Art. 349)",
                  "ITBIS llevado al Costo", "ITBIS por Adelantar", "ITBIS percibido en compras",
                  "Tipo de Retención en ISR", "Monto Retención Renta", "ISR Percibido en compras",
                  "Impuesto Selectivo al Consumo", "Otros Impuesto/Tasas", "Monto Propina Legal",
                  "Forma de Pago"]

# Campos extra editables en masa (Datos 606): clave API -> columna
EXTRA_CENTS_FIELDS = {
    "itbis": "itbis_cents",
    "monto_servicios": "monto_servicios_cents",
    "monto_bienes": "monto_bienes_cents",
    "itbis_retenido": "itbis_retenido_cents",
    "itbis_proporcional": "itbis_proporcional_cents",
    "itbis_costo": "itbis_costo_cents",
    "itbis_percibido": "itbis_percibido_cents",
    "isc": "isc_cents",
    "otros_impuestos": "otros_impuestos_cents",
    "propina_legal": "propina_cents",
    "monto_retencion_renta": "monto_retencion_cents",
    "isr_percibido": "isr_percibido_cents",
}
EXTRA_TEXT_FIELDS = {
    "ncf_modificado": "ncf_modificado",
    "tipo_id": "tipo_id",
    "tipo_bien": "tipo_bien",
    "forma_pago": "forma_pago",
    "tipo_retencion_isr": "tipo_retencion_isr",
    "codigo_seguridad": "codigo_seguridad",
}
ALL_CENTS_COLUMNS = [
    "monto_total_cents", "itbis_cents", "subtotal_cents", "monto_servicios_cents",
    "monto_bienes_cents", "itbis_retenido_cents", "itbis_proporcional_cents",
    "itbis_costo_cents", "itbis_percibido_cents", "isc_cents", "otros_impuestos_cents",
    "propina_cents", "monto_retencion_cents", "isr_percibido_cents",
]
INSERT_COLUMNS = ["id", "report_id", "encf", "rnc_emisor", "rnc_comprador", "fecha",
                  "monto_total_cents", "itbis_cents", "subtotal_cents", "exento",
                  "monto_servicios_cents", "monto_bienes_cents", "fecha_firma",
                  "codigo_seguridad", "tipo_id", "tipo_bien", "forma_pago",
                  "ncf_modificado", "itbis_retenido_cents", "itbis_proporcional_cents",
                  "itbis_costo_cents", "itbis_percibido_cents", "isc_cents",
                  "otros_impuestos_cents", "propina_cents", "tipo_retencion_isr",
                  "monto_retencion_cents", "isr_percibido_cents", "created_at", "updated_at", "sort_order", "source_url"]

_CTXS = [None]  # ctx del nucleo (para tenant_id en sesiones SSE)


def _ensure_sort_order(conn):
    """Orden manual de filas (drag-to-reorder): agrega sort_order si falta y
    rellena en 0 conservando el orden de insercion (rowid) como inicial."""
    _icols = {r[1] for r in conn.execute("PRAGMA table_info(f606_invoices)")}
    if "sort_order" not in _icols:
        conn.execute("ALTER TABLE f606_invoices ADD COLUMN sort_order INTEGER NOT NULL DEFAULT 0")
    for _rep in conn.execute("SELECT DISTINCT report_id FROM f606_invoices WHERE sort_order=0").fetchall():
        _rids = [r[0] for r in conn.execute(
            "SELECT id FROM f606_invoices WHERE report_id=? ORDER BY sort_order ASC, rowid ASC", (_rep[0],))]
        for _i, _id in enumerate(_rids, 1):
            conn.execute("UPDATE f606_invoices SET sort_order=? WHERE id=?", (_i, _id))


def migrate_v2(conn):
    _ensure_sort_order(conn)


def _ensure_source_url(conn):
    """URL del timbre DGII de origen (escaneo), para «Ver URL» en el detalle."""
    _icols = {r[1] for r in conn.execute("PRAGMA table_info(f606_invoices)")}
    if "source_url" not in _icols:
        conn.execute("ALTER TABLE f606_invoices ADD COLUMN source_url TEXT NOT NULL DEFAULT ''")


def migrate_v3(conn):
    _ensure_source_url(conn)


def init_db(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS f606_reports (
        id TEXT PRIMARY KEY, period TEXT NOT NULL DEFAULT '', name TEXT NOT NULL DEFAULT '',
        created_by TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS f606_invoices (
        id TEXT PRIMARY KEY, report_id TEXT NOT NULL REFERENCES f606_reports(id) ON DELETE CASCADE,
        encf TEXT NOT NULL DEFAULT '', rnc_emisor TEXT NOT NULL DEFAULT '', rnc_comprador TEXT NOT NULL DEFAULT '',
        fecha TEXT NOT NULL DEFAULT '', monto_total_cents INTEGER NOT NULL DEFAULT 0,
        itbis_cents INTEGER NOT NULL DEFAULT 0, subtotal_cents INTEGER NOT NULL DEFAULT 0,
        exento INTEGER NOT NULL DEFAULT 0,
        monto_servicios_cents INTEGER, monto_bienes_cents INTEGER,
        fecha_firma TEXT NOT NULL DEFAULT '', codigo_seguridad TEXT NOT NULL DEFAULT '',
        tipo_id TEXT NOT NULL DEFAULT '', tipo_bien TEXT NOT NULL DEFAULT '',
        forma_pago TEXT NOT NULL DEFAULT '', ncf_modificado TEXT NOT NULL DEFAULT '',
        itbis_retenido_cents INTEGER, itbis_proporcional_cents INTEGER,
        itbis_costo_cents INTEGER, itbis_percibido_cents INTEGER,
        isc_cents INTEGER, otros_impuestos_cents INTEGER, propina_cents INTEGER,
        tipo_retencion_isr TEXT NOT NULL DEFAULT '',
        monto_retencion_cents INTEGER, isr_percibido_cents INTEGER,
        created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
        sort_order INTEGER NOT NULL DEFAULT 0,
        source_url TEXT NOT NULL DEFAULT '')""")
    _ensure_sort_order(conn)
    _ensure_source_url(conn)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_f606_report ON f606_invoices(report_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_f606_encf ON f606_invoices(encf)")
    conn.commit()


# ---------------------------------------------------------------------------
# Utilidades
# ---------------------------------------------------------------------------

def now_iso():
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime())


def new_id(prefix):
    return prefix + secrets.token_hex(8)


def clean_str(v, maxlen=200):
    return str(v if v is not None else "").strip()[:maxlen]


def digits(v):
    return re.sub(r"\D", "", str(v or ""))


def money_to_cents(v):
    """Pesos (numero o texto con , decimal) -> centavos half-up; None si vacio/invalido."""
    if v is None or v == "":
        return None
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        try:
            d = Decimal(str(v))
        except InvalidOperation:
            return None
    else:
        s = str(v).strip().replace(" ", "")
        if not s:
            return None
        s = s.replace("RD$", "").replace("$", "").replace("%", "")
        if "," in s and "." in s:
            s = s.replace(",", "")
        elif "," in s:
            s = s.replace(",", ".")
        try:
            d = Decimal(s)
        except InvalidOperation:
            return None
    return int((d * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def cents_value(data, pesos_key, cents_key, *aliases):
    """Lee un monto aceptando la clave en pesos (o alias camelCase) o la de centavos."""
    for k in (pesos_key,) + aliases:
        if k in data and data.get(k) is not None and data.get(k) != "":
            return money_to_cents(data.get(k))
    if cents_key in data and data.get(cents_key) is not None and data.get(cents_key) != "":
        try:
            return int(round(float(str(data.get(cents_key)).replace(",", ""))))
        except (TypeError, ValueError):
            return None
    return None


def has_key(data, *keys):
    return any((k in data and data.get(k) is not None) for k in keys)


def amt(cents):
    """Centavos -> pesos con 2 decimales (float JSON) o None."""
    if cents is None:
        return None
    return round(cents / 100, 2)


def fmt_money_cents(cents):
    if cents is None:
        return ""
    return format(Decimal(cents) / Decimal(100), ",.2f")


def parse_date_iso(v):
    """Acepta AAAA-MM-DD, DD/MM/AAAA, DD-MM-AAAA o AAAAMMDD -> ISO o ''."""
    s = clean_str(v, 40).split(" ")[0].split("T")[0]
    if not s:
        return ""
    m = DATE_RE.match(s)
    if m:
        cand = s
    elif re.match(r"^\d{8}$", s):
        cand = "%s-%s-%s" % (s[:4], s[4:6], s[6:8])
    else:
        parts = re.split(r"[/\-.]", s)
        if len(parts) != 3 or not all(p.strip().isdigit() for p in parts):
            return ""
        a, b, c = [p.strip() for p in parts]
        if len(a) == 4:  # AAAA/MM/DD
            cand = "%04d-%02d-%02d" % (int(a), int(b), int(c))
        elif len(c) == 4:  # DD/MM/AAAA
            cand = "%04d-%02d-%02d" % (int(c), int(b), int(a))
        elif len(c) == 2:  # DD/MM/AA (impNormFecha de la original: 20AA)
            cand = "%04d-%02d-%02d" % (2000 + int(c), int(b), int(a))
        else:
            return ""
    m = DATE_RE.match(cand)
    if not m:
        return ""
    try:
        d = _date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return ""
    if not (2000 <= d.year <= 2100):
        return ""
    return cand


def dmy(iso):
    m = DATE_RE.match(str(iso or ""))
    return "%s/%s/%s" % (m.group(3), m.group(2), m.group(1)) if m else str(iso or "")


def period_now():
    t = time.gmtime()
    return "%04d%02d" % (t.tm_year, t.tm_mon)


def valid_period(p):
    m = PERIOD_RE.match(str(p or ""))
    if not m:
        return False
    return 2000 <= int(m.group(1)) <= 2100 and 1 <= int(m.group(2)) <= 12


# ---------------------------------------------------------------------------
# Configuracion del modulo (settings del tenant)
# ---------------------------------------------------------------------------

def _fiscal_profile_rnc(conn):
    """RNC del perfil fiscal unico (Etapa 3). Devuelve None SOLO si la
    instalacion aun no tiene perfil (sin tabla o sin fila: fallback legado
    a f606_tax_id). Si el perfil existe, manda su valor tal cual — incluso
    vacio: nunca se recupera en silencio el f606_tax_id antiguo."""
    try:
        if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='company_fiscal_profile'").fetchone() is None:
            return None
        row = conn.execute("SELECT rnc FROM company_fiscal_profile WHERE id='default'").fetchone()
        return digits(row[0]) if row else None
    except Exception:
        return None


def get_cfg(h, conn):
    # Dual-read Etapa 3: manda el CompanyFiscalProfile; fallback legado
    # f606_tax_id durante la transicion (una version).
    _prof_rnc = _fiscal_profile_rnc(conn)
    tax_id = _prof_rnc if _prof_rnc is not None else digits(h.setting(conn, "f606_tax_id", ""))
    allow_past = h.setting(conn, "f606_allow_past", "1") not in ("0", "", "false", "False")
    prefixes_raw = clean_str(h.setting(conn, "f606_prefixes", ""), 200)
    prefixes = [p.strip().upper() for p in prefixes_raw.split(",") if p.strip()]
    try:
        pct = float(h.setting(conn, "f606_ret_pct", "30") or 30)
    except (TypeError, ValueError):
        pct = 30.0
    if pct < 0 or pct > 100:
        pct = 30.0
    return {"tax_id": tax_id, "allow_past_dates": bool(allow_past),
            "allowed_ncf_prefixes": prefixes_raw, "prefixes": prefixes,
            "retencion_pct": pct}


def cfg_public(cfg):
    return {"tax_id": cfg["tax_id"], "allow_past_dates": cfg["allow_past_dates"],
            "allowed_ncf_prefixes": cfg["allowed_ncf_prefixes"],
            "retencion_pct": cfg["retencion_pct"]}


def is_ncf_allowed(cfg, encf):
    if not cfg["prefixes"]:
        return True
    up = clean_str(encf, 40).upper()
    return any(up.startswith(p) for p in cfg["prefixes"])


def is_e41(encf):
    return bool(re.match(r"^E41", clean_str(encf, 20), re.I))


def is_e43(encf):
    return bool(re.match(r"^E43", clean_str(encf, 20), re.I))


def check_rnc_rule(cfg, encf, rnc_emisor):
    """Port de checkRncRule de la app original. Retorna (status, message):
    'ok' | 'ask-cedula' | 'blocked'."""
    rnc = digits(rnc_emisor)
    company = cfg["tax_id"]
    valid = len(rnc) in (9, 11)
    if is_e41(encf):
        if not valid or (company and rnc == company):
            return ("ask-cedula", "")
        return ("ok", "")
    if company and rnc == company and not is_e43(encf):
        return ("blocked", "El RNC emisor coincide con el de tu empresa (%s). No permitido." % company)
    return ("ok", "")


def normalize_tipo_bien(v):
    s = clean_str(v, 120)
    if not s:
        return FISCAL_TYPE_DEFAULT
    m = re.match(r"^(\d{1,2})", s)
    if m:
        code = m.group(1).zfill(2)
        for o in TIPO_BIENES_OPCIONES:
            if o[:2] == code:
                return o
    return s


def normalize_forma_pago(v):
    s = clean_str(v, 120)
    if not s:
        return FISCAL_FORMULA_PAGO_DEFAULT
    raw = FORMA_PAGO_MAP.get(s, s)
    m = re.match(r"^(\d+)", raw)
    if m:
        code = m.group(1).zfill(2)
        for o in FORMA_PAGO_OPCIONES:
            if o[:2] == code:
                return o
    return raw


def normalize_tipo_id(v, rnc_emisor=""):
    s = clean_str(v, 40)
    if s in ("1", "1. RNC"):
        return "1. RNC"
    if s in ("2", "2. Cédula", "2. Cedula"):
        return "2. Cédula"
    if s:
        return s
    return "2. Cédula" if len(digits(rnc_emisor)) == 11 else "1. RNC"


# ---------------------------------------------------------------------------
# Representacion API
# ---------------------------------------------------------------------------

def period_label(p):
    return "%s-%s" % (p[:4], p[4:6]) if valid_period(p) else (p or "")


def report_public(r):
    return {"id": r["id"], "period": r["period"], "name": r["name"],
            "created_by": r["created_by"], "created_at": r["created_at"],
            "updated_at": r["updated_at"],
            "count": r["cnt"] if "cnt" in r.keys() else None,
            "total": amt(r["tot"]) if "tot" in r.keys() and r["tot"] is not None else None,
            "itbis": amt(r["itb"]) if "itb" in r.keys() and r["itb"] is not None else None}


def record_public(r):
    return {
        "id": r["id"], "report_id": r["report_id"], "encf": r["encf"],
        "rnc_emisor": r["rnc_emisor"], "rnc_comprador": r["rnc_comprador"],
        "fecha": r["fecha"], "fecha_display": dmy(r["fecha"]),
        "monto_total": amt(r["monto_total_cents"]), "itbis": amt(r["itbis_cents"]),
        "subtotal": amt(r["subtotal_cents"]), "exento": bool(r["exento"]),
        "monto_servicios": amt(r["monto_servicios_cents"]),
        "monto_bienes": amt(r["monto_bienes_cents"]),
        "fecha_firma": r["fecha_firma"], "codigo_seguridad": r["codigo_seguridad"],
        "tipo_id": r["tipo_id"], "tipo_bien": r["tipo_bien"], "forma_pago": r["forma_pago"],
        "ncf_modificado": r["ncf_modificado"],
        "itbis_retenido": amt(r["itbis_retenido_cents"]),
        "itbis_proporcional": amt(r["itbis_proporcional_cents"]),
        "itbis_costo": amt(r["itbis_costo_cents"]),
        "itbis_percibido": amt(r["itbis_percibido_cents"]),
        "isc": amt(r["isc_cents"]), "otros_impuestos": amt(r["otros_impuestos_cents"]),
        "propina_legal": amt(r["propina_cents"]),
        "tipo_retencion_isr": r["tipo_retencion_isr"],
        "monto_retencion_renta": amt(r["monto_retencion_cents"]),
        "isr_percibido": amt(r["isr_percibido_cents"]),
        "created_at": r["created_at"], "updated_at": r["updated_at"],
        "sort_order": r["sort_order"] if "sort_order" in r.keys() else 0,
        "source_url": r["source_url"] if "source_url" in r.keys() else "",
    }


REPORT_SELECT = """
    SELECT r.*, COUNT(i.id) AS cnt, COALESCE(SUM(i.monto_total_cents),0) AS tot,
           COALESCE(SUM(i.itbis_cents),0) AS itb
    FROM f606_reports r LEFT JOIN f606_invoices i ON i.report_id=r.id
"""


def get_report_row(conn, rid):
    return conn.execute(REPORT_SELECT + " WHERE r.id=? GROUP BY r.id", (rid,)).fetchone()


def get_record_row(conn, rid):
    return conn.execute("SELECT * FROM f606_invoices WHERE id=?", (rid,)).fetchone()


# ---------------------------------------------------------------------------
# Normalizacion + validacion (port de validateManual/addRecord/extras)
# ---------------------------------------------------------------------------

def _pick(data, *keys, default=""):
    for k in keys:
        if k in data and data.get(k) is not None:
            return data.get(k)
    return default


def normalize_fields(data, base=None):
    """Fusiona `data` sobre `base` (fila actual o {}) y devuelve campos en
    centavos/texto listos para validar e insertar (sin validar aun)."""
    f = {}
    if base is not None:
        for c in ALL_CENTS_COLUMNS:
            f[c] = base[c]
        for c in ("encf", "rnc_emisor", "rnc_comprador", "fecha", "fecha_firma",
                  "codigo_seguridad", "tipo_id", "tipo_bien", "forma_pago",
                  "ncf_modificado", "tipo_retencion_isr", "source_url"):
            f[c] = base[c]
        f["exento"] = int(base["exento"] or 0)
    else:
        for c in ALL_CENTS_COLUMNS:
            f[c] = None
        for c in ("encf", "rnc_emisor", "rnc_comprador", "fecha", "fecha_firma",
                  "codigo_seguridad", "tipo_id", "tipo_bien", "forma_pago",
                  "ncf_modificado", "tipo_retencion_isr", "source_url"):
            f[c] = ""
        f["exento"] = 0
        if not data.get("rnc_comprador") and not data.get("rncComprador"):
            pass

    # Texto
    if has_key(data, "encf", "e_ncf", "ncf"):
        f["encf"] = clean_str(_pick(data, "encf", "e_ncf", "ncf"), 40)  # caso tal como se capturo (paridad con la original)
    if has_key(data, "rnc_emisor", "rncEmisor", "rnc"):
        f["rnc_emisor"] = digits(_pick(data, "rnc_emisor", "rncEmisor", "rnc"))
    if has_key(data, "rnc_comprador", "rncComprador"):
        f["rnc_comprador"] = digits(_pick(data, "rnc_comprador", "rncComprador"))
    if has_key(data, "fecha", "fechaEmision", "fecha_emision"):
        f["fecha"] = parse_date_iso(_pick(data, "fecha", "fechaEmision", "fecha_emision"))
    if has_key(data, "fecha_firma", "fechaFirma"):
        f["fecha_firma"] = parse_date_iso(_pick(data, "fecha_firma", "fechaFirma"))
    if has_key(data, "codigo_seguridad", "codigoSeguridad", "codigo"):
        f["codigo_seguridad"] = clean_str(_pick(data, "codigo_seguridad", "codigoSeguridad", "codigo"), 40)
    if has_key(data, "tipo_id", "tipoId"):
        f["tipo_id"] = clean_str(_pick(data, "tipo_id", "tipoId"), 40)
    if has_key(data, "tipo_bien", "tipoBienServicio", "tipo_bien_servicio"):
        f["tipo_bien"] = clean_str(_pick(data, "tipo_bien", "tipoBienServicio", "tipo_bien_servicio"), 120)
    if has_key(data, "forma_pago", "formaPago"):
        f["forma_pago"] = clean_str(_pick(data, "forma_pago", "formaPago"), 120)
    if has_key(data, "ncf_modificado", "ncfModificado"):
        f["ncf_modificado"] = clean_str(_pick(data, "ncf_modificado", "ncfModificado"), 40)
    if has_key(data, "tipo_retencion_isr", "tipoRetencionIsr"):
        f["tipo_retencion_isr"] = clean_str(_pick(data, "tipo_retencion_isr", "tipoRetencionIsr"), 120)
    if has_key(data, "source_url", "sourceUrl"):
        _su = clean_str(_pick(data, "source_url", "sourceUrl"), 600)
        f["source_url"] = _su if _su.startswith(("http://", "https://")) else ""

    # Montos (pesos o _cents)
    mapping = [
        ("monto_total_cents", "monto_total", "montoTotal", "monto"),
        ("itbis_cents", "itbis",),
        ("subtotal_cents", "subtotal",),
        ("monto_servicios_cents", "monto_servicios", "montoServicios"),
        ("monto_bienes_cents", "monto_bienes", "montoBienes"),
        ("itbis_retenido_cents", "itbis_retenido", "itbisRetenido"),
        ("itbis_proporcional_cents", "itbis_proporcional", "itbisProporcional"),
        ("itbis_costo_cents", "itbis_costo", "itbisCosto"),
        ("itbis_percibido_cents", "itbis_percibido", "itbisPercibido"),
        ("isc_cents", "isc",),
        ("otros_impuestos_cents", "otros_impuestos", "otrosImpuestos"),
        ("propina_cents", "propina_legal", "propinaLegal", "propina"),
        ("monto_retencion_cents", "monto_retencion_renta", "montoRetencionRenta", "monto_retencion"),
        ("isr_percibido_cents", "isr_percibido", "isrPercibido"),
    ]
    for col, pesos, *aliases in mapping:
        if has_key(data, pesos, col, *aliases):
            f[col] = cents_value(data, pesos, col, *aliases)

    # Exento
    if "exento" in data:
        v = data.get("exento")
        f["exento"] = 1 if v in (True, 1, "1", "true", "True", "Si", "Sí", "si") else 0
    # Retencion ITBIS calculada (checkbox aplicarRetencion de la original)
    if data.get("aplicar_retencion") or data.get("aplicarRetencion"):
        itb = f["itbis_cents"] or 0
        pct = Decimal(str(data.get("_retencion_pct", 30)))
        f["itbis_retenido_cents"] = int((Decimal(itb) * pct / Decimal(100)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))

    # Catalogos normalizados
    f["tipo_bien"] = normalize_tipo_bien(f["tipo_bien"]) if (base is None or has_key(data, "tipo_bien", "tipoBienServicio")) else f["tipo_bien"]
    f["forma_pago"] = normalize_forma_pago(f["forma_pago"]) if (base is None or has_key(data, "forma_pago", "formaPago")) else f["forma_pago"]
    f["tipo_id"] = normalize_tipo_id(f["tipo_id"], f["rnc_emisor"]) if (base is None or has_key(data, "tipo_id", "tipoId")) else f["tipo_id"]
    # Subtotal desactualizado: en una actualizacion que cambia monto/ITBIS/
    # exento/ISC/otros/propina SIN enviar subtotal explicito, se marca None
    # para que validate_fields lo re-derive (si no, el export DGII saldria
    # con la base vieja, porque el servidor siempre persiste subtotal_cents).
    # Con desglose Bienes/Servicios el subtotal queda anclado por el balance
    # srv+bien=subtotal y no se toca, igual que en la original.
    if base is not None and not has_key(data, "subtotal", "subtotal_cents"):
        if any(has_key(data, k) for k in ("monto_total", "montoTotal", "monto_total_cents",
                                          "itbis", "itbis_cents", "exento", "isc",
                                          "otros_impuestos", "propina_legal", "propina")):
            if f["monto_servicios_cents"] is None and f["monto_bienes_cents"] is None:
                f["subtotal_cents"] = None
    return f


def validate_fields(conn, cfg, f, report, exclude_id="", source="manual"):
    """Valida campos normalizados. Retorna (errors dict, code o '')."""
    errs = {}
    code = ""
    encf = f["encf"]
    if not encf:
        errs["encf"] = "e-NCF es obligatorio"
    elif source in ("manual", "quickedit", "csvimport") and len(encf) not in (11, 13):
        errs["encf"] = "Debe tener 11 o 13 caracteres"
    # Regla e-NCF electronico: si empieza con E debe tener 13 caracteres.
    # Aplica a toda captura nueva; un registro historico (source legacy) o un
    # e-NCF ya guardado que no cambia en una edicion queda exceptuado.
    if encf and encf[:1].upper() == "E" and len(encf) != 13 and source != "legacy":
        _unchanged = False
        if exclude_id:
            _ex = conn.execute("SELECT encf FROM f606_invoices WHERE id=?", (exclude_id,)).fetchone()
            _unchanged = bool(_ex and _ex["encf"].upper() == encf.upper())
        if not _unchanged:
            errs["encf"] = "El e-NCF electrónico (E...) debe tener 13 caracteres"
    if encf and not is_ncf_allowed(cfg, encf):
        errs["encf"] = "NCF no permitido (%s). Permitidos: %s" % (encf, cfg["allowed_ncf_prefixes"])
    if encf:
        dup = conn.execute("SELECT id, report_id FROM f606_invoices WHERE UPPER(encf)=UPPER(?) AND id<>?",
                           (encf, exclude_id or "")).fetchone()
        if dup:
            rep = conn.execute("SELECT period FROM f606_reports WHERE id=?", (dup["report_id"],)).fetchone()
            per = (" en el reporte %s" % period_label(rep["period"])) if rep and rep["period"] else ""
            errs["encf"] = "Ese comprobante (%s) ya está registrado%s." % (encf, per)

    rnc = f["rnc_emisor"]
    if source != "scan" and not rnc:
        errs["rnc_emisor"] = "RNC Emisor es obligatorio"
    elif rnc and not rnc.isdigit():
        errs["rnc_emisor"] = "Solo números"
    elif rnc and len(rnc) not in (9, 11):
        errs["rnc_emisor"] = "Debe tener 9 o 11 dígitos"

    if source not in ("scan", "legacy") and not f["fecha"]:
        errs["fecha"] = "Fecha Emisión es obligatoria"

    total = f["monto_total_cents"]
    if source not in ("scan", "legacy") and (total is None or total <= 0):
        errs["monto_total"] = "Debe ser mayor a 0"
    elif total is not None and total < 0:
        errs["monto_total"] = "Debe ser mayor a 0"

    # Periodo (addRecord central de la original; toggle no valida periodo
    # y la edicion rapida solo bloquea periodos futuros, como saveEdit)
    if report is not None and f["fecha"] and report["period"] and source != "toggle":
        ym = f["fecha"][:4] + f["fecha"][5:7]
        if ym > report["period"]:
            errs["fecha"] = ("La factura (%s) es de un periodo posterior (%s) al reporte (%s)."
                             % (encf or "s/N", period_label(ym), period_label(report["period"])))
        elif ym < report["period"] and source != "quickedit" and not cfg["allow_past_dates"]:
            errs["fecha"] = ("La factura (%s) es de un periodo anterior (%s) al reporte (%s) y la "
                             "configuración no permite fechas anteriores."
                             % (encf or "s/N", period_label(ym), period_label(report["period"])))

    # Subtotal derivado + balance
    if f["exento"]:
        f["itbis_cents"] = 0
    itbis = f["itbis_cents"] or 0
    if f["subtotal_cents"] is None and total is not None:
        # Fallback recSubtotal() de la original: montoTotal - itbis (exacto,
        # asi el export cuadra byte a byte). El subtotal explicito del payload
        # (form/respaldo/TXT) se respeta; normalize_fields lo marca None en
        # actualizaciones que cambian monto/ITBIS/impuestos sin enviarlo, para
        # que aqui se re-derive y no quede el viejo de la base.
        f["subtotal_cents"] = total - itbis
    sub = f["subtotal_cents"]
    if sub is not None and sub < 0:
        errs["subtotal"] = "Los impuestos superan el Monto Total (%s)." % fmt_money_cents(total or 0)
    srv, bien = f["monto_servicios_cents"], f["monto_bienes_cents"]
    if (srv is not None or bien is not None) and sub is not None:
        if abs((srv or 0) + (bien or 0) - sub) > 1:
            errs["monto_servicios"] = ("Bienes + Servicios = %s (debe ser el subtotal %s)."
                                       % (fmt_money_cents((srv or 0) + (bien or 0)), fmt_money_cents(sub)))

    # Retencion ISR: tipo exige monto (aa6e7f2)
    if clean_str(f["tipo_retencion_isr"], 120) and f["monto_retencion_cents"] is None:
        errs["monto_retencion_renta"] = "Monto Retención Renta es obligatorio cuando hay Tipo de Retención en ISR."

    # Regla RNC condicional del emisor: aplica en manual, escaneo (con prompt
    # de cedula si es E41, como processScannedRecord), importacion e IA.
    # No revalidan: "legacy" (datos historicos migrados tal cual),
    # "quickedit" (saveEdit original no la aplicaba) y "toggle".
    if source not in ("legacy", "quickedit", "toggle"):
        status, msg = check_rnc_rule(cfg, encf, rnc)
        if status == "ask-cedula":
            errs.setdefault("rnc_emisor", "E41 requiere la cédula o RNC del proveedor (no el de tu empresa).")
            code = "ask_cedula"
        elif status == "blocked":
            errs["rnc_emisor"] = msg
            code = "rnc_blocked"
    return errs, code


def insert_record(conn, report_id, f, user_id, client_id=""):
    ts = now_iso()
    rid = client_id if (client_id and CLIENT_ID_RE.match(str(client_id))) else new_id("f_")
    vals = [rid, report_id, f["encf"], f["rnc_emisor"], f["rnc_comprador"], f["fecha"],
            f["monto_total_cents"] or 0, f["itbis_cents"] or 0, f["subtotal_cents"] or 0,
            int(f["exento"] or 0), f["monto_servicios_cents"], f["monto_bienes_cents"],
            f["fecha_firma"], f["codigo_seguridad"], f["tipo_id"], f["tipo_bien"],
            f["forma_pago"], f["ncf_modificado"], f["itbis_retenido_cents"],
            f["itbis_proporcional_cents"], f["itbis_costo_cents"], f["itbis_percibido_cents"],
            f["isc_cents"], f["otros_impuestos_cents"], f["propina_cents"],
            f["tipo_retencion_isr"], f["monto_retencion_cents"], f["isr_percibido_cents"], ts, ts]
    nxt = conn.execute("SELECT COALESCE(MAX(sort_order), 0) + 1 FROM f606_invoices WHERE report_id=?",
                       (report_id,)).fetchone()[0]
    vals.append(nxt)
    vals.append(f.get("source_url") or "")
    conn.execute("INSERT INTO f606_invoices (%s) VALUES (%s)" %
                 (", ".join(INSERT_COLUMNS), ", ".join("?" * len(INSERT_COLUMNS))), vals)
    return rid


def update_record(conn, rec_id, f):
    sets = []
    vals = []
    for col in ("encf", "rnc_emisor", "rnc_comprador", "fecha", "exento", "fecha_firma",
                "codigo_seguridad", "tipo_id", "tipo_bien", "forma_pago", "ncf_modificado",
                "tipo_retencion_isr", "source_url"):
        sets.append("%s=?" % col)
        vals.append(f[col])
    for col in ALL_CENTS_COLUMNS:
        sets.append("%s=?" % col)
        vals.append(f[col])
    sets.append("updated_at=?")
    vals.append(now_iso())
    vals.append(rec_id)
    conn.execute("UPDATE f606_invoices SET %s WHERE id=?" % ", ".join(sets), vals)


def err_response(h, errs, code="", status=400):
    msg = ""
    for v in errs.values():
        msg = v
        break
    body = {"error": msg or "datos invalidos", "errors": errs}
    if code:
        body["code"] = code
    h.json(body, status)


# ---------------------------------------------------------------------------
# Sesiones en memoria: escaneo remoto (scan) y colaboracion (share)
# Solo viven en el proceso (ERP de un solo proceso), como en la original.
# ---------------------------------------------------------------------------
_LOCK = threading.Lock()
SCAN_SESSIONS = {}   # clave -> {id, tenant, report_id, created, exp, clients:[Queue]}
SHARE_SESSIONS = {}  # clave -> {code, tenant, report_id, host_id, host_name, guests:{gid:{...}}, clients:[Queue], created, exp}
SCAN_TTL = 15 * 60
SHARE_TTL = 30 * 60


def _tenant_key(ctx, conn):
    try:
        return ctx.tenant_id(conn) if ctx else ""
    except Exception:
        return ""


def _prune_sessions(now=None):
    now = now or time.time()
    for store in (SCAN_SESSIONS, SHARE_SESSIONS):
        for k in list(store.keys()):
            if store[k].get("exp", 0) < now:
                del store[k]


def _broadcast(store, key, obj):
    sess = store.get(key)
    if not sess:
        return
    for q in list(sess["clients"]):
        try:
            q.put_nowait(obj)
        except Exception:
            pass


def _sse_stream(h, sess, store, key, initial):
    """Sirve text/event-stream hasta que el cliente cierra. initial: lista de dicts."""
    q = queue.Queue()
    sess["clients"].append(q)
    try:
        h.send_response(200)
        h.send_header("Content-Type", "text/event-stream; charset=utf-8")
        h.send_header("Cache-Control", "no-cache")
        h.send_header("Connection", "keep-alive")
        for k, v in h._security_headers().items():
            h.send_header(k, v)
        h.end_headers()
        h.close_connection = True

        def send(obj):
            data = ("data: " + json.dumps(obj, ensure_ascii=False) + "\n\n").encode("utf-8")
            h.wfile.write(data)
            h.wfile.flush()

        for obj in initial:
            send(obj)
        while True:
            try:
                obj = q.get(timeout=20)
                send(obj)
            except queue.Empty:
                h.wfile.write(b": ping\n\n")
                h.wfile.flush()
    except (BrokenPipeError, ConnectionResetError, OSError):
        pass
    finally:
        try:
            sess["clients"].remove(q)
        except ValueError:
            pass


def broadcast_report_op(conn, report_id, op):
    """Difunde una operacion a las sesiones de colaboracion activas del reporte."""
    tenant = _tenant_key(_CTXS[0], conn)
    _prune_sessions()
    with _LOCK:
        sessions = [s for s in SHARE_SESSIONS.values()
                    if s["tenant"] == tenant and (not report_id or s["report_id"] == report_id)]
    for sess in sessions:
        # Los clientes SSE de colaboracion viven en _conns (guest_id, Queue),
        # no en "clients" (esa lista es de las sesiones de escaneo).
        _share_broadcast(sess, {"type": "op", "op": op})
    with _LOCK:
        skeys = [k for k, s in SCAN_SESSIONS.items()
                 if s["tenant"] == tenant and s["report_id"] == report_id]
    for k in skeys:
        if op.get("type") in ("record_added", "record_changed"):
            _broadcast(SCAN_SESSIONS, k, {"type": "scan", "op": op, "record": op.get("record")})


# ---------------------------------------------------------------------------
# Handlers: meta / settings
# ---------------------------------------------------------------------------

def get_meta(h, m, q):
    user = h.require_auth()
    if not user:
        return
    conn = h.db()
    cfg = get_cfg(h, conn)
    h.json({"settings": cfg_public(cfg),
            "tipo_bien_opciones": TIPO_BIENES_OPCIONES,
            "forma_pago_opciones": FORMA_PAGO_OPCIONES,
            "tipo_id_opciones": TIPO_ID_OPCIONES,
            "tipo_retencion_isr_opciones": TIPO_RETENCION_ISR_OPCIONES,
            "tipo_bien_default": FISCAL_TYPE_DEFAULT,
            "forma_pago_default": FISCAL_FORMULA_PAGO_DEFAULT,
            "rnc_emisores": [r[0] for r in conn.execute(
                "SELECT DISTINCT rnc_emisor FROM f606_invoices WHERE rnc_emisor<>'' ORDER BY rnc_emisor ASC")]})


def get_settings(h, m, q):
    user = h.require_auth()
    if not user:
        return
    conn = h.db()
    h.json(cfg_public(get_cfg(h, conn)))


def post_settings(h, m, q):
    # Configuracion fiscal: solo administradores de la empresa (rol del nucleo)
    user = h.require_admin()
    if not user:
        return
    data = h.body()
    if data is None:
        return h.json({"error": "datos invalidos"}, 400)
    conn = h.db()
    if "tax_id" in data or "taxId" in data:
        _new_rnc = digits(_pick(data, "tax_id", "taxId"))
        h.set_setting(conn, "f606_tax_id", _new_rnc)
        # Convergencia: el mismo valor queda en el perfil fiscal unico.
        try:
            if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='company_fiscal_profile'").fetchone() is not None:
                _fts = now_iso()
                conn.execute("INSERT INTO company_fiscal_profile (id,legal_name,trade_name,rnc,regime,taxpayer_type,email,phone,address,created_at,updated_at) "
                             "VALUES ('default',?,'',?,'','','','','',?,?) ON CONFLICT(id) DO UPDATE SET rnc=excluded.rnc, updated_at=excluded.updated_at",
                             (clean_str(h.setting(conn, "company", ""), 160), _new_rnc, _fts, _fts))
        except Exception:
            pass
    alt = _pick(data, "allow_past_dates", "allowPastDates", default=None)
    if alt is not None:
        h.set_setting(conn, "f606_allow_past", "0" if alt in (False, 0, "0", "false") else "1")
    if "allowed_ncf_prefixes" in data or "allowedNcfPrefixes" in data:
        h.set_setting(conn, "f606_prefixes", clean_str(_pick(data, "allowed_ncf_prefixes", "allowedNcfPrefixes"), 200))
    pct = _pick(data, "retencion_pct", "retencionPct", default=None)
    if pct is not None:
        try:
            pctv = float(pct)
        except (TypeError, ValueError):
            return h.json({"error": "retencion_pct invalido"}, 400)
        if pctv < 0 or pctv > 100:
            return h.json({"error": "retencion_pct debe estar entre 0 y 100"}, 400)
        h.set_setting(conn, "f606_ret_pct", str(pctv))
    conn.commit()
    h.audit("impuestos.settings", "settings", {"tax_id": digits(_pick(data, "tax_id", "taxId", default="")) or "(sin cambio)"})
    h.json(cfg_public(get_cfg(h, conn)))


# ---------------------------------------------------------------------------
# Handlers: reportes
# ---------------------------------------------------------------------------

def get_reports(h, m, q):
    user = h.require_auth()
    if not user:
        return
    conn = h.db()
    rows = conn.execute(REPORT_SELECT + " GROUP BY r.id ORDER BY r.period DESC, r.created_at DESC").fetchall()
    h.json({"reports": [report_public(r) for r in rows]})


def post_report(h, m, q):
    user = h.require_auth()
    if not user:
        return
    data = h.body()
    if data is None:
        return h.json({"error": "datos invalidos"}, 400)
    period = clean_str(_pick(data, "period"), 6).replace("-", "")
    if not valid_period(period):
        return h.json({"error": "periodo invalido (usa AAAAMM)", "errors": {"period": "Periodo invalido (AAAAMM)"}}, 400)
    if period > period_now():
        return h.json({"error": "El periodo no puede ser futuro", "errors": {"period": "El periodo no puede ser futuro"}}, 400)
    conn = h.db()
    cid = clean_str(_pick(data, "id"), 64)
    rid = cid if (cid and CLIENT_ID_RE.match(cid)) else new_id("r_")
    if conn.execute("SELECT 1 FROM f606_reports WHERE id=?", (rid,)).fetchone():
        return h.json({"error": "ya existe un reporte con ese id"}, 409)
    ts = now_iso()
    name = clean_str(_pick(data, "name", default=period), 80) or period
    conn.execute("INSERT INTO f606_reports (id,period,name,created_by,created_at,updated_at) VALUES (?,?,?,?,?,?)",
                 (rid, period, name, user["id"], ts, ts))
    conn.commit()
    row = get_report_row(conn, rid)
    h.audit("impuestos.report_create", row["id"], {"period": row["period"]})
    broadcast_report_op(conn, rid, {"type": "report_changed", "report_id": rid})
    h.json(report_public(row), 201)


def get_report(h, m, q):
    user = h.require_auth()
    if not user:
        return
    conn = h.db()
    row = get_report_row(conn, m.group(1))
    if not row:
        return h.json({"error": "reporte no encontrado"}, 404)
    if (q.get("meta") or [""])[0] in ("1", "true"):
        # Polling ligero: solo la firma de cambios (id/updated_at/sort_order),
        # sin descargar las 800+ facturas completas cada minuto.
        recs = conn.execute("SELECT id, updated_at, sort_order FROM f606_invoices WHERE report_id=? "
                            "ORDER BY sort_order ASC, rowid ASC", (row["id"],)).fetchall()
        out = report_public(row)
        out["records"] = [{"id": r["id"], "updated_at": r["updated_at"], "sort_order": r["sort_order"]} for r in recs]
        return h.json(out)
    recs = conn.execute("SELECT * FROM f606_invoices WHERE report_id=? ORDER BY sort_order ASC, rowid ASC", (row["id"],)).fetchall()
    out = report_public(row)
    out["records"] = [record_public(r) for r in recs]
    h.json(out)


def patch_report(h, m, q):
    user = h.require_admin()
    if not user:
        return
    data = h.body()
    if data is None:
        return h.json({"error": "datos invalidos"}, 400)
    conn = h.db()
    row = get_report_row(conn, m.group(1))
    if not row:
        return h.json({"error": "reporte no encontrado"}, 404)
    base_ts = _pick(data, "base_updated_at", "baseUpdatedAt", default=None)
    if base_ts and str(base_ts) != row["updated_at"]:
        return h.json({"error": "conflicto: el reporte cambió", "code": "conflict", "report": report_public(row)}, 409)
    period = row["period"]
    if "period" in data:
        p = clean_str(data.get("period"), 6).replace("-", "")
        if not valid_period(p):
            return h.json({"error": "periodo invalido (AAAAMM)", "errors": {"period": "Periodo invalido (AAAAMM)"}}, 400)
        if p > period_now():
            return h.json({"error": "El periodo no puede ser futuro", "errors": {"period": "El periodo no puede ser futuro"}}, 400)
        period = p
    name = clean_str(data.get("name"), 80) if "name" in data else row["name"]
    conn.execute("UPDATE f606_reports SET period=?, name=?, updated_at=? WHERE id=?",
                 (period, name or period, now_iso(), row["id"]))
    conn.commit()
    out = get_report_row(conn, row["id"])
    h.audit("impuestos.report_update", out["id"], {"period": out["period"]})
    broadcast_report_op(conn, row["id"], {"type": "report_changed", "report_id": row["id"], "report": report_public(out)})
    h.json(report_public(out))


def delete_report(h, m, q):
    user = h.require_admin()
    if not user:
        return
    conn = h.db()
    row = get_report_row(conn, m.group(1))
    if not row:
        return h.json({"error": "reporte no encontrado"}, 404)
    recs = conn.execute("SELECT * FROM f606_invoices WHERE report_id=? ORDER BY sort_order ASC, rowid ASC", (row["id"],)).fetchall()
    deleted = [record_public(r) for r in recs]
    conn.execute("DELETE FROM f606_invoices WHERE report_id=?", (row["id"],))
    conn.execute("DELETE FROM f606_reports WHERE id=?", (row["id"],))
    conn.commit()
    h.audit("impuestos.report_delete", row["id"], {"period": row["period"], "count": len(deleted)})
    broadcast_report_op(conn, row["id"], {"type": "report_deleted", "report_id": row["id"]})
    h.json({"ok": True, "deleted_report": report_public(row), "deleted_records": deleted})


# ---------------------------------------------------------------------------
# Handlers: registros
# ---------------------------------------------------------------------------

def get_records(h, m, q):
    user = h.require_auth()
    if not user:
        return
    conn = h.db()
    row = get_report_row(conn, m.group(1))
    if not row:
        return h.json({"error": "reporte no encontrado"}, 404)
    search = clean_str((q.get("q") or [""])[0], 80)
    sql = "SELECT * FROM f606_invoices WHERE report_id=?"
    params = [row["id"]]
    if search:
        like = "%" + search + "%"
        sql += " AND (encf LIKE ? OR rnc_emisor LIKE ? OR rnc_comprador LIKE ?)"
        params += [like, like, like]
    sql += " ORDER BY sort_order ASC, rowid ASC"
    recs = conn.execute(sql, params).fetchall()
    h.json({"records": [record_public(r) for r in recs]})


def post_records_reorder(h, m, q):
    """POST /606/reports/<id>/records/reorder {ids:[...]} — orden manual (drag).

    Exige el conjunto completo de ids del reporte en el nuevo orden; asigna
    sort_order 1..n en una transaccion. No toca updated_at por registro."""
    user = h.require_auth()
    if not user:
        return
    data = h.body()
    if data is None or not isinstance(data.get("ids"), list):
        return h.json({"error": "datos invalidos"}, 400)
    conn = h.db()
    row = get_report_row(conn, m.group(1))
    if not row:
        return h.json({"error": "reporte no encontrado"}, 404)
    ids = [clean_str(x, 64) for x in data["ids"]]
    if not ids or len(set(ids)) != len(ids):
        return h.json({"error": "orden invalido"}, 400)
    current = {r[0] for r in conn.execute(
        "SELECT id FROM f606_invoices WHERE report_id=?", (row["id"],)).fetchall()}
    if set(ids) != current:
        return h.json({"error": "el orden no coincide con las facturas del reporte"}, 400)
    try:
        for i, rid in enumerate(ids, 1):
            conn.execute("UPDATE f606_invoices SET sort_order=? WHERE id=? AND report_id=?",
                         (i, rid, row["id"]))
        conn.commit()
        h.audit("impuestos.records_reorder", m.group(1), {"count": len(data.get("ids") or [])})
    except Exception:
        conn.rollback()
        raise
    h.json({"ok": True})


def _create_record_validated(conn, cfg, user, report, data, source="manual"):
    """Valida e inserta. Retorna (record_public|None, errs, code)."""
    data = dict(data or {})
    if data.get("_retencion_pct") is None:
        data["_retencion_pct"] = cfg["retencion_pct"]
    if not data.get("rnc_comprador") and not data.get("rncComprador") and not data.get("rnc_comprador_cents"):
        if cfg["tax_id"]:
            data["rnc_comprador"] = cfg["tax_id"]
    f = normalize_fields(data)
    if source == "scan" and not f["fecha"] and report["period"]:
        f["fecha"] = "%s-%s-01" % (report["period"][:4], report["period"][4:6])
    errs, code = validate_fields(conn, cfg, f, report, source=source)
    if errs:
        return None, errs, code
    client_id = clean_str(_pick(data, "id", "client_id", default=""), 64)
    rid = insert_record(conn, report["id"], f, user["id"], client_id=client_id)
    conn.commit()
    return record_public(get_record_row(conn, rid)), {}, ""


def post_record(h, m, q):
    user = h.require_auth()
    if not user:
        return
    data = h.body()
    if data is None:
        return h.json({"error": "datos invalidos"}, 400)
    rid = clean_str(_pick(data, "report_id", "reportId", default=m.group(1) if m.groups() else ""), 64)
    # Ruta: POST /606/reports/<id>/records  (grupo 1) o /606/records con report_id en body
    conn = h.db()
    report = get_report_row(conn, rid)
    if not report:
        return h.json({"error": "reporte no encontrado"}, 404)
    if get_record_row(conn, clean_str(_pick(data, "id", default=""), 64) or "\0none") and clean_str(_pick(data, "id", default=""), 64):
        return h.json({"error": "ya existe un registro con ese id"}, 409)
    cfg = get_cfg(h, conn)
    source = clean_str(_pick(data, "_source", "source", default="manual"), 20) or "manual"
    rec, errs, code = _create_record_validated(conn, cfg, user, report, data, source=source)
    if errs:
        return err_response(h, errs, code)
    h.audit("impuestos.record_create", str(rec.get("id") or ""), {"encf": rec.get("encf") or "", "report_id": report["id"]})
    broadcast_report_op(conn, report["id"], {"type": "record_added", "report_id": report["id"], "record_id": rec["id"], "record": rec})
    h.json(rec, 201)


def patch_record(h, m, q):
    user = h.require_auth()
    if not user:
        return
    data = h.body()
    if data is None:
        return h.json({"error": "datos invalidos"}, 400)
    conn = h.db()
    row = get_record_row(conn, m.group(1))
    if not row:
        return h.json({"error": "registro no encontrado"}, 404)
    base_ts = _pick(data, "base_updated_at", "baseUpdatedAt", default=None)
    if base_ts and str(base_ts) != row["updated_at"]:
        return h.json({"error": "conflicto: el registro cambió en el servidor", "code": "conflict",
                       "record": record_public(row)}, 409)
    cfg = get_cfg(h, conn)
    data = dict(data)
    source = clean_str(data.pop("_source", ""), 20) or "manual"
    data["_retencion_pct"] = cfg["retencion_pct"]
    f = normalize_fields(data, base=row)
    report = get_report_row(conn, row["report_id"])
    errs, code = validate_fields(conn, cfg, f, report, exclude_id=row["id"], source=source)
    if errs:
        return err_response(h, errs, code)
    update_record(conn, row["id"], f)
    conn.commit()
    h.audit("impuestos.record_update", m.group(1))
    rec = record_public(get_record_row(conn, row["id"]))
    broadcast_report_op(conn, row["report_id"], {"type": "record_changed", "report_id": row["report_id"], "record_id": row["id"], "record": rec})
    h.json(rec)


def delete_record(h, m, q):
    user = h.require_admin()
    if not user:
        return
    conn = h.db()
    row = get_record_row(conn, m.group(1))
    if not row:
        return h.json({"error": "registro no encontrado"}, 404)
    deleted = record_public(row)
    conn.execute("DELETE FROM f606_invoices WHERE id=?", (row["id"],))
    conn.commit()
    h.audit("impuestos.record_delete", row["id"], {"encf": row["encf"]})
    broadcast_report_op(conn, row["report_id"], {"type": "record_deleted", "report_id": row["report_id"], "record_id": row["id"], "record": deleted})
    h.json({"ok": True, "deleted": deleted})


def post_records_bulk(h, m, q):
    """Edicion masiva de Datos 606 (extras) y borrado multiple.
    Body: {ids:[...], fields:{...}} aplica solo campos presentes;
          {ids:[...], delete:true} borra y devuelve los eliminados (undo)."""
    user = h.require_auth()
    if not user:
        return
    data = h.body()
    if data is None:
        return h.json({"error": "datos invalidos"}, 400)
    ids = data.get("ids") or []
    if not isinstance(ids, list) or not ids:
        return h.json({"error": "indica los ids"}, 400)
    ids = [clean_str(i, 64) for i in ids][:500]
    conn = h.db()
    cfg = get_cfg(h, conn)
    if data.get("delete"):
        # Borrado masivo: solo administradores (require_admin ya respondio 403 si aplica)
        if not h.require_admin():
            return
        deleted = []
        report_ids = set()
        for rid in ids:
            row = get_record_row(conn, rid)
            if row:
                deleted.append(record_public(row))
                report_ids.add(row["report_id"])
                conn.execute("DELETE FROM f606_invoices WHERE id=?", (rid,))
        conn.commit()
        h.audit("impuestos.records_bulk_delete", "", {"count": len(deleted)})
        for rp in report_ids:
            broadcast_report_op(conn, rp, {"type": "records_changed", "report_id": rp, "ids": [d["id"] for d in deleted]})
        return h.json({"ok": True, "deleted": deleted})
    if not h.require_admin():
        return
    fields = data.get("fields") or {}
    if not isinstance(fields, dict) or not fields:
        return h.json({"error": "indica al menos un campo a aplicar"}, 400)
    # Traduce claves camelCase de la original a las nuestras
    alias = {"itbisRetenido": "itbis_retenido", "itbisProporcional": "itbis_proporcional",
             "itbisCosto": "itbis_costo", "itbisPercibido": "itbis_percibido",
             "montoServicios": "monto_servicios", "montoBienes": "monto_bienes",
             "ncfModificado": "ncf_modificado", "tipoId": "tipo_id",
             "tipoBienServicio": "tipo_bien", "tipoRetencionIsr": "tipo_retencion_isr",
             "montoRetencionRenta": "monto_retencion_renta", "isrPercibido": "isr_percibido",
             "otrosImpuestos": "otros_impuestos", "propinaLegal": "propina_legal",
             "formaPago": "forma_pago", "codigoSeguridad": "codigo_seguridad",
             "rncEmisor": "rnc_emisor", "rnc_emissor": "rnc_emissor"}
    norm = {}
    for k, v in fields.items():
        norm[alias.get(k, k)] = v
    allowed = set(EXTRA_CENTS_FIELDS) | set(EXTRA_TEXT_FIELDS) | {"rnc_emisor", "encf", "fecha", "monto_total", "exento", "subtotal"}
    applied_fields = {k: v for k, v in norm.items() if k in allowed}
    if not applied_fields:
        return h.json({"error": "ningun campo valido para aplicar"}, 400)
    updated, errors = [], []
    touched_reports = set()
    for rid in ids:
        row = get_record_row(conn, rid)
        if not row:
            errors.append({"id": rid, "error": "no encontrado"})
            continue
        payload = dict(applied_fields)
        payload["_retencion_pct"] = cfg["retencion_pct"]
        f = normalize_fields(payload, base=row)
        # El subtotal solo cambia si el cliente lo envia explicitamente en
        # fields (como el syncSubtotal del formulario de extras); si no, se
        # conserva el guardado / el fallback total-itbis de la validacion.
        if "itbis" in applied_fields and applied_fields.get("itbis") not in (None, ""):
            f["exento"] = 1 if (f["itbis_cents"] or 0) == 0 else int(f["exento"] or 0)
        report = get_report_row(conn, row["report_id"])
        errs, code = validate_fields(conn, cfg, f, report, exclude_id=row["id"], source="manual")
        if errs:
            errors.append({"id": rid, "errors": errs, "code": code})
            continue
        update_record(conn, row["id"], f)
        touched_reports.add(row["report_id"])
        updated.append(rid)
    conn.commit()
    h.audit("impuestos.records_bulk_edit", "", {"count": len(updated), "errors": len(errors)})
    out = [record_public(get_record_row(conn, rid)) for rid in updated if get_record_row(conn, rid)]
    for rp in touched_reports:
        broadcast_report_op(conn, rp, {"type": "records_changed", "report_id": rp, "ids": updated})
    h.json({"ok": True, "updated": out, "errors": errors})


def get_search(h, m, q):
    user = h.require_auth()
    if not user:
        return
    term = clean_str((q.get("q") or [""])[0], 80)
    conn = h.db()
    if not term:
        return h.json({"records": [], "reports": []})
    like = "%" + term + "%"
    recs = conn.execute("""SELECT i.*, r.period AS rperiod, r.name AS rname FROM f606_invoices i
        JOIN f606_reports r ON r.id=i.report_id
        WHERE i.encf LIKE ? OR i.rnc_emisor LIKE ? OR i.rnc_comprador LIKE ?
        ORDER BY i.fecha DESC, i.created_at DESC LIMIT 30""", (like, like, like)).fetchall()
    items = []
    for r in recs:
        it = record_public(r)
        it["report_period"] = r["rperiod"]
        it["report_name"] = r["rname"]
        items.append(it)
    reps = conn.execute(REPORT_SELECT + " WHERE r.period LIKE ? OR r.name LIKE ? GROUP BY r.id ORDER BY r.period DESC LIMIT 10",
                        (like, like)).fetchall()
    h.json({"records": items, "reports": [report_public(r) for r in reps]})


# ---------------------------------------------------------------------------
# Exportacion (port exacto de export606 de la original)
# ---------------------------------------------------------------------------

def _export_rows(conn, records, report):
    rows = []
    period = report["period"] if report else ""
    for i, x in enumerate(records):
        total = x["monto_total_cents"] or 0
        base = x["subtotal_cents"] if x["subtotal_cents"] is not None else total - (x["itbis_cents"] or 0)
        itbis_fact = 0 if x["exento"] else (x["itbis_cents"] or 0)
        has_srv = x["monto_servicios_cents"] is not None
        has_bien = x["monto_bienes_cents"] is not None
        srv = x["monto_servicios_cents"] if has_srv else (0 if has_bien else base)
        bien = x["monto_bienes_cents"] if has_bien else None
        tid = (x["tipo_id"][:1] if x["tipo_id"] else ("2" if len(digits(x["rnc_emisor"])) == 11 else "1"))
        tb_val = normalize_tipo_bien(x["tipo_bien"])
        fp_val = normalize_forma_pago(x["forma_pago"])
        # Fecha -> AAAAMM + DD (fallback: periodo del reporte, dia 01)
        f = x["fecha"] or ""
        mm = DATE_RE.match(f)
        if mm:
            ym, day = mm.group(1) + mm.group(2), mm.group(3)
        elif valid_period(period):
            ym, day = period, "01"
        else:
            ym, day = "", ""
        rows.append([
            i + 1, x["rnc_emisor"] or "", tid, tb_val, x["encf"] or "", x["ncf_modificado"] or "",
            ym, day, ym, day,
            fmt_money_cents(srv), fmt_money_cents(bien) if bien is not None else "",
            fmt_money_cents(base), fmt_money_cents(itbis_fact),
            fmt_money_cents(x["itbis_retenido_cents"]) if x["itbis_retenido_cents"] is not None else "",
            fmt_money_cents(x["itbis_proporcional_cents"]) if x["itbis_proporcional_cents"] is not None else "",
            fmt_money_cents(x["itbis_costo_cents"]) if x["itbis_costo_cents"] is not None else "",
            fmt_money_cents(itbis_fact),
            fmt_money_cents(x["itbis_percibido_cents"]) if x["itbis_percibido_cents"] is not None else "",
            x["tipo_retencion_isr"] or "",
            fmt_money_cents(x["monto_retencion_cents"] if x["monto_retencion_cents"] is not None else 0),
            fmt_money_cents(x["isr_percibido_cents"]) if x["isr_percibido_cents"] is not None else "",
            fmt_money_cents(x["isc_cents"]) if x["isc_cents"] is not None else "",
            fmt_money_cents(x["otros_impuestos_cents"]) if x["otros_impuestos_cents"] is not None else "",
            fmt_money_cents(x["propina_cents"]) if x["propina_cents"] is not None else "",
            fp_val,
        ])
    return rows


def _csv_safe_cell(s):
    """Formula injection: Excel interpreta como formula una celda que (tras
    espacios/controles/tabs iniciales) empieza con = + - @. Se neutraliza con
    comilla simple. Los numeros legitimos (montos con decimales) no se tocan."""
    stripped = re.sub(r"^[\s\x00-\x1f\x7f]+", "", s)
    if stripped[:1] in ("=", "+", "-", "@") and not re.match(r"^-?[\d,]+\.\d{2}$", stripped):
        return "'" + stripped
    return s


def _export_csv_text(records, report, fmt="csv"):
    """Genera el contenido de exportacion. fmt='txt' es el formato oficial
    DGII y se conserva byte-identico; fmt='csv' protege contra formulas."""
    sanitize = (fmt == "csv")
    rows = _export_rows(None, records, report)
    text_cols = {"RNC o Cédula", "NCF"}
    lines = []
    for row in [EXPORT_HEADERS] + rows:
        cells = []
        for idx, c in enumerate(row):
            s = "" if c is None else str(c)
            if sanitize:
                s = _csv_safe_cell(s)
            if EXPORT_HEADERS[idx] in text_cols and re.match(r"^\d+$", s) and s:
                s = "\t" + s
            if re.search(r'[",\n]', s):
                s = '"' + s.replace('"', '""') + '"'
            cells.append(s)
        lines.append(",".join(cells))
    return "\r\n".join(lines)


def _xml_escape(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;"))


def _col_letter(n):
    out = ""
    n += 1
    while n:
        n, r = divmod(n - 1, 26)
        out = chr(65 + r) + out
    return out


def _xlsx_bytes(records, report):
    """Writer XLSX minimo (stdlib): celdas texto con formato @ en RNC/NCF
    para preservar ceros a la izquierda, igual que la original con SheetJS."""
    rows = _export_rows(None, records, report)
    text_cols = {"RNC o Cédula", "NCF", "NCF ó Documento Modificado"}
    sheet_rows = []
    for ri, row in enumerate([EXPORT_HEADERS] + rows):
        cells = []
        for ci, val in enumerate(row):
            ref = "%s%d" % (_col_letter(ci), ri + 1)
            header = EXPORT_HEADERS[ci]
            if isinstance(val, int) and ri > 0:
                cells.append('<c r="%s"><v>%d</v></c>' % (ref, val))
            else:
                style = ' s="1"' if header in text_cols else ""
                cells.append('<c r="%s" t="inlineStr"%s><is><t xml:space="preserve">%s</t></is></c>'
                             % (ref, style, _xml_escape("" if val is None else val)))
        sheet_rows.append('<row r="%d">%s</row>' % (ri + 1, "".join(cells)))
    sheet = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
             '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
             '<sheetData>' + "".join(sheet_rows) + '</sheetData></worksheet>')
    styles = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
              '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
              '<numFmts count="1"><numFmt numFmtId="164" formatCode="@"/></numFmts>'
              '<fonts count="1"><font><sz val="11"/><name val="Calibri"/></font></fonts>'
              '<fills count="2"><fill><patternFill patternType="none"/></fill>'
              '<fill><patternFill patternType="gray125"/></fill></fills>'
              '<borders count="1"><border/></borders>'
              '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
              '<cellXfs count="2">'
              '<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
              '<xf numFmtId="164" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>'
              '</cellXfs></styleSheet>')
    workbook = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
                'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
                '<sheets><sheet name="606" sheetId="1" r:id="rId1"/></sheets></workbook>')
    content_types = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                     '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                     '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                     '<Default Extension="xml" ContentType="application/xml"/>'
                     '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
                     '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
                     '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
                     '</Types>')
    rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
            '</Relationships>')
    wb_rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
               '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
               '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
               '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
               '</Relationships>')
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", content_types)
        z.writestr("_rels/.rels", rels)
        z.writestr("xl/workbook.xml", workbook)
        z.writestr("xl/_rels/workbook.xml.rels", wb_rels)
        z.writestr("xl/worksheets/sheet1.xml", sheet)
        z.writestr("xl/styles.xml", styles)
    return buf.getvalue()


def _export_filename(report, fmt):
    base = (report["period"] or re.sub(r"[^a-z0-9]", "_", (report["name"] or "").lower())) if report else "606"
    today = time.strftime("%Y-%m-%d", time.gmtime())
    return "%s_606_%s.%s" % (base, today, fmt)


def do_export(h, conn, report, records, fmt):
    if fmt == "xlsx":
        body = _xlsx_bytes(records, report)
        ctype = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    elif fmt == "txt":
        body = _export_csv_text(records, report, "txt").encode("utf-8")
        ctype = "text/plain; charset=utf-8"
    else:
        body = _export_csv_text(records, report, "csv").encode("utf-8")
        ctype = "text/csv; charset=utf-8"
    h.audit("impuestos.export606", report["id"] if report else "", {"fmt": fmt, "count": len(records)})
    h.send_bytes(body, ctype, _export_filename(report, fmt))


def get_export(h, m, q):
    user = h.require_admin()
    if not user:
        return
    fmt = clean_str((q.get("fmt") or ["csv"])[0], 10).lower()
    if fmt not in ("txt", "csv", "xlsx"):
        fmt = "csv"
    report_id = m.group(1)
    ids_q = (q.get("ids") or [""])[0]
    conn = h.db()
    report = get_report_row(conn, report_id)
    if not report:
        return h.json({"error": "reporte no encontrado"}, 404)
    if ids_q:
        ids = [clean_str(x, 64) for x in ids_q.split(",") if x.strip()]
        records = []
        for rid in ids:
            r = get_record_row(conn, rid)
            if r and r["report_id"] == report_id:
                records.append(r)
    else:
        records = conn.execute("SELECT * FROM f606_invoices WHERE report_id=? ORDER BY sort_order ASC, rowid ASC", (report_id,)).fetchall()
    if not records:
        return h.json({"error": "No hay registros para exportar."}, 400)
    do_export(h, conn, report, records, fmt)


# ---------------------------------------------------------------------------
# Importacion TXT oficial y CSV (filas ya mapeadas por el cliente)
# ---------------------------------------------------------------------------

def _parse_txt_date(s):
    s = clean_str(s, 20)
    if re.match(r"^\d{8}$", s):
        return "%s/%s/%s" % (s[6:8], s[4:6], s[:4])
    return s


def _num_opt(s):
    s = clean_str(s, 40)
    if not s:
        return None
    try:
        return float(s.replace(",", "."))
    except ValueError:
        return None


def _parse_txt(text):
    """Replica el parser de handleImport606File: devuelve
    (import_rnc, period, detail_start_idx, lines)."""
    lines = [l.strip() for l in str(text or "").replace("\ufeff", "").splitlines()]
    lines = [l for l in lines if l]
    if not lines:
        return None
    header = lines[0].split("|")
    if header and header[0].strip() == "606" and len(header) >= 3:
        return {"import_rnc": digits(header[1]), "period": clean_str(header[2], 10),
                "detail_start": 1, "lines": lines, "has_header": True}
    return {"import_rnc": "", "period": "", "detail_start": 0, "lines": lines, "has_header": False}


def post_import_txt(h, m, q):
    user = h.require_admin()
    if not user:
        return
    data = h.body(4 * 1024 * 1024)
    if data is None:
        return h.json({"error": "datos invalidos"}, 400)
    text = data.get("text") or ""
    if "\ufffd" in text:
        return h.json({"error": "El archivo no parece texto UTF-8 valido. Guárdalo como UTF-8 e inténtalo de nuevo."}, 400)
    parsed = _parse_txt(text)
    if not parsed:
        return h.json({"error": "Archivo vacío."}, 400)
    conn = h.db()
    cfg = get_cfg(h, conn)
    import_rnc = parsed["import_rnc"] or cfg["tax_id"]
    period = parsed["period"]
    if period and not valid_period(period):
        return h.json({"error": "Periodo en cabecera inválido: %s" % period}, 400)
    if period and period > period_now():
        return h.json({"error": "El periodo no puede ser futuro"}, 400)
    detail_count = len(parsed["lines"]) - parsed["detail_start"]
    if detail_count > IMPORT_MAX_ROWS:
        return h.json({"error": "El archivo supera el límite de %d filas (%d líneas de detalle). Divide el archivo e impórtalo por partes." % (IMPORT_MAX_ROWS, detail_count), "status": "rejected"}, 400)
    existing = None
    if period:
        existing = conn.execute("SELECT * FROM f606_reports WHERE period=? ORDER BY created_at ASC LIMIT 1", (period,)).fetchone()
    rnc_mismatch = bool(import_rnc and cfg["tax_id"] and digits(import_rnc) != cfg["tax_id"])
    preview = bool(data.get("preview"))
    if preview:
        return h.json({"stage": "preview", "import_rnc": import_rnc, "period": period,
                       "rnc_mismatch": rnc_mismatch, "company_rnc": cfg["tax_id"],
                       "existing_report_id": existing["id"] if existing else "",
                       "existing_count": (conn.execute("SELECT COUNT(*) c FROM f606_invoices WHERE report_id=?", (existing["id"],)).fetchone()["c"] if existing else 0),
                       "lines": len(parsed["lines"]) - parsed["detail_start"]})
    if rnc_mismatch and not data.get("force_rnc"):
        return h.json({"error": "El TXT es del RNC %s y tu empresa registrada es %s." % (import_rnc, cfg["tax_id"]),
                       "code": "rnc_mismatch", "import_rnc": import_rnc, "company_rnc": cfg["tax_id"]}, 409)
    # Destino: reporte del periodo (o el indicado, o crear)
    target = None
    if existing:
        target = existing
    elif period:
        ts = now_iso()
        rid = new_id("r_")
        conn.execute("INSERT INTO f606_reports (id,period,name,created_by,created_at,updated_at) VALUES (?,?,?,?,?,?)",
                     (rid, period, period, user["id"], ts, ts))
        target = get_report_row(conn, rid)
    else:
        rid = clean_str(_pick(data, "report_id", default=""), 64)
        target = get_report_row(conn, rid) if rid else None
        if not target:
            return h.json({"error": "Selecciona un reporte primero."}, 400)
    if import_rnc and not cfg["tax_id"] and parsed["import_rnc"]:
        h.set_setting(conn, "f606_tax_id", digits(parsed["import_rnc"]))
        cfg = get_cfg(h, conn)

    tipo_bien_map = {o[:2]: o for o in TIPO_BIENES_OPCIONES}
    forma_map = {"01": "01 - EFECTIVO", "1": "01 - EFECTIVO",
                 "02": "02 - CHEQUES/TRANSFERENCIAS/DEPÓSITO", "2": "02 - CHEQUES/TRANSFERENCIAS/DEPÓSITO",
                 "03": "03 - TARJETA CRÉDITO/DÉBITO", "3": "03 - TARJETA CRÉDITO/DÉBITO",
                 "04": "04 - COMPRA A CRÉDITO", "4": "04 - COMPRA A CRÉDITO",
                 "05": "05 - PERMUTA", "5": "05 - PERMUTA",
                 "06": "06 - NOTAS DE CRÉDITO", "6": "06 - NOTAS DE CRÉDITO",
                 "07": "07 - MIXTO", "7": "07 - MIXTO"}
    imported = skipped = errors = 0
    err_list = []
    lines = parsed["lines"]
    for li in range(parsed["detail_start"], len(lines)):
        f = lines[li].split("|")
        while len(f) < 23:
            f.append("")
        rnc = clean_str(f[0], 30)
        tipo_id_code = clean_str(f[1], 10)
        tipo_bien_code = clean_str(f[2], 10)
        ncf = clean_str(f[3], 40)
        ncf_mod = clean_str(f[4], 40)
        fecha_comp_raw = clean_str(f[5], 20)
        if not rnc or not ncf:
            errors += 1
            if len(err_list) < 5:
                err_list.append("L%d: RNC o NCF vacío" % (li + 1))
            continue
        if conn.execute("SELECT 1 FROM f606_invoices WHERE UPPER(encf)=UPPER(?)", (ncf,)).fetchone():
            skipped += 1
            continue
        if not is_ncf_allowed(cfg, ncf):
            errors += 1
            if len(err_list) < 5:
                err_list.append("L%d: NCF %s no permitido" % (li + 1, ncf))
            continue
        rnc_digits = digits(rnc)
        status, msg = check_rnc_rule(cfg, ncf, rnc_digits)
        if status == "blocked":
            errors += 1
            if len(err_list) < 5:
                err_list.append("L%d: %s" % (li + 1, msg))
            continue
        if status == "ask-cedula":
            errors += 1
            if len(err_list) < 5:
                err_list.append("L%d: E41 requiere cédula/RNC del proveedor" % (li + 1))
            continue
        fecha_emision = parse_date_iso(_parse_txt_date(fecha_comp_raw))
        if target["period"] and fecha_emision:
            ym = fecha_emision[:4] + fecha_emision[5:7]
            if ym > target["period"]:
                errors += 1
                if len(err_list) < 5:
                    err_list.append("L%d: periodo posterior" % (li + 1))
                continue
            if not cfg["allow_past_dates"] and ym < target["period"]:
                errors += 1
                if len(err_list) < 5:
                    err_list.append("L%d: periodo anterior no permitido" % (li + 1))
                continue
        monto_serv = _num_opt(f[7])
        monto_bien = _num_opt(f[8])
        total_base = _num_opt(f[9])
        base = total_base if total_base is not None else ((monto_serv or 0) + (monto_bien or 0))
        itbis_fact = _num_opt(f[10])
        itbis = itbis_fact if itbis_fact is not None else 0
        isc_v, otros_v, prop_v = _num_opt(f[19]) or 0, _num_opt(f[20]) or 0, _num_opt(f[21]) or 0
        monto_total = base + itbis + isc_v + otros_v + prop_v
        forma_raw = clean_str(f[22], 40)
        forma_val = forma_map.get(forma_raw) or normalize_forma_pago(forma_raw)
        rec_data = {
            "encf": ncf, "rnc_emisor": rnc_digits, "rnc_comprador": import_rnc or cfg["tax_id"],
            "fecha": fecha_emision, "monto_total": monto_total, "itbis": itbis,
            "subtotal": base, "exento": itbis == 0,
            "tipo_id": "2. Cédula" if tipo_id_code == "2" else "1. RNC",
            "tipo_bien": tipo_bien_map.get(tipo_bien_code.zfill(2), FISCAL_TYPE_DEFAULT),
            "ncf_modificado": ncf_mod or None,
            "monto_servicios": monto_serv, "monto_bienes": monto_bien,
            "itbis_retenido": _num_opt(f[11]), "itbis_proporcional": _num_opt(f[12]),
            "itbis_costo": _num_opt(f[13]), "itbis_percibido": _num_opt(f[15]),
            "tipo_retencion_isr": clean_str(f[16], 120) or None,
            "monto_retencion_renta": _num_opt(f[17]), "isr_percibido": _num_opt(f[18]),
            "isc": _num_opt(f[19]), "otros_impuestos": _num_opt(f[20]),
            "propina_legal": _num_opt(f[21]), "forma_pago": forma_val,
            "_retencion_pct": cfg["retencion_pct"],
        }
        rec, errs, _code = _create_record_validated(conn, cfg, user, target, rec_data, source="import")
        if errs:
            errors += 1
            if len(err_list) < 5:
                first = next(iter(errs.values()))
                err_list.append("L%d: %s" % (li + 1, first))
            continue
        imported += 1
    conn.commit()
    h.audit("impuestos.import_txt", target["id"], {"period": target["period"], "imported": imported, "skipped": skipped, "errors": errors})
    broadcast_report_op(conn, target["id"], {"type": "records_changed", "report_id": target["id"]})
    imp_status = "rejected" if (imported == 0 and errors > 0) else ("partial" if (imported > 0 and (errors > 0 or skipped > 0)) else "complete")
    h.json({"ok": True, "status": imp_status, "report_id": target["id"], "period": target["period"],
            "imported": imported, "skipped": skipped, "errors": errors, "err_list": err_list,
            "import_rnc": import_rnc})


def post_import_csv(h, m, q):
    """Filas ya mapeadas por el cliente (mapped rows con claves amigables)."""
    user = h.require_admin()
    if not user:
        return
    data = h.body(4 * 1024 * 1024)
    if data is None:
        return h.json({"error": "datos invalidos"}, 400)
    rows = data.get("rows")
    if not isinstance(rows, list):
        return h.json({"error": "indica las filas a importar"}, 400)
    if len(rows) > IMPORT_MAX_ROWS:
        return h.json({"error": "El archivo supera el límite de %d filas (%d filas). Divide el archivo e impórtalo por partes." % (IMPORT_MAX_ROWS, len(rows)), "status": "rejected"}, 400)
    conn = h.db()
    cfg = get_cfg(h, conn)
    rid = clean_str(_pick(data, "report_id", "reportId", default=""), 64)
    report = get_report_row(conn, rid) if rid else None
    if not report:
        return h.json({"error": "reporte no encontrado"}, 404)
    imported = skipped = errors = 0
    err_list = []
    for idx, row in enumerate(rows):
        if not isinstance(row, dict):
            errors += 1
            continue
        encf = clean_str(_pick(row, "encf", "e_ncf", "ncf", default=""), 40)
        if encf and conn.execute("SELECT 1 FROM f606_invoices WHERE UPPER(encf)=UPPER(?)", (encf,)).fetchone():
            skipped += 1
            continue
        payload = dict(row)
        payload["_retencion_pct"] = cfg["retencion_pct"]
        if money_to_cents(_pick(payload, "itbis_retenido", "itbisRetenido", default="")) == 0:
            payload["itbis_retenido"] = ""
        rec, errs, _code = _create_record_validated(conn, cfg, user, report, payload, source="csvimport")
        if errs:
            errors += 1
            if len(err_list) < 10:
                first = next(iter(errs.values()))
                err_list.append("Fila %d: %s" % (idx + 1, first))
            continue
        imported += 1
    conn.commit()
    if imported:
        h.audit("impuestos.import_csv", report["id"], {"imported": imported, "skipped": skipped, "errors": errors})
        broadcast_report_op(conn, report["id"], {"type": "records_changed", "report_id": report["id"]})
    imp_status = "rejected" if (imported == 0 and errors > 0) else ("partial" if (imported > 0 and (errors > 0 or skipped > 0)) else "complete")
    h.json({"ok": True, "status": imp_status, "report_id": report["id"], "imported": imported, "skipped": skipped,
            "errors": errors, "err_list": err_list})


# ---------------------------------------------------------------------------
# DGII: parseo de URL/QR + proxy con allowlist (port de dgii_fetch)
# ---------------------------------------------------------------------------

def parse_factura_url(text):
    """Port de parseFacturaUrl: extrae campos de la URL del timbre e-CF
    (o texto tipo dict) escaneada/pegada."""
    raw = clean_str(text, 4000)
    if not raw:
        return None
    try:
        parsed = urlparse(raw)
        params = parse_qs(parsed.query)
        flat = {k.lower(): (v[0] if isinstance(v, list) else v) for k, v in params.items()}
    except Exception:
        flat = {}
        cleaned = re.sub(r"[{\"\']", "", raw)
        for part in re.split(r"[,;\s]+", cleaned):
            if ":" in part:
                k, v = part.split(":", 1)
                flat[k.strip().lower()] = v.strip()
            elif "=" in part:
                k, v = part.split("=", 1)
                flat[k.strip().lower()] = v.strip()

    def ci(*names):
        for n in names:
            if flat.get(n):
                return flat.get(n)
        return ""

    encf = clean_str(ci("encf", "e_ncf", "ncf"), 40)
    monto_s = ci("montototal", "monto", "total", "totalpagado")
    monto_cents = money_to_cents(monto_s.replace(",", ".")) if monto_s else 0
    if not encf and not monto_cents:
        return None
    itbis_cents = 0
    if monto_cents:
        itbis_cents = int((Decimal(monto_cents) * Decimal(18) / Decimal(118)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    return {
        "encf": encf,
        "rnc_emisor": digits(ci("rncemisor", "rnc", "rnc_emissor", "rnemisor")),
        "rnc_comprador": digits(ci("rnccomprador", "rnc_comprador")),
        "fecha": parse_date_iso(ci("fechaemision", "fecha_emision", "fecha")),
        "monto_total_cents": monto_cents or 0,
        "itbis_cents": itbis_cents,
        "exento": 0,
        "fecha_firma": parse_date_iso(ci("fechafirma", "fecha_firma")),
        "codigo_seguridad": clean_str(ci("codigoseguridad", "codigo_seguridad", "codigo"), 40),
        "source_url": raw.replace("/eCF/", "/ecf/"),
    }


def dgii_fetch(target, timeout=10, max_bytes=2 * 1024 * 1024, total_timeout=15):
    """GET al host de la DGII sin seguir redirects (igual que la original).

    Endurecido: puerto HTTPS fijo en 443, deadline TOTAL (conexion + peticion
    + cabeceras + cuerpo) ajustando el timeout del socket al tiempo restante
    antes de cada operacion bloqueante, rechazo por Content-Length declarado
    y tope de tamano durante la lectura. TLS con verificacion por defecto."""
    parsed = urlparse(target)
    if parsed.scheme == "https" and parsed.port not in (None, 443):
        raise ValueError("puerto HTTPS no permitido")
    deadline = time.monotonic() + total_timeout

    def _remaining():
        left = deadline - time.monotonic()
        if left <= 0:
            raise TimeoutError("tiempo total de consulta a la DGII excedido")
        return min(timeout, left)

    if parsed.scheme == "https":
        conn = http.client.HTTPSConnection(parsed.hostname, parsed.port or 443, timeout=_remaining())
    else:
        conn = http.client.HTTPConnection(parsed.hostname, parsed.port or 80, timeout=_remaining())
    path = parsed.path or "/"
    if parsed.query:
        path += "?" + parsed.query
    try:
        conn.request("GET", path, headers={
            "User-Agent": UA,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "es-DO,es;q=0.9,en;q=0.8",
            "Referer": "https://ecf.dgii.gov.do/",
            "Cookie": "",
        })
        if conn.sock is not None:
            conn.sock.settimeout(_remaining())
        res = conn.getresponse()
        clen_raw = res.getheader("Content-Length")
        if clen_raw:
            try:
                clen = int(clen_raw)
            except (TypeError, ValueError):
                clen = None  # cabecera invalida: se ignora y manda el tope en lectura
            if clen is not None and clen > max_bytes:
                raise ValueError("respuesta de la DGII demasiado grande")
        chunks = []
        total = 0
        while True:
            if conn.sock is not None:
                conn.sock.settimeout(_remaining())
            else:
                _remaining()
            # read1: devuelve al primer bloque disponible (sin esperar llenar
            # 64K), para que el deadline total se re-evalue entre bytes.
            chunk = res.read1(65536) if hasattr(res, "read1") else res.read(65536)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise ValueError("respuesta de la DGII demasiado grande")
            chunks.append(chunk)
        return res.status, b"".join(chunks)
    finally:
        conn.close()


def post_dgii_lookup(h, m, q):
    user = h.require_auth()
    if not user:
        return
    data = h.body()
    if data is None:
        return h.json({"error": "datos invalidos"}, 400)
    url = clean_str(_pick(data, "url", default=""), 2000)
    fields = None
    fetched = False
    fetch_status = None
    if url:
        # Parseo local de la URL (instantaneo, como en la original)
        fields = parse_factura_url(url)
        # Proxy con allowlist estricta si se pide consultar el portal
        if data.get("fetch"):
            parsed = urlparse(url)
            host = (parsed.hostname or "").lower()
            if parsed.scheme != "https" or host != "ecf.dgii.gov.do" or not (parsed.path or "").lower().startswith("/ecf/"):
                return h.json({"error": "URL no permitida: solo ecf.dgii.gov.do/ecf/"}, 400)
            try:
                status, body = dgii_fetch(url)
                fetch_status = status
                fetched = True
                if status == 200 and body:
                    html = body.decode("utf-8", "ignore")
                    # Extraccion best-effort de campos visibles del timbre
                    found = {}
                    for key, pat in (("encf", r"E\d{2}\d{9,11}|[BE]\d{10,12}"),
                                     ("rnc_emisor", r"\b\d{9,11}\b")):
                        mm = re.search(pat, html)
                        if mm and not found.get(key):
                            found[key] = mm.group(0)
                    if fields is None and found:
                        fields = {"encf": found.get("encf", ""), "rnc_emisor": found.get("rnc_emisor", ""),
                                  "rnc_comprador": "", "fecha": "", "monto_total_cents": 0,
                                  "itbis_cents": 0, "exento": 0, "fecha_firma": "",
                                  "codigo_seguridad": "", "source_url": url}
            except Exception as e:
                return h.json({"error": "No se pudo consultar la DGII: %s" % e, "fields": fields, "fetched": False}, 502)
    else:
        encf = clean_str(_pick(data, "encf", default=""), 40)
        if not encf:
            return h.json({"error": "indica la URL o el e-NCF"}, 400)
        fields = {"encf": encf, "rnc_emisor": digits(_pick(data, "rnc_emisor", "rncEmisor", default="")),
                  "rnc_comprador": "", "fecha": parse_date_iso(_pick(data, "fecha", default="")),
                  "monto_total_cents": money_to_cents(_pick(data, "monto_total", "monto", default="")) or 0,
                  "itbis_cents": 0, "exento": 0, "fecha_firma": "", "codigo_seguridad": "", "source_url": ""}
        fields["itbis_cents"] = int((Decimal(fields["monto_total_cents"]) * Decimal(18) / Decimal(118)).quantize(Decimal("1"), rounding=ROUND_HALF_UP)) if fields["monto_total_cents"] else 0
    if not fields:
        return h.json({"error": "No se reconocieron datos en la URL pegada."}, 400)
    out = dict(fields)
    out["monto_total"] = amt(fields.get("monto_total_cents") or 0)
    out["itbis"] = amt(fields.get("itbis_cents") or 0)
    out.pop("monto_total_cents", None)
    out.pop("itbis_cents", None)
    h.json({"fields": out, "fetched": fetched, "fetch_status": fetch_status})


# ---------------------------------------------------------------------------
# Escaneo remoto: sesion emparejada por QR (mismo flujo SSE de la original)
# ---------------------------------------------------------------------------

def post_scan_session(h, m, q):
    user = h.require_auth()
    if not user:
        return
    data = h.body() or {}
    conn = h.db()
    report_id = clean_str(_pick(data, "report_id", "reportId", default=""), 64)
    report = get_report_row(conn, report_id) if report_id else None
    if report_id and not report:
        return h.json({"error": "reporte no encontrado"}, 404)
    tenant = _tenant_key(_CTXS[0], conn)
    sid = secrets.token_hex(16)
    now = time.time()
    _prune_sessions(now)
    key = "%s:%s" % (tenant, sid)
    with _LOCK:
        SCAN_SESSIONS[key] = {"id": sid, "tenant": tenant, "report_id": report["id"] if report else "",
                              "created": now, "exp": now + SCAN_TTL, "clients": []}
    url = "/erp/modules/impuestos/?scan=%s%s" % (sid, ("&reporte=" + report["period"]) if report and report["period"] else "")
    h.json({"id": sid, "report_id": report["id"] if report else "", "url": url,
            "expires_in": SCAN_TTL})


def get_scan_events(h, m, q):
    user = h.require_auth()
    if not user:
        return
    conn = h.db()
    tenant = _tenant_key(_CTXS[0], conn)
    sid = clean_str(m.group(1), 40)
    key = "%s:%s" % (tenant, sid)
    _prune_sessions()
    sess = SCAN_SESSIONS.get(key)
    if not sess:
        return h.json({"error": "sesion de escaneo no encontrada o expirada"}, 404)
    sess["host_online"] = True
    try:
        _sse_stream(h, sess, SCAN_SESSIONS, key,
                    [{"type": "ready", "session": sid, "report_id": sess["report_id"]}])
    finally:
        sess["host_online"] = False


def get_scan_status(h, m, q):
    """Estado de la sesion de escaneo para la vista movil (handshake): existe?
    esta conectada la pantalla principal? cuanto falta para expirar?"""
    user = h.require_auth()
    if not user:
        return
    conn = h.db()
    tenant = _tenant_key(_CTXS[0], conn)
    sid = clean_str(m.group(1), 40)
    _prune_sessions()
    sess = SCAN_SESSIONS.get("%s:%s" % (tenant, sid))
    if not sess:
        return h.json({"ok": False, "error": "sesion de escaneo no encontrada o expirada"}, 404)
    h.json({"ok": True, "host_online": bool(sess.get("host_online")),
            "report_id": sess["report_id"],
            "expires_in": max(0, int(sess["exp"] - time.time()))})


def post_scan_push(h, m, q):
    user = h.require_auth()
    if not user:
        return
    data = h.body() or {}
    conn = h.db()
    tenant = _tenant_key(_CTXS[0], conn)
    sid = clean_str(m.group(1), 40)
    key = "%s:%s" % (tenant, sid)
    _prune_sessions()
    sess = SCAN_SESSIONS.get(key)
    if not sess:
        return h.json({"error": "sesion de escaneo no encontrada o expirada"}, 404)
    report_id = sess["report_id"] or clean_str(_pick(data, "report_id", default=""), 64)
    report = get_report_row(conn, report_id) if report_id else None
    if not report:
        return h.json({"error": "sin reporte destino"}, 400)
    cfg = get_cfg(h, conn)
    rec = None
    errs = {}
    # El movil puede empujar el texto crudo del QR o el registro ya parseado
    if data.get("raw"):
        parsed = parse_factura_url(clean_str(data.get("raw"), 4000))
        if not parsed:
            return h.json({"error": "QR no reconocido"}, 400)
        payload = {"encf": parsed["encf"], "rnc_emisor": digits(data.get("rnc_emisor")) or parsed["rnc_emisor"],
                   "rnc_comprador": parsed["rnc_comprador"] or cfg["tax_id"],
                   "fecha": parsed["fecha"], "monto_total": amt(parsed["monto_total_cents"]),
                   "itbis": amt(parsed["itbis_cents"]), "codigo_seguridad": parsed["codigo_seguridad"],
                   "fecha_firma": parsed["fecha_firma"], "source_url": parsed.get("source_url", ""),
                   "_retencion_pct": cfg["retencion_pct"]}
    elif isinstance(data.get("record"), dict):
        payload = dict(data["record"])
        payload["_retencion_pct"] = cfg["retencion_pct"]
    else:
        return h.json({"error": "indica raw o record"}, 400)
    rec, errs, _code = _create_record_validated(conn, cfg, user, report, payload, source="scan")
    if errs:
        return err_response(h, errs, _code)
    _broadcast(SCAN_SESSIONS, key, {"type": "scan", "record": rec})
    broadcast_report_op(conn, report["id"], {"type": "record_added", "report_id": report["id"], "record_id": rec["id"], "record": rec})
    h.json({"ok": True, "record": rec}, 201)


def delete_scan_session(h, m, q):
    user = h.require_auth()
    if not user:
        return
    conn = h.db()
    tenant = _tenant_key(_CTXS[0], conn)
    sid = clean_str(m.group(1), 40)
    key = "%s:%s" % (tenant, sid)
    with _LOCK:
        SCAN_SESSIONS.pop(key, None)
    h.json({"ok": True})


# ---------------------------------------------------------------------------
# Colaboracion en vivo por enlace (share) sobre cuentas ERP
# ---------------------------------------------------------------------------

def _share_guests(sess):
    return [{"id": g["id"], "name": g["name"], "user_id": g["user_id"]} for g in sess["guests"].values()]


def _share_broadcast(sess, obj, except_guest=""):
    for gq, guest_id in list(sess.get("_conns", [])):
        if guest_id == except_guest:
            continue
        try:
            gq.put_nowait(obj)
        except Exception:
            pass


def post_share_create(h, m, q):
    user = h.require_auth()
    if not user:
        return
    data = h.body() or {}
    conn = h.db()
    report_id = clean_str(_pick(data, "report_id", "reportId", default=""), 64)
    report = get_report_row(conn, report_id) if report_id else None
    if report_id and not report:
        return h.json({"error": "reporte no encontrado"}, 404)
    tenant = _tenant_key(_CTXS[0], conn)
    code = secrets.token_hex(16).upper()  # 128 bits de entropia
    now = time.time()
    _prune_sessions(now)
    key = "%s:%s" % (tenant, code)
    with _LOCK:
        # reutiliza una sesion viva del mismo reporte creada por este usuario
        for k, s in SHARE_SESSIONS.items():
            if s["tenant"] == tenant and s["report_id"] == (report["id"] if report else "") and s["host_id"] == user["id"]:
                code = s["code"]
                key = k
                break
        else:
            SHARE_SESSIONS[key] = {"code": code, "tenant": tenant,
                                   "report_id": report["id"] if report else "",
                                   "host_id": user["id"],
                                   "host_name": user.get("name") or user.get("username") or "",
                                   "guests": {}, "clients": [], "_conns": [],
                                   "created": now, "exp": now + SHARE_TTL}
    sess = SHARE_SESSIONS[key]
    url = "/erp/modules/impuestos/?share=%s%s" % (code, ("&reporte=" + report["period"]) if report and report["period"] else "")
    h.json({"code": code, "report_id": sess["report_id"], "url": url, "guests": _share_guests(sess)})


_SHARE_JOIN_FAILS = {}  # (tenant, ip, user_id) -> [timestamps de fallos]
_SHARE_JOIN_MAX_FAILS = 10
_SHARE_JOIN_WINDOW = 600


def _share_join_limited(tenant, ip, user_id):
    now = time.time()
    key = (tenant, ip, user_id)
    lst = [t for t in _SHARE_JOIN_FAILS.get(key, []) if now - t < _SHARE_JOIN_WINDOW]
    if lst:
        _SHARE_JOIN_FAILS[key] = lst
    else:
        _SHARE_JOIN_FAILS.pop(key, None)
    return len(lst) >= _SHARE_JOIN_MAX_FAILS


def _share_join_fail(tenant, ip, user_id):
    now = time.time()
    _SHARE_JOIN_FAILS.setdefault((tenant, ip, user_id), []).append(now)
    for k in list(_SHARE_JOIN_FAILS.keys()):
        _SHARE_JOIN_FAILS[k] = [t for t in _SHARE_JOIN_FAILS[k] if now - t < _SHARE_JOIN_WINDOW]
        if not _SHARE_JOIN_FAILS[k]:
            del _SHARE_JOIN_FAILS[k]


def post_share_join(h, m, q):
    user = h.require_auth()
    if not user:
        return
    data = h.body() or {}
    conn = h.db()
    tenant = _tenant_key(_CTXS[0], conn)
    code = clean_str(m.group(1), 64).upper()
    key = "%s:%s" % (tenant, code)
    _prune_sessions()
    ip = h.client_address[0] if h.client_address else ""
    if _share_join_limited(tenant, ip, user["id"]):
        return h.json({"error": "demasiados intentos de acceso, intentalo mas tarde"}, 429)
    sess = SHARE_SESSIONS.get(key)
    if not sess:
        _share_join_fail(tenant, ip, user["id"])
        return h.json({"error": "sesion compartida no encontrada o expirada"}, 404)
    _SHARE_JOIN_FAILS.pop((tenant, ip, user["id"]), None)
    # El guest_id lo genera el servidor y queda ligado a este usuario de sesion:
    # el cliente no puede inventar ni reutilizar el identificador de otro.
    guest_id = "g_" + secrets.token_hex(8)
    name = clean_str(_pick(data, "name", default=""), 80) or user.get("name") or user.get("username") or "Invitado"
    sess["guests"][guest_id] = {"id": guest_id, "name": name, "user_id": user["id"]}
    sess["exp"] = time.time() + SHARE_TTL
    _share_broadcast(sess, {"type": "guests", "guests": _share_guests(sess)})
    h.json({"guest_id": guest_id, "code": code, "report_id": sess["report_id"],
            "host_name": sess["host_name"], "guests": _share_guests(sess)})


def _share_sse(h, user, sess, guest_id):
    q = queue.Queue()
    sess.setdefault("_conns", []).append((q, guest_id))
    try:
        h.send_response(200)
        h.send_header("Content-Type", "text/event-stream; charset=utf-8")
        h.send_header("Cache-Control", "no-cache")
        h.send_header("Connection", "keep-alive")
        for k, v in h._security_headers().items():
            h.send_header(k, v)
        h.end_headers()
        h.close_connection = True

        def send(obj):
            h.wfile.write(("data: " + json.dumps(obj, ensure_ascii=False) + "\n\n").encode("utf-8"))
            h.wfile.flush()

        send({"type": "guests", "guests": _share_guests(sess)})
        send({"type": "ready", "report_id": sess["report_id"]})
        while True:
            try:
                send(q.get(timeout=20))
            except queue.Empty:
                h.wfile.write(b": ping\n\n")
                h.wfile.flush()
    except (BrokenPipeError, ConnectionResetError, OSError):
        pass
    finally:
        try:
            sess["_conns"].remove((q, guest_id))
        except (ValueError, KeyError):
            pass


def get_share_events(h, m, q):
    user = h.require_auth()
    if not user:
        return
    conn = h.db()
    tenant = _tenant_key(_CTXS[0], conn)
    code = clean_str(m.group(1), 64).upper()
    key = "%s:%s" % (tenant, code)
    _prune_sessions()
    sess = SHARE_SESSIONS.get(key)
    if not sess:
        return h.json({"error": "sesion compartida no encontrada o expirada"}, 404)
    guest_id = clean_str((q.get("me") or q.get("guest_id") or [""])[0], 64)
    if not _share_guest_bound(sess, user, guest_id):
        return h.json({"error": "debes unirte a la sesion compartida con tu usuario antes de leer sus eventos"}, 403)
    _share_sse(h, user, sess, guest_id)


def post_share_op(h, m, q):
    user = h.require_auth()
    if not user:
        return
    data = h.body() or {}
    conn = h.db()
    tenant = _tenant_key(_CTXS[0], conn)
    code = clean_str(m.group(1), 64).upper()
    key = "%s:%s" % (tenant, code)
    _prune_sessions()
    sess = SHARE_SESSIONS.get(key)
    if not sess:
        return h.json({"error": "sesion compartida no encontrada o expirada"}, 404)
    op = data.get("op") if isinstance(data.get("op"), dict) else {}
    me = clean_str(_pick(data, "me", "guest_id", default=""), 64)
    if me and not _share_guest_bound(sess, user, me):
        return h.json({"error": "identificador de participante no valido para tu usuario"}, 403)
    if not me and not _share_is_host(sess, user):
        return h.json({"error": "unete a la sesion compartida antes de enviar operaciones"}, 403)
    _share_broadcast(sess, {"type": "op", "op": op}, except_guest=me)
    h.json({"ok": True})


def _share_guest_bound(sess, user, gid):
    """True si el guest_id pertenece a esta sesion y esta ligado al usuario en sesion."""
    if not gid:
        return False
    g = sess.get("guests", {}).get(gid)
    return bool(g and g.get("user_id") == user["id"])


def _share_is_host(sess, user):
    return sess["host_id"] == user["id"] or user.get("role") == "admin" or user.get("is_super")


def post_share_kick(h, m, q):
    user = h.require_auth()
    if not user:
        return
    data = h.body() or {}
    conn = h.db()
    tenant = _tenant_key(_CTXS[0], conn)
    code = clean_str(m.group(1), 64).upper()
    key = "%s:%s" % (tenant, code)
    sess = SHARE_SESSIONS.get(key)
    if not sess:
        return h.json({"error": "sesion compartida no encontrada"}, 404)
    if not _share_is_host(sess, user):
        return h.json({"error": "solo el anfitrión puede expulsar"}, 403)
    gid = clean_str(_pick(data, "guest_id", "guestId", default=""), 64)
    if gid not in sess["guests"]:
        return h.json({"error": "participante no encontrado en la sesion"}, 404)
    sess["guests"].pop(gid, None)
    _share_broadcast(sess, {"type": "kicked", "guest_id": gid})
    _share_broadcast(sess, {"type": "guests", "guests": _share_guests(sess)})
    h.json({"ok": True, "guests": _share_guests(sess)})


def post_share_leave(h, m, q):
    user = h.require_auth()
    if not user:
        return
    data = h.body() or {}
    conn = h.db()
    tenant = _tenant_key(_CTXS[0], conn)
    code = clean_str(m.group(1), 64).upper()
    key = "%s:%s" % (tenant, code)
    sess = SHARE_SESSIONS.get(key)
    if not sess:
        return h.json({"error": "sesion compartida no encontrada"}, 404)
    gid = clean_str(_pick(data, "guest_id", "guestId", "me", default=""), 64)
    if gid not in sess["guests"]:
        return h.json({"error": "participante no encontrado en la sesion"}, 404)
    if not _share_guest_bound(sess, user, gid) and not _share_is_host(sess, user):
        return h.json({"error": "no puedes retirar a otro participante"}, 403)
    sess["guests"].pop(gid, None)
    _share_broadcast(sess, {"type": "guests", "guests": _share_guests(sess)})
    h.json({"ok": True, "guests": _share_guests(sess)})


def post_share_close(h, m, q):
    user = h.require_auth()
    if not user:
        return
    conn = h.db()
    tenant = _tenant_key(_CTXS[0], conn)
    code = clean_str(m.group(1), 64).upper()
    key = "%s:%s" % (tenant, code)
    sess = SHARE_SESSIONS.get(key)
    if not sess:
        return h.json({"error": "sesion compartida no encontrada"}, 404)
    if not _share_is_host(sess, user):
        return h.json({"error": "solo el anfitrión puede cerrar la sesión"}, 403)
    _share_broadcast(sess, {"type": "closed"})
    with _LOCK:
        SHARE_SESSIONS.pop(key, None)
    h.json({"ok": True})


# ---------------------------------------------------------------------------
# Respaldo JSON completo (export/import) como la app original
# ---------------------------------------------------------------------------

def _backup_secret(h, conn):
    """Secreto HMAC del servidor: variable de entorno o el valor YA configurado
    en los settings de este tenant (nunca viaja en el backup). Fail-closed:
    nunca se genera un secreto nuevo aqui (un secreto recien creado haria
    inutilizable cualquier restauracion firmada) y cualquier error al leerlo
    devuelve b"" para que el llamante RECHACE la operacion, jamas acepte."""
    env = os.environ.get("ERP_BACKUP_HMAC_KEY") or os.environ.get("ERP_SECRET_KEY")
    if env:
        return str(env).encode("utf-8")
    try:
        v = h.setting(conn, "impuestos_backup.hmac_secret", "")
    except Exception:
        return b""
    return str(v or "").encode("utf-8")


def _backup_hmac(secret, storage_obj):
    if not secret:
        return ""
    canonical = json.dumps(storage_obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hmac.new(secret, b"erp-impuestos-606-backup-v1\n" + canonical, hashlib.sha256).hexdigest()


def get_backup(h, m, q):
    # Respaldo completo (todos los datos): solo administradores
    user = h.require_admin()
    if not user:
        return
    conn = h.db()
    cfg = get_cfg(h, conn)
    reports = conn.execute("SELECT * FROM f606_reports ORDER BY created_at ASC").fetchall()
    out_reports = []
    for r in reports:
        recs = conn.execute("SELECT * FROM f606_invoices WHERE report_id=? ORDER BY sort_order ASC, rowid ASC", (r["id"],)).fetchall()
        records = []
        for x in recs:
            rec = record_public(x)
            records.append({"id": x["id"], "encf": x["encf"], "rncEmisor": x["rnc_emisor"],
                            "rncComprador": x["rnc_comprador"], "fechaEmision": dmy(x["fecha"]),
                            "montoTotal": amt(x["monto_total_cents"]), "itbis": amt(x["itbis_cents"]),
                            "subtotal": amt(x["subtotal_cents"]), "exento": bool(x["exento"]),
                            "fechaFirma": dmy(x["fecha_firma"]) if x["fecha_firma"] else "",
                            "codigoSeguridad": x["codigo_seguridad"],
                            "tipoId": x["tipo_id"], "tipoBienServicio": x["tipo_bien"],
                            "montoServicios": amt(x["monto_servicios_cents"]),
                            "montoBienes": amt(x["monto_bienes_cents"]),
                            "ncfModificado": x["ncf_modificado"] or None,
                            "itbisRetenido": amt(x["itbis_retenido_cents"]),
                            "itbisProporcional": amt(x["itbis_proporcional_cents"]),
                            "itbisCosto": amt(x["itbis_costo_cents"]),
                            "itbisPercibido": amt(x["itbis_percibido_cents"]),
                            "isc": amt(x["isc_cents"]), "otrosImpuestos": amt(x["otros_impuestos_cents"]),
                            "propinaLegal": amt(x["propina_cents"]),
                            "tipoRetencionIsr": x["tipo_retencion_isr"] or None,
                            "montoRetencionRenta": amt(x["monto_retencion_cents"]),
                            "isrPercibido": amt(x["isr_percibido_cents"]),
                            "formaPago": x["forma_pago"]})
        out_reports.append({"id": r["id"], "period": r["period"], "name": r["name"],
                            "createdAt": r["created_at"], "records": records})
    storage_obj = {"reports": out_reports, "taxId": cfg["tax_id"],
                   "settings": {"allowPastDates": cfg["allow_past_dates"],
                                "allowedNcfPrefixes": cfg["allowed_ncf_prefixes"],
                                "retencionPct": cfg["retencion_pct"]}}
    meta_out = {"version": 1, "exportedAt": now_iso(), "app": "ERP Impuestos 606", "integrity": "hmac-sha256"}
    _secret = _backup_secret(h, conn)
    if not _secret:
        h.audit("impuestos.backup_export_rejected", "", {"reason": "sin_secreto"})
        return h.json({"error": "secreto HMAC del respaldo no configurado en el servidor (ERP_BACKUP_HMAC_KEY): no se exporta un respaldo sin firma"}, 500)
    _sig = _backup_hmac(_secret, storage_obj)
    meta_out["hmac"] = _sig
    body = {"meta": meta_out, "storage": {"dgii-reportes": storage_obj}}
    raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
    h.audit("impuestos.backup_export", "", {"reports": len(out_reports)})
    h.send_bytes(raw, "application/json; charset=utf-8", "impuestos-606-backup.json")


def post_backup_import(h, m, q):
    # Restauracion de respaldos: solo administradores; validacion estructural
    # completa ANTES de escribir y una sola transaccion (sin parciales).
    # Los registros se restauran tal cual (source de respaldo: no se les
    # reaplican reglas de captura a datos historicos ya guardados).
    user = h.require_admin()
    if not user:
        return
    data = h.body(16 * 1024 * 1024)
    if data is None or not isinstance(data, dict):
        return h.json({"error": "respaldo invalido"}, 400)
    snap = (((data.get("storage") or {}).get("dgii-reportes")) or data.get("data") or data) or {}
    if not isinstance(snap, dict) or not isinstance(snap.get("reports"), list):
        return h.json({"error": "respaldo invalido: falta la lista de reportes"}, 400)
    reports_raw = snap["reports"]
    if len(reports_raw) > 500:
        return h.json({"error": "respaldo invalido: demasiados reportes (maximo 500)"}, 400)
    conn = h.db()
    cfg = get_cfg(h, conn)
    # Integridad fail-closed (Etapa 1 PR D3): con firma se verifica ANTES de
    # escribir y sin secreto configurado se RECHAZA (nunca se acepta por no
    # poder verificar). Sin firma es un respaldo legacy/no verificado: solo
    # entra con confirmacion explicita de un administrador (confirm_legacy)
    # y queda registrado como legacy en la auditoria.
    _meta_in = data.get("meta") if isinstance(data.get("meta"), dict) else {}
    _provided_sig = clean_str(_meta_in.get("hmac") or "", 128)
    try:
        _secret = _backup_secret(h, conn)
    except Exception:
        _secret = b""
    verified = False
    legacy = False
    if _provided_sig:
        if not _secret:
            h.audit("impuestos.backup_import_rejected", "", {"reason": "sin_secreto_con_firma"})
            return h.json({"error": "el respaldo trae firma pero el servidor no tiene secreto HMAC configurado: no se aplico ningun cambio"}, 400)
        if not hmac.compare_digest(_backup_hmac(_secret, snap), _provided_sig):
            h.audit("impuestos.backup_import_rejected", "", {"reason": "firma_invalida"})
            return h.json({"error": "firma de integridad del respaldo invalida: no se aplico ningun cambio"}, 400)
        verified = True
    else:
        if not data.get("confirm_legacy"):
            h.audit("impuestos.backup_import_rejected", "", {"reason": "legacy_sin_confirmacion"})
            return h.json({"error": "respaldo legacy sin firma: requiere confirmacion explicita (confirm_legacy) de un administrador"}, 400)
        legacy = True
    # --- Validacion/preparacion completa (no escribe nada todavia) ---
    prepared = []
    total_records = 0
    for r in reports_raw:
        if not isinstance(r, dict):
            return h.json({"error": "respaldo invalido: reporte no es un objeto"}, 400)
        period = clean_str(r.get("period") or r.get("name") or "", 10).replace("-", "")
        if not valid_period(period):
            return h.json({"error": "respaldo invalido: periodo invalido (%s)" % (period or "vacio")}, 400)
        if period > period_now():
            return h.json({"error": "respaldo invalido: periodo futuro (%s)" % period_label(period)}, 400)
        recs_raw = r.get("records")
        if recs_raw is None:
            recs_raw = []
        if not isinstance(recs_raw, list):
            return h.json({"error": "respaldo invalido: records no es una lista"}, 400)
        total_records += len(recs_raw)
        if total_records > 20000:
            return h.json({"error": "respaldo invalido: demasiados registros (maximo 20000)"}, 400)
        rid = clean_str(r.get("id") or "", 64)
        if not rid or not CLIENT_ID_RE.match(rid):
            rid = new_id("r_")
        name = clean_str(r.get("name") or period, 80) or period
        ts_raw = clean_str(r.get("createdAt") or "", 30)
        ts = ts_raw[:19] if re.match(r"^\d{4}-\d{2}-\d{2}", ts_raw) else now_iso()
        fields_list = []
        for rec in recs_raw:
            if not isinstance(rec, dict):
                return h.json({"error": "respaldo invalido: registro no es un objeto"}, 400)
            # Tipos: montos presentes deben ser numericos
            for kk in ("montoTotal", "monto_total", "itbis", "subtotal", "montoServicios", "montoBienes",
                       "itbisRetenido", "itbisProporcional", "itbisCosto", "itbisPercibido", "isc",
                       "otrosImpuestos", "propinaLegal", "montoRetencionRenta", "isrPercibido"):
                if kk in rec and rec.get(kk) not in (None, "") and money_to_cents(rec.get(kk)) is None:
                    return h.json({"error": "respaldo invalido: monto no numerico en %s" % kk}, 400)
            payload = dict(rec)
            payload["_retencion_pct"] = cfg["retencion_pct"]
            f = normalize_fields(payload)
            if not f["encf"]:
                return h.json({"error": "respaldo invalido: registro sin e-NCF"}, 400)
            cid = clean_str(rec.get("id") or "", 64)
            fields_list.append((f, cid if CLIENT_ID_RE.match(cid) else ""))
        prepared.append((rid, period, name, ts, fields_list))
    # --- Conflictos de identidad ANTES de escribir: si un id de reporte ya
    # existe con otro periodo, o un id de factura ya pertenece a otro e-NCF,
    # se aborta toda la restauracion sin tocar la base. ---
    for rid, period, name, ts, fields_list in prepared:
        existing_rep = get_report_row(conn, rid)
        if existing_rep and existing_rep["period"] != period:
            return h.json({"error": "conflicto: el reporte %s ya existe con periodo %s y el respaldo trae %s" % (rid, period_label(existing_rep["period"]), period_label(period))}, 400)
        for f, client_id in fields_list:
            if client_id:
                ex_rec = get_record_row(conn, client_id)
                if ex_rec and ex_rec["encf"].upper() != f["encf"].upper():
                    return h.json({"error": "conflicto: el registro %s ya existe con otro e-NCF (%s)" % (client_id, ex_rec["encf"])}, 400)
    # --- Aplicacion en una sola transaccion: el reporte existente se conserva
    # tal cual (identidad/periodo verificados) y solo se incorporan las
    # facturas que faltan; jamas se sobrescribe una existente. ---
    imported_r = imported_i = skipped = 0
    try:
        for rid, period, name, ts, fields_list in prepared:
            if not get_report_row(conn, rid):
                conn.execute("INSERT INTO f606_reports (id,period,name,created_by,created_at,updated_at) VALUES (?,?,?,?,?,?)",
                             (rid, period, name, user["id"], ts, ts))
                imported_r += 1
            for f, client_id in fields_list:
                if client_id and get_record_row(conn, client_id):
                    skipped += 1
                    continue
                if conn.execute("SELECT 1 FROM f606_invoices WHERE UPPER(encf)=UPPER(?)", (f["encf"],)).fetchone():
                    skipped += 1
                    continue
                insert_record(conn, rid, f, user["id"], client_id=client_id)
                imported_i += 1
        conn.commit()
    except Exception:
        conn.rollback()
        return h.json({"error": "respaldo invalido: no se aplico ningun cambio"}, 400)
    h.audit("impuestos.backup_import", "", {"reports": imported_r, "records": imported_i, "skipped": skipped, "verified": verified, "legacy": legacy})
    h.json({"ok": True, "reports": imported_r, "records": imported_i, "skipped": skipped, "verified": verified, "legacy": legacy})


# ---------------------------------------------------------------------------
# Dashboard, buscador e herramientas IA
# ---------------------------------------------------------------------------

def dashboard(conn, ctx):
    try:
        per = period_now()
        row = conn.execute("""SELECT COUNT(*) c FROM f606_invoices i JOIN f606_reports r ON r.id=i.report_id
            WHERE r.period=?""", (per,)).fetchone()
        n = row["c"] if row else 0
    except Exception:
        n = 0
    return {"badge": n, "sub": "%d factura(s) en %s" % (n, period_label(per))}


def search(ctx, conn, user, q):
    q = (q or "").strip()
    if not q:
        return []
    items = []
    like = "%" + q + "%"
    try:
        rows = conn.execute("""SELECT i.*, r.period AS rp FROM f606_invoices i
            JOIN f606_reports r ON r.id=i.report_id
            WHERE i.encf LIKE ? OR i.rnc_emisor LIKE ? ORDER BY i.fecha DESC LIMIT 5""",
                            (like, like)).fetchall()
    except Exception:
        return []
    for r in rows:
        items.append({"title": r["encf"],
                      "subtitle": "%s · %s · %s" % (dmy(r["fecha"]), ("RD$ " + fmt_money_cents(r["monto_total_cents"])), period_label(r["rp"])),
                      "icon": "receipt",
                      "url": "/erp/modules/impuestos/?seccion=606&accion=buscar&q=" + _urlquote(q)})
    return items


def _fmt_money(ctx, conn, cents):
    cur = "RD$"
    try:
        cur = ctx.setting(conn, "currency", "RD$") if ctx else "RD$"
    except Exception:
        pass
    return "%s %s" % (cur, fmt_money_cents(cents or 0))


def _report_by_period(conn, period):
    return conn.execute("SELECT * FROM f606_reports WHERE period=? ORDER BY created_at ASC LIMIT 1", (period,)).fetchone()


def tool_resumen(ctx, conn, user, args):
    args = args or {}
    period = clean_str(args.get("periodo") or args.get("period") or "", 10).replace("-", "")
    cfg_h = type("H", (), {"setting": lambda self, c, k, d="": ctx.setting(c, k, d)})()
    if valid_period(period):
        report = _report_by_period(conn, period)
        if not report:
            report = get_report_row(conn, "")
    else:
        period = period_now()
        report = _report_by_period(conn, period)
    if not report:
        return {"periodo": period_label(period), "mensaje": "Todavía no existe un reporte 606 para %s. Puedes crearlo vacío con la herramienta impuestos_606_crear_reporte." % period_label(period)}
    row = conn.execute("""SELECT COUNT(*) c, COALESCE(SUM(monto_total_cents),0) tot,
        COALESCE(SUM(itbis_cents),0) itb, COALESCE(SUM(itbis_retenido_cents),0) iret,
        COALESCE(SUM(monto_retencion_cents),0) mret, COALESCE(SUM(isc_cents),0) isc
        FROM f606_invoices WHERE report_id=?""", (report["id"],)).fetchone()
    return {"periodo": period_label(period), "facturas": row["c"],
            "monto_total": _fmt_money(ctx, conn, row["tot"]),
            "itbis_facturado": _fmt_money(ctx, conn, row["itb"]),
            "itbis_retenido": _fmt_money(ctx, conn, row["iret"]),
            "retencion_isr": _fmt_money(ctx, conn, row["mret"]),
            "isc": _fmt_money(ctx, conn, row["isc"])}


def tool_recientes(ctx, conn, user, args):
    try:
        limite = int((args or {}).get("limite") or 5)
    except (TypeError, ValueError):
        limite = 5
    limite = max(1, min(20, limite))
    rows = conn.execute("SELECT * FROM f606_invoices ORDER BY fecha DESC, created_at DESC LIMIT ?", (limite,)).fetchall()
    return {"facturas": [{"encf": r["encf"], "rnc_emisor": r["rnc_emisor"], "fecha": dmy(r["fecha"]),
                          "monto_total": _fmt_money(ctx, conn, r["monto_total_cents"]),
                          "tipo_bien": r["tipo_bien"]} for r in rows]}


def tool_buscar(ctx, conn, user, args):
    q = clean_str((args or {}).get("q") or (args or {}).get("encf") or "", 80)
    if not q:
        return {"error": "indica el e-NCF o RNC a buscar"}
    like = "%" + q + "%"
    rows = conn.execute("SELECT * FROM f606_invoices WHERE encf LIKE ? OR rnc_emisor LIKE ? ORDER BY fecha DESC LIMIT 10",
                        (like, like)).fetchall()
    return {"resultados": len(rows),
            "facturas": [{"encf": r["encf"], "rnc_emisor": r["rnc_emisor"], "fecha": dmy(r["fecha"]),
                          "monto_total": _fmt_money(ctx, conn, r["monto_total_cents"])} for r in rows]}


def tool_crear(ctx, conn, user, args):
    args = args or {}

    class _H(object):
        def setting(self, c, k, d=""):
            return ctx.setting(c, k, d)
    cfg = get_cfg(_H(), conn)
    period = clean_str(args.get("periodo") or args.get("period") or "", 10).replace("-", "")
    fecha = parse_date_iso(args.get("fecha") or "")
    if not period and fecha:
        period = fecha[:4] + fecha[5:7]
    if not period or not valid_period(period):
        return {"error": "indica un periodo valido (AAAAMM) o una fecha"}
    report = _report_by_period(conn, period)
    if not report:
        ts = now_iso()
        rid = new_id("r_")
        conn.execute("INSERT INTO f606_reports (id,period,name,created_by,created_at,updated_at) VALUES (?,?,?,?,?,?)",
                     (rid, period, period, user["id"], ts, ts))
        conn.commit()
        report = get_report_row(conn, rid)
    payload = {"encf": args.get("encf"), "rnc_emisor": args.get("rnc_emisor") or args.get("rncEmisor"),
               "fecha": args.get("fecha"), "monto_total": args.get("monto_total") or args.get("montoTotal"),
               "itbis": args.get("itbis"), "exento": args.get("exento"),
               "tipo_bien": args.get("tipo_bien"), "forma_pago": args.get("forma_pago"),
               "monto_servicios": args.get("monto_servicios"), "monto_bienes": args.get("monto_bienes"),
               "_retencion_pct": cfg["retencion_pct"]}
    rec, errs, _code = _create_record_validated(conn, cfg, user, report, payload, source="ai")
    if errs:
        return {"error": next(iter(errs.values())), "errors": errs}
    broadcast_report_op(conn, report["id"], {"type": "record_added", "report_id": report["id"], "record_id": rec["id"], "record": rec})
    return {"ok": True, "id": rec["id"], "encf": rec["encf"], "periodo": period_label(period),
            "monto_total": _fmt_money(ctx, conn, money_to_cents(rec["monto_total"]) or 0)}


def tool_crear_reporte(ctx, conn, user, args):
    args = args or {}
    period = clean_str(args.get("periodo") or args.get("period") or "", 10).replace("-", "")
    if not valid_period(period):
        return {"error": "indica un periodo valido (AAAAMM), ej. 202611"}
    if period > period_now():
        return {"error": "El periodo no puede ser futuro (%s)" % period_label(period)}
    existing = _report_by_period(conn, period)
    if existing:
        return {"ok": True, "existe": True, "id": existing["id"], "periodo": period_label(period),
                "mensaje": "El reporte %s ya existe." % period_label(period)}
    ts = now_iso()
    rid = new_id("r_")
    conn.execute("INSERT INTO f606_reports (id,period,name,created_by,created_at,updated_at) VALUES (?,?,?,?,?,?)",
                 (rid, period, period, user["id"], ts, ts))
    conn.commit()
    broadcast_report_op(conn, rid, {"type": "report_changed", "report_id": rid})
    return {"ok": True, "creado": True, "id": rid, "periodo": period_label(period),
            "mensaje": "Reporte 606 de %s creado (vacío)." % period_label(period)}


def tool_pagos_especiales(ctx, conn, user, args):
    return {"mensaje": "No aplica: los pagos especiales son del modulo de Nomina (herramienta nomina_pagos_especiales)."}


TOOLS = [
    {"name": "impuestos_606_crear_reporte", "label": "Crear reporte 606", "destructive": True,
     "description": "Crea un reporte 606 vacio para un periodo (AAAAMM, ej. 202611). Si el reporte ya existe, lo confirma sin duplicar. El periodo no puede ser futuro. Parametro requerido: periodo.",
     "parameters": {"type": "object", "properties": {"periodo": {"type": "string"}}, "required": ["periodo"]},
     "handler": tool_crear_reporte},
    {"name": "impuestos_606_resumen", "label": "Resumen 606", "description": "Totales del reporte 606: facturas, monto total, ITBIS facturado y retenido, retencion ISR e ISC del periodo (por defecto el periodo actual). Parametro opcional periodo (AAAAMM).",
     "parameters": {"type": "object", "properties": {"periodo": {"type": "string"}}}, "handler": tool_resumen},
    {"name": "impuestos_606_recientes", "label": "Facturas 606 recientes", "description": "Ultimas facturas registradas en el 606 (encf, RNC emisor, fecha, monto total, tipo de bien). Parametro opcional limite (1-20).",
     "parameters": {"type": "object", "properties": {"limite": {"type": "integer"}}}, "handler": tool_recientes},
    {"name": "impuestos_606_buscar", "label": "Buscar factura 606", "description": "Busca facturas 606 por e-NCF o RNC/cédula del emisor. Parametro q requerido.",
     "parameters": {"type": "object", "properties": {"q": {"type": "string"}}, "required": ["q"]}, "handler": tool_buscar},
    {"name": "impuestos_606_crear_registro", "label": "Crear registro 606", "destructive": True,
     "description": "Crea una factura en el reporte 606 del periodo (crea el reporte si no existe). Requiere encf, rnc_emisor, fecha (AAAA-MM-DD o DD/MM/AAAA) y monto_total numerico; itbis, exento, tipo_bien, forma_pago, monto_servicios y monto_bienes opcionales.",
     "parameters": {"type": "object", "properties": {
         "encf": {"type": "string"}, "rnc_emisor": {"type": "string"}, "fecha": {"type": "string"},
         "monto_total": {"type": "number"}, "itbis": {"type": "number"}, "exento": {"type": "boolean"},
         "tipo_bien": {"type": "string"}, "forma_pago": {"type": "string"},
         "monto_servicios": {"type": "number"}, "monto_bienes": {"type": "number"},
         "periodo": {"type": "string"}}, "required": ["encf", "rnc_emisor", "fecha", "monto_total"]},
     "handler": tool_crear},
]


def get_one_record(h, m, q):
    if not h.require_auth():
        return
    conn = h.db()
    row = get_record_row(conn, m.group(1))
    if not row:
        return h.json({"error": "registro no encontrado"}, 404)
    h.json(record_public(row))


def post_record_top(h, m, q):
    """POST /606/records con report_id en el body (sin grupo en la ruta)."""
    post_record(h, m, q)


ROUTES = [
    ("GET", r"^/api/modules/impuestos/606/meta$", get_meta),
    ("GET", r"^/api/modules/impuestos/606/settings$", get_settings),
    ("POST", r"^/api/modules/impuestos/606/settings$", post_settings),
    ("GET", r"^/api/modules/impuestos/606/reports$", get_reports),
    ("POST", r"^/api/modules/impuestos/606/reports$", post_report),
    ("GET", r"^/api/modules/impuestos/606/reports/([A-Za-z0-9_\-]+)$", get_report),
    ("PATCH", r"^/api/modules/impuestos/606/reports/([A-Za-z0-9_\-]+)$", patch_report),
    ("DELETE", r"^/api/modules/impuestos/606/reports/([A-Za-z0-9_\-]+)$", delete_report),
    ("GET", r"^/api/modules/impuestos/606/reports/([A-Za-z0-9_\-]+)/records$", get_records),
    ("POST", r"^/api/modules/impuestos/606/reports/([A-Za-z0-9_\-]+)/records$", post_record),
    ("POST", r"^/api/modules/impuestos/606/reports/([A-Za-z0-9_\-]+)/records/reorder$", post_records_reorder),
    ("GET", r"^/api/modules/impuestos/606/reports/([A-Za-z0-9_\-]+)/export$", get_export),
    ("GET", r"^/api/modules/impuestos/606/records/([A-Za-z0-9_\-]+)$", get_one_record),
    ("PATCH", r"^/api/modules/impuestos/606/records/([A-Za-z0-9_\-]+)$", patch_record),
    ("DELETE", r"^/api/modules/impuestos/606/records/([A-Za-z0-9_\-]+)$", delete_record),
    ("POST", r"^/api/modules/impuestos/606/records/bulk$", post_records_bulk),
    ("POST", r"^/api/modules/impuestos/606/records$", post_record_top),
    ("GET", r"^/api/modules/impuestos/606/search$", get_search),
    ("POST", r"^/api/modules/impuestos/606/import/txt$", post_import_txt),
    ("POST", r"^/api/modules/impuestos/606/import/csv$", post_import_csv),
    ("POST", r"^/api/modules/impuestos/606/dgii-lookup$", post_dgii_lookup),
    ("POST", r"^/api/modules/impuestos/606/scan-session$", post_scan_session),
    ("GET", r"^/api/modules/impuestos/606/scan-session/([a-f0-9]+)/events$", get_scan_events),
    ("GET", r"^/api/modules/impuestos/606/scan-session/([a-f0-9]+)/status$", get_scan_status),
    ("POST", r"^/api/modules/impuestos/606/scan-session/([a-f0-9]+)/scan$", post_scan_push),
    ("DELETE", r"^/api/modules/impuestos/606/scan-session/([a-f0-9]+)$", delete_scan_session),
    ("POST", r"^/api/modules/impuestos/606/share$", post_share_create),
    ("POST", r"^/api/modules/impuestos/606/share/([A-Za-z0-9]+)/join$", post_share_join),
    ("GET", r"^/api/modules/impuestos/606/share/([A-Za-z0-9]+)/events$", get_share_events),
    ("POST", r"^/api/modules/impuestos/606/share/([A-Za-z0-9]+)/op$", post_share_op),
    ("POST", r"^/api/modules/impuestos/606/share/([A-Za-z0-9]+)/kick$", post_share_kick),
    ("POST", r"^/api/modules/impuestos/606/share/([A-Za-z0-9]+)/leave$", post_share_leave),
    ("POST", r"^/api/modules/impuestos/606/share/([A-Za-z0-9]+)/close$", post_share_close),
    ("GET", r"^/api/modules/impuestos/606/backup$", get_backup),
    ("POST", r"^/api/modules/impuestos/606/backup/import$", post_backup_import),
]


def register(ctx):
    _CTXS[0] = ctx
    return {"init_db": init_db, "routes": ROUTES, "dashboard": dashboard,
            "tools": TOOLS, "search": search, "schema_version": 3,
            "migrations": {2: migrate_v2, 3: migrate_v3}}
