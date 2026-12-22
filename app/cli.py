"""Comandos de administración.

    uv run python -m app.cli create-admin --email you@example.com --name "Tu Nombre"

La contraseña se pide de forma interactiva (nunca como argumento, para que no quede en el
historial de la terminal). El comando usa DATABASE_URL, así que funciona contra el Postgres
local o, apuntando DATABASE_URL a Neon, contra staging.
"""

import argparse
import asyncio
import getpass
import sys

from app.core.passwords import WeakPasswordError, validate_password_strength
from app.db.session import SessionLocal, engine
from app.services.users import EmailTakenError, create_admin


def _ask_password() -> str:
    while True:
        password = getpass.getpass("Contraseña: ")
        try:
            validate_password_strength(password)
        except WeakPasswordError:
            print(
                "La contraseña necesita al menos 10 caracteres, una letra y un número.",
                file=sys.stderr,
            )
            continue
        if getpass.getpass("Repetila: ") != password:
            print("No coinciden. Probá de nuevo.", file=sys.stderr)
            continue
        return password


async def _create_admin(email: str, name: str, password: str) -> int:
    try:
        async with SessionLocal() as session:
            user = await create_admin(session, email=email, full_name=name, password=password)
    except EmailTakenError:
        print(f"Ya existe una cuenta con el email {email}.", file=sys.stderr)
        return 1
    finally:
        await engine.dispose()
    print(f"Admin creado: {user.email} (id {user.id}).")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    commands = parser.add_subparsers(dest="command", required=True)

    admin = commands.add_parser("create-admin", help="Crea el usuario administrador inicial")
    admin.add_argument("--email", required=True)
    admin.add_argument("--name", required=True, help="Nombre completo")

    args = parser.parse_args(argv)
    if args.command == "create-admin":
        password = _ask_password()
        return asyncio.run(_create_admin(args.email, args.name, password))
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
