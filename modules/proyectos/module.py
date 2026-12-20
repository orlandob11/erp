"""Módulo Proyectos (independiente del núcleo ERP).

El núcleo descubre este módulo desde modules/proyectos/module.json, ejecuta
init_db() y monta las rutas de register(). Este archivo NO importa nada
del núcleo: recibe un contexto `ctx` y usa el handler `h` que el núcleo pasa
por ruta (h.json, h.body, h.require_auth, h.db...).

Tablas propias: prj_projects, prj_phases, prj_tasks, prj_time_entries, prj_milestones.
API propia:     /api/modules/proyectos/*
Página propia:  /modules/proyectos/  (app/)
"""
import os
import sys
import time

# Importar utils y authz compartidos (carpeta _common ignorada por discovery)
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "_common"))
from utils import (now_iso, new_id, clean_str, clean_str_silent, valid_date, dmy,
                   money_cents, validate_enum, validate_positive_number,
                   PROJECT_STATUSES, PHASE_STATUSES, TASK_STATUSES, PRIORITIES, _atomic)
from authz import (can_access_project, can_access_phase, can_access_task,
                   can_access_milestone, filter_user_scope,
                   tool_check_project_access, tool_require_admin,
                   tool_require_company, build_list_query)

BASE = os.path.dirname(os.path.abspath(__file__))


def init_db(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS prj_projects (
        id TEXT PRIMARY KEY, name TEXT NOT NULL, description TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL DEFAULT 'active', color TEXT NOT NULL DEFAULT '#0f766e',
        start_date TEXT NOT NULL DEFAULT '', end_date TEXT NOT NULL DEFAULT '',
        owner_id TEXT NOT NULL DEFAULT '', created_by TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS prj_phases (
        id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES prj_projects(id) ON DELETE CASCADE,
        name TEXT NOT NULL, description TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL DEFAULT 'pending', order_idx INTEGER NOT NULL DEFAULT 0,
        start_date TEXT NOT NULL DEFAULT '', end_date TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS prj_tasks (
        id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES prj_projects(id) ON DELETE CASCADE,
        phase_id TEXT REFERENCES prj_phases(id) ON DELETE SET NULL,
        title TEXT NOT NULL, description TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL DEFAULT 'todo', priority TEXT NOT NULL DEFAULT 'medium',
        assignee_id TEXT NOT NULL DEFAULT '', reporter_id TEXT NOT NULL DEFAULT '',
        due_date TEXT NOT NULL DEFAULT '', estimated_hours REAL NOT NULL DEFAULT 0,
        actual_hours REAL NOT NULL DEFAULT 0, order_idx INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS prj_time_entries (
        id TEXT PRIMARY KEY, task_id TEXT NOT NULL REFERENCES prj_tasks(id) ON DELETE CASCADE,
        user_id TEXT NOT NULL DEFAULT '', date TEXT NOT NULL,
        hours REAL NOT NULL, description TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS prj_milestones (
        id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES prj_projects(id) ON DELETE CASCADE,
        name TEXT NOT NULL, description TEXT NOT NULL DEFAULT '',
        due_date TEXT NOT NULL, completed_at TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL)""")

    conn.execute("CREATE INDEX IF NOT EXISTS idx_prj_proj_status ON prj_projects(status)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_prj_phase_proj ON prj_phases(project_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_prj_task_proj ON prj_tasks(project_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_prj_task_phase ON prj_tasks(phase_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_prj_task_assignee ON prj_tasks(assignee_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_prj_time_task ON prj_time_entries(task_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_prj_time_user ON prj_time_entries(user_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_prj_milestone_proj ON prj_milestones(project_id)")
    conn.commit()


def migrate_v2(conn):
    """Migración v2: solo cambios no-breaking (índices compuestos)."""
    # Índice compuesto para dashboard / mis tareas (optimiza queries por assignee+status)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_prj_task_assignee_status ON prj_tasks(assignee_id, status)")
    conn.commit()


# ---------- Helpers de serialización ----------
def _project_row_to_dict(row):
    d = {
        "id": row["id"], "name": row["name"], "description": row["description"],
        "status": row["status"], "color": row["color"],
        "start_date": row["start_date"], "end_date": row["end_date"],
        "owner_id": row["owner_id"], "created_by": row["created_by"],
        "created_at": row["created_at"], "updated_at": row["updated_at"],
    }
    # Conteos de tareas solo cuando el listado los agrega (JOIN en _api_list_projects)
    if "tasks_total" in row.keys():
        total = row["tasks_total"] or 0
        done = row["tasks_done"] or 0
        d["tasks_total"] = total
        d["tasks_done"] = done
        d["progress"] = int(round(done * 100 / total)) if total else 0
    return d


def _phase_row_to_dict(row):
    return {
        "id": row["id"], "project_id": row["project_id"], "name": row["name"],
        "description": row["description"], "status": row["status"],
        "order_idx": row["order_idx"], "start_date": row["start_date"],
        "end_date": row["end_date"], "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _task_row_to_dict(row):
    return {
        "id": row["id"], "project_id": row["project_id"], "phase_id": row["phase_id"],
        "title": row["title"], "description": row["description"],
        "status": row["status"], "priority": row["priority"],
        "assignee_id": row["assignee_id"], "reporter_id": row["reporter_id"],
        "due_date": row["due_date"], "estimated_hours": row["estimated_hours"],
        "actual_hours": row["actual_hours"], "order_idx": row["order_idx"],
        "created_at": row["created_at"], "updated_at": row["updated_at"],
    }


def _time_entry_row_to_dict(row):
    return {
        "id": row["id"], "task_id": row["task_id"], "user_id": row["user_id"],
        "date": row["date"], "hours": row["hours"], "description": row["description"],
        "created_at": row["created_at"],
    }


def _milestone_row_to_dict(row):
    return {
        "id": row["id"], "project_id": row["project_id"], "name": row["name"],
        "description": row["description"], "due_date": row["due_date"],
        "completed_at": row["completed_at"], "created_at": row["created_at"],
    }


# ---------- Rutas API ----------
def _api_list_projects(h, match, query):
    user = h.require_auth()
    if not user:
        return
    conn = h.db()
    try:
        # Agrega conteos de tareas para la barra de progreso de la lista
        sql = ("SELECT p.*, COUNT(t.id) AS tasks_total, "
               "COALESCE(SUM(CASE WHEN t.status='done' THEN 1 ELSE 0 END), 0) AS tasks_done "
               "FROM prj_projects p LEFT JOIN prj_tasks t ON t.project_id=p.id WHERE 1=1")
        params = []
        # build_list_query maneja status y mine (campos calificados por el JOIN)
        sql, params = build_list_query(sql, params, user, query,
                                        status_field="p.status", allowed_statuses=PROJECT_STATUSES,
                                        mine_param="mine", owner_field="p.owner_id")
        sql += " GROUP BY p.id ORDER BY p.created_at DESC"
        rows = conn.execute(sql, params).fetchall()
        h.json({"projects": [_project_row_to_dict(r) for r in rows]})
    finally:
        conn.close()


def _api_get_project(h, match, query):
    user = h.require_auth()
    if not user:
        return
    pid = match.group(1)
    conn = h.db()
    try:
        ok, proj = can_access_project(conn, user, pid)
        if not proj:
            h.json({"error": "proyecto no encontrado"}, 404)
            return
        if not ok:
            h.json({"error": "sin acceso al proyecto"}, 403)
            return
        phases = conn.execute("SELECT * FROM prj_phases WHERE project_id=? ORDER BY order_idx, created_at", (pid,)).fetchall()
        tasks = conn.execute("SELECT * FROM prj_tasks WHERE project_id=? ORDER BY order_idx, created_at", (pid,)).fetchall()
        milestones = conn.execute("SELECT * FROM prj_milestones WHERE project_id=? ORDER BY due_date", (pid,)).fetchall()
        h.json({
            "project": _project_row_to_dict(proj),
            "phases": [_phase_row_to_dict(r) for r in phases],
            "tasks": [_task_row_to_dict(r) for r in tasks],
            "milestones": [_milestone_row_to_dict(r) for r in milestones],
        })
    finally:
        conn.close()


def _api_create_project(h, match, query):
    user = h.require_auth()
    if not user:
        return
    data = h.body()
    if not data:
        h.json({"error": "datos requeridos"}, 400)
        return
    try:
        name = clean_str(data.get("name"), 120)
        if not name:
            h.json({"error": "nombre requerido"}, 400)
            return
        # Validar status si viene
        status = data.get("status", "active")
        validate_enum(status, PROJECT_STATUSES, "status")
        description = clean_str(data.get("description"), 2000)
    except ValueError as e:
        h.json({"error": str(e)}, 400)
        return
    conn = h.db()
    try:
        pid = new_id("prj_")
        ts = now_iso()
        conn.execute("""INSERT INTO prj_projects (id, name, description, status, color, start_date, end_date, owner_id, created_by, created_at, updated_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (pid, name, description,
             status, data.get("color", "#0f766e"),
             data.get("start_date", ""), data.get("end_date", ""),
             user["id"], user["id"], ts, ts))
        conn.commit()
        h.json({"id": pid, "message": "proyecto creado"})
    finally:
        conn.close()


def _api_update_project(h, match, query):
    user = h.require_auth()
    if not user:
        return
    pid = match.group(1)
    data = h.body()
    if not data:
        h.json({"error": "datos requeridos"}, 400)
        return
    conn = h.db()
    try:
        ok, proj = can_access_project(conn, user, pid, require_owner=True)
        if not proj:
            h.json({"error": "proyecto no encontrado"}, 404)
            return
        if not ok:
            h.json({"error": "sin permisos"}, 403)
            return
        fields = []
        params = []
        for f in ("name", "description", "status", "color", "start_date", "end_date"):
            if f in data and data[f] is not None:
                if f == "status":
                    validate_enum(data[f], PROJECT_STATUSES, "status")
                fields.append(f + "=?")
                params.append(clean_str(data[f], 2000 if f == "description" else 120))
        if not fields:
            h.json({"error": "nada que actualizar"}, 400)
            return
        fields.append("updated_at=?")
        params.append(now_iso())
        params.append(pid)
        conn.execute("UPDATE prj_projects SET " + ", ".join(fields) + " WHERE id=?", params)
        conn.commit()
        h.json({"ok": True})
    except ValueError as e:
        h.json({"error": str(e)}, 400)
    finally:
        conn.close()


def _api_delete_project(h, match, query):
    user = h.require_auth()
    if not user:
        return
    pid = match.group(1)
    conn = h.db()
    try:
        ok, proj = can_access_project(conn, user, pid, require_owner=True)
        if not proj:
            h.json({"error": "proyecto no encontrado"}, 404)
            return
        if not ok:
            h.json({"error": "sin permisos"}, 403)
            return
        conn.execute("DELETE FROM prj_projects WHERE id=?", (pid,))
        conn.commit()
        h.json({"ok": True})
    finally:
        conn.close()


# ---- Phases ----
def _api_list_phases(h, match, query):
    user = h.require_auth()
    if not user:
        return
    pid = match.group(1)
    conn = h.db()
    try:
        ok, proj = can_access_project(conn, user, pid)
        if not proj:
            h.json({"error": "proyecto no encontrado"}, 404)
            return
        if not ok:
            h.json({"error": "sin acceso al proyecto"}, 403)
            return
        rows = conn.execute("SELECT * FROM prj_phases WHERE project_id=? ORDER BY order_idx, created_at", (pid,)).fetchall()
        h.json({"phases": [_phase_row_to_dict(r) for r in rows]})
    finally:
        conn.close()


def _api_create_phase(h, match, query):
    user = h.require_auth()
    if not user:
        return
    pid = match.group(1)
    data = h.body()
    if not data:
        h.json({"error": "datos requeridos"}, 400)
        return
    try:
        name = clean_str(data.get("name"), 120)
        if not name:
            h.json({"error": "nombre requerido"}, 400)
            return
        status = data.get("status", "pending")
        validate_enum(status, PHASE_STATUSES, "status")
        description = clean_str(data.get("description"), 2000)
    except ValueError as e:
        h.json({"error": str(e)}, 400)
        return
    conn = h.db()
    try:
        ok, proj = can_access_project(conn, user, pid, require_owner=True)
        if not proj:
            h.json({"error": "proyecto no encontrado"}, 404)
            return
        if not ok:
            h.json({"error": "sin permisos"}, 403)
            return
        max_order = conn.execute("SELECT COALESCE(MAX(order_idx), -1) FROM prj_phases WHERE project_id=?", (pid,)).fetchone()[0] + 1
        phid = new_id("ph_")
        ts = now_iso()
        conn.execute("""INSERT INTO prj_phases (id, project_id, name, description, status, order_idx, start_date, end_date, created_at, updated_at)
            VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (phid, pid, name, description,
             status, max_order,
             data.get("start_date", ""), data.get("end_date", ""), ts, ts))
        conn.commit()
        h.json({"id": phid, "message": "fase creada"})
    finally:
        conn.close()


def _api_update_phase(h, match, query):
    user = h.require_auth()
    if not user:
        return
    phid = match.group(1)
    data = h.body()
    if not data:
        h.json({"error": "datos requeridos"}, 400)
        return
    conn = h.db()
    try:
        # can_access_phase devuelve (ok, proyecto): None solo si la fase no existe
        ok, phase = can_access_phase(conn, user, phid, require_owner=True)
        if not phase:
            h.json({"error": "fase no encontrada"}, 404)
            return
        if not ok:
            h.json({"error": "sin permisos"}, 403)
            return
        fields = []
        params = []
        for f in ("name", "description", "status", "order_idx", "start_date", "end_date"):
            if f in data and data[f] is not None:
                if f == "status":
                    validate_enum(data[f], PHASE_STATUSES, "status")
                fields.append(f + "=?")
                params.append(data[f] if f == "order_idx" else clean_str(data[f], 2000 if f == "description" else 120))
        if not fields:
            h.json({"error": "nada que actualizar"}, 400)
            return
        fields.append("updated_at=?")
        params.append(now_iso())
        params.append(phid)
        conn.execute("UPDATE prj_phases SET " + ", ".join(fields) + " WHERE id=?", params)
        conn.commit()
        h.json({"ok": True})
    except ValueError as e:
        h.json({"error": str(e)}, 400)
    finally:
        conn.close()


def _api_delete_phase(h, match, query):
    user = h.require_auth()
    if not user:
        return
    phid = match.group(1)
    conn = h.db()
    try:
        ok, phase = can_access_phase(conn, user, phid, require_owner=True)
        if not phase:
            h.json({"error": "fase no encontrada"}, 404)
            return
        if not ok:
            h.json({"error": "sin permisos"}, 403)
            return
        conn.execute("DELETE FROM prj_phases WHERE id=?", (phid,))
        conn.commit()
        h.json({"ok": True})
    finally:
        conn.close()


# ---- Tasks ----
def _api_list_tasks(h, match, query):
    user = h.require_auth()
    if not user:
        return
    pid = match.group(1)
    conn = h.db()
    try:
        ok, proj = can_access_project(conn, user, pid)
        if not proj:
            h.json({"error": "proyecto no encontrado"}, 404)
            return
        if not ok:
            h.json({"error": "sin acceso al proyecto"}, 403)
            return
        # Parámetros
        phase_id = (query.get("phase_id") or [""])[0]
        assignee_id = (query.get("assignee_id") or [""])[0]
        # build_list_query maneja mine (filtra por assignee_id=user.id) y status
        sql = "SELECT * FROM prj_tasks WHERE project_id=?"
        params = [pid]
        if phase_id:
            sql += " AND phase_id=?"
            params.append(phase_id)
        if assignee_id:
            sql += " AND assignee_id=?"
            params.append(assignee_id)
        # mine y status
        sql, params = build_list_query(sql, params, user, query,
                                        status_field="status", allowed_statuses=TASK_STATUSES,
                                        mine_param="mine", owner_field="assignee_id")
        sql += " ORDER BY order_idx, created_at"
        rows = conn.execute(sql, params).fetchall()
        h.json({"tasks": [_task_row_to_dict(r) for r in rows]})
    finally:
        conn.close()


def _api_create_task(h, match, query):
    user = h.require_auth()
    if not user:
        return
    pid = match.group(1)
    data = h.body()
    if not data:
        h.json({"error": "datos requeridos"}, 400)
        return
    try:
        title = clean_str(data.get("title"), 200)
        if not title:
            h.json({"error": "título requerido"}, 400)
            return
        status = data.get("status", "todo")
        validate_enum(status, TASK_STATUSES, "status")
        priority = data.get("priority", "medium")
        validate_enum(priority, PRIORITIES, "priority")
        estimated_hours = 0
        if "estimated_hours" in data and data["estimated_hours"] is not None:
            estimated_hours = validate_positive_number(data.get("estimated_hours"), "estimated_hours")
        description = clean_str(data.get("description"), 5000)
    except ValueError as e:
        h.json({"error": str(e)}, 400)
        return
    conn = h.db()
    try:
        ok, proj = can_access_project(conn, user, pid, require_owner=False)
        if not proj:
            h.json({"error": "proyecto no encontrado"}, 404)
            return
        if not ok:
            h.json({"error": "sin acceso al proyecto"}, 403)
            return
        phase_id = data.get("phase_id") or None
        if phase_id:
            ph = conn.execute("SELECT id FROM prj_phases WHERE id=? AND project_id=?", (phase_id, pid)).fetchone()
            if not ph:
                h.json({"error": "fase inválida"}, 400)
                return
        max_order = conn.execute("SELECT COALESCE(MAX(order_idx), -1) FROM prj_tasks WHERE project_id=?", (pid,)).fetchone()[0] + 1
        tid = new_id("tsk_")
        ts = now_iso()
        conn.execute("""INSERT INTO prj_tasks (id, project_id, phase_id, title, description, status, priority,
            assignee_id, reporter_id, due_date, estimated_hours, actual_hours, order_idx, created_at, updated_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (tid, pid, phase_id, title, description,
             status, priority,
             data.get("assignee_id", ""), user["id"],
             data.get("due_date", ""), estimated_hours, 0,
             max_order, ts, ts))
        conn.commit()
        h.json({"id": tid, "message": "tarea creada"})
    finally:
        conn.close()


def _api_get_task(h, match, query):
    user = h.require_auth()
    if not user:
        return
    tid = match.group(1)
    conn = h.db()
    try:
        ok, task = can_access_task(conn, user, tid)
        if not task:
            h.json({"error": "tarea no encontrada"}, 404)
            return
        if not ok:
            h.json({"error": "sin acceso a la tarea"}, 403)
            return
        time_entries = conn.execute("SELECT * FROM prj_time_entries WHERE task_id=? ORDER BY date DESC, created_at DESC", (tid,)).fetchall()
        h.json({
            "task": _task_row_to_dict(task),
            "time_entries": [_time_entry_row_to_dict(r) for r in time_entries],
        })
    finally:
        conn.close()


def _api_update_task(h, match, query):
    user = h.require_auth()
    if not user:
        return
    tid = match.group(1)
    data = h.body()
    if not data:
        h.json({"error": "datos requeridos"}, 400)
        return
    conn = h.db()
    try:
        ok, task = can_access_task(conn, user, tid, require_owner=False)
        if not task:
            h.json({"error": "tarea no encontrada"}, 404)
            return
        if not ok:
            h.json({"error": "sin permisos"}, 403)
            return
        fields = []
        params = []
        for f in ("title", "description", "status", "priority", "phase_id", "assignee_id", "due_date", "estimated_hours", "order_idx"):
            if f in data and data[f] is not None:
                if f == "status":
                    validate_enum(data[f], TASK_STATUSES, "status")
                elif f == "priority":
                    validate_enum(data[f], PRIORITIES, "priority")
                elif f == "estimated_hours":
                    params.append(validate_positive_number(data[f], "estimated_hours"))
                    fields.append(f + "=?")
                    continue
                elif f == "order_idx":
                    params.append(int(data[f] or 0))
                    fields.append(f + "=?")
                    continue
                fields.append(f + "=?")
                params.append(clean_str(data[f], 5000 if f == "description" else 200))
        if not fields:
            h.json({"error": "nada que actualizar"}, 400)
            return
        fields.append("updated_at=?")
        params.append(now_iso())
        params.append(tid)
        conn.execute("UPDATE prj_tasks SET " + ", ".join(fields) + " WHERE id=?", params)
        conn.commit()
        h.json({"ok": True})
    except (ValueError, TypeError) as e:
        h.json({"error": str(e)}, 400)
    finally:
        conn.close()


def _api_delete_task(h, match, query):
    user = h.require_auth()
    if not user:
        return
    tid = match.group(1)
    conn = h.db()
    try:
        ok, task = can_access_task(conn, user, tid, require_owner=True)
        if not task:
            h.json({"error": "tarea no encontrada"}, 404)
            return
        if not ok:
            h.json({"error": "sin permisos"}, 403)
            return
        conn.execute("DELETE FROM prj_tasks WHERE id=?", (tid,))
        conn.commit()
        h.json({"ok": True})
    finally:
        conn.close()


# ---- Time Entries (transacciones atómicas) ----
def _api_list_time_entries(h, match, query):
    user = h.require_auth()
    if not user:
        return
    tid = match.group(1)
    conn = h.db()
    try:
        ok, task = can_access_task(conn, user, tid)
        if not task:
            h.json({"error": "tarea no encontrada"}, 404)
            return
        if not ok:
            h.json({"error": "sin acceso a la tarea"}, 403)
            return
        rows = conn.execute("SELECT * FROM prj_time_entries WHERE task_id=? ORDER BY date DESC, created_at DESC", (tid,)).fetchall()
        h.json({"time_entries": [_time_entry_row_to_dict(r) for r in rows]})
    finally:
        conn.close()


def _api_create_time_entry(h, match, query):
    user = h.require_auth()
    if not user:
        return
    tid = match.group(1)
    data = h.body()
    if not data:
        h.json({"error": "datos requeridos"}, 400)
        return
    date_val = data.get("date") or ""
    if not valid_date(date_val):
        h.json({"error": "fecha inválida"}, 400)
        return
    try:
        hours = validate_positive_number(data.get("hours", 0), "hours", allow_zero=False)
        description = clean_str(data.get("description"), 1000)
    except ValueError as e:
        h.json({"error": str(e)}, 400)
        return
    conn = h.db()
    try:
        ok, task = can_access_task(conn, user, tid, require_assignee=True)
        if not task:
            h.json({"error": "tarea no encontrada"}, 404)
            return
        if not ok:
            h.json({"error": "sin permisos"}, 403)
            return
        def tx(c):
            teid = new_id("te_")
            ts = now_iso()
            c.execute("""INSERT INTO prj_time_entries (id, task_id, user_id, date, hours, description, created_at)
                VALUES (?,?,?,?,?,?,?)""",
                (teid, tid, user["id"], date_val, hours, description, ts))
            c.execute("UPDATE prj_tasks SET actual_hours = actual_hours + ?, updated_at=? WHERE id=?", (hours, ts, tid))
            return teid
        teid = _atomic(conn, tx)
        h.json({"id": teid, "message": "registro de tiempo creado"})
    finally:
        conn.close()


def _api_delete_time_entry(h, match, query):
    user = h.require_auth()
    if not user:
        return
    teid = match.group(1)
    conn = h.db()
    try:
        te = conn.execute("SELECT * FROM prj_time_entries WHERE id=?", (teid,)).fetchone()
        if not te:
            h.json({"error": "registro no encontrado"}, 404)
            return
        ok, task = can_access_task(conn, user, te["task_id"], require_owner=False)
        if not ok:
            h.json({"error": "sin permisos"}, 403)
            return
        # Verificar que actual_hours no quede negativo
        if task["actual_hours"] - te["hours"] < -0.001:  # tolerancia float
            h.json({"error": "actual_hours no puede ser negativo"}, 400)
            return
        def tx(c):
            c.execute("UPDATE prj_tasks SET actual_hours = actual_hours - ?, updated_at=? WHERE id=?", (te["hours"], now_iso(), task["id"]))
            c.execute("DELETE FROM prj_time_entries WHERE id=?", (teid,))
        _atomic(conn, tx)
        h.json({"ok": True})
    finally:
        conn.close()


# ---- Milestones ----
def _api_list_milestones(h, match, query):
    user = h.require_auth()
    if not user:
        return
    pid = match.group(1)
    conn = h.db()
    try:
        ok, proj = can_access_project(conn, user, pid)
        if not proj:
            h.json({"error": "proyecto no encontrado"}, 404)
            return
        if not ok:
            h.json({"error": "sin acceso al proyecto"}, 403)
            return
        rows = conn.execute("SELECT * FROM prj_milestones WHERE project_id=? ORDER BY due_date", (pid,)).fetchall()
        h.json({"milestones": [_milestone_row_to_dict(r) for r in rows]})
    finally:
        conn.close()


def _api_create_milestone(h, match, query):
    user = h.require_auth()
    if not user:
        return
    pid = match.group(1)
    data = h.body()
    if not data:
        h.json({"error": "datos requeridos"}, 400)
        return
    try:
        name = clean_str(data.get("name"), 120)
        description = clean_str(data.get("description"), 2000)
    except ValueError as e:
        h.json({"error": str(e)}, 400)
        return
    due_date = data.get("due_date") or ""
    if not name or not valid_date(due_date):
        h.json({"error": "nombre y fecha requerida"}, 400)
        return
    conn = h.db()
    try:
        ok, proj = can_access_project(conn, user, pid, require_owner=True)
        if not proj:
            h.json({"error": "proyecto no encontrado"}, 404)
            return
        if not ok:
            h.json({"error": "sin permisos"}, 403)
            return
        mid = new_id("ms_")
        ts = now_iso()
        conn.execute("""INSERT INTO prj_milestones (id, project_id, name, description, due_date, completed_at, created_at)
            VALUES (?,?,?,?,?,?,?)""",
            (mid, pid, name, description, due_date, "", ts))
        conn.commit()
        h.json({"id": mid, "message": "hito creado"})
    finally:
        conn.close()


def _api_update_milestone(h, match, query):
    user = h.require_auth()
    if not user:
        return
    mid = match.group(1)
    data = h.body()
    if not data:
        h.json({"error": "datos requeridos"}, 400)
        return
    conn = h.db()
    try:
        # can_access_milestone devuelve (ok, proyecto): None solo si el hito no existe
        ok, ms = can_access_milestone(conn, user, mid, require_owner=True)
        if not ms:
            h.json({"error": "hito no encontrado"}, 404)
            return
        if not ok:
            h.json({"error": "sin permisos"}, 403)
            return
        fields = []
        params = []
        for f in ("name", "description", "due_date", "completed_at"):
            if f in data and data[f] is not None:
                if f == "due_date" and data[f]:
                    if not valid_date(data[f]):
                        h.json({"error": "fecha inválida"}, 400)
                        return
                fields.append(f + "=?")
                params.append(clean_str(data[f], 2000 if f == "description" else 120))
        if not fields:
            h.json({"error": "nada que actualizar"}, 400)
            return
        params.append(mid)
        conn.execute("UPDATE prj_milestones SET " + ", ".join(fields) + " WHERE id=?", params)
        conn.commit()
        h.json({"ok": True})
    except ValueError as e:
        h.json({"error": str(e)}, 400)
    finally:
        conn.close()


def _api_delete_milestone(h, match, query):
    user = h.require_auth()
    if not user:
        return
    mid = match.group(1)
    conn = h.db()
    try:
        ok, ms = can_access_milestone(conn, user, mid, require_owner=True)
        if not ms:
            h.json({"error": "hito no encontrado"}, 404)
            return
        if not ok:
            h.json({"error": "sin permisos"}, 403)
            return
        conn.execute("DELETE FROM prj_milestones WHERE id=?", (mid,))
        conn.commit()
        h.json({"ok": True})
    finally:
        conn.close()


# ---- Dashboard stats (endpoint /dashboard ya existe y funciona) ----
def _api_dashboard(h, match, query):
    user = h.require_auth()
    if not user:
        return
    conn = h.db()
    try:
        # Proyectos por estado
        proj_stats = {}
        for s in PROJECT_STATUSES:
            c = conn.execute("SELECT COUNT(*) c FROM prj_projects WHERE status=?", (s,)).fetchone()["c"]
            proj_stats[s] = c
        # Mis tareas asignadas por estado
        my_tasks = {}
        for s in TASK_STATUSES:
            c = conn.execute("SELECT COUNT(*) c FROM prj_tasks WHERE assignee_id=? AND status=?", (user["id"], s)).fetchone()["c"]
            my_tasks[s] = c
        # Tareas vencidas
        today = now_iso()[:10]
        overdue = conn.execute("SELECT COUNT(*) c FROM prj_tasks WHERE assignee_id=? AND due_date<>'' AND due_date<? AND status NOT IN ('done','cancelled')", (user["id"], today)).fetchone()["c"]
        # Horas esta semana
        week_start = time.strftime("%Y-%m-%d", time.gmtime(time.time() - (time.gmtime().tm_wday * 86400)))
        week_hours = conn.execute("SELECT COALESCE(SUM(hours),0) FROM prj_time_entries WHERE user_id=? AND date>=?", (user["id"], week_start)).fetchone()[0]
        h.json({
            "projects_by_status": proj_stats,
            "my_tasks_by_status": my_tasks,
            "overdue_count": overdue,
            "hours_this_week": week_hours,
        })
    finally:
        conn.close()


# ---- Search para buscador global (filtrado por tenant/usuario) ----
def search(ctx, conn, user, q):
    ql = (q or "").strip().lower()
    if not ql:
        return []
    results = []
    # Buscar proyectos del tenant (ya aislado por BD)
    rows = conn.execute("SELECT * FROM prj_projects WHERE LOWER(name) LIKE ? OR LOWER(description) LIKE ?", ("%"+ql+"%", "%"+ql+"%")).fetchall()
    for r in rows[:5]:
        results.append({
            "title": r["name"], "subtitle": "Proyecto · " + r["status"],
            "kind": "Contenido", "icon": "folder", "url": "/erp/modules/proyectos/?proyecto=" + r["id"]
        })
    # Buscar tareas asignadas al usuario
    rows = conn.execute("""SELECT t.*, p.name as project_name FROM prj_tasks t
        JOIN prj_projects p ON p.id=t.project_id
        WHERE t.assignee_id=? AND (LOWER(t.title) LIKE ? OR LOWER(t.description) LIKE ?)""",
        ((user or {}).get("id", ""), "%"+ql+"%", "%"+ql+"%")).fetchall()
    for r in rows[:5]:
        results.append({
            "title": r["title"], "subtitle": "Tarea · " + r["project_name"] + " · " + r["status"],
            "kind": "Contenido", "icon": "check-square", "url": "/erp/modules/proyectos/?proyecto=" + r["project_id"] + "&tarea=" + r["id"]
        })
    return results


# ---- Dashboard widget (badge: mis tareas pendientes) ----
def dashboard(conn, ctx):
    # El widget no tiene acceso a user; devuelve 0 y se usa endpoint /dashboard o tool
    return {"badge": 0, "sub": ""}


def register(ctx):
    return {
        "init_db": init_db,
        "schema_version": 2,
        "migrations": {2: migrate_v2},
        "routes": [
            ("GET", r"^/api/modules/proyectos/projects$", _api_list_projects),
            ("GET", r"^/api/modules/proyectos/projects/([A-Za-z0-9_]+)$", _api_get_project),
            ("POST", r"^/api/modules/proyectos/projects$", _api_create_project),
            ("PATCH", r"^/api/modules/proyectos/projects/([A-Za-z0-9_]+)$", _api_update_project),
            ("DELETE", r"^/api/modules/proyectos/projects/([A-Za-z0-9_]+)$", _api_delete_project),

            ("GET", r"^/api/modules/proyectos/projects/([A-Za-z0-9_]+)/phases$", _api_list_phases),
            ("POST", r"^/api/modules/proyectos/projects/([A-Za-z0-9_]+)/phases$", _api_create_phase),
            ("PATCH", r"^/api/modules/proyectos/phases/([A-Za-z0-9_]+)$", _api_update_phase),
            ("DELETE", r"^/api/modules/proyectos/phases/([A-Za-z0-9_]+)$", _api_delete_phase),

            ("GET", r"^/api/modules/proyectos/projects/([A-Za-z0-9_]+)/tasks$", _api_list_tasks),
            ("POST", r"^/api/modules/proyectos/projects/([A-Za-z0-9_]+)/tasks$", _api_create_task),
            ("GET", r"^/api/modules/proyectos/tasks/([A-Za-z0-9_]+)$", _api_get_task),
            ("PATCH", r"^/api/modules/proyectos/tasks/([A-Za-z0-9_]+)$", _api_update_task),
            ("DELETE", r"^/api/modules/proyectos/tasks/([A-Za-z0-9_]+)$", _api_delete_task),

            ("GET", r"^/api/modules/proyectos/tasks/([A-Za-z0-9_]+)/time$", _api_list_time_entries),
            ("POST", r"^/api/modules/proyectos/tasks/([A-Za-z0-9_]+)/time$", _api_create_time_entry),
            ("DELETE", r"^/api/modules/proyectos/time/([A-Za-z0-9_]+)$", _api_delete_time_entry),

            ("GET", r"^/api/modules/proyectos/projects/([A-Za-z0-9_]+)/milestones$", _api_list_milestones),
            ("POST", r"^/api/modules/proyectos/projects/([A-Za-z0-9_]+)/milestones$", _api_create_milestone),
            ("PATCH", r"^/api/modules/proyectos/milestones/([A-Za-z0-9_]+)$", _api_update_milestone),
            ("DELETE", r"^/api/modules/proyectos/milestones/([A-Za-z0-9_]+)$", _api_delete_milestone),

            ("GET", r"^/api/modules/proyectos/dashboard$", _api_dashboard),
        ],
        "dashboard": dashboard,
        "search": search,
        "tools": [
            {
                "name": "prj_resumen_proyectos",
                "label": "Resumen de proyectos",
                "description": "Resumen de proyectos por estado y mis tareas asignadas.",
                "parameters": {"type": "object", "properties": {}},
                "handler": lambda ctx, conn, user, args: {
                    "projects": {s: conn.execute("SELECT COUNT(*) c FROM prj_projects WHERE status=?", (s,)).fetchone()["c"] for s in PROJECT_STATUSES},
                    "my_tasks": {s: conn.execute("SELECT COUNT(*) c FROM prj_tasks WHERE assignee_id=? AND status=?", (user["id"], s)).fetchone()["c"] for s in TASK_STATUSES},
                },
                "admin": False, "destructive": False, "module": "proyectos"
            },
            {
                "name": "prj_crear_proyecto",
                "label": "Crear proyecto",
                "description": "Crea un nuevo proyecto con nombre, descripción, fechas y color.",
                "parameters": {"type": "object", "properties": {
                    "name": {"type": "string", "description": "Nombre del proyecto"},
                    "description": {"type": "string", "description": "Descripción"},
                    "start_date": {"type": "string", "description": "Fecha inicio (AAAA-MM-DD)"},
                    "end_date": {"type": "string", "description": "Fecha fin (AAAA-MM-DD)"},
                    "color": {"type": "string", "description": "Color hex, ej. #0f766e"},
                }, "required": ["name"]},
                "handler": lambda ctx, conn, user, args: _tool_create_project(ctx, conn, user, args),
                "admin": False, "destructive": False, "module": "proyectos"
            },
            {
                "name": "prj_crear_tarea",
                "label": "Crear tarea",
                "description": "Crea una tarea en un proyecto (opcionalmente en una fase).",
                "parameters": {"type": "object", "properties": {
                    "project_id": {"type": "string", "description": "ID del proyecto"},
                    "title": {"type": "string", "description": "Título de la tarea"},
                    "description": {"type": "string", "description": "Descripción"},
                    "phase_id": {"type": "string", "description": "ID de fase (opcional)"},
                    "assignee_id": {"type": "string", "description": "ID usuario asignado"},
                    "due_date": {"type": "string", "description": "Fecha límite (AAAA-MM-DD)"},
                    "priority": {"type": "string", "enum": list(PRIORITIES)},
                }, "required": ["project_id", "title"]},
                "handler": lambda ctx, conn, user, args: _tool_create_task(ctx, conn, user, args),
                "admin": False, "destructive": False, "module": "proyectos"
            },
        ]
    }


def _tool_create_project(ctx, conn, user, args):
    try:
        tool_require_company(user)
        name = clean_str(args.get("name"), 120)
        description = clean_str(args.get("description"), 2000)
    except (ValueError, TypeError) as e:
        return {"error": str(e)}
    if not name:
        return {"error": "nombre requerido"}
    pid = new_id("prj_")
    ts = now_iso()
    conn.execute("""INSERT INTO prj_projects (id, name, description, status, color, start_date, end_date, owner_id, created_by, created_at, updated_at)
        VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
        (pid, name, description, "active",
         args.get("color", "#0f766e"), args.get("start_date", ""), args.get("end_date", ""),
         user["id"], user["id"], ts, ts))
    conn.commit()
    return {"id": pid, "name": name, "message": "proyecto creado"}


def _tool_create_task(ctx, conn, user, args):
    pid = args.get("project_id")
    try:
        title = clean_str(args.get("title"), 200)
        description = clean_str(args.get("description"), 5000)
    except (ValueError, TypeError) as e:
        return {"error": str(e)}
    if not pid or not title:
        return {"error": "project_id y title requeridos"}
    # Verificar acceso al proyecto (miembro de la empresa = OK)
    try:
        tool_check_project_access(conn, user, pid, require_owner=False)
    except ValueError as e:
        return {"error": str(e)}
    phase_id = args.get("phase_id")
    if phase_id:
        ph = conn.execute("SELECT id FROM prj_phases WHERE id=? AND project_id=?", (phase_id, pid)).fetchone()
        if not ph:
            return {"error": "fase inválida"}
    try:
        priority = args.get("priority", "medium")
        validate_enum(priority, PRIORITIES, "priority")
        estimated_hours = 0
        if "estimated_hours" in args and args["estimated_hours"] is not None:
            estimated_hours = validate_positive_number(args.get("estimated_hours"), "estimated_hours")
    except (ValueError, TypeError) as e:
        return {"error": str(e)}
    max_order = conn.execute("SELECT COALESCE(MAX(order_idx), -1) FROM prj_tasks WHERE project_id=?", (pid,)).fetchone()[0] + 1
    tid = new_id("tsk_")
    ts = now_iso()
    conn.execute("""INSERT INTO prj_tasks (id, project_id, phase_id, title, description, status, priority,
        assignee_id, reporter_id, due_date, estimated_hours, actual_hours, order_idx, created_at, updated_at)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (tid, pid, phase_id or None, title, description,
         "todo", priority, args.get("assignee_id", ""), user["id"],
         args.get("due_date", ""), estimated_hours, 0,
         max_order, ts, ts))
    conn.commit()
    return {"id": tid, "title": title, "message": "tarea creada"}