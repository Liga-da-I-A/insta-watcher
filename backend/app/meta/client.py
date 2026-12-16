"""Async client for the Instagram Graph API. Token in the Authorization header.

Two kinds of Meta app, told apart by the token (docs/meta-setup.md):

- Instagram Login (apps created before late 2026): tokens start with "IG", host
  graph.instagram.com, "me" is the professional account.
- Unified Login (every new app): a Business Integration System User token ("EAA..."), host
  graph.facebook.com, "me" is the system user. The account id comes from
  /me/assigned_instagram_accounts, and every "me/..." path is sent to "{account id}/..." instead.

Every failure surfaces as NotSent, AmbiguousFailure or ConfirmedRejection (app.meta.errors).
"""

import hashlib
from dataclasses import dataclass
from typing import Any

import httpx

from app.meta.errors import (
    AmbiguousFailure,
    ConfirmedRejection,
    NotSent,
    RejectionKind,
    classify_error_response,
)

GRAPH_HOST = "https://graph.instagram.com"
UNIFIED_GRAPH_HOST = "https://graph.facebook.com"
# Unified Login (Facebook Login for Business with a configuration id instead of scopes).
UNIFIED_AUTHORIZE_URL = "https://www.facebook.com/dialog/oauth"
# Instagram Login (OAuth). The authorize page is opened by the browser; the code is exchanged
# here, server side, because the exchange carries the Instagram app secret.
OAUTH_AUTHORIZE_URL = "https://www.instagram.com/oauth/authorize"
OAUTH_TOKEN_URL = "https://api.instagram.com/oauth/access_token"  # noqa: S105 (URL, not a secret)
# instagram_business_basic is required by Meta. Insights is optional for the app but asked
# here so the insights page works; an app without it in its use case fails the authorize page,
# and the docs say to add it (docs/meta-setup.md).
OAUTH_SCOPES = (
    "instagram_business_basic",
    "instagram_business_manage_comments",
    "instagram_business_manage_messages",
    "instagram_business_manage_insights",
    "instagram_business_content_publish",
)
# Webhook fields the account is subscribed to. messaging_postbacks carries the tap on a
# postback button (the follow gate), and is delivered only if both the app and the account
# are subscribed to it.
SUBSCRIBED_FIELDS = "comments,messages,messaging_postbacks"
DEFAULT_TIMEOUT = httpx.Timeout(20.0, connect=5.0)


@dataclass(frozen=True)
class LinkButton:
    title: str
    url: str


@dataclass(frozen=True)
class PostbackButton:
    """A button that sends us an event when tapped, instead of opening a link."""

    title: str
    payload: str


Button = LinkButton | PostbackButton


@dataclass(frozen=True)
class QuickReply:
    """A tappable option under a text message. The tap comes back as a message with this
    payload in message.quick_reply.payload."""

    title: str
    payload: str


@dataclass(frozen=True)
class RefreshedToken:
    access_token: str
    expires_in_seconds: int


def is_unified_token(token: str) -> bool:
    """Instagram Login tokens start with "IG". Anything else is a Unified Login token."""
    return not token.startswith("IG")


def _token_key(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class MetaClient:
    def __init__(
        self, http: httpx.AsyncClient, api_version: str, unified_api_version: str = "v27.0"
    ) -> None:
        self._http = http
        self._version = api_version
        self._unified_version = unified_api_version
        # Unified Login: token hash -> (account id, username), learned once per token.
        self._unified_accounts: dict[str, tuple[str, str]] = {}

    async def _unified_account(self, token: str) -> tuple[str, str]:
        key = _token_key(token)
        cached = self._unified_accounts.get(key)
        if cached is not None:
            return cached
        body = await self._request(
            "GET",
            "me/assigned_instagram_accounts",
            token,
            params={"fields": "id,username"},
            resolve_me=False,
        )
        rows = [r for r in body.get("data") or [] if isinstance(r, dict) and r.get("id")]
        if not rows:
            # The login configuration has no Instagram account among its assets.
            raise ConfirmedRejection(
                RejectionKind.PERMANENT,
                http_status=200,
                code=None,
                subcode=None,
                message="the token has no Instagram account assigned: add the account as an "
                "asset of the login configuration (with the business_management permission) "
                "and generate the token again",
            )
        account = (str(rows[0]["id"]), str(rows[0].get("username") or ""))
        self._unified_accounts[key] = account
        return account

    async def _request(
        self,
        method: str,
        path: str,
        token: str,
        *,
        json: dict[str, Any] | None = None,
        params: dict[str, str] | None = None,
        versioned: bool = True,
        auth_header: bool = True,
        resolve_me: bool = True,
        unified_host: bool = False,
    ) -> dict[str, Any]:
        if unified_host:
            host, version = UNIFIED_GRAPH_HOST, self._unified_version
        elif auth_header and is_unified_token(token):
            host, version = UNIFIED_GRAPH_HOST, self._unified_version
            if resolve_me and (path == "me" or path.startswith("me/")):
                account_id, _ = await self._unified_account(token)
                path = account_id + path[2:]
            if params and "fields" in params:
                # graph.facebook.com names the account id "id"; "user_id" is Instagram Login.
                fields = ["id" if f == "user_id" else f for f in params["fields"].split(",")]
                params = {**params, "fields": ",".join(dict.fromkeys(fields))}
        else:
            host, version = GRAPH_HOST, self._version
        url = f"{host}/{version}/{path}" if versioned else f"{host}/{path}"
        headers = {"Authorization": f"Bearer {token}"} if auth_header else {}
        try:
            response = await self._http.request(
                method, url, json=json, params=params, headers=headers, timeout=DEFAULT_TIMEOUT
            )
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout) as exc:
            raise NotSent(f"connection failed: {type(exc).__name__}") from None
        except httpx.HTTPError as exc:
            # The request may have been written to the socket. Do not guess.
            raise AmbiguousFailure(f"transport error after send: {type(exc).__name__}") from None
        try:
            body: Any = response.json()
        except ValueError:
            body = None
        if not response.is_success:
            raise classify_error_response(response.status_code, body)
        if not isinstance(body, dict):
            raise AmbiguousFailure(f"http {response.status_code} with a non-JSON body")
        return body

    async def me(self, token: str) -> dict[str, Any]:
        """{"user_id", "username"} of the professional account the token serves."""
        if is_unified_token(token):
            self._unified_accounts.pop(_token_key(token), None)  # always ask Meta here
            account_id, username = await self._unified_account(token)
            return {"user_id": account_id, "username": username}
        return await self._request(
            "GET", "me", token, params={"fields": "user_id,username,account_type"}
        )

    @staticmethod
    def _message(text: str, button: Button | None) -> dict[str, Any]:
        if button is None:
            return {"text": text}
        wire: dict[str, str]
        if isinstance(button, PostbackButton):
            wire = {"type": "postback", "title": button.title, "payload": button.payload}
        else:
            wire = {"type": "web_url", "url": button.url, "title": button.title}
        return {
            "attachment": {
                "type": "template",
                "payload": {"template_type": "button", "text": text, "buttons": [wire]},
            }
        }

    async def _send(self, token: str, recipient: dict[str, str], message: dict[str, Any]) -> str:
        body = await self._request(
            "POST", "me/messages", token, json={"recipient": recipient, "message": message}
        )
        message_id = body.get("message_id")
        if not isinstance(message_id, str) or not message_id:
            raise AmbiguousFailure("2xx response without message_id")
        return message_id

    async def send_private_reply(
        self, token: str, comment_id: str, text: str, button: Button | None = None
    ) -> str:
        """Send the one private reply allowed for this comment. Returns Meta's message id."""
        return await self._send(token, {"comment_id": comment_id}, self._message(text, button))

    async def send_message(
        self,
        token: str,
        recipient_id: str,
        text: str,
        button: Button | None = None,
        quick_replies: list[QuickReply] | None = None,
    ) -> str:
        """Message someone who wrote to us first, by user id. Only valid inside the 24 h window."""
        message = self._message(text, button)
        if quick_replies:
            message["quick_replies"] = [
                {"content_type": "text", "title": q.title, "payload": q.payload}
                for q in quick_replies
            ]
        return await self._send(token, {"id": recipient_id}, message)

    async def get_profile(self, token: str, user_id: str, fields: str) -> dict[str, Any]:
        """User Profile API. Meta only answers for people who have messaged the account."""
        return await self._request("GET", user_id, token, params={"fields": fields})

    async def reply_to_comment(self, token: str, comment_id: str, text: str) -> str:
        body = await self._request("POST", f"{comment_id}/replies", token, json={"message": text})
        reply_id = body.get("id")
        if not isinstance(reply_id, str) or not reply_id:
            raise AmbiguousFailure("2xx response without reply id")
        return reply_id

    async def list_media(self, token: str, limit: int = 10) -> list[dict[str, Any]]:
        fields = "id,timestamp,permalink,caption,media_type,media_url,thumbnail_url"
        params = {"fields": fields, "limit": str(limit)}
        body = await self._request("GET", "me/media", token, params=params)
        return list(body.get("data", []))

    async def list_comments(
        self, token: str, media_id: str, *, limit: int = 50, after: str | None = None
    ) -> tuple[list[dict[str, Any]], str | None]:
        params = {"fields": "id,text,timestamp,from,replies{from}", "limit": str(limit)}
        if after:
            params["after"] = after
        body = await self._request("GET", f"{media_id}/comments", token, params=params)
        cursor = body.get("paging", {}).get("cursors", {}).get("after")
        has_next = bool(body.get("paging", {}).get("next"))
        return list(body.get("data", [])), (cursor if has_next else None)

    # ---- content publishing ------------------------------------------------------------
    # Two steps: a container (Meta downloads the media from a public URL), then media_publish.
    # Only media_publish makes the post appear, so only it is treated as a send.

    async def create_container(self, token: str, fields: dict[str, str]) -> str:
        body = await self._request("POST", "me/media", token, json=fields)
        container_id = body.get("id")
        if not isinstance(container_id, str) or not container_id:
            raise AmbiguousFailure("2xx response without container id")
        return container_id

    async def container_status(self, token: str, container_id: str) -> tuple[str, str]:
        """(status_code, status): FINISHED, IN_PROGRESS, ERROR, EXPIRED or PUBLISHED."""
        body = await self._request(
            "GET", container_id, token, params={"fields": "status_code,status"}
        )
        return str(body.get("status_code") or ""), str(body.get("status") or "")

    async def publish_container(self, token: str, container_id: str) -> str:
        body = await self._request(
            "POST", "me/media_publish", token, json={"creation_id": container_id}
        )
        media_id = body.get("id")
        if not isinstance(media_id, str) or not media_id:
            raise AmbiguousFailure("2xx response without media id")
        return media_id

    async def publishing_limit(self, token: str) -> tuple[int, int] | None:
        """(posts published in the last 24 h, quota). None if Meta does not say."""
        body = await self._request(
            "GET",
            "me/content_publishing_limit",
            token,
            params={"fields": "quota_usage,config"},
        )
        data = body.get("data")
        row = data[0] if isinstance(data, list) and data else body
        usage = row.get("quota_usage") if isinstance(row, dict) else None
        config = row.get("config") if isinstance(row, dict) else None
        total = config.get("quota_total") if isinstance(config, dict) else None
        if isinstance(usage, int) and isinstance(total, int):
            return usage, total
        return None

    async def get(self, token: str, path: str, params: dict[str, str]) -> dict[str, Any]:
        """Read-only GET for the insights sync, which builds its own fields and metrics."""
        return await self._request("GET", path, token, params=params)

    async def list_media_page(
        self, token: str, fields: str, *, limit: int = 50, after: str | None = None
    ) -> tuple[list[dict[str, Any]], str | None]:
        params = {"fields": fields, "limit": str(limit)}
        if after:
            params["after"] = after
        body = await self._request("GET", "me/media", token, params=params)
        cursor = body.get("paging", {}).get("cursors", {}).get("after")
        has_next = bool(body.get("paging", {}).get("next"))
        return list(body.get("data", [])), (cursor if has_next else None)

    async def subscribe(self, token: str, fields: str) -> dict[str, Any]:
        return await self._request(
            "POST", "me/subscribed_apps", token, params={"subscribed_fields": fields}
        )

    async def exchange_code(
        self, app_id: str, app_secret: str, redirect_uri: str, code: str
    ) -> str:
        """Authorization code -> short-lived token (valid 1 h). The code works once, for 1 h."""
        try:
            response = await self._http.post(
                OAUTH_TOKEN_URL,
                data={
                    "client_id": app_id,
                    "client_secret": app_secret,
                    "grant_type": "authorization_code",
                    "redirect_uri": redirect_uri,
                    "code": code,
                },
                timeout=DEFAULT_TIMEOUT,
            )
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout) as exc:
            raise NotSent(f"connection failed: {type(exc).__name__}") from None
        except httpx.HTTPError as exc:
            raise AmbiguousFailure(f"transport error after send: {type(exc).__name__}") from None
        try:
            body: Any = response.json()
        except ValueError:
            body = None
        if not response.is_success:
            # This host answers {"error_type", "code", "error_message"}, not the Graph envelope.
            if isinstance(body, dict) and "error_message" in body and "error" not in body:
                body = {"error": {"message": body.get("error_message"), "code": body.get("code")}}
            raise classify_error_response(response.status_code, body)
        # Meta has answered both {"access_token": ...} and {"data": [{"access_token": ...}]}.
        if isinstance(body, dict) and isinstance(body.get("data"), list) and body["data"]:
            body = body["data"][0]
        token = body.get("access_token") if isinstance(body, dict) else None
        if not isinstance(token, str) or not token:
            raise AmbiguousFailure("code exchange without access_token")
        return token

    async def exchange_unified_code(
        self, app_id: str, app_secret: str, redirect_uri: str, code: str
    ) -> tuple[str, int | None]:
        """Unified Login: code -> Business Integration System User token, and its lifetime in
        seconds (None when the configuration says it never expires). No refresh exists."""
        body = await self._request(
            "GET",
            "oauth/access_token",
            "",
            params={
                "client_id": app_id,
                "client_secret": app_secret,
                "redirect_uri": redirect_uri,
                "code": code,
            },
            auth_header=False,
            unified_host=True,
        )
        token = body.get("access_token")
        if not isinstance(token, str) or not token:
            raise AmbiguousFailure("code exchange without access_token")
        expires_in = body.get("expires_in")
        return token, (expires_in if isinstance(expires_in, int) and expires_in > 0 else None)

    async def exchange_long_lived(self, app_secret: str, short_token: str) -> RefreshedToken:
        """Short-lived token -> long-lived token (60 days). Server side only: carries the secret."""
        body = await self._request(
            "GET",
            "access_token",
            short_token,
            params={
                "grant_type": "ig_exchange_token",
                "client_secret": app_secret,
                "access_token": short_token,
            },
            versioned=False,
            auth_header=False,
        )
        new_token = body.get("access_token")
        expires_in = body.get("expires_in")
        if not isinstance(new_token, str) or not isinstance(expires_in, int):
            raise AmbiguousFailure("exchange response without access_token/expires_in")
        return RefreshedToken(access_token=new_token, expires_in_seconds=expires_in)

    async def refresh_token(self, token: str) -> RefreshedToken:
        # This endpoint only takes the token in the query string. It is never logged:
        # httpx logs are off and our errors never carry URLs.
        body = await self._request(
            "GET",
            "refresh_access_token",
            token,
            params={"grant_type": "ig_refresh_token", "access_token": token},
            versioned=False,
            auth_header=False,
        )
        new_token = body.get("access_token")
        expires_in = body.get("expires_in")
        if not isinstance(new_token, str) or not isinstance(expires_in, int):
            raise AmbiguousFailure("refresh response without access_token/expires_in")
        return RefreshedToken(access_token=new_token, expires_in_seconds=expires_in)
