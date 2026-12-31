"""Data sources. Credentials arrive only from a signed-in person's browser."""

import secrets

from ..db import Database
from ..errors import AppError
from ..execution import postgres
from ..vault import Vault
from .accounts import Identity, audit, digest

LINK_MINUTES = 15


def _purpose(source_id) -> str:
    return f"data_source:{source_id}"


def list_sources(db: Database, who: Identity) -> list[dict]:
    with db.tx(who.tenant_id) as conn:
        return conn.execute("SELECT id, name, type, status, created_at FROM data_sources ORDER BY name").fetchall()


def request_connection(db: Database, who: Identity, public_url: str, name: str, type_: str = "postgres") -> dict:
    name = name.strip()
    if not name or len(name) > 100:
        raise AppError(422, "invalid_name", "Enter a name of up to 100 characters.")
    if type_ != "postgres":
        raise AppError(422, "unsupported_type", "Only postgres is supported.")
    token = secrets.token_urlsafe(32)
    with db.tx(who.tenant_id) as conn:
        source = conn.execute("SELECT id, status FROM data_sources WHERE name = %s FOR UPDATE", (name,)).fetchone()
        if source and source["status"] == "connected":
            raise AppError(409, "already_connected", "A data source with this name is already connected.")
        if not source:
            source = conn.execute(
                "INSERT INTO data_sources (tenant_id, name, type, created_by) VALUES (%s, %s, %s, %s) RETURNING id",
                (who.tenant_id, name, type_, who.user_id),
            ).fetchone()
        # A new link replaces any earlier one for the same source.
        conn.execute("DELETE FROM credential_links WHERE source_id = %s", (source["id"],))
        conn.execute(
            """INSERT INTO credential_links (token_hash, tenant_id, source_id, expires_at)
               VALUES (%s, %s, %s, now() + make_interval(mins => %s))""",
            (digest(token), who.tenant_id, source["id"], LINK_MINUTES),
        )
        audit(conn, who, "data_source.link_created", source_id=str(source["id"]), name=name)
    # In the fragment, so the token is not sent to the server or written to access logs.
    return {"source_id": str(source["id"]), "url": f"{public_url}/connect#{token}", "expires_in_minutes": LINK_MINUTES}


def _link(conn, token: str, lock: bool = False) -> dict:
    row = conn.execute(
        """SELECT s.id, s.name, s.type FROM credential_links l JOIN data_sources s ON s.id = l.source_id
           WHERE l.token_hash = %s AND l.used_at IS NULL AND l.expires_at > now()""" + (" FOR UPDATE OF l" if lock else ""),
        (digest(token),),
    ).fetchone()
    if not row:
        raise AppError(404, "link_invalid", "This link has expired or was already used. Ask your agent for a new one.")
    return row


def describe_link(db: Database, who: Identity, token: str) -> dict:
    who.require_admin()
    with db.tx(who.tenant_id) as conn:
        return _link(conn, token)


def submit_credentials(db: Database, vault: Vault, who: Identity, token: str, credentials: dict) -> dict:
    who.require_admin()
    with db.tx(who.tenant_id) as conn:
        _link(conn, token)
    postgres.test_connection(credentials)  # outside a transaction: it can take seconds
    with db.tx(who.tenant_id) as conn:
        source = _link(conn, token, lock=True)
        conn.execute(
            "UPDATE data_sources SET sealed_credentials = %s, status = 'connected' WHERE id = %s",
            (vault.seal(who.tenant_id, _purpose(source["id"]), credentials), source["id"]),
        )
        conn.execute("UPDATE credential_links SET used_at = now() WHERE token_hash = %s", (digest(token),))
        audit(conn, who, "data_source.connected", source_id=str(source["id"]), name=source["name"])
    return {"id": source["id"], "name": source["name"], "status": "connected"}
