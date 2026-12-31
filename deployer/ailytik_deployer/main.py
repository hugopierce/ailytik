"""Takes jobs from Postgres and runs them. Opens no port."""

import logging
import os
import signal
import time

import docker
import docker.errors
import psycopg
from psycopg.rows import dict_row

from .containers import Containers, DeployFailed, Refused

log = logging.getLogger("ailytik.deployer")
POLL_SECONDS = 5  # also works where LISTEN/NOTIFY is unavailable
MAX_ATTEMPTS = 3


def recover(conn) -> None:
    """There is one deployer, so a job still marked running was interrupted by a restart."""
    conn.execute(
        """UPDATE jobs SET status = CASE WHEN attempts < %s THEN 'pending' ELSE 'failed' END,
             error_code = CASE WHEN attempts < %s THEN NULL ELSE 'interrupted' END,
             finished_at = CASE WHEN attempts < %s THEN NULL ELSE now() END
           WHERE status = 'running'""",
        (MAX_ATTEMPTS,) * 3,
    )


def run_next(conn, containers: Containers) -> bool:
    """Run the oldest waiting job. Returns False when there is none."""
    job = conn.execute(
        """UPDATE jobs SET status = 'running', attempts = attempts + 1, started_at = now()
           WHERE id = (SELECT id FROM jobs WHERE status = 'pending' ORDER BY created_at LIMIT 1 FOR UPDATE SKIP LOCKED)
           RETURNING id, tenant_id, app_id, action, revision"""
    ).fetchone()
    if not job:
        return False
    log.info("job %s: %s", job["id"], job["action"])
    error = None
    try:
        message = containers.run(job["action"], job["tenant_id"], job["app_id"], job["revision"])
    except Refused as e:
        error, message = "refused", f"Refused: {e}"
    except DeployFailed as e:
        error, message = "deploy_failed", str(e)
    except (docker.errors.DockerException, OSError) as e:
        error, message = "docker_error", str(e)
    except Exception:
        log.exception("job %s failed unexpectedly", job["id"])
        error, message = "internal_error", "Unexpected error. See the deployer log."
    conn.execute(
        "UPDATE jobs SET status = %s, error_code = %s, log = %s, finished_at = now() WHERE id = %s",
        ("failed" if error else "succeeded", error, message[-10_000:].replace("\x00", ""), job["id"]),
    )
    log.info("job %s: %s", job["id"], error or "succeeded")
    return True


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    signal.signal(signal.SIGTERM, lambda *_: exit(0))
    containers = Containers(docker.from_env(), os.environ["AILYTIK_APPS_NETWORK"])
    while True:
        try:
            with psycopg.connect(os.environ["AILYTIK_DATABASE_URL"], autocommit=True, row_factory=dict_row) as conn:
                recover(conn)
                conn.execute("LISTEN ailytik_jobs")
                log.info("waiting for jobs")
                while True:
                    while run_next(conn, containers):
                        pass
                    for _ in conn.notifies(timeout=POLL_SECONDS, stop_after=1):
                        pass
        except psycopg.OperationalError as e:
            log.warning("database unavailable, retrying: %s", e)
            time.sleep(3)
