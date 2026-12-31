"""Two tenants must never see each other's data."""

import psycopg
import pytest

from ailytik.db import Database

TENANT_TABLES = {"memberships", "mcp_tokens", "data_sources", "credential_links", "audit_log", "jobs"}


def fill(person, call):
    call(person.token(), "request_connection", name="crm")
    assert person.http.post("/api/sample", json={"action": "deploy"}).status_code == 200


def test_every_table_with_a_tenant_is_protected(owner):
    rows = owner.execute(
        """SELECT c.relname, c.relrowsecurity FROM pg_class c JOIN pg_attribute a ON a.attrelid = c.oid
           WHERE a.attname = 'tenant_id' AND c.relkind = 'r' AND c.relnamespace = 'public'::regnamespace"""
    ).fetchall()
    # sessions is looked up by token hash before the tenant is known.
    assert {r["relname"] for r in rows} == TENANT_TABLES | {"sessions"}
    assert all(r["relrowsecurity"] for r in rows if r["relname"] != "sessions")


def test_database_hides_other_tenants(db, two, call):
    a, b = two
    fill(a, call), fill(b, call)
    for table in TENANT_TABLES:
        with db.tx(a.tenant_id) as conn:
            seen = {r["tenant_id"] for r in conn.execute(f"SELECT tenant_id FROM {table}")}
        assert seen == {a.tenant_id}, table
        with db.tx() as conn:
            assert conn.execute(f"SELECT count(*) AS n FROM {table}").fetchone()["n"] == 0, table


def test_cannot_write_into_another_tenant(db, two):
    a, b = two
    with pytest.raises(psycopg.errors.InsufficientPrivilege), db.tx(a.tenant_id) as conn:
        conn.execute("INSERT INTO jobs (tenant_id, app_id, action, revision) VALUES (%s, gen_random_uuid(), 'stop', '')",
                     (b.tenant_id,))


def test_api_and_mcp_show_only_own_tenant(two, call):
    a, b = two
    fill(a, call)
    for path in ("sources", "jobs", "tokens"):
        assert a.http.get(f"/api/{path}").json() and b.http.get(f"/api/{path}").json() == [], path
    assert [u["email"] for u in b.http.get("/api/users").json()] == [b.email]
    assert "crm" not in call(b.token(), "list_sources").text


def test_cannot_use_or_revoke_across_tenants(two, call):
    a, b = two
    token_id = a.http.post("/api/tokens", json={"name": "x"}).json()["id"]
    assert b.http.delete(f"/api/tokens/{token_id}").status_code == 404
    url = call(a.token(), "request_connection", name="crm").json()["result"]["structuredContent"]["url"]
    r = b.http.post("/api/connect/describe", json={"token": url.split("#")[1]})
    assert r.json()["error"]["code"] == "link_invalid"


def test_app_role_cannot_rewrite_history(db, two):
    a, _ = two
    for statement in ("UPDATE audit_log SET action = 'x'", "DELETE FROM audit_log", "UPDATE jobs SET status = 'succeeded'"):
        with pytest.raises(psycopg.errors.InsufficientPrivilege), db.tx(a.tenant_id) as conn:
            conn.execute(statement)


def test_deployer_role_reaches_only_jobs(deployer_conn):
    deployer_conn.execute("SELECT * FROM jobs")
    for statement in ("SELECT * FROM data_sources", "SELECT * FROM users", "SELECT * FROM identities",
                      "UPDATE jobs SET action = 'x'", "INSERT INTO jobs DEFAULT VALUES", "DELETE FROM jobs"):
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            deployer_conn.execute(statement)


def test_refuses_a_role_that_bypasses_isolation(urls):
    d = Database(urls["owner"])
    try:
        with pytest.raises(SystemExit, match="bypass"):
            d.open()
    finally:
        d.close()
