from contextlib import asynccontextmanager
from typing import Any, Literal

import httpx

from fastmcp import FastMCP, Context

from pydantic import ValidationError

from http_mcp_gateway.auth.oauth import OAuthTokenProvider
from http_mcp_gateway.config import Settings, get_settings

from http_mcp_gateway.http.executor import HTTPExecutor

from http_mcp_gateway.models import (
    AuthConfig,
    AuthMode,
    HTTPExecutionRequest,
    HTTPMethod,
)

from http_mcp_gateway.responses.store import (
    ResponseStore,
    ResponseNotFoundError,
)


def create_server(settings: Settings | None = None) -> FastMCP:
    """Create and configure the HTTP MCP Gateway."""

    config = settings or get_settings()

    @asynccontextmanager
    async def app_lifespan(server):
        """Initialize shared application services."""

        config.response_storage_path.mkdir(
            parents=True,
            exist_ok=True,
        )

        store = ResponseStore(
            storage_path=config.response_storage_path,
            chunk_size_bytes=config.response_chunk_size_bytes,
        )

        # Remove previously expired response files.
        store.cleanup_expired(
            config.response_retention_hours
        )

        async with httpx.AsyncClient(
            timeout=httpx.Timeout(config.http_timeout),
            limits=httpx.Limits(
                max_connections=20,
                max_keepalive_connections=10,
            ),
        ) as client:

            oauth_provider = OAuthTokenProvider(client)

            executor = HTTPExecutor(
                client=client,
                settings=config,
                response_store=store,
                oauth_provider=oauth_provider,
            )

            yield {
                "executor": executor,
                "response_store": store,
            }

    mcp = FastMCP(
        name=config.app_name,
        instructions=(
            "A reusable HTTP API execution server. "
            "Supports unauthenticated requests, Bearer tokens, "
            "OAuth2 Client Credentials, large response storage, "
            "JSON normalization, and chunk-based response retrieval."
        ),
        lifespan=app_lifespan,
    )

    @mcp.tool
    async def execute_http_request(
        ctx: Context,
        url: str,
        method: HTTPMethod = "GET",
        headers: dict[str, str] | None = None,
        body: Any | None = None,
        timeout: float | None = None,
        auth_mode: AuthMode = "none",
        bearer_token: str | None = None,
        token_url: str | None = None,
        client_id: str | None = None,
        client_secret: str | None = None,
        scope: str | None = None,
        normalize_json: bool = True,
    ) -> dict[str, Any]:
        """
        Execute an authenticated or unauthenticated HTTP request.

        Large responses are stored on disk and returned through
        a response ID instead of being returned inline.

        Supported authentication:
        - none
        - bearer
        - client_credentials
        """

        try:
            auth = AuthConfig(
                mode=auth_mode,
                bearer_token=bearer_token,
                token_url=token_url,
                client_id=client_id,
                client_secret=client_secret,
                scope=scope,
            )

            request = HTTPExecutionRequest(
                url=url,
                method=method,
                headers=headers or {},
                body=body,
                timeout=timeout,
                auth=auth,
                normalize_json=normalize_json,
            )

        except ValidationError as exc:
            return {
                "error": "Invalid HTTP request configuration.",
                "details": exc.errors(
                    include_input=False
                ),
            }

        executor: HTTPExecutor = (
            ctx.lifespan_context["executor"]
        )

        result = await executor.execute(request)

        return result.model_dump(mode="json")

    @mcp.tool
    async def get_response_metadata(
        ctx: Context,
        response_id: str,
    ) -> dict[str, Any]:
        """
        Retrieve metadata about a previously stored HTTP response.
        """

        store: ResponseStore = (
            ctx.lifespan_context["response_store"]
        )

        try:
            metadata = store.get_metadata(response_id)

        except ResponseNotFoundError as exc:
            return {"error": str(exc)}

        return metadata.model_dump(mode="json")

    @mcp.tool
    async def get_response_chunk(
        ctx: Context,
        response_id: str,
        offset: int = 0,
        chunk_size_bytes: int | None = None,
    ) -> dict[str, Any]:
        """
        Retrieve a portion of a stored HTTP response.

        Data is Base64 encoded to preserve the exact response bytes.
        Use next_offset to retrieve the following chunk.
        """

        store: ResponseStore = (
            ctx.lifespan_context["response_store"]
        )

        try:
            chunk = store.get_chunk(
                response_id=response_id,
                offset=offset,
                chunk_size_bytes=chunk_size_bytes,
            )

        except ResponseNotFoundError as exc:
            return {"error": str(exc)}

        except ValueError as exc:
            return {"error": str(exc)}

        return chunk.model_dump(mode="json")

    return mcp


mcp = create_server()


def main() -> None:
    """Start the MCP server using configured transport."""

    settings = get_settings()

    if settings.mcp_transport == "stdio":

        mcp.run()

    elif settings.mcp_transport == "streamable-http":

        mcp.run(
            transport="streamable-http",
            host=settings.mcp_host,
            port=settings.mcp_port,
        )


if __name__ == "__main__":
    main()