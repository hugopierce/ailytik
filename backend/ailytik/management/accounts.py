"""Users, sessions and MCP tokens."""

import hashlib
import secrets
from dataclasses import dataclass

from argon2 import PasswordHasher
from argon2.exceptions import Argon2Error

from ..db import Database
from ..errors import AppError

SESSION_HOURS = 12
MAX_FAILURES, FAILURE_WINDOW_MINUTES = 10, 15
MIN_PASSWORD = 12

_hasher = PasswordHasher()
_DUMMY_HASH = _hasher.hash("no such user")


@dataclass(frozen=True)
class Identity:
    tenant_id: str
    user_id: str
    role: str
    via: str
    email: str = ""
    name: str = ""

    def require_admin(self):
        if self.role != "admin":
            raise AppError(403, "admin_required", "Only an administrator can do this.")


def digest(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()


def audit(conn, who: Identity, action: str, **details):
    from psycopg.types.json import Jsonb

    conn.execute(
        "INSERT INTO audit_log (tenant_id, user_id, via, action, details) VALUES (%s, %s, %s, %s, %s)",
        (who.tenant_id, who.user_id, who.via, action, Jsonb(details)),
    )


def add_user(conn, tenant_id, email: str, name: str, password: str, role: str) -> str:
    """The connection must be able to write to tenant_id's rows."""
    email = email.strip().lower()
    if "@" not in email:
        raise AppError(422, "invalid_email", "Enter a valid email address.")
    if len(password) < MIN_PASSWORD:
        raise AppError(422, "password_too_short", f"Use at least {MIN_PASSWORD} characters.", min=MIN_PASSWORD)
    if role not in ("admin", "member"):
        raise AppError(422, "invalid_role", "The role must be admin or member.")
    row = conn.execute(
        "INSERT INTO users (email, name) VALUES (%s, %s) ON CONFLICT DO NOTHING RETURNING id", (email, name.strip() or email)
    ).fetchone()
    if not row:
        raise AppError(409, "email_taken", "A user with this email already exists.")
    conn.execute(
        "INSERT INTO identities (provider, subject, user_id, password_hash) VALUES ('password', %s, %s, %s)",
        (email, row["id"], _hasher.hash(password)),
    )
    conn.execute("INSERT INTO memberships (tenant_id, user_id, role) VALUES (%s, %s, %s)", (tenant_id, row["id"], role))
    return str(row["id"])


def login(db: Database, email: str, password: str) -> str:
    email = email.strip().lower()
    with db.tx() as conn:
        recent = conn.execute(
            "SELECT count(*) AS n FROM login_failures WHERE email = %s AND at > now() - make_interval(mins => %s)",
            (email, FAILURE_WINDOW_MINUTES),
        ).fetchone()["n"]
        found = conn.execute(
            "SELECT user_id, password_hash FROM identities WHERE provider = 'password' AND subject = %s", (email,)
        ).fetchone()
    if recent >= MAX_FAILURES:
        raise AppError(429, "too_many_attempts", "Too many failed sign-ins. Try again later.", minutes=FAILURE_WINDOW_MINUTES)
    try:
        # Always verify something, so the time taken does not reveal which emails exist.
        _hasher.verify(found["password_hash"] if found else _DUMMY_HASH, password)
        ok = bool(found)
    except Argon2Error:
        ok = False
    if not ok:
        with db.tx() as conn:
            conn.execute("INSERT INTO login_failures (email) VALUES (%s)", (email,))
        raise AppError(401, "invalid_login", "The email or password is not correct.")
    token = secrets.token_urlsafe(32)
    with db.tx(user_id=found["user_id"]) as conn:
        member = conn.execute(
            "SELECT tenant_id FROM memberships WHERE user_id = %s ORDER BY tenant_id LIMIT 1", (found["user_id"],)
        ).fetchone()
        if not member:
            raise AppError(403, "no_membership", "This account does not belong to an organization.")
        conn.execute("DELETE FROM login_failures WHERE email = %s", (email,))
        conn.execute(
            "INSERT INTO sessions (token_hash, user_id, tenant_id, expires_at) VALUES (%s, %s, %s, now() + make_interval(hours => %s))",
            (digest(token), found["user_id"], member["tenant_id"], SESSION_HOURS),
        )
    who = Identity(str(member["tenant_id"]), str(found["user_id"]), "", "web")
    with db.tx(who.tenant_id) as conn:
        audit(conn, who, "login")
    return token


def session_identity(db: Database, token: str | None) -> Identity:
    denied = AppError(401, "not_signed_in", "Sign in to continue.")
    if not token:
        raise denied
    with db.tx() as conn:
        s = conn.execute(
            "SELECT user_id, tenant_id FROM sessions WHERE token_hash = %s AND expires_at > now()", (digest(token),)
        ).fetchone()
    if not s:
        raise denied
    return load_identity(db, s["tenant_id"], s["user_id"], "web") or _raise(denied)


def _raise(e):
    raise e


def load_identity(db: Database, tenant_id, user_id, via: str) -> Identity | None:
    with db.tx(tenant_id) as conn:
        r = conn.execute(
            "SELECT m.role, u.email, u.name FROM memberships m JOIN users u ON u.id = m.user_id WHERE m.user_id = %s",
            (user_id,),
        ).fetchone()
    return Identity(str(tenant_id), str(user_id), r["role"], via, r["email"], r["name"]) if r else None


def logout(db: Database, token: str | None):
    if token:
        with db.tx() as conn:
            conn.execute("DELETE FROM sessions WHERE token_hash = %s", (digest(token),))


def create_mcp_token(db: Database, who: Identity, name: str, days: int) -> dict:
    token = "ailk_" + secrets.token_urlsafe(32)
    with db.tx(who.tenant_id) as conn:
        row = conn.execute(
            """INSERT INTO mcp_tokens (tenant_id, user_id, name, token_hash, expires_at)
               VALUES (%s, %s, %s, %s, now() + make_interval(days => %s)) RETURNING id, name, expires_at""",
            (who.tenant_id, who.user_id, name, digest(token), days),
        ).fetchone()
        audit(conn, who, "mcp_token.created", token_id=str(row["id"]), name=name)
    return {**row, "token": token}


def list_mcp_tokens(db: Database, who: Identity) -> list[dict]:
    with db.tx(who.tenant_id) as conn:
        return conn.execute(
            """SELECT id, name, created_at, expires_at, last_used_at FROM mcp_tokens
               WHERE user_id = %s AND revoked_at IS NULL ORDER BY created_at DESC""",
            (who.user_id,),
        ).fetchall()


def revoke_mcp_token(db: Database, who: Identity, token_id):
    with db.tx(who.tenant_id) as conn:
        row = conn.execute(
            "UPDATE mcp_tokens SET revoked_at = now() WHERE id = %s AND user_id = %s AND revoked_at IS NULL RETURNING id",
            (token_id, who.user_id),
        ).fetchone()
        if not row:
            raise AppError(404, "not_found", "Not found.")
        audit(conn, who, "mcp_token.revoked", token_id=str(token_id))


def mcp_identity(db: Database, token: str) -> Identity | None:
    if not token.startswith("ailk_"):
        return None
    with db.tx() as conn:
        r = conn.execute("SELECT * FROM resolve_mcp_token(%s)", (digest(token),)).fetchone()
    return load_identity(db, r["tenant_id"], r["user_id"], "mcp") if r else None


def list_users(db: Database, who: Identity) -> list[dict]:
    who.require_admin()
    with db.tx(who.tenant_id) as conn:
        return conn.execute(
            "SELECT u.id, u.email, u.name, m.role FROM memberships m JOIN users u ON u.id = m.user_id ORDER BY u.email"
        ).fetchall()


def create_user(db: Database, who: Identity, email, name, password, role) -> dict:
    who.require_admin()
    with db.tx(who.tenant_id) as conn:
        user_id = add_user(conn, who.tenant_id, email, name, password, role)
        audit(conn, who, "user.created", user_id=user_id, role=role)
    return {"id": user_id}


def list_audit(db: Database, who: Identity) -> list[dict]:
    who.require_admin()
    with db.tx(who.tenant_id) as conn:
        return conn.execute(
            """SELECT a.id, a.at, u.email, a.via, a.action, a.details FROM audit_log a
               LEFT JOIN users u ON u.id = a.user_id ORDER BY a.id DESC LIMIT 100"""
        ).fetchall()
