"""Work handed to the deployer through the jobs table."""

import uuid

from ..db import Database
from .accounts import Identity, audit

SAMPLE_REVISION = "sample"


def sample_app_id(tenant_id: str) -> uuid.UUID:
    return uuid.uuid5(uuid.UUID(tenant_id), "sample-app")


def request_sample(db: Database, who: Identity, action: str) -> dict:
    """Phase 0 only: exercises the path to the deployer with a fixed container."""
    who.require_admin()
    with db.tx(who.tenant_id) as conn:
        job = conn.execute(
            """INSERT INTO jobs (tenant_id, app_id, action, revision, created_by)
               VALUES (%s, %s, %s, %s, %s) RETURNING id, status""",
            (who.tenant_id, sample_app_id(who.tenant_id), action, SAMPLE_REVISION, who.user_id),
        ).fetchone()
        audit(conn, who, f"sample.{action}", job_id=str(job["id"]))
    return job


def list_jobs(db: Database, who: Identity) -> list[dict]:
    with db.tx(who.tenant_id) as conn:
        return conn.execute(
            """SELECT id, app_id, action, revision, status, error_code, log, created_at, finished_at
               FROM jobs ORDER BY created_at DESC LIMIT 20"""
        ).fetchall()
