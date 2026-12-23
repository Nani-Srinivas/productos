"""Run all four MCP servers over streamable HTTP (production-style transport): `python -m app.mcp_servers.standalone`.
Each server is mounted at /<server_name>/mcp and authenticates bearer tokens whose audience is that server."""
from __future__ import annotations

import contextlib
import os

import uvicorn
from starlette.applications import Starlette
from starlette.routing import Mount

from . import customer_data, engineering, market_intelligence, product_analytics

SERVERS = {"customer_data": customer_data.mcp, "product_analytics": product_analytics.mcp,
           "engineering": engineering.mcp, "market_intelligence": market_intelligence.mcp}


def build_app() -> Starlette:
    apps = {name: srv.streamable_http_app() for name, srv in SERVERS.items()}

    @contextlib.asynccontextmanager
    async def lifespan(_: Starlette):
        async with contextlib.AsyncExitStack() as stack:
            for srv in SERVERS.values():
                await stack.enter_async_context(srv.session_manager.run())
            yield

    return Starlette(routes=[Mount(f"/{n}", app=a) for n, a in apps.items()], lifespan=lifespan)


app = build_app()

if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=int(os.getenv("MCP_PORT", "9000")))
