from conftest import ORIGIN, PASSWORD


def code(r):
    return r.json()["error"]["code"]


def test_signed_out(client):
    for path in ("me", "sources", "tokens", "users", "audit", "jobs"):
        assert client.get(f"/api/{path}").status_code == 401, path


def test_wrong_password_and_unknown_user_look_the_same(client, make_person):
    p = make_person()
    a = client.post("/api/login", json={"email": p.email, "password": "wrong"})
    b = client.post("/api/login", json={"email": "nobody@example.com", "password": "wrong"})
    assert a.status_code == b.status_code == 401 and a.json() == b.json()


def test_locks_after_repeated_failures(client, make_person):
    p = make_person()
    for _ in range(10):
        client.post("/api/login", json={"email": p.email, "password": "wrong"})
    assert code(client.post("/api/login", json={"email": p.email, "password": PASSWORD})) == "too_many_attempts"


def test_logout_ends_the_session(make_person):
    p = make_person()
    cookie = p.http.cookies["ailytik_session"]
    p.http.post("/api/logout")
    p.http.cookies.set("ailytik_session", cookie)
    assert p.http.get("/api/me").status_code == 401


def test_other_origins_cannot_post(make_person):
    p = make_person()
    for origin in ("https://evil.example", "null", ""):
        r = p.http.post("/api/tokens", json={"name": "x"}, headers={"origin": origin})
        assert (r.status_code, code(r)) == (403, "wrong_origin")


def test_members_cannot_administer(make_person, call):
    admin = make_person()
    member = make_person(admin.tenant_id, "member")
    assert member.http.get("/api/sources").status_code == 200
    for r in (member.http.get("/api/users"), member.http.get("/api/audit"),
              member.http.post("/api/sample", json={"action": "deploy"}),
              member.http.post("/api/users", json={"email": "a@b.c", "password": PASSWORD, "role": "admin"})):
        assert (r.status_code, code(r)) == (403, "admin_required")
    url = call(member.token(), "request_connection", name="crm").json()["result"]["structuredContent"]["url"]
    assert code(member.http.post("/api/connect/describe", json={"token": url.split("#")[1]})) == "admin_required"


def test_admin_creates_a_user_who_can_sign_in(client, make_person):
    admin = make_person()
    body = {"email": "New.User." + admin.email, "password": PASSWORD}
    assert admin.http.post("/api/users", json=body).status_code == 200
    assert code(admin.http.post("/api/users", json=body)) == "email_taken"
    assert client.post("/api/login", json=body).status_code == 200


def test_mcp_needs_a_live_token(client, make_person, call, owner):
    headers = {"accept": "application/json, text/event-stream"}
    for auth in ({}, {"authorization": "Bearer ailk_nope"}, {"authorization": "Basic x"}):
        assert client.post("/mcp/", json={}, headers=headers | auth).status_code == 401
    p = make_person()
    created = p.http.post("/api/tokens", json={"name": "x"}).json()
    assert p.email in call(created["token"], "get_status").text
    live = {"authorization": f"Bearer {created['token']}"}
    owner.execute("UPDATE mcp_tokens SET expires_at = now() WHERE id = %s", (created["id"],))
    assert client.post("/mcp/", json={}, headers=headers | live).status_code == 401
    revoked = p.http.post("/api/tokens", json={"name": "y"}).json()
    p.http.delete(f"/api/tokens/{revoked['id']}")
    live = {"authorization": f"Bearer {revoked['token']}"}
    assert client.post("/mcp/", json={}, headers=headers | live).status_code == 401


def test_a_session_cookie_does_not_open_mcp(make_person):
    assert make_person().http.post("/mcp/", json={}).status_code == 401


def test_agents_have_no_tool_to_approve_or_deploy(client, make_person):
    r = client.post("/mcp/", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                    headers={"authorization": f"Bearer {make_person().token()}", "mcp-protocol-version": "2025-06-18",
                             "accept": "application/json, text/event-stream"})
    assert {t["name"] for t in r.json()["result"]["tools"]} == {"get_status", "list_sources", "request_connection"}


def test_security_headers(client):
    assert ORIGIN == "http://testserver"
    assert "frame-ancestors 'none'" in client.get("/healthz").headers["content-security-policy"]
