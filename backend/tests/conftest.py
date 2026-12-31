import base64
import os
import uuid

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg.rows import dict_row

from ailytik.config import Settings
from ailytik.db import Database, migrate
from ailytik.management.accounts import add_user
from ailytik.vault import LocalKeyVault
from ailytik.web import create_app

ORIGIN = "http://testserver"
PASSWORD = "correct horse battery"


@pytest.fixture(scope="session")
def server_url(tmp_path_factory):
    """AILYTIK_TEST_DATABASE_URL, or a temporary PostgreSQL started for this run."""
    if url := os.environ.get("AILYTIK_TEST_DATABASE_URL"):
        yield url
        return
    import pixeltable_pgserver

    server = pixeltable_pgserver.get_server(tmp_path_factory.mktemp("pg"), cleanup_mode="stop")
    yield server.get_uri()
    server.cleanup()


@pytest.fixture(scope="session")
def urls(server_url):
    name = "ailytik_test_" + uuid.uuid4().hex[:8]
    with psycopg.connect(server_url, autocommit=True) as conn:
        conn.execute(f"CREATE DATABASE {name}")
    owner = psycopg.conninfo.make_conninfo(server_url, dbname=name)
    migrate(owner, {"ailytik_app": "app-pw", "ailytik_deployer": "deployer-pw"})
    make = psycopg.conninfo.make_conninfo
    yield {
        "owner": owner,
        "app": make(owner, user="ailytik_app", password="app-pw"),
        "deployer": make(owner, user="ailytik_deployer", password="deployer-pw"),
    }
    with psycopg.connect(server_url, autocommit=True) as conn:
        conn.execute(f"DROP DATABASE {name} WITH (FORCE)")


@pytest.fixture
def owner(urls):
    with psycopg.connect(urls["owner"], autocommit=True, row_factory=dict_row) as conn:
        yield conn


@pytest.fixture
def deployer_conn(urls):
    with psycopg.connect(urls["deployer"], autocommit=True, row_factory=dict_row) as conn:
        yield conn


@pytest.fixture
def db(urls):
    d = Database(urls["app"])
    d.open()
    yield d
    d.close()


@pytest.fixture
def vault():
    return LocalKeyVault(os.urandom(32))


@pytest.fixture
def app(db, vault):
    return create_app(Settings("", "", public_url=ORIGIN, mode="web", static_dir="/nonexistent"), db, vault)


@pytest.fixture
def client(app):
    with TestClient(app, headers={"origin": ORIGIN}) as c:
        yield c


class Person:
    def __init__(self, app, tenant_id, email):
        self.tenant_id, self.email = tenant_id, email
        self.http = TestClient(app, headers={"origin": ORIGIN})
        assert self.http.post("/api/login", json={"email": email, "password": PASSWORD}).status_code == 200

    def token(self, name="agent"):
        return self.http.post("/api/tokens", json={"name": name}).json()["token"]


@pytest.fixture
def make_person(client, app, owner):
    """Each call without a tenant creates a new one."""

    def make(tenant_id=None, role="admin"):
        tenant_id = tenant_id or owner.execute("INSERT INTO tenants (name) VALUES ('T') RETURNING id").fetchone()["id"]
        email = f"{uuid.uuid4().hex[:10]}@example.com"
        add_user(owner, tenant_id, email, "", PASSWORD, role)
        return Person(app, tenant_id, email)

    return make


@pytest.fixture
def two(make_person):
    return make_person(), make_person()


@pytest.fixture
def call(client):
    """Call an MCP tool over HTTP, as an agent does."""

    def _call(token, tool, **arguments):
        r = client.post(
            "/mcp",
            headers={"authorization": f"Bearer {token}", "accept": "application/json, text/event-stream",
                     "mcp-protocol-version": "2025-06-18"},
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool, "arguments": arguments}},
        )
        assert r.status_code == 200, r.text
        return r

    return _call
