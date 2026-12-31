"""MCP tools for the user's own agent.

There is deliberately no tool that approves anything or accepts a credential.
"""

from typing import Any

import anyio
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from starlette.requests import Request
from starlette.responses import JSONResponse

from .config import Settings
from .db import Database
from .errors import AppError
from .management import accounts, sources

INSTRUCTIONS = """ailytik turns databases into trusted datasets and data applications.
Never ask the user for a database password and never accept one in the chat. To connect a
database call request_connection and give the user the URL; they enter the credentials in
their browser. Then call list_sources until the source is connected."""


def build(db: Database, settings: Settings) -> MCPServer:
    server = MCPServer("ailytik", instructions=INSTRUCTIONS, version="0.1.0")

    def run(ctx: Context, fn, *args):
        who = ctx.request_context.request.scope["ailytik.identity"]
        try:
            return fn(who, *args)
        except AppError as e:
            return e.body()

    @server.tool()
    def get_status(ctx: Context) -> dict[str, Any]:
        """Show who this connection acts for and whether ailytik is ready."""
        return run(ctx, lambda who: {"status": "ok", "user": who.email, "role": who.role})

    @server.tool()
    def list_sources(ctx: Context) -> dict[str, Any]:
        """List data sources and whether each one is connected. Never includes hosts or credentials."""
        return run(ctx, lambda who: {"sources": [
            {"id": str(s["id"]), "name": s["name"], "type": s["type"], "status": s["status"]}
            for s in sources.list_sources(db, who)
        ]})

    @server.tool()
    def request_connection(ctx: Context, name: str, type: str = "postgres") -> dict[str, Any]:
        """Start connecting a database. Returns a one-time URL to give to the user, who signs in and
        enters the host and password there. Do not ask for these in the chat.

        name: a short label for the data source, such as "crm".
        type: only "postgres" is supported."""
        return run(ctx, lambda who: sources.request_connection(db, who, settings.public_url, name, type))

    return server


class BearerAuth:
    """Resolves the MCP token to a user and tenant before the MCP server sees the request."""

    def __init__(self, app, db: Database):
        self.app, self.db = app, db

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        scheme, _, token = Request(scope).headers.get("authorization", "").partition(" ")
        who = None
        if scheme.lower() == "bearer":
            who = await anyio.to_thread.run_sync(accounts.mcp_identity, self.db, token.strip())
        if not who:
            body = AppError(401, "invalid_token", "A valid MCP token is required.").body()
            return await JSONResponse(body, 401, {"WWW-Authenticate": "Bearer"})(scope, receive, send)
        scope["ailytik.identity"] = who
        await self.app(scope, receive, send)


def transport_security(settings: Settings) -> TransportSecuritySettings:
    host = settings.origin.split("://", 1)[1]
    return TransportSecuritySettings(allowed_hosts=[host], allowed_origins=[settings.origin])
