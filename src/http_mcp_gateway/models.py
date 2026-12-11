from typing import Any, Literal

from pydantic import (
    AnyHttpUrl,
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    field_validator,
    model_validator,
)


HTTPMethod = Literal[
    "GET",
    "POST",
    "PUT",
    "PATCH",
    "DELETE",
]

AuthMode = Literal[
    "none",
    "bearer",
    "client_credentials",
]


class AuthConfig(BaseModel):
    """Authentication configuration for outgoing HTTP requests."""

    model_config = ConfigDict(extra="forbid")

    mode: AuthMode = "none"

    # Existing access token
    bearer_token: SecretStr | None = None

    # OAuth2 client credentials
    token_url: AnyHttpUrl | None = None
    client_id: str | None = None
    client_secret: SecretStr | None = None
    scope: str | None = None

    @model_validator(mode="after")
    def validate_authentication(self):

        if self.mode == "bearer":
            if (
                self.bearer_token is None
                or not self.bearer_token.get_secret_value().strip()
            ):
                raise ValueError(
                    "A non-empty bearer_token is required."
                )

        if self.mode == "client_credentials":

            required = {
                "token_url": self.token_url,
                "client_id": self.client_id,
                "client_secret": self.client_secret,
            }

            missing = [
                name
                for name, value in required.items()
                if value is None
            ]

            if missing:
                raise ValueError(
                    "Missing OAuth2 configuration: "
                    + ", ".join(missing)
                )

            if not self.client_id.strip():
                raise ValueError("client_id cannot be empty.")

            if not self.client_secret.get_secret_value().strip():
                raise ValueError("client_secret cannot be empty.")

        return self


class HTTPExecutionRequest(BaseModel):
    """Input supplied by an MCP client."""

    model_config = ConfigDict(extra="forbid")

    url: AnyHttpUrl = Field(
        description="Target HTTP or HTTPS API endpoint"
    )

    method: HTTPMethod = Field(default="GET")

    headers: dict[str, str] = Field(
        default_factory=dict
    )

    body: Any | None = None

    timeout: float | None = Field(
        default=None,
        gt=0,
        le=600,
    )

    auth: AuthConfig = Field(
        default_factory=AuthConfig
    )

    normalize_json: bool = True

    @field_validator("method", mode="before")
    @classmethod
    def normalize_method(cls, value):

        if isinstance(value, str):
            return value.upper()

        return value

    @field_validator("headers")
    @classmethod
    def validate_headers(cls, headers):

        for name, value in headers.items():

            if not name.strip():
                raise ValueError(
                    "Header names cannot be empty."
                )

            if "\r" in name or "\n" in name:
                raise ValueError(
                    "Invalid characters in header name."
                )

            if "\r" in value or "\n" in value:
                raise ValueError(
                    "Invalid characters in header value."
                )

        return headers


class ResponseMetadata(BaseModel):
    """Metadata describing an HTTP response."""

    model_config = ConfigDict(extra="forbid")

    response_id: str | None = None

    http_status: int = Field(
        ge=100,
        le=599,
    )

    content_type: str | None = None

    # Final content stored on disk
    response_size_bytes: int = Field(ge=0)
    response_size_mb: float = Field(ge=0)

    # Original response received from the API
    raw_response_size_bytes: int | None = Field(
        default=None,
        ge=0,
    )

    # SHA-256 of the original API response
    raw_sha256: str

    # SHA-256 of the final JSON output
    normalized_sha256: str | None = None

    valid_json: bool | None = None

    json_type: str = "unknown"

    stored: bool = False


class HTTPExecutionResult(BaseModel):
    """Result returned after HTTP execution."""

    metadata: ResponseMetadata

    # None indicates that the response is too large
    # for inline delivery.
    body: str | None = None

    body_encoding: Literal[
        "utf-8",
        "base64",
    ] | None = None

    message: str


class ResponseChunk(BaseModel):
    """A portion of a stored HTTP response."""

    response_id: str

    offset: int

    next_offset: int

    total_size_bytes: int

    data_base64: str

    is_complete: bool