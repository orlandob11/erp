#!/usr/bin/env python3
"""Etapa 5: inventario centralizado por almacen y ubicacion (dominio + migracion v9).

Sobre una copia temporal del arbol:
- Migracion core v9 (runner real): fresco con tablas/triggers/columnas de
  lote-serie y ubicacion, reejecucion idempotente, upgrade v8->v9 con
  movimientos/saldos/transferencias/conteos historicos, reconstruccion por
  ubicacion y rollback completo ante fallo.
- Movimientos inmutables como fuente de verdad: entradas/salidas/ajustes/
  devoluciones, motivo obligatorio en ajustes, servicios/inactivos rechazados,
  stock insuficiente sin negativos, decimales exactos (sin float), lotes/series,
  sin edicion/borrado (HTTP 409 y triggers SQLite).
- Saldos como proyeccion transaccional: reconstruccion desde movimientos igual
  a saldos guardados, verificacion/reconstruccion administrativa y deteccion de
  discrepancias manipuladas.
- Transferencias atomicas enlazadas (salida+entrada), rollback ante fallo en
  BD, concurrencia de transferencias opuestas y sobregiros sin negativos.
- Reservas: no alteran existencia fisica; apartan disponible; liberacion y
  consumo atomico con salida fisica; concurrencia de reservas.
- Conteos fisicos: borrador con lineas, cierre con motivo obligatorio que
  genera ajustes solo por diferencias, cancelacion y bloqueo tras cerrar.
- Acceso operativo por almacen (admin todo; member solo asignados): listados
  filtrados, 403 en filtros/mutaciones ajenas, aislamiento entre tenants,
  auditoria durable inventory.* y reglas de lotes/series preparadas.

Uso:  python3 tests/inventory.py
"""
import importlib.util
import json
import os
import random
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from decimal import Decimal

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PORT = 18185
BASE = "http://127.0.0.1:%d/erp" % PORT
fails = []


def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else " :: " + str(extra)[:320]))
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


def _id(j, *keys):
    if isinstance(j, dict):
        for k in keys:
            if isinstance(j.get(k), dict) and j[k].get("id"):
                return j[k]["id"]
        if j.get("id"):
            return j["id"]
    return None


def load_server(work):
    spec = importlib.util.spec_from_file_location("inv_server", os.path.join(work, "server.py"))
    srv = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(srv)
    conn = srv.get_db()
    try:
        srv.discover_modules(conn)
    finally:
        conn.close()
    return srv


def main():
    tmp = tempfile.mkdtemp(prefix="erp-inv-")
    work = os.path.join(tmp, "erp")
    shutil.copytree(ROOT, work, ignore=shutil.ignore_patterns(
        ".git", "erp.db*", "uploads", "tenants", "__pycache__", "*.pyc", "backups"))
    env = dict(os.environ, PORT=str(PORT))
    proc = subprocess.Popen([sys.executable, "server.py"], cwd=work, env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    admin, member_no, member_one, member_wh, out_admin = {}, {}, {}, {}, {}
    try:
        for _ in range(80):
            try:
                s, _ = req(admin, "GET", "/api/health")
                if s == 200:
                    break
            except Exception:
                pass
            time.sleep(0.15)
        else:
            check("arranque", False, "sin respuesta")
            return 1

        s, j = req(admin, "POST", "/api/setup", {"name": "Admin", "username": "admin@inv.com",
                                                 "password": "admin12345", "company": "Inventario SRL"})
        check("setup admin (super)", s in (200, 201), (s, j))
        co1 = j["user"]["company_id"]
        for jar, uname, name, pwd in (
            (member_no, "mno@inv.com", "Miembro sin acceso", "member123"),
            (member_one, "mone@inv.com", "Miembro un almacen", "member123"),
            (member_wh, "mwh@inv.com", "Miembro dos almacenes", "member123"),
        ):
            s, j = req(admin, "POST", "/api/users", {"name": name, "username": uname,
                                                     "password": pwd, "role": "member"})
            uid = (j.get("user") or {}).get("id")
            s2, j2 = req(jar, "POST", "/api/login", {"username": uname, "password": pwd})
            check("crear/login " + uname, s == 201 and s2 == 200, (s, j, s2, j2))
            jar["_uid"] = uid
        s, j = req(admin, "POST", "/api/companies", {"name": "Otra Inventario SRL"})
        co2 = (j.get("company") or {}).get("id")
        s, j = req(admin, "POST", "/api/users", {"name": "Admin Otra", "username": "admin2@inv.com",
                                                 "password": "admin2pass", "role": "admin", "company_id": co2})
        check("super crea admin de otra empresa", s == 201, (s, j))
        s, j = req(out_admin, "POST", "/api/login", {"username": "admin2@inv.com", "password": "admin2pass"})
        check("login admin otra empresa", s == 200, (s, j))

        # ---------- organizacion: segunda sucursal/almacen, ubicaciones y accesos ----------
        s, j = req(admin, "POST", "/api/org/branches", {"name": "Sucursal Dos", "code": "S2"})
        br2 = _id(j, "branch")
        s2, j2 = req(admin, "POST", "/api/org/warehouses", {"branch_id": br2, "name": "Almacen Dos", "code": "W2"})
        wh2 = _id(j2, "warehouse")
        check("organizacion: segunda sucursal y almacen", s == 201 and s2 == 201 and br2 and wh2, (s, j, s2, j2))
        wh1 = "wh_default"; br1 = "br_default"
        s, j = req(admin, "POST", "/api/org/warehouses/%s/locations" % wh1,
                   {"name": "Pasillo 1", "code": "P1"})
        loc1 = _id(j, "location")
        s2, j2 = req(admin, "POST", "/api/org/warehouses/%s/locations" % wh2,
                     {"name": "Pasillo 2", "code": "P2"})
        loc2 = _id(j2, "location")
        s3, j3 = req(admin, "POST", "/api/org/warehouses/%s/locations" % wh1,
                     {"name": "Pasillo 1B", "code": "P1B"})
        loc1b = _id(j3, "location")
        s3b, j3b = req(admin, "POST", "/api/org/warehouses/%s/locations" % wh1,
                       {"name": "Pasillo Inactivo", "code": "P0"})
        loc_off = _id(j3b, "location")
        s4, j4 = req(admin, "PATCH", "/api/org/locations/%s" % loc_off, {"active": False})
        check("organizacion: ubicaciones en ambos almacenes + dos en wh1 + inactiva",
              s == 201 and s2 == 201 and s3 == 201 and s3b == 201 and s4 == 200
              and loc1 and loc1b and loc2 and loc_off, (s, j, s2, j2, s3, j3, s4, j4))
        # member_one: solo sucursal/almacen 1; member_wh: ambos
        for uid, branches, whs in (
            (member_one["_uid"], [br1], [wh1]),
            (member_wh["_uid"], [br1, br2], [wh1, wh2]),
        ):
            ok = True
            for bid in branches:
                st, _ = req(admin, "POST", "/api/org/users/%s/branch-access" % uid, {"branch_id": bid})
                ok = ok and st == 200
            for wid in whs:
                st, _ = req(admin, "POST", "/api/org/users/%s/warehouse-access" % uid, {"warehouse_id": wid})
                ok = ok and st == 200
            check("accesos por almacen asignados a %s" % uid, ok)

        # ---------- permisos / almacenes visibles ----------
        s, j = req({}, "GET", "/api/inventory/warehouses")
        check("inventario: anonimo 401 en warehouses", s == 401, (s, j))
        for path in ("/api/inventory/balances", "/api/inventory/movements", "/api/inventory/reservations",
                     "/api/inventory/transfers", "/api/inventory/counts"):
            s, j = req({}, "GET", path)
            check("inventario: anonimo 401 en " + path, s == 401, (s, j))
        s, j = req(member_no, "GET", "/api/inventory/warehouses")
        check("member sin asignacion: warehouses []", s == 200 and j.get("warehouses") == [], (s, j))
        s, j = req(member_one, "GET", "/api/inventory/warehouses")
        check("member con un almacen: solo wh_default",
              s == 200 and [w["id"] for w in j.get("warehouses") or []] == [wh1], (s, j))
        s, j = req(member_wh, "GET", "/api/inventory/warehouses")
        check("member con dos almacenes: ambos",
              s == 200 and {w["id"] for w in j.get("warehouses") or []} == {wh1, wh2}, (s, j))

        # ---------- catalogo base ----------
        s, j = req(admin, "POST", "/api/products", {"name": "Harina", "code": "HAR-1", "unit_id": "uom_kg"})
        prod_a = _id(j, "product"); var_a = ((j.get("product") or {}).get("variants") or [{}])[0].get("id")
        check("catalogo: producto Harina + variante predeterminada", s == 201 and prod_a and var_a, (s, j))
        s, j = req(admin, "POST", "/api/products/%s/variants" % prod_a,
                   {"name": "Saco 25kg", "sku": "HAR-25", "attributes": {"empaque": "Saco 25kg"}})
        var_a2 = _id(j, "variant")
        check("catalogo: segunda variante", s == 201 and var_a2, (s, j))
        s, j = req(admin, "POST", "/api/products", {"name": "Aceite", "code": "ACE-1", "unit_id": "uom_l"})
        prod_b = _id(j, "product"); var_b = ((j.get("product") or {}).get("variants") or [{}])[0].get("id")
        check("catalogo: producto Aceite", s == 201 and prod_b and var_b, (s, j))
        s, j = req(admin, "POST", "/api/products", {"name": "Instalacion", "type": "service", "unit_id": "uom_und"})
        prod_srv = _id(j, "product"); var_srv = ((j.get("product") or {}).get("variants") or [{}])[0].get("id")
        check("catalogo: servicio", s == 201 and prod_srv and var_srv, (s, j))
        s, j = req(admin, "GET", "/api/products?q=Harina")
        check("catalogo: busqueda lista producto", s == 200 and any(p["id"] == prod_a for p in j.get("products") or []), (s, j))

        # ---------- movimientos manuales / exactitud / validaciones ----------
        s, j = req(member_no, "POST", "/api/inventory/movements",
                   {"variant_id": var_a, "warehouse_id": wh1, "movement_type": "in", "quantity": "5"})
        check("movimiento: member sin acceso -> 403", s == 403 and j.get("code") == "warehouse_denied", (s, j))
        s, j = req(member_no, "GET", "/api/inventory/balances")
        check("member sin acceso: balances [] (listado filtrado)",
              s == 200 and j.get("balances") == [] and (j.get("pagination") or {}).get("total") == 0, (s, j))
        s, j = req(member_no, "GET", "/api/inventory/balances?warehouse_id=" + wh1)
        check("member sin acceso: filtro explicito -> 403", s == 403, (s, j))
        s, j = req(member_one, "GET", "/api/inventory/balances?warehouse_id=" + wh2)
        check("member un almacen: filtro de almacen ajeno -> 403", s == 403, (s, j))

        s, j = req(admin, "POST", "/api/inventory/movements",
                   {"variant_id": var_a, "warehouse_id": wh1, "movement_type": "in",
                    "quantity": "10.5", "reason": "compra inicial"})
        mov_in = _id(j, "movement")
        _mv = j.get("movement") or {}; _bal = j.get("balance") or {}
        check("movimiento: entrada 10.5 exacta sin ubicacion (bucket almacen) y saldo proyectado",
              s == 201 and mov_in and _mv.get("movement_type") == "in" and _mv.get("quantity") == "10.5"
              and _bal.get("quantity") == "10.5" and _bal.get("available") == "10.5"
              and _bal.get("reserved") == "0" and _mv.get("location_id") == ""
              and _bal.get("location_id") == "" and _mv.get("product_name") == "Harina", (s, j))
        s, j = req(member_one, "POST", "/api/inventory/movements",
                   {"variant_id": var_b, "warehouse_id": wh1, "movement_type": "in",
                    "quantity": "0.1", "reason": "fraccion"})
        check("movimiento: member con acceso registra entrada (decimal 0.1)",
              s == 201 and (j.get("balance") or {}).get("quantity") == "0.1", (s, j))
        s, j = req(admin, "POST", "/api/inventory/movements",
                   {"variant_id": var_b, "warehouse_id": wh1, "movement_type": "in", "quantity": "0.2"})
        check("saldo decimal exacto: 0.1 + 0.2 = 0.3 (sin float)",
              s == 201 and (j.get("balance") or {}).get("quantity") == "0.3", (s, j))
        for label, payload in (
            ("negativa en entrada", {"quantity": "-1"}),
            ("cero", {"quantity": 0}),
            ("bool", {"quantity": True}),
            ("texto no numerico", {"quantity": "abc"}),
            ("precision absurda", {"quantity": "1e20"}),
        ):
            body = {"variant_id": var_a, "warehouse_id": wh1, "movement_type": "in"}
            body.update(payload)
            s, j = req(admin, "POST", "/api/inventory/movements", body)
            check("movimiento: cantidad invalida (%s) -> 400" % label, s == 400, (s, j))
        s, j = req(admin, "POST", "/api/inventory/movements",
                   {"variant_id": var_srv, "warehouse_id": wh1, "movement_type": "in", "quantity": "1"})
        check("movimiento: servicio no maneja inventario -> 400", s == 400 and "servicio" in str(j.get("error", "")).lower(), (s, j))
        s, j = req(admin, "POST", "/api/inventory/movements",
                   {"variant_id": var_a, "warehouse_id": "wh_nope", "movement_type": "in", "quantity": "1"})
        check("movimiento: almacen inexistente -> 404", s == 404, (s, j))
        s, j = req(admin, "POST", "/api/inventory/movements",
                   {"variant_id": "pvr_nope", "warehouse_id": wh1, "movement_type": "in", "quantity": "1"})
        check("movimiento: variante inexistente -> 404", s == 404, (s, j))
        s, j = req(admin, "POST", "/api/inventory/movements",
                   {"variant_id": var_a, "warehouse_id": wh1, "movement_type": "in", "quantity": "1",
                    "location_id": loc2})
        check("movimiento: ubicacion de otro almacen -> 400", s == 400, (s, j))
        s, j = req(admin, "POST", "/api/inventory/movements",
                   {"variant_id": var_a, "warehouse_id": wh1, "movement_type": "in", "quantity": "1",
                    "location_id": loc_off})
        check("movimiento: ubicacion inactiva -> 400", s == 400, (s, j))
        s, j = req(admin, "POST", "/api/inventory/movements",
                   {"variant_id": var_a, "warehouse_id": wh1, "movement_type": "in", "quantity": "1",
                    "lot_code": "L-2026-01", "serial_code": "S-0001"})
        check("movimiento: columnas preparadas de lote/serie se guardan",
              s == 201 and (j.get("movement") or {}).get("lot_code") == "L-2026-01"
              and (j.get("movement") or {}).get("serial_code") == "S-0001", (s, j))

        s, j = req(admin, "POST", "/api/inventory/movements",
                   {"variant_id": var_a, "warehouse_id": wh1, "movement_type": "out",
                    "quantity": "3.3", "reason": "consumo"})
        check("movimiento: salida 3.3 exacta", s == 201 and (j.get("movement") or {}).get("quantity") == "-3.3"
              and (j.get("balance") or {}).get("quantity") == "8.2", (s, j))
        s, j = req(admin, "POST", "/api/inventory/movements",
                   {"variant_id": var_a, "warehouse_id": wh1, "movement_type": "out", "quantity": "100"})
        check("movimiento: salida mayor al saldo -> 409 insufficient_stock",
              s == 409 and j.get("code") == "insufficient_stock", (s, j))
        s, j = req(member_one, "GET", "/api/inventory/balances?variant_id=%s&warehouse_id=%s" % (var_a, wh1))
        check("movimiento fallido no altera saldo", s == 200 and (j.get("balances") or [{}])[0].get("quantity") == "8.2", (s, j))
        s, j = req(admin, "POST", "/api/inventory/movements",
                   {"variant_id": var_a, "warehouse_id": wh1, "movement_type": "adjustment", "quantity": "-2.5"})
        check("ajuste manual sin motivo -> 400", s == 400 and "motivo" in str(j.get("error", "")).lower(), (s, j))
        s, j = req(admin, "POST", "/api/inventory/movements",
                   {"variant_id": var_a, "warehouse_id": wh1, "movement_type": "adjustment",
                    "quantity": "-2.5", "reason": "merma"})
        check("ajuste manual negativo con motivo -> saldo 5.7",
              s == 201 and (j.get("movement") or {}).get("quantity") == "-2.5"
              and (j.get("balance") or {}).get("quantity") == "5.7", (s, j))
        s, j = req(admin, "POST", "/api/inventory/movements",
                   {"variant_id": var_a, "warehouse_id": wh1, "movement_type": "return", "quantity": "0.3"})
        check("devolucion: entrada positiva -> 6", s == 201 and (j.get("balance") or {}).get("quantity") == "6", (s, j))
        s, j = req(admin, "POST", "/api/inventory/movements",
                   {"variant_id": var_a2, "warehouse_id": wh1, "movement_type": "in", "quantity": "4"})
        check("variante secundaria recibe saldo independiente",
              s == 201 and (j.get("balance") or {}).get("variant_id") == var_a2
              and (j.get("balance") or {}).get("quantity") == "4", (s, j))

        # desactivar producto impide movimientos nuevos de sus variantes
        s, j = req(admin, "PATCH", "/api/products/%s" % prod_b, {"active": False})
        s2, j2 = req(admin, "POST", "/api/inventory/movements",
                     {"variant_id": var_b, "warehouse_id": wh1, "movement_type": "in", "quantity": "1"})
        check("movimiento: producto/variante inactiva -> 400", s == 200 and s2 == 400, (s, j, s2, j2))
        req(admin, "PATCH", "/api/products/%s" % prod_b, {"active": True})

        # inmutabilidad HTTP + triggers SQLite
        s, j = req(admin, "PATCH", "/api/inventory/movements/" + mov_in, {"quantity": "999"})
        check("movimiento: PATCH -> 409 inmutable", s == 409 and j.get("code") == "immutable", (s, j))
        s, j = req(admin, "DELETE", "/api/inventory/movements/" + mov_in)
        check("movimiento: DELETE -> 409 inmutable", s == 409 and j.get("code") == "immutable", (s, j))
        s, j = req(member_no, "GET", "/api/inventory/movements/" + mov_in)
        check("movimiento: detalle de almacen sin acceso -> 403", s == 403, (s, j))
        s, j = req(member_one, "GET", "/api/inventory/movements/" + mov_in)
        check("movimiento: member con acceso lee detalle", s == 200 and (j.get("movement") or {}).get("id") == mov_in, (s, j))

        # buscador global: no filtra por alto el acceso por almacen
        s, j = req(member_no, "GET", "/api/search?q=Harina")
        check("buscador: member sin acceso no ve inventario en resultados",
              s == 200 and not any(str(i.get("url", "")).startswith("/erp/modules/inventario")
                                   for i in (j.get("items") or [])), (s, j))
        s, j = req(member_one, "GET", "/api/search?q=Harina")
        check("buscador: member con acceso ve inventario en resultados",
              s == 200 and any(str(i.get("url", "")).startswith("/erp/modules/inventario")
                               for i in (j.get("items") or [])), (s, j))

        # listado, filtros y paginacion
        s, j = req(member_one, "GET", "/api/inventory/movements?limit=2&offset=0")
        _pg = j.get("pagination") or {}
        check("movimientos: paginacion real limit/offset/total/has_more",
              s == 200 and len(j.get("movements") or []) == 2 and _pg.get("limit") == 2
              and _pg.get("total", 0) > 2 and _pg.get("has_more") is True, (s, _pg))
        s, j = req(admin, "GET", "/api/inventory/movements?movement_type=adjustment")
        check("movimientos: filtro por tipo",
              s == 200 and j.get("movements") and all(m["movement_type"] == "adjustment" for m in j["movements"]), (s, j))
        s, j = req(admin, "GET", "/api/inventory/movements?q=HAR-25")
        check("movimientos: busqueda por SKU", s == 200 and any(m["variant_id"] == var_a2 for m in j.get("movements") or []), (s, j))
        _day = (j.get("movements") or [{}])[0].get("created_at", "")[:10]
        s, j = req(admin, "GET", "/api/inventory/movements?from=%s&to=%s" % (_day, _day))
        check("movimientos: filtro de fecha valido", s == 200 and len(j.get("movements") or []) > 0, (s, _day))
        s, j = req(admin, "GET", "/api/inventory/movements?from=2026-99-99")
        check("movimientos: fecha invalida -> 400", s == 400, (s, j))
        s, j = req(admin, "GET", "/api/inventory/movements?movement_type=nope")
        check("movimientos: tipo invalido -> 400", s == 400, (s, j))
        s, j = req(admin, "GET", "/api/inventory/movements?limit=0")
        check("movimientos: limit invalido -> 400", s == 400, (s, j))

        # ---------- existencias reales por ubicacion ----------
        s, j = req(admin, "GET", "/api/inventory/locations")
        _loc_ids = {x["id"] for x in j.get("locations") or []}
        check("ubicaciones: lookup devuelve ubicaciones activas accesibles",
              s == 200 and {loc1, loc1b, loc2} <= _loc_ids and loc_off not in _loc_ids, (s, sorted(_loc_ids)))
        s, j = req(member_one, "GET", "/api/inventory/locations")
        check("ubicaciones: member de un almacen solo ve las de su almacen",
              s == 200 and {loc1, loc1b} <= {x["id"] for x in j.get("locations") or []}
              and all(x["warehouse_id"] == wh1 for x in j.get("locations") or []), (s, j))
        s, j = req(member_no, "GET", "/api/inventory/locations")
        check("ubicaciones: member sin acceso no ve ubicaciones", s == 200 and j.get("locations") == [], (s, j))

        s, j = req(admin, "POST", "/api/products", {"name": "Ubicado", "code": "UBI-1", "unit_id": "uom_und"})
        prod_u = _id(j, "product"); var_u = ((j.get("product") or {}).get("variants") or [{}])[0].get("id")
        check("ubicacion: producto Ubicado", s == 201 and prod_u and var_u, (s, j))
        s, j = req(admin, "POST", "/api/products/%s/variants" % prod_u,
                   {"name": "Grande", "sku": "UBI-G", "attributes": {"tamano": "Grande"}})
        var_u2 = _id(j, "variant")
        check("ubicacion: segunda variante Ubicado", s == 201 and var_u2, (s, j))
        for wh, loc, qty in ((wh1, loc1, "10"), (wh1, loc1b, "4"), (wh1, "", "3"), (wh2, loc2, "2")):
            body = {"variant_id": var_u, "warehouse_id": wh, "movement_type": "in", "quantity": qty}
            if loc:
                body["location_id"] = loc
            st, jj = req(admin, "POST", "/api/inventory/movements", body)
            check("ubicacion: entrada %s en %s/%s" % (qty, wh, loc or "sin"), st == 201, (st, jj))
        s, j = req(admin, "GET", "/api/inventory/balances?variant_id=%s" % var_u)
        _rows_b = j.get("balances") or []
        _by_loc = {(b["warehouse_id"], b["location_id"]): b for b in _rows_b}
        check("ubicacion: saldos separados por bucket variante x almacen x ubicacion",
              s == 200 and len(_rows_b) == 4
              and _by_loc[(wh1, loc1)]["quantity"] == "10"
              and _by_loc[(wh1, loc1b)]["quantity"] == "4"
              and _by_loc[(wh1, "")]["quantity"] == "3"
              and _by_loc[(wh2, loc2)]["quantity"] == "2"
              and _by_loc[(wh1, loc1)]["location_name"] == "Pasillo 1", (s, _rows_b))
        s, j = req(admin, "GET", "/api/inventory/balances?variant_id=%s&branch_id=%s" % (var_u, br1))
        _br_rows = j.get("balances") or []
        check("ubicacion: filtro por sucursal y sucursal/almacen en respuesta",
              s == 200 and len(_br_rows) == 3
              and all(x.get("branch_id") == br1 and x.get("branch_name") == "Casa Matriz" for x in _br_rows),
              (s, _br_rows))
        s, j = req(admin, "GET", "/api/inventory/balances?variant_id=%s&branch_id=%s" % (var_u, br2))
        check("ubicacion: filtro por sucursal 2 solo devuelve el saldo de wh2",
              s == 200 and len(j.get("balances") or []) == 1
              and j["balances"][0]["warehouse_id"] == wh2
              and j["balances"][0]["branch_name"] == "Sucursal Dos", (s, j))
        s, j = req(admin, "GET", "/api/inventory/balances?warehouse_id=%s&location_id=%s" % (wh1, loc1))
        check("ubicacion: filtro por almacen y ubicacion",
              s == 200 and len(j.get("balances") or []) == 1
              and (j["balances"][0]["location_id"] == loc1 and j["balances"][0]["quantity"] == "10"), (s, j))
        s, j = req(admin, "GET", "/api/inventory/balances?warehouse_id=%s&aggregate=warehouse" % wh1)
        _agg = next((b for b in (j.get("balances") or []) if b["variant_id"] == var_u), {})
        check("ubicacion: saldo agregado por almacen = suma exacta de ubicaciones (10+4+3=17)",
              s == 200 and _agg.get("quantity") == "17" and _agg.get("reserved") == "0"
              and _agg.get("available") == "17" and _agg.get("locations_count") == 3, (s, _agg))
        s, j = req(admin, "POST", "/api/inventory/movements",
                   {"variant_id": var_u, "warehouse_id": wh1, "location_id": loc1,
                    "movement_type": "out", "quantity": "2"})
        check("ubicacion: salida con ubicacion solo modifica ese bucket",
              s == 201 and (j.get("balance") or {}).get("location_id") == loc1
              and (j.get("balance") or {}).get("quantity") == "8", (s, j))
        s, j = req(admin, "GET", "/api/inventory/balances?variant_id=%s&warehouse_id=%s" % (var_u, wh1))
        _map_after = {b["location_id"]: b["quantity"] for b in j.get("balances") or []}
        check("ubicacion: otros buckets intactos tras salida",
              _map_after.get(loc1) == "8" and _map_after.get(loc1b) == "4" and _map_after.get("") == "3", _map_after)
        s, j = req(admin, "POST", "/api/inventory/movements",
                   {"variant_id": var_u, "warehouse_id": wh1, "location_id": loc1,
                    "movement_type": "out", "quantity": "99"})
        check("ubicacion: stock insuficiente en ubicacion rechazado sin tocar otros buckets",
              s == 409 and j.get("code") == "insufficient_stock", (s, j))
        # reserva por ubicacion
        s, j = req(admin, "POST", "/api/inventory/reservations",
                   {"variant_id": var_u, "warehouse_id": wh1, "location_id": loc1,
                    "quantity": "2", "reason": "reserva loc1"})
        rloc = _id(j, "reservation")
        _bd = j.get("balance") or {}
        check("ubicacion: reserva asociada a ubicacion aparta solo ese bucket",
              s == 201 and rloc and (j.get("reservation") or {}).get("location_id") == loc1
              and _bd.get("location_id") == loc1 and _bd.get("quantity") == "8"
              and _bd.get("reserved") == "2" and _bd.get("available") == "6", (s, j))
        s, j = req(admin, "GET", "/api/inventory/balances?variant_id=%s&warehouse_id=%s" % (var_u, wh1))
        _mres = {b["location_id"]: (b["quantity"], b["reserved"], b["available"]) for b in j["balances"]}
        check("ubicacion: reserva no afecta disponibilidad de otras ubicaciones",
              _mres.get(loc1) == ("8", "2", "6") and _mres.get(loc1b) == ("4", "0", "4")
              and _mres.get("") == ("3", "0", "3"), _mres)
        s, j = req(admin, "POST", "/api/inventory/reservations",
                   {"variant_id": var_u, "warehouse_id": wh1, "location_id": loc1b, "quantity": "5"})
        check("ubicacion: no se reserva mas que el saldo de esa ubicacion -> 409",
              s == 409 and j.get("code") == "insufficient_available", (s, j))
        s, j = req(admin, "POST", "/api/inventory/reservations",
                   {"variant_id": var_u, "warehouse_id": wh1, "location_id": loc1b, "quantity": "4"})
        rloc2 = _id(j, "reservation")
        s, j = req(admin, "GET", "/api/inventory/balances?warehouse_id=%s&aggregate=warehouse" % wh1)
        _agg2 = next((b for b in (j.get("balances") or []) if b["variant_id"] == var_u), {})
        check("ubicacion: reservas agregadas por almacen suman ubicaciones (2+4=6)",
              rloc2 and _agg2.get("reserved") == "6" and _agg2.get("available") == "9", _agg2)
        s, j = req(admin, "GET", "/api/inventory/reservations?location_id=%s" % loc1)
        check("ubicacion: listado de reservas filtrable por ubicacion",
              s == 200 and [r["id"] for r in j.get("reservations") or []] == [rloc], (s, j))
        s, j = req(admin, "POST", "/api/inventory/reservations/%s/consume" % rloc, {})
        check("ubicacion: consumir reserva descuenta el bucket de la ubicacion",
              s == 200 and (j.get("movement") or {}).get("location_id") == loc1
              and (j.get("movement") or {}).get("quantity") == "-2"
              and (j.get("balance") or {}).get("quantity") == "6"
              and (j.get("balance") or {}).get("reserved") == "0", (s, j))
        req(admin, "POST", "/api/inventory/reservations/%s/release" % rloc2, {})
        s, j = req(admin, "GET", "/api/inventory/movements?warehouse_id=%s&location_id=%s" % (wh1, loc1))
        check("ubicacion: movimientos filtrables por almacen y ubicacion",
              s == 200 and len(j.get("movements") or []) >= 3
              and all(m["location_id"] == loc1 for m in j.get("movements") or []), (s, j))
        # reconstruccion por ubicacion
        s, j = req(admin, "GET", "/api/inventory/balances/verify")
        check("ubicacion: verify consistente con proyeccion por ubicacion",
              s == 200 and j.get("ok") is True, (s, j))
        _c = sqlite3.connect(os.path.join(work, "tenants", co1 + ".db"))
        _c.execute("UPDATE stock_balances SET quantity='999' WHERE variant_id=? AND warehouse_id=? AND location_id=?",
                   (var_u, wh1, loc1b))
        _c.commit(); _c.close()
        s, j = req(admin, "GET", "/api/inventory/balances/verify")
        check("ubicacion: verify detecta discrepancia con location_id",
              s == 200 and j.get("ok") is False and any(
                  d["location_id"] == loc1b and d["variant_id"] == var_u and d["stored"] == "999"
                  for d in j.get("discrepancies") or []), (s, j))
        s, j = req(admin, "POST", "/api/inventory/balances/rebuild", {})
        check("ubicacion: rebuild repara saldo desde movimientos conservando ubicacion",
              s == 200 and j.get("repaired") is True, (s, j))
        s, j = req(admin, "GET", "/api/inventory/balances?variant_id=%s&warehouse_id=%s&location_id=%s" % (var_u, wh1, loc1b))
        check("ubicacion: saldo reconstruido de loc1b = 4", s == 200 and (j.get("balances") or [{}])[0].get("quantity") == "4", (s, j))
        # transferencia atomica entre ubicaciones del mismo almacen
        s, j = req(admin, "POST", "/api/inventory/transfers",
                   {"origin_warehouse_id": wh1, "destination_warehouse_id": wh1,
                    "origin_location_id": loc1, "destination_location_id": loc1b,
                    "reason": "reubicacion", "lines": [{"variant_id": var_u, "quantity": "1.5"}]})
        trf_loc = _id(j, "transfer")
        check("ubicacion: transferencia entre ubicaciones del mismo almacen nace en borrador",
              s == 201 and trf_loc and (j.get("transfer") or {}).get("status") == "draft"
              and len((j.get("transfer") or {}).get("lines") or []) == 1, (s, j))
        s, j = req(admin, "POST", "/api/inventory/transfers/%s/confirm" % trf_loc, {})
        _tl = (j.get("transfer") or {}).get("lines") or []
        check("ubicacion: confirmar mueve solo los buckets de origen y destino (atomicamente)",
              s == 200 and (j.get("transfer") or {}).get("status") == "confirmed"
              and len(_tl) == 1
              and (_tl[0].get("out_movement") or {}).get("location_id") == loc1
              and (_tl[0].get("in_movement") or {}).get("location_id") == loc1b
              and (_tl[0].get("out_movement") or {}).get("quantity") == "-1.5"
              and (_tl[0].get("in_movement") or {}).get("quantity") == "1.5", (s, j))
        s, j = req(admin, "GET", "/api/inventory/balances?variant_id=%s&warehouse_id=%s" % (var_u, wh1))
        _ma = {b["location_id"]: b["quantity"] for b in j["balances"]}
        check("ubicacion: saldos tras transferencia interna (loc1 4.5, loc1b 5.5, sin ubicacion 3)",
              _ma.get(loc1) == "4.5" and _ma.get(loc1b) == "5.5" and _ma.get("") == "3", _ma)
        s, j = req(admin, "POST", "/api/inventory/transfers",
                   {"origin_warehouse_id": wh1, "destination_warehouse_id": wh1,
                    "origin_location_id": loc1, "destination_location_id": loc1,
                    "lines": [{"variant_id": var_u, "quantity": "1"}]})
        check("ubicacion: transferencia al mismo bucket -> 400", s == 400, (s, j))

        # ---------- transferencias con cabecera y lineas (DRAFT/CONFIRMED/CANCELLED) ----------
        s, j = req(admin, "GET", "/api/inventory/balances?variant_id=%s&warehouse_id=%s" % (var_a, wh1))
        _ba_wh1 = (j.get("balances") or [{}])[0].get("quantity")
        check("transferencia: saldo inicial var_a wh1 = 6", _ba_wh1 == "6", _ba_wh1)
        s, j = req(admin, "POST", "/api/inventory/transfers",
                   {"origin_warehouse_id": wh1, "destination_warehouse_id": wh2,
                    "reason": "traslado multiple", "note": "cabecera v9",
                    "lines": [{"variant_id": var_a, "quantity": "2"},
                              {"variant_id": var_a2, "quantity": "1"}]})
        trf1 = _id(j, "transfer")
        _t = j.get("transfer") or {}
        check("transferencia: POST crea borrador con multiples lineas sin mover stock",
              s == 201 and trf1 and _t.get("status") == "draft" and _t.get("lines_count") == 2
              and len(_t.get("lines") or []) == 2
              and all(not l.get("out_movement_id") for l in _t["lines"]), (s, j))
        s, j = req(admin, "GET", "/api/inventory/balances?variant_id=%s&warehouse_id=%s" % (var_a, wh1))
        check("transferencia: borrador no altera saldos", s == 200 and (j.get("balances") or [{}])[0].get("quantity") == "6", (s, j))
        # lineas editables solo en borrador: add/patch/delete
        s, j = req(admin, "POST", "/api/inventory/transfers/%s/lines" % trf1,
                   {"variant_id": var_b, "quantity": "0.3", "origin_location_id": loc1b})
        _lid = _id(j, "line")
        check("transferencia: agregar linea en borrador", s == 201 and _lid and (j.get("transfer") or {}).get("lines_count") == 3, (s, j))
        s, j = req(admin, "PATCH", "/api/inventory/transfers/%s/lines/%s" % (trf1, _lid),
                   {"quantity": "0.25"})
        _ln = next((x for x in (j.get("transfer") or {}).get("lines") or [] if x["id"] == _lid), {})
        check("transferencia: modificar cantidad de linea en borrador",
              s == 200 and _ln.get("quantity") == "0.25", (s, j))
        s, j = req(admin, "DELETE", "/api/inventory/transfers/%s/lines/%s" % (trf1, _lid))
        check("transferencia: eliminar linea en borrador",
              s == 200 and all(x["id"] != _lid for x in (j.get("transfer") or {}).get("lines") or [])
              and (j.get("transfer") or {}).get("lines_count") == 2, (s, j))
        s, j = req(admin, "PATCH", "/api/inventory/transfers/%s" % trf1,
                   {"note": "cabecera editada", "lines": [{"variant_id": var_a, "quantity": "2"},
                                                         {"variant_id": var_a2, "quantity": "1.5"}]})
        check("transferencia: PATCH de cabecera/lineas en borrador",
              s == 200 and (j.get("transfer") or {}).get("note") == "cabecera editada"
              and (j.get("transfer") or {}).get("lines_count") == 2
              and any(l["variant_id"] == var_a2 and l["quantity"] == "1.5"
                      for l in (j.get("transfer") or {}).get("lines") or []), (s, j))
        # member sin acceso al destino no crea ni confirma
        s, j = req(member_one, "POST", "/api/inventory/transfers",
                   {"origin_warehouse_id": wh1, "destination_warehouse_id": wh2,
                    "lines": [{"variant_id": var_a, "quantity": "1"}]})
        check("transferencia: member sin acceso al destino -> 403", s == 403, (s, j))
        # confirmacion atomica
        s, j = req(admin, "POST", "/api/inventory/transfers/%s/confirm" % trf1, {})
        _t = j.get("transfer") or {}
        _lines = _t.get("lines") or []
        check("transferencia: confirmar genera salida+entrada por cada linea y enlaza movimientos",
              s == 200 and _t.get("status") == "confirmed" and _t.get("confirmed_at")
              and len(_lines) == 2
              and all(l.get("out_movement_id") and l.get("in_movement_id") for l in _lines)
              and all((l.get("out_movement") or {}).get("movement_type") == "transfer_out"
                      and (l.get("in_movement") or {}).get("movement_type") == "transfer_in"
                      and (l.get("out_movement") or {}).get("source_id") == trf1
                      and (l.get("in_movement") or {}).get("source_id") == trf1
                      and (l.get("out_movement") or {}).get("quantity") == "-" + l["quantity"]
                      and (l.get("in_movement") or {}).get("quantity") == l["quantity"] for l in _lines), (s, j))
        s, j = req(admin, "GET", "/api/inventory/balances?variant_id=%s&warehouse_id=%s" % (var_a, wh1))
        _b1 = (j.get("balances") or [{}])[0].get("quantity")
        s, j = req(admin, "GET", "/api/inventory/balances?variant_id=%s&warehouse_id=%s" % (var_a2, wh1))
        _b2 = (j.get("balances") or [{}])[0].get("quantity")
        s, j = req(admin, "GET", "/api/inventory/balances?variant_id=%s&warehouse_id=%s" % (var_a, wh2))
        _b3 = (j.get("balances") or [{}])[0].get("quantity")
        s, j = req(admin, "GET", "/api/inventory/balances?variant_id=%s&warehouse_id=%s" % (var_a2, wh2))
        _b4 = (j.get("balances") or [{}])[0].get("quantity")
        check("transferencia: saldos origen/destino actualizados por cada linea",
              _b1 == "4" and _b2 == "2.5" and _b3 == "2" and _b4 == "1.5", (_b1, _b2, _b3, _b4))
        # doble confirmacion y edicion/borrado post-confirmacion
        s, j = req(admin, "POST", "/api/inventory/transfers/%s/confirm" % trf1, {})
        check("transferencia: confirmar dos veces -> 409 already_confirmed",
              s == 409 and j.get("code") == "already_confirmed", (s, j))
        s, j = req(admin, "PATCH", "/api/inventory/transfers/%s" % trf1, {"note": "hack"})
        check("transferencia: PATCH confirmada -> 409", s == 409, (s, j))
        s, j = req(admin, "DELETE", "/api/inventory/transfers/%s" % trf1)
        check("transferencia: DELETE confirmada -> 409", s == 409, (s, j))
        s, j = req(admin, "POST", "/api/inventory/transfers/%s/cancel" % trf1, {})
        check("transferencia: cancelar confirmada -> 409", s == 409, (s, j))
        s, j = req(admin, "POST", "/api/inventory/transfers/%s/lines" % trf1,
                   {"variant_id": var_b, "quantity": "1"})
        check("transferencia: agregar linea a confirmada -> 409", s == 409, (s, j))
        # member con acceso a ambos almacenes: borrador + confirmar
        s, j = req(member_wh, "POST", "/api/inventory/transfers",
                   {"origin_warehouse_id": wh2, "destination_warehouse_id": wh1,
                    "reason": "retorno", "lines": [{"variant_id": var_a, "quantity": "0.5"}]})
        trf_m = _id(j, "transfer")
        s2, j2 = req(member_wh, "POST", "/api/inventory/transfers/%s/confirm" % trf_m, {})
        check("transferencia: member con acceso a ambos almacenes crea y confirma",
              s == 201 and trf_m and s2 == 200
              and (j2.get("transfer") or {}).get("status") == "confirmed", (s, j, s2, j2))
        s, j = req(admin, "GET", "/api/inventory/balances?variant_id=%s&warehouse_id=%s" % (var_a, wh2))
        check("transferencia: saldo wh2 var_a baja a 1.5", s == 200 and (j.get("balances") or [{}])[0].get("quantity") == "1.5", (s, j))
        s, j = req(member_wh, "GET", "/api/inventory/transfers")
        check("transferencia: listado member_wh incluye ambas", s == 200 and len(j.get("transfers") or []) >= 2, (s, j))
        s, j = req(member_one, "GET", "/api/inventory/transfers")
        _mt = j.get("transfers") or []
        check("transferencia: member solo ve transferencias de almacenes accesibles",
              s == 200 and all(t["origin_warehouse_id"] == wh1 and t["destination_warehouse_id"] == wh1
                               for t in _mt) and all(t["id"] != trf1 for t in _mt), (s, _mt))
        s, j = req(member_one, "GET", "/api/inventory/transfers/" + trf1)
        check("transferencia: detalle ajeno a member -> 403", s == 403, (s, j))
        s, j = req(admin, "GET", "/api/inventory/transfers/" + trf1)
        check("transferencia: detalle incluye lineas y movimientos enlazados",
              s == 200 and (j.get("transfer") or {}).get("id") == trf1
              and len((j["transfer"].get("lines") or [])[0].get("out_movement") or {}) > 0, (s, j))
        # atomicidad: una linea insuficiente revierte todas
        _mov_before = sqlite3.connect(os.path.join(work, "tenants", co1 + ".db")).execute(
            "SELECT COUNT(*) FROM stock_movements").fetchone()[0]
        s, j = req(admin, "POST", "/api/inventory/transfers",
                   {"origin_warehouse_id": wh1, "destination_warehouse_id": wh2,
                    "lines": [{"variant_id": var_a, "quantity": "1"},
                              {"variant_id": var_a2, "quantity": "999"}]})
        trf_ins = _id(j, "transfer")
        s2, j2 = req(admin, "POST", "/api/inventory/transfers/%s/confirm" % trf_ins, {})
        _mov_after = sqlite3.connect(os.path.join(work, "tenants", co1 + ".db")).execute(
            "SELECT COUNT(*) FROM stock_movements").fetchone()[0]
        s3, j3 = req(admin, "GET", "/api/inventory/transfers/" + trf_ins)
        check("transferencia: una linea insuficiente revierte toda la confirmacion y queda borrador",
              s == 201 and s2 == 409 and j2.get("code") == "insufficient_stock"
              and _mov_after == _mov_before
              and (j3.get("transfer") or {}).get("status") == "draft"
              and all(not l.get("out_movement_id") for l in (j3.get("transfer") or {}).get("lines") or []),
              (s, s2, j2, _mov_before, _mov_after, j3))
        # rollback completo cuando falla la segunda linea a nivel BD (trigger)
        # reemplazar lineas del borrador por una linea valida + una que fallará en BD
        s, j = req(admin, "PATCH", "/api/inventory/transfers/%s" % trf_ins,
                   {"lines": [{"variant_id": var_a, "quantity": "1"},
                              {"variant_id": var_a2, "quantity": "1"}]})
        _c = sqlite3.connect(os.path.join(work, "tenants", co1 + ".db"), timeout=5)
        _c.execute("CREATE TRIGGER inv_fail_trf_line BEFORE INSERT ON stock_movements "
                   "WHEN NEW.variant_id='%s' AND NEW.source_type='transfer' "
                   "BEGIN SELECT RAISE(ABORT, 'fallo simulado linea'); END" % var_a2)
        _c.commit(); _c.close()
        _c = sqlite3.connect(os.path.join(work, "tenants", co1 + ".db"))
        _mov_before = _c.execute("SELECT COUNT(*) FROM stock_movements").fetchone()[0]
        _ba1_before = _c.execute(
            "SELECT quantity FROM stock_balances WHERE variant_id=? AND warehouse_id=? AND location_id=''",
            (var_a, wh1)).fetchone()[0]
        _c.close()
        s, j = req(admin, "POST", "/api/inventory/transfers/%s/confirm" % trf_ins, {})
        _c = sqlite3.connect(os.path.join(work, "tenants", co1 + ".db"))
        _mov_after = _c.execute("SELECT COUNT(*) FROM stock_movements").fetchone()[0]
        _ba1_after = _c.execute(
            "SELECT quantity FROM stock_balances WHERE variant_id=? AND warehouse_id=? AND location_id=''",
            (var_a, wh1)).fetchone()[0]
        _c.execute("DROP TRIGGER inv_fail_trf_line"); _c.commit(); _c.close()
        s2, j2 = req(admin, "GET", "/api/inventory/transfers/" + trf_ins)
        check("transferencia: fallo de BD en una linea revierte movimientos/saldos de todo el lote",
              s == 500 and _mov_after == _mov_before and _ba1_after == _ba1_before
              and (j2.get("transfer") or {}).get("status") == "draft",
              (s, _mov_before, _mov_after, _ba1_before, _ba1_after))
        # borrar borrador permitido; cancelar borrador y bloqueos
        s, j = req(admin, "DELETE", "/api/inventory/transfers/" + trf_ins)
        check("transferencia: borrador puede eliminarse", s == 200 and j.get("ok") is True, (s, j))
        s, j = req(admin, "POST", "/api/inventory/transfers",
                   {"origin_warehouse_id": wh1, "destination_warehouse_id": wh2,
                    "lines": [{"variant_id": var_a, "quantity": "1"}]})
        trf_c = _id(j, "transfer")
        s, j = req(admin, "POST", "/api/inventory/transfers/%s/cancel" % trf_c, {})
        check("transferencia: cancelar borrador -> cancelled sin movimientos",
              s == 200 and (j.get("transfer") or {}).get("status") == "cancelled"
              and (j.get("transfer") or {}).get("cancelled_at"), (s, j))
        s, j = req(admin, "POST", "/api/inventory/transfers/%s/confirm" % trf_c, {})
        check("transferencia: confirmar cancelada -> 409", s == 409, (s, j))
        s, j = req(admin, "PATCH", "/api/inventory/transfers/%s" % trf_c, {"note": "x"})
        check("transferencia: PATCH cancelada -> 409", s == 409, (s, j))
        s, j = req(admin, "DELETE", "/api/inventory/transfers/" + trf_c)
        check("transferencia: DELETE cancelada -> 409", s == 409, (s, j))

        # concurrencia de transferencias opuestas y sobregiros (POST con confirm=true)
        s, j = req(admin, "POST", "/api/products", {"name": "Concurrente", "unit_id": "uom_und"})
        prod_c = _id(j, "product"); var_c = ((j.get("product") or {}).get("variants") or [{}])[0].get("id")
        req(admin, "POST", "/api/inventory/movements",
            {"variant_id": var_c, "warehouse_id": wh1, "movement_type": "in", "quantity": "5"})
        req(admin, "POST", "/api/inventory/movements",
            {"variant_id": var_c, "warehouse_id": wh2, "movement_type": "in", "quantity": "5"})
        barrier = threading.Barrier(2)
        res = []

        def _opp(i):
            jar = dict(admin)
            barrier.wait()
            st, jj = req(jar, "POST", "/api/inventory/transfers",
                        {"origin_warehouse_id": wh1 if i == 0 else wh2,
                         "destination_warehouse_id": wh2 if i == 0 else wh1,
                         "reason": "opuesta", "confirm": True,
                         "lines": [{"variant_id": var_c, "quantity": "5"}]})
            res.append((st, jj))

        ths = [threading.Thread(target=_opp, args=(i,)) for i in range(2)]
        for t in ths:
            t.start()
        for t in ths:
            t.join()
        _c = sqlite3.connect(os.path.join(work, "tenants", co1 + ".db"))
        _cb = {r[1]: r[0] for r in _c.execute(
            "SELECT quantity,warehouse_id FROM stock_balances WHERE variant_id=? AND location_id=''",
            (var_c,)).fetchall()}
        _ct = _c.execute(
            "SELECT COUNT(DISTINCT t.id) FROM stock_transfers t JOIN stock_transfer_lines l "
            "ON l.transfer_id=t.id WHERE l.variant_id=? AND t.status='confirmed'", (var_c,)).fetchone()[0]
        _c.close()
        check("concurrencia: transferencias opuestas sin negativos ni perdida de stock",
              len(res) == 2 and all(st in (201, 409) for st, _ in res)
              and Decimal(_cb.get(wh1, "0")) >= 0 and Decimal(_cb.get(wh2, "0")) >= 0
              and Decimal(_cb.get(wh1, "0")) + Decimal(_cb.get(wh2, "0")) == Decimal("10")
              and _ct == sum(1 for st, _ in res if st == 201), (res, _cb, _ct))
        # 5 hilos intentan sacar 3 de un saldo de 5: exactamente 1 puede
        req(admin, "POST", "/api/products", {"name": "Sobregiro", "unit_id": "uom_und"})
        s, j = req(admin, "GET", "/api/products?q=Sobregiro")
        prod_o = (j.get("products") or [{}])[0].get("id")
        s, j = req(admin, "GET", "/api/products/" + prod_o)
        var_o = ((j.get("product") or {}).get("variants") or [{}])[0].get("id")
        req(admin, "POST", "/api/inventory/movements",
            {"variant_id": var_o, "warehouse_id": wh1, "movement_type": "in", "quantity": "5"})
        barrier2 = threading.Barrier(5); res2 = []

        def _over(i):
            jar = dict(admin)
            barrier2.wait()
            st, jj = req(jar, "POST", "/api/inventory/transfers",
                        {"origin_warehouse_id": wh1, "destination_warehouse_id": wh2,
                         "reason": "carrera", "confirm": True,
                         "lines": [{"variant_id": var_o, "quantity": "3"}]})
            res2.append(st)

        ths = [threading.Thread(target=_over, args=(i,)) for i in range(5)]
        for t in ths:
            t.start()
        for t in ths:
            t.join()
        s, j = req(admin, "GET", "/api/inventory/balances?variant_id=%s&warehouse_id=%s" % (var_o, wh1))
        _rest = (j.get("balances") or [{}])[0].get("quantity")
        check("concurrencia: 5 transferencias por 3 sobre saldo 5 -> solo 1 gana, resto 409 y saldo 2",
              res2.count(201) == 1 and res2.count(409) == 4 and _rest == "2", (res2, _rest))

        # ---------- reservas ----------
        s, j = req(admin, "GET", "/api/inventory/balances?variant_id=%s&warehouse_id=%s" % (var_a, wh2))
        _start_bal = (j.get("balances") or [{}])[0]
        s, j = req(member_one, "POST", "/api/inventory/reservations",
                   {"variant_id": var_a, "warehouse_id": wh1, "quantity": "1.5", "reason": "pedido"})
        res1 = _id(j, "reservation")
        _bd = j.get("balance") or {}
        check("reserva: no altera existencia fisica, aparta disponible",
              s == 201 and res1 and _bd.get("quantity") == "4.5"
              and _bd.get("reserved") == "1.5" and _bd.get("available") == "3", (s, j))
        s, j = req(admin, "GET", "/api/inventory/reservations?status=active")
        check("reserva: listado filtrado por estado activo", s == 200 and any(r["id"] == res1 for r in j.get("reservations") or []), (s, j))
        s, j = req(admin, "POST", "/api/inventory/reservations",
                   {"variant_id": var_a, "warehouse_id": wh1, "quantity": "4", "reason": "excede"})
        check("reserva: excede disponible -> 409 insufficient_available",
              s == 409 and j.get("code") == "insufficient_available", (s, j))
        s, j = req(member_no, "POST", "/api/inventory/reservations",
                   {"variant_id": var_a, "warehouse_id": wh1, "quantity": "1"})
        check("reserva: member sin acceso -> 403", s == 403, (s, j))
        s, j = req(admin, "POST", "/api/inventory/reservations",
                   {"variant_id": var_srv, "warehouse_id": wh1, "quantity": "1"})
        check("reserva: servicio rechazado -> 400", s == 400, (s, j))
        s, j = req(admin, "POST", "/api/inventory/reservations",
                   {"variant_id": var_a, "warehouse_id": wh1, "quantity": "0"})
        check("reserva: cantidad cero -> 400", s == 400, (s, j))
        s, j = req(admin, "PATCH", "/api/inventory/reservations/" + res1, {"quantity": "9"})
        check("reserva: PATCH -> 409 inmutable", s == 409, (s, j))
        s, j = req(admin, "DELETE", "/api/inventory/reservations/" + res1)
        check("reserva: DELETE -> 409 inmutable", s == 409, (s, j))
        s, j = req(admin, "POST", "/api/inventory/reservations/%s/release" % res1, {})
        check("reserva: liberar devuelve disponible sin tocar fisico",
              s == 200 and (j.get("reservation") or {}).get("status") == "released"
              and (j.get("balance") or {}).get("quantity") == "4.5"
              and (j.get("balance") or {}).get("reserved") == "0"
              and (j.get("balance") or {}).get("available") == "4.5", (s, j))
        s, j = req(admin, "POST", "/api/inventory/reservations/%s/release" % res1, {})
        check("reserva: liberar dos veces -> 409", s == 409, (s, j))
        s, j = req(admin, "POST", "/api/inventory/reservations",
                   {"variant_id": var_a, "warehouse_id": wh1, "quantity": "2",
                    "reason": "despacho", "source_id": "PED-7"})
        res2id = _id(j, "reservation")
        check("reserva: segunda reserva con referencia", s == 201 and (j.get("reservation") or {}).get("source_id") == "PED-7", (s, j))
        s, j = req(admin, "POST", "/api/inventory/reservations/%s/consume" % res2id, {})
        _mv = j.get("movement") or {}; _rs = j.get("reservation") or {}; _bd = j.get("balance") or {}
        check("reserva: consumir genera salida fisica y conserva disponible",
              s == 200 and _rs.get("status") == "consumed"
              and _rs.get("consumed_movement_id") == _mv.get("id")
              and _mv.get("movement_type") == "reservation_out" and _mv.get("quantity") == "-2"
              and _mv.get("source_type") == "reservation" and _mv.get("source_id") == res2id
              and _bd.get("quantity") == "2.5" and _bd.get("reserved") == "0"
              and _bd.get("available") == "2.5", (s, j))
        s, j = req(admin, "POST", "/api/inventory/reservations/%s/consume" % res2id, {})
        check("reserva: consumir dos veces -> 409", s == 409, (s, j))
        # concurrencia de reservas sobre stock limitado
        req(admin, "POST", "/api/products", {"name": "Reservable", "unit_id": "uom_und"})
        s, j = req(admin, "GET", "/api/products?q=Reservable")
        prod_r = (j.get("products") or [{}])[0].get("id")
        s, j = req(admin, "GET", "/api/products/" + prod_r)
        var_r = ((j.get("product") or {}).get("variants") or [{}])[0].get("id")
        req(admin, "POST", "/api/inventory/movements",
            {"variant_id": var_r, "warehouse_id": wh1, "movement_type": "in", "quantity": "5"})
        barrier3 = threading.Barrier(6); res3 = []

        def _reserve(i):
            jar = dict(admin)
            barrier3.wait()
            st, jj = req(jar, "POST", "/api/inventory/reservations",
                        {"variant_id": var_r, "warehouse_id": wh1, "quantity": "2"})
            res3.append(st)

        ths = [threading.Thread(target=_reserve, args=(i,)) for i in range(6)]
        for t in ths:
            t.start()
        for t in ths:
            t.join()
        s, j = req(admin, "GET", "/api/inventory/balances?variant_id=%s&warehouse_id=%s" % (var_r, wh1))
        _rb = (j.get("balances") or [{}])[0]
        check("concurrencia: reservas no exceden disponible (2 ganan de 6, reservado 4)",
              res3.count(201) == 2 and res3.count(409) == 4 and _rb.get("reserved") == "4"
              and _rb.get("available") == "1" and _rb.get("quantity") == "5", (res3, _rb))

        # ---------- conteos fisicos ----------
        s, j = req(admin, "GET", "/api/inventory/balances?variant_id=%s&warehouse_id=%s" % (var_a, wh1))
        _ba1 = (j.get("balances") or [{}])[0].get("quantity")
        s, j = req(admin, "GET", "/api/inventory/balances?variant_id=%s&warehouse_id=%s" % (var_a2, wh1))
        _ba2 = (j.get("balances") or [{}])[0].get("quantity")
        check("conteo: saldos previos disponibles", _ba1 == "2.5" and _ba2 == "2.5", (_ba1, _ba2))
        s, j = req(admin, "POST", "/api/inventory/counts",
                   {"warehouse_id": wh1, "note": "conteo mensual",
                    "lines": [{"variant_id": var_a, "counted_quantity": "3"},
                              {"variant_id": var_a2, "counted_quantity": "2.5"}]})
        cnt1 = _id(j, "count")
        _ct = j.get("count") or {}
        check("conteo: borrador con lineas y diferencia calculada",
              s == 201 and cnt1 and _ct.get("status") == "draft" and len(_ct.get("lines") or []) == 2
              and any(l["variant_id"] == var_a and l["counted_quantity"] == "3"
                      and l["expected_quantity"] == "2.5" and l["difference_quantity"] == "0.5"
                      for l in _ct["lines"]), (s, j))
        s, j = req(admin, "POST", "/api/inventory/counts",
                   {"warehouse_id": wh1, "lines": [{"variant_id": var_a, "counted_quantity": "1"},
                                                   {"variant_id": var_a, "counted_quantity": "2"}]})
        check("conteo: variantes duplicadas -> 400", s == 400, (s, j))
        s, j = req(admin, "POST", "/api/inventory/counts",
                   {"warehouse_id": wh1, "lines": [{"variant_id": var_srv, "counted_quantity": "1"}]})
        check("conteo: servicio rechazado -> 400", s == 400, (s, j))
        s, j = req(admin, "POST", "/api/inventory/counts",
                   {"warehouse_id": wh1, "lines": [{"variant_id": var_a, "counted_quantity": "-1"}]})
        check("conteo: cantidad contada negativa -> 400", s == 400, (s, j))
        s, j = req(admin, "POST", "/api/inventory/counts/%s/lines" % cnt1,
                   {"variant_id": var_b, "counted_quantity": "0"})
        _ln = _id(j, "line")
        check("conteo: agregar linea contada 0 valida", s == 201 and _ln, (s, j))
        s, j = req(admin, "POST", "/api/inventory/counts/%s/lines" % cnt1,
                   {"variant_id": var_b, "counted_quantity": "0"})
        check("conteo: linea duplicada -> 409", s == 409, (s, j))
        s, j = req(admin, "PATCH", "/api/inventory/counts/%s/lines/%s" % (cnt1, _ln),
                   {"counted_quantity": "0.3"})
        check("conteo: actualizar cantidad de linea", s == 200 and any(
            l["id"] == _ln and l["counted_quantity"] == "0.3" for l in (j.get("count") or {}).get("lines") or []), (s, j))
        s, j = req(admin, "DELETE", "/api/inventory/counts/%s/lines/%s" % (cnt1, _ln))
        check("conteo: eliminar linea en borrador", s == 200 and all(
            l["id"] != _ln for l in (j.get("count") or {}).get("lines") or []), (s, j))
        s, j = req(admin, "PATCH", "/api/inventory/counts/" + cnt1, {"note": "conteo actualizado"})
        check("conteo: editar nota en borrador", s == 200 and (j.get("count") or {}).get("note") == "conteo actualizado", (s, j))
        s, j = req(member_no, "POST", "/api/inventory/counts/%s/close" % cnt1, {"reason": "x"})
        check("conteo: member sin acceso no cierra -> 403", s == 403, (s, j))
        s, j = req(member_one, "POST", "/api/inventory/counts/%s/close" % cnt1, {})
        check("conteo: cerrar sin motivo -> 400", s == 400, (s, j))
        s, j = req(admin, "POST", "/api/inventory/counts/%s/close" % cnt1, {"reason": "conteo mensual"})
        _cc = j.get("count") or {}
        check("conteo: cerrar genera solo ajustes por diferencias (var_a) y motivo",
              s == 200 and _cc.get("status") == "closed" and _cc.get("reason") == "conteo mensual"
              and (j.get("adjustments")) == 1 and len(j.get("movements") or []) == 1
              and j["movements"][0]["movement_type"] == "count_adjustment"
              and j["movements"][0]["source_type"] == "count" and j["movements"][0]["source_id"] == cnt1
              and j["movements"][0]["quantity"] == "0.5"
              and j["movements"][0]["reason"] == "conteo mensual", (s, j))
        s, j = req(admin, "GET", "/api/inventory/balances?variant_id=%s&warehouse_id=%s" % (var_a, wh1))
        check("conteo: saldo ajustado al contado (3)", s == 200 and (j.get("balances") or [{}])[0].get("quantity") == "3", (s, j))
        s, j = req(admin, "GET", "/api/inventory/balances?variant_id=%s&warehouse_id=%s" % (var_a2, wh1))
        check("conteo: linea sin diferencia conserva saldo (2.5)", s == 200 and (j.get("balances") or [{}])[0].get("quantity") == "2.5", (s, j))
        s, j = req(admin, "PATCH", "/api/inventory/counts/" + cnt1, {"note": "no"})
        check("conteo: PATCH tras cerrar -> 409", s == 409, (s, j))
        s, j = req(admin, "POST", "/api/inventory/counts/%s/lines" % cnt1, {"variant_id": var_b, "counted_quantity": "1"})
        check("conteo: agregar linea tras cerrar -> 409", s == 409, (s, j))
        s, j = req(admin, "POST", "/api/inventory/counts/%s/close" % cnt1, {"reason": "otra"})
        check("conteo: cerrar dos veces -> 409", s == 409, (s, j))
        s, j = req(admin, "DELETE", "/api/inventory/counts/" + cnt1)
        check("conteo: no se elimina fisicamente -> 409", s == 409, (s, j))
        s, j = req(member_one, "POST", "/api/inventory/counts",
                   {"warehouse_id": wh1, "lines": [{"variant_id": var_b, "counted_quantity": "0.3"}]})
        cnt2 = _id(j, "count")
        check("conteo: member con acceso crea borrador", s == 201 and cnt2, (s, j))
        s, j = req(member_one, "POST", "/api/inventory/counts/%s/cancel" % cnt2, {"reason": "duplicado"})
        check("conteo: cancelar borrador sin movimientos",
              s == 200 and (j.get("count") or {}).get("status") == "cancelled"
              and (j.get("count") or {}).get("reason") == "duplicado", (s, j))
        s, j = req(admin, "POST", "/api/inventory/counts/%s/cancel" % cnt2, {})
        check("conteo: cancelar dos veces -> 409", s == 409, (s, j))
        s, j = req(member_one, "POST", "/api/inventory/counts",
                   {"warehouse_id": wh2, "lines": [{"variant_id": var_b, "counted_quantity": "0"}]})
        check("conteo: member sin acceso al almacen -> 403", s == 403, (s, j))

        # ---------- conteos: integridad temporal ante movimientos posteriores ----------
        s, j = req(admin, "POST", "/api/products", {"name": "Temporal", "code": "TMP-CNT", "unit_id": "uom_und"})
        prod_t = _id(j, "product"); var_t = ((j.get("product") or {}).get("variants") or [{}])[0].get("id")
        req(admin, "POST", "/api/inventory/movements",
            {"variant_id": var_t, "warehouse_id": wh1, "movement_type": "in", "quantity": "10"})
        s, j = req(admin, "POST", "/api/inventory/counts",
                   {"warehouse_id": wh1, "note": "conteo temporal",
                    "lines": [{"variant_id": var_t, "counted_quantity": "9"}]})
        cnt_t = _id(j, "count")
        _lt = ((j.get("count") or {}).get("lines") or [{}])[0]
        check("conteo temporal: linea guarda saldo y rowid de referencia verificables",
              s == 201 and cnt_t and _lt.get("reference_balance") == "10"
              and int(_lt.get("reference_movement_rowid") or 0) > 0 and _lt.get("reference_at")
              and _lt.get("expected_quantity") == "10" and _lt.get("difference_quantity") == "-1", (s, j))
        # 1) entrada posterior a la captura
        s, j = req(admin, "POST", "/api/inventory/movements",
                   {"variant_id": var_t, "warehouse_id": wh1, "movement_type": "in", "quantity": "2"})
        check("conteo temporal: entrada mientras el conteo esta abierto", s == 201, (s, j))
        _n_mov = sqlite3.connect(os.path.join(work, "tenants", co1 + ".db")).execute(
            "SELECT COUNT(*) FROM stock_movements").fetchone()[0]
        s, j = req(admin, "POST", "/api/inventory/counts/%s/close" % cnt_t, {"reason": "conteo temporal"})
        _n_mov2 = sqlite3.connect(os.path.join(work, "tenants", co1 + ".db")).execute(
            "SELECT COUNT(*) FROM stock_movements").fetchone()[0]
        _movs = (((j.get("details") or {}).get("lines") or [{}])[0].get("subsequent_movements") or [])
        check("conteo temporal: cierre rechazado por entrada posterior (count_stale, sin ajustes)",
              s == 409 and j.get("code") == "count_stale" and _n_mov2 == _n_mov
              and any(m["movement_type"] == "in" and m["quantity"] == "2" for m in _movs), (s, j))
        s, j = req(admin, "GET", "/api/inventory/counts/" + cnt_t)
        check("conteo temporal: el borrador sigue editable tras rechazo",
              s == 200 and (j.get("count") or {}).get("status") == "draft", (s, j))
        # reconciliacion: actualizar linea recaptura saldo (12) y rowid
        _lid_t = ((j.get("count") or {}).get("lines") or [{}])[0].get("id")
        s, j = req(admin, "PATCH", "/api/inventory/counts/%s/lines/%s" % (cnt_t, _lid_t),
                   {"counted_quantity": "11"})
        _lt = ((j.get("count") or {}).get("lines") or [{}])[0]
        check("conteo temporal: reconciliar linea recaptura referencia actual (12)",
              s == 200 and _lt.get("reference_balance") == "12"
              and int(_lt.get("reference_movement_rowid") or 0) > 0
              and _lt.get("difference_quantity") == "-1", (s, j))
        # 2) salida posterior
        s, j = req(admin, "POST", "/api/inventory/movements",
                   {"variant_id": var_t, "warehouse_id": wh1, "movement_type": "out", "quantity": "1"})
        check("conteo temporal: salida mientras el conteo esta abierto", s == 201, (s, j))
        s, j = req(admin, "POST", "/api/inventory/counts/%s/close" % cnt_t, {"reason": "conteo temporal"})
        _movs = (((j.get("details") or {}).get("lines") or [{}])[0].get("subsequent_movements") or [])
        check("conteo temporal: cierre rechazado por salida posterior",
              s == 409 and j.get("code") == "count_stale"
              and any(m["movement_type"] == "out" and m["quantity"] == "-1" for m in _movs), (s, j))
        req(admin, "PATCH", "/api/inventory/counts/%s/lines/%s" % (cnt_t, _lid_t),
            {"counted_quantity": "10"})
        # 3) transferencia posterior (salida en wh1)
        s, j = req(admin, "POST", "/api/inventory/transfers",
                   {"origin_warehouse_id": wh1, "destination_warehouse_id": wh2,
                    "reason": "mientras conteo", "confirm": True,
                    "lines": [{"variant_id": var_t, "quantity": "2"}]})
        check("conteo temporal: transferencia confirmada mientras el conteo esta abierto",
              s == 201 and (j.get("transfer") or {}).get("status") == "confirmed", (s, j))
        s, j = req(admin, "POST", "/api/inventory/counts/%s/close" % cnt_t, {"reason": "conteo temporal"})
        _movs = (((j.get("details") or {}).get("lines") or [{}])[0].get("subsequent_movements") or [])
        check("conteo temporal: cierre rechazado por transferencia posterior",
              s == 409 and j.get("code") == "count_stale"
              and any(m["movement_type"] == "transfer_out" and m["quantity"] == "-2" for m in _movs), (s, j))
        # reconciliar tras la transferencia: saldo actual wh1 = 9; contar 8 -> diferencia -1
        req(admin, "PATCH", "/api/inventory/counts/%s/lines/%s" % (cnt_t, _lid_t),
            {"counted_quantity": "8"})
        s, j = req(admin, "POST", "/api/inventory/counts/%s/close" % cnt_t, {"reason": "conteo conciliado"})
        _ct = j.get("count") or {}; _lt = ((_ct.get("lines") or [{}])[0])
        check("conteo temporal: cierre conciliado genera ajuste final y conserva evidencia",
              s == 200 and _ct.get("status") == "closed" and j.get("adjustments") == 1
              and _lt.get("reference_balance") == "9" and _lt.get("counted_quantity") == "8"
              and _lt.get("expected_quantity") == "9" and _lt.get("difference_quantity") == "-1"
              and _lt.get("final_balance") == "8" and _lt.get("adjustment_movement_id")
              and (_lt.get("subsequent_movements") or []) == []
              and (j.get("movements") or [{}])[0].get("movement_type") == "count_adjustment"
              and (j.get("movements") or [{}])[0].get("quantity") == "-1", (s, j))
        s, j = req(admin, "GET", "/api/inventory/balances?variant_id=%s&warehouse_id=%s" % (var_t, wh1))
        check("conteo temporal: saldo final ajustado = 8", s == 200 and (j.get("balances") or [{}])[0].get("quantity") == "8", (s, j))
        s, j = req(admin, "POST", "/api/inventory/counts/%s/close" % cnt_t, {"reason": "doble"})
        check("conteo temporal: doble cierre sigue bloqueado -> 409", s == 409, (s, j))
        # cierre concurrente sobre un borrador: solo uno gana
        s, j = req(admin, "POST", "/api/inventory/counts",
                   {"warehouse_id": wh1, "lines": [{"variant_id": var_t, "counted_quantity": "8"}]})
        cnt_cc = _id(j, "count")
        barrier_c = threading.Barrier(2); res_c = []
        def _close_race(i):
            jar = dict(admin); barrier_c.wait()
            st, jj = req(jar, "POST", "/api/inventory/counts/%s/close" % cnt_cc, {"reason": "carrera"})
            res_c.append((st, jj))
        ths = [threading.Thread(target=_close_race, args=(i,)) for i in range(2)]
        for t in ths: t.start()
        for t in ths: t.join()
        check("conteo temporal: dos cierres concurrentes -> solo uno cierra, el otro 409",
              sorted(st for st, _ in res_c) == [200, 409], res_c)

        # ---------- saldos: verificacion, reconstruccion y propiedad ----------
        s, j = req(member_one, "GET", "/api/inventory/balances/verify")
        check("saldos: verificar solo admin -> 403", s == 403, (s, j))
        s, j = req(admin, "GET", "/api/inventory/balances/verify")
        check("saldos: verificacion consistente tras operaciones",
              s == 200 and j.get("ok") is True and j.get("discrepancies") == []
              and j.get("movements_count", 0) > 10, (s, j))
        # construir secuencia pseudoaleatoria de movimientos y comparar suma exacta vs saldo
        req(admin, "POST", "/api/products", {"name": "Propiedad", "unit_id": "uom_und"})
        s, j = req(admin, "GET", "/api/products?q=Propiedad")
        prod_p = (j.get("products") or [{}])[0].get("id")
        s, j = req(admin, "GET", "/api/products/" + prod_p)
        var_p = ((j.get("product") or {}).get("variants") or [{}])[0].get("id")
        rnd = random.Random(20261231)
        expected = {wh1: Decimal("0"), wh2: Decimal("0")}
        for step in range(36):
            if rnd.random() < 0.65:
                w = rnd.choice([wh1, wh2])
                q = Decimal(rnd.randint(1, 40)) / Decimal(10)
                st, jj = req(admin, "POST", "/api/inventory/movements",
                             {"variant_id": var_p, "warehouse_id": w, "movement_type": "in",
                              "quantity": str(q)})
                if st == 201:
                    expected[w] += q
            else:
                w = rnd.choice([wh1, wh2])
                maxout = min(expected[w], Decimal("3"))
                if maxout <= 0:
                    continue
                q = maxout
                st, jj = req(admin, "POST", "/api/inventory/movements",
                             {"variant_id": var_p, "warehouse_id": w, "movement_type": "out",
                              "quantity": str(q)})
                if st == 201:
                    expected[w] -= q
        _c = sqlite3.connect(os.path.join(work, "tenants", co1 + ".db"))
        _sum_rows = _c.execute(
            "SELECT warehouse_id, quantity FROM stock_movements WHERE variant_id=?", (var_p,)).fetchall()
        _sum = {wh1: Decimal("0"), wh2: Decimal("0")}
        for wid, qty in _sum_rows:
            _sum[wid] += Decimal(qty)
        _saved = dict(_c.execute(
            "SELECT warehouse_id, quantity FROM stock_balances WHERE variant_id=?", (var_p,)).fetchall())
        _c.close()
        check("saldos: reconstruccion desde movimientos = saldos guardados (secuencia aleatoria exacta)",
              _sum == expected and {k: Decimal(v) for k, v in _saved.items()} == expected
              and all(Decimal(v) >= 0 for v in _saved.values()), (_sum, expected, _saved))
        s, j = req(admin, "GET", "/api/inventory/balances/verify")
        check("saldos: verify ok tras secuencia aleatoria", s == 200 and j.get("ok") is True, (s, j))
        # manipular saldo directo -> verify lo detecta y rebuild lo repara
        _c = sqlite3.connect(os.path.join(work, "tenants", co1 + ".db"))
        _orig = _c.execute("SELECT quantity FROM stock_balances WHERE variant_id=? AND warehouse_id=?",
                           (var_p, wh1)).fetchone()[0]
        _c.execute("UPDATE stock_balances SET quantity='999' WHERE variant_id=? AND warehouse_id=?",
                   (var_p, wh1))
        _c.commit(); _c.close()
        s, j = req(admin, "GET", "/api/inventory/balances/verify")
        check("saldos: verify detecta discrepancia manipulada",
              s == 200 and j.get("ok") is False and any(d["variant_id"] == var_p and d["warehouse_id"] == wh1
                                                        and d["stored"] == "999" for d in j.get("discrepancies") or []), (s, j))
        s, j = req(member_one, "POST", "/api/inventory/balances/rebuild", {})
        check("saldos: rebuild solo admin -> 403", s == 403, (s, j))
        s, j = req(admin, "POST", "/api/inventory/balances/rebuild", {})
        check("saldos: rebuild reconstruye desde movimientos y audita",
              s == 200 and j.get("repaired") is True and (j.get("discrepancies") or [])
              and (j["discrepancies"][0].get("variant_id") == var_p), (s, j))
        _c = sqlite3.connect(os.path.join(work, "tenants", co1 + ".db"))
        _fixed = _c.execute("SELECT quantity FROM stock_balances WHERE variant_id=? AND warehouse_id=?",
                            (var_p, wh1)).fetchone()[0]
        _c.close()
        check("saldos: rebuild restaura valor exacto reconstruido", _fixed == _orig, (_fixed, _orig))
        # triggers SQLite de inmutabilidad directa
        _c = sqlite3.connect(os.path.join(work, "tenants", co1 + ".db"))
        _upd_ok = _del_ok = _trf_ok = False
        try:
            _c.execute("UPDATE stock_movements SET reason='hack' WHERE id=?", (mov_in,))
            _c.commit(); _upd_ok = True
        except sqlite3.IntegrityError:
            _c.rollback()
        try:
            _c.execute("DELETE FROM stock_movements WHERE id=?", (mov_in,))
            _c.commit(); _del_ok = True
        except sqlite3.IntegrityError:
            _c.rollback()
        _c.close()
        check("movimientos: triggers SQLite bloquean UPDATE y DELETE directos",
              not _upd_ok and not _del_ok, (_upd_ok, _del_ok))

        # ---------- aislamiento entre tenants ----------
        s, j = req(out_admin, "GET", "/api/inventory/balances")
        check("aislamiento: otra empresa no ve saldos ajenos", s == 200 and j.get("balances") == [], (s, j))
        s, j = req(out_admin, "GET", "/api/inventory/movements/" + mov_in)
        check("aislamiento: movimiento de otro tenant -> 404", s == 404, (s, j))
        s, j = req(out_admin, "GET", "/api/inventory/transfers/" + trf1)
        check("aislamiento: transferencia de otro tenant -> 404", s == 404, (s, j))
        s, j = req(out_admin, "GET", "/api/inventory/counts/" + cnt1)
        check("aislamiento: conteo de otro tenant -> 404", s == 404, (s, j))
        s, j = req(out_admin, "POST", "/api/inventory/movements",
                   {"variant_id": var_a, "warehouse_id": "wh_default", "movement_type": "in", "quantity": "1"})
        check("aislamiento: IDs de otro tenant -> 404 (no existen alli)", s == 404, (s, j))
        s, j = req(out_admin, "GET", "/api/inventory/warehouses")
        check("aislamiento: almacenes propios del tenant externo (default)",
              s == 200 and [w["id"] for w in j.get("warehouses") or []] == ["wh_default"], (s, j))

        # ---------- politica configurable de inventario negativo ----------
        s, j = req(admin, "GET", "/api/inventory/settings")
        check("negativo: valor predeterminado false", s == 200 and j.get("allow_negative_inventory") is False, (s, j))
        s, j = req(member_one, "PATCH", "/api/inventory/settings", {"allow_negative_inventory": True})
        check("negativo: member no puede cambiar configuracion -> 403", s == 403, (s, j))
        s, j = req(admin, "PATCH", "/api/inventory/settings", {"allow_negative_inventory": "true"})
        check("negativo: valor no booleano -> 400", s == 400, (s, j))
        s, j = req(admin, "POST", "/api/products", {"name": "Negativo", "code": "NEG-1", "unit_id": "uom_und"})
        prod_n = _id(j, "product"); var_n = ((j.get("product") or {}).get("variants") or [{}])[0].get("id")
        s, j = req(out_admin, "POST", "/api/products", {"name": "Negativo Otra", "unit_id": "uom_und"})
        prod_on = _id(j, "product"); var_on = ((j.get("product") or {}).get("variants") or [{}])[0].get("id")
        check("negativo: productos de prueba en ambos tenants", prod_n and var_n and prod_on and var_on, (prod_n, var_on))
        s, j = req(admin, "POST", "/api/inventory/movements",
                   {"variant_id": var_n, "warehouse_id": wh1, "movement_type": "out", "quantity": "1"})
        check("negativo deshabilitado: salida sin stock -> 409", s == 409 and j.get("code") == "insufficient_stock", (s, j))
        s, j = req(admin, "POST", "/api/inventory/movements",
                   {"variant_id": var_n, "warehouse_id": wh1, "movement_type": "adjustment",
                    "quantity": "-1", "reason": "ajuste negativo"})
        check("negativo deshabilitado: ajuste negativo sin stock -> 409", s == 409, (s, j))
        s, j = req(admin, "POST", "/api/inventory/transfers",
                   {"origin_warehouse_id": wh1, "destination_warehouse_id": wh2, "confirm": True,
                    "lines": [{"variant_id": var_n, "quantity": "1"}]})
        check("negativo deshabilitado: transferencia sin stock -> 409", s == 409, (s, j))
        s, j = req(admin, "POST", "/api/inventory/reservations",
                   {"variant_id": var_n, "warehouse_id": wh1, "quantity": "1"})
        check("negativo deshabilitado: reserva sin stock -> 409", s == 409, (s, j))
        # activar politica en tenant 1
        s, j = req(admin, "PATCH", "/api/inventory/settings", {"allow_negative_inventory": True})
        check("negativo habilitado: admin activa politica del tenant", s == 200 and j.get("allow_negative_inventory") is True, (s, j))
        s, j = req(admin, "GET", "/api/inventory/settings")
        check("negativo: configuracion persiste en settings del tenant", s == 200 and j.get("allow_negative_inventory") is True, (s, j))
        s, j = req(out_admin, "GET", "/api/inventory/settings")
        check("negativo: otro tenant conserva su valor false (aislamiento)", s == 200 and j.get("allow_negative_inventory") is False, (s, j))
        s, j = req(out_admin, "POST", "/api/inventory/movements",
                   {"variant_id": var_on, "warehouse_id": "wh_default", "movement_type": "out", "quantity": "1"})
        check("negativo: otro tenant con false sigue bloqueado -> 409", s == 409, (s, j))
        s, j = req(admin, "POST", "/api/inventory/movements",
                   {"variant_id": var_n, "warehouse_id": wh1, "movement_type": "out", "quantity": "1"})
        check("negativo habilitado: salida deja saldo exacto -1",
              s == 201 and (j.get("balance") or {}).get("quantity") == "-1"
              and (j.get("balance") or {}).get("available") == "-1", (s, j))
        s, j = req(admin, "POST", "/api/inventory/movements",
                   {"variant_id": var_n, "warehouse_id": wh1, "movement_type": "adjustment",
                    "quantity": "-2.5", "reason": "merma permitida"})
        check("negativo habilitado: ajuste negativo deja saldo exacto -3.5",
              s == 201 and (j.get("balance") or {}).get("quantity") == "-3.5", (s, j))
        s, j = req(admin, "POST", "/api/inventory/transfers",
                   {"origin_warehouse_id": wh1, "destination_warehouse_id": wh2,
                    "reason": "con negativo", "confirm": True,
                    "lines": [{"variant_id": var_n, "quantity": "1"}]})
        check("negativo habilitado: transferencia mueve saldo aunque origen quede negativo",
              s == 201 and (j.get("transfer") or {}).get("status") == "confirmed", (s, j))
        s, j = req(admin, "GET", "/api/inventory/balances?variant_id=%s" % var_n)
        _neg_bal = {b["warehouse_id"]: b["quantity"] for b in j.get("balances") or []}
        check("negativo habilitado: saldos consistentes wh1=-4.5 y wh2=1",
              _neg_bal.get(wh1) == "-4.5" and _neg_bal.get(wh2) == "1", _neg_bal)
        s, j = req(admin, "GET", "/api/inventory/balances/verify")
        check("negativo habilitado: verify acepta proyeccion negativa consistente",
              s == 200 and j.get("ok") is True and j.get("allow_negative_inventory") is True, (s, j))
        s, j = req(admin, "POST", "/api/inventory/reservations",
                   {"variant_id": var_n, "warehouse_id": wh1, "quantity": "1"})
        check("negativo habilitado: reserva sobre disponible negativo sigue bloqueada -> 409",
              s == 409 and j.get("code") == "insufficient_available", (s, j))
        s, j = req(admin, "POST", "/api/inventory/reservations",
                   {"variant_id": var_n, "warehouse_id": wh2, "quantity": "1"})
        _rn = _id(j, "reservation")
        s2, j2 = req(admin, "POST", "/api/inventory/reservations/%s/release" % _rn, {})
        check("negativo habilitado: control de reservas operativo en bucket positivo",
              s == 201 and s2 == 200, (s, j, s2, j2))
        # aislamiento inverso: tenant 2 activa, tenant 1 desactiva
        s, j = req(out_admin, "PATCH", "/api/inventory/settings", {"allow_negative_inventory": True})
        check("negativo: tenant 2 activa su propia politica", s == 200 and j.get("allow_negative_inventory") is True, (s, j))
        s, j = req(admin, "GET", "/api/inventory/settings")
        check("negativo: activar en tenant 2 no cambia tenant 1", s == 200 and j.get("allow_negative_inventory") is True, (s, j))
        s, j = req(out_admin, "POST", "/api/inventory/movements",
                   {"variant_id": var_on, "warehouse_id": "wh_default", "movement_type": "out", "quantity": "2"})
        check("negativo: tenant 2 con politica activa puede quedar negativo",
              s == 201 and (j.get("balance") or {}).get("quantity") == "-2", (s, j))
        # compensar tenant 1 para dejar de nuevo la politica en false sin saldos negativos
        s, j = req(admin, "POST", "/api/inventory/movements",
                   {"variant_id": var_n, "warehouse_id": wh1, "movement_type": "in", "quantity": "10"})
        check("negativo: entrada compensa bucket negativo (5.5)", s == 201 and (j.get("balance") or {}).get("quantity") == "5.5", (s, j))
        s, j = req(admin, "PATCH", "/api/inventory/settings", {"allow_negative_inventory": False})
        check("negativo: admin desactiva politica", s == 200 and j.get("allow_negative_inventory") is False, (s, j))
        s, j = req(admin, "POST", "/api/inventory/movements",
                   {"variant_id": var_n, "warehouse_id": wh1, "movement_type": "out", "quantity": "999"})
        check("negativo deshabilitado de nuevo: bloqueo restaurado -> 409", s == 409, (s, j))
        s, j = req(out_admin, "GET", "/api/inventory/settings")
        check("negativo: tenant 2 mantiene su politica activa tras desactivar tenant 1",
              s == 200 and j.get("allow_negative_inventory") is True, (s, j))
        s, j = req(out_admin, "POST", "/api/inventory/movements",
                   {"variant_id": var_on, "warehouse_id": "wh_default", "movement_type": "out", "quantity": "1"})
        check("negativo: tenant 2 sigue pudiendo quedar negativo (-3)",
              s == 201 and (j.get("balance") or {}).get("quantity") == "-3", (s, j))

        # ---------- integridad entre salidas fisicas y reservas activas ----------
        s, j = req(admin, "GET", "/api/inventory/settings")
        check("reservas/salidas: politica negativa desactivada para pruebas", s == 200 and j.get("allow_negative_inventory") is False, (s, j))
        s, j = req(admin, "POST", "/api/products", {"name": "Reservas Integridad", "code": "RES-INT", "unit_id": "uom_und"})
        prod_ri = _id(j, "product"); var_ri = ((j.get("product") or {}).get("variants") or [{}])[0].get("id")
        check("reservas/salidas: producto de prueba", s == 201 and prod_ri and var_ri, (s, j))
        for wh, loc, qty in ((wh1, loc1, "10"), (wh1, loc1b, "5"), (wh2, loc2, "5")):
            st, jj = req(admin, "POST", "/api/inventory/movements",
                         {"variant_id": var_ri, "warehouse_id": wh, "location_id": loc,
                          "movement_type": "in", "quantity": qty})
            check("reservas/salidas: stock inicial %s en %s/%s" % (qty, wh, loc), st == 201, (st, jj))
        s, j = req(admin, "POST", "/api/inventory/reservations",
                   {"variant_id": var_ri, "warehouse_id": wh1, "location_id": loc1, "quantity": "7"})
        res_ri = _id(j, "reservation")
        _bd = j.get("balance") or {}
        check("reservas/salidas: existencia 10, reserva 7, disponible 3",
              s == 201 and res_ri and _bd.get("quantity") == "10" and _bd.get("reserved") == "7"
              and _bd.get("available") == "3", (s, j))
        # 1) salida 5 con reserva 7 -> rechazar
        s, j = req(admin, "POST", "/api/inventory/movements",
                   {"variant_id": var_ri, "warehouse_id": wh1, "location_id": loc1,
                    "movement_type": "out", "quantity": "5"})
        check("reservas/salidas 1: salida 5 con reserva 7 -> 409 insufficient_available",
              s == 409 and j.get("code") == "insufficient_available"
              and (j.get("details") or {}).get("physical_after") == "5"
              and (j.get("details") or {}).get("reserved_after") == "7", (s, j))
        s, j = req(admin, "GET", "/api/inventory/balances?variant_id=%s&warehouse_id=%s&location_id=%s" % (var_ri, wh1, loc1))
        check("reservas/salidas 1: saldo intacto tras rechazo (10/7/3)",
              s == 200 and (j.get("balances") or [{}])[0].get("quantity") == "10"
              and (j["balances"][0].get("reserved") == "7" and j["balances"][0].get("available") == "3"), (s, j))
        # operaciones en otro bucket (misma sucursal/almacen distinta ubicacion y otro almacen) no se bloquean
        s, j = req(admin, "POST", "/api/inventory/movements",
                   {"variant_id": var_ri, "warehouse_id": wh1, "location_id": loc1b,
                    "movement_type": "out", "quantity": "5"})
        check("reservas/salidas: reserva en loc1 no bloquea salida en loc1b (mismo almacen)",
              s == 201 and (j.get("balance") or {}).get("quantity") == "0", (s, j))
        req(admin, "POST", "/api/inventory/movements",
            {"variant_id": var_ri, "warehouse_id": wh1, "location_id": loc1b,
             "movement_type": "in", "quantity": "5"})
        s, j = req(admin, "POST", "/api/inventory/movements",
                   {"variant_id": var_ri, "warehouse_id": wh2, "location_id": loc2,
                    "movement_type": "out", "quantity": "5"})
        check("reservas/salidas: reserva en otro almacen no bloquea salida en wh2/loc2",
              s == 201 and (j.get("balance") or {}).get("quantity") == "0", (s, j))
        req(admin, "POST", "/api/inventory/movements",
            {"variant_id": var_ri, "warehouse_id": wh2, "location_id": loc2,
             "movement_type": "in", "quantity": "5"})
        # 2) salida 3 con reserva 7 -> permitir (deja disponible 0)
        s, j = req(admin, "POST", "/api/inventory/movements",
                   {"variant_id": var_ri, "warehouse_id": wh1, "location_id": loc1,
                    "movement_type": "out", "quantity": "3"})
        check("reservas/salidas 2: salida 3 con reserva 7 -> permitida (7/7/0)",
              s == 201 and (j.get("balance") or {}).get("quantity") == "7"
              and (j["balance"].get("reserved") == "7" and j["balance"].get("available") == "0"), (s, j))
        req(admin, "POST", "/api/inventory/movements",
            {"variant_id": var_ri, "warehouse_id": wh1, "location_id": loc1,
             "movement_type": "in", "quantity": "3"})
        # 3) transferencia de salida 5 con reserva 7 -> rechazar (entre almacenes y entre ubicaciones)
        s, j = req(admin, "POST", "/api/inventory/transfers",
                   {"origin_warehouse_id": wh1, "destination_warehouse_id": wh2,
                    "origin_location_id": loc1, "destination_location_id": loc2, "confirm": True,
                    "lines": [{"variant_id": var_ri, "quantity": "5"}]})
        check("reservas/salidas 3: transferencia entre almacenes de salida 5 con reserva 7 -> 409 insufficient_available",
              s == 409 and j.get("code") == "insufficient_available", (s, j))
        s, j = req(admin, "POST", "/api/inventory/transfers",
                   {"origin_warehouse_id": wh1, "destination_warehouse_id": wh1,
                    "origin_location_id": loc1, "destination_location_id": loc1b, "confirm": True,
                    "lines": [{"variant_id": var_ri, "quantity": "5"}]})
        check("reservas/salidas 3b: transferencia entre ubicaciones del mismo almacen 5 con reserva 7 -> 409",
              s == 409 and j.get("code") == "insufficient_available", (s, j))
        s, j = req(admin, "GET", "/api/inventory/balances?variant_id=%s&warehouse_id=%s&location_id=%s" % (var_ri, wh1, loc1))
        check("reservas/salidas 3: transferencias rechazadas no alteran saldos ni crean borradores",
              s == 200 and (j.get("balances") or [{}])[0].get("quantity") == "10"
              and (j["balances"][0].get("reserved") == "7"), (s, j))
        s, j = req(admin, "GET", "/api/inventory/transfers?status=draft")
        check("reservas/salidas 3: transferencia fallida con confirm=true no deja borrador",
              s == 200 and j.get("transfers") == [], (s, j))
        # transferencia permitida de 3 (agota disponible) entre ubicaciones y regreso
        s, j = req(admin, "POST", "/api/inventory/transfers",
                   {"origin_warehouse_id": wh1, "destination_warehouse_id": wh1,
                    "origin_location_id": loc1, "destination_location_id": loc1b, "confirm": True,
                    "lines": [{"variant_id": var_ri, "quantity": "3"}]})
        check("reservas/salidas 3c: transferencia interna de 3 permitida con reserva 7",
              s == 201 and (j.get("transfer") or {}).get("status") == "confirmed", (s, j))
        s, j = req(admin, "POST", "/api/inventory/transfers",
                   {"origin_warehouse_id": wh1, "destination_warehouse_id": wh1,
                    "origin_location_id": loc1b, "destination_location_id": loc1, "confirm": True,
                    "lines": [{"variant_id": var_ri, "quantity": "3"}]})
        check("reservas/salidas 3c: regreso de transferencia a loc1 permitido",
              s == 201 and (j.get("transfer") or {}).get("status") == "confirmed", (s, j))
        s, j = req(admin, "POST", "/api/inventory/transfers",
                   {"origin_warehouse_id": wh1, "destination_warehouse_id": wh2,
                    "origin_location_id": loc1, "destination_location_id": loc2, "confirm": True,
                    "lines": [{"variant_id": var_ri, "quantity": "3"}]})
        check("reservas/salidas 3d: transferencia permitida de 3 entre almacenes",
              s == 201 and (j.get("transfer") or {}).get("status") == "confirmed", (s, j))
        s, j = req(admin, "POST", "/api/inventory/transfers",
                   {"origin_warehouse_id": wh2, "destination_warehouse_id": wh1,
                    "origin_location_id": loc2, "destination_location_id": loc1, "confirm": True,
                    "lines": [{"variant_id": var_ri, "quantity": "3"}]})
        check("reservas/salidas 3d: regreso entre almacenes permitido",
              s == 201 and (j.get("transfer") or {}).get("status") == "confirmed", (s, j))
        s, j = req(admin, "GET", "/api/inventory/balances?variant_id=%s&warehouse_id=%s&location_id=%s" % (var_ri, wh1, loc1))
        check("reservas/salidas 3: saldo restaurado 10/7/3 tras transferencias permitidas",
              s == 200 and (j.get("balances") or [{}])[0].get("quantity") == "10"
              and (j["balances"][0].get("reserved") == "7" and j["balances"][0].get("available") == "3"), (s, j))
        # 4) ajuste negativo 5 con reserva 7 -> rechazar; ajuste negativo 3 -> permitir
        s, j = req(admin, "POST", "/api/inventory/movements",
                   {"variant_id": var_ri, "warehouse_id": wh1, "location_id": loc1,
                    "movement_type": "adjustment", "quantity": "-5", "reason": "merma"})
        check("reservas/salidas 4: ajuste negativo 5 con reserva 7 -> 409 insufficient_available",
              s == 409 and j.get("code") == "insufficient_available", (s, j))
        s, j = req(admin, "POST", "/api/inventory/movements",
                   {"variant_id": var_ri, "warehouse_id": wh1, "location_id": loc1,
                    "movement_type": "adjustment", "quantity": "-3", "reason": "merma permitida"})
        check("reservas/salidas 4: ajuste negativo 3 con reserva 7 -> permitido (7/7/0)",
              s == 201 and (j.get("balance") or {}).get("quantity") == "7"
              and (j["balance"].get("reserved") == "7" and j["balance"].get("available") == "0"), (s, j))
        req(admin, "POST", "/api/inventory/movements",
            {"variant_id": var_ri, "warehouse_id": wh1, "location_id": loc1,
             "movement_type": "in", "quantity": "3"})
        # 5) consumir reserva 7 -> permitido y deja existencia 3, reserva 0; doble consumo bloqueado
        s, j = req(admin, "POST", "/api/inventory/reservations/%s/consume" % res_ri, {})
        _mv = j.get("movement") or {}; _rs = j.get("reservation") or {}; _bd = j.get("balance") or {}
        check("reservas/salidas 5: consumir reserva 7 deja existencia 3 y reserva 0",
              s == 200 and _rs.get("status") == "consumed" and _mv.get("quantity") == "-7"
              and _bd.get("quantity") == "3" and _bd.get("reserved") == "0"
              and _bd.get("available") == "3", (s, j))
        s, j = req(admin, "POST", "/api/inventory/reservations/%s/consume" % res_ri, {})
        check("reservas/salidas 5: consumir dos veces la misma reserva -> 409",
              s == 409, (s, j))
        req(admin, "POST", "/api/inventory/movements",
            {"variant_id": var_ri, "warehouse_id": wh1, "location_id": loc1,
             "movement_type": "in", "quantity": "7"})
        # 6) liberar reserva recupera disponibilidad
        s, j = req(admin, "POST", "/api/inventory/reservations",
                   {"variant_id": var_ri, "warehouse_id": wh1, "location_id": loc1, "quantity": "8"})
        res_rel = _id(j, "reservation")
        check("reservas/salidas 6: reserva de 8 deja disponible 2",
              s == 201 and (j.get("balance") or {}).get("available") == "2", (s, j))
        s, j = req(admin, "POST", "/api/inventory/movements",
                   {"variant_id": var_ri, "warehouse_id": wh1, "location_id": loc1,
                    "movement_type": "out", "quantity": "3"})
        check("reservas/salidas 6: salida 3 con disponible 2 -> 409", s == 409 and j.get("code") == "insufficient_available", (s, j))
        s, j = req(admin, "POST", "/api/inventory/reservations/%s/release" % res_rel, {})
        _bd = j.get("balance") or {}
        check("reservas/salidas 6: liberar reserva devuelve disponible 10",
              s == 200 and _bd.get("quantity") == "10" and _bd.get("reserved") == "0"
              and _bd.get("available") == "10", (s, j))
        s, j = req(admin, "POST", "/api/inventory/movements",
                   {"variant_id": var_ri, "warehouse_id": wh1, "location_id": loc1,
                    "movement_type": "out", "quantity": "3"})
        check("reservas/salidas 6: tras liberar, salida 3 se permite",
              s == 201 and (j.get("balance") or {}).get("quantity") == "7", (s, j))
        req(admin, "POST", "/api/inventory/movements",
            {"variant_id": var_ri, "warehouse_id": wh1, "location_id": loc1,
             "movement_type": "in", "quantity": "3"})
        # 7) allow_negative_inventory activo NO permite consumir reservas ajenas
        s, j = req(admin, "PATCH", "/api/inventory/settings", {"allow_negative_inventory": True})
        check("reservas/salidas 7: activar politica negativa", s == 200 and j.get("allow_negative_inventory") is True, (s, j))
        s, j = req(admin, "POST", "/api/inventory/reservations",
                   {"variant_id": var_ri, "warehouse_id": wh1, "location_id": loc1, "quantity": "7"})
        res_neg = _id(j, "reservation")
        check("reservas/salidas 7: reserva 7 activa con politica negativa", s == 201 and res_neg, (s, j))
        s, j = req(admin, "POST", "/api/inventory/movements",
                   {"variant_id": var_ri, "warehouse_id": wh1, "location_id": loc1,
                    "movement_type": "out", "quantity": "5"})
        check("reservas/salidas 7: politica negativa no permite salida 5 que consume reserva 7 -> 409",
              s == 409 and j.get("code") == "insufficient_available", (s, j))
        s, j = req(admin, "POST", "/api/inventory/transfers",
                   {"origin_warehouse_id": wh1, "destination_warehouse_id": wh2,
                    "origin_location_id": loc1, "destination_location_id": loc2, "confirm": True,
                    "lines": [{"variant_id": var_ri, "quantity": "5"}]})
        check("reservas/salidas 7: politica negativa no permite transferencia de 5 con reserva 7",
              s == 409 and j.get("code") == "insufficient_available", (s, j))
        s, j = req(admin, "POST", "/api/inventory/movements",
                   {"variant_id": var_ri, "warehouse_id": wh1, "location_id": loc1,
                    "movement_type": "adjustment", "quantity": "-5", "reason": "ajuste con reserva"})
        check("reservas/salidas 7: politica negativa no permite ajuste -5 con reserva 7",
              s == 409 and j.get("code") == "insufficient_available", (s, j))
        s, j = req(admin, "GET", "/api/inventory/balances?variant_id=%s&warehouse_id=%s&location_id=%s" % (var_ri, wh1, loc1))
        check("reservas/salidas 7: saldo intacto 10/7/3 con politica negativa",
              s == 200 and (j.get("balances") or [{}])[0].get("quantity") == "10"
              and j["balances"][0].get("reserved") == "7", (s, j))
        # consumir su propia reserva si es la excepcion controlada
        s, j = req(admin, "POST", "/api/inventory/reservations/%s/consume" % res_neg, {})
        check("reservas/salidas 7: consumo de la propia reserva sigue permitido (3/0)",
              s == 200 and (j.get("balance") or {}).get("quantity") == "3"
              and (j.get("balance") or {}).get("reserved") == "0", (s, j))
        req(admin, "POST", "/api/inventory/movements",
            {"variant_id": var_ri, "warehouse_id": wh1, "location_id": loc1,
             "movement_type": "in", "quantity": "7"})
        s, j = req(admin, "PATCH", "/api/inventory/settings", {"allow_negative_inventory": False})
        check("reservas/salidas 7: desactivar politica negativa al finalizar", s == 200, (s, j))
        # 9) conteo con diferencia negativa que dejaria reservas sin respaldo
        s, j = req(admin, "POST", "/api/inventory/reservations",
                   {"variant_id": var_ri, "warehouse_id": wh1, "location_id": loc1, "quantity": "7"})
        res_cnt = _id(j, "reservation")
        s, j = req(admin, "POST", "/api/inventory/counts",
                   {"warehouse_id": wh1, "note": "conteo con reservas",
                    "lines": [{"variant_id": var_ri, "location_id": loc1, "counted_quantity": "2"}]})
        cnt_ri = _id(j, "count")
        _n_mov = sqlite3.connect(os.path.join(work, "tenants", co1 + ".db")).execute(
            "SELECT COUNT(*) FROM stock_movements").fetchone()[0]
        s, j = req(admin, "POST", "/api/inventory/counts/%s/close" % cnt_ri, {"reason": "conteo con reservas"})
        _n_mov2 = sqlite3.connect(os.path.join(work, "tenants", co1 + ".db")).execute(
            "SELECT COUNT(*) FROM stock_movements").fetchone()[0]
        check("reservas/salidas 9: conteo que reduce existencia bajo reserva activa -> 409 insufficient_available",
              s == 409 and j.get("code") == "insufficient_available"
              and "reserva" in str(j.get("error", "")).lower()
              and _n_mov2 == _n_mov, (s, j))
        s, j = req(admin, "GET", "/api/inventory/counts/" + cnt_ri)
        check("reservas/salidas 9: conteo sigue en borrador y saldo intacto (10/7/3)",
              s == 200 and (j.get("count") or {}).get("status") == "draft"
              and (((j.get("count") or {}).get("lines") or [{}])[0].get("reference_balance") == "10"), (s, j))
        # resolver: liberar la reserva (o consumirla) y volver a cerrar el conteo
        s, j = req(admin, "POST", "/api/inventory/reservations/%s/release" % res_cnt, {})
        check("reservas/salidas 9: liberar reserva permite conciliar el conteo", s == 200, (s, j))
        s, j = req(admin, "POST", "/api/inventory/counts/%s/close" % cnt_ri, {"reason": "conteo conciliado sin reservas"})
        check("reservas/salidas 9: tras liberar reserva el conteo cierra y ajusta a 2",
              s == 200 and (j.get("count") or {}).get("status") == "closed"
              and j.get("adjustments") == 1
              and (j.get("movements") or [{}])[0].get("quantity") == "-8", (s, j))
        s, j = req(admin, "GET", "/api/inventory/balances?variant_id=%s&warehouse_id=%s&location_id=%s" % (var_ri, wh1, loc1))
        check("reservas/salidas 9: saldo final 2 tras conciliacion",
              s == 200 and (j.get("balances") or [{}])[0].get("quantity") == "2", (s, j))
        req(admin, "POST", "/api/inventory/movements",
            {"variant_id": var_ri, "warehouse_id": wh1, "location_id": loc1,
             "movement_type": "in", "quantity": "8"})
        # 8) concurrencia: salida 6 vs reserva 6 sobre existencia 10 sin reservas
        barrier_rs = threading.Barrier(2); res_rs = []
        def _out_race():
            jar = dict(admin); barrier_rs.wait()
            st, jj = req(jar, "POST", "/api/inventory/movements",
                         {"variant_id": var_ri, "warehouse_id": wh1, "location_id": loc1,
                          "movement_type": "out", "quantity": "6"})
            res_rs.append(("out", st, jj))
        def _res_race():
            jar = dict(admin); barrier_rs.wait()
            st, jj = req(jar, "POST", "/api/inventory/reservations",
                         {"variant_id": var_ri, "warehouse_id": wh1, "location_id": loc1,
                          "quantity": "6"})
            res_rs.append(("res", st, jj))
        t1 = threading.Thread(target=_out_race); t2 = threading.Thread(target=_res_race)
        t1.start(); t2.start(); t1.join(); t2.join()
        s, j = req(admin, "GET", "/api/inventory/balances?variant_id=%s&warehouse_id=%s&location_id=%s" % (var_ri, wh1, loc1))
        _bd = (j.get("balances") or [{}])[0]
        _ok_rs = sorted(x[1] for x in res_rs)
        check("reservas/salidas 8: salida y reserva concurrentes -> solo una gana y saldo>=reservado",
              _ok_rs == [201, 409] and Decimal(_bd.get("quantity", "0")) >= Decimal(_bd.get("reserved", "0"))
              and Decimal(_bd.get("available", "0")) >= 0
              and ((_bd.get("quantity") == "4" and _bd.get("reserved") == "0")
                   or (_bd.get("quantity") == "10" and _bd.get("reserved") == "6")),
              (res_rs, _bd))
        # limpiar la reserva si gano y restaurar el bucket a 10
        if _bd.get("reserved") != "0":
            s, j = req(admin, "GET", "/api/inventory/reservations?status=active&variant_id=%s" % var_ri)
            for rr in j.get("reservations") or []:
                req(admin, "POST", "/api/inventory/reservations/%s/release" % rr["id"], {})
        else:
            req(admin, "POST", "/api/inventory/movements",
                {"variant_id": var_ri, "warehouse_id": wh1, "location_id": loc1,
                 "movement_type": "in", "quantity": "6"})

        # ---------- auditoria ----------
        _cent = sqlite3.connect(os.path.join(work, "erp.db"))
        acts = {r[0] for r in _cent.execute(
            "SELECT DISTINCT action FROM audit_events WHERE action LIKE 'inventory.%'")}
        _cent.close()
        for a in ("inventory.movement_create", "inventory.transfer_create",
                  "inventory.transfer_update", "inventory.transfer_delete",
                  "inventory.transfer_line_add", "inventory.transfer_line_update",
                  "inventory.transfer_line_delete", "inventory.transfer_confirm",
                  "inventory.transfer_cancel", "inventory.settings_update",
                  "inventory.reservation_create", "inventory.reservation_release",
                  "inventory.reservation_consume", "inventory.count_create",
                  "inventory.count_update", "inventory.count_line_add",
                  "inventory.count_line_update", "inventory.count_line_delete",
                  "inventory.count_close", "inventory.count_cancel",
                  "inventory.balances_rebuild"):
            check("audit registrado: " + a, a in acts, sorted(x for x in acts if "inventory" in x))

        # ---------- migracion core v9 (runner real) ----------
        srv = load_server(work)
        os.makedirs(srv.TENANTS_DIR, exist_ok=True)

        def tversions(conn):
            return {r[0]: r[1] for r in conn.execute(
                "SELECT scope, MAX(version) FROM schema_versions GROUP BY scope")}

        def fk_ok(path):
            c = sqlite3.connect(path)
            try:
                return c.execute("PRAGMA foreign_key_check").fetchall() == []
            finally:
                c.close()

        def cols(conn, table):
            return {r[1] for r in conn.execute("PRAGMA table_info(%s)" % table).fetchall()}

        conn = sqlite3.connect(srv.tenant_path("co_fresh")); conn.row_factory = sqlite3.Row
        srv._init_tenant(conn, "co_fresh")
        _tabs = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        _trgs = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='trigger'")}
        _mcols = cols(conn, "stock_movements")
        _bcols = cols(conn, "stock_balances")
        _rcols = cols(conn, "stock_reservations")
        _ccols = cols(conn, "stock_count_lines")
        _tcols = cols(conn, "stock_transfers")
        check("migracion fresco: core 11 + inventario por ubicacion + transferencias con lineas",
              tversions(conn).get("core") == 11
              and {"stock_movements", "stock_balances", "stock_reservations", "stock_transfers",
                   "stock_transfer_lines", "stock_counts", "stock_count_lines"} <= _tabs
              and {"lot_code", "serial_code"} <= _mcols
              and {"location_id", "lot_code", "serial_code"} <= _bcols
              and "location_id" in _rcols
              and {"location_id", "reference_balance", "reference_movement_rowid", "reference_at",
                   "subsequent_movements_json", "adjustment_movement_id", "final_balance"} <= _ccols
              and "variant_id" not in _tcols and "status" in _tcols
              and {"trg_stock_movements_no_update", "trg_stock_movements_no_delete",
                   "trg_stock_transfers_no_update", "trg_stock_transfers_no_delete",
                   "trg_stock_transfer_lines_no_update", "trg_stock_transfer_lines_no_delete"} <= _trgs
              and conn.execute("SELECT COUNT(*) FROM warehouses").fetchone()[0] == 1, (dict(tversions(conn)), sorted(_tabs)))
        # trigger condicional: borrador editable, confirmada no
        conn.execute("INSERT INTO products (id,name,description,code,type,category_id,unit_id,active,created_by,created_at,updated_at) "
                     "VALUES ('prd_trg','Trg','','','product',NULL,'uom_und',1,'t','2026-01-01','2026-01-01')")
        conn.execute("INSERT INTO product_variants (id,product_id,name,sku,barcode,attributes_json,is_default,active,created_at,updated_at) "
                     "VALUES ('pvr_trg','prd_trg','Predeterminada','','','{}',1,1,'2026-01-01','2026-01-01')")
        conn.execute("INSERT INTO stock_transfers (id,origin_warehouse_id,destination_warehouse_id,status,created_at,updated_at) "
                     "VALUES ('strf_trg','wh_default','wh_default','draft','2026-01-01','2026-01-01')")
        _draft_upd = True
        try:
            conn.execute("UPDATE stock_transfers SET note='ok' WHERE id='strf_trg'")
        except sqlite3.IntegrityError:
            _draft_upd = False
        conn.execute("UPDATE stock_transfers SET status='confirmed' WHERE id='strf_trg'")
        conn.commit()
        _conf_upd = _conf_del = False
        try:
            conn.execute("UPDATE stock_transfers SET note='hack' WHERE id='strf_trg'")
            conn.commit(); _conf_upd = True
        except sqlite3.IntegrityError:
            conn.rollback()
        try:
            conn.execute("DELETE FROM stock_transfers WHERE id='strf_trg'")
            conn.commit(); _conf_del = True
        except sqlite3.IntegrityError:
            conn.rollback()
        check("migracion v9: triggers condicionales permiten editar borrador y bloquean confirmada",
              _draft_upd and not _conf_upd and not _conf_del, (_draft_upd, _conf_upd, _conf_del))
        conn.close()
        check("migracion fresco: foreign_key_check limpio", fk_ok(srv.tenant_path("co_fresh")))

        # reejecucion idempotente
        conn = sqlite3.connect(srv.tenant_path("co_fresh")); conn.row_factory = sqlite3.Row
        srv._init_tenant(conn, "co_fresh")
        check("migracion doble: core 11 estable sin duplicar",
              tversions(conn).get("core") == 11
              and conn.execute("SELECT COUNT(*) FROM warehouses").fetchone()[0] == 1, dict(tversions(conn)))
        conn.close()

        # construir un tenant v8 real con historial (saldos agregados, transferencia
        # single-line, reserva sin ubicacion, conteo v8) y migrar v8 -> v9
        def downgrade_to_v8(c):
            c.execute("PRAGMA foreign_keys=OFF")
            # saldos v8 agregados por variante x almacen
            sums = {}
            for r in c.execute("SELECT variant_id,warehouse_id,quantity FROM stock_movements ORDER BY rowid").fetchall():
                k = (r["variant_id"], r["warehouse_id"])
                sums[k] = sums.get(k, Decimal("0")) + Decimal(str(r["quantity"]))
            res_rows = c.execute("SELECT id,variant_id,warehouse_id,quantity,status,source_type,source_id,"
                                 "reason,created_by,created_at,updated_at,released_at,consumed_at,"
                                 "consumed_movement_id FROM stock_reservations").fetchall()
            cl_rows = c.execute("SELECT id,count_id,variant_id,counted_quantity,expected_quantity,"
                                "difference_quantity,created_at,updated_at FROM stock_count_lines").fetchall()
            tr_rows = c.execute(
                "SELECT t.id,l.variant_id,t.origin_warehouse_id,t.destination_warehouse_id,"
                "t.origin_location_id,t.destination_location_id,l.quantity,t.reason,t.note,"
                "l.out_movement_id,l.in_movement_id,t.created_by,t.created_at "
                "FROM stock_transfers t JOIN stock_transfer_lines l ON l.transfer_id=t.id "
                "WHERE t.status='confirmed' ORDER BY t.rowid,l.rowid").fetchall()
            c.execute("DROP TABLE stock_transfer_lines")
            c.execute("DROP TABLE stock_transfers")
            c.execute("DROP TABLE stock_count_lines")
            c.execute("DROP TABLE stock_reservations")
            c.execute("DROP TABLE stock_balances")
            c.execute('''CREATE TABLE stock_balances (
                variant_id TEXT NOT NULL REFERENCES product_variants(id) ON DELETE RESTRICT,
                warehouse_id TEXT NOT NULL REFERENCES warehouses(id) ON DELETE RESTRICT,
                quantity TEXT NOT NULL DEFAULT '0', lot_code TEXT NOT NULL DEFAULT '',
                serial_code TEXT NOT NULL DEFAULT '', updated_at TEXT NOT NULL,
                PRIMARY KEY(variant_id, warehouse_id))''')
            for (vid, wh), q in sums.items():
                c.execute("INSERT INTO stock_balances VALUES (?,?,?,'','',?)", (vid, wh, str(q), "2026-12-01"))
            c.execute('''CREATE TABLE stock_reservations (
                id TEXT PRIMARY KEY,
                variant_id TEXT NOT NULL REFERENCES product_variants(id) ON DELETE RESTRICT,
                warehouse_id TEXT NOT NULL REFERENCES warehouses(id) ON DELETE RESTRICT,
                quantity TEXT NOT NULL CHECK(quantity<>'' AND quantity<>'0'),
                status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active','released','consumed')),
                source_type TEXT NOT NULL DEFAULT 'manual', source_id TEXT NOT NULL DEFAULT '',
                reason TEXT NOT NULL DEFAULT '', created_by TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                released_at TEXT NOT NULL DEFAULT '', consumed_at TEXT NOT NULL DEFAULT '',
                consumed_movement_id TEXT REFERENCES stock_movements(id) ON DELETE RESTRICT)''')
            for r in res_rows:
                c.execute("INSERT INTO stock_reservations VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                          tuple(r))
            c.execute('''CREATE TABLE stock_transfers (
                id TEXT PRIMARY KEY,
                variant_id TEXT NOT NULL REFERENCES product_variants(id) ON DELETE RESTRICT,
                origin_warehouse_id TEXT NOT NULL REFERENCES warehouses(id) ON DELETE RESTRICT,
                destination_warehouse_id TEXT NOT NULL REFERENCES warehouses(id) ON DELETE RESTRICT,
                origin_location_id TEXT REFERENCES warehouse_locations(id) ON DELETE RESTRICT,
                destination_location_id TEXT REFERENCES warehouse_locations(id) ON DELETE RESTRICT,
                quantity TEXT NOT NULL CHECK(quantity<>'' AND quantity<>'0'),
                reason TEXT NOT NULL DEFAULT '', note TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'completed' CHECK(status IN ('completed')),
                out_movement_id TEXT NOT NULL REFERENCES stock_movements(id) ON DELETE RESTRICT,
                in_movement_id TEXT NOT NULL REFERENCES stock_movements(id) ON DELETE RESTRICT,
                created_by TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL,
                CHECK(origin_warehouse_id <> destination_warehouse_id))''')
            for r in tr_rows:
                c.execute("INSERT INTO stock_transfers VALUES (?,?,?,?,?,?,?,?,?,'completed',?,?,?,?)",
                          tuple(r))
            c.execute('''CREATE TABLE stock_count_lines (
                id TEXT PRIMARY KEY,
                count_id TEXT NOT NULL REFERENCES stock_counts(id) ON DELETE CASCADE,
                variant_id TEXT NOT NULL REFERENCES product_variants(id) ON DELETE RESTRICT,
                counted_quantity TEXT NOT NULL,
                expected_quantity TEXT NOT NULL DEFAULT '',
                difference_quantity TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                UNIQUE(count_id, variant_id))''')
            for r in cl_rows:
                c.execute("INSERT INTO stock_count_lines VALUES (?,?,?,?,?,?,?,?)", tuple(r))
            c.execute("DELETE FROM schema_versions WHERE scope='core' AND version>=9")
            c.commit()
            c.execute("PRAGMA foreign_keys=ON")

        shutil.copy(srv.tenant_path("co_fresh"), srv.tenant_path("co_v8"))
        c = sqlite3.connect(srv.tenant_path("co_v8")); c.row_factory = sqlite3.Row
        ts = "2026-12-01T00:00:00"
        c.execute("INSERT INTO branches (id,name,code,active,is_default,created_at,updated_at) "
                  "VALUES ('br_v8','Sucursal V8','SV8',1,0,?,?)", (ts, ts))
        c.execute("INSERT INTO warehouses (id,branch_id,name,code,active,is_default,created_at,updated_at) "
                  "VALUES ('wh_v8','br_v8','Almacen V8','WV8',1,0,?,?)", (ts, ts))
        c.execute("INSERT INTO warehouse_locations (id,warehouse_id,name,code,active,created_at,updated_at) "
                  "VALUES ('loc_v81','wh_default','Ubic V8 1','V81',1,?,?)", (ts, ts))
        c.execute("INSERT INTO warehouse_locations (id,warehouse_id,name,code,active,created_at,updated_at) "
                  "VALUES ('loc_v82','wh_v8','Ubic V8 2','V82',1,?,?)", (ts, ts))
        c.execute("INSERT INTO products (id,name,description,code,type,category_id,unit_id,active,created_by,created_at,updated_at) "
                  "VALUES ('prd_v8','Producto V8','','V8-1','product',NULL,'uom_und',1,'t',?,?)", (ts, ts))
        c.execute("INSERT INTO product_variants (id,product_id,name,sku,barcode,attributes_json,is_default,active,created_at,updated_at) "
                  "VALUES ('pvr_v8','prd_v8','Predeterminada','','','{}',1,1,?,?)", (ts, ts))
        for mid, wh, loc, mtype, qty, st, sid in (
            ("stmov_v8a", "wh_default", "loc_v81", "in", "10", "manual", ""),
            ("stmov_v8b", "wh_default", None, "in", "5", "manual", ""),
            ("stmov_v8c", "wh_default", "loc_v81", "transfer_out", "-2", "transfer", "strf_v8trf"),
            ("stmov_v8d", "wh_v8", "loc_v82", "transfer_in", "2", "transfer", "strf_v8trf"),
        ):
            c.execute("INSERT INTO stock_movements (id,variant_id,product_id,warehouse_id,location_id,"
                      "movement_type,quantity,reason,source_type,source_id,lot_code,serial_code,"
                      "created_by,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,'','',?,?)",
                      (mid, "pvr_v8", "prd_v8", wh, loc, mtype, qty, "v8", st, sid, "t", ts))
        c.execute("INSERT INTO stock_transfers (id,origin_warehouse_id,destination_warehouse_id,"
                  "origin_location_id,destination_location_id,status,reason,note,created_by,created_at,"
                  "updated_at,confirmed_by,confirmed_at) VALUES ('strf_v8trf','wh_default','wh_v8',"
                  "'loc_v81','loc_v82','confirmed','traslado v8','nota','t',?,?,'t',?)", (ts, ts, ts))
        c.execute("INSERT INTO stock_transfer_lines (id,transfer_id,variant_id,quantity,"
                  "origin_location_id,destination_location_id,out_movement_id,in_movement_id,"
                  "created_at,updated_at) VALUES ('strl_v8line','strf_v8trf','pvr_v8','2',"
                  "'loc_v81','loc_v82','stmov_v8c','stmov_v8d',?,?)", (ts, ts))
        c.execute("INSERT INTO stock_counts (id,warehouse_id,status,note,reason,created_by,created_at,"
                  "updated_at,closed_by,closed_at) VALUES ('scnt_v8','wh_default','closed','nota v8',"
                  "'motivo v8','t',?,?,'t',?)", (ts, ts, ts))
        c.execute("INSERT INTO stock_count_lines (id,count_id,variant_id,location_id,counted_quantity,"
                  "expected_quantity,difference_quantity,reference_balance,reference_movement_rowid,"
                  "reference_at,subsequent_movements_json,adjustment_movement_id,final_balance,"
                  "created_at,updated_at) VALUES ('scln_v8','scnt_v8','pvr_v8','loc_v81','8','8','0',"
                  "'8',0,?,'[]',NULL,'8',?,?)", (ts, ts, ts))
        c.execute("INSERT INTO stock_reservations (id,variant_id,warehouse_id,location_id,quantity,status,"
                  "source_type,source_id,reason,created_by,created_at,updated_at) VALUES "
                  "('sres_v8','pvr_v8','wh_default','loc_v81','1','active','manual','','v8','t',?,?)",
                  (ts, ts))
        c.commit()
        downgrade_to_v8(c)
        check("v8 simulado: esquema previo (saldos sin ubicacion, transferencia single-line)",
              tversions(c).get("core") == 8 and "location_id" not in cols(c, "stock_balances")
              and "variant_id" in cols(c, "stock_transfers")
              and not c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='stock_transfer_lines'").fetchone())
        c.close()
        shutil.copy(srv.tenant_path("co_v8"), srv.tenant_path("co_v8_base"))
        c = sqlite3.connect(srv.tenant_path("co_v8")); c.row_factory = sqlite3.Row
        srv._init_tenant(c, "co_v8")
        _bal_v9 = {(r["variant_id"], r["warehouse_id"], r["location_id"]): r["quantity"]
                   for r in c.execute("SELECT * FROM stock_balances").fetchall()}
        _trf_v9 = c.execute("SELECT * FROM stock_transfers WHERE id='strf_v8trf'").fetchone()
        _trl_v9 = c.execute("SELECT * FROM stock_transfer_lines WHERE transfer_id='strf_v8trf'").fetchall()
        _mov_v9 = {r["id"]: (r["quantity"], r["location_id"]) for r in c.execute("SELECT * FROM stock_movements").fetchall()}
        _cl_v9 = c.execute("SELECT * FROM stock_count_lines WHERE id='scln_v8'").fetchone()
        _res_v9 = c.execute("SELECT * FROM stock_reservations WHERE id='sres_v8'").fetchone()
        check("migracion v8->v9: conserva movimientos historicos sin alterarlos",
              tversions(c).get("core") == 11 and len(_mov_v9) == 4
              and _mov_v9["stmov_v8a"] == ("10", "loc_v81")
              and _mov_v9["stmov_v8b"] == ("5", None)
              and _mov_v9["stmov_v8c"] == ("-2", "loc_v81")
              and _mov_v9["stmov_v8d"] == ("2", "loc_v82"), _mov_v9)
        check("migracion v8->v9: reconstruye saldos por ubicacion (loc1=8, sin ubic=5, wh_v8/loc2=2)",
              _bal_v9.get(("pvr_v8", "wh_default", "loc_v81")) == "8"
              and _bal_v9.get(("pvr_v8", "wh_default", "")) == "5"
              and _bal_v9.get(("pvr_v8", "wh_v8", "loc_v82")) == "2", _bal_v9)
        check("migracion v8->v9: transferencia v8 pasa a confirmed con linea y movimientos enlazados",
              _trf_v9 is not None and _trf_v9["status"] == "confirmed" and len(_trl_v9) == 1
              and _trl_v9[0]["variant_id"] == "pvr_v8" and _trl_v9[0]["quantity"] == "2"
              and _trl_v9[0]["out_movement_id"] == "stmov_v8c"
              and _trl_v9[0]["in_movement_id"] == "stmov_v8d", (dict(_trf_v9) if _trf_v9 else None, _trl_v9))
        check("migracion v8->v9: lineas de conteo conservan evidencia y reserva conserva datos",
              _cl_v9 is not None and _cl_v9["reference_balance"] == "8"
              and _cl_v9["final_balance"] == "8" and _cl_v9["counted_quantity"] == "8"
              and _res_v9 is not None and _res_v9["location_id"] is None
              and _res_v9["quantity"] == "1", (dict(_cl_v9) if _cl_v9 else None))
        c.close()
        check("migracion v8->v9: foreign_key_check limpio", fk_ok(srv.tenant_path("co_v8")))

        # reejecucion idempotente sobre BD ya migrada con datos
        c = sqlite3.connect(srv.tenant_path("co_v8")); c.row_factory = sqlite3.Row
        before_bals = c.execute("SELECT COUNT(*) FROM stock_balances").fetchone()[0]
        before_lines = c.execute("SELECT COUNT(*) FROM stock_transfer_lines").fetchone()[0]
        c.execute("DELETE FROM schema_versions WHERE scope='core' AND version>=9")
        c.commit()
        srv._init_tenant(c, "co_v8")
        check("migracion v9 reejecutada: idempotente sin duplicar saldos/lineas",
              tversions(c).get("core") == 11
              and c.execute("SELECT COUNT(*) FROM stock_balances").fetchone()[0] == before_bals
              and c.execute("SELECT COUNT(*) FROM stock_transfer_lines").fetchone()[0] == before_lines,
              (before_bals, before_lines))
        c.close()

        # rollback completo ante fallo en v9 (vista stock_transfer_lines rompe el paso)
        shutil.copy(srv.tenant_path("co_v8_base"), srv.tenant_path("co_bad"))
        c = sqlite3.connect(srv.tenant_path("co_bad")); c.row_factory = sqlite3.Row
        c.execute("CREATE VIEW stock_transfer_lines AS SELECT 1 AS id")
        c.commit()
        _raised = False
        try:
            srv._init_tenant(c, "co_bad")
        except Exception:
            _raised = True
        check("migracion con fallo v9: excepcion, core sigue en 8 y esquema v8 intacto",
              _raised and tversions(c).get("core") == 8
              and "location_id" not in cols(c, "stock_balances")
              and "variant_id" in cols(c, "stock_transfers")
              and "reference_balance" not in cols(c, "stock_count_lines")
              and c.execute("SELECT COUNT(*) FROM stock_movements").fetchone()[0] == 4
              and c.execute("SELECT quantity FROM stock_balances WHERE variant_id='pvr_v8' "
                            "AND warehouse_id='wh_default'").fetchone()[0] == "13",
              (dict(tversions(c)), sorted(cols(c, "stock_balances"))))
        c.execute("DROP VIEW stock_transfer_lines"); c.commit(); c.close()
        c = sqlite3.connect(srv.tenant_path("co_bad")); c.row_factory = sqlite3.Row
        srv._init_tenant(c, "co_bad")
        _bal_bad = {(r["variant_id"], r["warehouse_id"], r["location_id"]): r["quantity"]
                    for r in c.execute("SELECT * FROM stock_balances").fetchall()}
        check("migracion v9 tras retirar obstaculo: completa y reconstruye por ubicacion",
              tversions(c).get("core") == 11
              and _bal_bad.get(("pvr_v8", "wh_default", "loc_v81")) == "8"
              and _bal_bad.get(("pvr_v8", "wh_default", "")) == "5"
              and c.execute("SELECT COUNT(*) FROM stock_transfer_lines WHERE transfer_id='strf_v8trf'").fetchone()[0] == 1)
        c.close()
        check("migracion v9 rollback: foreign_key_check limpio al final", fk_ok(srv.tenant_path("co_bad")))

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
