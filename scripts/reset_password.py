#!/usr/bin/env python3
"""Reseteo de contraseña desde CLI (recuperacion de acceso de un admin).

Uso:
    docker compose exec app python3 scripts/reset_password.py <correo-o-usuario>
    python3 scripts/reset_password.py <correo-o-usuario> [--generate|--password-env VAR]
    python3 scripts/reset_password.py --list

- La clave NUNCA se acepta por argumento (quedaria en historial y en `ps`):
  se pide con getpass (confirmacion incluida), se genera (--generate, 20
  caracteres) o se lee de la variable de entorno indicada (--password-env).
- Minimo 8 caracteres, igual que el endpoint /api/change-password.
- Reutiliza hash_pw/_audit del nucleo: mismo formato PBKDF2 que el login.
- Al resetear se borran TODAS las sesiones del usuario y queda auditoria
  (accion users.password_reset_cli). Para conservar sesiones: --keep-sessions.
- <correo-o-usuario> tambien acepta el id interno del usuario.
"""
import argparse
import getpass
import os
import secrets
import sqlite3
import string
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

import server as core  # noqa: E402  (hash_pw, check_pw, _audit; no arranca el servidor)


def connect(db_path):
    if not os.path.isfile(db_path):
        raise SystemExit("BD no encontrada: %s" % db_path)
    conn = sqlite3.connect(db_path, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=5000")
    return conn


def find_user(conn, ident):
    ident = (ident or "").strip()
    if not ident:
        return None
    row = conn.execute("SELECT * FROM users WHERE lower(username)=?", (ident.lower(),)).fetchone()
    if row is None:
        row = conn.execute("SELECT * FROM users WHERE id=?", (ident,)).fetchone()
    return row


def list_users(conn):
    rows = conn.execute(
        "SELECT id, username, name, role, active, company_id, is_super FROM users ORDER BY username"
    ).fetchall()
    if not rows:
        print("sin usuarios")
        return 0
    for r in rows:
        flags = []
        if r["is_super"]:
            flags.append("super")
        if not r["active"]:
            flags.append("INACTIVO")
        print("%s\t%s\t%s\trol=%s\tcompany=%s%s" % (
            r["id"], r["username"], r["name"] or "", r["role"], r["company_id"] or "-",
            ("\t[" + ", ".join(flags) + "]") if flags else ""))
    return 0


def generate_password(length=20):
    alphabet = string.ascii_letters + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(length))


def prompt_password(args):
    if args.generate:
        pw = generate_password()
        print("CLAVE GENERADA (guardala ahora, no se vuelve a mostrar):\n%s" % pw)
        return pw
    if args.password_env:
        pw = os.environ.get(args.password_env) or ""
        if not pw:
            raise SystemExit("%s no esta definida o esta vacia" % args.password_env)
        return pw
    if not sys.stdin.isatty():
        raise SystemExit("sin terminal interactiva: usa --generate o --password-env VAR")
    pw = getpass.getpass("Nueva clave (min. 8 caracteres): ")
    if len(pw) < 8:
        raise SystemExit("la clave debe tener al menos 8 caracteres")
    if pw != getpass.getpass("Repetila: "):
        raise SystemExit("las claves no coinciden")
    return pw


def main(argv=None):
    ap = argparse.ArgumentParser(description="Resetear la contraseña de un usuario del ERP")
    ap.add_argument("identifier", nargs="?", help="correo, usuario o id interno")
    ap.add_argument("--list", action="store_true", help="listar usuarios y salir")
    ap.add_argument("--generate", action="store_true", help="generar una clave de 20 caracteres")
    ap.add_argument("--password-env", metavar="VAR",
                    help="leer la clave desde la variable de entorno VAR")
    ap.add_argument("--keep-sessions", action="store_true",
                    help="no revocar las sesiones activas del usuario")
    ap.add_argument("--yes", action="store_true", help="sin confirmacion interactiva")
    ap.add_argument("--db", default=core.DB_PATH, help="ruta de la BD (defecto: erp.db del repo)")
    args = ap.parse_args(argv)

    if args.generate and args.password_env:
        ap.error("--generate y --password-env son excluyentes")
    if not args.list and not args.identifier:
        ap.error("falta el correo/usuario (o usa --list)")

    conn = connect(args.db)
    try:
        if args.list:
            return list_users(conn)
        user = find_user(conn, args.identifier)
        if user is None:
            print("usuario no encontrado: %s (prueba --list)" % args.identifier, file=sys.stderr)
            return 3
        print("Usuario: %s <%s> rol=%s company=%s%s%s" % (
            user["name"] or "(sin nombre)", user["username"], user["role"],
            user["company_id"] or "-", " super" if user["is_super"] else "",
            " INACTIVO (no podra iniciar sesion hasta reactivarlo)" if not user["active"] else ""))
        if not args.yes:
            if not sys.stdin.isatty():
                raise SystemExit("usa --yes para confirmar sin terminal interactiva")
            if input("Resetear la clave de %s? [s/N] " % user["username"]).strip().lower() not in ("s", "si", "sí", "y", "yes"):
                print("cancelado")
                return 0
        new_pw = prompt_password(args)
        if len(new_pw) < 8:
            raise SystemExit("la clave debe tener al menos 8 caracteres")
        sessions = conn.execute("SELECT COUNT(*) FROM sessions WHERE user_id=?", (user["id"],)).fetchone()[0]
        try:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("UPDATE users SET pw=? WHERE id=?", (core.hash_pw(new_pw), user["id"]))
            if not args.keep_sessions:
                conn.execute("DELETE FROM sessions WHERE user_id=?", (user["id"],))
            core._audit(conn, {"id": user["id"], "username": user["username"],
                                "company_id": user["company_id"]},
                        "users.password_reset_cli", user["id"],
                        {"via": "cli", "sessions_revoked": 0 if args.keep_sessions else sessions},
                        company_id=user["company_id"])
            # verificar el hash recien escrito dentro de la misma transaccion
            stored = conn.execute("SELECT pw FROM users WHERE id=?", (user["id"],)).fetchone()[0]
            if not core.check_pw(new_pw, stored):
                conn.rollback()
                raise SystemExit("error: el hash guardado no verifica")
            conn.commit()
        except SystemExit:
            raise
        except Exception as exc:
            conn.rollback()
            print("error al resetear: %s" % exc, file=sys.stderr)
            return 4
        print("OK: clave restablecida para %s%s" % (
            user["username"],
            "" if args.keep_sessions else " (sesiones revocadas: %d)" % sessions))
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
