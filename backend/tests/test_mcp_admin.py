"""The dashboard's MCP page: the address and, on request, the token, with a trace."""

import secrets

import httpx
from sqlalchemy import select

from app.config import Settings
from app.factory import create_app
from app.models import OpsEvent
from tests.conftest import strong_secrets


async def test_mcp_off_without_token(client: httpx.AsyncClient, settings: Settings) -> None:
    client.headers["authorization"] = f"Bearer {settings.api_admin_token.get_secret_value()}"
    info = await client.get("/api/v1/mcp")
    assert info.status_code == 200
    assert info.json() == {"enabled": False, "url": None}
    assert (await client.post("/api/v1/mcp/token")).status_code == 409


async def test_mcp_token_needs_admin(client: httpx.AsyncClient) -> None:
    assert (await client.get("/api/v1/mcp")).status_code == 401
    assert (await client.post("/api/v1/mcp/token")).status_code == 401


async def test_mcp_token_revealed_with_trace(database_url: str) -> None:
    mcp = secrets.token_hex(32)
    settings = Settings(  # type: ignore[call-arg]
        _env_file=None,
        database_url=database_url,
        public_url="https://insta.exemplo.com.br",
        mcp_token=mcp,
        background_tasks_enabled=False,
        **strong_secrets(),
    )
    application = create_app(settings)
    async with application.router.lifespan_context(application):
        transport = httpx.ASGITransport(app=application)
        auth = {"authorization": f"Bearer {settings.api_admin_token.get_secret_value()}"}
        async with httpx.AsyncClient(transport=transport, base_url="http://t", headers=auth) as c:
            info = (await c.get("/api/v1/mcp")).json()
            assert info == {"enabled": True, "url": "https://insta.exemplo.com.br/mcp"}
            response = await c.post("/api/v1/mcp/token")
            assert response.status_code == 200
            assert response.json() == {"token": mcp}
            assert response.headers["cache-control"] == "no-store"
            assert (await c.get("/api/v1/mcp/token")).status_code == 405
        async with application.state.session_factory() as session:
            events = (await session.scalars(select(OpsEvent.message))).all()
    assert "MCP token shown in the dashboard" in events
    assert not any(mcp in e for e in events)
