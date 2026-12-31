"""Background work. Runs inside the web process (mode "all") or on its own (mode "worker")."""

import logging
import threading

from .db import Database

log = logging.getLogger("ailytik.worker")
INTERVAL_SECONDS = 300


def purge_expired(db: Database) -> None:
    with db.tx() as conn:
        conn.execute("DELETE FROM sessions WHERE expires_at < now()")
        conn.execute("DELETE FROM login_failures WHERE at < now() - interval '1 day'")
        tenants = [r["id"] for r in conn.execute("SELECT id FROM tenants")]
    for tenant_id in tenants:
        with db.tx(tenant_id) as conn:
            conn.execute("DELETE FROM credential_links WHERE expires_at < now() - interval '1 day'")


def run(db: Database, stop: threading.Event) -> None:
    while not stop.is_set():
        try:
            purge_expired(db)
        except Exception:
            log.exception("Background work failed; it will be tried again.")
        stop.wait(INTERVAL_SECONDS)


def start(db: Database):
    stop = threading.Event()
    thread = threading.Thread(target=run, args=(db, stop), daemon=True, name="worker")
    thread.start()

    def finish():
        stop.set()
        thread.join(timeout=10)

    return finish
