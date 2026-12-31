import logging
import os

import psycopg
import pytest

from ailytik import cli
from ailytik.vault import LocalKeyVault, VaultError

SECRET = "S3cret-never-shown"


@pytest.fixture
def warehouse(owner, urls):
    """A real login on the test server, standing in for a customer's database."""
    owner.execute("DROP ROLE IF EXISTS customer")
    owner.execute(f"CREATE ROLE customer LOGIN PASSWORD '{SECRET}'")
    info = psycopg.conninfo.conninfo_to_dict(urls["owner"])
    yield {"host": info["host"], "port": int(info.get("port") or 5432), "database": info["dbname"],
           "user": "customer", "password": SECRET, "sslmode": "disable"}
    owner.execute("DROP ROLE customer")


@pytest.fixture
def ok_connection(monkeypatch):
    monkeypatch.setattr("ailytik.execution.postgres.test_connection", lambda c: None)


DETAILS = {"host": "db.internal", "database": "crm", "user": "reader", "password": SECRET}


def link(call, token, name="crm"):
    return call(token, "request_connection", name=name).json()["result"]["structuredContent"]["url"].split("#")[1]


def test_password_never_reaches_the_agent_or_logs(make_person, call, owner, vault, ok_connection, caplog):
    caplog.set_level(logging.DEBUG)
    p = make_person()
    agent = p.token()
    r = p.http.post("/api/connect", json={"token": link(call, agent), **DETAILS})
    assert r.status_code == 200 and r.json()["status"] == "connected"
    seen = r.text + call(agent, "list_sources").text + call(agent, "get_status").text + p.http.get("/api/audit").text
    assert '"connected"' in p.http.get("/api/sources").text
    for hidden in (SECRET, "db.internal"):
        assert hidden not in seen
    assert SECRET not in caplog.text
    row = owner.execute("SELECT id, sealed_credentials s FROM data_sources WHERE tenant_id = %s", (p.tenant_id,)).fetchone()
    assert SECRET.encode() not in bytes(row["s"])
    assert vault.open(p.tenant_id, f"data_source:{row['id']}", row["s"])["password"] == SECRET


def test_link_works_once(make_person, call, ok_connection):
    p = make_person()
    token = link(call, p.token())
    assert p.http.post("/api/connect", json={"token": token, **DETAILS}).status_code == 200
    r = p.http.post("/api/connect", json={"token": token, **DETAILS})
    assert r.json()["error"]["code"] == "link_invalid"


def test_link_expires_and_is_replaced(make_person, call, owner):
    p = make_person()
    first = link(call, p.token())
    second = link(call, p.token())
    assert p.http.post("/api/connect/describe", json={"token": first}).status_code == 404
    assert p.http.post("/api/connect/describe", json={"token": second}).status_code == 200
    owner.execute("UPDATE credential_links SET expires_at = now() WHERE tenant_id = %s", (p.tenant_id,))
    assert p.http.post("/api/connect/describe", json={"token": second}).status_code == 404


def test_link_needs_a_signed_in_person(client, make_person, call):
    token = link(call, make_person().token())
    assert client.post("/api/connect", json={"token": token, **DETAILS}).status_code == 401


def test_invalid_input_is_not_echoed(make_person):
    r = make_person().http.post("/api/connect", json={"token": "x", **DETAILS, "port": "abc"})
    assert r.status_code == 422 and SECRET not in r.text and r.json()["error"]["params"]["fields"] == ["port"]


def test_failed_connection_keeps_the_link(make_person, call):
    p = make_person()
    token = link(call, p.token())
    r = p.http.post("/api/connect", json={"token": token, **DETAILS, "host": "127.0.0.1", "port": 1})
    assert r.json()["error"]["code"] == "connection_failed" and SECRET not in r.text
    assert p.http.post("/api/connect/describe", json={"token": token}).status_code == 200


def test_real_connection_is_read_only(warehouse):
    from ailytik.execution import postgres

    postgres.test_connection(warehouse)
    with postgres.connect(warehouse) as conn, pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
        conn.execute("CREATE TEMP TABLE t AS SELECT 1; CREATE TABLE public.t (a int)")


def test_secret_is_bound_to_tenant_purpose_and_key():
    key = os.urandom(32)
    v = LocalKeyVault(key)
    sealed = v.seal("t1", "p", {"a": 1})
    assert LocalKeyVault(key).open("t1", "p", sealed) == {"a": 1}
    for opener, tenant, purpose in ((v, "t2", "p"), (v, "t1", "q"), (LocalKeyVault(os.urandom(32)), "t1", "p")):
        with pytest.raises(VaultError):
            opener.open(tenant, purpose, sealed)


def test_startup_refuses_a_different_key(db, owner):
    owner.execute("DELETE FROM system_settings")
    v = LocalKeyVault(os.urandom(32))
    cli.check_key(db, v)
    cli.check_key(db, v)
    with pytest.raises(SystemExit, match="does not match"):
        cli.check_key(db, LocalKeyVault(os.urandom(32)))
