import base64
import hashlib

import httpx
import pytest
import respx

from http_mcp_gateway.auth.oauth import OAuthTokenProvider
from http_mcp_gateway.config import Settings
from http_mcp_gateway.http.executor import (
    HTTPExecutor,
    HTTPExecutionError,
)
from http_mcp_gateway.models import (
    AuthConfig,
    HTTPExecutionRequest,
)
from http_mcp_gateway.responses.store import ResponseStore


API_URL = "https://api.example.com/business-partners"
TOKEN_URL = "https://auth.example.com/oauth/token"


def make_executor(
    tmp_path,
    client,
    inline_limit=1.0,
    max_size=10,
):
    settings = Settings(
        http_timeout=60,
        max_response_size_mb=max_size,
        inline_response_limit_mb=inline_limit,
    )

    store = ResponseStore(
        tmp_path,
        chunk_size_bytes=64,
    )

    oauth = OAuthTokenProvider(client)

    executor = HTTPExecutor(
        client=client,
        settings=settings,
        response_store=store,
        oauth_provider=oauth,
    )

    return executor, store


@pytest.mark.asyncio
async def test_small_json_response(tmp_path):
    original = b'{ "ok": true, "count": 2 }'

    with respx.mock() as router:
        router.get(API_URL).mock(
            return_value=httpx.Response(
                200,
                content=original,
                headers={"Content-Type": "application/json"},
            )
        )

        async with httpx.AsyncClient() as client:
            executor, store = make_executor(tmp_path, client)

            result = await executor.execute(
                HTTPExecutionRequest(url=API_URL)
            )

            expected = b'{"ok":true,"count":2}'

            assert result.body == expected.decode("utf-8")
            assert result.metadata.http_status == 200
            assert result.metadata.valid_json is True
            assert result.metadata.json_type == "dict"

            assert result.metadata.raw_sha256 == (
                hashlib.sha256(original).hexdigest()
            )

            assert result.metadata.raw_response_size_bytes == len(original)

            assert store.read_all(
                result.metadata.response_id
            ) == expected


@pytest.mark.asyncio
async def test_bearer_authentication(tmp_path):
    with respx.mock() as router:
        route = router.get(API_URL).mock(
            return_value=httpx.Response(
                200,
                json={"authenticated": True},
            )
        )

        async with httpx.AsyncClient() as client:
            executor, _ = make_executor(tmp_path, client)

            request = HTTPExecutionRequest(
                url=API_URL,
                auth=AuthConfig(
                    mode="bearer",
                    bearer_token="sample-access-token",
                ),
            )

            result = await executor.execute(request)

            assert result.metadata.http_status == 200

            sent_request = route.calls[0].request

            assert sent_request.headers["Authorization"] == (
                "Bearer sample-access-token"
            )


@pytest.mark.asyncio
async def test_client_credentials_authentication(tmp_path):
    with respx.mock() as router:
        router.post(TOKEN_URL).mock(
            return_value=httpx.Response(
                200,
                json={
                    "access_token": "oauth-access-token",
                    "token_type": "Bearer",
                    "expires_in": 3600,
                },
            )
        )

        api_route = router.get(API_URL).mock(
            return_value=httpx.Response(
                200,
                json={"authenticated": True},
            )
        )

        async with httpx.AsyncClient() as client:
            executor, _ = make_executor(tmp_path, client)

            request = HTTPExecutionRequest(
                url=API_URL,
                auth=AuthConfig(
                    mode="client_credentials",
                    token_url=TOKEN_URL,
                    client_id="test-client",
                    client_secret="test-secret",
                ),
            )

            result = await executor.execute(request)

            assert result.metadata.http_status == 200

            sent_request = api_route.calls[0].request

            assert sent_request.headers["Authorization"] == (
                "Bearer oauth-access-token"
            )


@pytest.mark.asyncio
async def test_large_response_is_stored_and_retrievable(tmp_path):
    original = b'{"data":"' + b'a' * 1024 + b'"}'

    with respx.mock() as router:
        router.get(API_URL).mock(
            return_value=httpx.Response(
                200,
                content=original,
                headers={"Content-Type": "application/json"},
            )
        )

        async with httpx.AsyncClient() as client:
            executor, store = make_executor(
                tmp_path,
                client,
                inline_limit=0.0001,
            )

            result = await executor.execute(
                HTTPExecutionRequest(url=API_URL)
            )

            assert result.body is None
            assert result.metadata.response_id is not None
            assert result.metadata.stored is True

            retrieved = bytearray()
            offset = 0

            while True:
                chunk = store.get_chunk(
                    result.metadata.response_id,
                    offset=offset,
                )

                retrieved.extend(
                    base64.b64decode(chunk.data_base64)
                )

                offset = chunk.next_offset

                if chunk.is_complete:
                    break

            assert bytes(retrieved) == original

            assert hashlib.sha256(
                retrieved
            ).hexdigest() == result.metadata.normalized_sha256


@pytest.mark.asyncio
async def test_http_error_response_is_preserved(tmp_path):
    with respx.mock() as router:
        router.get(API_URL).mock(
            return_value=httpx.Response(
                404,
                json={"error": "not found"},
            )
        )

        async with httpx.AsyncClient() as client:
            executor, _ = make_executor(tmp_path, client)

            result = await executor.execute(
                HTTPExecutionRequest(url=API_URL)
            )

            assert result.metadata.http_status == 404
            assert result.body == '{"error":"not found"}'


@pytest.mark.asyncio
async def test_http_response_size_limit(tmp_path):
    with respx.mock() as router:
        router.get(API_URL).mock(
            return_value=httpx.Response(
                200,
                content=b"x" * (1024 * 1024 + 1),
            )
        )

        async with httpx.AsyncClient() as client:
            executor, _ = make_executor(
                tmp_path,
                client,
                max_size=1,
            )

            with pytest.raises(HTTPExecutionError):
                await executor.execute(
                    HTTPExecutionRequest(url=API_URL)
                )