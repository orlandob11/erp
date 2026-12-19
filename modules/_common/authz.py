"""Autorización compartida entre módulos ERP.

Ubicación: modules/_common/authz.py (prefijo '_' evita discovery automático).
Uso: from _common.authz import can_access_project, tool_check_project_access, filter_user_scope
"""
# _common/authz.py


def can_access_project(conn, user, project_id, require_owner=False):
    """Verifica acceso a proyecto. Retorna (bool, project_row_or_None)."""
    proj = conn.execute("SELECT * FROM prj_projects WHERE id=?", (project_id,)).fetchone()
    if not proj:
        return False, None
    # Super-admin y admin de empresa: acceso total
    if user.get("is_super") or user.get("role") == "admin":
        return True, proj
    # Owner: acceso total
    if proj["owner_id"] == user["id"]:
        return True, proj
    # Miembros: lectura sí, escritura solo si require_owner=False
    if require_owner:
        return False, proj
    return True, proj


def can_access_phase(conn, user, phase_id, require_owner=False):
    """Verifica acceso a fase a través de su proyecto."""
    phase = conn.execute("SELECT * FROM prj_phases WHERE id=?", (phase_id,)).fetchone()
    if not phase:
        return False, None
    return can_access_project(conn, user, phase["project_id"], require_owner)


def can_access_task(conn, user, task_id, require_owner=False, require_assignee=False):
    """Verifica acceso a tarea a través de su proyecto."""
    task = conn.execute("SELECT * FROM prj_tasks WHERE id=?", (task_id,)).fetchone()
    if not task:
        return False, None
    ok, proj = can_access_project(conn, user, task["project_id"], require_owner)
    if not ok:
        return False, None
    # Si requiere ser assignee (ej. log time en propia tarea)
    if require_assignee and task["assignee_id"] != user["id"]:
        # Owner/admin pueden hacerlo igual
        if not (user.get("is_super") or user.get("role") == "admin" or proj["owner_id"] == user["id"]):
            return False, task
    return True, task


def can_access_milestone(conn, user, milestone_id, require_owner=False):
    """Verifica acceso a hito a través de su proyecto."""
    ms = conn.execute("SELECT * FROM prj_milestones WHERE id=?", (milestone_id,)).fetchone()
    if not ms:
        return False, None
    return can_access_project(conn, user, ms["project_id"], require_owner)


def filter_user_scope(base_sql, user, params, mine_only=False, owner_field="owner_id"):
    """Añade filtro owner_id si mine_only=True. Retorna (sql, params)."""
    if mine_only:
        base_sql += f" AND {owner_field}=?"
        params.append(user["id"])
    return base_sql, params


def tool_check_project_access(conn, user, project_id, require_owner=False):
    """Valida acceso a proyecto para tools IA. Lanza ValueError si no autorizado."""
    proj = conn.execute("SELECT owner_id FROM prj_projects WHERE id=?", (project_id,)).fetchone()
    if not proj:
        raise ValueError("Proyecto no encontrado")
    if user.get("is_super") or user.get("role") == "admin":
        return True
    if proj["owner_id"] == user["id"]:
        return True
    if require_owner:
        raise ValueError("Solo el owner puede realizar esta acción")
    # Miembro de la empresa: OK para crear tareas, log time, etc.
    return True


def tool_require_admin(user):
    """Valida rol admin para tools destructivas. Lanza ValueError si no."""
    if user.get("is_super") or user.get("role") == "admin":
        return True
    raise ValueError("Requiere rol admin")


def tool_require_company(user):
    """Valida que usuario pertenece a una empresa. Lanza ValueError si no."""
    if user.get("company_id"):
        return True
    raise ValueError("Usuario sin empresa asociada")


# Helper genérico para listados con scope
def build_list_query(base_sql, params, user, query, status_field=None, allowed_statuses=None,
                     mine_param="mine", owner_field="owner_id"):
    """Construye query de listado con filtros estándar: status, mine."""
    # status
    if status_field and allowed_statuses:
        status = (query.get("status") or [""])[0]
        if status and status in allowed_statuses:
            base_sql += f" AND {status_field}=?"
            params.append(status)
    # mine
    mine = (query.get(mine_param) or ["0"])[0] == "1"
    if mine:
        base_sql += f" AND {owner_field}=?"
        params.append(user["id"])
    return base_sql, params