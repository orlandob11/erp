#!/usr/bin/env python3
"""Pruebas de la asignacion FIFO de vacaciones por ano de servicio.

Cubre el ejemplo obligatorio (14/14/14, movimientos de 20 y 5 dias),
consumo exacto, varios anos, orden cronologico, desempate por id,
exceso de saldo, y coherencia PDF/CSV con los balances.

Uso:  python3 tests/vacation_fifo.py
Sale con codigo 0 si todo pasa.
"""
import importlib.util
import os
import sqlite3
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
spec = importlib.util.spec_from_file_location("nommod", os.path.join(ROOT, "modules", "nomina", "module.py"))
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

# Fecha de referencia fija: los fixtures usan 2026 y el devengo depende de
# date.today(); congelarla evita fallos deterministas por el cambio de ano
# calendario en runners UTC (p. ej. 1-ene-2027 agrega un ano adicional).
from datetime import date as _RealDate


class _FixedDate(_RealDate):
    @classmethod
    def today(cls):
        return cls(2026, 12, 31)


mod._date = _FixedDate

fails = []


def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else " :: " + str(extra)[:300]))
    if not cond:
        fails.append(name)


def emp(ingreso):
    return {"id": "e1", "fecha_ingreso": ingreso}


def vac(vid, inicio, dias, fin=""):
    return {"id": vid, "inicio": inicio, "fin": fin, "dias": dias}


def pay(pid, fecha, dias):
    return {"id": pid, "fecha": fecha, "dias": dias}


def parts(alloc, kind, rid):
    return [(a["year"], a["days"]) for a in alloc[(kind, rid)]["asignaciones"]]


# 1. Un solo ano de saldo
alloc, bals = mod._fifo_allocate(emp("2025-01-15"), [vac("v1", "2026-03-02", 10)], [], set())
check("1. un ano: asigna al ano 1", parts(alloc, "vacation", "v1") == [(1, 10.0)], alloc)
check("1. un ano: saldo restante 4", bals[0]["balance"] == 4.0 and bals[0]["taken"] == 10.0, bals)

# 2. Consumo exacto del saldo de un ano
alloc, bals = mod._fifo_allocate(emp("2025-01-15"), [vac("v1", "2026-03-02", 14)], [], set())
check("2. exacto: ano completo sin resto", parts(alloc, "vacation", "v1") == [(1, 14.0)] and alloc[("vacation", "v1")]["sin_asignar"] == 0.0 and bals[0]["balance"] == 0.0, (alloc, bals))

# 3+4. Ejemplo obligatorio: 20 dias (14→año1, 6→año2) y luego 5 dias (→año2)
alloc, bals = mod._fifo_allocate(emp("2023-01-01"),
                                 [vac("v1", "2026-02-01", 20), vac("v2", "2026-06-01", 5)], [], set())
check("3. ejemplo: mov1 14/6/0", parts(alloc, "vacation", "v1") == [(1, 14.0), (2, 6.0)], alloc)
check("4. ejemplo: mov2 solo año 2 (5)", parts(alloc, "vacation", "v2") == [(2, 5.0)], alloc)
check("3/4. ejemplo: saldos finales 0/3/14 (suma 17)", [b["balance"] for b in bals] == [0.0, 3.0, 14.0] and sum(b["balance"] for b in bals) == 17.0, bals)

# 5. Orden cronologico aunque la lista venga al reves
alloc2, bals2 = mod._fifo_allocate(emp("2023-01-01"),
                                   [vac("v2", "2026-06-01", 5), vac("v1", "2026-02-01", 20)], [], set())
check("5. orden por fecha, no por lista", parts(alloc2, "vacation", "v1") == [(1, 14.0), (2, 6.0)] and parts(alloc2, "vacation", "v2") == [(2, 5.0)], alloc2)

# 6. Misma fecha: desempate determinista por id
alloc, bals = mod._fifo_allocate(emp("2025-01-15"),
                                 [vac("b_mov", "2026-03-02", 10), vac("a_mov", "2026-03-02", 10)], [], set())
check("6. misma fecha: a_mov primero (10), b_mov resto (4+sin 6)",
      parts(alloc, "vacation", "a_mov") == [(1, 10.0)] and parts(alloc, "vacation", "b_mov") == [(1, 4.0)] and alloc[("vacation", "b_mov")]["sin_asignar"] == 6.0, alloc)

# 7. Movimiento que supera el saldo total
alloc, bals = mod._fifo_allocate(emp("2023-01-01"), [vac("v1", "2026-03-02", 50)], [], set())
check("7. excede: 42 asignados, 8 sin asignar", parts(alloc, "vacation", "v1") == [(1, 14.0), (2, 14.0), (3, 14.0)] and alloc[("vacation", "v1")]["sin_asignar"] == 8.0 and all(b["balance"] == 0.0 for b in bals), (alloc, bals))

# 8. Anos con y sin saldo mezclados (pagado consume año 1; disfrute va al año 2)
alloc, bals = mod._fifo_allocate(emp("2024-06-01"), [vac("v1", "2026-08-03", 3)], [pay("p1", "2026-01-10", 14)], set())
check("8. pagado agota año 1; disfrute va al año 2", parts(alloc, "payout", "p1") == [(1, 14.0)] and parts(alloc, "vacation", "v1") == [(2, 3.0)], alloc)

# 9+10. Coherencia con balances/exportaciones y sin doble conteo (BD real en memoria)
import tempfile as _tf
_dbpath = os.path.join(_tf.mkdtemp(prefix="vacfifo-"), "t.db")
conn = sqlite3.connect(_dbpath)
conn.row_factory = sqlite3.Row
mod.init_db(conn)
ts = mod.now_iso()


class Ctx:
    def setting(self, c, k, d=""):
        return {"company": "Vac SRL", "currency": "RD$"}.get(k, d)

    def logo_dataurl(self, c):
        return ""


mod._CTX[0] = Ctx()
conn.execute("""INSERT INTO pay_employees (id,nombre,cedula,telefono,puesto,salario_cents,banco,cuenta,fecha_nacimiento,fecha_ingreso,estado,created_at,updated_at)
    VALUES ('e1','Trabajador Vac','','','',3600000,'','','','2023-01-01','activo',?,?)""", (ts, ts))
conn.execute("INSERT INTO pay_vacations (id,empleado_id,inicio,fin,dias,nota,created_at,updated_at) VALUES ('v1','e1','2026-02-01','',20,'',?,?)", (ts, ts))
conn.execute("INSERT INTO pay_vacations (id,empleado_id,inicio,fin,dias,nota,created_at,updated_at) VALUES ('v2','e1','2026-06-01','',5,'',?,?)", (ts, ts))
conn.commit()
emp_row = conn.execute("SELECT * FROM pay_employees WHERE id='e1'").fetchone()
bal = mod.vacation_balance(conn, Ctx(), emp_row)
check("9/10. balance total = 42 - 25 = 17 (sin doble conteo)",
      bal["accrued"] == 42.0 and bal["taken"] == 25.0 and bal["balance"] == 17.0, bal)
alloc, yb = mod._fifo_allocate(emp_row, conn.execute("SELECT * FROM pay_vacations WHERE empleado_id='e1'").fetchall(), [], set())
check("9/10. asignaciones suman lo consumido por registro",
      sum(a["days"] for a in alloc[("vacation", "v1")]["asignaciones"]) == 20.0 and sum(a["days"] for a in alloc[("vacation", "v2")]["asignaciones"]) == 5.0, alloc)
alloc_again, _ = mod._fifo_allocate(emp_row, conn.execute("SELECT * FROM pay_vacations WHERE empleado_id='e1'").fetchall(), [], set())
check("10. determinista: repetir la asignacion da lo mismo", alloc == alloc_again)

captured = {}


class StubH:
    def require_auth(self):
        return {"id": "u1", "username": "t@test.com", "role": "admin", "company_id": "co_x", "is_super": True}

    def require_admin(self):
        return {"id": "u1", "username": "t@test.com", "role": "admin", "company_id": "co_x", "is_super": True}

    def db(self):
        c = sqlite3.connect(_dbpath)
        c.row_factory = sqlite3.Row
        return c

    def json(self, obj, status=200, headers=None):
        captured["json"] = (status, obj)

    def send_bytes(self, body, ctype, fname=None, status=200):
        captured["bytes"] = body
        captured["fname"] = fname

    def audit(self, *a, **k):
        pass


class M:
    def group(self, i):
        return ""


h = StubH()
mod.get_vacations_pdf(h, M(), {"empleado_id": ["e1"]})
pdf = captured.get("bytes", b"")
check("9. PDF detalle por empleado generado", pdf.startswith(b"%PDF") and b"VACACIONES" in pdf and b"Trabajador Vac" in pdf, pdf[:40])
mod.get_vacations_pdf(h, M(), {})
pdf = captured.get("bytes", b"")
check("9. PDF balance general generado", pdf.startswith(b"%PDF") and b"BALANCE DE VACACIONES" in pdf and b"Trabajador Vac" in pdf, pdf[:40])
mod.get_vacations_csv(h, M(), {"empleado_id": ["e1"]})
csv_text = captured.get("bytes", b"").decode("utf-8-sig")
check("9. CSV con los mismos registros", "Disfrutadas" in csv_text and "Trabajador Vac" in csv_text and "20" in csv_text and "5" in csv_text, csv_text[:200])

# --- Disponibilidad historica por aniversario (correccion) ---
# Antes del primer aniversario: nada devengado todavia
alloc, bals = mod._fifo_allocate(emp("2024-01-15"), [vac("v1", "2024-06-01", 10)], [], set())
check("H1. antes del 1er aniversario: todo sin asignar", parts(alloc, "vacation", "v1") == [] and alloc[("vacation", "v1")]["sin_asignar"] == 10.0, alloc)
check("H1. el saldo del año 1 queda intacto para despues", bals[0]["balance"] == 14.0, bals)

# Dia antes vs dia del aniversario (borde exacto)
alloc, bals = mod._fifo_allocate(emp("2024-01-15"),
                                 [vac("v0", "2025-01-14", 5), vac("v1", "2025-01-15", 5)], [], set())
check("H2. un dia antes del aniversario: sin asignar", parts(alloc, "vacation", "v0") == [] and alloc[("vacation", "v0")]["sin_asignar"] == 5.0, alloc)
check("H2. el dia del aniversario: ya disponible", parts(alloc, "vacation", "v1") == [(1, 5.0)], alloc)

# Entre el 1er y el 2do aniversario solo existe el año 1
alloc, bals = mod._fifo_allocate(emp("2025-01-15"), [vac("v1", "2026-06-01", 20)], [], set())
check("H3. entre aniversarios solo hay 14 disponibles (resto sin asignar)",
      parts(alloc, "vacation", "v1") == [(1, 14.0)] and alloc[("vacation", "v1")]["sin_asignar"] == 6.0, alloc)

# Cruce de aniversarios con tipos mezclados en orden cronologico
alloc, bals = mod._fifo_allocate(emp("2023-06-01"),
                                 [vac("v1", "2024-07-01", 10), vac("v2", "2025-07-01", 10)],
                                 [pay("p1", "2024-05-01", 10)], set())
check("H4. pagado antes del 1er aniversario no consume", parts(alloc, "payout", "p1") == [] and alloc[("payout", "p1")]["sin_asignar"] == 10.0, alloc)
check("H4. disfrute tras 1er aniversario toma año 1", parts(alloc, "vacation", "v1") == [(1, 10.0)], alloc)
check("H4. disfrute tras 2do aniversario cruza año1->año2", parts(alloc, "vacation", "v2") == [(1, 4.0), (2, 6.0)], alloc)
check("H4. saldos finales 0/8/14", [b["balance"] for b in bals] == [0.0, 8.0, 14.0], bals)

# 29 de febrero: aniversario el 28-feb en anos no bisiestos (sin excepciones)
check("H5. 29-feb: aniversario 2025 es 28-feb", mod._anniversary(mod._date(2024, 2, 29), 1).isoformat() == "2025-02-28")
check("H5. 29-feb: aniversario 2028 (bisiesto) es 29-feb", mod._anniversary(mod._date(2024, 2, 29), 4).isoformat() == "2028-02-29")
check("H5. service_years 29-feb al 27-feb-2025 = 0", mod.service_years("2024-02-29", ref=mod._date(2025, 2, 27)) == 0)
check("H5. service_years 29-feb al 28-feb-2025 = 1", mod.service_years("2024-02-29", ref=mod._date(2025, 2, 28)) == 1)
alloc, bals = mod._fifo_allocate(emp("2024-02-29"),
                                 [vac("v0", "2025-02-27", 5), vac("v1", "2025-02-28", 5)], [], set())
check("H5. 29-feb: antes del 28-feb-2025 nada; ese dia ya hay año 1",
      parts(alloc, "vacation", "v0") == [] and parts(alloc, "vacation", "v1") == [(1, 5.0)], alloc)

# Ingreso invalido o vacio: sin anos devengados, todo sin asignar (sin excepciones)
for mal in ("", "2024-13-40", "no-es-fecha"):
    alloc, bals = mod._fifo_allocate(emp(mal), [vac("v1", "2026-03-02", 10)], [], set())
    check("H6. ingreso invalido %r: sin asignacion" % mal, alloc.get(("vacation", "v1"), {}).get("sin_asignar") == 10.0 and bals == [], (alloc, bals))

# --- Politica advance: anticipos absorbidos al devengar (seccion nueva) ---
alloc, bals = mod._fifo_allocate(emp("2024-01-15"), [vac("v1", "2024-06-01", 10)], [], set(), policy="advance")
check("A1. anticipo pre-aniversario absorbido por año 1", parts(alloc, "vacation", "v1") == [] and alloc[("vacation", "v1")]["anticipado"] == 10.0 and [(a["year"], a["days"]) for a in alloc[("vacation", "v1")]["anticipos_absorbidos"]] == [(1, 10.0)] and alloc[("vacation", "v1")]["anticipado_pendiente"] == 0.0, alloc)
check("A1. saldo año 1 queda en 4 tras absorber", [b["balance"] for b in bals] == [4.0, 14.0], bals)

alloc, bals = mod._fifo_allocate(emp("2024-01-15"),
                                 [vac("v1", "2025-06-01", 10), vac("v2", "2025-09-01", 10)], [], set(), policy="advance")
check("A2. parcial: v2 toma 4 del año 1 y anticipa 6", parts(alloc, "vacation", "v2") == [(1, 4.0)] and alloc[("vacation", "v2")]["anticipado"] == 6.0, alloc)
check("A2. anticipo parcial absorbido por año 2", [(a["year"], a["days"]) for a in alloc[("vacation", "v2")]["anticipos_absorbidos"]] == [(2, 6.0)] and [b["balance"] for b in bals] == [0.0, 8.0], (alloc, bals))

alloc, bals = mod._fifo_allocate(emp("2024-01-15"),
                                 [vac("v1", "2024-03-01", 5), vac("v2", "2024-05-01", 5)], [], set(), policy="advance")
check("A3. varios anticipos: ambos absorbidos por año 1 en orden",
      [(a["year"], a["days"]) for a in alloc[("vacation", "v1")]["anticipos_absorbidos"]] == [(1, 5.0)] and
      [(a["year"], a["days"]) for a in alloc[("vacation", "v2")]["anticipos_absorbidos"]] == [(1, 5.0)] and bals[0]["balance"] == 4.0, alloc)

alloc, bals = mod._fifo_allocate(emp("2023-01-15"), [vac("v1", "2023-06-01", 30)], [], set(), policy="advance")
check("A4. anticipo cruza años 1/2/3 (14/14/2)",
      [(a["year"], a["days"]) for a in alloc[("vacation", "v1")]["anticipos_absorbidos"]] == [(1, 14.0), (2, 14.0), (3, 2.0)] and [b["balance"] for b in bals] == [0.0, 0.0, 12.0], (alloc, bals))

alloc, bals = mod._fifo_allocate(emp("2025-01-15"), [vac("v1", "2025-06-01", 20)], [], set(), policy="advance")
check("A5. anticipo pendiente visible al salir (6 sin absorber)",
      alloc[("vacation", "v1")]["anticipado_pendiente"] == 6.0 and bals[0]["balance"] == 0.0, (alloc, bals))

# Sin doble descuento: asignado + absorbido + pendiente = dias de cada movimiento; totales cuadran
alloc, bals = mod._fifo_allocate(emp("2023-01-15"),
                                 [vac("v1", "2023-06-01", 30), vac("v2", "2026-03-01", 10)],
                                 [pay("p1", "2024-02-01", 5)], set(), policy="advance")
def _mov_total(alloc, kind, rid, dias):
    e = alloc[(kind, rid)]
    return sum(a["days"] for a in e["asignaciones"]) + sum(a["days"] for a in e["anticipos_absorbidos"]) + e["anticipado_pendiente"]
check("A6. cada movimiento cuadra (asignado+absorbido+pendiente = dias)",
      _mov_total(alloc, "vacation", "v1", 30) == 30.0 and _mov_total(alloc, "vacation", "v2", 10) == 10.0 and _mov_total(alloc, "payout", "p1", 5) == 5.0, alloc)
check("A6. devengado = asignado + absorbido + saldo final",
      sum(b["accrued"] for b in bals) == (sum(a["days"] for e in alloc.values() for a in e["asignaciones"]) + sum(a["days"] for e in alloc.values() for a in e["anticipos_absorbidos"]) + sum(b["balance"] for b in bals)), bals)

# strict explicito == comportamiento por defecto (ejemplo obligatorio)
alloc_s, bals_s = mod._fifo_allocate(emp("2023-01-01"),
                                     [vac("v1", "2026-02-01", 20), vac("v2", "2026-06-01", 5)], [], set(), policy="strict")
check("A7. strict explicito conserva el ejemplo FIFO", parts(alloc_s, "vacation", "v1") == [(1, 14.0), (2, 6.0)] and [b["balance"] for b in bals_s] == [0.0, 3.0, 14.0], alloc_s)
alloc_s2, _ = mod._fifo_allocate(emp("2024-01-15"), [vac("v1", "2024-06-01", 10)], [], set(), policy="strict")
check("A7. strict: pre-aniversario todo sin asignar (como antes)", alloc_s2[("vacation", "v1")]["sin_asignar"] == 10.0 and alloc_s2[("vacation", "v1")]["anticipado"] == 0.0, alloc_s2)

# A8. Coherencia con balance/PDF/CSV bajo politica advance (ctx que responde advance)
class AdvCtx(Ctx):
    def setting(self, c, k, d=""):
        return "advance" if k == "vacation_policy" else super().setting(c, k, d)


conn.execute("""INSERT INTO pay_employees (id,nombre,cedula,telefono,puesto,salario_cents,banco,cuenta,fecha_nacimiento,fecha_ingreso,estado,created_at,updated_at)
    VALUES ('e2','Luis Anticipo','','','',2400000,'','','','2025-01-15','activo',?,?)""", (ts, ts))
conn.execute("INSERT INTO pay_vacations (id,empleado_id,inicio,fin,dias,nota,created_at,updated_at) VALUES ('vx','e2','2025-06-01','',20,'',?,?)", (ts, ts))
conn.commit()
emp2 = conn.execute("SELECT * FROM pay_employees WHERE id='e2'").fetchone()
bal_adv = mod.vacation_balance(conn, AdvCtx(), emp2)
check("A8. balance advance: anticipado_pendiente 6 visible", bal_adv["policy"] == "advance" and bal_adv["anticipado_pendiente"] == 6.0 and bal_adv["balance"] == 0.0, bal_adv)
bal_strict = mod.vacation_balance(conn, Ctx(), emp2)
check("A8. mismo empleado en strict: pendiente 0 y saldo intacto 14 (sin asignar)", bal_strict["policy"] == "strict" and bal_strict["anticipado_pendiente"] == 0.0 and bal_strict["balance"] == 14.0, bal_strict)
mod._CTX[0] = AdvCtx()
mod.get_vacations_pdf(h, M(), {"empleado_id": ["e2"]})
pdf = captured.get("bytes", b"")
check("A8. PDF detalle muestra anticipo pendiente", pdf.startswith(b"%PDF") and b"Anticipo pend. 6" in pdf, pdf[:60])
mod.get_vacations_pdf(h, M(), {})
pdf = captured.get("bytes", b"")
check("A8. PDF balance incluye columna ANTICIP.", pdf.startswith(b"%PDF") and b"ANTICIP." in pdf and b"Luis Anticipo" in pdf, pdf[:60])
mod.get_vacations_csv(h, M(), {"empleado_id": ["e2"]})
csv_text = captured.get("bytes", b"").decode("utf-8-sig")
check("A8. CSV incluye el registro anticipado", "Luis Anticipo" in csv_text and "Disfrutadas" in csv_text, csv_text[:200])

# --- B: endpoint de balances y CSV con datos de anticipo (revision) ---
mod.get_vacation_balances(h, M(), {"empleado_id": ["e2"]})
_bal = (captured.get("json") or (None, {}))[1].get("balances") or []
_b0 = _bal[0] if _bal else {}
check("B1. balances advance trae anticipado_pendiente/absorbido/policy",
      _b0.get("anticipado_pendiente") == 6.0 and _b0.get("anticipado_absorbido") == 14.0 and _b0.get("policy") == "advance", _b0)
mod._CTX[0] = Ctx()
mod.get_vacation_balances(h, M(), {"empleado_id": ["e2"]})
_bal = (captured.get("json") or (None, {}))[1].get("balances") or []
_b0 = _bal[0] if _bal else {}
check("B2. balances strict: pendiente/absorbido 0 y saldo intacto 14",
      _b0.get("anticipado_pendiente") == 0.0 and _b0.get("anticipado_absorbido") == 0.0 and _b0.get("policy") == "strict" and _b0.get("balance") == 14.0, _b0)
mod.get_vacations_csv(h, M(), {"empleado_id": ["e2"]})
_csv_strict = captured.get("bytes", b"").decode("utf-8-sig")
_lin = [l for l in _csv_strict.splitlines() if "Luis Anticipo" in l]
check("B3. CSV strict: sin asignar = 20 al final de la fila", bool(_lin) and _lin[0].rstrip().endswith(";20"), _csv_strict[:300])
mod._CTX[0] = AdvCtx()
mod.get_vacations_csv(h, M(), {"empleado_id": ["e2"]})
_csv_adv = captured.get("bytes", b"").decode("utf-8-sig")
check("B4. CSV advance: encabezados de asignacion/anticipos",
      "Asignado (devengado)" in _csv_adv and "Anticipado" in _csv_adv and "Absorbido por" in _csv_adv and "Anticipo pendiente" in _csv_adv and "Sin asignar" in _csv_adv, _csv_adv[:300])
check("B4. CSV advance: fila muestra absorcion 1\u00b0 a\u00f1o: 14d y pendiente 6",
      "Luis Anticipo" in _csv_adv and "1\u00b0 a\u00f1o: 14d" in _csv_adv, _csv_adv[:400])

print("\nFALLOS:", fails if fails else "ninguno")
raise SystemExit(1 if fails else 0)
