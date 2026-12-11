import base64

import httpx
import pytest
import respx

from fastmcp import Client

from http_mcp_gateway.config import Settings
from http_mcp_gateway.server import create_server


API_URL = "https://api.example.com/large-data"


@pytest.mark.asyncio
async def test_mcp_tool_discovery(tmp_path):

    settings = Settings(
        response_storage_path=tmp_path,
    )

    server = create_server(settings)

    async with Client(server) as client:

        tools = await client.list_tools()

        tool_names = {
            tool.name
            for tool in tools
        }

        assert "execute_http_request" in tool_names
        assert "get_response_metadata" in tool_names
        assert "get_response_chunk" in tool_names


@pytest.mark.asyncio
async def test_mcp_execute_and_retrieve_large_response(tmp_path):

    original = b'{"data":"' + b"x" * 2048 + b'"}'

    settings = Settings(
        response_storage_path=tmp_path,
        max_response_size_mb=1,
        inline_response_limit_mb=0.0001,
    )

    server = create_server(settings)

    with respx.mock() as router:

        router.get(API_URL).mock(
            return_value=httpx.Response(
                200,
                content=original,
                headers={
                    "Content-Type": "application/json"
                },
            )
        )

        async with Client(server) as client:

            execution = await client.call_tool(
                "execute_http_request",
                {
                    "url": API_URL,
                    "method": "GET",
                    "auth_mode": "none",
                },
            )

            assert execution.is_error is False

            data = execution.data

            assert data["metadata"]["http_status"] == 200

            assert data["body"] is None

            response_id = data["metadata"]["response_id"]

            assert response_id is not None

            metadata_result = await client.call_tool(
                "get_response_metadata",
                {
                    "response_id": response_id,
                },
            )

            assert metadata_result.data["stored"] is True

            chunk_result = await client.call_tool(
                "get_response_chunk",
                {
                    "response_id": response_id,
                    "offset": 0,
                },
            )

            chunk = chunk_result.data

            recovered = base64.b64decode(
                chunk["data_base64"]
            )

            assert recovered == original

            assert chunk["is_complete"] is True