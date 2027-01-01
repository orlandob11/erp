#!/usr/bin/env python3
"""Etapa 2: fundacion organizacional (sucursales, almacenes, ubicaciones y
permisos por usuario) sobre una copia temporal del arbol.

- CRUD y reglas: codigos unicos por alcance, referencias validas, sucursal
  inactiva no acepta almacenes, borrado fisico bloqueado con referencias,
  reactivacion, y defaults idempotentes (Casa Matriz / Almacen principal).
- Permisos en backend: admin (rol o super) ve todo sin asignaciones; member
  sin asignacion no ve nada (listados filtrados); almacen exige sucursal;
  ubicacion hereda el permiso del almacen; IDs de otro tenant no existen
  aqui (404); member no puede mutar permisos (403); al revocar la membresia
  en el Core el permiso residual se deniega aunque la fila siga en el
  tenant, y la poda posterior (admin) lo elimina auditada.
- Migracion core v3 (via _init_tenant real): tenant vacio, tenant v2 con
  datos de modulos, doble ejecucion, interrupcion reanudable, rollback ante
  fallo y PRAGMA foreign_key_check limpio.

Uso:  python3 tests/organization.py
Sale con codigo 0 si todo pasa.
"""
import importlib.util
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PORT = 18151
BASE = "http://127.0.0.1:%d/erp" % PORT
fails = []


def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else " :: " + str(extra)[:300]))
    if not cond:
        fails.append(name)


def req(jar, method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(BASE + path, data=data, method=method)
    if data:
        r.add_header("Content-Type", "application/json")
    if method not in ("GET", "HEAD"):
        r.add_header("X-ERP-Request", "1")
    if jar:
        r.add_header("Cookie", "; ".join("%s=%s" % (k, v) for k, v in jar.items()))
    try:
        with urllib.request.urlopen(r) as resp:
            txt = resp.read().decode("utf-8", "replace")
            for h in resp.headers.get_all("Set-Cookie") or []:
                kv = h.split(";")[0]
                if "=" in kv:
                    k, v = kv.split("=", 1)
                    jar[k.strip()] = v.strip()
            return resp.status, json.loads(txt or "{}")
    except urllib.error.HTTPError as e:
        txt = e.read().decode("utf-8", "replace")
        try:
            j = json.loads(txt or "{}")
        except Exception:
            j = txt
        return e.code, j


def load_server(work):
    spec = importlib.util.spec_from_file_location("org_server", os.path.join(work, "server.py"))
    srv = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(srv)
    conn = srv.get_db()
    try:
        srv.discover_modules(conn)
    finally:
        conn.close()
    return srv


def main():
    tmp = tempfile.mkdtemp(prefix="erp-org-")
    work = os.path.join(tmp, "erp")
    shutil.copytree(ROOT, work, ignore=shutil.ignore_patterns(
        ".git", "erp.db*", "uploads", "__pycache__", "*.pyc", "backups"))
    env = dict(os.environ, PORT=str(PORT))
    proc = subprocess.Popen([sys.executable, "server.py"], cwd=work, env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    anon, admin, member, outsider = {}, {}, {}, {}
    try:
        for _ in range(80):
            try:
                s, _ = req(anon, "GET", "/api/health")
                if s == 200:
                    break
            except Exception:
                pass
            time.sleep(0.15)
        else:
            check("arranque", False, "sin respuesta")
            return 1

        s, j = req(admin, "POST", "/api/setup", {"name": "Admin", "username": "admin@org.com",
                                                 "password": "admin12345", "company": "Org SRL"})
        check("setup admin (super)", s == 201, (s, j))
        co1 = j["user"]["company_id"]
        s, j = req(admin, "POST", "/api/users", {"name": "Miembro", "username": "miembro@org.com",
                                                 "password": "miembro123", "role": "member"})
        check("admin crea miembro", s == 201, (s, j))
        member_id = j["user"]["id"]
        s, j = req(member, "POST", "/api/login", {"username": "miembro@org.com", "password": "miembro123"})
        check("login miembro", s == 200, (s, j))
        s, j = req(admin, "POST", "/api/companies", {"name": "OtraOrg SRL"})
        co2 = j["company"]["id"]
        s, j = req(admin, "POST", "/api/users", {"name": "Externo", "username": "externo@org.com",
                                                 "password": "externo123", "role": "member", "company_id": co2})
        s, j = req(outsider, "POST", "/api/login", {"username": "externo@org.com", "password": "externo123"})
        check("login externo (otra empresa)", s == 200, (s, j))

        # ---------- defaults ----------
        s, j = req(admin, "GET", "/api/org/branches")
        branches = j.get("branches") or []
        check("defaults: una sucursal (Casa Matriz, CM, predeterminada)",
              len(branches) == 1 and branches[0]["name"] == "Casa Matriz"
              and branches[0]["code"] == "CM" and branches[0]["is_default"] is True, branches)
        br_default = branches[0]["id"]
        s, j = req(admin, "GET", "/api/org/warehouses")
        whs = j.get("warehouses") or []
        check("defaults: un almacen (Almacen principal, AP, en Casa Matriz)",
              len(whs) == 1 and whs[0]["name"] == "Almacén principal" and whs[0]["code"] == "AP"
              and whs[0]["branch_id"] == br_default, whs)
        wh_default = whs[0]["id"]

        # ---------- CRUD sucursales ----------
        s, j = req(admin, "POST", "/api/org/branches", {"name": "Sucursal Este", "code": "ESTE"})
        br_este = (j.get("branch") or {}).get("id")
        check("branch: crear Este", s == 201 and br_este, (s, j))
        s, j = req(admin, "POST", "/api/org/branches", {"name": "Otra Este", "code": "ESTE"})
        check("branch: codigo duplicado 409", s == 409, (s, j))
        s, j = req(admin, "POST", "/api/org/branches", {"name": "", "code": "X1"})
        check("branch: nombre vacio 400", s == 400, (s, j))
        s, j = req(admin, "POST", "/api/org/branches", {"name": "Sin Codigo", "code": ""})
        check("branch: codigo vacio 400", s == 400, (s, j))
        s, j = req(member, "POST", "/api/org/branches", {"name": "X", "code": "X9"})
        check("branch: member no crea (403)", s == 403, (s, j))
        s, j = req(anon, "GET", "/api/org/branches")
        check("branch: anonimo 401", s == 401, s)

        # ---------- CRUD almacenes ----------
        s, j = req(admin, "POST", "/api/org/warehouses", {"branch_id": "br_nope", "name": "X", "code": "X1"})
        check("warehouse: sucursal inexistente 404", s == 404, (s, j))
        s, j = req(admin, "POST", "/api/org/warehouses", {"branch_id": br_este, "name": "Almacen Este", "code": "AE"})
        wh_este = (j.get("warehouse") or {}).get("id")
        check("warehouse: crear en Este", s == 201 and wh_este, (s, j))
        s, j = req(admin, "POST", "/api/org/warehouses", {"branch_id": br_este, "name": "Dup", "code": "AE"})
        check("warehouse: codigo duplicado en sucursal 409", s == 409, (s, j))
        s, j = req(admin, "POST", "/api/org/warehouses", {"branch_id": br_default, "name": "AE en CM", "code": "AE"})
        check("warehouse: mismo codigo en otra sucursal ok", s == 201, (s, j))
        wh_cm_ae = (j.get("warehouse") or {}).get("id")

        # Sucursal inactiva no acepta almacenes; reactivar restaura.
        s, j = req(admin, "POST", "/api/org/branches", {"name": "Temporal", "code": "TMP"})
        br_tmp = (j.get("branch") or {}).get("id")
        s, j = req(admin, "PATCH", "/api/org/branches/%s" % br_tmp, {"active": False})
        check("branch: desactivar", s == 200 and (j.get("branch") or {}).get("active") is False, (s, j))
        s, j = req(admin, "POST", "/api/org/warehouses", {"branch_id": br_tmp, "name": "X", "code": "X1"})
        check("warehouse: sucursal inactiva rechaza (400)", s == 400, (s, j))
        s, j = req(admin, "PATCH", "/api/org/branches/%s" % br_tmp, {"active": True})
        check("branch: reactivar", s == 200 and (j.get("branch") or {}).get("active") is True, (s, j))
        s, j = req(admin, "DELETE", "/api/org/branches/%s" % br_tmp)
        check("branch: eliminar fisica sin referencias ok", s == 200, (s, j))

        # Mover almacen de sucursal.
        s, j = req(admin, "PATCH", "/api/org/warehouses/%s" % wh_cm_ae, {"branch_id": br_este, "code": "AE2"})
        check("warehouse: mover de sucursal", s == 200 and (j.get("warehouse") or {}).get("branch_id") == br_este, (s, j))
        s, j = req(admin, "PATCH", "/api/org/warehouses/%s" % wh_cm_ae, {"branch_id": "br_nope"})
        check("warehouse: mover a sucursal inexistente 404", s == 404, (s, j))
        # limpieza del auxiliar (sin ubicaciones ni asignaciones)
        req(admin, "DELETE", "/api/org/warehouses/%s" % wh_cm_ae)

        # ---------- ubicaciones ----------
        s, j = req(admin, "POST", "/api/org/warehouses/br_nope/locations", {"name": "X", "code": "X1"})
        check("location: almacen inexistente 404", s == 404, (s, j))
        s, j = req(admin, "POST", "/api/org/warehouses/%s/locations" % wh_este, {"name": "Pasillo 1", "code": "P1"})
        loc1 = (j.get("location") or {}).get("id")
        check("location: crear en Almacen Este", s == 201 and loc1, (s, j))
        s, j = req(admin, "POST", "/api/org/warehouses/%s/locations" % wh_este, {"name": "Dup", "code": "P1"})
        check("location: codigo duplicado en almacen 409", s == 409, (s, j))
        s, j = req(admin, "POST", "/api/org/warehouses/%s/locations" % wh_default, {"name": "Pasillo 1 CM", "code": "P1"})
        check("location: mismo codigo en otro almacen ok", s == 201, (s, j))
        loc_cm = (j.get("location") or {}).get("id")
        req(admin, "DELETE", "/api/org/locations/%s" % loc_cm)

        # ---------- borrado fisico protegido ----------
        s, j = req(admin, "DELETE", "/api/org/branches/%s" % br_este)
        check("branch: eliminar con almacenes 409", s == 409, (s, j))
        s, j = req(admin, "DELETE", "/api/org/warehouses/%s" % wh_este)
        check("warehouse: eliminar con ubicaciones 409", s == 409, (s, j))
        s, j = req(admin, "DELETE", "/api/org/locations/%s" % loc1)
        check("location: eliminar sin referencias ok", s == 200, (s, j))

        # ---------- permisos: member sin asignaciones ----------
        s, j = req(member, "GET", "/api/org/branches")
        check("member sin asignacion: branches [] (filtrado)", s == 200 and j.get("branches") == [], (s, j))
        s, j = req(member, "GET", "/api/org/warehouses")
        check("member sin asignacion: warehouses [] (filtrado)", s == 200 and j.get("warehouses") == [], (s, j))
        s, j = req(member, "GET", "/api/org/warehouses/%s/locations" % wh_default)
        check("member sin asignacion: locations 403", s == 403, (s, j))
        s, j = req(member, "POST", "/api/org/users/%s/branch-access" % member_id, {"branch_id": br_este})
        check("member no se autoasigna (403)", s == 403, (s, j))

        # Asignar almacen sin sucursal -> 400; asignar sucursal y almacen -> ok.
        s, j = req(admin, "POST", "/api/org/users/%s/warehouse-access" % member_id, {"warehouse_id": wh_este})
        check("grant warehouse sin branch -> 400", s == 400, (s, j))
        s, j = req(admin, "POST", "/api/org/users/%s/warehouse-access" % member_id, {"warehouse_id": wh_default})
        check("grant warehouse de CM sin branch CM -> 400", s == 400, (s, j))
        s, j = req(admin, "POST", "/api/org/users/%s/branch-access" % member_id, {"branch_id": br_este})
        check("grant branch Este", s == 200, (s, j))
        s, j = req(admin, "POST", "/api/org/users/%s/warehouse-access" % member_id, {"warehouse_id": wh_este})
        check("grant warehouse Este (con branch)", s == 200, (s, j))
        s, j = req(admin, "POST", "/api/org/users/%s/branch-access" % member_id, {"branch_id": "br_nope"})
        check("grant branch inexistente 404", s == 404, (s, j))
        s, j = req(admin, "POST", "/api/org/users/u_nope/branch-access", {"branch_id": br_este})
        check("grant a usuario sin membresia 400", s == 400, (s, j))

        s, j = req(member, "GET", "/api/org/branches")
        check("member con branch: solo Este", s == 200 and [b["id"] for b in j.get("branches") or []] == [br_este], (s, j))
        s, j = req(member, "GET", "/api/org/warehouses")
        check("member con warehouse: solo Almacen Este", s == 200 and [w["id"] for w in j.get("warehouses") or []] == [wh_este], (s, j))
        s, j = req(member, "GET", "/api/org/warehouses/%s/locations" % wh_este)
        check("member: locations de su almacen 200", s == 200 and "locations" in j, (s, j))
        s, j = req(member, "GET", "/api/org/warehouses/%s/locations" % wh_default)
        check("member: almacen de otra sucursal 403", s == 403, (s, j))
        s, j = req(member, "GET", "/api/org/users/%s/access" % member_id)
        _acc = j if isinstance(j, dict) else {}
        check("member: ve sus permisos efectivos", s == 200 and _acc.get("branches") == [br_este]
              and _acc.get("warehouses") == [wh_este], (s, _acc))
        s, j = req(member, "GET", "/api/org/users/%s/access" % co1)
        check("member: permisos de otro usuario 403", s == 403, (s, j))

        # IDs de otro tenant: el externo nunca ve lo de co1.
        s, j = req(outsider, "GET", "/api/org/warehouses/%s/locations" % wh_este)
        check("aislamiento: ID de otro tenant -> 404", s == 404, (s, j))
        s, j = req(outsider, "GET", "/api/org/branches")
        _oids = [b["id"] for b in (j.get("branches") or [])]
        check("aislamiento: externo sin asignaciones ve [] en SU empresa y nada de co1",
              s == 200 and _oids == [], (s, _oids))

        # Revocar sucursal arrastra sus almacenes en la misma operacion.
        s, j = req(admin, "DELETE", "/api/org/users/%s/branch-access/%s" % (member_id, br_este))
        check("revoke branch arrastra warehouses", s == 200 and (j.get("warehouses_revoked") or 0) >= 1, (s, j))
        s, j = req(member, "GET", "/api/org/warehouses")
        check("tras revoke: member sin almacenes", s == 200 and j.get("warehouses") == [], (s, j))
        req(admin, "POST", "/api/org/users/%s/branch-access" % member_id, {"branch_id": br_este})
        req(admin, "POST", "/api/org/users/%s/warehouse-access" % member_id, {"warehouse_id": wh_este})

        # ---------- estados inactivos: helpers operativos rechazan ----------
        s, j = req(admin, "POST", "/api/org/warehouses/%s/locations" % wh_este, {"name": "Pasillo 9", "code": "P9"})
        loc9 = (j.get("location") or {}).get("id")
        check("inactivos: fixture ubicacion P9 creada", s == 201 and loc9, (s, j))
        s, j = req(admin, "PATCH", "/api/org/warehouses/%s" % wh_este, {"active": False})
        check("inactivos: desactivar almacen Este", s == 200, (s, j))
        s, j = req(member, "GET", "/api/org/warehouses/%s/locations" % wh_este)
        check("inactivos: member pierde acceso operativo a almacen desactivado (403)", s == 403, (s, j))
        s, j = req(admin, "GET", "/api/org/warehouses/%s/locations" % wh_este)
        check("inactivos: helper operativo tambien rechaza al admin (403)", s == 403, (s, j))
        s, j = req(admin, "POST", "/api/org/warehouses/%s/locations" % wh_este, {"name": "X", "code": "PX"})
        check("inactivos: no se crean ubicaciones en almacen inactivo (400)", s == 400, (s, j))
        s, j = req(admin, "PATCH", "/api/org/locations/%s" % loc9, {"active": False})
        check("inactivos: desactivar ubicacion ok", s == 200, (s, j))
        s, j = req(admin, "PATCH", "/api/org/locations/%s" % loc9, {"active": True})
        check("inactivos: no reactivar ubicacion con almacen inactivo (400)", s == 400, (s, j))
        s, j = req(admin, "PATCH", "/api/org/warehouses/%s" % wh_este, {"active": True})
        check("inactivos: reactivar almacen (sucursal activa) ok", s == 200, (s, j))
        s, j = req(admin, "PATCH", "/api/org/locations/%s" % loc9, {"active": True})
        check("inactivos: reactivar ubicacion con cadena activa ok", s == 200, (s, j))
        # Cadena: sucursal inactiva bloquea almacen y ubicaciones aguas abajo.
        s, j = req(admin, "PATCH", "/api/org/branches/%s" % br_este, {"active": False})
        check("inactivos: desactivar sucursal Este", s == 200, (s, j))
        s, j = req(member, "GET", "/api/org/warehouses/%s/locations" % wh_este)
        check("inactivos: sucursal inactiva corta acceso del member (403)", s == 403, (s, j))
        s, j = req(admin, "POST", "/api/org/warehouses/%s/locations" % wh_este, {"name": "Y", "code": "PY"})
        check("inactivos: no crear ubicacion con sucursal inactiva (400)", s == 400, (s, j))
        s, j = req(admin, "PATCH", "/api/org/warehouses/%s" % wh_este, {"active": False})
        check("inactivos: desactivar almacen con sucursal inactiva ok (gestion)", s == 200, (s, j))
        s, j = req(admin, "PATCH", "/api/org/warehouses/%s" % wh_este, {"active": True})
        check("inactivos: no reactivar almacen con sucursal inactiva (400)", s == 400, (s, j))
        req(admin, "PATCH", "/api/org/branches/%s" % br_este, {"active": True})
        s, j = req(admin, "PATCH", "/api/org/warehouses/%s" % wh_este, {"active": True})
        check("inactivos: reactivar almacen tras reactivar sucursal ok", s == 200, (s, j))
        s, j = req(member, "GET", "/api/org/warehouses/%s/locations" % wh_este)
        check("inactivos: control member vuelve a 200 con cadena activa", s == 200, (s, j))
        # Las rutas administrativas siguen viendo/gestionando inactivos.
        s, j = req(admin, "GET", "/api/org/warehouses")
        check("inactivos: admin sigue viendo el almacen en el listado",
              s == 200 and any(w["id"] == wh_este for w in (j.get("warehouses") or [])), (s, [w.get("id") for w in (j.get("warehouses") or [])]))

        # ---------- booleanos estrictos (solo true/false JSON) ----------
        s, j = req(admin, "PATCH", "/api/org/branches/%s" % br_este, {"active": "false"})
        check("bool: active como texto 'false' -> 400 (no se desactiva)", s == 400, (s, j))
        s, j = req(admin, "GET", "/api/org/branches")
        check("bool: la sucursal sigue activa tras el intento invalido",
              any(b["id"] == br_este and b["active"] for b in (j.get("branches") or [])), j)
        s, j = req(admin, "PATCH", "/api/org/branches/%s" % br_este, {"is_default": "true"})
        check("bool: is_default como texto -> 400", s == 400, (s, j))
        s, j = req(admin, "POST", "/api/org/branches", {"name": "Bool", "code": "BOOLX", "is_default": "true"})
        check("bool: crear sucursal con is_default texto -> 400", s == 400, (s, j))
        s, j = req(admin, "POST", "/api/org/warehouses", {"branch_id": br_este, "name": "BoolWh", "code": "BW", "is_default": 1})
        check("bool: crear almacen con is_default entero -> 400", s == 400, (s, j))
        s, j = req(admin, "PATCH", "/api/org/warehouses/%s" % wh_este, {"active": 0})
        check("bool: warehouse active entero -> 400", s == 400, (s, j))
        s, j = req(admin, "PATCH", "/api/org/locations/%s" % loc9, {"active": "false"})
        check("bool: location active como texto -> 400", s == 400, (s, j))

        # ---------- membresia revocada: residual denegado + poda ----------
        tenant_path = os.path.join(work, "tenants", co1 + ".db")
        central_path = os.path.join(work, "erp.db")
        _c = sqlite3.connect(central_path)
        _c.execute("UPDATE memberships SET active=0 WHERE user_id=? AND company_id=?", (member_id, co1))
        _c.commit(); _c.close()
        s, j = req(member, "GET", "/api/org/branches")
        check("membresia revocada: permiso residual denegado (401/403)", s in (401, 403), s)
        _n = sqlite3.connect(tenant_path).execute(
            "SELECT COUNT(*) FROM user_branch_access WHERE user_id=?", (member_id,)).fetchone()[0]
        check("membresia revocada: la fila residual aun existe pre-poda", _n == 1, _n)
        s, j = req(admin, "GET", "/api/org/users")
        _n2 = sqlite3.connect(tenant_path).execute(
            "SELECT COUNT(*) FROM user_branch_access WHERE user_id=?", (member_id,)).fetchone()[0]
        check("poda admin: filas obsoletas eliminadas", s == 200 and _n2 == 0, (s, _n2))
        _c = sqlite3.connect(central_path)
        _c.execute("UPDATE memberships SET active=1 WHERE user_id=? AND company_id=?", (member_id, co1))
        _c.commit(); _c.close()
        s, j = req(member, "GET", "/api/org/branches")
        check("membresia reactivada: sin asignacion (podada) sigue fuera", s == 200 and j.get("branches") == [], (s, j))
        # Usuario desactivado globalmente: login rechazado.
        _c = sqlite3.connect(central_path)
        _c.execute("UPDATE users SET active=0 WHERE id=?", (member_id,))
        _c.commit(); _c.close()
        jar2 = {}
        s, j = req(jar2, "POST", "/api/login", {"username": "miembro@org.com", "password": "miembro123"})
        check("usuario desactivado globalmente: login denegado", s != 200, s)
        _c = sqlite3.connect(central_path)
        _c.execute("UPDATE users SET active=1 WHERE id=?", (member_id,))
        _c.commit(); _c.close()

        # Renombres simples para cubrir branch_update/warehouse_update.
        s, j = req(admin, "PATCH", "/api/org/branches/%s" % br_este, {"name": "Sucursal Este Norte"})
        check("branch: renombrar", s == 200 and (j.get("branch") or {}).get("name") == "Sucursal Este Norte", (s, j))
        s, j = req(admin, "PATCH", "/api/org/warehouses/%s" % wh_este, {"name": "Almacén Este Norte"})
        check("warehouse: renombrar", s == 200 and (j.get("warehouse") or {}).get("name") == "Almacén Este Norte", (s, j))

        # ---------- auditoria org.* ----------
        _c = sqlite3.connect(central_path)
        acts = {r[0] for r in _c.execute("SELECT DISTINCT action FROM audit_events WHERE action LIKE 'org.%'")}
        _c.close()
        for a in ("org.branch_create", "org.branch_update", "org.branch_deactivate", "org.branch_activate",
                  "org.warehouse_create", "org.warehouse_update", "org.location_create", "org.location_delete",
                  "org.access_grant_branch", "org.access_revoke_branch", "org.access_grant_warehouse",
                  "org.access_pruned", "org.admin_denied"):
            check("audit registrado: " + a, a in acts, sorted(acts))

        # ---------- migracion core v3 (runner real) ----------
        srv = load_server(work)
        os.makedirs(srv.TENANTS_DIR, exist_ok=True)

        def fresh_tenant(cid):
            conn = sqlite3.connect(srv.tenant_path(cid))
            conn.row_factory = sqlite3.Row
            srv._init_tenant(conn, cid)
            return conn

        def tversions(conn):
            return {r[0]: r[1] for r in conn.execute("SELECT scope, MAX(version) FROM schema_versions GROUP BY scope")}

        def fk_ok(path):
            c = sqlite3.connect(path)
            try:
                return c.execute("PRAGMA foreign_key_check").fetchall() == []
            finally:
                c.close()

        conn = fresh_tenant("co_fresh")
        check("migracion fresco: core 10 (v3 org + v4 contactos + v5 cierre + v6 productos + v7 imagenes) con defaults unicos",
              tversions(conn).get("core") == 10
              and conn.execute("SELECT COUNT(*) FROM branches WHERE is_default=1").fetchone()[0] == 1
              and conn.execute("SELECT COUNT(*) FROM warehouses").fetchone()[0] == 1)
        conn.close()
        _c2 = sqlite3.connect(srv.tenant_path("co_fresh")); _c2.row_factory = sqlite3.Row
        srv._init_tenant(_c2, "co_fresh"); _c2.close()
        check("migracion doble: defaults siguen siendo 1",
              sqlite3.connect(srv.tenant_path("co_fresh")).execute(
                  "SELECT COUNT(*) FROM branches").fetchone()[0] == 1)

        # Existente v2 con datos de modulos -> v3 conservando todo.
        shutil.copy(srv.tenant_path("co_fresh"), srv.tenant_path("co_up"))
        conn = sqlite3.connect(srv.tenant_path("co_up")); conn.row_factory = sqlite3.Row
        ts = "2026-12-01T00:00:00"
        conn.execute("INSERT INTO pay_employees (id,nombre,salario_cents,created_at,updated_at) "
                     "VALUES ('emp_v2','Viejo Org',100000,?,?)", (ts, ts))
        conn.execute("INSERT INTO exp_expenses (id,date,description,amount_cents,created_at,updated_at) "
                     "VALUES ('exp_v2','2026-12-01','gasto v2',5000,?,?)", (ts, ts))
        conn.execute("INSERT INTO f606_reports (id,period,name,created_at,updated_at) "
                     "VALUES ('r_v2','202612','Dic',?,?)", (ts, ts))
        for t in ("user_warehouse_access", "user_branch_access", "warehouse_locations", "warehouses", "branches"):
            conn.execute("DROP TABLE IF EXISTS %s" % t)
        conn.execute("DELETE FROM schema_versions WHERE scope='core' AND version>=3")
        conn.commit(); conn.close()
        conn = sqlite3.connect(srv.tenant_path("co_up")); conn.row_factory = sqlite3.Row
        srv._init_tenant(conn, "co_up")
        check("migracion existente: core 10 + datos de modulos intactos",
              tversions(conn).get("core") == 10
              and conn.execute("SELECT COUNT(*) FROM pay_employees WHERE id='emp_v2'").fetchone()[0] == 1
              and conn.execute("SELECT COUNT(*) FROM exp_expenses WHERE id='exp_v2'").fetchone()[0] == 1
              and conn.execute("SELECT COUNT(*) FROM f606_reports WHERE id='r_v2'").fetchone()[0] == 1
              and conn.execute("SELECT COUNT(*) FROM branches WHERE code='CM'").fetchone()[0] == 1)
        conn.close()
        check("migracion existente: foreign_key_check limpio", fk_ok(srv.tenant_path("co_up")))

        # Interrumpida: solo branches creada (con su semilla) -> completa sin duplicar.
        shutil.copy(srv.tenant_path("co_fresh"), srv.tenant_path("co_mid"))
        conn = sqlite3.connect(srv.tenant_path("co_mid")); conn.row_factory = sqlite3.Row
        conn.execute("DROP TABLE IF EXISTS user_warehouse_access")
        conn.execute("DROP TABLE IF EXISTS user_branch_access")
        conn.execute("DROP TABLE IF EXISTS warehouse_locations")
        conn.execute("DROP TABLE IF EXISTS warehouses")
        conn.execute("DELETE FROM schema_versions WHERE scope='core' AND version>=3")
        conn.commit(); conn.close()
        conn = sqlite3.connect(srv.tenant_path("co_mid")); conn.row_factory = sqlite3.Row
        srv._init_tenant(conn, "co_mid")
        check("migracion interrumpida: se completa sin duplicar defaults",
              tversions(conn).get("core") == 10
              and conn.execute("SELECT COUNT(*) FROM branches").fetchone()[0] == 1
              and conn.execute("SELECT COUNT(*) FROM warehouses WHERE id='wh_default'").fetchone()[0] == 1)
        conn.close()
        check("migracion interrumpida: foreign_key_check limpio", fk_ok(srv.tenant_path("co_mid")))

        # Rollback ante fallo: una vista llamada warehouses rompe el paso v3;
        # la version no se registra y no queda ninguna tabla creada a medias.
        shutil.copy(srv.tenant_path("co_fresh"), srv.tenant_path("co_bad"))
        conn = sqlite3.connect(srv.tenant_path("co_bad")); conn.row_factory = sqlite3.Row
        for t in ("user_warehouse_access", "user_branch_access", "warehouse_locations", "warehouses", "branches"):
            conn.execute("DROP TABLE IF EXISTS %s" % t)
        conn.execute("CREATE VIEW warehouses AS SELECT 1 AS id")
        conn.execute("DELETE FROM schema_versions WHERE scope='core' AND version>=3")
        conn.commit()
        _raised = False
        try:
            srv._init_tenant(conn, "co_bad")
        except Exception:
            _raised = True
        _tabs = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        check("migracion con fallo: excepcion, core sigue en 2 y sin tablas a medias",
              _raised and tversions(conn).get("core") == 2 and "branches" not in _tabs and "warehouse_locations" not in _tabs,
              (dict(tversions(conn)), sorted(_tabs)[:8]))
        conn.execute("DROP VIEW warehouses")
        conn.commit(); conn.close()
        conn = sqlite3.connect(srv.tenant_path("co_bad")); conn.row_factory = sqlite3.Row
        srv._init_tenant(conn, "co_bad")
        check("migracion tras retirar el obstaculo: completa a v5",
              tversions(conn).get("core") == 10
              and conn.execute("SELECT COUNT(*) FROM branches WHERE code='CM'").fetchone()[0] == 1)
        conn.close()

        # Helpers operativos a nivel unidad: inactivos y cadena, incluso bypass.
        _conn = sqlite3.connect(srv.tenant_path("co_fresh")); _conn.row_factory = sqlite3.Row
        _admin_u = {"id": "u-admin", "role": "admin", "company_id": "co_fresh", "is_super": True}
        check("helper: can_branch activo (bypass) True", srv._org_can_branch(_conn, _admin_u, "br_default") is True)
        _conn.execute("UPDATE branches SET active=0 WHERE id='br_default'"); _conn.commit()
        check("helper: sucursal inactiva -> can_branch False aun bypass",
              srv._org_can_branch(_conn, _admin_u, "br_default") is False)
        check("helper: sucursal inactiva corta can_warehouse (cadena)",
              srv._org_can_warehouse(_conn, _admin_u, "wh_default") is False)
        _conn.execute("UPDATE branches SET active=1 WHERE id='br_default'")
        _conn.execute("UPDATE warehouses SET active=0 WHERE id='wh_default'"); _conn.commit()
        check("helper: almacen inactivo -> can_warehouse False",
              srv._org_can_warehouse(_conn, _admin_u, "wh_default") is False)
        _conn.execute("INSERT INTO warehouse_locations (id,warehouse_id,name,code,active,created_at,updated_at) "
                      "VALUES ('loc_u','wh_default','U','U1',1,'2026-01-01T00:00:00','2026-01-01T00:00:00')")
        _conn.commit()
        check("helper: almacen inactivo -> can_location False (cadena)",
              srv._org_can_location(_conn, _admin_u, "loc_u") is False)
        _conn.execute("UPDATE warehouses SET active=1 WHERE id='wh_default'"); _conn.commit()
        check("helper: cadena activa -> can_location True",
              srv._org_can_location(_conn, _admin_u, "loc_u") is True)
        _conn.execute("UPDATE warehouse_locations SET active=0 WHERE id='loc_u'"); _conn.commit()
        check("helper: ubicacion inactiva -> can_location False",
              srv._org_can_location(_conn, _admin_u, "loc_u") is False)
        _conn.close()

        print("FALLOS:", fails if fails else "ninguno")
        return 1 if fails else 0
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()


if __name__ == "__main__":
    raise SystemExit(main())
