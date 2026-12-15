"""Apify and OpenRouter from the dashboard: who is connected, the login buttons, paste, disconnect.

The dashboard owns the browser side of the logins (state and PKCE verifier in an httpOnly
cookie, the redirects); this API registers the Apify client, builds the authorize URLs and
does the exchanges. See app/integrations.py.
"""

from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field, SecretStr

from app.errors import ApiError
from app.integrations import IntegrationError, Integrations, Provider, Status
from app.routers.admin import require_admin

router = APIRouter(prefix="/api/v1/integrations", dependencies=[Depends(require_admin)])

# Where each provider sends the browser back. http only for localhost.
CALLBACK_PATHS = {
    Provider.APIFY: "/api/integrations/apify/callback",
    Provider.OPENROUTER: "/api/integrations/openrouter/callback",
}
RedirectUri = Annotated[
    str,
    Field(
        max_length=300,
        pattern=(
            r"^(https://[^\s/?#@]+|http://(localhost|127\.0\.0\.1)(:\d+)?)"
            r"/api/integrations/(apify|openrouter)/callback$"
        ),
    ),
]
# PKCE (RFC 7636): S256 challenge, 43 base64url characters.
Challenge = Annotated[str, Field(min_length=43, max_length=43, pattern=r"^[A-Za-z0-9_-]+$")]
Verifier = Annotated[str, Field(min_length=43, max_length=128, pattern=r"^[A-Za-z0-9._~-]+$")]


class IntegrationOut(BaseModel):
    provider: Literal["apify", "openrouter"]
    connected: bool
    # login: the button; pasted: in the dashboard; env: the .env file; null: off.
    source: Literal["login", "pasted", "env"] | None
    label: str | None
    connected_at: datetime | None


class IntegrationsOut(BaseModel):
    apify: IntegrationOut
    openrouter: IntegrationOut


class LoginStartIn(BaseModel):
    redirect_uri: RedirectUri
    # Opaque, random, made and kept by the dashboard (cookie). Apify echoes it back.
    state: str = Field(min_length=16, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")
    code_challenge: Challenge


class LoginStartOut(BaseModel):
    authorize_url: str


class LoginExchangeIn(BaseModel):
    redirect_uri: RedirectUri
    code: SecretStr = Field(min_length=4, max_length=2048)
    code_verifier: Verifier


class KeyIn(BaseModel):
    key: SecretStr = Field(min_length=10, max_length=512)


def _keys(request: Request) -> Integrations:
    keys: Integrations = request.app.state.integrations
    return keys


KeysDep = Annotated[Integrations, Depends(_keys)]


def _out(status: Status) -> IntegrationOut:
    return IntegrationOut(
        provider=status.provider.value,
        connected=status.connected,
        source=status.source,
        label=status.label,
        connected_at=status.connected_at,
    )


def _check_path(provider: Provider, redirect_uri: str) -> None:
    if not redirect_uri.endswith(CALLBACK_PATHS[provider]):
        raise ApiError(422, "redirect_uri does not belong to this provider")


@router.get("")
async def list_integrations(keys: KeysDep) -> IntegrationsOut:
    return IntegrationsOut(
        apify=_out(keys.status(Provider.APIFY)),
        openrouter=_out(keys.status(Provider.OPENROUTER)),
    )


@router.post("/{provider}/login/start")
async def login_start(provider: Provider, body: LoginStartIn, keys: KeysDep) -> LoginStartOut:
    _check_path(provider, body.redirect_uri)
    try:
        if provider is Provider.APIFY:
            url = await keys.apify_authorize_url(body.redirect_uri, body.state, body.code_challenge)
        else:
            url = keys.openrouter_authorize_url(body.redirect_uri, body.code_challenge)
    except IntegrationError as exc:
        raise ApiError(502, str(exc)) from None
    return LoginStartOut(authorize_url=url)


@router.post("/{provider}/login/exchange")
async def login_exchange(
    provider: Provider, body: LoginExchangeIn, keys: KeysDep
) -> IntegrationOut:
    _check_path(provider, body.redirect_uri)
    code = body.code.get_secret_value()
    try:
        if provider is Provider.APIFY:
            status = await keys.apify_exchange(body.redirect_uri, code, body.code_verifier)
        else:
            status = await keys.openrouter_exchange(code, body.code_verifier)
    except IntegrationError as exc:
        raise ApiError(422, str(exc)) from None
    return _out(status)


@router.put("/{provider}/key")
async def paste_key(provider: Provider, body: KeyIn, keys: KeysDep) -> IntegrationOut:
    """Check a pasted key with the provider, then keep it (encrypted)."""
    try:
        status = await keys.paste(provider, body.key.get_secret_value().strip())
    except IntegrationError as exc:
        raise ApiError(422, str(exc)) from None
    return _out(status)


@router.delete("/{provider}")
async def disconnect(provider: Provider, keys: KeysDep) -> IntegrationOut:
    """Forget the dashboard key; the .env one, if any, takes over."""
    return _out(await keys.disconnect(provider))
