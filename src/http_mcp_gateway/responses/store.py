import base64
import hashlib
import json
import os
import uuid

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import AsyncIterable

from http_mcp_gateway.models import (
    ResponseChunk,
    ResponseMetadata,
)


class ResponseTooLargeError(Exception):
    """Raised when a response exceeds the configured size limit."""


class ResponseNotFoundError(Exception):
    """Raised when a stored response cannot be found."""


class ResponseStore:

    def __init__(
        self,
        storage_path: Path,
        chunk_size_bytes: int = 262144,
    ):

        self.storage_path = Path(storage_path).resolve()
        self.chunk_size_bytes = chunk_size_bytes

        if chunk_size_bytes <= 0:
            raise ValueError("Chunk size must be positive.")

        self.storage_path.mkdir(
            parents=True,
            exist_ok=True,
        )

    def _get_paths(self, response_id: str) -> tuple[Path, Path]:

        try:
            safe_id = str(uuid.UUID(response_id))

        except (ValueError, TypeError, AttributeError) as exc:
            raise ResponseNotFoundError(
                "Invalid response ID."
            ) from exc

        data_path = self.storage_path / f"{safe_id}.bin"
        metadata_path = self.storage_path / f"{safe_id}.json"

        return data_path, metadata_path

    async def save_stream(
        self,
        chunks: AsyncIterable[bytes],
        *,
        http_status: int,
        content_type: str | None,
        max_size_bytes: int,
    ) -> ResponseMetadata:

        if max_size_bytes <= 0:
            raise ValueError("Maximum response size must be positive.")

        response_id = str(uuid.uuid4())

        data_path, metadata_path = self._get_paths(response_id)

        temp_data_path = self.storage_path / f"{response_id}.tmp"
        temp_metadata_path = (
            self.storage_path / f"{response_id}.metadata.tmp"
        )

        digest = hashlib.sha256()
        total_bytes = 0

        try:

            with temp_data_path.open("wb") as output:

                async for chunk in chunks:

                    if not isinstance(chunk, bytes):
                        chunk = bytes(chunk)

                    total_bytes += len(chunk)

                    if total_bytes > max_size_bytes:
                        raise ResponseTooLargeError(
                            f"Response exceeded the maximum allowed "
                            f"size of {max_size_bytes} bytes."
                        )

                    output.write(chunk)
                    digest.update(chunk)

                output.flush()
                os.fsync(output.fileno())

            metadata = ResponseMetadata(
                response_id=response_id,
                http_status=http_status,
                content_type=content_type,
                response_size_bytes=total_bytes,
                response_size_mb=round(
                    total_bytes / 1048576,
                    3,
                ),
                raw_response_size_bytes=total_bytes,
                raw_sha256=digest.hexdigest(),
                valid_json=None,
                json_type="unknown",
                stored=True,
            )

            document = {
                "created_at": datetime.now(
                    timezone.utc
                ).isoformat(),
                "metadata": metadata.model_dump(mode="json"),
            }

            temp_metadata_path.write_text(
                json.dumps(document, indent=2),
                encoding="utf-8",
            )

            os.replace(temp_data_path, data_path)
            os.replace(temp_metadata_path, metadata_path)

            return metadata

        except Exception:

            temp_data_path.unlink(missing_ok=True)
            temp_metadata_path.unlink(missing_ok=True)

            data_path.unlink(missing_ok=True)
            metadata_path.unlink(missing_ok=True)

            raise

    def get_metadata(
        self,
        response_id: str,
    ) -> ResponseMetadata:

        data_path, metadata_path = self._get_paths(response_id)

        if (
            not data_path.is_file()
            or not metadata_path.is_file()
        ):
            raise ResponseNotFoundError(
                f"Response {response_id} was not found."
            )

        try:

            document = json.loads(
                metadata_path.read_text(encoding="utf-8")
            )

            metadata = ResponseMetadata.model_validate(
                document["metadata"]
            )

        except (OSError, ValueError, KeyError) as exc:

            raise ResponseNotFoundError(
                "Response metadata is unavailable or corrupted."
            ) from exc

        return metadata

    def read_all(self, response_id: str) -> bytes:

        data_path, _ = self._get_paths(response_id)

        self.get_metadata(response_id)

        return data_path.read_bytes()

    def replace_content(
        self,
        response_id: str,
        content: bytes,
        *,
        valid_json: bool,
        json_type: str,
    ) -> ResponseMetadata:

        data_path, metadata_path = self._get_paths(response_id)

        current = self.get_metadata(response_id)

        temp_data = self.storage_path / f"{response_id}.processed.tmp"

        temp_metadata = (
            self.storage_path / f"{response_id}.processed.json.tmp"
        )

        updated = current.model_copy(
            update={
                "response_size_bytes": len(content),
                "response_size_mb": round(
                    len(content) / 1048576,
                    3,
                ),
                "normalized_sha256": (
                    hashlib.sha256(content).hexdigest()
                    if valid_json
                    else None
                ),
                "valid_json": valid_json,
                "json_type": json_type,
            }
        )

        try:

            with temp_data.open("wb") as output:

                output.write(content)
                output.flush()
                os.fsync(output.fileno())

            document = json.loads(
                metadata_path.read_text(encoding="utf-8")
            )

            document["metadata"] = updated.model_dump(
                mode="json"
            )

            temp_metadata.write_text(
                json.dumps(document, indent=2),
                encoding="utf-8",
            )

            os.replace(temp_data, data_path)
            os.replace(temp_metadata, metadata_path)

            return updated

        except Exception:

            temp_data.unlink(missing_ok=True)
            temp_metadata.unlink(missing_ok=True)

            raise

    def get_chunk(
        self,
        response_id: str,
        offset: int = 0,
        chunk_size_bytes: int | None = None,
    ) -> ResponseChunk:

        data_path, _ = self._get_paths(response_id)

        metadata = self.get_metadata(response_id)

        if (
            offset < 0
            or offset > metadata.response_size_bytes
        ):
            raise ValueError("Invalid response offset.")

        size = (
            self.chunk_size_bytes
            if chunk_size_bytes is None
            else chunk_size_bytes
        )

        if size <= 0:
            raise ValueError("Chunk size must be positive.")

        with data_path.open("rb") as response_file:

            response_file.seek(offset)
            data = response_file.read(size)

        next_offset = offset + len(data)

        return ResponseChunk(
            response_id=response_id,
            offset=offset,
            next_offset=next_offset,
            total_size_bytes=metadata.response_size_bytes,
            data_base64=base64.b64encode(
                data
            ).decode("ascii"),
            is_complete=(
                next_offset >= metadata.response_size_bytes
            ),
        )

    def cleanup_expired(
        self,
        retention_hours: int = 24,
    ) -> int:

        if retention_hours <= 0:
            raise ValueError("Retention must be positive.")

        cutoff = datetime.now(
            timezone.utc
        ) - timedelta(hours=retention_hours)

        deleted = 0

        for metadata_path in self.storage_path.glob("*.json"):

            try:

                document = json.loads(
                    metadata_path.read_text(encoding="utf-8")
                )

                created_at = datetime.fromisoformat(
                    document["created_at"]
                )

                if created_at.tzinfo is None:
                    created_at = created_at.replace(
                        tzinfo=timezone.utc
                    )

                if created_at >= cutoff:
                    continue

                response_id = metadata_path.stem

                data_path, _ = self._get_paths(response_id)

                data_path.unlink(missing_ok=True)
                metadata_path.unlink(missing_ok=True)

                deleted += 1

            except (
                OSError,
                ValueError,
                KeyError,
                TypeError,
            ):
                continue

        return deleted