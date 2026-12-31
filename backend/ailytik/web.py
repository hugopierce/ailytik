import os
from contextlib import asynccontextmanager
from typing import Annotated, Literal
from uuid import UUID

from fastapi import Depends, FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, SecretStr

from . import mcp_server, worker
from .config import Settings
from .db import Database
from .errors import AppError
from .management import accounts, jobs, sources
from .management.accounts import Identity
from .vault import Vault

COOKIE = "ailytik_session"
SECURITY_HEADERS = {
    "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
}


class McpPath:
    """Serve /mcp itself instead of redirecting to /mcp/, which some agents do not follow."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["path"] == "/mcp":
            scope = scope | {"path": "/mcp/", "raw_path": b"/mcp/"}
        await self.app(scope, receive, send)


class Login(BaseModel):
    email: str = Field(max_length=320)
    password: SecretStr = Field(max_length=1024)


class NewToken(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    days: int = Field(default=90, ge=1, le=365)


class NewUser(BaseModel):
    email: str = Field(max_length=320)
    name: str = Field(default="", max_length=200)
    password: SecretStr = Field(max_length=1024)
    role: Literal["admin", "member"] = "member"


class LinkToken(BaseModel):
    token: SecretStr = Field(max_length=200)


class Credentials(LinkToken):
    host: str = Field(min_length=1, max_length=255, pattern=r"^[^/,\s]+$")
    port: int = Field(default=5432, ge=1, le=65535)
    database: str = Field(min_length=1, max_length=200)
    user: str = Field(min_length=1, max_length=200)
    password: SecretStr = Field(max_length=1024)
    sslmode: Literal["disable", "prefer", "require", "verify-full"] = "prefer"


class SampleAction(BaseModel):
    action: Literal["deploy", "stop"]


def create_app(settings: Settings, db: Database, vault: Vault) -> FastAPI:
    mcp = mcp_server.build(db, settings)
    mcp_app = mcp.streamable_http_app(
        streamable_http_path="/", stateless_http=True, json_response=True,
        transport_security=mcp_server.transport_security(settings),
    )

    @asynccontextmanager
    async def lifespan(_app):
        async with mcp.session_manager.run():
            stop = worker.start(db) if settings.mode == "all" else None
            try:
                yield
            finally:
                if stop:
                    stop()

    app = FastAPI(title="ailytik", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    @app.exception_handler(AppError)
    def app_error(_request, e: AppError):
        return JSONResponse(e.body(), e.status)

    @app.exception_handler(RequestValidationError)
    def invalid(_request, e: RequestValidationError):
        # FastAPI's default echoes the submitted values, which can be passwords.
        fields = [".".join(str(p) for p in err["loc"][1:]) for err in e.errors()]
        return JSONResponse(AppError(422, "invalid_input", "Check the values you entered.", fields=fields).body(), 422)

    @app.middleware("http")
    async def guard(request: Request, call_next):
        path = request.url.path
        if path.startswith("/api/") and request.method not in ("GET", "HEAD"):
            if request.headers.get("origin") != settings.origin:
                e = AppError(403, "wrong_origin", "Open ailytik at its configured address.", expected=settings.origin)
                return JSONResponse(e.body(), e.status)
        response = await call_next(request)
        response.headers.update(SECURITY_HEADERS)
        if path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    def signed_in(request: Request) -> Identity:
        return accounts.session_identity(db, request.cookies.get(COOKIE))

    Who = Annotated[Identity, Depends(signed_in)]

    @app.get("/healthz")
    def healthz():
        with db.tx() as conn:
            conn.execute("SELECT 1")
        return {"status": "ok"}

    @app.post("/api/login")
    def login(body: Login, response: Response):
        token = accounts.login(db, body.email, body.password.get_secret_value())
        response.set_cookie(COOKIE, token, max_age=accounts.SESSION_HOURS * 3600, httponly=True,
                            samesite="strict", secure=settings.secure_cookies)
        return {"status": "ok"}

    @app.post("/api/logout")
    def logout(request: Request, response: Response):
        accounts.logout(db, request.cookies.get(COOKIE))
        response.delete_cookie(COOKIE)
        return {"status": "ok"}

    @app.get("/api/me")
    def me(who: Who):
        return {"email": who.email, "name": who.name, "role": who.role, "mcp_url": f"{settings.public_url}/mcp"}

    @app.get("/api/tokens")
    def tokens(who: Who):
        return accounts.list_mcp_tokens(db, who)

    @app.post("/api/tokens")
    def new_token(who: Who, body: NewToken):
        return accounts.create_mcp_token(db, who, body.name, body.days)

    @app.delete("/api/tokens/{token_id}")
    def revoke_token(who: Who, token_id: UUID):
        accounts.revoke_mcp_token(db, who, token_id)
        return {"status": "ok"}

    @app.get("/api/users")
    def users(who: Who):
        return accounts.list_users(db, who)

    @app.post("/api/users")
    def new_user(who: Who, body: NewUser):
        return accounts.create_user(db, who, body.email, body.name, body.password.get_secret_value(), body.role)

    @app.get("/api/audit")
    def audit_log(who: Who):
        return accounts.list_audit(db, who)

    @app.get("/api/sources")
    def list_sources(who: Who):
        return sources.list_sources(db, who)

    @app.post("/api/connect/describe")
    def describe(who: Who, body: LinkToken):
        return sources.describe_link(db, who, body.token.get_secret_value())

    @app.post("/api/connect")
    def connect(who: Who, body: Credentials):
        credentials = body.model_dump(exclude={"token", "password"}) | {"password": body.password.get_secret_value()}
        return sources.submit_credentials(db, vault, who, body.token.get_secret_value(), credentials)

    @app.get("/api/jobs")
    def list_jobs(who: Who):
        return jobs.list_jobs(db, who)

    @app.post("/api/sample")
    def sample(who: Who, body: SampleAction):
        return jobs.request_sample(db, who, body.action)

    app.mount("/mcp", mcp_server.BearerAuth(mcp_app, db))
    app.add_middleware(McpPath)

    if os.path.isdir(settings.static_dir):
        app.mount("/assets", StaticFiles(directory=f"{settings.static_dir}/assets"))

        @app.get("/")
        @app.get("/connect")
        def page():
            return FileResponse(f"{settings.static_dir}/index.html", headers={"Cache-Control": "no-cache"})

    return app
