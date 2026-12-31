import argparse
import getpass
import hmac
import logging
import os
import signal
import sys
import threading

import psycopg
from psycopg.rows import dict_row

from .config import Settings
from .db import Database, migrate
from .errors import AppError
from .management.accounts import Identity, add_user, audit
from .vault import LocalKeyVault, VaultError

KEY_CHECK_TENANT = "00000000-0000-0000-0000-000000000000"


def check_key(db: Database, vault: LocalKeyVault) -> None:
    """Stop at startup if the key is not the one the stored secrets were sealed with."""
    with db.tx() as conn:
        conn.execute(
            "INSERT INTO system_settings (key, value) VALUES ('key_check', %s) ON CONFLICT DO NOTHING",
            (vault.seal(KEY_CHECK_TENANT, "key_check", {"ok": True}),),
        )
        row = conn.execute("SELECT value FROM system_settings WHERE key = 'key_check'").fetchone()
    try:
        vault.open(KEY_CHECK_TENANT, "key_check", row["value"])
    except VaultError:
        raise SystemExit(
            "Refusing to start: this encryption key does not match the database. "
            "Restore the original secrets/ailytik.key from your backup."
        ) from None


def serve() -> None:
    import uvicorn

    from . import web, worker

    settings = Settings.from_env()
    try:
        vault = LocalKeyVault.from_file(settings.key_file)
    except VaultError as e:
        raise SystemExit(str(e)) from None
    db = Database(settings.database_url)
    db.open()
    try:
        check_key(db, vault)
        if settings.mode == "worker":
            stop = threading.Event()
            for s in (signal.SIGTERM, signal.SIGINT):
                signal.signal(s, lambda *_: stop.set())
            worker.run(db, stop)
        else:
            uvicorn.run(web.create_app(settings, db, vault), host="0.0.0.0", port=8000, server_header=False)
    finally:
        db.close()


def create_admin(email: str, name: str) -> None:
    password = os.environ.get("AILYTIK_ADMIN_PASSWORD") or getpass.getpass("Password (at least 12 characters): ")
    with psycopg.connect(os.environ["AILYTIK_OWNER_DATABASE_URL"], row_factory=dict_row) as conn:
        tenant = conn.execute("SELECT id FROM tenants ORDER BY created_at LIMIT 1").fetchone()
        user_id = add_user(conn, tenant["id"], email, name, password, "admin")
        audit(conn, Identity(str(tenant["id"]), user_id, "admin", "cli"), "user.created", user_id=user_id, role="admin")
    print(f"Created administrator {email}.")


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    parser = argparse.ArgumentParser(prog="ailytik")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("serve")
    commands.add_parser("migrate")
    admin = commands.add_parser("create-admin")
    admin.add_argument("--email", required=True)
    admin.add_argument("--name", default="")
    args = parser.parse_args()
    if args.command == "serve":
        serve()
    elif args.command == "migrate":
        applied = migrate(os.environ["AILYTIK_OWNER_DATABASE_URL"])
        print("Applied: " + (", ".join(applied) or "nothing new"))
    else:
        try:
            create_admin(args.email, args.name)
        except AppError as e:
            sys.exit(e.message)
