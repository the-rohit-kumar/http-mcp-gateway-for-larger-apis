import base64
import hashlib

import pytest

from http_mcp_gateway.responses.store import (
    ResponseStore,
    ResponseTooLargeError,
    ResponseNotFoundError,
)


async def sample_stream():

    yield b'{"message":'
    yield b'"hello world"}'


@pytest.mark.asyncio
async def test_save_and_retrieve_response(tmp_path):

    store = ResponseStore(
        tmp_path,
        chunk_size_bytes=5,
    )

    original = b'{"message":"hello world"}'

    metadata = await store.save_stream(
        sample_stream(),
        http_status=200,
        content_type="application/json",
        max_size_bytes=1024,
    )

    assert metadata.stored is True

    assert metadata.response_size_bytes == len(original)

    assert metadata.raw_response_size_bytes == len(original)

    assert metadata.raw_sha256 == hashlib.sha256(
        original
    ).hexdigest()

    assert metadata.valid_json is None

    retrieved = bytearray()
    offset = 0

    while True:

        chunk = store.get_chunk(
            metadata.response_id,
            offset=offset,
        )

        retrieved.extend(
            base64.b64decode(chunk.data_base64)
        )

        offset = chunk.next_offset

        if chunk.is_complete:
            break

    assert bytes(retrieved) == original


@pytest.mark.asyncio
async def test_replace_content_updates_metadata(tmp_path):

    store = ResponseStore(tmp_path)

    original = b'{ "message" : "hello" }'
    normalized = b'{"message":"hello"}'

    async def stream():
        yield original

    metadata = await store.save_stream(
        stream(),
        http_status=200,
        content_type="application/json",
        max_size_bytes=1024,
    )

    updated = store.replace_content(
        metadata.response_id,
        normalized,
        valid_json=True,
        json_type="dict",
    )

    assert store.read_all(metadata.response_id) == normalized

    assert updated.response_size_bytes == len(normalized)

    assert updated.raw_response_size_bytes == len(original)

    assert updated.raw_sha256 == hashlib.sha256(
        original
    ).hexdigest()

    assert updated.normalized_sha256 == hashlib.sha256(
        normalized
    ).hexdigest()

    assert updated.valid_json is True
    assert updated.json_type == "dict"


@pytest.mark.asyncio
async def test_response_size_limit(tmp_path):

    store = ResponseStore(tmp_path)

    with pytest.raises(ResponseTooLargeError):

        await store.save_stream(
            sample_stream(),
            http_status=200,
            content_type="application/json",
            max_size_bytes=5,
        )

    assert list(tmp_path.iterdir()) == []


def test_invalid_response_id(tmp_path):

    store = ResponseStore(tmp_path)

    with pytest.raises(ResponseNotFoundError):

        store.get_metadata("../../etc/passwd")