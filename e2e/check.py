"""Phase 0 acceptance, against real containers in a throwaway installation.

    cd backend && uv run python ../e2e/check.py

Uses its own compose project, port, volumes and key, and removes them at the end.
"""

import base64
import json
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
PROJECT, PORT = "ailytik-e2e", 18080
URL = f"http://localhost:{PORT}"
CUSTOMER_DB, CUSTOMER_PASSWORD = "ailytik-e2e-customer", "Cust-" + secrets.token_hex(8)
ADMIN_PASSWORD = "Adm-" + secrets.token_hex(8)


def sh(*args, ok=True, **kw):
    r = subprocess.run([str(a) for a in args], capture_output=True, text=True, cwd=ROOT, **kw)
    if ok and r.returncode:
        raise SystemExit(f"{' '.join(map(str, args[:6]))} failed:\n{r.stdout}\n{r.stderr}")
    return r


def check(name, passed, detail=""):
    print(("PASS  " if passed else "FAIL  ") + name, detail if not passed else "", flush=True)
    failures.extend([] if passed else [name])


def until(fn, seconds=60):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if value := fn():
            return value
        time.sleep(0.5)


failures: list[str] = []
tmp = Path(tempfile.mkdtemp(prefix="ailytik-e2e-"))
key, env = tmp / "ailytik.key", tmp / "env"
key.write_text(base64.b64encode(os.urandom(32)).decode())
key.chmod(0o600)
env.write_text("\n".join([
    f"AILYTIK_PUBLIC_URL={URL}", f"AILYTIK_BIND=127.0.0.1:{PORT}", f"AILYTIK_UID={os.getuid()}",
    f"AILYTIK_GID={os.getgid()}", f"AILYTIK_KEY_PATH={key}", f"AILYTIK_APPS_NETWORK={PROJECT}_apps",
    *(f"AILYTIK_{r}_DB_PASSWORD={secrets.token_hex(16)}" for r in ("OWNER", "APP", "DEPLOYER")),
]))
compose = ("docker", "compose", "-p", PROJECT, "--env-file", env)


def psql(statement):
    return sh(*compose, "exec", "-T", "postgres", "psql", "-U", "ailytik_owner", "-d", "ailytik", "-Atc", statement).stdout.strip()


def main():
    sh(*compose, "up", "-d", "--build", "--wait")
    sh("docker", "run", "-d", "--rm", "--name", CUSTOMER_DB, "--network", f"{PROJECT}_default",
       "-e", f"POSTGRES_PASSWORD={CUSTOMER_PASSWORD}", "postgres:17-alpine")
    sh(*compose, "run", "--rm", "-T", "-e", "AILYTIK_ADMIN_PASSWORD", "migrate", "ailytik", "create-admin",
       "--email", "admin@example.com", env=os.environ | {"AILYTIK_ADMIN_PASSWORD": ADMIN_PASSWORD})

    web = httpx.Client(base_url=URL, headers={"origin": URL}, timeout=30)
    check("the web page is served", '<div id="root">' in web.get("/").text and '<div id="root">' in web.get("/connect").text)
    web.post("/api/login", json={"email": "admin@example.com", "password": ADMIN_PASSWORD}).raise_for_status()
    token = web.post("/api/tokens", json={"name": "e2e"}).json()["token"]
    seen_by_agent = []

    def tool(name, /, **arguments):
        r = httpx.post(f"{URL}/mcp", timeout=30, headers={
            "authorization": f"Bearer {token}", "accept": "application/json, text/event-stream",
            "mcp-protocol-version": "2025-06-18",
        }, json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": arguments}})
        r.raise_for_status()
        seen_by_agent.append(r.text)
        return r.json()["result"]["structuredContent"]

    if shutil.which("claude"):
        cli = {"cwd": tmp, "env": os.environ | {"CLAUDE_CONFIG_DIR": str(tmp / "claude")}}
        def claude(*args):
            return subprocess.run(["claude", "mcp", *args], capture_output=True, text=True, timeout=60, **cli)
        claude("add", "--transport", "http", "ailytik", f"{URL}/mcp", "--header", f"Authorization: Bearer {token}")
        out = claude("list")
        check("Claude Code connects to MCP", "Connected" in out.stdout, out.stdout + out.stderr)
    else:
        check("Claude Code connects to MCP", False, "claude is not installed")

    # Credentials: entered in the browser, never visible to the agent.
    link = tool("request_connection", name="crm")["url"]
    until(lambda: sh("docker", "exec", CUSTOMER_DB, "pg_isready", "-h", "127.0.0.1", ok=False).returncode == 0)
    r = web.post("/api/connect", json={"token": link.split("#")[1], "host": CUSTOMER_DB, "database": "postgres",
                                       "user": "postgres", "password": CUSTOMER_PASSWORD, "sslmode": "disable"})
    check("a person connects a real database", r.status_code == 200, r.text)
    check("the agent sees that it is connected", tool("list_sources")["sources"][0]["status"] == "connected")
    dump = sh(*compose, "exec", "-T", "postgres", "pg_dump", "-U", "ailytik_owner", "ailytik").stdout
    logs = sh(*compose, "logs", "--no-color").stdout
    for where, text in {"MCP responses": "".join(seen_by_agent), "logs": logs, "database dump": dump}.items():
        check(f"the password is not in the {where}", bool(text) and CUSTOMER_PASSWORD not in text)
    check("the link token is not in the logs", link.split("#")[1] not in logs)

    # Only the deployer can reach Docker.
    inspected = {s: json.loads(sh("docker", "inspect", f"{PROJECT}-{s}-1").stdout)[0] for s in ("main", "deployer")}
    socket = {s: any("docker.sock" in m["Source"] for m in i["Mounts"]) for s, i in inspected.items()}
    check("only the deployer has the Docker socket", socket == {"main": False, "deployer": True}, str(socket))
    check("the socket is absent inside main", sh(*compose, "exec", "-T", "main", "ls", "/var/run/docker.sock", ok=False).returncode != 0)
    check("the deployer opens no port", not inspected["deployer"]["NetworkSettings"]["Ports"])

    def finished(job_id):
        def look():
            job = next(j for j in web.get("/api/jobs").json() if j["id"] == job_id)
            return job if job["status"] in ("succeeded", "failed") else None
        return until(look, 90) or {"status": "timeout", "log": ""}

    started = time.monotonic()
    job = finished(web.post("/api/sample", json={"action": "deploy"}).json()["id"])
    check("the deployer starts the sample container", job["status"] == "succeeded", str(job))
    print(f"      took {time.monotonic() - started:.1f}s")
    app = sh("docker", "ps", "-q", "--filter", f"network={PROJECT}_apps", "--filter", "label=ailytik.app").stdout.strip()

    def reaches(host, port):
        code = f"import socket; socket.create_connection(({host!r}, {port}), 3)"
        return sh("docker", "exec", app, "python", "-c", code, ok=False).returncode == 0

    check("the sample container reaches main", reaches("main", 8000))
    postgres_ip = json.loads(sh("docker", "inspect", f"{PROJECT}-postgres-1").stdout)[0]["NetworkSettings"]["Networks"][f"{PROJECT}_control"]["IPAddress"]
    check("but not Postgres, by name or address", not reaches("postgres", 5432) and not reaches(postgres_ip, 5432))
    check("and not the internet", not reaches("1.1.1.1", 443))

    # As if main were compromised: write jobs directly.
    tenant = psql("SELECT id FROM tenants")
    for action, revision in (("exec", "rm -rf /"), ("deploy", "evil/image:latest")):
        job_id = psql(f"""INSERT INTO jobs (tenant_id, app_id, action, revision)
                          VALUES ('{tenant}', gen_random_uuid(), '{action}', '{revision}') RETURNING id""").splitlines()[0]
        job = finished(job_id)
        check(f"the deployer refuses {action} {revision}", (job["status"], job.get("error_code")) == ("failed", "refused"), str(job))

    # A job interrupted by a restart is picked up again.
    sh(*compose, "stop", "deployer")
    job_id = web.post("/api/sample", json={"action": "stop"}).json()["id"]
    psql(f"UPDATE jobs SET status = 'running', attempts = 1 WHERE id = '{job_id}'")
    sh(*compose, "start", "deployer")
    check("an interrupted job is resumed", finished(job_id)["status"] == "succeeded")
    check("the sample container is gone", not sh("docker", "ps", "-aq", "--filter", f"id={app}").stdout.strip())

    # A wrong encryption key must stop the service, not corrupt anything.
    key.write_text(base64.b64encode(os.urandom(32)).decode())
    r = sh(*compose, "run", "--rm", "-T", "--no-deps", "main", ok=False)
    check("main refuses to start with a different key", r.returncode != 0 and "does not match" in r.stdout + r.stderr, r.stdout + r.stderr)


try:
    main()
finally:
    for container in sh("docker", "ps", "-aq", "--filter", f"network={PROJECT}_apps", "--filter", "label=ailytik.app", ok=False).stdout.split():
        sh("docker", "rm", "-f", container, ok=False)
    sh("docker", "rm", "-f", CUSTOMER_DB, ok=False)
    sh(*compose, "down", "-v", "--remove-orphans", ok=False)
    shutil.rmtree(tmp, ignore_errors=True)
print(f"\n{len(failures)} failed" if failures else "\nAll checks passed")
sys.exit(bool(failures))
