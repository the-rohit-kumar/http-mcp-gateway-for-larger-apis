import base64
import json

import httpx

from http_mcp_gateway.auth.oauth import (
    OAuthError,
    OAuthTokenProvider,
)

from http_mcp_gateway.config import Settings

from http_mcp_gateway.models import (
    HTTPExecutionRequest,
    HTTPExecutionResult,
)

from http_mcp_gateway.responses.store import (
    ResponseStore,
    ResponseTooLargeError,
)


class HTTPExecutionError(Exception):
    """Raised when HTTP execution cannot be completed."""


class HTTPExecutor:

    def __init__(
        self,
        client: httpx.AsyncClient,
        settings: Settings,
        response_store: ResponseStore,
        oauth_provider: OAuthTokenProvider | None = None,
    ):

        self.client = client
        self.settings = settings
        self.response_store = response_store

        self.oauth_provider = (
            oauth_provider
            or OAuthTokenProvider(client)
        )

    @staticmethod
    def _prepare_body(request: HTTPExecutionRequest):

        body = request.body

        if body is None:
            return None

        if isinstance(body, bytes):
            return body

        if isinstance(body, str):
            return body.encode("utf-8")

        try:

            return json.dumps(
                body,
                separators=(",", ":"),
                ensure_ascii=False,
            ).encode("utf-8")

        except (TypeError, ValueError):

            raise HTTPExecutionError(
                "Request body cannot be serialized."
            ) from None

    async def _prepare_headers(
        self,
        request: HTTPExecutionRequest,
    ) -> dict[str, str]:

        headers = dict(request.headers)

        if not any(
            name.lower() == "user-agent"
            for name in headers
        ):
            headers["User-Agent"] = "http-mcp-gateway"

        if request.body is not None and not any(
            name.lower() == "content-type"
            for name in headers
        ):

            if isinstance(request.body, bytes):
                headers["Content-Type"] = (
                    "application/octet-stream"
                )

            else:
                headers["Content-Type"] = (
                    "application/json"
                )

        auth = request.auth

        if auth.mode == "none":
            return headers

        # Remove any previous Authorization header.
        headers = {
            name: value
            for name, value in headers.items()
            if name.lower() != "authorization"
        }

        if auth.mode == "bearer":

            token = auth.bearer_token.get_secret_value().strip()

            if token.lower().startswith("bearer "):
                headers["Authorization"] = token

            else:
                headers["Authorization"] = (
                    f"Bearer {token}"
                )

        elif auth.mode == "client_credentials":

            try:

                headers["Authorization"] = (
                    await self.oauth_provider.get_authorization_header(
                        auth
                    )
                )

            except OAuthError:

                raise HTTPExecutionError(
                    "OAuth authentication failed. "
                    "Check the OAuth configuration and authorization server."
                ) from None

        return headers

    @staticmethod
    def _process_response(
        raw_content: bytes,
        normalize_json: bool,
    ) -> tuple[bytes, bool, str, bool]:

        """
        Returns:
            output_bytes,
            valid_json,
            json_type,
            is_utf8
        """

        try:
            text = raw_content.decode("utf-8")

        except UnicodeDecodeError:

            return (
                raw_content,
                False,
                "unknown",
                False,
            )

        try:
            parsed = json.loads(text)

        except (json.JSONDecodeError, ValueError):

            return (
                raw_content,
                False,
                "unknown",
                True,
            )

        json_type = type(parsed).__name__

        output = raw_content

        if normalize_json:

            # Handle repeatedly JSON-encoded string responses.
            for _ in range(20):

                if not isinstance(parsed, str):
                    break

                try:
                    parsed = json.loads(parsed)

                except (json.JSONDecodeError, ValueError):
                    break

            json_type = type(parsed).__name__

            output = json.dumps(
                parsed,
                separators=(",", ":"),
                ensure_ascii=False,
            ).encode("utf-8")

        return (
            output,
            True,
            json_type,
            True,
        )

    async def execute(
        self,
        request: HTTPExecutionRequest,
    ) -> HTTPExecutionResult:

        headers = await self._prepare_headers(request)

        body = self._prepare_body(request)

        timeout = (
            request.timeout
            or self.settings.http_timeout
        )

        max_size_bytes = (
            self.settings.max_response_size_mb
            * 1024
            * 1024
        )

        try:

            async with self.client.stream(
                method=request.method,
                url=str(request.url),
                headers=headers,
                content=body,
                timeout=timeout,
                follow_redirects=True,
            ) as response:

                metadata = await self.response_store.save_stream(
                    response.aiter_bytes(),
                    http_status=response.status_code,
                    content_type=response.headers.get(
                        "content-type"
                    ),
                    max_size_bytes=max_size_bytes,
                )

        except ResponseTooLargeError as exc:

            raise HTTPExecutionError(
                str(exc)
            ) from None

        except httpx.TimeoutException:

            raise HTTPExecutionError(
                f"HTTP request timed out after {timeout} seconds."
            ) from None

        except httpx.RequestError as exc:

            raise HTTPExecutionError(
                f"HTTP request failed: {type(exc).__name__}."
            ) from None

        except OSError:

            raise HTTPExecutionError(
                "Unable to store the HTTP response."
            ) from None

        # Read the complete response from local storage.
        raw_content = self.response_store.read_all(
            metadata.response_id
        )

        # Normalize JSON when possible.
        output, valid_json, json_type, is_utf8 = (
            self._process_response(
                raw_content,
                request.normalize_json,
            )
        )

        # Update the stored file with the final response.
        metadata = self.response_store.replace_content(
            metadata.response_id,
            output,
            valid_json=valid_json,
            json_type=json_type,
        )

        # Determine whether the response can be returned inline.
        inline_limit = int(
            self.settings.inline_response_limit_mb
            * 1024
            * 1024
        )

        inline_body = None
        body_encoding = None

        if len(output) <= inline_limit:

            if is_utf8:

                inline_body = output.decode("utf-8")
                body_encoding = "utf-8"

            else:

                inline_body = base64.b64encode(
                    output
                ).decode("ascii")

                body_encoding = "base64"

        if inline_body is None:

            message = (
                f"HTTP {metadata.http_status}. "
                f"Complete response stored. "
                f"Use response ID {metadata.response_id} "
                f"to retrieve it."
            )

        else:

            message = (
                f"HTTP request completed with status "
                f"{metadata.http_status}."
            )

        return HTTPExecutionResult(
            metadata=metadata,
            body=inline_body,
            body_encoding=body_encoding,
            message=message,
        )