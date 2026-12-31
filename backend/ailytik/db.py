import os
from contextlib import contextmanager
from importlib import resources

import psycopg
from psycopg import sql
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool


class Database:
    def __init__(self, url: str):
        self.pool = ConnectionPool(url, min_size=1, max_size=10, open=False, kwargs={"row_factory": dict_row})

    def open(self):
        self.pool.open(wait=True, timeout=30)
        with self.pool.connection() as conn:
            row = conn.execute(
                "SELECT rolsuper OR rolbypassrls AS unsafe FROM pg_roles WHERE rolname = current_user"
            ).fetchone()
        if row["unsafe"]:
            raise SystemExit("Refusing to start: the application database role can bypass tenant isolation.")

    def close(self):
        self.pool.close()

    @contextmanager
    def tx(self, tenant_id=None, user_id=None):
        """One transaction. Tenant tables show no rows at all unless tenant_id is given."""
        with self.pool.connection() as conn:
            conn.execute(
                "SELECT set_config('app.tenant_id', %s, true), set_config('app.user_id', %s, true)",
                (str(tenant_id or ""), str(user_id or "")),
            )
            yield conn


ROLES = {"ailytik_app": "AILYTIK_APP_DB_PASSWORD", "ailytik_deployer": "AILYTIK_DEPLOYER_DB_PASSWORD"}


def migrate(owner_url: str, passwords: dict[str, str] | None = None) -> list[str]:
    """Create the roles and apply new migrations. Runs with the owner's credentials,
    which the main service never receives."""
    passwords = passwords or {role: os.environ[var] for role, var in ROLES.items()}
    applied = []
    with psycopg.connect(owner_url, row_factory=dict_row) as conn:
        conn.execute("SELECT pg_advisory_xact_lock(4711)")
        for role, password in passwords.items():
            exists = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (role,)).fetchone()
            conn.execute(
                sql.SQL("{} ROLE {} LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE PASSWORD {}").format(
                    sql.SQL("ALTER" if exists else "CREATE"), sql.Identifier(role), sql.Literal(password)
                )
            )
        conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations (name text PRIMARY KEY, at timestamptz DEFAULT now())")
        done = {r["name"] for r in conn.execute("SELECT name FROM schema_migrations")}
        for f in sorted(resources.files("ailytik.migrations").iterdir(), key=lambda f: f.name):
            if f.name.endswith(".sql") and f.name not in done:
                conn.execute(f.read_text())
                conn.execute("INSERT INTO schema_migrations (name) VALUES (%s)", (f.name,))
                applied.append(f.name)
        if not conn.execute("SELECT 1 FROM tenants LIMIT 1").fetchone():
            conn.execute("INSERT INTO tenants (name) VALUES ('Default')")
    return applied
