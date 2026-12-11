import httpx
import pytest
import respx

from http_mcp_gateway.models import AuthConfig

from http_mcp_gateway.auth.oauth import (
    OAuthError,
    OAuthTokenProvider,
)


TOKEN_URL = "https://auth.example.com/oauth/token"


def make_auth():

    return AuthConfig(
        mode="client_credentials",
        token_url=TOKEN_URL,
        client_id="test-client",
        client_secret="test-secret",
        scope="api.read",
    )


@pytest.mark.asyncio
async def test_token_acquisition_and_caching():

    with respx.mock(assert_all_called=True) as router:

        route = router.post(TOKEN_URL).mock(
            return_value=httpx.Response(
                200,
                json={
                    "access_token": "test-access-token",
                    "token_type": "Bearer",
                    "expires_in": 3600,
                },
            )
        )

        async with httpx.AsyncClient() as client:

            provider = OAuthTokenProvider(client)

            auth = make_auth()

            token1 = await provider.get_access_token(auth)

            token2 = await provider.get_access_token(auth)

            assert token1 == "test-access-token"
            assert token2 == "test-access-token"

            assert route.call_count == 1

            request = route.calls[0].request

            assert request.headers[
                "Authorization"
            ].startswith("Basic ")

            assert b"grant_type=client_credentials" in (
                request.content
            )

            assert b"scope=api.read" in request.content

            header = await provider.get_authorization_header(
                auth
            )

            assert header == "Bearer test-access-token"


@pytest.mark.asyncio
async def test_force_token_refresh():

    with respx.mock() as router:

        route = router.post(TOKEN_URL).mock(
            side_effect=[
                httpx.Response(
                    200,
                    json={
                        "access_token": "token-one",
                        "expires_in": 3600,
                    },
                ),
                httpx.Response(
                    200,
                    json={
                        "access_token": "token-two",
                        "expires_in": 3600,
                    },
                ),
            ]
        )

        async with httpx.AsyncClient() as client:

            provider = OAuthTokenProvider(client)
            auth = make_auth()

            token1 = await provider.get_access_token(auth)

            token2 = await provider.get_access_token(
                auth,
                force_refresh=True,
            )

            assert token1 == "token-one"
            assert token2 == "token-two"

            assert route.call_count == 2


@pytest.mark.asyncio
async def test_oauth_authentication_failure():

    with respx.mock() as router:

        router.post(TOKEN_URL).mock(
            return_value=httpx.Response(
                401,
                json={
                    "error": "invalid_client",
                    "error_description": "Invalid credentials",
                },
            )
        )

        async with httpx.AsyncClient() as client:

            provider = OAuthTokenProvider(client)

            with pytest.raises(OAuthError) as error:

                await provider.get_access_token(
                    make_auth()
                )

            assert "HTTP 401" in str(error.value)

            assert "Invalid credentials" not in str(error.value)