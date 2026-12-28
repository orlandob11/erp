"""Utilidades compartidas entre módulos ERP.

Ubicación: modules/_common/utils.py (prefijo '_' evita discovery automático).
Uso: from _common.utils import now_iso, new_id, clean_str, valid_date, dmy, money_cents
"""
import re
import secrets
import time
from datetime import date as _date

DATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
MONTH_RE = re.compile(r"^\d{4}-\d{2}$")

# Constantes compartidas
PROJECT_STATUSES = ("active", "on_hold", "completed", "cancelled")
PHASE_STATUSES = ("pending", "in_progress", "completed")
TASK_STATUSES = ("todo", "in_progress", "review", "done")
MILESTONE_STATUSES = ("pending", "completed")
PRIORITIES = ("low", "medium", "high", "urgent")


def now_iso():
    """Timestamp ISO 8601 UTC sin microsegundos."""
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime())


def new_id(prefix):
    """ID único: prefijo + 16 chars hex (8 bytes entropy)."""
    return prefix + secrets.token_hex(8)


def clean_str(v, maxlen):
    """Limpia y trunca string. Lanza ValueError si se trunca (prevención pérdida de datos)."""
    s = str(v or "").strip()
    if len(s) > maxlen:
        raise ValueError(f"Campo excede {maxlen} caracteres (recibido: {len(s)})")
    return s


def clean_str_silent(v, maxlen):
    """Versión legacy que trunca silenciosamente (compatibilidad temporal)."""
    return str(v or "").strip()[:maxlen]


def valid_date(s):
    """Valida formato AAAA-MM-DD y rango razonable (2000-2100)."""
    m = DATE_RE.match(str(s or ""))
    if not m:
        return False
    try:
        d = _date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return False
    return 2000 <= d.year <= 2100


def valid_month(s):
    """Valida formato AAAA-MM."""
    return bool(MONTH_RE.match(str(s or "")))


def dmy(iso):
    """Convierte AAAA-MM-DD a DD/MM/AAAA."""
    m = DATE_RE.match(str(iso or ""))
    return "%s/%s/%s" % (m.group(3), m.group(2), m.group(1)) if m else str(iso or "")


def money_cents(data, *names):
    """Parsea monto a centavos (int). Retorna None si inválido."""
    for n in names:
        if data.get(n) is not None and data.get(n) != "":
            try:
                raw = float(str(data[n]).replace(",", ""))
            except (TypeError, ValueError):
                return None
            return int(round(raw)) if n.endswith("_cents") else int(round(raw * 100))
    return None


def validate_enum(value, allowed, field_name):
    """Valida que value esté en allowed. Lanza ValueError si no."""
    if value not in allowed:
        raise ValueError(f"{field_name} inválido: '{value}' (permitidos: {', '.join(allowed)})")
    return value


def validate_positive_number(value, field_name, allow_zero=True):
    """Valida número positivo. Lanza ValueError si no."""
    try:
        num = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{field_name} debe ser un número")
    if num < 0 or (not allow_zero and num == 0):
        raise ValueError(f"{field_name} debe ser {'positivo' if not allow_zero else 'no negativo'}")
    return num


def _atomic(conn, fn):
    """Ejecuta fn(conn) en transacción atómica. Rollback automático en excepción."""
    conn.execute("BEGIN")
    try:
        result = fn(conn)
        conn.commit()
        return result
    except Exception:
        conn.rollback()
        raise