#!/usr/bin/env python3
"""Etapa 4: catalogo central de productos y servicios (dominio + migracion v7).

Sobre una copia temporal del arbol:
- Migracion core v7 (via _init_tenant real): fresco con semillas, upgrade
  desde v5/v6 con datos existentes, reinicio idempotente, interrupcion reanudable,
  rollback ante fallo y foreign_key_check limpio.
- Productos y servicios: simple con variante predeterminada, multiples
  variantes con atributos estructurados/unicos, SKU/barcode unicos, codigo
  unico, filtros/paginacion/busqueda, edicion con updated_at optimista.
- Categorias jerarquicas con prevencion de ciclos y borrado protegido.
- Unidades de medida: dimensiones, factor exacto Decimal, inmutabilidad de
  factor/dimension, conversiones exactas con aritmetica racional (decimales
  finitos y fracciones para periodicos), incompatibles, cero y negativas.
- Listas de precios: predeterminada unica, activacion, borrado protegido.
- Precios por variante/lista en centavos enteros, vigencias semiabiertas,
  solapamientos, concurrencia real (BEGIN IMMEDIATE) y desactivacion.
- Imagen principal y galeria por producto: data URL base64 con validacion de
  firma/MIME/tamano y decodificacion real con Pillow (truncados/malformados,
  dimensiones/pixeles), archivos JPG/PNG/WebP, aislamiento por tenant en
  uploads/<cid>/products/, una sola principal (indice parcial), promocion al
  eliminar, limite de 10, contenido autenticado, borrado integro con rollback
  ante fallos fisicos/BD y recuperacion de archivos huerfanos.
- Autorizacion (member lectura / escritura 403), aislamiento entre tenants,
  auditoria durable y ausencia de inventario/stock.

Uso:  python3 tests/products.py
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

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PORT = 18181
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


def req_raw(jar, path):
    r = urllib.request.Request(BASE + path)
    if jar:
        r.add_header("Cookie", "; ".join("%s=%s" % (k, v) for k, v in jar.items()))
    try:
        with urllib.request.urlopen(r) as resp:
            return resp.status, resp.headers, resp.read()
    except urllib.error.HTTPError as e:
        return e.code, e.headers, e.read()


def _png_data_url(rgb=(15, 118, 110), w=2, h=2):
    """Genera un PNG valido minimo (sin dependencias) como data URL base64."""
    import base64
    import struct
    import zlib

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xffffffff)

    raw = b"".join(b"\x00" + bytes(rgb) * w for _ in range(h))
    png = (b"\x89PNG\r\n\x1a\n"
           + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))
    return "data:image/png;base64," + base64.b64encode(png).decode("ascii")


def _image_bytes(fmt="PNG", size=(8, 8), color=(15, 118, 110)):
    import io
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format=fmt)
    return buf.getvalue()


def _raw_image_data_url(raw, mime):
    import base64
    return "data:%s;base64,%s" % (mime, base64.b64encode(raw).decode("ascii"))


def _image_data_url(fmt="PNG", size=(8, 8), color=(15, 118, 110)):
    mime = {"PNG": "image/png", "JPEG": "image/jpeg", "WEBP": "image/webp"}[fmt]
    return _raw_image_data_url(_image_bytes(fmt, size, color), mime)


def _png_header_data_url(w, h):
    """PNG con firma/IHDR validos y dimensiones indicadas (para limites)."""
    import base64
    import struct
    import zlib

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xffffffff)

    png = (b"\x89PNG\r\n\x1a\n"
           + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(b"\x00")) + chunk(b"IEND", b""))
    return _raw_image_data_url(png, "image/png")


def _id(j, *keys):
    if isinstance(j, dict):
        for k in keys:
            if isinstance(j.get(k), dict) and j[k].get("id"):
                return j[k]["id"]
        if j.get("id"):
            return j["id"]
    return None


def load_server(work):
    spec = importlib.util.spec_from_file_location("prd_server", os.path.join(work, "server.py"))
    srv = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(srv)
    conn = srv.get_db()
    try:
        srv.discover_modules(conn)
    finally:
        conn.close()
    return srv


def main():
    tmp = tempfile.mkdtemp(prefix="erp-prd-")
    work = os.path.join(tmp, "erp")
    shutil.copytree(ROOT, work, ignore=shutil.ignore_patterns(
        ".git", "erp.db*", "uploads", "__pycache__", "*.pyc", "backups"))
    env = dict(os.environ, PORT=str(PORT))
    proc = subprocess.Popen([sys.executable, "server.py"], cwd=work, env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    anon, admin, member, out_admin = {}, {}, {}, {}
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

        s, j = req(admin, "POST", "/api/setup", {"name": "Admin", "username": "admin@prod.com",
                                                 "password": "admin12345", "company": "Productos SRL"})
        check("setup admin (super)", s == 200 or s == 201, (s, j))
        co1 = j["user"]["company_id"]
        s, j = req(admin, "POST", "/api/users", {"name": "Miembro", "username": "member@prod.com",
                                                 "password": "member123", "role": "member"})
        check("admin crea miembro", s == 201, (s, j))
        s, j = req(member, "POST", "/api/login", {"username": "member@prod.com", "password": "member123"})
        check("login miembro", s == 200, (s, j))
        s, j = req(admin, "POST", "/api/companies", {"name": "Otra Productos SRL"})
        co2 = (j.get("company") or {}).get("id")
        s, j = req(admin, "POST", "/api/users", {"name": "Admin Otra", "username": "admin2@prod.com",
                                                 "password": "admin2pass", "role": "admin", "company_id": co2})
        check("super crea admin de otra empresa", s == 201, (s, j))
        s, j = req(out_admin, "POST", "/api/login", {"username": "admin2@prod.com", "password": "admin2pass"})
        check("login admin otra empresa", s == 200, (s, j))

        # ============ unidades de medida ============
        s, j = req(anon, "GET", "/api/products/units")
        check("unidades: anonimo 401", s == 401, s)
        s, j = req(member, "GET", "/api/products/units")
        units = j.get("units") or []
        codes = {u["code"] for u in units}
        check("unidades: semillas base (UND,PZ,CJ,PQ,KG,G,L,ML,M)",
              s == 200 and {"UND", "PZ", "CJ", "PQ", "KG", "G", "L", "ML", "M"} <= codes, sorted(codes))
        kg = next(u for u in units if u["code"] == "KG")
        g = next(u for u in units if u["code"] == "G")
        check("unidades: factor exacto almacenado como texto (no float)",
              kg["factor_to_base"] == "1000" and g["factor_to_base"] == "1"
              and all(isinstance(u["factor_to_base"], str) for u in units), (kg, g))
        # conversiones exactas e incompatibles
        s, j = req(member, "POST", "/api/products/units/convert", {"from": "KG", "to": "G", "quantity": 1})
        check("conversion exacta KG -> G = 1000", s == 200 and j.get("result") == "1000", (s, j))
        s, j = req(member, "POST", "/api/products/units/convert", {"from": "G", "to": "KG", "quantity": "500"})
        check("conversion exacta G -> KG = 0.5", s == 200 and j.get("result") == "0.5", (s, j))
        s, j = req(member, "POST", "/api/products/units/convert", {"from": "L", "to": "ML", "quantity": "2.5"})
        check("conversion exacta L -> ML = 2500", s == 200 and j.get("result") == "2500", (s, j))
        s, j = req(member, "POST", "/api/products/units/convert", {"from": "CJ", "to": "UND", "quantity": 1})
        check("conversion incompatible (empaque vs cantidad) -> 400", s == 400, (s, j))
        s, j = req(member, "POST", "/api/products/units/convert", {"from": "KG", "to": "L", "quantity": 1})
        check("conversion incompatible (masa vs volumen) -> 400", s == 400, (s, j))
        s, j = req(member, "POST", "/api/products/units/convert", {"from": "KG", "to": "G", "quantity": -1})
        check("conversion cantidad negativa -> 400", s == 400, (s, j))
        s, j = req(member, "POST", "/api/products/units/convert", {"from": "XX", "to": "G", "quantity": 1})
        check("conversion unidad inexistente -> 404", s == 404, (s, j))
        s, j = req(member, "POST", "/api/products/units", {"code": "DOC", "name": "Docena", "dimension": "cantidad", "factor_to_base": "12"})
        check("unidad: member no crea (403)", s == 403, (s, j))
        s, j = req(admin, "POST", "/api/products/units", {"code": "DOC", "name": "Docena", "dimension": "cantidad", "factor_to_base": "12"})
        doc_u = _id(j, "unit")
        check("unidad: admin crea DOC factor 12", s == 201 and doc_u, (s, j))
        s, j = req(admin, "POST", "/api/products/units", {"code": "doc", "name": "Dup", "dimension": "cantidad", "factor_to_base": "1"})
        check("unidad: codigo duplicado (case-insensitive) 409", s == 409, (s, j))
        s, j = req(admin, "POST", "/api/products/units", {"code": "BAD", "name": "Bad", "dimension": "masa", "factor_to_base": 0})
        check("unidad: factor 0 -> 400", s == 400, (s, j))
        s, j = req(member, "POST", "/api/products/units/convert", {"from": "DOC", "to": "UND", "quantity": 2})
        check("conversion DOC -> UND = 24 exacta", s == 200 and j.get("result") == "24", (s, j))
        # --- conversion exacta: cero, negativas, escalas, periodicos ---
        s, j = req(member, "POST", "/api/products/units/convert", {"from": "KG", "to": "G", "quantity": 0})
        check("conversion cantidad cero = 0 exacta",
              s == 200 and j.get("result") == "0" and j.get("result_type") == "decimal"
              and j.get("rational") == "0/1" and j.get("exact") is True, (s, j))
        s, j = req(member, "POST", "/api/products/units/convert", {"from": "KG", "to": "G", "quantity": "-0.5"})
        check("conversion cantidad negativa -> 400", s == 400 and "negativo" in str(j.get("error", "")), (s, j))
        s, j = req(admin, "POST", "/api/products/units", {"code": "TER", "name": "Tercio", "dimension": "cantidad", "factor_to_base": "3"})
        ter_u = _id(j, "unit")
        check("unidad: crea TER factor 3 para conversion periodica", s == 201 and ter_u, (s, j))
        s, j = req(member, "POST", "/api/products/units/convert", {"from": "UND", "to": "TER", "quantity": 1})
        check("conversion periodica exacta UND -> TER = 1/3 racional",
              s == 200 and j.get("result") == "1/3" and j.get("result_type") == "rational"
              and j.get("rational") == "1/3" and j.get("exact") is True, (s, j))
        s, j = req(member, "POST", "/api/products/units/convert", {"from": "UND", "to": "TER", "quantity": "2"})
        check("conversion periodica exacta UND -> TER = 2/3 racional",
              s == 200 and j.get("result") == "2/3" and j.get("rational") == "2/3", (s, j))
        s, j = req(admin, "POST", "/api/products/units", {"code": "CM", "name": "Centimetro", "dimension": "longitud", "factor_to_base": "0.01"})
        cm_u = _id(j, "unit")
        s, j = req(admin, "POST", "/api/products/units", {"code": "MM", "name": "Milimetro", "dimension": "longitud", "factor_to_base": "0.001"})
        mm_u = _id(j, "unit")
        check("unidad: crea CM/MM con distinta escala decimal", bool(cm_u and mm_u), (s, j))
        s, j = req(member, "POST", "/api/products/units/convert", {"from": "MM", "to": "CM", "quantity": "2.5"})
        check("conversion decimal finita con escalas distintas = 0.25 exacta",
              s == 200 and j.get("result") == "0.25" and j.get("result_type") == "decimal"
              and j.get("rational") == "1/4" and j.get("exact") is True, (s, j))
        s, j = req(admin, "PATCH", "/api/products/units/%s" % doc_u, {"factor_to_base": "10"})
        check("unidad: factor inmutable -> 400", s == 400, (s, j))
        s, j = req(admin, "PATCH", "/api/products/units/%s" % doc_u, {"dimension": "masa"})
        check("unidad: dimension inmutable -> 400", s == 400, (s, j))
        s, j = req(admin, "PATCH", "/api/products/units/%s" % doc_u, {"name": "Docena (12)"})
        check("unidad: admin edita nombre", s == 200 and (j.get("unit") or {}).get("name") == "Docena (12)", (s, j))

        # ============ categorias ============
        s, j = req(admin, "POST", "/api/products/categories", {"name": "Herramientas", "description": "Manuales y electricas"})
        cat_root = _id(j, "category")
        check("categoria: crear raiz", s == 201 and cat_root, (s, j))
        s, j = req(admin, "POST", "/api/products/categories", {"name": "Manuales", "parent_id": cat_root})
        cat_child = _id(j, "category")
        check("categoria: crear hija", s == 201 and cat_child, (s, j))
        s, j = req(admin, "POST", "/api/products/categories", {"name": "Cinceles", "parent_id": cat_child})
        cat_grand = _id(j, "category")
        check("categoria: crear nieta", s == 201 and cat_grand, (s, j))
        s, j = req(admin, "POST", "/api/products/categories", {"name": "Manuales", "parent_id": cat_root})
        check("categoria: nombre duplicado en mismo nivel 409", s == 409, (s, j))
        s, j = req(admin, "PATCH", "/api/products/categories/%s" % cat_root, {"parent_id": cat_grand})
        check("categoria: ciclo (padre descendiente) -> 400", s == 400, (s, j))
        s, j = req(admin, "PATCH", "/api/products/categories/%s" % cat_root, {"parent_id": cat_root})
        check("categoria: no puede ser su propia padre -> 400", s == 400, (s, j))
        s, j = req(member, "POST", "/api/products/categories", {"name": "X"})
        check("categoria: member no crea (403)", s == 403, (s, j))
        s, j = req(admin, "POST", "/api/products/categories", {"name": "Huerfana", "parent_id": "pcat_nope"})
        check("categoria: padre inexistente 404", s == 404, (s, j))
        s, j = req(admin, "POST", "/api/products/categories", {"name": "Vacia"})
        cat_empty = _id(j, "category")
        s, j = req(admin, "PATCH", "/api/products/categories/%s" % cat_root, {"description": "Actualizada"})
        check("categoria: admin edita", s == 200 and (j.get("category") or {}).get("description") == "Actualizada", (s, j))
        s, j = req(admin, "POST", "/api/products/units", {"code": "TMP", "name": "Temporal", "dimension": "longitud", "factor_to_base": "2"})
        tmp_u = _id(j, "unit")
        s, j = req(admin, "DELETE", "/api/products/units/%s" % tmp_u)
        check("unidad: eliminar sin referencias 200", s == 200, (s, j))
        s, j = req(admin, "DELETE", "/api/products/categories/%s" % cat_root)
        check("categoria: eliminar con subcategorias 409", s == 409, (s, j))
        s, j = req(admin, "DELETE", "/api/products/categories/%s" % cat_empty)
        check("categoria: eliminar vacia sin referencias 200", s == 200, (s, j))

        # ============ listas de precios ============
        s, j = req(member, "GET", "/api/products/price-lists")
        pls = j.get("price_lists") or []
        check("listas: Minorista predeterminada sembrada",
              s == 200 and any(p["name"] == "Minorista" and p["is_default"] for p in pls), pls)
        pl_def = next(p["id"] for p in pls if p["is_default"])
        s, j = req(admin, "POST", "/api/products/price-lists", {"name": "Mayorista", "description": "Precios por volumen"})
        pl_may = _id(j, "price_list")
        check("lista: crear Mayorista", s == 201 and pl_may, (s, j))
        s, j = req(admin, "POST", "/api/products/price-lists", {"name": "Especial", "is_default": True})
        pl_esp = _id(j, "price_list")
        check("lista: crear predeterminada nueva", s == 201 and (j.get("price_list") or {}).get("is_default") is True, (s, j))
        s, j = req(admin, "GET", "/api/products/price-lists")
        _defs = [p for p in (j.get("price_lists") or []) if p["is_default"]]
        check("lista: solo una predeterminada (la nueva)", len(_defs) == 1 and _defs[0]["id"] == pl_esp, _defs)
        s, j = req(admin, "POST", "/api/products/price-lists", {"name": "mayorista"})
        check("lista: nombre duplicado (case-insensitive) 409", s == 409, (s, j))
        s, j = req(admin, "PATCH", "/api/products/price-lists/%s" % pl_esp, {"active": False})
        check("lista: predeterminada no se desactiva sin cambiar default -> 400", s == 400, (s, j))
        s, j = req(admin, "PATCH", "/api/products/price-lists/%s" % pl_esp, {"is_default": False})
        check("lista: no se quita la unica predeterminada -> 400", s == 400, (s, j))
        s, j = req(admin, "PATCH", "/api/products/price-lists/%s" % pl_def, {"is_default": True})
        check("lista: reasignar predeterminada a Minorista", s == 200 and (j.get("price_list") or {}).get("is_default") is True, (s, j))
        s, j = req(admin, "DELETE", "/api/products/price-lists/%s" % pl_def)
        check("lista: predeterminada no se elimina -> 409", s == 409, (s, j))

        # ============ productos ============
        s, j = req(member, "GET", "/api/products")
        check("productos: member lista (200)", s == 200 and j.get("products") == [], (s, j))
        s, j = req(member, "POST", "/api/products", {"name": "No permitido", "unit_id": "uom_und"})
        check("productos: member no crea (403)", s == 403, (s, j))
        s, j = req(admin, "POST", "/api/products", {"name": "Sin unidad"})
        check("producto: sin unit_id -> 400", s == 400, (s, j))
        s, j = req(admin, "POST", "/api/products", {"name": "Tipo malo", "type": "servicio", "unit_id": "uom_und"})
        check("producto: type invalido -> 400", s == 400, (s, j))
        s, j = req(admin, "POST", "/api/products", {"unit_id": "uom_und"})
        check("producto: nombre requerido -> 400", s == 400, (s, j))
        s, j = req(admin, "POST", "/api/products", {"name": "Cat mala", "unit_id": "uom_und", "category_id": "pcat_nope"})
        check("producto: categoria inexistente 404", s == 404, (s, j))

        s, j = req(admin, "POST", "/api/products", {"name": "Martillo", "description": "Martillo de acero",
                                                     "code": "MART-001", "type": "product",
                                                     "category_id": cat_child, "unit_id": "uom_und"})
        prod1 = (j.get("product") or {}).get("id")
        _p1 = j.get("product") or {}
        _vars = _p1.get("variants") or []
        check("producto fisico: crear simple con variante predeterminada interna",
              s == 201 and prod1 and _p1.get("type") == "product"
              and len(_vars) == 1 and _vars[0]["is_default"] is True and _vars[0]["attributes"] == {}
              and _vars[0]["name"] == "Predeterminada", (s, _p1))
        vdef = _vars[0]["id"] if _vars else None
        check("producto: no almacena saldos/cantidades de inventario",
              not any(k in _p1 for k in ("stock", "quantity", "balance", "saldo", "cantidad")), sorted(_p1.keys()))
        s, j = req(admin, "POST", "/api/products", {"name": "Dup Code", "unit_id": "uom_und", "code": "mart-001"})
        check("producto: codigo duplicado (case-insensitive) 409", s == 409, (s, j))
        s, j = req(admin, "POST", "/api/products", {"name": "Instalacion", "type": "service",
                                                     "code": "SRV-001", "unit_id": "uom_und"})
        prod_srv = (j.get("product") or {}).get("id")
        check("servicio: crear tipo service con variante predeterminada",
              s == 201 and prod_srv and (j.get("product") or {}).get("type") == "service"
              and len((j.get("product") or {}).get("variants") or []) == 1, (s, j))

        # variantes
        s, j = req(admin, "POST", "/api/products/%s/variants" % prod1,
                   {"name": "Martillo grande", "sku": "MART-G", "barcode": "7501234567890",
                    "attributes": {"talla": "Grande", "color": "Negro"}})
        var_g = _id(j, "variant")
        check("variante: crear con atributos estructurados", s == 201 and var_g
              and (j.get("variant") or {}).get("attributes") == {"color": "Negro", "talla": "Grande"}, (s, j))
        s, j = req(admin, "POST", "/api/products/%s/variants" % prod1, {"name": "Sin attrs"})
        check("variante: sin atributos -> 400", s == 400, (s, j))
        s, j = req(admin, "POST", "/api/products/%s/variants" % prod1,
                   {"name": "Dup attrs", "attributes": {"talla": "Grande", "color": "Negro"}})
        check("variante: atributos duplicados en el producto -> 409", s == 409, (s, j))
        s, j = req(admin, "POST", "/api/products/%s/variants" % prod1,
                   {"name": "Dup SKU", "sku": "mart-g", "attributes": {"talla": "Pequeno"}})
        check("variante: SKU duplicado (case-insensitive) -> 409", s == 409, (s, j))
        s, j = req(admin, "POST", "/api/products/%s/variants" % prod1,
                   {"name": "Dup barcode", "barcode": "7501234567890", "attributes": {"talla": "Mediano"}})
        check("variante: barcode duplicado -> 409", s == 409, (s, j))
        s, j = req(admin, "POST", "/api/products/%s/variants" % prod_srv,
                   {"name": "Otra", "sku": "MART-G-2", "attributes": {"color": "Rojo"}})
        var_srv = _id(j, "variant")
        check("variante: crear en servicio", s == 201 and var_srv, (s, j))
        s, j = req(admin, "PATCH", "/api/products/%s/variants/%s" % (prod_srv, var_g), {"name": "Cruzada"})
        check("variante: no se edita a traves de otro producto -> 404", s == 404, (s, j))
        s, j = req(admin, "PATCH", "/api/products/%s/variants/%s" % (prod1, var_g), {"product_id": prod_srv})
        check("variante: no se mueve a otro producto -> 400", s == 400, (s, j))
        s, j = req(admin, "PATCH", "/api/products/%s/variants/%s" % (prod1, var_g),
                   {"name": "Martillo grande azul", "sku": "MART-GA", "active": False})
        check("variante: editar y desactivar regular", s == 200 and (j.get("variant") or {}).get("active") is False, (s, j))
        s, j = req(admin, "PATCH", "/api/products/%s/variants/%s" % (prod1, var_g), {"active": True})
        check("variante: reactivar regular", s == 200 and (j.get("variant") or {}).get("active") is True, (s, j))
        s, j = req(admin, "PATCH", "/api/products/%s/variants/%s" % (prod1, vdef), {"active": False})
        check("variante: no se desactiva la predeterminada -> 400", s == 400, (s, j))
        s, j = req(admin, "DELETE", "/api/products/%s/variants/%s" % (prod1, var_g))
        check("variante: no se elimina fisicamente -> 409", s == 409, (s, j))

        # producto PATCH / concurrencia optimista
        s, j = req(admin, "GET", "/api/products/%s" % prod1)
        _cur = (j.get("product") or {}).get("updated_at")
        s, j = req(admin, "PATCH", "/api/products/%s" % prod1,
                   {"description": "Martillo actualizado", "base_updated_at": _cur})
        check("producto: editar con base_updated_at vigente", s == 200, (s, j))
        _new_upd = (j.get("product") or {}).get("updated_at")
        s, j = req(admin, "PATCH", "/api/products/%s" % prod1,
                   {"description": "Conflicto", "base_updated_at": _cur})
        check("producto: base_updated_at obsoleta -> 409 conflict",
              s == 409 and j.get("code") == "conflict", (s, j))
        s, j = req(admin, "PATCH", "/api/products/%s" % prod1, {"active": "false"})
        check("producto: active no booleano -> 400", s == 400, (s, j))
        s, j = req(admin, "PATCH", "/api/products/%s" % prod1, {"unit_id": doc_u})
        check("producto: cambiar unidad base a DOC", s == 200 and (j.get("product") or {}).get("unit", {}).get("code") == "DOC", (s, j))
        s, j = req(admin, "DELETE", "/api/products/%s" % prod1)
        check("producto: no se elimina fisicamente -> 409", s == 409, (s, j))
        s, j = req(admin, "DELETE", "/api/products/units/%s" % doc_u)
        check("unidad: en uso por producto no se elimina -> 409", s == 409, (s, j))

        # ============ imagen principal y galeria ============
        png_a = _png_data_url((15, 118, 110))
        png_b = _png_data_url((196, 120, 20))
        s, j = req(member, "GET", "/api/products/%s/images" % prod1)
        check("imagenes: producto sin imagenes lista vacia", s == 200 and j.get("images") == [] and j.get("primary_image") is None, (s, j))
        s, j = req(anon, "GET", "/api/products/%s/images" % prod1)
        check("imagenes: listado anonimo 401", s == 401, (s, j))
        s, j = req(member, "POST", "/api/products/%s/images" % prod1, {"data": png_a, "filename": "frente.png"})
        check("imagenes: member no sube (403)", s == 403, (s, j))
        s, j = req(admin, "POST", "/api/products/%s/images" % prod1, {"data": "data:text/plain;base64,aGVsbG8="})
        check("imagenes: formato no soportado -> 400", s == 400, (s, j))
        s, j = req(admin, "POST", "/api/products/%s/images" % prod1,
                   {"data": "data:image/jpeg;base64," + png_a.split(",", 1)[1], "filename": "mala.jpg"})
        check("imagenes: MIME declarado no coincide con firma -> 400", s == 400, (s, j))
        s, j = req(admin, "POST", "/api/products/%s/images" % prod1,
                   {"data": "data:image/png;base64,!!!", "filename": "mala.png"})
        check("imagenes: base64 invalido -> 400", s == 400, (s, j))
        # --- validacion real de contenido: firma correcta no basta ---
        _raw_png = _image_bytes("PNG")
        _raw_jpg = _image_bytes("JPEG")
        _raw_webp = _image_bytes("WEBP")
        for _fmt, _raw, _mime in (("PNG", _raw_png, "image/png"),
                                  ("JPEG", _raw_jpg, "image/jpeg"),
                                  ("WebP", _raw_webp, "image/webp")):
            st, jj = req(admin, "POST", "/api/products/%s/images" % prod1,
                         {"data": _raw_image_data_url(_raw[:-10], _mime), "filename": "trunc." + _fmt})
            check("imagenes: %s truncado con firma correcta -> 400" % _fmt, st == 400, (st, jj))
        s, j = req(admin, "POST", "/api/products/%s/images" % prod1,
                   {"data": _raw_image_data_url(b"\x89PNG\r\n\x1a\n" + b"basura", "image/png"),
                    "filename": "roto.png"})
        check("imagenes: firma PNG correcta pero contenido invalido -> 400", s == 400, (s, j))
        s, j = req(admin, "POST", "/api/products/%s/images" % prod1,
                   {"data": _png_header_data_url(12001, 1), "filename": "ancha.png"})
        check("imagenes: dimension por lado excesiva -> 400",
              s == 400 and "dimensiones" in str(j.get("error", "")).lower(), (s, j))
        s, j = req(admin, "POST", "/api/products/%s/images" % prod1,
                   {"data": _png_header_data_url(10000, 5000), "filename": "megapixeles.png"})
        check("imagenes: total de pixeles excesivo -> 400",
              s == 400 and "dimensiones" in str(j.get("error", "")).lower(), (s, j))
        # --- formatos reales aceptados: JPG, PNG y WebP (extension/MIME detectados) ---
        s, j = req(admin, "POST", "/api/products", {"name": "Formatos Imagen", "unit_id": "uom_und"})
        prod_fmt = _id(j, "product")
        check("imagenes: producto auxiliar para formatos", s == 201 and prod_fmt, (s, j))
        s, j = req(admin, "POST", "/api/products/%s/images" % prod_fmt,
                   {"data": _image_data_url("JPEG"), "filename": "foto.jpg"})
        img_jpg = _id(j, "image")
        _jpg_path = os.path.join(work, "uploads", co1, "products", img_jpg + ".jpg") if img_jpg else ""
        check("imagenes: JPEG real valido se acepta como image/jpeg",
              s == 201 and (j.get("image") or {}).get("mime") == "image/jpeg"
              and os.path.isfile(_jpg_path), (s, j))
        s, j = req(admin, "POST", "/api/products/%s/images" % prod_fmt,
                   {"data": _image_data_url("WEBP"), "filename": "foto.webp"})
        img_webp = _id(j, "image")
        _webp_path = os.path.join(work, "uploads", co1, "products", img_webp + ".webp") if img_webp else ""
        check("imagenes: WebP real valido se acepta como image/webp",
              s == 201 and (j.get("image") or {}).get("mime") == "image/webp"
              and os.path.isfile(_webp_path), (s, j))
        import base64 as _b64
        _over = "data:image/png;base64," + _b64.b64encode(
            b"\x89PNG\r\n\x1a\n" + b"\x00" * (4 * 1024 * 1024)).decode("ascii")
        s, j = req(admin, "POST", "/api/products/%s/images" % prod1, {"data": _over, "filename": "grande.png"})
        check("imagenes: archivo mayor a 4 MB -> 400", s == 400, (s, str(j)[:120]))
        s, j = req(admin, "POST", "/api/products/pimg_nope/images", {"data": png_a})
        check("imagenes: producto inexistente -> 404", s == 404, (s, j))
        s, j = req(admin, "POST", "/api/products/%s/images" % prod1, {"data": png_a, "filename": "frente.png"})
        img1 = _id(j, "image")
        _im1 = j.get("image") or {}
        check("imagenes: primera imagen es principal automaticamente",
              s == 201 and img1 and _im1.get("is_primary") is True and _im1.get("mime") == "image/png"
              and _im1.get("original_name") == "frente.png" and _im1.get("size_bytes", 0) > 0, (s, j))
        _f1 = os.path.join(work, "uploads", co1, "products", img1 + ".png")
        check("imagenes: archivo guardado bajo uploads/<tenant>/products",
              os.path.isfile(_f1) and open(_f1, "rb").read(8) == b"\x89PNG\r\n\x1a\n", _f1)
        s, j = req(member, "GET", "/api/products/%s" % prod1)
        _pd = j.get("product") or {}
        check("imagenes: detalle incluye galeria y primary_image",
              s == 200 and len(_pd.get("images") or []) == 1
              and (_pd.get("primary_image") or {}).get("id") == img1
              and _pd["images"][0]["is_primary"] is True, (s, _pd.get("images")))
        s, j = req(member, "GET", "/api/products?q=MART-001")
        _row = next((p for p in (j.get("products") or []) if p.get("id") == prod1), {})
        check("imagenes: listado incluye miniatura principal y conteo",
              (_row.get("primary_image") or {}).get("id") == img1 and _row.get("images_count") == 1, _row)
        s, h, raw = req_raw(admin, "/api/products/images/%s/content" % img1)
        check("imagenes: contenido autenticado con tipo/cache privada",
              s == 200 and h.get("Content-Type") == "image/png"
              and raw.startswith(b"\x89PNG\r\n\x1a\n")
              and "private" in (h.get("Cache-Control") or ""), (s, h.get("Content-Type"), h.get("Cache-Control")))
        s, h, raw = req_raw(member, "/api/products/images/%s/content" % img1)
        check("imagenes: member lee contenido de imagen", s == 200 and raw.startswith(b"\x89PNG"), (s, raw[:8]))
        s, _, _ = req_raw(anon, "/api/products/images/%s/content" % img1)
        check("imagenes: contenido sin sesion -> 401", s == 401, s)
        s, _, _ = req_raw(out_admin, "/api/products/images/%s/content" % img1)
        check("aislamiento: contenido de imagen de otro tenant -> 404", s == 404, s)
        s, j = req(admin, "POST", "/api/products/%s/images" % prod1, {"data": png_b, "filename": "../lado.png"})
        img2 = _id(j, "image")
        _im2 = j.get("image") or {}
        check("imagenes: segunda imagen no es principal y sanea nombre",
              s == 201 and img2 and _im2.get("is_primary") is False and _im2.get("original_name") == "lado.png", (s, j))
        s, j = req(admin, "GET", "/api/products/%s/images" % prod1)
        check("imagenes: galeria ordena principal primero",
              [x["id"] for x in (j.get("images") or [])] == [img1, img2], j)
        s, j = req(member, "PATCH", "/api/products/%s/images/%s" % (prod1, img2), {"is_primary": True})
        check("imagenes: member no cambia principal (403)", s == 403, (s, j))
        s, j = req(admin, "PATCH", "/api/products/%s/images/%s" % (prod1, img2), {"is_primary": False})
        check("imagenes: no se deja galeria sin principal -> 400", s == 400, (s, j))
        s, j = req(admin, "PATCH", "/api/products/%s/images/%s" % (prod1, img2), {"is_primary": True})
        _imgs = (j.get("product") or {}).get("images") or []
        check("imagenes: cambiar principal mantiene una sola principal",
              s == 200 and (j.get("image") or {}).get("is_primary") is True
              and [(x["id"], x["is_primary"]) for x in _imgs] == [(img2, True), (img1, False)], (s, _imgs))
        s, j = req(admin, "PATCH", "/api/products/%s/images/%s" % (prod_srv, img2), {"is_primary": True})
        check("imagenes: no se opera imagen via otro producto -> 404", s == 404, (s, j))
        s, j = req(member, "DELETE", "/api/products/%s/images/%s" % (prod1, img1))
        check("imagenes: member no elimina (403)", s == 403, (s, j))
        s, j = req(admin, "DELETE", "/api/products/%s/images/%s" % (prod1, img1))
        check("imagenes: eliminar no principal conserva principal y borra archivo",
              s == 200 and (j.get("product", {}).get("primary_image") or {}).get("id") == img2
              and len((j.get("product") or {}).get("images") or []) == 1 and not os.path.exists(_f1), (s, j))
        s, j = req(admin, "POST", "/api/products/%s/images" % prod1, {"data": png_a, "filename": "extra1.png"})
        img3 = _id(j, "image")
        s, j = req(admin, "POST", "/api/products/%s/images" % prod1, {"data": png_b, "filename": "extra2.png"})
        img4 = _id(j, "image")
        s, j = req(admin, "DELETE", "/api/products/%s/images/%s" % (prod1, img2))
        _pr = (j.get("product") or {}).get("primary_image") or {}
        check("imagenes: eliminar principal promueve la siguiente",
              s == 200 and _pr.get("id") == img3 and _pr.get("is_primary") is True, (s, _pr))
        # limite de 10 imagenes por producto (quedan 2: img3,img4)
        _limit_ok = True
        for i in range(8):
            st, jj = req(admin, "POST", "/api/products/%s/images" % prod1,
                         {"data": png_b, "filename": "g%d.png" % i})
            if st != 201:
                _limit_ok = False
                break
        s, j = req(admin, "POST", "/api/products/%s/images" % prod1, {"data": png_b, "filename": "g11.png"})
        check("imagenes: maximo 10 por producto -> 409", _limit_ok and s == 409, (s, j))

        # --- integridad archivo/BD, fallos fisicos y recuperacion de huerfanos ---
        s, j = req(admin, "POST", "/api/products", {"name": "Borrado Imagen Seguro", "unit_id": "uom_und"})
        prod_del = _id(j, "product")
        check("imagenes: producto auxiliar para borrado seguro", s == 201 and prod_del, (s, j))
        s, j = req(admin, "POST", "/api/products/%s/images" % prod_del, {"data": png_a, "filename": "segura.png"})
        img_del = _id(j, "image")
        del_path = os.path.join(work, "uploads", co1, "products", img_del + ".png") if img_del else ""
        check("imagenes: imagen auxiliar para pruebas de fallo", s == 201 and img_del and os.path.isfile(del_path), (s, j))
        srv_t = load_server(work)
        conn_t = sqlite3.connect(srv_t.tenant_path(co1), timeout=5)
        conn_t.row_factory = sqlite3.Row
        conn_t.execute("PRAGMA foreign_keys=ON")
        # fallo de acceso al archivo (lstat)
        _orig_lstat = srv_t.os.lstat

        def _deny_lstat(path, *a, **kw):
            if os.path.abspath(str(path)) == os.path.abspath(del_path):
                raise PermissionError("acceso denegado simulado")
            return _orig_lstat(path, *a, **kw)

        srv_t.os.lstat = _deny_lstat
        try:
            _res, _err = srv_t._cat_delete_image(conn_t, co1, prod_del, img_del)
        finally:
            srv_t.os.lstat = _orig_lstat
        check("imagenes: fallo de acceso fisico revierte y conserva registro/archivo",
              _res is None and _err and _err.get("status") == 500 and os.path.isfile(del_path)
              and conn_t.execute("SELECT COUNT(*) FROM product_images WHERE id=?", (img_del,)).fetchone()[0] == 1,
              (_res, _err))
        # fallo de eliminacion fisica (unlink)
        _orig_unlink = srv_t.os.unlink

        def _deny_unlink(path, *a, **kw):
            if os.path.abspath(str(path)) == os.path.abspath(del_path):
                raise PermissionError("unlink denegado simulado")
            return _orig_unlink(path, *a, **kw)

        srv_t.os.unlink = _deny_unlink
        try:
            _res, _err = srv_t._cat_delete_image(conn_t, co1, prod_del, img_del)
        finally:
            srv_t.os.unlink = _orig_unlink
        check("imagenes: fallo de unlink revierte y conserva registro/archivo",
              _res is None and _err and _err.get("status") == 500 and os.path.isfile(del_path)
              and conn_t.execute("SELECT COUNT(*) FROM product_images WHERE id=?", (img_del,)).fetchone()[0] == 1,
              (_res, _err))
        # fallo de BD despues de borrar archivo: restaura archivo desde copia
        _raw_before = open(del_path, "rb").read()
        conn_t.execute("CREATE TRIGGER pimg_fail_del BEFORE DELETE ON product_images "
                       "WHEN OLD.id='%s' BEGIN SELECT RAISE(ABORT, 'fallo simulado'); END" % img_del)
        conn_t.commit()
        _res, _err = srv_t._cat_delete_image(conn_t, co1, prod_del, img_del)
        conn_t.execute("DROP TRIGGER pimg_fail_del")
        conn_t.commit()
        check("imagenes: fallo de BD tras borrar archivo restaura archivo y registro",
              _res is None and _err and _err.get("status") == 500 and os.path.isfile(del_path)
              and open(del_path, "rb").read() == _raw_before
              and conn_t.execute("SELECT COUNT(*) FROM product_images WHERE id=?", (img_del,)).fetchone()[0] == 1,
              (_res, _err))
        # eliminacion normal por HTTP tras los fallos simulados
        s, j = req(admin, "DELETE", "/api/products/%s/images/%s" % (prod_del, img_del))
        check("imagenes: eliminacion HTTP posterior a fallos borra registro y archivo",
              s == 200 and not os.path.exists(del_path)
              and conn_t.execute("SELECT COUNT(*) FROM product_images WHERE id=?", (img_del,)).fetchone()[0] == 0,
              (s, j))
        # limpieza de huerfanos: solo archivos no referenciados del tenant
        _valid_path = os.path.join(work, "uploads", co1, "products", img3 + ".png")
        _valid_ok = os.path.isfile(_valid_path)
        _orphan_dir1 = os.path.join(work, "uploads", co1, "products")
        os.makedirs(_orphan_dir1, exist_ok=True)
        _orphan1 = os.path.join(_orphan_dir1, "pimg_deadbeefdeadbeef.png")
        _orphan_tmp = os.path.join(_orphan_dir1, "pimg_deadbeefdeadbeef.png.tmp")
        with open(_orphan1, "wb") as _fh:
            _fh.write(_raw_png)
        with open(_orphan_tmp, "wb") as _fh:
            _fh.write(b"tmp")
        _orphan_dir2 = os.path.join(work, "uploads", co2, "products")
        os.makedirs(_orphan_dir2, exist_ok=True)
        _orphan2 = os.path.join(_orphan_dir2, "pimg_cafebabecafebabe.png")
        with open(_orphan2, "wb") as _fh:
            _fh.write(_raw_png)
        _cleanup = srv_t._cat_cleanup_orphan_images(conn_t, co1)
        _removed = set(_cleanup.get("removed") or [])
        check("imagenes: limpieza de huerfanos borra solo no referenciados del tenant",
              _valid_ok and os.path.isfile(_valid_path)
              and not os.path.exists(_orphan1) and not os.path.exists(_orphan_tmp)
              and os.path.isfile(_orphan2)
              and os.path.basename(_orphan1) in _removed and os.path.basename(_orphan_tmp) in _removed
              and not _cleanup.get("failed"), (_cleanup, _valid_path))
        # la subida admin recupera automaticamente huerfanos del tenant
        _orphan3 = os.path.join(_orphan_dir1, "pimg_feedfacefeedface.png")
        with open(_orphan3, "wb") as _fh:
            _fh.write(_raw_png)
        s, j = req(admin, "POST", "/api/products/%s/images" % prod_del,
                   {"data": png_b, "filename": "auto.png"})
        check("imagenes: subida admin recupera huerfanos automaticamente",
              s == 201 and not os.path.exists(_orphan3), (s, j))
        try:
            os.unlink(_orphan2)
        except OSError:
            pass
        conn_t.close()

        # ============ precios ============
        s, j = req(admin, "POST", "/api/products/prices",
                   {"variant_id": var_g, "price_list_id": pl_may, "price_cents": 150000,
                    "valid_from": "2026-01-01", "valid_to": ""})
        price1 = _id(j, "price")
        check("precio: crear en centavos enteros con vigencia abierta", s == 201 and price1
              and (j.get("price") or {}).get("price_cents") == 150000, (s, j))
        s, j = req(admin, "POST", "/api/products/prices",
                   {"variant_id": var_g, "price_list_id": pl_may, "price_cents": -1})
        check("precio: negativo -> 400", s == 400, (s, j))
        s, j = req(admin, "POST", "/api/products/prices",
                   {"variant_id": var_g, "price_list_id": pl_may, "price_cents": 10.5})
        check("precio: float prohibido -> 400", s == 400, (s, j))
        s, j = req(admin, "POST", "/api/products/prices",
                   {"variant_id": var_g, "price_list_id": pl_may, "price_cents": "100"})
        check("precio: string prohibido -> 400", s == 400, (s, j))
        s, j = req(admin, "POST", "/api/products/prices",
                   {"variant_id": var_g, "price_list_id": pl_may, "price_cents": 200000,
                    "valid_from": "2026-06-01", "valid_to": "2027-01-01"})
        check("precio: vigencia solapada -> 409", s == 409, (s, j))
        s, j = req(admin, "POST", "/api/products/prices",
                   {"variant_id": var_srv, "price_list_id": pl_may, "price_cents": 50000,
                    "valid_from": "2026-01-01", "valid_to": "2026-06-01"})
        price_srv = _id(j, "price")
        s, j = req(admin, "POST", "/api/products/prices",
                   {"variant_id": var_srv, "price_list_id": pl_may, "price_cents": 60000,
                    "valid_from": "2026-06-01", "valid_to": "2027-01-01"})
        check("precio: vigencias adyacentes (semiabierto) permitidas", s == 201, (s, j))
        s, j = req(admin, "POST", "/api/products/prices",
                   {"variant_id": var_srv, "price_list_id": pl_may, "price_cents": 60000,
                    "valid_from": "2026-06-01", "valid_to": "2026-06-01"})
        check("precio: valid_to <= valid_from -> 400", s == 400, (s, j))
        s, j = req(admin, "POST", "/api/products/prices",
                   {"variant_id": "pvr_nope", "price_list_id": pl_may, "price_cents": 100})
        check("precio: variante inexistente 404", s == 404, (s, j))
        s, j = req(admin, "POST", "/api/products/prices",
                   {"variant_id": var_g, "price_list_id": "pl_nope", "price_cents": 100})
        check("precio: lista inexistente 404", s == 404, (s, j))
        s, j = req(member, "POST", "/api/products/prices",
                   {"variant_id": var_g, "price_list_id": pl_may, "price_cents": 100})
        check("precio: member no crea (403)", s == 403, (s, j))
        # precio en variante inactiva / lista inactiva
        s, j = req(admin, "PATCH", "/api/products/price-lists/%s" % pl_esp, {"active": False})
        check("lista: desactivar no predeterminada permitido", s == 200, (s, j))
        s, j = req(admin, "POST", "/api/products/prices",
                   {"variant_id": var_srv, "price_list_id": pl_esp, "price_cents": 100})
        check("precio: lista inactiva -> 400", s == 400, (s, j))
        req(admin, "PATCH", "/api/products/price-lists/%s" % pl_esp, {"active": True})
        # PATCH precio + conflicto optimista + solapamiento
        s, j = req(admin, "PATCH", "/api/products/prices/%s" % price1, {"price_cents": 155000})
        check("precio: actualizar precio", s == 200 and (j.get("price") or {}).get("price_cents") == 155000, (s, j))
        _pupd = (j.get("price") or {}).get("updated_at")
        s, j = req(admin, "PATCH", "/api/products/prices/%s" % price1, {"price_cents": 160000, "base_updated_at": "2020-01-01T00:00:00"})
        check("precio: base_updated_at obsoleta -> 409", s == 409 and j.get("code") == "conflict", (s, j))
        s, j = req(admin, "PATCH", "/api/products/prices/%s" % price1, {"valid_to": "2026-04-01"})
        check("precio: acotar vigencia sin solape", s == 200 and (j.get("price") or {}).get("valid_to") == "2026-04-01", (s, j))
        s, j = req(admin, "POST", "/api/products/prices",
                   {"variant_id": var_g, "price_list_id": pl_may, "price_cents": 170000,
                    "valid_from": "2026-04-01", "valid_to": ""})
        price2 = _id(j, "price")
        check("precio: segunda vigencia adyacente (2026-04-01..)", s == 201 and price2, (s, j))
        s, j = req(admin, "PATCH", "/api/products/prices/%s" % price1, {"valid_to": "2026-05-01"})
        check("precio: actualizar a vigencia que se solapa con la adyacente -> 409", s == 409, (s, j))
        s, j = req(admin, "PATCH", "/api/products/prices/%s" % price1, {"active": False})
        check("precio: desactivar conserva historial", s == 200 and (j.get("price") or {}).get("active") is False, (s, j))
        s, j = req(admin, "PATCH", "/api/products/prices/%s" % price1, {"active": True})
        check("precio: reactivar", s == 200 and (j.get("price") or {}).get("active") is True, (s, j))
        s, j = req(admin, "DELETE", "/api/products/prices/%s" % price1)
        check("precio: no se elimina fisicamente -> 409", s == 409, (s, j))
        s, j = req(member, "GET", "/api/products/prices?variant_id=%s" % var_g)
        check("precio: member consulta precios de variante", s == 200 and len(j.get("prices") or []) >= 1, (s, j))

        # concurrencia real en solapamiento de precios
        barrier = threading.Barrier(6)
        res = []

        def _racer(i):
            jar = dict(admin)
            barrier.wait()
            st, jj = req(jar, "POST", "/api/products/prices",
                         {"variant_id": var_g, "price_list_id": pl_may, "price_cents": 100000 + i,
                          "valid_from": "2025-01-01", "valid_to": "2025-12-31"})
            res.append((st, jj))

        ths = [threading.Thread(target=_racer, args=(i,)) for i in range(6)]
        for t in ths:
            t.start()
        for t in ths:
            t.join()
        ok_n = sum(1 for st, _ in res if st == 201)
        conflict_n = sum(1 for st, _ in res if st == 409)
        check("precio: concurrencia de vigencias solapadas -> solo una gana, resto 409",
              ok_n == 1 and conflict_n == len(res) - 1, res)

        # lista con precios no se elimina
        s, j = req(admin, "DELETE", "/api/products/price-lists/%s" % pl_may)
        check("lista: con precios no se elimina -> 409", s == 409, (s, j))

        # ============ listado, busqueda, filtros y paginacion ============
        for i in range(1, 13):
            s, j = req(admin, "POST", "/api/products", {
                "name": "Producto Paginado %02d" % i, "code": "PAG-%02d" % i,
                "type": "product" if i % 2 else "service",
                "category_id": cat_root if i % 2 else None, "unit_id": "uom_und"})
            assert s == 201, (i, s, j)
        s, j = req(member, "GET", "/api/products?limit=5&offset=0")
        pg1 = [p["id"] for p in (j.get("products") or [])]
        tot = (j.get("pagination") or {}).get("total")
        s, j = req(member, "GET", "/api/products?limit=5&offset=5")
        pg2 = [p["id"] for p in (j.get("products") or [])]
        check("paginacion real de productos (limit/offset/total/has_more)",
              tot >= 14 and len(pg1) == 5 and len(pg2) == 5 and not set(pg1) & set(pg2)
              and (j.get("pagination") or {}).get("has_more") is True, (tot, pg1[:2], pg2[:2]))
        for bad in ("limit=0", "limit=201", "offset=-1", "limit=abc"):
            s, j = req(member, "GET", "/api/products?" + bad)
            check("paginacion invalida %s -> 400" % bad, s == 400, (s, j))
        s, j = req(member, "GET", "/api/products?q=MART-001")
        check("busqueda por codigo interno", s == 200 and any(p["id"] == prod1 for p in (j.get("products") or [])), (s, j))
        s, j = req(member, "GET", "/api/products?q=MART-GA")
        check("busqueda por SKU de variante", s == 200 and any(p["id"] == prod1 for p in (j.get("products") or [])), (s, j))
        s, j = req(member, "GET", "/api/products?q=Instalacion")
        check("busqueda por nombre", s == 200 and any(p["id"] == prod_srv for p in (j.get("products") or [])), (s, j))
        s, j = req(member, "GET", "/api/products?type=service")
        check("filtro type=service solo servicios",
              s == 200 and (j.get("products") or []) and all(p["type"] == "service" for p in (j.get("products") or [])), (s, j))
        s, j = req(member, "GET", "/api/products?category_id=%s" % cat_root)
        _cids = {p["id"] for p in (j.get("products") or [])}
        check("filtro por categoria incluye descendientes (Martillo en Manuales)",
              s == 200 and prod1 in _cids, (s, sorted(_cids)[:5]))
        s, j = req(member, "GET", "/api/products?active=true")
        check("filtro active=true", s == 200 and all(p["active"] for p in (j.get("products") or [])), (s, j))
        # desactivar producto y filtrar
        s, j = req(admin, "PATCH", "/api/products/%s" % prod_srv, {"active": False})
        check("producto: desactivar servicio", s == 200 and (j.get("product") or {}).get("active") is False, (s, j))
        s, j = req(member, "GET", "/api/products?active=false")
        check("filtro active=false encuentra desactivado",
              s == 200 and any(p["id"] == prod_srv for p in (j.get("products") or [])), (s, j))
        s, j = req(admin, "POST", "/api/products/%s/variants" % prod_srv, {"name": "X", "attributes": {"a": "b"}})
        check("variante: no se agrega a producto inactivo -> 400", s == 400, (s, j))
        s, j = req(admin, "PATCH", "/api/products/%s" % prod_srv, {"active": True})
        check("producto: reactivar servicio", s == 200 and (j.get("product") or {}).get("active") is True, (s, j))

        # ============ aislamiento entre tenants ============
        s, j = req(out_admin, "GET", "/api/products")
        check("aislamiento: otra empresa no ve productos ajenos", s == 200 and j.get("products") == [], (s, j))
        s, j = req(out_admin, "GET", "/api/products/%s" % prod1)
        check("aislamiento: ID de producto de otro tenant -> 404", s == 404, (s, j))
        s, j = req(out_admin, "GET", "/api/products/units")
        check("aislamiento: cada tenant tiene sus propias unidades semilla", s == 200 and len(j.get("units") or []) == 9, (s, len(j.get("units") or [])))
        s, j = req(out_admin, "PATCH", "/api/products/%s" % prod1, {"name": "Hack"})
        check("aislamiento: PATCH a producto de otro tenant -> 404", s == 404, (s, j))
        s, j = req(out_admin, "POST", "/api/products/%s/images" % prod1, {"data": png_a})
        check("aislamiento: admin ajeno no sube imagen a producto -> 404", s == 404, (s, j))

        # ============ auditoria ============
        _c = sqlite3.connect(os.path.join(work, "erp.db"))
        acts = {r[0] for r in _c.execute("SELECT DISTINCT action FROM audit_events WHERE action LIKE 'products.%'")}
        _c.close()
        for a in ("products.product_create", "products.product_update", "products.product_deactivate",
                  "products.product_activate", "products.variant_create", "products.variant_update",
                  "products.category_create", "products.category_update", "products.category_delete",
                  "products.unit_create", "products.unit_update", "products.unit_delete",
                  "products.pricelist_create", "products.pricelist_update", "products.pricelist_deactivate",
                  "products.price_set", "products.price_update", "products.image_upload",
                  "products.image_primary", "products.image_delete", "products.admin_denied"):
            check("audit registrado: " + a, a in acts, sorted(x for x in acts if "products" in x)[:20])

        # ============ migracion core v9 (runner real) ============
        srv = load_server(work)
        os.makedirs(srv.TENANTS_DIR, exist_ok=True)

        def tversions(conn):
            return {r[0]: r[1] for r in conn.execute("SELECT scope, MAX(version) FROM schema_versions GROUP BY scope")}

        def fk_ok(path):
            c = sqlite3.connect(path)
            try:
                return c.execute("PRAGMA foreign_key_check").fetchall() == []
            finally:
                c.close()

        conn = sqlite3.connect(srv.tenant_path("co_fresh")); conn.row_factory = sqlite3.Row
        srv._init_tenant(conn, "co_fresh")
        _tabs = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        check("migracion fresco: core 11 + 7 tablas de catalogo + inventario separado + semillas",
              tversions(conn).get("core") == 11
              and {"products", "product_variants", "product_categories", "units_of_measure",
                   "price_lists", "product_prices", "product_images"} <= _tabs
              and {"stock_movements", "stock_balances", "stock_reservations", "stock_transfers",
                   "stock_counts", "stock_count_lines"} <= _tabs
              and conn.execute("SELECT COUNT(*) FROM units_of_measure").fetchone()[0] == 9
              and conn.execute("SELECT COUNT(*) FROM price_lists WHERE is_default=1").fetchone()[0] == 1
              and conn.execute("SELECT COUNT(*) FROM stock_balances").fetchone()[0] == 0)
        conn.close()
        check("migracion fresco: foreign_key_check limpio", fk_ok(srv.tenant_path("co_fresh")))

        # upgrade desde v5 con datos existentes
        shutil.copy(srv.tenant_path("co_fresh"), srv.tenant_path("co_up"))
        c = sqlite3.connect(srv.tenant_path("co_up")); c.row_factory = sqlite3.Row
        ts = "2026-12-01T00:00:00"
        c.execute("INSERT INTO contacts (id,name,active,created_at,updated_at) VALUES ('ct_keep','Contacto v5',1,?,?)", (ts, ts))
        c.execute("INSERT INTO branches (id,name,code,active,is_default,created_at,updated_at) VALUES ('br_keep','Sucursal v5','S5',1,0,?,?)", (ts, ts))
        for t in ("product_images", "product_prices", "product_variants", "products", "price_lists",
                  "units_of_measure", "product_categories"):
            c.execute("DROP TABLE IF EXISTS %s" % t)
        c.execute("DELETE FROM schema_versions WHERE scope='core' AND version>=6")
        c.commit(); c.close()
        c = sqlite3.connect(srv.tenant_path("co_up")); c.row_factory = sqlite3.Row
        srv._init_tenant(c, "co_up")
        check("migracion existente v5->v8: crea catalogo, imagenes e inventario sin tocar datos",
              tversions(c).get("core") == 11
              and c.execute("SELECT COUNT(*) FROM contacts WHERE id='ct_keep'").fetchone()[0] == 1
              and c.execute("SELECT COUNT(*) FROM branches WHERE id='br_keep'").fetchone()[0] == 1
              and c.execute("SELECT COUNT(*) FROM units_of_measure").fetchone()[0] == 9
              and c.execute("SELECT COUNT(*) FROM price_lists WHERE id='pl_default'").fetchone()[0] == 1
              and c.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='product_images'").fetchone()[0] == 1)
        c.close()
        check("migracion existente: foreign_key_check limpio", fk_ok(srv.tenant_path("co_up")))

        # reejecucion idempotente
        c = sqlite3.connect(srv.tenant_path("co_up")); c.row_factory = sqlite3.Row
        srv._init_tenant(c, "co_up")
        check("migracion doble: semillas sin duplicar y v8 estable",
              tversions(c).get("core") == 11
              and c.execute("SELECT COUNT(*) FROM units_of_measure").fetchone()[0] == 9
              and c.execute("SELECT COUNT(*) FROM price_lists").fetchone()[0] == 1)
        c.close()

        # upgrade v6 -> v7 conservando productos existentes
        shutil.copy(srv.tenant_path("co_fresh"), srv.tenant_path("co_v6"))
        c = sqlite3.connect(srv.tenant_path("co_v6")); c.row_factory = sqlite3.Row
        c.execute("INSERT INTO products (id,name,description,code,type,category_id,unit_id,active,created_by,created_at,updated_at) "
                  "VALUES ('prd_v6','Producto v6','','V6-1','product',NULL,'uom_und',1,'test',?,?)", (ts, ts))
        c.execute("DROP TABLE product_images")
        c.execute("DELETE FROM schema_versions WHERE scope='core' AND version>=7")
        c.commit(); c.close()
        c = sqlite3.connect(srv.tenant_path("co_v6")); c.row_factory = sqlite3.Row
        srv._init_tenant(c, "co_v6")
        _tabv6 = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        check("migracion v6->v8: agrega product_images e inventario conservando productos",
              tversions(c).get("core") == 11 and "product_images" in _tabv6
              and c.execute("SELECT COUNT(*) FROM products WHERE id='prd_v6'").fetchone()[0] == 1, (dict(tversions(c)), sorted(_tabv6)))
        c.close()
        check("migracion v6->v8: foreign_key_check limpio", fk_ok(srv.tenant_path("co_v6")))

        # interrupcion (solo parte de las tablas) y reanudacion
        shutil.copy(srv.tenant_path("co_fresh"), srv.tenant_path("co_mid"))
        c = sqlite3.connect(srv.tenant_path("co_mid")); c.row_factory = sqlite3.Row
        c.execute("DROP TABLE IF EXISTS product_images")
        c.execute("DROP TABLE IF EXISTS product_prices")
        c.execute("DROP TABLE IF EXISTS product_variants")
        c.execute("DROP TABLE IF EXISTS products")
        c.execute("DELETE FROM schema_versions WHERE scope='core' AND version>=6")
        c.commit(); c.close()
        c = sqlite3.connect(srv.tenant_path("co_mid")); c.row_factory = sqlite3.Row
        srv._init_tenant(c, "co_mid")
        check("migracion interrumpida: completa sin duplicar",
              tversions(c).get("core") == 11
              and c.execute("SELECT COUNT(*) FROM units_of_measure").fetchone()[0] == 9
              and c.execute("SELECT COUNT(*) FROM products").fetchone()[0] == 0
              and c.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='product_images'").fetchone()[0] == 1)
        c.close()

        # rollback ante fallo en v6 (vista 'products' rompe el paso)
        shutil.copy(srv.tenant_path("co_fresh"), srv.tenant_path("co_bad"))
        c = sqlite3.connect(srv.tenant_path("co_bad")); c.row_factory = sqlite3.Row
        for t in ("product_images", "product_prices", "product_variants", "products", "price_lists",
                  "units_of_measure", "product_categories"):
            c.execute("DROP TABLE IF EXISTS %s" % t)
        c.execute("CREATE VIEW products AS SELECT 1 AS id")
        c.execute("DELETE FROM schema_versions WHERE scope='core' AND version>=6")
        c.commit()
        _raised = False
        try:
            srv._init_tenant(c, "co_bad")
        except Exception:
            _raised = True
        _tabs2 = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        check("migracion con fallo v6: excepcion, core sigue en 5 y sin tablas a medias",
              _raised and tversions(c).get("core") == 5 and "product_categories" not in _tabs2
              and "units_of_measure" not in _tabs2, (dict(tversions(c)), sorted(_tabs2)[:10]))
        c.execute("DROP VIEW products"); c.commit(); c.close()
        c = sqlite3.connect(srv.tenant_path("co_bad")); c.row_factory = sqlite3.Row
        srv._init_tenant(c, "co_bad")
        check("migracion tras retirar obstaculo: completa a v8",
              tversions(c).get("core") == 11 and c.execute("SELECT COUNT(*) FROM units_of_measure").fetchone()[0] == 9
              and c.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='product_images'").fetchone()[0] == 1)
        c.close()
        check("migracion rollback: foreign_key_check limpio al final", fk_ok(srv.tenant_path("co_bad")))

        # rollback ante fallo en v7 (vista 'product_images' rompe el paso)
        shutil.copy(srv.tenant_path("co_fresh"), srv.tenant_path("co_bad7"))
        c = sqlite3.connect(srv.tenant_path("co_bad7")); c.row_factory = sqlite3.Row
        c.execute("DROP TABLE product_images")
        c.execute("CREATE VIEW product_images AS SELECT 1 AS id")
        c.execute("DELETE FROM schema_versions WHERE scope='core' AND version>=7")
        c.commit()
        _raised7 = False
        try:
            srv._init_tenant(c, "co_bad7")
        except Exception:
            _raised7 = True
        _tabs7 = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        check("migracion con fallo v7: excepcion, core sigue en 6 y sin imagenes",
              _raised7 and tversions(c).get("core") == 6 and "product_images" not in _tabs7
              and c.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='view' AND name='product_images'").fetchone()[0] == 1,
              (dict(tversions(c)), sorted(_tabs7)[:10]))
        c.execute("DROP VIEW product_images"); c.commit(); c.close()
        c = sqlite3.connect(srv.tenant_path("co_bad7")); c.row_factory = sqlite3.Row
        srv._init_tenant(c, "co_bad7")
        check("migracion v7 tras retirar obstaculo: completa a v8",
              tversions(c).get("core") == 11
              and c.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='product_images'").fetchone()[0] == 1)
        c.close()
        check("migracion v7 rollback: foreign_key_check limpio al final", fk_ok(srv.tenant_path("co_bad7")))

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
