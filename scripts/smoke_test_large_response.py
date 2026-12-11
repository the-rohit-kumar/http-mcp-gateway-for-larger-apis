import asyncio
import base64
import hashlib
import threading

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from fastmcp import Client

from http_mcp_gateway.config import Settings
from http_mcp_gateway.server import create_server


TARGET_SIZE = 9 * 1024 * 1024
CHUNK_SIZE = 256 * 1024

OUTPUT_PATH = Path(
    "storage/responses/large-response-reconstructed.json"
)


class LargeResponseHandler(BaseHTTPRequestHandler):

    def do_GET(self):

        prefix = b'{"data":"'
        suffix = b'"}'

        remaining = TARGET_SIZE - len(prefix) - len(suffix)

        self.send_response(200)

        self.send_header(
            "Content-Type",
            "application/json",
        )

        self.send_header(
            "Content-Length",
            str(TARGET_SIZE),
        )

        self.end_headers()

        self.wfile.write(prefix)

        block = b"x" * 65536

        while remaining > 0:

            current_size = min(remaining, len(block))

            self.wfile.write(
                block[:current_size]
            )

            remaining -= current_size

        self.wfile.write(suffix)

        self.wfile.flush()

    def log_message(self, format, *args):
        pass


async def run_test(api_url):

    settings = Settings(
        max_response_size_mb=20,
        inline_response_limit_mb=0.1,
        response_storage_path=Path(
            "storage/responses/large-test"
        ),
    )

    server = create_server(settings)

    print("Connecting to MCP server...")

    async with Client(server) as client:

        print("Connected successfully.")

        print("\nExecuting 9 MiB HTTP request...")

        result = await client.call_tool(
            "execute_http_request",
            {
                "url": api_url,
                "method": "GET",
                "auth_mode": "none",
                "normalize_json": True,
            },
        )

        if result.is_error:
            raise RuntimeError(
                f"HTTP execution failed: {result.content}"
            )

        data = result.data
        metadata = data["metadata"]

        print("\nHTTP execution completed.")

        print(
            "HTTP status:",
            metadata["http_status"],
        )

        print(
            "Original response bytes:",
            metadata["raw_response_size_bytes"],
        )

        print(
            "Final response bytes:",
            metadata["response_size_bytes"],
        )

        print(
            "Valid JSON:",
            metadata["valid_json"],
        )

        print(
            "Returned inline:",
            data["body"] is not None,
        )

        response_id = metadata["response_id"]

        if data["body"] is not None:
            raise RuntimeError(
                "Expected chunk retrieval, but response was inline."
            )

        print("\nStarting chunk retrieval...")

        OUTPUT_PATH.parent.mkdir(
            parents=True,
            exist_ok=True,
        )

        digest = hashlib.sha256()
        total_bytes = 0
        chunks_received = 0
        offset = 0

        with OUTPUT_PATH.open("wb") as output:

            while True:

                chunk_result = await client.call_tool(
                    "get_response_chunk",
                    {
                        "response_id": response_id,
                        "offset": offset,
                        "chunk_size_bytes": CHUNK_SIZE,
                    },
                )

                if chunk_result.is_error:
                    raise RuntimeError(
                        "MCP chunk retrieval failed."
                    )

                chunk = chunk_result.data

                if "error" in chunk:
                    raise RuntimeError(chunk["error"])

                content = base64.b64decode(
                    chunk["data_base64"],
                    validate=True,
                )

                output.write(content)
                digest.update(content)

                total_bytes += len(content)
                chunks_received += 1

                offset = chunk["next_offset"]

                print(
                    f"Retrieved chunk {chunks_received}: "
                    f"{len(content)} bytes"
                )

                if chunk["is_complete"]:
                    break

        actual_hash = digest.hexdigest()

        expected_hash = metadata["normalized_sha256"]

        expected_size = metadata["response_size_bytes"]

        print("\n========== FINAL VERIFICATION ==========")

        print("Expected size:", TARGET_SIZE)
        print("Actual downloaded size:", total_bytes)

        print("Expected SHA-256:", expected_hash)
        print("Actual SHA-256:", actual_hash)

        print("Chunks retrieved:", chunks_received)

        size_matches = (
            total_bytes == TARGET_SIZE
            and total_bytes == expected_size
        )

        checksum_matches = (
            actual_hash == expected_hash
        )

        print("Size verification:", size_matches)
        print("Checksum verification:", checksum_matches)

        print("Saved file:", OUTPUT_PATH)

        if not size_matches or not checksum_matches:
            raise RuntimeError(
                "Large response integrity verification failed."
            )

        print(
            "\nSUCCESS: Complete 9 MiB response "
            "retrieved through MCP."
        )


def main():

    http_server = ThreadingHTTPServer(
        ("127.0.0.1", 0),
        LargeResponseHandler,
    )

    port = http_server.server_address[1]

    thread = threading.Thread(
        target=http_server.serve_forever,
        daemon=True,
    )

    thread.start()

    api_url = f"http://127.0.0.1:{port}/large-json"

    print("Local test API started:", api_url)
    print("Target response:", TARGET_SIZE, "bytes")

    try:
        asyncio.run(run_test(api_url))

    finally:
        http_server.shutdown()
        http_server.server_close()
        thread.join()

        print("\nLocal test API stopped.")


if __name__ == "__main__":
    main()