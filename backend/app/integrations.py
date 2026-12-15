"""Apify and OpenRouter keys: from the .env or connected from the dashboard, live.

A key connected in the dashboard (its login button, or pasted there) is stored encrypted and
wins over the .env one. Connecting or disconnecting takes effect at once, without a restart:
everything that calls Apify or OpenRouter asks this object for the current client.

The two logins (docs/integrations.md):
- Apify: OAuth 2.0 with PKCE. Apify registers a public client on request (RFC 7591), one per
  return address; the access token is short-lived and renewed with the refresh token.
- OpenRouter: its PKCE flow returns a regular API key that belongs to the owner's account.

The dashboard keeps the state and the PKCE verifier in an httpOnly cookie and sends the
verifier with the code; this side never sees the browser. Plaintext keys only exist in memory.
"""

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any
from urllib.parse import urlencode

import httpx
from sqlalchemy import delete, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.apify import ApifyClient, ApifyError
from app.config import Settings
from app.db import utcnow
from app.models import Integration, OAuthClient
from app.openrouter import OpenRouterClient, OpenRouterError
from app.ops import OpsLevel, OpsSource, record
from app.tokens import TokenCipher, TokenDecryptError

logger = logging.getLogger(__name__)

APIFY_AUTHORIZE_URL = "https://console.apify.com/authorize/oauth"
APIFY_TOKEN_URL = "https://console-backend.apify.com/oauth/apps/token"  # noqa: S105 (URL)
APIFY_REGISTER_URL = "https://console-backend.apify.com/oauth/apps"
APIFY_SCOPE = "full_api_access"
OPENROUTER_AUTHORIZE_URL = "https://openrouter.ai/auth"
OPENROUTER_EXCHANGE_URL = "https://openrouter.ai/api/v1/auth/keys"
TIMEOUT = httpx.Timeout(20.0, connect=10.0)
# Renew the Apify token a little before it expires, not on the first 401.
REFRESH_MARGIN = timedelta(minutes=2)


class Provider(StrEnum):
    APIFY = "apify"
    OPENROUTER = "openrouter"


class IntegrationError(Exception):
    """A login or a key the provider refused. The message is safe to show."""


def _cipher(settings: Settings, provider: Provider) -> TokenCipher:
    # Its own associated data: a blob of one provider never decrypts as another's.
    aad = f"insta-watcher/integration/{provider.value}/v1".encode()
    return TokenCipher(settings.encryption_key.get_secret_value(), aad)


@dataclass(frozen=True)
class Status:
    provider: Provider
    connected: bool
    source: str | None  # "login", "pasted", "env" or None
    label: str | None
    connected_at: datetime | None


class ApifyLoginToken:
    """The token of the "Connect with Apify" login: renewed before it expires, and once more
    if Apify answers 401 anyway. A renewal is saved, so a restart keeps it."""

    def __init__(
        self,
        owner: "Integrations",
        access: str,
        refresh: str | None,
        expires_at: datetime | None,
        client_id: str,
    ) -> None:
        self._owner = owner
        self._access = access
        self._refresh = refresh
        self._expires_at = expires_at
        self._client_id = client_id
        self._lock = asyncio.Lock()

    async def token(self) -> str:
        if self._expires_at is not None and utcnow() >= self._expires_at - REFRESH_MARGIN:
            await self.refresh()
        return self._access

    async def refresh(self) -> bool:
        if self._refresh is None:
            return False
        stale = self._access
        async with self._lock:
            if self._access != stale:  # another call already renewed it
                return True
            try:
                tokens = await self._owner.apify_token_request(
                    {
                        "grant_type": "refresh_token",
                        "refresh_token": self._refresh,
                        "client_id": self._client_id,
                    }
                )
            except IntegrationError as exc:
                await self._owner.note_error(Provider.APIFY, f"token renewal failed: {exc}")
                return False
            self._access = tokens.access
            self._refresh = tokens.refresh or self._refresh
            self._expires_at = tokens.expires_at
            await self._owner.save_renewal(self._access, self._refresh, self._expires_at)
            return True


@dataclass(frozen=True)
class _Tokens:
    access: str
    refresh: str | None
    expires_at: datetime | None


class Integrations:
    def __init__(
        self,
        http: httpx.AsyncClient,
        settings: Settings,
        sf: async_sessionmaker[AsyncSession],
    ) -> None:
        self._http = http
        self._settings = settings
        self._sf = sf
        self._clients: dict[Provider, ApifyClient | OpenRouterClient | None] = {}
        self._status: dict[Provider, Status] = {}

    # ---- the live clients ----------------------------------------------------------------

    @property
    def apify(self) -> ApifyClient | None:
        client = self._clients.get(Provider.APIFY)
        return client if isinstance(client, ApifyClient) else None

    @property
    def openrouter(self) -> OpenRouterClient | None:
        client = self._clients.get(Provider.OPENROUTER)
        return client if isinstance(client, OpenRouterClient) else None

    def status(self, provider: Provider) -> Status:
        return self._status.get(provider) or Status(provider, False, None, None, None)

    async def load(self) -> None:
        """Build both clients from what is stored, falling back to the .env."""
        try:
            async with self._sf() as session:
                rows = {row.provider: row for row in await session.scalars(select(Integration))}
        except SQLAlchemyError:
            # A database not migrated yet: the .env keys still work, the app still starts.
            logger.warning("integration keys not loaded from the database; using the .env")
            rows = {}
        for provider in Provider:
            row = rows.get(provider.value)
            if row is not None:
                try:
                    self._use_row(provider, row)
                    continue
                except TokenDecryptError:
                    await self.note_error(
                        provider, "stored key does not decrypt with ENCRYPTION_KEY: connect again"
                    )
            self._use_env(provider)

    def _use_env(self, provider: Provider) -> None:
        secret = (
            self._settings.apify_token
            if provider is Provider.APIFY
            else self._settings.openrouter_api_key
        )
        if secret is None:
            self._clients[provider] = None
            self._status[provider] = Status(provider, False, None, None, None)
            return
        value = secret.get_secret_value()
        self._clients[provider] = (
            ApifyClient(self._http, value)
            if provider is Provider.APIFY
            else OpenRouterClient(self._http, value)
        )
        self._status[provider] = Status(provider, True, "env", None, None)

    def _use_row(self, provider: Provider, row: Integration) -> None:
        cipher = _cipher(self._settings, provider)
        secret = cipher.decrypt(row.secret_encrypted)
        if provider is Provider.OPENROUTER:
            self._clients[provider] = OpenRouterClient(self._http, secret)
        elif row.method == "login" and row.client_id:
            refresh = cipher.decrypt(row.refresh_encrypted) if row.refresh_encrypted else None
            source = ApifyLoginToken(self, secret, refresh, row.expires_at, row.client_id)
            self._clients[provider] = ApifyClient(self._http, source)
        else:
            self._clients[provider] = ApifyClient(self._http, secret)
        self._status[provider] = Status(provider, True, row.method, row.label, row.connected_at)

    async def _store(
        self,
        provider: Provider,
        method: str,
        secret: str,
        label: str | None,
        tokens: _Tokens | None = None,
        client_id: str | None = None,
    ) -> Status:
        cipher = _cipher(self._settings, provider)
        async with self._sf() as session, session.begin():
            row = await session.get(Integration, provider.value)
            if row is None:
                row = Integration(provider=provider.value)
                session.add(row)
            row.secret_encrypted = cipher.encrypt(secret)
            row.refresh_encrypted = (
                cipher.encrypt(tokens.refresh) if tokens and tokens.refresh else None
            )
            row.expires_at = tokens.expires_at if tokens else None
            row.client_id = client_id
            row.method = method
            row.label = label
            row.connected_at = utcnow()
            record(
                session, OpsSource.SYSTEM, OpsLevel.INFO, f"{provider.value} connected ({method})"
            )
        async with self._sf() as session:
            stored = await session.get(Integration, provider.value)
            assert stored is not None  # noqa: S101
            self._use_row(provider, stored)
        return self.status(provider)

    async def save_renewal(
        self, access: str, refresh: str | None, expires_at: datetime | None
    ) -> None:
        cipher = _cipher(self._settings, Provider.APIFY)
        async with self._sf() as session, session.begin():
            row = await session.get(Integration, Provider.APIFY.value)
            if row is None:  # disconnected meanwhile
                return
            row.secret_encrypted = cipher.encrypt(access)
            row.refresh_encrypted = cipher.encrypt(refresh) if refresh else None
            row.expires_at = expires_at

    async def note_error(self, provider: Provider, message: str) -> None:
        async with self._sf() as session, session.begin():
            record(session, OpsSource.SYSTEM, OpsLevel.ERROR, f"{provider.value}: {message}")

    async def disconnect(self, provider: Provider) -> Status:
        """Forget the dashboard key. The .env one, if any, takes over."""
        async with self._sf() as session, session.begin():
            await session.execute(delete(Integration).where(Integration.provider == provider.value))
            record(session, OpsSource.SYSTEM, OpsLevel.INFO, f"{provider.value} disconnected")
        self._use_env(provider)
        return self.status(provider)

    # ---- a pasted key --------------------------------------------------------------------

    async def paste(self, provider: Provider, key: str) -> Status:
        """Check the key with the provider, then store it."""
        try:
            if provider is Provider.APIFY:
                label = await ApifyClient(self._http, key).me()
            else:
                label = await OpenRouterClient(self._http, key).key_label()
        except (ApifyError, OpenRouterError) as exc:
            raise IntegrationError(f"the key was refused ({exc})") from None
        return await self._store(provider, "pasted", key, label or None)

    # ---- Apify login ---------------------------------------------------------------------

    async def _apify_client_id(self, redirect_uri: str) -> str:
        async with self._sf() as session:
            row = await session.get(OAuthClient, (Provider.APIFY.value, redirect_uri))
        if row is not None:
            return row.client_id
        body = await self._post_json(
            APIFY_REGISTER_URL,
            {
                "client_name": "insta-watcher",
                "redirect_uris": [redirect_uri],
                "grant_types": ["authorization_code", "refresh_token"],
                "response_types": ["code"],
                "token_endpoint_auth_method": "none",
                "scope": APIFY_SCOPE,
            },
            "Apify",
        )
        client_id = body.get("client_id")
        if not isinstance(client_id, str) or not client_id:
            raise IntegrationError("Apify did not register the app")
        async with self._sf() as session, session.begin():
            session.add(
                OAuthClient(
                    provider=Provider.APIFY.value,
                    redirect_uri=redirect_uri,
                    client_id=client_id[:128],
                    created_at=utcnow(),
                )
            )
        return client_id

    async def apify_authorize_url(self, redirect_uri: str, state: str, challenge: str) -> str:
        client_id = await self._apify_client_id(redirect_uri)
        query = urlencode(
            {
                "response_type": "code",
                "client_id": client_id,
                "redirect_uri": redirect_uri,
                "scope": APIFY_SCOPE,
                "state": state,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
            }
        )
        return f"{APIFY_AUTHORIZE_URL}?{query}"

    async def apify_token_request(self, form: dict[str, str]) -> _Tokens:
        try:
            response = await self._http.post(APIFY_TOKEN_URL, data=form, timeout=TIMEOUT)
        except httpx.HTTPError as exc:
            raise IntegrationError(f"Apify unreachable ({type(exc).__name__})") from None
        body = _json(response)
        if response.status_code >= 400 or not isinstance(body.get("access_token"), str):
            raise IntegrationError(f"Apify refused the login ({_oauth_error(response, body)})")
        expires_in = body.get("expires_in")
        return _Tokens(
            access=body["access_token"],
            refresh=body["refresh_token"] if isinstance(body.get("refresh_token"), str) else None,
            expires_at=(
                utcnow() + timedelta(seconds=int(expires_in))
                if isinstance(expires_in, int | float) and expires_in > 0
                else None
            ),
        )

    async def apify_exchange(self, redirect_uri: str, code: str, verifier: str) -> Status:
        client_id = await self._apify_client_id(redirect_uri)
        tokens = await self.apify_token_request(
            {
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": redirect_uri,
                "client_id": client_id,
                "code_verifier": verifier,
            }
        )
        try:
            label = await ApifyClient(self._http, tokens.access).me()
        except ApifyError as exc:
            raise IntegrationError(f"the Apify login does not reach the API ({exc})") from None
        return await self._store(
            Provider.APIFY, "login", tokens.access, label or None, tokens, client_id
        )

    # ---- OpenRouter login ----------------------------------------------------------------

    @staticmethod
    def openrouter_authorize_url(callback_url: str, challenge: str) -> str:
        query = urlencode(
            {
                "callback_url": callback_url,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
            }
        )
        return f"{OPENROUTER_AUTHORIZE_URL}?{query}"

    async def openrouter_exchange(self, code: str, verifier: str) -> Status:
        body = await self._post_json(
            OPENROUTER_EXCHANGE_URL,
            {"code": code, "code_verifier": verifier, "code_challenge_method": "S256"},
            "OpenRouter",
        )
        key = body.get("key")
        if not isinstance(key, str) or not key:
            raise IntegrationError("OpenRouter answered without a key")
        try:
            label = await OpenRouterClient(self._http, key).key_label()
        except OpenRouterError:
            label = ""
        return await self._store(Provider.OPENROUTER, "login", key, label or None)

    # ---- plumbing --------------------------------------------------------------------------

    async def _post_json(self, url: str, payload: dict[str, Any], name: str) -> dict[str, Any]:
        try:
            response = await self._http.post(url, json=payload, timeout=TIMEOUT)
        except httpx.HTTPError as exc:
            raise IntegrationError(f"{name} unreachable ({type(exc).__name__})") from None
        body = _json(response)
        if response.status_code >= 400:
            raise IntegrationError(f"{name} refused ({_oauth_error(response, body)})")
        return body


def _json(response: httpx.Response) -> dict[str, Any]:
    try:
        body = response.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


def _oauth_error(response: httpx.Response, body: dict[str, Any]) -> str:
    """Status and the provider's own short error text. Never echoes a token."""
    error = body.get("error")
    if isinstance(error, dict):
        error = error.get("message") or error.get("code")
    text = str(body.get("error_description") or error or "")[:160]
    return f"HTTP {response.status_code}" + (f": {text}" if text else "")
