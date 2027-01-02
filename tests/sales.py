#!/usr/bin/env python3
"""Etapa 6: Ventas y facturacion (dominio + migracion core v10).

Sobre una copia temporal del arbol:
- Migracion core v10: fresco, idempotencia, upgrade v9->v10 conservando
  datos, rollback ante fallo y foreign_key_check limpio.
- Contactos/Productos/Inventario/Finanzas: cliente con rol, snapshots,
  importes en centavos, cantidades decimales exactas, reservas y despachos
  mediante servicios de Inventario, una FinancialTransaction por pago.
- Cotizaciones, pedidos, facturacion total/parcial, inmutabilidad, notas de
  credito, devoluciones con recepcion fisica, pagos, aplicaciones y
  anulaciones, secuencias fiscales concurrentes, idempotencia, permisos por
  sucursal/almacen, aislamiento multi-tenant y auditoria.

Uso:  python3 tests/sales.py
"""
import importlib.util
import json
import os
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
PORT = 18190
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
    spec = importlib.util.spec_from_file_location("sales_server", os.path.join(work, "server.py"))
    srv = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(srv)
    conn = srv.get_db()
    try:
        srv.discover_modules(conn)
    finally:
        conn.close()
    return srv


def main():
    tmp = tempfile.mkdtemp(prefix="erp-sales-")
    work = os.path.join(tmp, "erp")
    shutil.copytree(ROOT, work, ignore=shutil.ignore_patterns(
        ".git", "erp.db*", "uploads", "tenants", "__pycache__", "*.pyc", "backups"))
    env = dict(os.environ, PORT=str(PORT))
    proc = subprocess.Popen([sys.executable, "server.py"], cwd=work, env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    admin, member, member_none, out_admin = {}, {}, {}, {}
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

        s, j = req(admin, "POST", "/api/setup", {"name": "Admin", "username": "admin@sales.com",
                                                 "password": "admin12345", "company": "Ventas SRL"})
        check("setup admin (super)", s in (200, 201), (s, j))
        co1 = j["user"]["company_id"]
        s, j = req(admin, "PUT", "/api/company/fiscal-profile",
                   {"rnc": "101000007", "legal_name": "Ventas SRL", "regime": "Credito fiscal"})
        check("perfil fiscal de la empresa para snapshots", s == 200, (s, j))
        s, j = req(admin, "POST", "/api/users", {"name": "Vendedor", "username": "member@sales.com",
                                                 "password": "member123", "role": "member"})
        mem_id = (j.get("user") or {}).get("id")
        s, j = req(admin, "POST", "/api/users", {"name": "Sin Sucursal", "username": "none@sales.com",
                                                 "password": "member123", "role": "member"})
        mem_none_id = (j.get("user") or {}).get("id")
        check("crear miembros", bool(mem_id and mem_none_id), (j,))
        s, j = req(member, "POST", "/api/login", {"username": "member@sales.com", "password": "member123"})
        check("login vendedor", s == 200, (s, j))
        s, j = req(member_none, "POST", "/api/login", {"username": "none@sales.com", "password": "member123"})
        check("login miembro sin sucursal", s == 200, (s, j))
        # miembro con acceso a sucursal/almacen predeterminados
        for path, body in (
            ("/api/org/users/%s/branch-access" % mem_id, {"branch_id": "br_default"}),
            ("/api/org/users/%s/warehouse-access" % mem_id, {"warehouse_id": "wh_default"}),
        ):
            s, _ = req(admin, "POST", path, body)
            check("acceso organizacional " + path.split("/")[-1], s == 200, s)
        # segunda sucursal/almacen para permisos por sucursal
        s, j = req(admin, "POST", "/api/org/branches", {"name": "Sucursal Dos", "code": "S2"})
        br2 = _id(j, "branch")
        s2, j2 = req(admin, "POST", "/api/org/warehouses", {"branch_id": br2, "name": "Almacen Dos", "code": "W2"})
        wh2 = _id(j2, "warehouse")
        check("segunda sucursal/almacen", s == 201 and s2 == 201 and br2 and wh2, (s, j, s2, j2))
        # otra empresa
        s, j = req(admin, "POST", "/api/companies", {"name": "Otra Ventas SRL"})
        co2 = (j.get("company") or {}).get("id")
        s, j = req(admin, "POST", "/api/users", {"name": "Admin Otra", "username": "admin2@sales.com",
                                                 "password": "admin2pass", "role": "admin", "company_id": co2})
        check("admin otra empresa", s == 201, (s, j))
        s, j = req(out_admin, "POST", "/api/login", {"username": "admin2@sales.com", "password": "admin2pass"})
        check("login admin otra empresa", s == 200, (s, j))

        # ---------- contactos y productos ----------
        s, j = req(admin, "POST", "/api/contacts", {"name": "Cliente Uno SA", "type": "company",
                                                    "roles": ["cliente"], "email": "cliente@uno.do",
                                                    "phone": "809-555-0101"})
        cli = _id(j, "contact")
        check("contacto cliente existente", s == 201 and cli, (s, j))
        s, j = req(admin, "POST", "/api/contacts", {"name": "Solo Proveedor SRL", "type": "company",
                                                    "roles": ["proveedor"]})
        prov = _id(j, "contact")
        s2, j2 = req(admin, "POST", "/api/contacts", {"name": "Cliente Inactivo SA", "type": "company",
                                                      "roles": ["cliente"]})
        cli_inact = _id(j2, "contact")
        req(admin, "PATCH", "/api/contacts/" + cli_inact, {"active": False})
        check("contactos de prueba (cliente, proveedor, inactivo)", bool(cli and prov and cli_inact), (cli, prov, cli_inact))

        s, j = req(admin, "POST", "/api/products", {"name": "Laptop", "code": "LAP-1", "unit_id": "uom_und"})
        prod1 = _id(j, "product"); var1 = ((j.get("product") or {}).get("variants") or [{}])[0].get("id")
        s2, j2 = req(admin, "POST", "/api/products/%s/variants" % prod1,
                     {"name": "16GB", "sku": "LAP-16", "attributes": {"ram": "16GB"}})
        var1b = _id(j2, "variant")
        s3, j3 = req(admin, "POST", "/api/products", {"name": "Mouse", "code": "MOU-1", "unit_id": "uom_und"})
        prod2 = _id(j3, "product"); var2 = ((j3.get("product") or {}).get("variants") or [{}])[0].get("id")
        s4, j4 = req(admin, "POST", "/api/products", {"name": "Instalacion", "code": "SRV-1",
                                                      "type": "service", "unit_id": "uom_und"})
        prod_srv = _id(j4, "product"); var_srv = ((j4.get("product") or {}).get("variants") or [{}])[0].get("id")
        check("productos de prueba (bienes, variantes, servicio)",
              s == 201 and prod1 and var1 and var1b and prod2 and var2 and prod_srv and var_srv, (s, j2, j3, j4))
        for var, qty in ((var1, "20"), (var1b, "10"), (var2, "30")):
            st, jj = req(admin, "POST", "/api/inventory/movements",
                         {"variant_id": var, "warehouse_id": "wh_default", "movement_type": "in", "quantity": qty})
            check("stock inicial de producto/variante", st == 201, (st, jj))
        # busqueda remota de clientes sobre API oficial Contactos (nombre, documento, correo, telefono)
        s, j = req(member, "GET", "/api/contacts?role=cliente&active=true&q=cliente@uno.do")
        check("contactos: busqueda oficial por correo devuelve cliente activo",
              s == 200 and any(c["id"] == cli for c in j.get("contacts") or []), (s, j))
        s, j = req(member, "GET", "/api/contacts?role=cliente&active=true&q=8095550101")
        check("contactos: busqueda oficial por telefono normalizado devuelve cliente",
              s == 200 and any(c["id"] == cli for c in j.get("contacts") or []), (s, j))
        s, j = req(member, "GET", "/api/contacts?role=cliente&active=true&limit=1")
        check("contactos: filtro active=true y paginacion para buscador remoto",
              s == 200 and len(j.get("contacts") or []) == 1
              and all(c["active"] for c in j.get("contacts") or [])
              and "pagination" in j, (s, j))
        s, j = req(member, "GET", "/api/contacts?active=maybe")
        check("contactos: filtro active invalido -> 400", s == 400, (s, j))
        # buscador remoto de productos/servicios por variante con paginacion e imagen
        s, j = req(member, "GET", "/api/sales/variants?q=Laptop&limit=1&offset=0")
        _vp0 = j.get("variants") or []
        check("variantes: busqueda remota paginada por nombre con metadata de producto",
              s == 200 and len(_vp0) == 1 and (j.get("pagination") or {}).get("total") == 2
              and (j.get("pagination") or {}).get("has_more") is True
              and _vp0[0].get("variants_count") == 2
              and "primary_image" in _vp0[0] and "unit_code" in _vp0[0], (s, j))
        s2, j2 = req(member, "GET", "/api/sales/variants?q=Laptop&limit=1&offset=1")
        check("variantes: segunda pagina remota devuelve la otra variante",
              s2 == 200 and len(j2.get("variants") or []) == 1
              and j2["variants"][0]["id"] != _vp0[0]["id"]
              and (j2.get("pagination") or {}).get("has_more") is False, (s2, j2))
        s, j = req(member, "GET", "/api/sales/variants?q=zzz-no-existe&limit=8&offset=0")
        check("variantes: busqueda sin resultados devuelve lista vacia paginada",
              s == 200 and (j.get("variants") or []) == []
              and (j.get("pagination") or {}).get("total") == 0, (s, j))
        s, j = req(member, "GET", "/api/sales/variants?limit=9999")
        check("variantes: limite de paginacion fuera de rango -> 400", s == 400, (s, j))
        s, j = req(admin, "GET", "/api/sales/payment-methods")
        pms = j.get("payment_methods") or []
        check("metodos de pago semilla disponibles (Efectivo/Transferencia/Tarjeta/Cheque)",
              s == 200 and {"CASH", "TRANSFER", "CARD", "CHECK"} <= {p["code"] for p in pms}, pms)
        pm_cash = next((p["id"] for p in pms if p["code"] == "CASH"), "pm_cash")

        # ---------- secuencias fiscales (admin) ----------
        s, j = req(member, "GET", "/api/sales/fiscal-sequences")
        check("secuencia: member con permiso de consulta lista vacio (200)", s == 200 and j.get("sequences") == [], (s, j))
        s, j = req(member, "POST", "/api/sales/fiscal-sequences", {"document_type": "B01", "prefix": "B01",
                                                                   "range_start": 1, "range_end": 10})
        check("secuencia: member no crea (403)", s == 403, (s, j))
        s, j = req(admin, "POST", "/api/sales/fiscal-sequences", {"document_type": "B01", "prefix": "B01",
                                                                   "range_start": 1, "range_end": 100})
        seq_b01 = _id(j, "sequence")
        check("secuencia: admin crea B01 rango 1..5", s == 201 and seq_b01, (s, j))
        s, j = req(admin, "POST", "/api/sales/fiscal-sequences", {"document_type": "B01", "prefix": "B01",
                                                                   "range_start": 1, "range_end": 100})
        check("secuencia: duplicada -> 409", s == 409, (s, j))
        s, j = req(admin, "POST", "/api/sales/fiscal-sequences", {"document_type": "B01", "prefix": "B02",
                                                                   "range_start": 10, "range_end": 5})
        check("secuencia: rango invalido -> 400", s == 400, (s, j))
        s, j = req(admin, "POST", "/api/sales/fiscal-sequences", {"document_type": "B02", "prefix": "B02",
                                                                   "range_start": 1, "range_end": 100,
                                                                   "valid_from": "2020-01-01",
                                                                   "valid_until": "2020-12-31"})
        seq_expired = _id(j, "sequence")
        check("secuencia: B02 vencida creada", s == 201 and seq_expired, (s, j))
        s, j = req(admin, "POST", "/api/sales/fiscal-sequences", {"document_type": "B04", "prefix": "B04",
                                                                   "range_start": 1, "range_end": 1})
        seq_one = _id(j, "sequence")
        check("secuencia: B04 rango de un numero", s == 201 and seq_one, (s, j))
        s, j = req(admin, "POST", "/api/sales/fiscal-sequences", {"document_type": "ECF31", "prefix": "E31",
                                                                   "range_start": 1, "range_end": 100})
        seq_ecf = _id(j, "sequence")
        check("secuencia: tipo configurable ECF31", s == 201 and seq_ecf, (s, j))

        # ---------- cotizaciones ----------
        line1 = {"product_id": prod1, "variant_id": var1, "quantity": "2",
                 "unit_price": 10000, "discount_amount": 1000, "tax_rate": "0.18"}
        line2 = {"product_id": prod_srv, "variant_id": var_srv, "quantity": "1",
                 "unit_price": 5000, "tax_rate": "0.18"}
        s, j = req(admin, "POST", "/api/sales/quotes", {"contact_id": prov, "lines": [line1]})
        check("cotizacion: contacto sin rol cliente -> 400", s == 400, (s, j))
        s, j = req(admin, "POST", "/api/sales/quotes", {"contact_id": cli_inact, "lines": [line1]})
        check("cotizacion: contacto inactivo -> 400", s == 400, (s, j))
        s, j = req(admin, "POST", "/api/sales/quotes", {"contact_id": cli,
                   "lines": [{"product_id": prod1, "variant_id": var1, "quantity": "0", "unit_price": 100}]})
        check("cotizacion: cantidad cero -> 400", s == 400, (s, j))
        s, j = req(admin, "POST", "/api/sales/quotes", {"contact_id": cli,
                   "lines": [{"product_id": prod1, "variant_id": var1, "quantity": "1", "unit_price": "100"}]})
        check("cotizacion: precio string/float prohibido -> 400", s == 400, (s, j))
        s, j = req(admin, "POST", "/api/sales/quotes", {"contact_id": cli,
                   "lines": [{"product_id": prod1, "variant_id": var1, "quantity": "1", "unit_price": 100,
                              "tax_rate": "18"}]})
        check("cotizacion: tax_rate invalido (>1) -> 400", s == 400, (s, j))
        s, j = req(member, "POST", "/api/sales/quotes", {"contact_id": cli, "lines": [line1, line2],
                                                         "subtotal": 1, "grand_total": 1, "currency": "USD"})
        check("cotizacion: moneda distinta a la del tenant -> 400", s == 400, (s, j))
        s, j = req(member, "POST", "/api/sales/quotes", {"contact_id": cli, "lines": [line1, line2],
                                                         "notes": "propuesta cliente", "subtotal": 1, "grand_total": 1})
        q1 = _id(j, "quote"); _q = j.get("quote") or {}
        check("cotizacion: crear borrador con snapshots y totales calculados en backend",
              s == 201 and q1 and _q.get("status") == "draft" and _q.get("number") == "COT-000001"
              and _q.get("subtotal") == 25000 and _q.get("discount_total") == 1000
              and _q.get("tax_total") == 4320 and _q.get("grand_total") == 28320
              and len(_q.get("lines") or []) == 2
              and _q["lines"][0]["description_snapshot"] == "Laptop"
              and _q["lines"][0]["unit_price"] == 10000, (s, j))
        s, j = req(member, "GET", "/api/sales/quotes/" + q1)
        check("cotizacion: detalle consultable por member", s == 200 and (j.get("quote") or {}).get("id") == q1, (s, j))
        s, j = req(admin, "PATCH", "/api/sales/quotes/" + q1, {"notes": "nota editada", "lines": [line1]})
        check("cotizacion: editar borrador recalcula totales",
              s == 200 and (j.get("quote") or {}).get("grand_total") == 22420
              and (j.get("quote") or {}).get("notes") == "nota editada", (s, j))
        _qu = (j.get("quote") or {}).get("updated_at")
        s, j = req(admin, "PATCH", "/api/sales/quotes/" + q1, {"notes": "conflicto", "base_updated_at": "2020-01-01T00:00:00"})
        check("cotizacion: base_updated_at obsoleta -> 409 conflict", s == 409 and j.get("code") == "conflict", (s, j))
        s, j = req(admin, "POST", "/api/sales/quotes/%s/status" % q1, {"status": "accepted"})
        check("cotizacion: transicion invalida draft->accepted -> 409", s == 409, (s, j))
        s, j = req(admin, "PATCH", "/api/sales/quotes/" + q1, {"lines": [line1, line2]})
        s, j = req(member, "POST", "/api/sales/quotes/%s/status" % q1, {"status": "sent"})
        check("cotizacion: enviar (sent)", s == 200 and (j.get("quote") or {}).get("status") == "sent", (s, j))
        s, j = req(member, "POST", "/api/sales/quotes/%s/status" % q1, {"status": "accepted"})
        check("cotizacion: aceptar (accepted)", s == 200 and (j.get("quote") or {}).get("status") == "accepted", (s, j))
        s, j = req(admin, "PATCH", "/api/sales/quotes/" + q1, {"notes": "no editable"})
        check("cotizacion: no editable fuera de borrador -> 409", s == 409, (s, j))
        s, j = req(member, "POST", "/api/sales/quotes/%s/convert" % q1, {"branch_id": "br_default"})
        o1 = _id(j, "order"); _o1 = j.get("order") or {}
        check("cotizacion->pedido: conversion atomica conserva snapshots y totales",
              s == 201 and o1 and _o1.get("quote_id") == q1 and _o1.get("status") == "draft"
              and _o1.get("number") == "PED-000001" and _o1.get("grand_total") == 28320
              and len(_o1.get("lines") or []) == 2
              and _o1["lines"][0]["description_snapshot"] == "Laptop"
              and _o1["lines"][0]["invoiced_quantity"] == "0", (s, j))
        s, j = req(member, "GET", "/api/sales/quotes/" + q1)
        check("cotizacion: queda converted y enlazada al pedido",
              s == 200 and (j.get("quote") or {}).get("status") == "converted"
              and (j.get("quote") or {}).get("converted_order_id") == o1, (s, j))
        s, j = req(member, "POST", "/api/sales/quotes/%s/convert" % q1, {"branch_id": "br_default"})
        check("cotizacion: no se convierte dos veces -> 409 already_converted",
              s == 409 and j.get("code") == "already_converted", (s, j))
        # cotizacion vencida
        s, j = req(admin, "POST", "/api/sales/quotes", {"contact_id": cli, "issue_date": "2020-01-01",
                                                        "expiration_date": "2020-01-02", "lines": [line1]})
        qexp = _id(j, "quote")
        req(admin, "POST", "/api/sales/quotes/%s/status" % qexp, {"status": "sent"})
        req(admin, "POST", "/api/sales/quotes/%s/status" % qexp, {"status": "accepted"})
        s, j = req(admin, "POST", "/api/sales/quotes/%s/convert" % qexp, {"branch_id": "br_default"})
        check("cotizacion vencida: no convierte sin autorizacion -> 409 quote_expired",
              s == 409 and j.get("code") == "quote_expired", (s, j))
        s, j = req(member, "POST", "/api/sales/quotes/%s/convert" % qexp,
                   {"branch_id": "br_default", "authorize_expired": True})
        check("cotizacion vencida: member no autoriza excepcion -> 409", s == 409, (s, j))
        s, j = req(admin, "POST", "/api/sales/quotes/%s/convert" % qexp,
                   {"branch_id": "br_default", "authorize_expired": True})
        check("cotizacion vencida: admin autoriza explicitamente y convierte",
              s == 201 and _id(j, "order"), (s, j))
        # conversion concurrente: solo un pedido
        s, j = req(admin, "POST", "/api/sales/quotes", {"contact_id": cli, "lines": [line1]})
        qcon = _id(j, "quote")
        req(admin, "POST", "/api/sales/quotes/%s/status" % qcon, {"status": "sent"})
        req(admin, "POST", "/api/sales/quotes/%s/status" % qcon, {"status": "accepted"})
        bar = threading.Barrier(2); res_q = []
        def _conv(i):
            jar = dict(admin); bar.wait()
            st, jj = req(jar, "POST", "/api/sales/quotes/%s/convert" % qcon, {"branch_id": "br_default"})
            res_q.append(st)
        ths = [threading.Thread(target=_conv, args=(i,)) for i in range(2)]
        for t in ths: t.start()
        for t in ths: t.join()
        cnt = sqlite3.connect(os.path.join(work, "tenants", co1 + ".db")).execute(
            "SELECT COUNT(*) FROM sales_orders WHERE quote_id=?", (qcon,)).fetchone()[0]
        check("concurrencia: dos conversiones simultaneas de misma cotizacion -> una sola gana",
              sorted(res_q) == [201, 409] and cnt == 1, (res_q, cnt))

        # ---------- pedidos directos, edicion, confirmacion, reserva ----------
        s, j = req(admin, "POST", "/api/sales/orders", {"contact_id": cli, "branch_id": "br_default",
                                                        "lines": [line1, line2]})
        o_direct = _id(j, "order")
        check("pedido directo: crear borrador sin cotizacion", s == 201 and o_direct
              and (j.get("order") or {}).get("quote_id") == "", (s, j))
        s, j = req(admin, "POST", "/api/sales/orders", {"contact_id": cli, "branch_id": br2,
                                                        "lines": [line1]})
        o_br2 = _id(j, "order")
        check("pedido en sucursal 2 (admin)", s == 201 and o_br2, (s, j))
        s, j = req(member, "GET", "/api/sales/orders")
        _oids = {o["id"] for o in j.get("orders") or []}
        check("pedidos: member solo ve sucursales accesibles",
              s == 200 and o_direct in _oids and o_br2 not in _oids, (s, _oids))
        s, j = req(member, "GET", "/api/sales/orders/" + o_br2)
        check("pedidos: member sin acceso a sucursal -> 403", s == 403, (s, j))
        s, j = req(member, "POST", "/api/sales/orders", {"contact_id": cli, "branch_id": br2, "lines": [line1]})
        check("pedidos: member no crea en sucursal ajena -> 403", s == 403, (s, j))
        s, j = req(member, "PATCH", "/api/sales/orders/" + o_direct, {"notes": "editar borrador",
                                                                      "lines": [line1]})
        check("pedido borrador: editar lineas/notas", s == 200 and (j.get("order") or {}).get("grand_total") == 22420, (s, j))
        s, j = req(member, "POST", "/api/sales/orders/%s/confirm" % o_direct,
                   {"idempotency_key": "conf-o1"})
        check("pedido: confirmar sin reserva no mueve stock",
              s == 200 and (j.get("order") or {}).get("status") == "confirmed", (s, j))
        s, j = req(admin, "GET", "/api/inventory/balances?variant_id=%s&warehouse_id=wh_default" % var1)
        check("pedido confirmado no genera salida fisica", s == 200 and (j.get("balances") or [{}])[0].get("quantity") == "20", (s, j))
        s, j = req(member, "POST", "/api/sales/orders/%s/confirm" % o_direct, {"idempotency_key": "conf-o1"})
        check("pedido: reintento confirm con misma clave es idempotente", s == 200, (s, j))
        s, j = req(admin, "PATCH", "/api/sales/orders/" + o_direct, {"notes": "hack"})
        check("pedido confirmado: no se edita libremente -> 409", s == 409, (s, j))
        # reserva al confirmar
        s, j = req(admin, "POST", "/api/sales/orders/%s/confirm" % o_br2,
                   {"reserve_stock": True, "warehouse_id": "wh_default"})
        check("pedido: reserva exige almacen de la sucursal -> 400", s == 400, (s, j))
        # pedido nuevo en sucursal default con producto1 qty5, reserva en wh_default
        s, j = req(member, "POST", "/api/sales/orders", {"contact_id": cli, "branch_id": "br_default",
                                                         "lines": [{"product_id": prod1, "variant_id": var1,
                                                                    "quantity": "5", "unit_price": 10000,
                                                                    "tax_rate": "0.18"}]})
        o_res = _id(j, "order"); ol_res = ((j.get("order") or {}).get("lines") or [{}])[0].get("id")
        s, j = req(member, "POST", "/api/sales/orders/%s/confirm" % o_res,
                   {"reserve_stock": True, "warehouse_id": "wh_default", "idempotency_key": "conf-res"})
        _ores = j.get("order") or {}
        check("pedido: confirmar con reserve_stock crea StockReservation sin salida",
              s == 200 and _ores.get("status") == "confirmed"
              and len(_ores.get("reservations") or []) == 1
              and _ores["reservations"][0]["status"] == "active"
              and _ores["reservations"][0]["quantity"] == "5", (s, j))
        s, j = req(admin, "GET", "/api/inventory/balances?variant_id=%s&warehouse_id=wh_default" % var1)
        _b = (j.get("balances") or [{}])[0]
        check("pedido reservado: fisico 20, reservado 5, disponible 15",
              _b.get("quantity") == "20" and _b.get("reserved") == "5" and _b.get("available") == "15", _b)
        s, j = req(member, "POST", "/api/sales/orders/%s/confirm" % o_res,
                   {"reserve_stock": True, "warehouse_id": "wh_default", "idempotency_key": "conf-res"})
        check("pedido: reintento confirmar con reserva no duplica reserva",
              s == 200 and len((j.get("order") or {}).get("reservations") or []) == 1, (s, j))

        # despacho parcial + idempotencia + reserva remanente
        s, j = req(member, "POST", "/api/sales/orders/%s/dispatch" % o_res,
                   {"warehouse_id": "wh_default", "idempotency_key": "disp-1",
                    "lines": [{"order_line_id": ol_res, "quantity": "2"}]})
        d1 = _id(j, "dispatch"); _d1 = j.get("dispatch") or {}
        check("despacho: salida explicita por Inventario y lineas enlazadas",
              s == 201 and d1 and len(_d1.get("lines") or []) == 1
              and _d1["lines"][0]["movement_id"], (s, j))
        s, j = req(admin, "GET", "/api/inventory/balances?variant_id=%s&warehouse_id=wh_default" % var1)
        _b = (j.get("balances") or [{}])[0]
        check("despacho parcial: fisico 18, reserva remanente 3, disponible 15",
              _b.get("quantity") == "18" and _b.get("reserved") == "3" and _b.get("available") == "15", _b)
        s, j = req(member, "GET", "/api/sales/orders/" + o_res)
        _ord = j.get("order") or {}
        check("despacho parcial: pedido partially_fulfilled y dispatched_quantity=2",
              _ord.get("status") == "partially_fulfilled"
              and (_ord.get("lines") or [{}])[0].get("dispatched_quantity") == "2"
              and any(r["status"] == "active" and r["quantity"] == "3" for r in _ord.get("reservations") or []),
              (s, _ord))
        s, j = req(member, "POST", "/api/sales/orders/%s/dispatch" % o_res,
                   {"warehouse_id": "wh_default", "idempotency_key": "disp-1",
                    "lines": [{"order_line_id": ol_res, "quantity": "2"}]})
        s2, j2 = req(admin, "GET", "/api/inventory/balances?variant_id=%s&warehouse_id=wh_default" % var1)
        _b2 = (j2.get("balances") or [{}])[0]
        check("despacho: reintento con misma clave no duplica salida",
              s == 200 and _id(j, "dispatch") == d1 and _b2.get("quantity") == "18", (s, j, _b2))
        s, j = req(member, "POST", "/api/sales/orders/%s/dispatch" % o_res,
                   {"warehouse_id": "wh_default", "idempotency_key": "disp-1-wrong",
                    "lines": [{"order_line_id": ol_res, "quantity": "4"}]})
        check("despacho: cantidad mayor a pendiente -> 409", s == 409, (s, j))
        # despacho restante (3) completa fulfilled y consume reserva
        s, j = req(member, "POST", "/api/sales/orders/%s/dispatch" % o_res,
                   {"warehouse_id": "wh_default", "idempotency_key": "disp-2"})
        s2, j2 = req(admin, "GET", "/api/inventory/balances?variant_id=%s&warehouse_id=wh_default" % var1)
        _b3 = (j2.get("balances") or [{}])[0]
        s3, j3 = req(admin, "GET", "/api/sales/orders/" + o_res)
        check("despacho total: pedido fulfilled, fisico 15, reserva 0",
              s == 201 and _b3.get("quantity") == "15" and _b3.get("reserved") == "0"
              and (j3.get("order") or {}).get("status") == "fulfilled", (s, _b3, j3.get("order", {}).get("status")))
        # cancelar con despachos ->409; cancelar confirmado sin ops libera reserva
        s, j = req(admin, "POST", "/api/sales/orders/%s/cancel" % o_res, {"reason": "x"})
        check("pedido con despachos: no se cancela -> 409", s == 409, (s, j))
        s, j = req(admin, "POST", "/api/sales/orders", {"contact_id": cli, "branch_id": "br_default",
                                                        "lines": [{"product_id": prod2, "variant_id": var2,
                                                                   "quantity": "2", "unit_price": 1000}]})
        o_cancel = _id(j, "order")
        req(admin, "POST", "/api/sales/orders/%s/confirm" % o_cancel,
            {"reserve_stock": True, "warehouse_id": "wh_default"})
        s, j = req(admin, "POST", "/api/sales/orders/%s/cancel" % o_cancel, {"reason": "cliente cancelo"})
        s2, j2 = req(admin, "GET", "/api/inventory/balances?variant_id=%s&warehouse_id=wh_default" % var2)
        check("pedido confirmado cancelado libera reserva sin mover stock",
              s == 200 and (j.get("order") or {}).get("status") == "cancelled"
              and (j2.get("balances") or [{}])[0].get("quantity") == "30"
              and (j2.get("balances") or [{}])[0].get("reserved") == "0", (s, j, s2, j2))
        # despachos concurrentes sobre pedido reservado
        s, j = req(admin, "POST", "/api/sales/orders", {"contact_id": cli, "branch_id": "br_default",
                                                        "lines": [{"product_id": prod2, "variant_id": var2,
                                                                   "quantity": "4", "unit_price": 1000}]})
        o_race = _id(j, "order"); ol_race = ((j.get("order") or {}).get("lines") or [{}])[0].get("id")
        req(admin, "POST", "/api/sales/orders/%s/confirm" % o_race,
            {"reserve_stock": True, "warehouse_id": "wh_default"})
        bar2 = threading.Barrier(2); res_d = []
        def _disp(i):
            jar = dict(admin); bar2.wait()
            st, jj = req(jar, "POST", "/api/sales/orders/%s/dispatch" % o_race,
                         {"warehouse_id": "wh_default", "idempotency_key": "race-disp-%d" % i,
                          "lines": [{"order_line_id": ol_race, "quantity": "4"}]})
            res_d.append(st)
        ths = [threading.Thread(target=_disp, args=(i,)) for i in range(2)]
        for t in ths: t.start()
        for t in ths: t.join()
        s, j = req(admin, "GET", "/api/inventory/balances?variant_id=%s&warehouse_id=wh_default" % var2)
        _br = (j.get("balances") or [{}])[0]
        check("concurrencia: dos despachos por el total del pedido reservado -> uno gana",
              sorted(res_d) == [201, 409] and _br.get("quantity") == "26" and _br.get("reserved") == "0",
              (res_d, _br))

        # ---------- facturacion parcial/total, secuencias, inmutabilidad ----------
        # o1 (del primer quote) monto 29320; facturar parcialmente 1 linea? usamos o_res ya fulfilled con 5 Laptop
        s, j = req(admin, "POST", "/api/sales/invoices", {"sales_order_id": o_res,
                   "lines": [{"order_line_id": ol_res, "quantity": "2"}]})
        inv1 = _id(j, "invoice"); _inv1 = j.get("invoice") or {}
        check("factura: borrador parcial desde pedido calcula lineas/importes",
              s == 201 and inv1 and (j["invoice"].get("sales_order_id")) == o_res
              and _inv1.get("status") == "draft" and _inv1.get("grand_total") == 23600
              and len(_inv1.get("lines") or []) == 1
              and _inv1["lines"][0]["sales_order_line_id"] == ol_res, (s, j))
        s, j = req(member, "POST", "/api/sales/invoices/%s/issue" % inv1,
                   {"fiscal_document_type": "B01", "fiscal_sequence_id": seq_b01,
                    "idempotency_key": "issue-inv1"})
        _inv1 = j.get("invoice") or {}
        check("factura: emitir asigna secuencia fiscal B01 y congela snapshots",
              s == 200 and _inv1.get("status") == "issued"
              and _inv1.get("fiscal_document_number") == "B011"
              and _inv1.get("fiscal_document_type") == "B01"
              and _inv1.get("balance_due") == 23600 and _inv1.get("paid_total") == 0
              and (_inv1.get("issuer_snapshot") or {}).get("rnc") == "101000007"
              and (_inv1.get("customer_snapshot") or {}).get("name") == "Cliente Uno SA", (s, j))
        s, j = req(member, "POST", "/api/sales/invoices/%s/issue" % inv1,
                   {"fiscal_document_type": "B01", "fiscal_sequence_id": seq_b01,
                    "idempotency_key": "issue-inv1"})
        _seq1 = sqlite3.connect(os.path.join(work, "tenants", co1 + ".db")).execute(
            "SELECT next_number FROM fiscal_document_sequences WHERE id=?", (seq_b01,)).fetchone()[0]
        check("factura: reintento misma idempotency devuelve emitida sin consumir numero",
              s == 200 and _seq1 == 2 and (j.get("invoice") or {}).get("fiscal_document_number") == "B011", (s, _seq1))
        s, j = req(admin, "POST", "/api/sales/invoices/%s/issue" % inv1, {"idempotency_key": "otra-key"})
        check("factura: segunda emision de mismo borrador -> 409 already_issued",
              s == 409 and j.get("code") == "already_issued", (s, j))
        s, j = req(admin, "PATCH", "/api/sales/invoices/" + inv1, {"notes": "hack"})
        check("factura emitida: PATCH prohibido -> 409 immutable", s == 409 and j.get("code") == "immutable", (s, j))
        s, j = req(admin, "DELETE", "/api/sales/invoices/" + inv1)
        check("factura emitida: DELETE prohibido -> 409 immutable", s == 409 and j.get("code") == "immutable", (s, j))
        # sobre-facturacion
        s, j = req(admin, "POST", "/api/sales/invoices", {"sales_order_id": o_res,
                   "lines": [{"order_line_id": ol_res, "quantity": "4"}]})
        check("factura: no permitir facturar mas de lo pendiente -> 409",
              s == 409 and j.get("code") == "invoice_exceeds_order", (s, j))
        _seq = sqlite3.connect(os.path.join(work, "tenants", co1 + ".db")).execute(
            "SELECT next_number FROM fiscal_document_sequences WHERE id=?", (seq_b01,)).fetchone()[0]
        check("factura: intento fallido no consume numero fiscal", _seq == 2, _seq)
        # facturar resto del pedido
        s, j = req(admin, "POST", "/api/sales/invoices", {"sales_order_id": o_res})
        inv2 = _id(j, "invoice")
        s, j = req(admin, "POST", "/api/sales/invoices/%s/issue" % inv2,
                   {"fiscal_document_type": "B01", "fiscal_sequence_id": seq_b01})
        check("factura: segunda factura parcial del pedido y numero fiscal siguiente",
              s == 200 and (j.get("invoice") or {}).get("fiscal_document_number") == "B012"
              and (j.get("invoice") or {}).get("grand_total") == 35400, (s, j))
        s, j = req(admin, "GET", "/api/sales/orders/" + o_res)
        check("factura: pedido pasa a invoiced al facturar todas las cantidades",
              s == 200 and (j.get("order") or {}).get("status") == "invoiced"
              and all(l["invoiced_quantity"] == l["quantity"] for l in (j.get("order") or {}).get("lines") or []), (s, j))
        # factura directa + snapshots historicos tras cambiar catalogo/contacto
        s, j = req(admin, "POST", "/api/sales/invoices", {
            "contact_id": cli, "branch_id": "br_default",
            "lines": [{"product_id": prod1, "variant_id": var1, "quantity": "1",
                       "unit_price": 10000, "tax_rate": "0.18"}]})
        inv_dir = _id(j, "invoice")
        s, j = req(admin, "POST", "/api/sales/invoices/%s/issue" % inv_dir,
                   {"fiscal_document_type": "B01", "fiscal_sequence_id": seq_b01})
        check("factura directa sin pedido: emitida", s == 200 and (j.get("invoice") or {}).get("status") == "issued", (s, j))
        req(admin, "PATCH", "/api/products/" + prod1, {"name": "Laptop Renombrada"})
        req(admin, "PATCH", "/api/contacts/" + cli, {"name": "Cliente Uno Renombrado"})
        s, j = req(member, "GET", "/api/sales/invoices/" + inv_dir)
        _d = j.get("invoice") or {}
        check("factura historica: conserva snapshot de producto/cliente tras cambios",
              s == 200 and _d["lines"][0]["description_snapshot"] == "Laptop"
              and (_d.get("customer_snapshot") or {}).get("name") == "Cliente Uno SA", (s, _d))
        # anulacion factura emitida sin actividad (admin)
        s, j = req(member, "POST", "/api/sales/invoices/%s/void" % inv_dir, {"reason": "duplicada"})
        check("factura: miembro no anula (solo admin) -> 403", s == 403, (s, j))
        s, j = req(admin, "POST", "/api/sales/invoices/%s/void" % inv_dir, {"reason": "duplicada"})
        check("factura: anulacion admin de emitida sin pagos/creditos -> voided",
              s == 200 and (j.get("invoice") or {}).get("status") == "voided"
              and (j.get("invoice") or {}).get("balance_due") == 0, (s, j))
        s, j = req(admin, "POST", "/api/sales/invoices/%s/void" % inv_dir, {"reason": "otra"})
        check("factura: anular dos veces -> 409", s == 409, (s, j))

        # secuencias: agotada, vencida, concurrente, aislamiento
        s, j = req(admin, "POST", "/api/sales/invoices", {"contact_id": cli, "lines": [line1]})
        inv_seq = _id(j, "invoice")
        req(admin, "POST", "/api/sales/invoices/%s/issue" % inv_seq,
            {"fiscal_document_type": "ECF31", "fiscal_sequence_id": seq_ecf})
        s, j = req(admin, "POST", "/api/sales/invoices", {"contact_id": cli, "lines": [line1]})
        inv_exp = _id(j, "invoice")
        s, j = req(admin, "POST", "/api/sales/invoices/%s/issue" % inv_exp,
                   {"fiscal_document_type": "B02", "fiscal_sequence_id": seq_expired})
        check("secuencia vencida: bloquea emision -> 409 fiscal_sequence_expired",
              s == 409 and j.get("code") == "fiscal_sequence_expired", (s, j))
        # secuencia B04 rango 1..1: dos facturas, primera ok segunda agotada
        req(admin, "POST", "/api/sales/invoices", {"contact_id": cli, "lines": [line1]})
        s, j = req(admin, "GET", "/api/sales/invoices?status=draft")
        drafts = [x["id"] for x in j.get("invoices") or []]
        inv_b04_a = drafts[0]
        s, j = req(admin, "POST", "/api/sales/invoices/%s/issue" % inv_b04_a,
                   {"fiscal_document_type": "B04", "fiscal_sequence_id": seq_one})
        _ok_b04 = (s == 200 and (j.get("invoice") or {}).get("fiscal_document_number") == "B041")
        req(admin, "POST", "/api/sales/invoices", {"contact_id": cli, "lines": [line1]})
        s, j = req(admin, "GET", "/api/sales/invoices?status=draft")
        draft2 = [x["id"] for x in j.get("invoices") or [] if x["id"] != inv_b04_a][0]
        s, j = req(admin, "POST", "/api/sales/invoices/%s/issue" % draft2,
                   {"fiscal_document_type": "B04", "fiscal_sequence_id": seq_one})
        check("secuencia agotada: primer numero ok, segundo bloqueado",
              _ok_b04 and s == 409 and j.get("code") == "fiscal_sequence_exhausted", (s, j))
        s, j = req(admin, "GET", "/api/sales/fiscal-sequences/" + seq_one)
        check("secuencia agotada: estado exhausted", s == 200 and (j.get("sequence") or {}).get("status") == "exhausted", (s, j))
        # concurrencia de secuencia: 5 facturas emitidas simultaneamente
        s, j = req(admin, "POST", "/api/sales/fiscal-sequences", {"document_type": "CONC", "prefix": "C",
                                                                   "range_start": 1, "range_end": 50})
        seq_conc = _id(j, "sequence")
        draft_ids = []
        for i in range(5):
            s, j = req(admin, "POST", "/api/sales/invoices", {"contact_id": cli, "lines": [line1]})
            draft_ids.append(_id(j, "invoice"))
        bar3 = threading.Barrier(5); res_seq = []
        def _issue(i):
            jar = dict(admin); bar3.wait()
            st, jj = req(jar, "POST", "/api/sales/invoices/%s/issue" % draft_ids[i],
                         {"fiscal_document_type": "CONC", "fiscal_sequence_id": seq_conc})
            res_seq.append((st, (jj.get("invoice") or {}).get("fiscal_document_number")))
        ths = [threading.Thread(target=_issue, args=(i,)) for i in range(5)]
        for t in ths: t.start()
        for t in ths: t.join()
        _nums = [x[1] for x in res_seq if x[0] == 200]
        check("concurrencia secuencia fiscal: 5 emisiones -> 5 numeros unicos",
              len(_nums) == 5 and len(set(_nums)) == 5 and set(_nums) == {"C1", "C2", "C3", "C4", "C5"},
              res_seq)
        s, j = req(admin, "GET", "/api/sales/fiscal-sequences/" + seq_conc)
        check("concurrencia secuencia: next_number avanza exactamente 6",
              s == 200 and (j.get("sequence") or {}).get("next_number") == 6, (s, j))

        # ---------- pagos y aplicaciones ----------
        # inv1 total 23600; pago parcial 10000 aplicado
        s, j = req(member, "POST", "/api/sales/payments", {
            "contact_id": cli, "payment_method_id": pm_cash, "amount": 10000,
            "reference": "REF-1", "post": True, "idempotency_key": "pay-1",
            "allocations": [{"invoice_id": inv1, "amount": 10000}]})
        pay1 = _id(j, "payment"); _p1 = j.get("payment") or {}
        check("pago parcial: contabilizado, aplicado y con FinancialTransaction unica",
              s == 201 and pay1 and _p1.get("status") == "posted"
              and len(_p1.get("allocations") or []) == 1
              and (_p1.get("financial_transaction") or {}).get("amount_cents") == 10000
              and (_p1.get("financial_transaction") or {}).get("direction") == "in"
              and (_p1.get("financial_transaction") or {}).get("status") == "posted", (s, j))
        s, j = req(admin, "GET", "/api/sales/invoices/" + inv1)
        _inv = j.get("invoice") or {}
        check("pago parcial: factura partially_paid, paid 10000, balance 13600",
              s == 200 and _inv.get("status") == "partially_paid"
              and _inv.get("paid_total") == 10000 and _inv.get("balance_due") == 13600, (s, _inv))
        s, j = req(admin, "POST", "/api/sales/payments", {
            "contact_id": cli, "payment_method_id": pm_cash, "amount": 10000,
            "reference": "REF-1", "post": True, "idempotency_key": "pay-1",
            "allocations": [{"invoice_id": inv1, "amount": 10000}]})
        check("pago: reintento con misma idempotency devuelve pago existente",
              s == 200 and _id(j, "payment") == pay1, (s, j))
        s, j = req(admin, "POST", "/api/sales/payments", {
            "contact_id": cli, "payment_method_id": pm_cash, "amount": 10000,
            "reference": "otro", "post": True, "idempotency_key": "pay-1",
            "allocations": [{"invoice_id": inv1, "amount": 5000}]})
        check("pago: misma clave con otro contenido -> 409 idempotency_conflict",
              s == 409 and j.get("code") == "idempotency_conflict", (s, j))
        s, j = req(admin, "POST", "/api/sales/payments", {
            "contact_id": cli, "payment_method_id": pm_cash, "amount": 5000,
            "post": True, "allocations": [{"invoice_id": inv1, "amount": 6000}]})
        check("pago: aplicacion mayor al importe del pago -> 409", s == 409, (s, j))
        s, j = req(admin, "POST", "/api/sales/payments", {
            "contact_id": cli, "payment_method_id": pm_cash, "amount": 20000,
            "post": True, "allocations": [{"invoice_id": inv1, "amount": 20000}]})
        check("pago: aplicacion mayor al saldo de factura -> 409", s == 409, (s, j))
        # pago anticipado sin aplicacion + aplicacion posterior
        s, j = req(admin, "POST", "/api/sales/payments", {
            "contact_id": cli, "payment_method_id": pm_cash, "amount": 13600,
            "post": True, "idempotency_key": "pay-adv"})
        pay_adv = _id(j, "payment")
        check("pago anticipado: se contabiliza sin aplicaciones",
              s == 201 and (j.get("payment") or {}).get("status") == "posted"
              and (j.get("payment") or {}).get("allocations") == [], (s, j))
        s, j = req(admin, "POST", "/api/sales/payment-allocations",
                   {"payment_id": pay_adv, "invoice_id": inv1, "amount": 13600})
        check("aplicacion posterior: salda factura y queda paid",
              s == 201 and (j.get("payment") or {}).get("amount") == 13600, (s, j))
        s, j = req(admin, "GET", "/api/sales/invoices/" + inv1)
        check("factura: saldo 0 y estado paid tras pagos",
              s == 200 and (j.get("invoice") or {}).get("balance_due") == 0
              and (j.get("invoice") or {}).get("paid_total") == 23600
              and (j.get("invoice") or {}).get("status") == "paid", (s, j))
        # financiera: exactamente una transaccion por pago, sin duplicados
        _c = sqlite3.connect(os.path.join(work, "tenants", co1 + ".db"))
        _ftx = _c.execute("SELECT COUNT(*) FROM financial_transactions WHERE source_type='sales_payment' AND source_id=?",
                          (pay1,)).fetchone()[0]
        _tabs = {r[0] for r in _c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        _c.close()
        check("finanzas: exactamente una FinancialTransaction por pago y sin JournalEntry duplicado",
              _ftx == 1 and "journal_entries" not in _tabs and "journal_entry_lines" not in _tabs, (_ftx, sorted(_tabs)))
        # concurrencia: dos pagos aplicando mismo saldo
        s, j = req(admin, "POST", "/api/sales/invoices", {"contact_id": cli, "lines": [
            {"product_id": prod2, "variant_id": var2, "quantity": "1", "unit_price": 10000, "tax_rate": "0"}]})
        inv_race = _id(j, "invoice")
        req(admin, "POST", "/api/sales/invoices/%s/issue" % inv_race,
            {"fiscal_document_type": "B01", "fiscal_sequence_id": seq_b01})
        pay_drafts = []
        for i in range(2):
            s, j = req(admin, "POST", "/api/sales/payments", {
                "contact_id": cli, "payment_method_id": pm_cash, "amount": 10000})
            pay_drafts.append(_id(j, "payment"))
        bar4 = threading.Barrier(2); res_pay = []
        def _postpay(i):
            jar = dict(admin); bar4.wait()
            st, jj = req(jar, "POST", "/api/sales/payments/%s/post" % pay_drafts[i],
                         {"idempotency_key": "race-pay-%d" % i,
                          "allocations": [{"invoice_id": inv_race, "amount": 10000}]})
            res_pay.append(st)
        ths = [threading.Thread(target=_postpay, args=(i,)) for i in range(2)]
        for t in ths: t.start()
        for t in ths: t.join()
        s, j = req(admin, "GET", "/api/sales/invoices/" + inv_race)
        check("concurrencia: dos pagos por el mismo saldo -> solo uno aplica",
              sorted(res_pay) == [200, 409] and (j.get("invoice") or {}).get("paid_total") == 10000
              and (j.get("invoice") or {}).get("balance_due") == 0, (res_pay, j.get("invoice", {}).get("balance_due")))
        s, j = req(admin, "POST", "/api/sales/payments/%s/void" % pay1, {"reason": "error de cobro"})
        check("pago: anulacion admin revierte aplicacion y FinancialTransaction",
              s == 200 and (j.get("payment") or {}).get("status") == "voided"
              and (j.get("payment") or {}).get("financial_transaction", {}).get("status") == "voided", (s, j))
        s, j = req(admin, "GET", "/api/sales/invoices/" + inv1)
        check("pago anulado: factura recupera saldo pendiente",
              s == 200 and (j.get("invoice") or {}).get("paid_total") == 13600
              and (j.get("invoice") or {}).get("balance_due") == 10000
              and (j.get("invoice") or {}).get("status") == "partially_paid", (s, j))
        s, j = req(member, "POST", "/api/sales/payments/%s/void" % pay_adv, {"reason": "x"})
        check("pago: member no anula -> 403", s == 403, (s, j))
        # validaciones de pago
        s, j = req(admin, "POST", "/api/sales/payments", {"contact_id": prov, "payment_method_id": pm_cash, "amount": 100})
        check("pago: contacto sin rol cliente -> 400", s == 400, (s, j))
        s, j = req(admin, "POST", "/api/sales/payments", {"contact_id": cli, "payment_method_id": "pm_nope", "amount": 100})
        check("pago: metodo inexistente -> 404", s == 404, (s, j))
        s, j = req(admin, "POST", "/api/sales/payments", {"contact_id": cli, "payment_method_id": pm_cash, "amount": 0})
        check("pago: importe cero -> 400", s == 400, (s, j))

        # ---------- notas de credito ----------
        # factura nueva para credito/nota de credito
        s, j = req(admin, "POST", "/api/sales/invoices", {"contact_id": cli, "lines": [
            {"product_id": prod1, "variant_id": var1, "quantity": "2", "unit_price": 10000, "tax_rate": "0.18"}]})
        inv_cn = _id(j, "invoice")
        req(admin, "POST", "/api/sales/invoices/%s/issue" % inv_cn,
            {"fiscal_document_type": "B01", "fiscal_sequence_id": seq_b01})
        s, j = req(admin, "GET", "/api/sales/invoices/" + inv_cn)
        il_cn = (j.get("invoice") or {}).get("lines")[0]["id"]
        s, j = req(admin, "POST", "/api/sales/credit-notes", {
            "invoice_id": inv_cn, "reason": "descuento acordado",
            "lines": [{"invoice_line_id": il_cn, "quantity": "1"}]})
        cn1 = _id(j, "credit_note"); _cn1 = j.get("credit_note") or {}
        check("nota de credito: borrador parcial con importes proporcionales",
              s == 201 and cn1 and _cn1.get("status") == "draft"
              and _cn1.get("grand_total") == 11800, (s, j))
        # usar una secuencia nueva para notas de credito
        s, j = req(admin, "POST", "/api/sales/fiscal-sequences", {"document_type": "NC", "prefix": "N",
                                                                   "range_start": 1, "range_end": 20})
        seq_nc = _id(j, "sequence")
        s, j = req(admin, "POST", "/api/sales/credit-notes/%s/issue" % cn1,
                   {"fiscal_document_type": "NC", "fiscal_sequence_id": seq_nc,
                    "idempotency_key": "cn1"})
        _cn1 = j.get("credit_note") or {}
        check("nota de credito: emitida con secuencia y reduce saldo de factura",
              s == 200 and _cn1.get("status") == "issued"
              and _cn1.get("fiscal_document_number") == "N1"
              and _cn1.get("grand_total") == 11800
              and _cn1["lines"][0]["invoice_line_id"] == il_cn, (s, j))
        s, j = req(admin, "GET", "/api/sales/invoices/" + inv_cn)
        _inv = j.get("invoice") or {}
        check("nota de credito: factura refleja credited_total y balance",
              s == 200 and _inv.get("credited_total") == 11800
              and _inv.get("balance_due") == 11800
              and _inv["lines"][0]["credited_quantity"] == "1", (s, _inv))
        s, j = req(admin, "POST", "/api/sales/credit-notes/%s/issue" % cn1,
                   {"fiscal_document_type": "NC", "fiscal_sequence_id": seq_nc, "idempotency_key": "cn1"})
        check("nota de credito: reintento con misma clave no consume otro numero",
              s == 200 and (j.get("credit_note") or {}).get("fiscal_document_number") == "N1", (s, j))
        s, j = req(admin, "PATCH", "/api/sales/credit-notes/" + cn1, {"reason": "hack"})
        check("nota de credito emitida: inmutable -> 409", s == 409, (s, j))
        s, j = req(admin, "POST", "/api/sales/credit-notes", {
            "invoice_id": inv_cn, "reason": "excede",
            "lines": [{"invoice_line_id": il_cn, "quantity": "2"}]})
        check("nota de credito: exceder cantidad pendiente -> 409 credit_exceeds_quantity",
              s == 409 and j.get("code") == "credit_exceeds_quantity", (s, j))
        # credito restante -> total
        s, j = req(admin, "POST", "/api/sales/credit-notes", {
            "invoice_id": inv_cn, "reason": "resto",
            "lines": [{"invoice_line_id": il_cn, "quantity": "1"}]})
        cn2 = _id(j, "credit_note")
        s, j = req(admin, "POST", "/api/sales/credit-notes/%s/issue" % cn2,
                   {"fiscal_document_type": "NC", "fiscal_sequence_id": seq_nc})
        s, j = req(admin, "GET", "/api/sales/invoices/" + inv_cn)
        check("nota de credito: credito completo deja saldo 0",
              s == 200 and (j.get("invoice") or {}).get("credited_total") == 23600
              and (j.get("invoice") or {}).get("balance_due") == 0, (s, j))
        # concurrencia credito: dos notas borrador por el total restante
        s, j = req(admin, "POST", "/api/sales/invoices", {"contact_id": cli, "lines": [
            {"product_id": prod1, "variant_id": var1, "quantity": "2", "unit_price": 10000, "tax_rate": "0.18"}]})
        inv_cn_race = _id(j, "invoice")
        req(admin, "POST", "/api/sales/invoices/%s/issue" % inv_cn_race,
            {"fiscal_document_type": "B01", "fiscal_sequence_id": seq_b01})
        s, j = req(admin, "GET", "/api/sales/invoices/" + inv_cn_race)
        il_race = (j.get("invoice") or {}).get("lines")[0]["id"]
        cn_drafts = []
        for i in range(2):
            s, j = req(admin, "POST", "/api/sales/credit-notes", {
                "invoice_id": inv_cn_race, "reason": "carrera",
                "lines": [{"invoice_line_id": il_race, "quantity": "2"}]})
            cn_drafts.append(_id(j, "credit_note"))
        bar5 = threading.Barrier(2); res_cn = []
        def _issuecn(i):
            jar = dict(admin); bar5.wait()
            st, jj = req(jar, "POST", "/api/sales/credit-notes/%s/issue" % cn_drafts[i],
                         {"fiscal_document_type": "NC", "fiscal_sequence_id": seq_nc,
                          "idempotency_key": "race-cn-%d" % i})
            res_cn.append(st)
        ths = [threading.Thread(target=_issuecn, args=(i,)) for i in range(2)]
        for t in ths: t.start()
        for t in ths: t.join()
        s, j = req(admin, "GET", "/api/sales/invoices/" + inv_cn_race)
        check("concurrencia: dos notas por el mismo saldo -> solo una emite",
              sorted(res_cn) == [200, 409]
              and (j.get("invoice") or {}).get("credited_total") == 23600, (res_cn, j.get("invoice", {}).get("credited_total")))

        # ---------- devoluciones y recepcion fisica ----------
        s, j = req(admin, "POST", "/api/sales/invoices", {"contact_id": cli, "lines": [
            {"product_id": prod1, "variant_id": var1, "quantity": "2", "unit_price": 10000, "tax_rate": "0.18"}]})
        inv_ret = _id(j, "invoice")
        req(admin, "POST", "/api/sales/invoices/%s/issue" % inv_ret,
            {"fiscal_document_type": "B01", "fiscal_sequence_id": seq_b01})
        s, j = req(admin, "GET", "/api/sales/invoices/" + inv_ret)
        il_ret = (j.get("invoice") or {}).get("lines")[0]["id"]
        s, j = req(member, "POST", "/api/sales/returns", {
            "invoice_id": inv_ret, "branch_id": "br_default", "reason": "producto defectuoso",
            "lines": [{"invoice_line_id": il_ret, "quantity": "1", "condition": "defectuoso",
                       "disposition": "restock"}]})
        ret1 = _id(j, "return"); _r1 = j.get("return") or {}
        check("devolucion: borrador no mueve inventario y limita cantidad",
              s == 201 and ret1 and _r1.get("status") == "draft"
              and _r1.get("lines")[0]["disposition"] == "restock", (s, j))
        s, j = req(admin, "GET", "/api/sales/invoices/" + inv_ret)
        check("devolucion: cantidad devuelta reservada en linea de factura",
              s == 200 and (j.get("invoice") or {}).get("lines")[0]["returned_quantity"] == "1", (s, j))
        s, j = req(admin, "POST", "/api/sales/returns", {
            "invoice_id": inv_ret, "branch_id": "br_default", "reason": "excede",
            "lines": [{"invoice_line_id": il_ret, "quantity": "2", "condition": "x", "disposition": "restock"}]})
        check("devolucion: excede cantidad facturada disponible -> 409 return_exceeds_quantity",
              s == 409 and j.get("code") == "return_exceeds_quantity", (s, j))
        s, j = req(member, "POST", "/api/sales/returns/%s/approve" % ret1, {})
        check("devolucion: aprobar no mueve stock", s == 200 and (j.get("return") or {}).get("status") == "approved", (s, j))
        _c = sqlite3.connect(os.path.join(work, "tenants", co1 + ".db"))
        _bal_before_ret = _c.execute("SELECT quantity FROM stock_balances WHERE variant_id=? AND warehouse_id='wh_default' AND location_id=''", (var1,)).fetchone()[0]
        _c.close()
        s, j = req(member, "POST", "/api/sales/returns/%s/receive" % ret1,
                   {"warehouse_id": "wh_default", "idempotency_key": "ret-rec-1"})
        _rec = j.get("return") or {}
        s2, j2 = req(admin, "GET", "/api/inventory/balances?variant_id=%s&warehouse_id=wh_default" % var1)
        _bal_after_ret = (j2.get("balances") or [{}])[0].get("quantity")
        check("devolucion: recepcion fisica ingresa movimiento return por Inventario",
              s == 200 and _rec.get("status") == "received"
              and _rec["lines"][0]["movement_id"]
              and Decimal(_bal_after_ret) == Decimal(_bal_before_ret) + 1, (s, _rec, _bal_before_ret, _bal_after_ret))
        s, j = req(member, "POST", "/api/sales/returns/%s/receive" % ret1,
                   {"warehouse_id": "wh_default", "idempotency_key": "ret-rec-1"})
        s2, j2 = req(admin, "GET", "/api/inventory/balances?variant_id=%s&warehouse_id=wh_default" % var1)
        check("devolucion: reintento recepcion idempotente no duplica stock",
              s == 200 and (j2.get("balances") or [{}])[0].get("quantity") == _bal_after_ret, (s, j2))
        s, j = req(admin, "POST", "/api/sales/returns/%s/receive" % ret1,
                   {"warehouse_id": "wh_default", "idempotency_key": "otra"})
        check("devolucion: segunda recepcion -> 409 already_received", s == 409 and j.get("code") == "already_received", (s, j))
        # devolucion rechazada libera cantidad
        s, j = req(admin, "POST", "/api/sales/returns", {
            "invoice_id": inv_ret, "branch_id": "br_default", "reason": "otra",
            "lines": [{"invoice_line_id": il_ret, "quantity": "1", "condition": "bueno", "disposition": "discard"}]})
        ret_rej = _id(j, "return")
        s, j = req(admin, "POST", "/api/sales/returns/%s/reject" % ret_rej, {"reason": "no aplica"})
        check("devolucion: rechazo libera cantidad y no mueve stock",
              s == 200 and (j.get("return") or {}).get("status") == "rejected", (s, j))
        s, j = req(admin, "POST", "/api/sales/returns", {
            "invoice_id": inv_ret, "branch_id": "br_default", "reason": "tras rechazo",
            "lines": [{"invoice_line_id": il_ret, "quantity": "1", "condition": "bueno", "disposition": "discard"}]})
        ret_disc = _id(j, "return")
        req(admin, "POST", "/api/sales/returns/%s/approve" % ret_disc, {})
        _before_disc = sqlite3.connect(os.path.join(work, "tenants", co1 + ".db")).execute(
            "SELECT quantity FROM stock_balances WHERE variant_id=? AND warehouse_id='wh_default' AND location_id=''", (var1,)).fetchone()[0]
        s, j = req(admin, "POST", "/api/sales/returns/%s/receive" % ret_disc,
                   {"warehouse_id": "wh_default", "idempotency_key": "ret-disc-1"})
        _after_disc = sqlite3.connect(os.path.join(work, "tenants", co1 + ".db")).execute(
            "SELECT quantity FROM stock_balances WHERE variant_id=? AND warehouse_id='wh_default' AND location_id=''", (var1,)).fetchone()[0]
        check("devolucion: disposicion fuera de disponibilidad no ingresa stock",
              s == 200 and _after_disc == _before_disc
              and (j.get("return") or {}).get("lines")[0]["movement_id"] == "", (s, _before_disc, _after_disc))
        # branch access return
        s, j = req(member, "GET", "/api/sales/returns")
        check("devoluciones: member solo ve su sucursal",
              s == 200 and all(r["branch_id"] == "br_default" for r in j.get("returns") or []), (s, j))
        s, j = req(admin, "GET", "/api/sales/returns?branch_id=" + br2)
        check("devoluciones: admin filtra por sucursal", s == 200 and j.get("returns") == [], (s, j))
        s, j = req(member, "GET", "/api/sales/balances?contact_id=" + cli)
        check("saldos pendientes: consulta por cliente", s == 200 and "invoices" in j and "total_balance" in j, (s, j))
        s, j = req(member, "GET", "/api/sales/customers/%s/history" % cli)
        check("historial por cliente: incluye documentos y saldo",
              s == 200 and "quotes" in j and "orders" in j and "invoices" in j
              and "payments" in j and "returns" in j, (s, list(j.keys())))

        # ---------- aislamiento, permisos, auditoria ----------
        s, j = req(member_none, "GET", "/api/sales/orders")
        check("member sin sucursal: pedidos []", s == 200 and j.get("orders") == [], (s, j))
        s, j = req(member_none, "GET", "/api/sales/returns")
        check("member sin sucursal: devoluciones []", s == 200 and j.get("returns") == [], (s, j))
        s, j = req(out_admin, "GET", "/api/sales/quotes")
        check("aislamiento: otra empresa no ve cotizaciones", s == 200 and j.get("quotes") == [], (s, j))
        s, j = req(out_admin, "GET", "/api/sales/orders")
        check("aislamiento: otra empresa no ve pedidos", s == 200 and j.get("orders") == [], (s, j))
        s, j = req(out_admin, "GET", "/api/sales/invoices")
        check("aislamiento: otra empresa no ve facturas", s == 200 and j.get("invoices") == [], (s, j))
        s, j = req(out_admin, "GET", "/api/sales/payments")
        check("aislamiento: otra empresa no ve pagos", s == 200 and j.get("payments") == [], (s, j))
        s, j = req(out_admin, "GET", "/api/sales/quotes/" + q1)
        check("aislamiento: ID de cotizacion ajeno -> 404", s == 404, (s, j))
        s, j = req(out_admin, "GET", "/api/sales/orders/" + o_res)
        check("aislamiento: ID de pedido ajeno -> 404", s == 404, (s, j))
        s, j = req(out_admin, "GET", "/api/sales/invoices/" + inv1)
        check("aislamiento: ID de factura ajena -> 404", s == 404, (s, j))
        s, j = req(out_admin, "GET", "/api/sales/payments/" + pay1)
        check("aislamiento: ID de pago ajeno -> 404", s == 404, (s, j))
        s, j = req(out_admin, "POST", "/api/sales/invoices", {"contact_id": cli, "lines": [line1]})
        check("aislamiento: referencias de otro tenant no existen -> 400/404", s in (400, 404), (s, j))
        # auditoria
        _cent = sqlite3.connect(os.path.join(work, "erp.db"))
        acts = {r[0] for r in _cent.execute("SELECT DISTINCT action FROM audit_events WHERE action LIKE 'sales.%'")}
        _cent.close()
        for a in ("sales.quote_create", "sales.quote_update", "sales.quote_status", "sales.quote_convert",
                  "sales.order_create", "sales.order_update", "sales.order_confirm", "sales.order_cancel",
                  "sales.order_dispatch", "sales.invoice_create", "sales.invoice_issue", "sales.invoice_void",
                  "sales.credit_note_create", "sales.credit_note_issue", "sales.return_create",
                  "sales.return_approve", "sales.return_receive", "sales.payment_create",
                  "sales.payment_post", "sales.payment_void", "sales.payment_allocation_create",
                  "sales.sequence_create", "sales.permission_denied"):
            check("audit sales: " + a, a in acts, sorted(x for x in acts if "sales" in x)[:20])

        # ---------- migracion core v10 (runner real) ----------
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

        conn = sqlite3.connect(srv.tenant_path("co_fresh")); conn.row_factory = sqlite3.Row
        srv._init_tenant(conn, "co_fresh")
        _tabs = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        _req = {"sales_quotes", "sales_quote_lines", "sales_orders", "sales_order_lines",
                "sales_invoices", "sales_invoice_lines", "sales_credit_notes",
                "sales_credit_note_lines", "sales_returns", "sales_return_lines",
                "sales_payments", "sales_payment_allocations", "sales_order_reservations",
                "sales_dispatches", "sales_dispatch_lines", "fiscal_document_sequences",
                "payment_methods", "financial_transactions"}
        _req11 = {"finance_accounts", "sales_permission_grants"}
        check("migracion fresco: core 11 + tablas de ventas/finanzas integradas",
              tversions(conn).get("core") == 11 and (_req | _req11) <= _tabs
              and conn.execute("SELECT COUNT(*) FROM payment_methods").fetchone()[0] == 4
              and "journal_entries" not in _tabs and "sales_customers" not in _tabs
              and "sales_products" not in _tabs, (dict(tversions(conn)), sorted(_tabs)))
        conn.close()
        check("migracion fresco: foreign_key_check limpio", fk_ok(srv.tenant_path("co_fresh")))

        # reejecucion idempotente
        conn = sqlite3.connect(srv.tenant_path("co_fresh")); conn.row_factory = sqlite3.Row
        srv._init_tenant(conn, "co_fresh")
        check("migracion doble: core 11 estable y pagos semilla sin duplicar",
              tversions(conn).get("core") == 11
              and conn.execute("SELECT COUNT(*) FROM payment_methods").fetchone()[0] == 4
              and conn.execute("SELECT COUNT(*) FROM finance_accounts").fetchone()[0] == 2, dict(tversions(conn)))
        conn.close()

        # upgrade v9->v10 conservando datos de dominios previos
        shutil.copy(srv.tenant_path("co_fresh"), srv.tenant_path("co_up"))
        c = sqlite3.connect(srv.tenant_path("co_up")); c.row_factory = sqlite3.Row
        c.execute("PRAGMA foreign_keys=OFF")
        for t in ("sales_dispatch_lines", "sales_dispatches", "sales_order_reservations",
                  "sales_payment_allocations", "sales_payments", "sales_return_lines",
                  "sales_returns", "sales_credit_note_lines", "sales_credit_notes",
                  "sales_invoice_lines", "sales_invoices", "sales_order_lines", "sales_orders",
                  "sales_quote_lines", "sales_quotes", "fiscal_document_sequences",
                  "financial_transactions", "payment_methods"):
            c.execute("DROP TABLE IF EXISTS %s" % t)
        c.execute("DELETE FROM schema_versions WHERE scope='core' AND version>=10")
        ts = "2026-12-01T00:00:00"
        c.execute("INSERT INTO contacts (id,name,type,active,created_at,updated_at) "
                  "VALUES ('ct_v9','Cliente V9','company',1,?,?)", (ts, ts))
        c.execute("INSERT INTO products (id,name,description,code,type,category_id,unit_id,active,created_by,created_at,updated_at) "
                  "VALUES ('prd_v9','Producto V9','','V9-1','product',NULL,'uom_und',1,'t',?,?)", (ts, ts))
        c.execute("PRAGMA foreign_keys=ON")
        c.commit(); c.close()
        c = sqlite3.connect(srv.tenant_path("co_up")); c.row_factory = sqlite3.Row
        srv._init_tenant(c, "co_up")
        _tabs_up = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        check("migracion v9->v10: crea ventas conservando contactos/productos/inventario",
              tversions(c).get("core") == 11 and _req <= _tabs_up
              and c.execute("SELECT COUNT(*) FROM contacts WHERE id='ct_v9'").fetchone()[0] == 1
              and c.execute("SELECT COUNT(*) FROM products WHERE id='prd_v9'").fetchone()[0] == 1
              and "stock_balances" in _tabs_up, dict(tversions(c)))
        c.close()
        check("migracion v9->v10: foreign_key_check limpio", fk_ok(srv.tenant_path("co_up")))

        # idempotencia sobre BD ya migrada con datos
        shutil.copy(srv.tenant_path("co_fresh"), srv.tenant_path("co_idem"))
        c = sqlite3.connect(srv.tenant_path("co_idem")); c.row_factory = sqlite3.Row
        srv._init_tenant(c, "co_idem")
        c.execute("DELETE FROM schema_versions WHERE scope='core' AND version>=10")
        c.commit()
        srv._init_tenant(c, "co_idem")
        check("migracion v10 reejecutada: idempotente sin duplicar metodos de pago",
              tversions(c).get("core") == 11
              and c.execute("SELECT COUNT(*) FROM payment_methods").fetchone()[0] == 4
              and c.execute("SELECT COUNT(*) FROM finance_accounts").fetchone()[0] == 2)
        c.close()

        # rollback ante fallo en v10
        shutil.copy(srv.tenant_path("co_up"), srv.tenant_path("co_bad"))
        c = sqlite3.connect(srv.tenant_path("co_bad")); c.row_factory = sqlite3.Row
        c.execute("PRAGMA foreign_keys=OFF")
        for t in ("sales_dispatch_lines", "sales_dispatches", "sales_order_reservations",
                  "sales_payment_allocations", "sales_payments", "sales_return_lines",
                  "sales_returns", "sales_credit_note_lines", "sales_credit_notes",
                  "sales_invoice_lines", "sales_invoices", "sales_order_lines", "sales_orders",
                  "sales_quote_lines", "sales_quotes", "fiscal_document_sequences",
                  "financial_transactions", "payment_methods"):
            c.execute("DROP TABLE IF EXISTS %s" % t)
        c.execute("DELETE FROM schema_versions WHERE scope='core' AND version>=10")
        c.execute("CREATE VIEW sales_quotes AS SELECT 1 AS id")
        c.execute("PRAGMA foreign_keys=ON")
        c.commit()
        _raised = False
        try:
            srv._init_tenant(c, "co_bad")
        except Exception:
            _raised = True
        _tabs_bad = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        check("migracion con fallo v10: excepcion, core sigue en 9 y sin tablas a medias",
              _raised and tversions(c).get("core") == 9
              and "sales_orders" not in _tabs_bad and "payment_methods" not in _tabs_bad
              and c.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='view' AND name='sales_quotes'").fetchone()[0] == 1,
              (dict(tversions(c)), sorted(_tabs_bad)[:15]))
        c.execute("DROP VIEW sales_quotes"); c.commit(); c.close()
        c = sqlite3.connect(srv.tenant_path("co_bad")); c.row_factory = sqlite3.Row
        srv._init_tenant(c, "co_bad")
        check("migracion v10 tras retirar obstaculo: completa",
              tversions(c).get("core") == 11
              and c.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='sales_quotes'").fetchone()[0] == 1)
        c.close()
        check("migracion v10 rollback: foreign_key_check limpio al final", fk_ok(srv.tenant_path("co_bad")))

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
