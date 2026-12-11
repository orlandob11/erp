"""Modulo Gastos (independiente del nucleo ERP).

El nucleo descubre este modulo desde modules/gastos/module.json, ejecuta
init_db() y monta las rutas de register(). Este archivo NO importa nada
del nucleo: recibe un contexto `ctx` (ver register) y usa el handler `h`
que el nucleo pasa por ruta (h.json, h.body, h.require_auth, h.db...).

Tablas propias: exp_reports, exp_expenses, exp_photos, exp_payments.
Fotos propias:  modules/gastos/uploads/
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
        photo TEXT NOT NULL DEFAULT '', report_id TEXT REFERENCES exp_reports(id) ON DELETE SET NULL,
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


def save_photo(data_url):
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
    os.makedirs(UPLOAD_DIR, exist_ok=True)
    fname = secrets.token_hex(16) + ext
    with open(os.path.join(UPLOAD_DIR, fname), "wb") as f:
        f.write(raw)
    return fname


def delete_photo_file(fname):
    if fname and PHOTO_FILE_RE.match(fname):
        try:
            os.unlink(os.path.join(UPLOAD_DIR, fname))
        except OSError:
            pass


def resolve_photos(items, existing):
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
                fn = save_photo(it.get("data") if isinstance(it, dict) else it)
                written.append(fn)
                final.append(fn)
    except ValueError:
        for fn in written:
            delete_photo_file(fn)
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
        "photo_url": ("/api/modules/gastos/photos/" + first) if first else "",
        "photo_is_pdf": first.endswith(".pdf"),
        "photos": [{"filename": fn, "url": "/api/modules/gastos/photos/" + fn, "is_pdf": fn.endswith(".pdf")} for fn in photos],
        "photo_count": len(photos), "report_id": row["report_id"], "created_by": row["created_by"],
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
        line = "• %s — %s" % (dmy(e["date"]), e["description"])
        if e["vendor"]:
            line += " · " + e["vendor"]
        line += " — " + mn(e["amount_cents"])
        lines.append(line)
        if e["notes"]:
            lines.append("  Nota: " + e["notes"])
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
        h.json({"vendors": [r["vendor"] for r in rows]})
    finally:
        conn.close()


def get_photo(h, m, q):
    if not h.require_auth():
        return
    fname = m.group(1)
    if not PHOTO_FILE_RE.match(fname):
        h.json({"error": "foto no encontrada"}, 404)
        return
    fpath = os.path.join(UPLOAD_DIR, fname)
    if not os.path.isfile(fpath):
        h.json({"error": "foto no encontrada"}, 404)
        return
    h.serve_photo(fpath, PHOTO_MIME.get(os.path.splitext(fname)[1], "application/octet-stream"))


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
        if client_id:
            dup = conn.execute("SELECT * FROM exp_expenses WHERE client_id=?", (client_id,)).fetchone()
            if dup:
                return h.json({"expense": expenses_public(conn, [dup])[0], "deduped": True})
        items = data.get("photos") or data.get("photos_data") or ([data["photo_data"]] if data.get("photo_data") else [])
        try:
            names = resolve_photos(items, [])
        except ValueError as e:
            return h.json({"error": str(e)}, 400)
        eid, ts = new_id("e_"), now_iso()
        conn.execute("""INSERT INTO exp_expenses (id,date,description,amount_cents,category,vendor,notes,photo,report_id,created_by,client_id,created_at,updated_at)
            VALUES (?,?,?,?,?,?,?,?,NULL,?,?,?,?)""",
                     (eid, date_s, desc, cents, cat, vendor, notes, names[0] if names else "", user["id"], client_id, ts, ts))
        conn.executemany("INSERT INTO exp_photos (expense_id,filename,ord) VALUES (?,?,?)",
                         [(eid, fn, i) for i, fn in enumerate(names)])
        conn.commit()
        row = conn.execute("SELECT * FROM exp_expenses WHERE id=?", (eid,)).fetchone()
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
                names = resolve_photos(items, old)
            except ValueError as e:
                return h.json({"error": str(e)}, 400)
            for fn in old:
                if fn not in names:
                    delete_photo_file(fn)
            conn.execute("DELETE FROM exp_photos WHERE expense_id=?", (row["id"],))
            conn.executemany("INSERT INTO exp_photos (expense_id,filename,ord) VALUES (?,?,?)",
                             [(row["id"], fn, i) for i, fn in enumerate(names)])
            first = names[0] if names else ""
        else:
            first = row["photo"]
        conn.execute("""UPDATE exp_expenses SET date=?, description=?, amount_cents=?, category=?, vendor=?, notes=?, photo=?, updated_at=? WHERE id=?""",
                     (date_s, desc, cents, cat, vendor, notes, first, now_iso(), row["id"]))
        conn.commit()
        r2 = conn.execute("SELECT * FROM exp_expenses WHERE id=?", (row["id"],)).fetchone()
        h.json({"expense": expenses_public(conn, [r2])[0]})
    finally:
        conn.close()


def delete_expense(h, m, q):
    if not h.require_auth():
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
            delete_photo_file(fn)
        rid = row["report_id"]
        conn.execute("DELETE FROM exp_expenses WHERE id=?", (row["id"],))
        if rid:
            sync_paid(conn, rid)
        conn.commit()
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
    if not h.require_auth():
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
            h.send_bytes(report_csv(row, exps, cur), "text/csv; charset=utf-8", "reporte_%s.csv" % base)
        else:
            h.send_bytes(report_text(row, exps, cur).encode("utf-8"), "text/plain; charset=utf-8", "reporte_%s.txt" % base)
    finally:
        conn.close()


def post_report_status(h, m, q):
    if not h.require_auth():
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
        r2 = conn.execute(REPORT_SELECT + " WHERE r.id=? GROUP BY r.id", (row["id"],)).fetchone()
        h.json({"report": public_report(r2)})
    finally:
        conn.close()


def post_report_payment(h, m, q):
    user = h.require_auth()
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
        h.json({"report": public_report(r2)})
    finally:
        conn.close()


def delete_report(h, m, q):
    if not h.require_auth():
        return
    conn = h.db()
    try:
        row = _editable_report(h, conn, m.group(1))
        if not row:
            return
        conn.execute("UPDATE exp_expenses SET report_id=NULL WHERE report_id=?", (row["id"],))
        conn.execute("DELETE FROM exp_reports WHERE id=?", (row["id"],))
        conn.commit()
        h.json({"ok": True})
    finally:
        conn.close()


def delete_payment(h, m, q):
    if not h.require_auth():
        return
    conn = h.db()
    try:
        conn.execute("DELETE FROM exp_payments WHERE id=? AND report_id=?", (m.group(2), m.group(1)))
        sync_paid(conn, m.group(1))
        conn.commit()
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
    ("POST", r"^/api/modules/gastos/reports/([A-Za-z0-9_]+)/status$", post_report_status),
    ("POST", r"^/api/modules/gastos/reports/([A-Za-z0-9_]+)/payments$", post_report_payment),
    ("POST", r"^/api/modules/gastos/reports/([A-Za-z0-9_]+)/add-expenses$", post_report_add),
    ("POST", r"^/api/modules/gastos/reports/([A-Za-z0-9_]+)/remove-expense$", post_report_remove),
    ("DELETE", r"^/api/modules/gastos/reports/([A-Za-z0-9_]+)/payments/([A-Za-z0-9_]+)$", delete_payment),
]


def register(ctx):
    return {"init_db": init_db, "routes": ROUTES, "dashboard": dashboard}
