"""Modulo Gastos (independiente del nucleo ERP).

El nucleo descubre este modulo desde modules/gastos/module.json, ejecuta
init_db() y monta las rutas de register(). Este archivo NO importa nada
del nucleo: recibe un contexto `ctx` (ver register) y usa el handler `h`
que el nucleo pasa por ruta (h.json, h.body, h.require_auth, h.db...).

Tablas propias: exp_reports, exp_expenses, exp_photos, exp_payments.
Fotos propias:  modules/gastos/uploads/<empresa>/ (una carpeta por tenant)
API propia:     /api/modules/gastos/*
Pagina propia:  /modules/gastos/  (app/)
"""
import base64
import csv
import io
import os
import re
import secrets
import time
import zipfile
from datetime import date as _date

BASE = os.path.dirname(os.path.abspath(__file__))
UPLOAD_DIR = os.path.join(BASE, "uploads")
MAX_PHOTO_BYTES = 8 * 1024 * 1024
MAX_PHOTOS_PER_EXPENSE = 6
DATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
MONTH_RE = re.compile(r"^\d{4}-\d{2}$")
PHOTO_FILE_RE = re.compile(r"^[a-f0-9]+\.(jpg|png|webp|gif|pdf)$")
PHOTO_MIME = {".jpg": "image/jpeg", ".png": "image/png", ".webp": "image/webp",
              ".gif": "image/gif", ".pdf": "application/pdf"}
REPORT_SELECT = """
    SELECT r.*, COUNT(e.id) AS cnt, COALESCE(SUM(e.amount_cents),0) AS total
    FROM exp_reports r LEFT JOIN exp_expenses e ON e.report_id=r.id
"""
STATUSES = ("draft", "submitted", "paid")


def init_db(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS exp_reports (
        id TEXT PRIMARY KEY, title TEXT NOT NULL, notes TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL DEFAULT 'draft',
        period_start TEXT NOT NULL DEFAULT '', period_end TEXT NOT NULL DEFAULT '',
        submitted_at TEXT NOT NULL DEFAULT '', paid_at TEXT NOT NULL DEFAULT '',
        paid_note TEXT NOT NULL DEFAULT '', paid_cents INTEGER NOT NULL DEFAULT 0,
        created_by TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS exp_expenses (
        id TEXT PRIMARY KEY, date TEXT NOT NULL, description TEXT NOT NULL,
        amount_cents INTEGER NOT NULL, category TEXT NOT NULL DEFAULT '',
        vendor TEXT NOT NULL DEFAULT '', notes TEXT NOT NULL DEFAULT '',
        photo TEXT NOT NULL DEFAULT '', contact_id TEXT REFERENCES contacts(id) ON DELETE SET NULL,
        report_id TEXT REFERENCES exp_reports(id) ON DELETE SET NULL,
        created_by TEXT NOT NULL DEFAULT '', client_id TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS exp_photos (
        expense_id TEXT NOT NULL REFERENCES exp_expenses(id) ON DELETE CASCADE,
        filename TEXT NOT NULL, ord INTEGER NOT NULL DEFAULT 0)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS exp_payments (
        id TEXT PRIMARY KEY, report_id TEXT NOT NULL REFERENCES exp_reports(id) ON DELETE CASCADE,
        amount_cents INTEGER NOT NULL, paid_at TEXT NOT NULL DEFAULT '',
        note TEXT NOT NULL DEFAULT '', created_by TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL)""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_exp_date ON exp_expenses(date)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_exp_report ON exp_expenses(report_id)")
    conn.commit()


def migrate_v2(conn):
    """v1 -> v2: paso formal de migraciones (patron Impuestos). Sin cambios de
    columnas: asegura los indices de exp_expenses en BDs v1 que pudieran no
    tenerlos (p. ej. creadas por el init_db original sin indices). Idempotente."""
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='exp_expenses'").fetchone():
        conn.execute("CREATE INDEX IF NOT EXISTS idx_exp_date ON exp_expenses(date)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_exp_report ON exp_expenses(report_id)")


def _has_table(conn, name):
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None


def migrate_v3(conn):
    """v2 -> v3 (Etapa 3): enlace opcional gasto -> contacto (proveedor).
    El vendor sigue siendo texto/snapshot en el gasto; contact_id solo
    referencia al contacto cuando el usuario lo selecciono. Sin reescribir
    historicos: columna nueva con DEFAULT '' e indice."""
    if _has_table(conn, "exp_expenses"):
        cols = {r[1] for r in conn.execute("PRAGMA table_info(exp_expenses)")}
        if "contact_id" not in cols:
            conn.execute("ALTER TABLE exp_expenses ADD COLUMN contact_id TEXT NOT NULL DEFAULT ''")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_exp_contact ON exp_expenses(contact_id)")


def _expenses_rebuild_contact_fk(conn, source):
    """Recrea exp_expenses con FK real contact_id -> contacts(id), copiando
    desde la tabla indicada. Solo conserva enlaces a contactos existentes
    (el resto queda '' sin asociar por aproximacion). Reanudable si un
    intento previo dejo la tabla legacy renombrada."""
    conn.commit()  # PRAGMA foreign_keys es no-op dentro de una transaccion
    conn.execute("PRAGMA foreign_keys=OFF")
    conn.execute("PRAGMA legacy_alter_table=ON")
    try:
        if source == "exp_expenses":
            conn.execute("ALTER TABLE exp_expenses RENAME TO exp_expenses_legacy_contact")
            source = "exp_expenses_legacy_contact"
        conn.execute("""CREATE TABLE exp_expenses (
            id TEXT PRIMARY KEY, date TEXT NOT NULL, description TEXT NOT NULL,
            amount_cents INTEGER NOT NULL, category TEXT NOT NULL DEFAULT '',
            vendor TEXT NOT NULL DEFAULT '', notes TEXT NOT NULL DEFAULT '',
            photo TEXT NOT NULL DEFAULT '', contact_id TEXT REFERENCES contacts(id) ON DELETE SET NULL,
            report_id TEXT REFERENCES exp_reports(id) ON DELETE SET NULL,
            created_by TEXT NOT NULL DEFAULT '', client_id TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""")
        conn.execute("INSERT INTO exp_expenses (id,date,description,amount_cents,category,vendor,notes,photo,contact_id,report_id,created_by,client_id,created_at,updated_at) "
                     "SELECT id,date,description,amount_cents,category,vendor,notes,photo,"
                     "CASE WHEN contact_id<>'' AND EXISTS(SELECT 1 FROM contacts WHERE id=exp_expenses_legacy_contact.contact_id) THEN contact_id ELSE NULL END,"
                     "report_id,created_by,client_id,created_at,updated_at FROM " + source)
        conn.execute("DROP TABLE " + source)
    finally:
        conn.execute("PRAGMA legacy_alter_table=OFF")
        conn.execute("PRAGMA foreign_keys=ON")


def migrate_v4(conn):
    """v3 -> v4 (cierre Etapa 3): contact_id deja de ser texto libre y pasa
    a FK real hacia contacts. Idempotente y reanudable (patron Nomina)."""
    if not _has_table(conn, "exp_expenses"):
        if _has_table(conn, "exp_expenses_legacy_contact"):
            _expenses_rebuild_contact_fk(conn, "exp_expenses_legacy_contact")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_exp_date ON exp_expenses(date)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_exp_report ON exp_expenses(report_id)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_exp_contact ON exp_expenses(contact_id)")
        return
    fks = conn.execute("PRAGMA foreign_key_list(exp_expenses)").fetchall()
    if any(r[3] == "contact_id" for r in fks):
        conn.execute("CREATE INDEX IF NOT EXISTS idx_exp_contact ON exp_expenses(contact_id)")
        return
    _expenses_rebuild_contact_fk(conn, "exp_expenses")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_exp_date ON exp_expenses(date)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_exp_report ON exp_expenses(report_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_exp_contact ON exp_expenses(contact_id)")


def _resolve_contact_vendor(conn, data, vendor):
    """Si el payload trae contact_id (seleccion desde contactos), valida que
    exista y este activo, y el vendor guardado es el nombre del contacto
    (snapshot canonico). Devuelve (contact_id, vendor, error)."""
    cid = clean_str(data.get("contact_id"), 64)
    if not cid:
        return "", vendor, None
    if not _has_table(conn, "contacts"):
        return None, None, "contacto no valido"
    crow = conn.execute(
        "SELECT c.* FROM contacts c JOIN contact_roles r ON r.contact_id=c.id AND r.role='proveedor' "
        "WHERE c.id=? AND c.active=1", (cid,)).fetchone()
    if crow is None:
        return None, None, "contacto no valido (debe existir, estar activo y tener rol proveedor)"
    return cid, crow["name"], None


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


def dmy(iso):
    m = DATE_RE.match(str(iso or ""))
    return "%s/%s/%s" % (m.group(3), m.group(2), m.group(1)) if m else str(iso or "")


def money_cents(data, *names):
    for n in names:
        if data.get(n) is not None and data.get(n) != "":
            try:
                raw = float(str(data[n]).replace(",", ""))
            except (TypeError, ValueError):
                return None
            return int(round(raw)) if n.endswith("_cents") else int(round(raw * 100))
    return None


# ---- fotos ----
def detect_photo(raw):
    if raw[:3] == b"\xff\xd8\xff":
        return ".jpg", "image/jpeg"
    if raw[:8] == b"\x89PNG\r\n\x1a\n":
        return ".png", "image/png"
    if raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return ".webp", "image/webp"
    if raw[:6] in (b"GIF87a", b"GIF89a"):
        return ".gif", "image/gif"
    if raw[:4] == b"%PDF":
        return ".pdf", "application/pdf"
    return None, None


def _tenant_id(conn):
    try:
        for r in conn.execute("PRAGMA database_list").fetchall():
            f = r["file"] or ""
            if f.endswith(".db") and os.path.basename(os.path.dirname(f)) == "tenants":
                return os.path.splitext(os.path.basename(f))[0]
    except Exception:
        pass
    return ""


def _upload_dir(conn=None):
    cid = _tenant_id(conn) if conn is not None else ""
    return os.path.join(UPLOAD_DIR, cid) if cid else UPLOAD_DIR


def _photo_path(fname, conn=None):
    p = os.path.join(_upload_dir(conn), fname)
    if not os.path.isfile(p) and _tenant_id(conn) == "co_default":
        legacy = os.path.join(UPLOAD_DIR, fname)
        if os.path.isfile(legacy):
            return legacy
    return p


def save_photo(data_url, conn=None):
    m = re.match(r"^data:([^;,]+);base64,(.*)$", str(data_url or ""), re.S)
    if not m:
        raise ValueError("foto invalida")
    mime_declared = m.group(1).lower()
    try:
        raw = base64.b64decode(m.group(2), validate=True)
    except Exception:
        raise ValueError("foto invalida")
    if not raw or len(raw) > MAX_PHOTO_BYTES:
        raise ValueError("la foto debe pesar menos de 8 MB")
    ext, mime = detect_photo(raw)
    if not ext or mime != mime_declared:
        raise ValueError("formato de foto no soportado (usa JPG, PNG, WebP o PDF)")
    updir = _upload_dir(conn)
    os.makedirs(updir, exist_ok=True)
    fname = secrets.token_hex(16) + ext
    with open(os.path.join(updir, fname), "wb") as f:
        f.write(raw)
    return fname


def delete_photo_file(fname, conn=None):
    if fname and PHOTO_FILE_RE.match(fname):
        for p in (_photo_path(fname, conn), os.path.join(_upload_dir(conn), fname)):
            try:
                os.unlink(p)
            except OSError:
                pass


def resolve_photos(items, existing, conn=None):
    if not isinstance(items, list):
        raise ValueError("fotos invalidas")
    if len(items) > MAX_PHOTOS_PER_EXPENSE:
        raise ValueError("maximo %d fotos por gasto" % MAX_PHOTOS_PER_EXPENSE)
    final, written = [], []
    try:
        for it in items:
            if isinstance(it, dict) and it.get("filename"):
                fn = str(it["filename"])
                if fn not in existing:
                    raise ValueError("una foto indicada no pertenece a este gasto")
                final.append(fn)
            else:
                fn = save_photo(it.get("data") if isinstance(it, dict) else it, conn)
                written.append(fn)
                final.append(fn)
    except ValueError:
        for fn in written:
            delete_photo_file(fn, conn)
        raise
    seen, uniq = set(), []
    for fn in final:
        if fn not in seen:
            seen.add(fn)
            uniq.append(fn)
    return uniq


def public_expense(row, photos=None):
    if photos is None:
        photos = [row["photo"]] if row["photo"] else []
    first = photos[0] if photos else ""
    return {
        "id": row["id"], "date": row["date"], "description": row["description"],
        "amount_cents": row["amount_cents"], "amount": row["amount_cents"] / 100,
        "category": row["category"], "vendor": row["vendor"], "notes": row["notes"],
        "photo_url": ("/erp/api/modules/gastos/photos/" + first) if first else "",
        "photo_is_pdf": first.endswith(".pdf"),
        "photos": [{"filename": fn, "url": "/erp/api/modules/gastos/photos/" + fn, "is_pdf": fn.endswith(".pdf")} for fn in photos],
        "photo_count": len(photos), "report_id": row["report_id"], "created_by": row["created_by"],
        "contact_id": (row["contact_id"] or "") if "contact_id" in row.keys() else "",
        "created_at": row["created_at"], "updated_at": row["updated_at"],
    }


def expenses_public(conn, rows):
    if not rows:
        return []
    ids = [r["id"] for r in rows]
    by = {i: [] for i in ids}
    for eid, fn in conn.execute(
            "SELECT expense_id, filename FROM exp_photos WHERE expense_id IN (%s) ORDER BY expense_id, ord"
            % ",".join("?" * len(ids)), ids).fetchall():
        by[eid].append(fn)
    return [public_expense(r, by.get(r["id"]) or ([r["photo"]] if r["photo"] else [])) for r in rows]


def expense_photos(conn, eid):
    names = [r["filename"] for r in conn.execute(
        "SELECT filename FROM exp_photos WHERE expense_id=? ORDER BY ord", (eid,)).fetchall()]
    if not names:
        row = conn.execute("SELECT photo FROM exp_expenses WHERE id=?", (eid,)).fetchone()
        if row and row["photo"]:
            names = [row["photo"]]
    return names


def public_report(row):
    return {"id": row["id"], "title": row["title"], "notes": row["notes"], "status": row["status"],
            "period_start": row["period_start"], "period_end": row["period_end"],
            "submitted_at": row["submitted_at"], "paid_at": row["paid_at"], "paid_note": row["paid_note"],
            "paid_cents": row["paid_cents"] or 0,
            "remaining_cents": max(0, (row["total"] or 0) - (row["paid_cents"] or 0)),
            "created_by": row["created_by"], "created_at": row["created_at"], "updated_at": row["updated_at"],
            "expense_count": row["cnt"], "total_cents": row["total"] or 0}


def sync_paid(conn, report_id):
    if not report_id:
        return
    row = conn.execute("SELECT status, paid_at, paid_note FROM exp_reports WHERE id=?", (report_id,)).fetchone()
    if not row:
        return
    total = conn.execute("SELECT COALESCE(SUM(amount_cents),0) t FROM exp_expenses WHERE report_id=?",
                         (report_id,)).fetchone()["t"]
    paid = conn.execute("SELECT COALESCE(SUM(amount_cents),0) t FROM exp_payments WHERE report_id=?",
                        (report_id,)).fetchone()["t"]
    last = conn.execute("SELECT paid_at, note FROM exp_payments WHERE report_id=? ORDER BY paid_at DESC, created_at DESC LIMIT 1",
                        (report_id,)).fetchone()
    ts = now_iso()
    if paid > 0 and total > 0 and paid >= total:
        conn.execute("UPDATE exp_reports SET paid_cents=?, status='paid', paid_at=?, paid_note=?, updated_at=? WHERE id=?",
                     (paid, (last["paid_at"] if last else "") or row["paid_at"] or ts[:10],
                      last["note"] if last else row["paid_note"], ts, report_id))
    elif row["status"] == "paid":
        conn.execute("UPDATE exp_reports SET paid_cents=?, status='submitted', paid_at='', paid_note='', updated_at=? WHERE id=?",
                     (paid, ts, report_id))
    else:
        conn.execute("UPDATE exp_reports SET paid_cents=? WHERE id=?", (paid, report_id))


def parse_expense_fields(data):
    date_s = clean_str(data.get("date"), 10)
    desc = clean_str(data.get("description"), 200)
    cents = money_cents(data, "amount_cents", "amount")
    if not valid_date(date_s):
        return None, "fecha invalida"
    if not desc:
        return None, "descripcion requerida"
    if cents is None or cents <= 0:
        return None, "monto invalido"
    return (date_s, desc, cents, clean_str(data.get("category"), 60),
            clean_str(data.get("vendor"), 120), clean_str(data.get("notes"), 1000)), None


def report_text(row, exps, currency):
    def mn(c):
        return "%s %s" % (currency, format(c / 100, ",.2f"))
    label = {"draft": "Borrador", "submitted": "Enviado", "paid": "Pagado"}.get(row["status"], row["status"])
    if (row["paid_cents"] or 0) and row["status"] != "paid":
        label += " (pagado parcial)"
    lines = ["Reporte de gastos reembolsables"]
    if row["title"]:
        lines.append(str(row["title"]))
    if row["period_start"] and row["period_end"]:
        lines.append("Periodo: %s al %s" % (dmy(row["period_start"]), dmy(row["period_end"])))
    lines.append("Estado: " + label)
    lines.append("")
    for e in exps:
        # Orden pedido para WhatsApp/copiar texto: monto - descripcion, lugar - fecha (sin notas)
        line = "• %s - %s" % (mn(e["amount_cents"]), e["description"])
        if e["vendor"]:
            line += ", " + e["vendor"]
        line += " - " + dmy(e["date"])
        lines.append(line)
    lines.append("")
    lines.append("Total: %s (%d gastos)" % (mn(row["total"]), len(exps)))
    if row["paid_cents"]:
        lines.append("Pagado: %s de %s" % (mn(row["paid_cents"]), mn(row["total"])))
    if row["paid_at"]:
        extra = (" · " + row["paid_note"]) if row["paid_note"] else ""
        lines.append("Pagado el %s%s" % (dmy(row["paid_at"]), extra))
    return "\n".join(lines)


def report_csv(row, exps, currency):
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Reporte de gastos reembolsables"])
    w.writerow(["Titulo", row["title"]])
    w.writerow(["Estado", {"draft": "Borrador", "submitted": "Enviado", "paid": "Pagado"}.get(row["status"], row["status"])])
    if row["period_start"] or row["period_end"]:
        w.writerow(["Periodo", "%s a %s" % (row["period_start"], row["period_end"])])
    if row["paid_at"]:
        w.writerow(["Pagado el", row["paid_at"]])
    if row["paid_cents"]:
        w.writerow(["Pagado (%s)" % currency, "%.2f" % (row["paid_cents"] / 100)])
        w.writerow(["Pendiente (%s)" % currency, "%.2f" % (max(0, row["total"] - row["paid_cents"]) / 100)])
    w.writerow([])
    w.writerow(["Fecha", "Descripcion", "Lugar", "Nota", "Monto (%s)" % currency])
    for e in exps:
        w.writerow([e["date"], e["description"], e["vendor"], e["notes"], "%.2f" % (e["amount_cents"] / 100)])
    w.writerow(["", "", "", "TOTAL", "%.2f" % (row["total"] / 100)])
    return buf.getvalue().encode("utf-8-sig")


# ---- PDF del reporte (minimo, sin dependencias; mismo que la app original) ----
def _pdf_esc(s):
    return str(s).replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _pdf_txt(s):
    return _pdf_esc(s).encode("latin-1", "replace")


def _jpeg_size(raw):
    """Dimensiones de un JPEG (SOF0/SOF2): (ancho, alto, componentes)."""
    import struct
    i = 2
    while i < len(raw) - 8:
        if raw[i] != 0xFF:
            i += 1
            continue
        marker = raw[i + 1]
        if marker in (0xC0, 0xC2):
            h, w = struct.unpack(">HH", raw[i + 5:i + 9])
            return w, h, raw[i + 9]
        if marker in (0xD8, 0xD9) or (0xD0 <= marker <= 0xD7) or marker == 0x01:
            i += 2
        else:
            i += 2 + struct.unpack(">H", raw[i + 2:i + 4])[0]
    raise ValueError("JPEG sin SOF")


def _pdf_assemble(pages_content, extra_objs=(), first_res=""):
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        None,
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier-Bold >>",
    ]
    kids = []
    for i, content in enumerate(pages_content):
        d_no = 7 + i * 2
        c_no = 8 + i * 2
        kids.append("%d 0 R" % d_no)
        objs.append(("<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
                     "/Resources << /Font << /F1 3 0 R /F2 4 0 R /F3 5 0 R /F4 6 0 R >>%s >> "
                     "/Contents %d 0 R >>" % (first_res if i == 0 else "", c_no)).encode("latin-1"))
        objs.append(("<< /Length %d >>\nstream\n" % len(content)).encode("latin-1") + content + b"endstream")
    objs[1] = ("<< /Type /Pages /Kids [%s] /Count %d >>" % (" ".join(kids), len(pages_content))).encode("latin-1")
    objs.extend(extra_objs)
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


def _wrap_text(s, maxchars):
    s = " ".join(str(s or "").split())
    if not s:
        return [""]
    lines, cur = [], ""
    for word in s.split(" "):
        while len(word) > maxchars:
            if cur:
                lines.append(cur)
                cur = ""
            lines.append(word[:maxchars])
            word = word[maxchars:]
        if not cur:
            cur = word
        elif len(cur) + 1 + len(word) <= maxchars:
            cur += " " + word
        else:
            lines.append(cur)
            cur = word
    if cur:
        lines.append(cur)
    return lines or [""]


def build_report_pdf(report, expenses, currency, logo_bytes=None):
    ML, MR, TOP, BOTTOM = 40, 40, 752, 48
    RIGHT = 612 - MR
    X_FECHA, X_DESC, X_LUGAR = ML, 118, 370
    # Logo del nucleo (JPEG): se dibuja arriba a la izquierda de la pag. 1
    img_obj = None
    if logo_bytes:
        try:
            w, h, ncomp = _jpeg_size(logo_bytes)
            dw, dh = 152.0, 152.0 * h / w
            if dh > 64:
                dh, dw = 64.0, 64.0 * w / h
            img_obj = (logo_bytes, w, h, ncomp, dw, dh)
        except Exception:
            img_obj = None
    HEADER_FIRST, HEADER_REST = (88 + (img_obj[5] + 14 if img_obj else 0), 36)
    STATUS_LABEL = {"draft": "Borrador", "submitted": "Enviado", "paid": "Pagado"}

    def money(cents):
        return "%s %s" % (currency, format(cents / 100, ",.2f"))

    def text_op(x, y, font, size, s):
        return b"BT /%s %.1f Tf 1 0 0 1 %.1f %.1f Tm (%s) Tj ET\n" % (font, size, x, y, _pdf_txt(s))

    def right_op(x_right, y, font, size, s):
        return text_op(x_right - len(str(s)) * size * 0.6, y, font, size, s)

    def line_op(y):
        return b"%.1f %.1f m %.1f %.1f l S\n" % (ML, y, RIGHT, y)

    prepared = []
    for e in expenses:
        desc_lines = _wrap_text(e["description"], 50)
        lugar_lines = _wrap_text(e["vendor"], 25)
        n = max(len(desc_lines), len(lugar_lines), 1)
        prepared.append((dmy(e["date"]), desc_lines, lugar_lines, money(e["amount_cents"]), n * 12.5 + 6))
    note_lines = _wrap_text(report["notes"], 95) if report["notes"] else []
    total_h = 34 + (len(note_lines) * 12.5 + 6 if note_lines else 0)
    pages, cur, used = [], [], 0
    avail = TOP - HEADER_FIRST - BOTTOM
    for row in prepared:
        if cur and used + row[4] > avail:
            pages.append(cur)
            cur, used = [], 0
            avail = TOP - HEADER_REST - BOTTOM
        cur.append(row)
        used += row[4]
    last_avail = (TOP - HEADER_FIRST - BOTTOM) if len(pages) == 0 else (TOP - HEADER_REST - BOTTOM)
    if used + total_h > last_avail:
        if cur:
            pages.append(cur)
        pages.append([])
    else:
        pages.append(cur)
    title = str(report["title"] or "Reporte de gastos")
    if len(title) > 48:
        title = title[:45] + "..."
    if report["period_start"] and report["period_end"]:
        period_s = "Periodo: %s al %s" % (dmy(report["period_start"]), dmy(report["period_end"]))
    elif report["period_start"] or report["period_end"]:
        period_s = "Periodo: " + dmy(report["period_start"] or report["period_end"])
    else:
        period_s = "Reporte de gastos reembolsables"
    status_s = "Estado: " + STATUS_LABEL.get(report["status"], report["status"])
    if report["status"] == "paid" and report["paid_at"]:
        status_s += " · Pagado el " + dmy(report["paid_at"])
        if report["paid_note"]:
            status_s += " · " + str(report["paid_note"])[:60]
    elif "paid_cents" in report.keys() and report["paid_cents"]:
        status_s = "Estado: Pagado parcial (%s de %s)" % (money(report["paid_cents"]), money(report["total"]))
    pages_content = []
    for pi, page_rows in enumerate(pages):
        c = b""
        y = TOP
        if pi == 0:
            if img_obj:
                _raw, _w, _h, _nc, dw, dh = img_obj
                y -= dh
                c += b"q %.2f 0 0 %.2f %.2f %.2f cm /Im0 Do Q\n" % (dw, dh, ML, y)
                y -= 14
            y -= 16
            c += text_op(ML, y, b"F2", 16, title)
            y -= 18
            c += b"0.3 g\n" + text_op(ML, y, b"F1", 9.5, period_s) + b"0 g\n"
            y -= 13
            c += b"0.3 g\n" + text_op(ML, y, b"F1", 9.5, status_s) + b"0 g\n"
            y -= 10
            c += line_op(y)
            y -= 15
        else:
            y -= 14
        c += text_op(X_FECHA, y, b"F2", 9, "FECHA")
        c += text_op(X_DESC, y, b"F2", 9, "DESCRIPCION")
        c += text_op(X_LUGAR, y, b"F2", 9, "LUGAR")
        c += right_op(RIGHT, y, b"F4", 9, "MONTO")
        y -= 5
        c += line_op(y)
        for fecha, desc_lines, lugar_lines, amount, h in page_rows:
            y -= 11
            c += text_op(X_FECHA, y, b"F1", 9, fecha)
            for i, dl in enumerate(desc_lines):
                c += text_op(X_DESC, y - i * 12.5, b"F1", 9, dl)
            for i, ll in enumerate(lugar_lines):
                c += text_op(X_LUGAR, y - i * 12.5, b"F1", 9, ll)
            c += right_op(RIGHT, y, b"F3", 9, amount)
            y -= (h - 11)
        if pi == len(pages) - 1:
            y -= 6
            c += line_op(y)
            y -= 16
            c += text_op(ML, y, b"F2", 11, "TOTAL")
            c += right_op(RIGHT, y, b"F4", 11, money(report["total"]))
            for nl in note_lines:
                y -= 12.5
                c += text_op(ML, y, b"F1", 9, nl)
        c += text_op(ML, 28, b"F1", 7.5, "Pag. %d de %d" % (pi + 1, len(pages)))
        pages_content.append(c)
    extra_objs, first_res = [], ""
    if img_obj:
        raw, w, h, ncomp, dw, dh = img_obj
        img_no = 7 + 2 * len(pages_content)
        first_res = " /XObject << /Im0 %d 0 R >>" % img_no
        cs = b"/DeviceRGB" if ncomp >= 3 else b"/DeviceGray"
        extra_objs.append(b"<< /Type /XObject /Subtype /Image /Width %d /Height %d /ColorSpace %s /BitsPerComponent 8 /Filter /DCTDecode /Length %d >>\nstream\n"
                          % (w, h, cs, len(raw)) + raw + b"\nendstream")
    return _pdf_assemble(pages_content, extra_objs, first_res)


def summary_data(conn):
    un = conn.execute("SELECT COUNT(*) c, COALESCE(SUM(amount_cents),0) t FROM exp_expenses WHERE report_id IS NULL").fetchone()
    out = {"unassigned_cents": un["t"], "unassigned_count": un["c"],
           "draft_cents": 0, "submitted_cents": 0, "paid_cents": 0,
           "submitted_reports": 0, "draft_reports": 0, "paid_reports": 0}
    for r in conn.execute(REPORT_SELECT + " GROUP BY r.id").fetchall():
        if r["status"] in ("draft", "submitted", "paid"):
            out[r["status"] + "_cents"] += r["total"] or 0
            out[r["status"] + "_reports"] += 1
    return out


def dashboard(conn, ctx):
    """Aporte al Home del ERP: insignia (por reportar) y linea de estado."""
    s = summary_data(conn)
    cur = ctx.setting(conn, "currency", "RD$")
    return {"badge": s["unassigned_count"],
            "sub": "Por reportar %s %s" % (cur, format(s["unassigned_cents"] / 100, ",.2f"))}


# ---- rutas (funcion(h, match, query)) ----
def get_summary(h, m, q):
    if not h.require_auth():
        return
    conn = h.db()
    try:
        h.json(summary_data(conn))
    finally:
        conn.close()


def get_vendors(h, m, q):
    if not h.require_auth():
        return
    conn = h.db()
    try:
        rows = conn.execute("SELECT DISTINCT vendor FROM exp_expenses WHERE vendor<>'' ORDER BY vendor COLLATE NOCASE").fetchall()
        by_lower = {r["vendor"].lower(): r["vendor"] for r in rows}
        contacts = []
        if _has_table(conn, "contacts"):
            contacts = [{"id": r["id"], "name": r["name"]} for r in conn.execute(
                "SELECT c.id, c.name FROM contacts c WHERE c.active=1 AND EXISTS "
                "(SELECT 1 FROM contact_roles cr WHERE cr.contact_id=c.id AND cr.role='proveedor') "
                "ORDER BY c.name COLLATE NOCASE").fetchall()]
            for c in contacts:
                by_lower[c["name"].lower()] = c["name"]
        h.json({"vendors": sorted(by_lower.values(), key=lambda x: x.lower()), "contacts": contacts})
    finally:
        conn.close()


def get_photo(h, m, q):
    if not h.require_auth():
        return
    fname = m.group(1)
    if not PHOTO_FILE_RE.match(fname):
        h.json({"error": "foto no encontrada"}, 404)
        return
    conn = h.db()
    try:
        owned = conn.execute("SELECT 1 FROM exp_photos WHERE filename=? UNION SELECT 1 FROM exp_expenses WHERE photo=? LIMIT 1",
                             (fname, fname)).fetchone()
        if not owned:
            h.json({"error": "foto no encontrada"}, 404)
            return
        fpath = _photo_path(fname, conn)
        if not os.path.isfile(fpath):
            h.json({"error": "foto no encontrada"}, 404)
            return
        h.serve_photo(fpath, PHOTO_MIME.get(os.path.splitext(fname)[1], "application/octet-stream"))
    finally:
        conn.close()


def get_expenses(h, m, q):
    if not h.require_auth():
        return
    scope = (q.get("scope") or ["unassigned"])[0]
    month = (q.get("month") or [""])[0]
    report_id = (q.get("report_id") or [""])[0]
    search = (q.get("q") or [""])[0].strip()
    where, params = [], []
    if report_id:
        where.append("report_id=?"); params.append(report_id)
    elif scope == "unassigned":
        where.append("report_id IS NULL")
    if month and MONTH_RE.match(month):
        where.append("date LIKE ?"); params.append(month + "-%")
    if search:
        where.append("(description LIKE ? OR vendor LIKE ? OR notes LIKE ?)")
        params += ["%" + search + "%"] * 3
    sql = "SELECT * FROM exp_expenses"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY date DESC, created_at DESC"
    conn = h.db()
    try:
        exps = expenses_public(conn, conn.execute(sql, params).fetchall())
        h.json({"expenses": exps, "count": len(exps),
                "total_cents": sum(e["amount_cents"] for e in exps)})
    finally:
        conn.close()


def post_expense(h, m, q):
    user = h.require_auth()
    if not user:
        return
    data = h.body(36 * 1024 * 1024)
    if data is None:
        return h.json({"error": "datos invalidos"}, 400)
    parsed, err = parse_expense_fields(data)
    if err:
        return h.json({"error": err}, 400)
    date_s, desc, cents, cat, vendor, notes = parsed
    client_id = clean_str(data.get("client_id"), 64)
    conn = h.db()
    try:
        contact_id, vendor, _cerr = _resolve_contact_vendor(conn, data, vendor)
        if _cerr:
            return h.json({"error": _cerr}, 400)
        if client_id:
            dup = conn.execute("SELECT * FROM exp_expenses WHERE client_id=?", (client_id,)).fetchone()
            if dup:
                return h.json({"expense": expenses_public(conn, [dup])[0], "deduped": True})
        items = data.get("photos") or data.get("photos_data") or ([data["photo_data"]] if data.get("photo_data") else [])
        try:
            names = resolve_photos(items, [], conn)
        except ValueError as e:
            return h.json({"error": str(e)}, 400)
        eid, ts = new_id("e_"), now_iso()
        conn.execute("""INSERT INTO exp_expenses (id,date,description,amount_cents,category,vendor,notes,photo,contact_id,report_id,created_by,client_id,created_at,updated_at)
            VALUES (?,?,?,?,?,?,?,?,?,NULL,?,?,?,?)""",
                     (eid, date_s, desc, cents, cat, vendor, notes, names[0] if names else "", contact_id or None, user["id"], client_id, ts, ts))
        conn.executemany("INSERT INTO exp_photos (expense_id,filename,ord) VALUES (?,?,?)",
                         [(eid, fn, i) for i, fn in enumerate(names)])
        conn.commit()
        row = conn.execute("SELECT * FROM exp_expenses WHERE id=?", (eid,)).fetchone()
        h.audit("gastos.expense_create", row["id"], {"amount_cents": row["amount_cents"], "date": row["date"]})
        h.json({"expense": expenses_public(conn, [row])[0]}, 201)
    finally:
        conn.close()


def patch_expense(h, m, q):
    if not h.require_auth():
        return
    data = h.body(36 * 1024 * 1024)
    if data is None:
        return h.json({"error": "datos invalidos"}, 400)
    parsed, err = parse_expense_fields(data)
    if err:
        return h.json({"error": err}, 400)
    date_s, desc, cents, cat, vendor, notes = parsed
    conn = h.db()
    try:
        row = conn.execute("SELECT * FROM exp_expenses WHERE id=?", (m.group(1),)).fetchone()
        if not row:
            return h.json({"error": "gasto no encontrado"}, 404)
        if row["report_id"]:
            rep = conn.execute("SELECT status FROM exp_reports WHERE id=?", (row["report_id"],)).fetchone()
            if rep and rep["status"] == "paid":
                return h.json({"error": "gasto en reporte pagado"}, 400)
        old = expense_photos(conn, row["id"])
        if "photos" in data or data.get("photos_data") is not None or data.get("photo_data"):
            items = data.get("photos") if "photos" in data else (data.get("photos_data") or [data.get("photo_data")])
            try:
                names = resolve_photos(items, old, conn)
            except ValueError as e:
                return h.json({"error": str(e)}, 400)
            for fn in old:
                if fn not in names:
                    delete_photo_file(fn, conn)
            conn.execute("DELETE FROM exp_photos WHERE expense_id=?", (row["id"],))
            conn.executemany("INSERT INTO exp_photos (expense_id,filename,ord) VALUES (?,?,?)",
                             [(row["id"], fn, i) for i, fn in enumerate(names)])
            first = names[0] if names else ""
        else:
            first = row["photo"]
        contact_id, vendor, _cerr = _resolve_contact_vendor(conn, data, vendor)
        if _cerr:
            return h.json({"error": _cerr}, 400)
        conn.execute("""UPDATE exp_expenses SET date=?, description=?, amount_cents=?, category=?, vendor=?, notes=?, photo=?, contact_id=?, updated_at=? WHERE id=?""",
                     (date_s, desc, cents, cat, vendor, notes, first, contact_id or None, now_iso(), row["id"]))
        conn.commit()
        r2 = conn.execute("SELECT * FROM exp_expenses WHERE id=?", (row["id"],)).fetchone()
        h.audit("gastos.expense_update", r2["id"], {"amount_cents": r2["amount_cents"]})
        h.json({"expense": expenses_public(conn, [r2])[0]})
    finally:
        conn.close()


def delete_expense(h, m, q):
    if not h.require_admin():
        return
    conn = h.db()
    try:
        row = conn.execute("SELECT * FROM exp_expenses WHERE id=?", (m.group(1),)).fetchone()
        if not row:
            return h.json({"error": "gasto no encontrado"}, 404)
        if row["report_id"]:
            rep = conn.execute("SELECT status FROM exp_reports WHERE id=?", (row["report_id"],)).fetchone()
            if rep and rep["status"] == "paid":
                return h.json({"error": "gasto en reporte pagado"}, 400)
        for fn in expense_photos(conn, row["id"]):
            delete_photo_file(fn, conn)
        rid = row["report_id"]
        conn.execute("DELETE FROM exp_expenses WHERE id=?", (row["id"],))
        if rid:
            sync_paid(conn, rid)
        conn.commit()
        h.audit("gastos.expense_delete", m.group(1))
        h.json({"ok": True})
    finally:
        conn.close()


def get_reports(h, m, q):
    if not h.require_auth():
        return
    conn = h.db()
    try:
        rows = conn.execute(REPORT_SELECT + " GROUP BY r.id ORDER BY r.created_at DESC").fetchall()
        h.json({"reports": [public_report(r) for r in rows]})
    finally:
        conn.close()


def post_report(h, m, q):
    user = h.require_auth()
    if not user:
        return
    data = h.body()
    if data is None:
        return h.json({"error": "datos invalidos"}, 400)
    ps = clean_str(data.get("period_start"), 10)
    pe = clean_str(data.get("period_end"), 10)
    if (ps and not valid_date(ps)) or (pe and not valid_date(pe)) or (ps and pe and pe < ps):
        return h.json({"error": "periodo invalido"}, 400)
    ids = data.get("expense_ids") or []
    if not isinstance(ids, list) or not ids:
        return h.json({"error": "selecciona al menos un gasto"}, 400)
    conn = h.db()
    try:
        ph = ",".join("?" * len(ids))
        rows = conn.execute("SELECT id FROM exp_expenses WHERE id IN (%s) AND report_id IS NULL" % ph, ids).fetchall()
        if len(rows) != len(set(ids)):
            return h.json({"error": "algun gasto ya pertenece a un reporte o no existe"}, 400)
        rid, ts = new_id("r_"), now_iso()
        conn.execute("INSERT INTO exp_reports (id,title,notes,status,period_start,period_end,created_by,created_at,updated_at) VALUES (?,?,?,'draft',?,?,?, ?,?)",
                     (rid, clean_str(data.get("title"), 120) or "Reporte de gastos", clean_str(data.get("notes"), 1000), ps, pe, user["id"], ts, ts))
        conn.execute("UPDATE exp_expenses SET report_id=?, updated_at=? WHERE id IN (%s)" % ph, [rid, ts] + list(ids))
        conn.commit()
        row = conn.execute(REPORT_SELECT + " WHERE r.id=? GROUP BY r.id", (rid,)).fetchone()
        h.audit("gastos.report_create", row["id"], {"title": row["title"]})
        h.json({"report": public_report(row)}, 201)
    finally:
        conn.close()


def _report_row_or_404(h, conn, rid):
    row = conn.execute(REPORT_SELECT + " WHERE r.id=? GROUP BY r.id", (rid,)).fetchone()
    if not row:
        h.json({"error": "reporte no encontrado"}, 404)
    return row


def get_report(h, m, q):
    if not h.require_auth():
        return
    conn = h.db()
    try:
        row = _report_row_or_404(h, conn, m.group(1))
        if not row:
            return
        exps = conn.execute("SELECT * FROM exp_expenses WHERE report_id=? ORDER BY date ASC, created_at ASC", (row["id"],)).fetchall()
        rep = public_report(row)
        rep["expenses"] = expenses_public(conn, exps)
        rep["payments"] = [{"id": p["id"], "amount_cents": p["amount_cents"], "amount": p["amount_cents"] / 100,
                            "paid_at": p["paid_at"], "note": p["note"], "created_at": p["created_at"]}
                           for p in conn.execute("SELECT * FROM exp_payments WHERE report_id=? ORDER BY paid_at ASC, created_at ASC", (row["id"],)).fetchall()]
        rep["text"] = report_text(row, exps, h.setting(conn, "currency", "RD$"))
        h.json({"report": rep})
    finally:
        conn.close()


def get_report_export(h, m, q):
    if not h.require_admin():
        return
    conn = h.db()
    try:
        row = _report_row_or_404(h, conn, m.group(1))
        if not row:
            return
        exps = conn.execute("SELECT * FROM exp_expenses WHERE report_id=? ORDER BY date ASC, created_at ASC", (row["id"],)).fetchall()
        cur = h.setting(conn, "currency", "RD$")
        base = re.sub(r"[^A-Za-z0-9]+", "_", row["title"] or "gastos")[:40]
        if m.group(2) == "csv":
            h.audit("gastos.export_csv", row["id"])
            h.send_bytes(report_csv(row, exps, cur), "text/csv; charset=utf-8", "reporte_%s.csv" % base)
        else:
            h.audit("gastos.export_txt", row["id"])
            h.send_bytes(report_text(row, exps, cur).encode("utf-8"), "text/plain; charset=utf-8", "reporte_%s.txt" % base)
    finally:
        conn.close()


def get_report_pdf(h, m, q):
    if not h.require_admin():
        return
    conn = h.db()
    try:
        row = _report_row_or_404(h, conn, m.group(1))
        if not row:
            return
        exps = conn.execute("SELECT * FROM exp_expenses WHERE report_id=? ORDER BY date ASC, created_at ASC", (row["id"],)).fetchall()
        try:
            pdf = build_report_pdf(row, exps, h.setting(conn, "currency", "RD$"), _logo_bytes(conn))
        except Exception:
            return h.json({"error": "no se pudo generar el PDF"}, 500)
        fname = "reporte_" + re.sub(r"[^A-Za-z0-9]+", "_", row["title"] or "gastos")[:40] + ".pdf"
        h.audit("gastos.export_pdf", row["id"])
        h.send_bytes(pdf, "application/pdf", fname)
    finally:
        conn.close()


def get_report_zip(h, m, q):
    if not h.require_admin():
        return
    conn = h.db()
    try:
        row = _report_row_or_404(h, conn, m.group(1))
        if not row:
            return
        exps = conn.execute("SELECT * FROM exp_expenses WHERE report_id=? ORDER BY date ASC, created_at ASC", (row["id"],)).fetchall()
        currency = h.setting(conn, "currency", "RD$")
        try:
            pdf = build_report_pdf(row, exps, currency, _logo_bytes(conn))
        except Exception:
            return h.json({"error": "no se pudo generar el ZIP"}, 500)
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("reporte.pdf", pdf)
            z.writestr("reporte.csv", report_csv(row, exps, currency))
            z.writestr("reporte.txt", report_text(row, exps, currency))
            n = 0
            for e in exps:
                for fn in expense_photos(conn, e["id"]):
                    if not PHOTO_FILE_RE.match(fn):
                        continue
                    fpath = _photo_path(fn, conn)
                    if os.path.isfile(fpath):
                        n += 1
                        z.write(fpath, "fotos/foto_%03d%s" % (n, os.path.splitext(fn)[1].lower()))
        fname = "reporte_" + re.sub(r"[^A-Za-z0-9]+", "_", row["title"] or "gastos")[:40] + ".zip"
        h.audit("gastos.export_zip", row["id"])
        h.send_bytes(buf.getvalue(), "application/zip", fname)
    finally:
        conn.close()


def post_report_status(h, m, q):
    if not h.require_admin():
        return
    data = h.body()
    if data is None:
        return h.json({"error": "datos invalidos"}, 400)
    if data.get("status") not in STATUSES or data.get("status") == "paid":
        return h.json({"error": "estado invalido (usa /payments para pagar)"}, 400)
    conn = h.db()
    try:
        row = conn.execute("SELECT * FROM exp_reports WHERE id=?", (m.group(1),)).fetchone()
        if not row:
            return h.json({"error": "reporte no encontrado"}, 404)
        ts = now_iso()
        if data["status"] == "submitted":
            conn.execute("UPDATE exp_reports SET status='submitted', submitted_at=?, updated_at=? WHERE id=?", (ts[:10], ts, row["id"]))
        else:
            conn.execute("UPDATE exp_reports SET status='draft', updated_at=? WHERE id=?", (ts, row["id"]))
        conn.commit()
        h.audit("gastos.report_status", row["id"], {"status": data["status"]})
        r2 = conn.execute(REPORT_SELECT + " WHERE r.id=? GROUP BY r.id", (row["id"],)).fetchone()
        h.json({"report": public_report(r2)})
    finally:
        conn.close()


def post_report_payment(h, m, q):
    user = h.require_admin()
    if not user:
        return
    data = h.body()
    if data is None:
        return h.json({"error": "datos invalidos"}, 400)
    cents = money_cents(data, "amount_cents", "amount")
    paid_at = clean_str(data.get("paid_at") or data.get("date"), 10) or now_iso()[:10]
    if cents is None or cents <= 0 or not valid_date(paid_at):
        return h.json({"error": "monto o fecha de pago invalido"}, 400)
    conn = h.db()
    try:
        row = conn.execute("SELECT * FROM exp_reports WHERE id=?", (m.group(1),)).fetchone()
        if not row:
            return h.json({"error": "reporte no encontrado"}, 404)
        conn.execute("INSERT INTO exp_payments (id,report_id,amount_cents,paid_at,note,created_by,created_at) VALUES (?,?,?,?,?,?,?)",
                     (new_id("p_"), row["id"], cents, paid_at, clean_str(data.get("note"), 300), user["id"], now_iso()))
        sync_paid(conn, row["id"])
        conn.commit()
        h.audit("gastos.report_payment", row["id"], {"amount_cents": cents, "paid_at": paid_at})
        r2 = conn.execute(REPORT_SELECT + " WHERE r.id=? GROUP BY r.id", (row["id"],)).fetchone()
        h.json({"report": public_report(r2)}, 201)
    finally:
        conn.close()


def _editable_report(h, conn, rid):
    row = conn.execute("SELECT * FROM exp_reports WHERE id=?", (rid,)).fetchone()
    if not row:
        h.json({"error": "reporte no encontrado"}, 404)
        return None
    if row["status"] == "paid":
        h.json({"error": "reporte pagado: vuelve a borrador para editarlo"}, 400)
        return None
    return row


def post_report_add(h, m, q):
    if not h.require_auth():
        return
    data = h.body()
    if data is None:
        return h.json({"error": "datos invalidos"}, 400)
    ids = data.get("expense_ids") or []
    if not isinstance(ids, list) or not ids:
        return h.json({"error": "selecciona al menos un gasto"}, 400)
    conn = h.db()
    try:
        row = _editable_report(h, conn, m.group(1))
        if not row:
            return
        ph = ",".join("?" * len(ids))
        avail = conn.execute("SELECT COUNT(*) c FROM exp_expenses WHERE id IN (%s) AND report_id IS NULL" % ph, ids).fetchone()["c"]
        if avail != len(set(ids)):
            return h.json({"error": "algun gasto ya pertenece a otro reporte"}, 400)
        conn.execute("UPDATE exp_expenses SET report_id=?, updated_at=? WHERE id IN (%s)" % ph, [row["id"], now_iso()] + list(ids))
        conn.commit()
        r2 = conn.execute(REPORT_SELECT + " WHERE r.id=? GROUP BY r.id", (row["id"],)).fetchone()
        h.audit("gastos.report_add_expenses", r2["id"], {"count": len(ids)})
        h.json({"report": public_report(r2)})
    finally:
        conn.close()


def post_report_remove(h, m, q):
    if not h.require_auth():
        return
    data = h.body()
    if data is None:
        return h.json({"error": "datos invalidos"}, 400)
    conn = h.db()
    try:
        row = _editable_report(h, conn, m.group(1))
        if not row:
            return
        conn.execute("UPDATE exp_expenses SET report_id=NULL, updated_at=? WHERE id=? AND report_id=?",
                     (now_iso(), clean_str(data.get("expense_id"), 40), row["id"]))
        conn.commit()
        r2 = conn.execute(REPORT_SELECT + " WHERE r.id=? GROUP BY r.id", (row["id"],)).fetchone()
        h.audit("gastos.report_remove_expense", r2["id"], {"expense_id": data.get("expense_id")})
        h.json({"report": public_report(r2)})
    finally:
        conn.close()


def patch_report(h, m, q):
    if not h.require_auth():
        return
    data = h.body()
    if data is None:
        return h.json({"error": "datos invalidos"}, 400)
    conn = h.db()
    try:
        row = _editable_report(h, conn, m.group(1))
        if not row:
            return
        ps = clean_str(data.get("period_start", row["period_start"]), 10)
        pe = clean_str(data.get("period_end", row["period_end"]), 10)
        if (ps and not valid_date(ps)) or (pe and not valid_date(pe)) or (ps and pe and pe < ps):
            return h.json({"error": "periodo invalido"}, 400)
        conn.execute("UPDATE exp_reports SET title=?, notes=?, period_start=?, period_end=?, updated_at=? WHERE id=?",
                     (clean_str(data.get("title", row["title"]), 120), clean_str(data.get("notes", row["notes"]), 1000), ps, pe, now_iso(), row["id"]))
        conn.commit()
        r2 = conn.execute(REPORT_SELECT + " WHERE r.id=? GROUP BY r.id", (row["id"],)).fetchone()
        h.audit("gastos.report_update", r2["id"])
        h.json({"report": public_report(r2)})
    finally:
        conn.close()


def delete_report(h, m, q):
    if not h.require_admin():
        return
    conn = h.db()
    try:
        row = _editable_report(h, conn, m.group(1))
        if not row:
            return
        conn.execute("UPDATE exp_expenses SET report_id=NULL WHERE report_id=?", (row["id"],))
        conn.execute("DELETE FROM exp_reports WHERE id=?", (row["id"],))
        conn.commit()
        h.audit("gastos.report_delete", row["id"])
        h.json({"ok": True})
    finally:
        conn.close()


def delete_payment(h, m, q):
    if not h.require_admin():
        return
    conn = h.db()
    try:
        conn.execute("DELETE FROM exp_payments WHERE id=? AND report_id=?", (m.group(2), m.group(1)))
        sync_paid(conn, m.group(1))
        conn.commit()
        h.audit("gastos.payment_delete", m.group(1), {"payment_id": m.group(2)})
        h.json({"ok": True})
    finally:
        conn.close()


API = "/api/modules/gastos"
ROUTES = [
    ("GET", r"^/api/modules/gastos/summary$", get_summary),
    ("GET", r"^/api/modules/gastos/vendors$", get_vendors),
    ("GET", r"^/api/modules/gastos/photos/([A-Za-z0-9.]+)$", get_photo),
    ("GET", r"^/api/modules/gastos/expenses$", get_expenses),
    ("POST", r"^/api/modules/gastos/expenses$", post_expense),
    ("PATCH", r"^/api/modules/gastos/expenses/([A-Za-z0-9_]+)$", patch_expense),
    ("DELETE", r"^/api/modules/gastos/expenses/([A-Za-z0-9_]+)$", delete_expense),
    ("GET", r"^/api/modules/gastos/reports$", get_reports),
    ("POST", r"^/api/modules/gastos/reports$", post_report),
    ("GET", r"^/api/modules/gastos/reports/([A-Za-z0-9_]+)$", get_report),
    ("PATCH", r"^/api/modules/gastos/reports/([A-Za-z0-9_]+)$", patch_report),
    ("DELETE", r"^/api/modules/gastos/reports/([A-Za-z0-9_]+)$", delete_report),
    ("GET", r"^/api/modules/gastos/reports/([A-Za-z0-9_]+)/(csv|txt)$", get_report_export),
    ("GET", r"^/api/modules/gastos/reports/([A-Za-z0-9_]+)/pdf$", get_report_pdf),
    ("GET", r"^/api/modules/gastos/reports/([A-Za-z0-9_]+)/zip$", get_report_zip),
    ("POST", r"^/api/modules/gastos/reports/([A-Za-z0-9_]+)/status$", post_report_status),
    ("POST", r"^/api/modules/gastos/reports/([A-Za-z0-9_]+)/payments$", post_report_payment),
    ("POST", r"^/api/modules/gastos/reports/([A-Za-z0-9_]+)/add-expenses$", post_report_add),
    ("POST", r"^/api/modules/gastos/reports/([A-Za-z0-9_]+)/remove-expense$", post_report_remove),
    ("DELETE", r"^/api/modules/gastos/reports/([A-Za-z0-9_]+)/payments/([A-Za-z0-9_]+)$", delete_payment),
]


_CTX = [None]


def _logo_bytes(conn):
    try:
        return _CTX[0].logo_bytes(conn) if _CTX[0] else None
    except Exception:
        return None


def _fmt_money(ctx, conn, cents):
    cur = ctx.setting(conn, "currency", "RD$") if ctx else "RD$"
    return "%s %s" % (cur, format((cents or 0) / 100, ",.2f"))


def tool_resumen(ctx, conn, user, args):
    s = summary_data(conn)
    return {
        "por_reportar": _fmt_money(ctx, conn, s["unassigned_cents"]), "gastos_por_reportar": s["unassigned_count"],
        "por_cobrar": _fmt_money(ctx, conn, s["submitted_cents"]), "reportes_enviados": s["submitted_reports"],
        "en_borrador": _fmt_money(ctx, conn, s["draft_cents"]), "ya_pagado": _fmt_money(ctx, conn, s["paid_cents"]),
    }


def tool_recientes(ctx, conn, user, args):
    try:
        limite = int((args or {}).get("limite") or 5)
    except (TypeError, ValueError):
        limite = 5
    limite = max(1, min(20, limite))
    rows = conn.execute("SELECT * FROM exp_expenses ORDER BY date DESC, created_at DESC LIMIT ?", (limite,)).fetchall()
    return {"gastos": [{"fecha": r["date"], "descripcion": r["description"],
                         "monto": _fmt_money(ctx, conn, r["amount_cents"]), "lugar": r["vendor"],
                         "en_reporte": bool(r["report_id"])} for r in rows]}


def tool_crear(ctx, conn, user, args):
    args = args or {}
    parsed, err = parse_expense_fields({
        "date": args.get("fecha"), "description": args.get("descripcion"),
        "amount": args.get("monto"), "vendor": args.get("lugar") or "", "notes": args.get("nota") or ""})
    if err:
        return {"error": err}
    date_s, desc, cents, cat, vendor, notes = parsed
    eid, ts = new_id("e_"), now_iso()
    conn.execute("""INSERT INTO exp_expenses (id,date,description,amount_cents,category,vendor,notes,photo,report_id,created_by,client_id,created_at,updated_at)
        VALUES (?,?,?,?,?,?,?,?,NULL,?,'',?,?)""",
                 (eid, date_s, desc, cents, cat, vendor, notes, "", user["id"], ts, ts))
    conn.commit()
    return {"ok": True, "id": eid, "descripcion": desc, "monto": _fmt_money(ctx, conn, cents), "fecha": date_s}


TOOLS = [
    {"name": "gastos_resumen", "label": "Resumen de gastos", "description": "Totales de gastos: por reportar, por cobrar, en borrador y pagado. Sin parametros.",
     "parameters": {"type": "object", "properties": {}}, "handler": tool_resumen},
    {"name": "gastos_recientes", "label": "Gastos recientes", "description": "Ultimos gastos registrados (fecha, descripcion, monto, lugar). Parametro opcional limite (1-20).",
     "parameters": {"type": "object", "properties": {"limite": {"type": "integer", "description": "cantidad, por defecto 5"}}},
     "handler": tool_recientes},
    {"name": "gastos_crear", "label": "Crear gasto", "destructive": True,
     "description": "Crea un gasto reembolsable. Requiere fecha (AAAA-MM-DD), descripcion y monto numerico; lugar y nota opcionales.",
     "parameters": {"type": "object", "properties": {
         "fecha": {"type": "string"}, "descripcion": {"type": "string"}, "monto": {"type": "number"},
         "lugar": {"type": "string"}, "nota": {"type": "string"}}, "required": ["fecha", "descripcion", "monto"]},
     "handler": tool_crear},
]


def search(ctx, conn, user, q):
    from urllib.parse import quote as _q
    q = (q or "").strip()
    if not q:
        return []
    items = []
    like = "%" + q + "%"
    for r in conn.execute("SELECT * FROM exp_expenses WHERE description LIKE ? OR vendor LIKE ? ORDER BY date DESC LIMIT 5", (like, like)).fetchall():
        items.append({"title": r["description"],
                      "subtitle": "%s · %s%s" % (dmy(r["date"]), _fmt_money(ctx, conn, r["amount_cents"]), (" · " + r["vendor"]) if r["vendor"] else ""),
                      "icon": "receipt", "url": "/erp/modules/gastos/?accion=buscar&q=" + _q(q)})
    for r in conn.execute("SELECT * FROM exp_reports WHERE title LIKE ? ORDER BY created_at DESC LIMIT 3", (like,)).fetchall():
        items.append({"title": r["title"], "subtitle": "Reporte de gastos", "icon": "file",
                      "url": "/erp/modules/gastos/?accion=reportes"})
    return items


def register(ctx):
    _CTX[0] = ctx
    return {"init_db": init_db, "routes": ROUTES, "dashboard": dashboard, "tools": TOOLS, "search": search,
            "schema_version": 4, "migrations": {2: migrate_v2, 3: migrate_v3, 4: migrate_v4}}
