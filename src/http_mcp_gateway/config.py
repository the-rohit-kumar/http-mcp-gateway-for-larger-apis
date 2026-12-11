from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # Application settings
    app_name: str = "http-mcp-gateway"
    app_env: Literal[
        "development", "test", "production"
    ] = "development"

    log_level: Literal[
        "DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"
    ] = "INFO"

    # MCP server settings
    mcp_transport: Literal[
        "stdio", "streamable-http"
    ] = "stdio"

    mcp_host: str = "127.0.0.1"
    mcp_port: int = Field(default=8000, ge=1, le=65535)

    # HTTP settings
    http_timeout: float = Field(default=60.0, gt=0, le=600)

    max_response_size_mb: int = Field(default=100, gt=0)

    inline_response_limit_mb: float = Field(
        default=1.0,
        ge=0,
    )

    # Response storage settings
    response_storage_path: Path = Path("storage/responses")

    response_chunk_size_bytes: int = Field(
        default=262144,
        ge=1024,
        le=10485760,
    )

    response_retention_hours: int = Field(
        default=24,
        gt=0,
    )


@lru_cache
def get_settings() -> Settings:
    return Settings()