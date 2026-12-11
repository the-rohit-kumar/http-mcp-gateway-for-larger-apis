import asyncio
import hashlib
import math
import time

from dataclasses import dataclass

import httpx

from http_mcp_gateway.models import AuthConfig


class OAuthError(Exception):
    """Raised when OAuth token acquisition fails."""


@dataclass(frozen=True)
class CachedToken:
    access_token: str
    token_type: str
    expires_at: float


class OAuthTokenProvider:
    """Acquires and caches OAuth2 client-credentials tokens."""

    def __init__(
        self,
        client: httpx.AsyncClient,
        safety_margin_seconds: int = 30,
    ):
        self.client = client
        self.safety_margin_seconds = safety_margin_seconds

        self._cache: dict[tuple, CachedToken] = {}
        self._lock = asyncio.Lock()

    def _cache_key(self, auth: AuthConfig) -> tuple:

        secret = auth.client_secret.get_secret_value()

        secret_hash = hashlib.sha256(
            secret.encode("utf-8")
        ).hexdigest()

        return (
            str(auth.token_url),
            auth.client_id,
            auth.scope,
            secret_hash,
        )

    async def _get_token(
        self,
        auth: AuthConfig,
        force_refresh: bool = False,
    ) -> CachedToken:

        if auth.mode != "client_credentials":
            raise OAuthError(
                "OAuth provider requires client_credentials authentication."
            )

        key = self._cache_key(auth)

        async with self._lock:

            cached = self._cache.get(key)

            if (
                not force_refresh
                and cached is not None
                and cached.expires_at
                > time.monotonic() + self.safety_margin_seconds
            ):
                return cached

            form_data = {
                "grant_type": "client_credentials"
            }

            if auth.scope:
                form_data["scope"] = auth.scope

            try:
                response = await self.client.post(
                    str(auth.token_url),
                    data=form_data,
                    auth=httpx.BasicAuth(
                        auth.client_id,
                        auth.client_secret.get_secret_value(),
                    ),
                    headers={
                        "Accept": "application/json",
                    },
                )

                response.raise_for_status()

            except httpx.HTTPError as exc:

                status = (
                    exc.response.status_code
                    if isinstance(exc, httpx.HTTPStatusError)
                    else None
                )

                message = (
                    f"OAuth token endpoint returned HTTP {status}."
                    if status is not None
                    else "Unable to reach OAuth token endpoint."
                )

                raise OAuthError(message) from None

            try:
                token_data = response.json()

            except ValueError:
                raise OAuthError(
                    "OAuth token endpoint returned invalid JSON."
                ) from None

            if not isinstance(token_data, dict):
                raise OAuthError(
                    "OAuth token endpoint returned an invalid response."
                )

            access_token = token_data.get("access_token")

            if (
                not isinstance(access_token, str)
                or not access_token.strip()
            ):
                raise OAuthError(
                    "OAuth response does not contain a valid access_token."
                )

            token_type = token_data.get(
                "token_type",
                "Bearer",
            )

            if (
                not isinstance(token_type, str)
                or not token_type.strip()
                or any(char.isspace() for char in token_type.strip())
            ):
                raise OAuthError(
                    "OAuth response contains an invalid token_type."
                )

            expires_in = token_data.get("expires_in")

            now = time.monotonic()

            if expires_in is None:
                expires_at = now

            else:
                try:
                    expires_in = float(expires_in)

                except (ValueError, TypeError):
                    raise OAuthError(
                        "OAuth response contains an invalid expires_in value."
                    ) from None

                if not math.isfinite(expires_in) or expires_in <= 0:
                    raise OAuthError(
                        "OAuth token has an invalid expiration period."
                    )

                expires_at = now + expires_in

            result = CachedToken(
                access_token=access_token,
                token_type=token_type,
                expires_at=expires_at,
            )

            # Do not cache tokens when the server does not
            # provide an expiration period.
            if expires_in is not None:
                self._cache[key] = result

            return result

    async def get_access_token(
        self,
        auth: AuthConfig,
        force_refresh: bool = False,
    ) -> str:

        token = await self._get_token(
            auth,
            force_refresh,
        )

        return token.access_token

    async def get_authorization_header(
        self,
        auth: AuthConfig,
        force_refresh: bool = False,
    ) -> str:

        token = await self._get_token(
            auth,
            force_refresh,
        )

        return f"{token.token_type} {token.access_token}"