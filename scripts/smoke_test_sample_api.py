import asyncio
import base64
import hashlib
import json

from pathlib import Path

from fastmcp import Client

from http_mcp_gateway.config import Settings
from http_mcp_gateway.server import create_server


SAMPLE_URL = (
    "https://r2.datahub.io/clt98h76x0008jm08dl3bzkwc/main/raw/geojson/stmarys/stmarys_tidal_wetlands.geojson"
)


async def main():

    settings = Settings(
        max_response_size_mb=100,
        inline_response_limit_mb=1,
        response_storage_path=Path("storage/responses"),
    )

    server = create_server(settings)

    output_path = Path(
        "storage/responses/live_sample_response.bin"
    )

    async with Client(server) as client:

        print("Connected to MCP server.")

        result = await client.call_tool(
            "execute_http_request",
            {
                "url": SAMPLE_URL,
                "method": "GET",
                "headers": {
                    "Accept": "application/json",
                },
                "auth_mode": "none",
                "normalize_json": True,
            },
        )

        if result.is_error:
            raise RuntimeError(
                f"MCP request failed: {result.content}"
            )

        data = result.data
        metadata = data["metadata"]

        print("\nHTTP request completed.")
        print("HTTP status:", metadata["http_status"])
        print("Content type:", metadata["content_type"])
        print("Original response bytes:",
              metadata["raw_response_size_bytes"])
        print("Final response bytes:",
              metadata["response_size_bytes"])
        print("Valid JSON:", metadata["valid_json"])
        print("JSON type:", metadata["json_type"])

        digest = hashlib.sha256()
        total_bytes = 0

        def write_chunk(output, content):

            nonlocal total_bytes

            output.write(content)
            digest.update(content)
            total_bytes += len(content)

        output_path.parent.mkdir(
            parents=True,
            exist_ok=True,
        )

        with output_path.open("wb") as output:

            if data["body"] is not None:

                body = data["body"]

                if data["body_encoding"] == "base64":
                    content = base64.b64decode(body)

                else:
                    content = body.encode("utf-8")

                write_chunk(output, content)

            else:

                response_id = metadata["response_id"]
                offset = 0

                print("\nLarge response detected.")
                print("Response ID:", response_id)
                print("Retrieving response in chunks...")

                while True:

                    chunk_result = await client.call_tool(
                        "get_response_chunk",
                        {
                            "response_id": response_id,
                            "offset": offset,
                            "chunk_size_bytes": 262144,
                        },
                    )

                    if chunk_result.is_error:
                        raise RuntimeError(
                            "Chunk retrieval failed."
                        )

                    chunk = chunk_result.data

                    if "error" in chunk:
                        raise RuntimeError(chunk["error"])

                    content = base64.b64decode(
                        chunk["data_base64"],
                        validate=True,
                    )

                    write_chunk(output, content)

                    offset = chunk["next_offset"]

                    if chunk["is_complete"]:
                        break

        expected_size = metadata["response_size_bytes"]

        expected_hash = (
            metadata["normalized_sha256"]
            or metadata["raw_sha256"]
        )

        actual_hash = digest.hexdigest()

        print("\n========== VERIFICATION ==========")

        print("Downloaded bytes:", total_bytes)
        print("Expected bytes:", expected_size)

        print("Actual SHA-256:", actual_hash)
        print("Expected SHA-256:", expected_hash)

        size_matches = total_bytes == expected_size
        checksum_matches = actual_hash == expected_hash

        print("Size verification:", size_matches)
        print("Checksum verification:", checksum_matches)

        print("Saved response:", output_path)

        if not size_matches or not checksum_matches:
            raise RuntimeError(
                "Response integrity verification failed."
            )

        print("\nSUCCESS: Complete response retrieved and verified.")


if __name__ == "__main__":
    asyncio.run(main())