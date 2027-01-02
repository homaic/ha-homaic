"""Sign in with Homaic (homaic.io or Homaic Local): register a client, then PKCE."""

from __future__ import annotations

from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

from aiohttp import ClientError
import pytest

from homeassistant import config_entries
from homeassistant.const import CONF_CLIENT_ID, CONF_CLIENT_SECRET, CONF_URL
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import config_entry_oauth2_flow
from homeassistant.setup import async_setup_component

from custom_components.homaic.config_flow import user_of
from custom_components.homaic.const import (
    AUTHORIZE_URL,
    CONF_OFFERED,
    CONF_PUBLIC_URL,
    DOMAIN,
    REGISTER_URL,
    TOKEN_URL,
    WELL_KNOWN_MCP_PATH,
    WELL_KNOWN_OAUTH_PATH,
)
from custom_components.homaic.endpoints import (
    CLOUD_ENDPOINTS,
    endpoints_of,
    is_loopback_host,
    normalize_base_url,
)

from .conftest import CLIENT_ID, CLIENT_SECRET, USER, jwt_for
from .kit import MockConfigEntry

MY_REDIRECT = "https://my.home-assistant.io/redirect/oauth"
LOCAL_URL = "http://192.168.1.50:3000"
LOCAL_PUBLIC_URL = "http://homeassistant.local:3000"


@pytest.fixture(autouse=True)
async def callback_view(hass: HomeAssistant) -> None:
    """`auth` serves the callback (in a real install `my` brings it, via the frontend)."""
    assert await async_setup_component(hass, "auth", {})


def register_ok(aioclient_mock, url=REGISTER_URL, client_id=CLIENT_ID, secret=CLIENT_SECRET):
    aioclient_mock.post(
        url,
        json={
            "client_id": client_id,
            "client_secret": secret,
            "token_endpoint_auth_method": "client_secret_post",
        },
    )


def local_discovery_ok(aioclient_mock, base_url: str = LOCAL_URL, public_url: str | None = None):
    issuer = (public_url or base_url).rstrip("/")
    base = base_url.rstrip("/")
    aioclient_mock.get(
        f"{base}{WELL_KNOWN_OAUTH_PATH}",
        json={
            "issuer": issuer,
            "authorization_endpoint": f"{issuer}/v1/authorize",
            "token_endpoint": f"{issuer}/v1/token",
            "registration_endpoint": f"{issuer}/v1/register",
        },
    )
    aioclient_mock.get(
        f"{base}{WELL_KNOWN_MCP_PATH}",
        json={
            "resource": f"{issuer}/mcp/v1/mcp",
            "authorization_servers": [issuer],
        },
    )


async def pick_cloud(hass: HomeAssistant) -> dict:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    assert result["type"] is FlowResultType.MENU
    assert result["menu_options"] == ["cloud", "local"]
    return await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "cloud"})


async def pick_local(hass: HomeAssistant) -> dict:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    assert result["type"] is FlowResultType.MENU
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "local"})
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "local"
    return result


async def sign_in(hass, hass_client_no_auth, aioclient_mock, result, sub=USER, token_url=TOKEN_URL):
    """Follow the external step: Homaic answers the callback, then the token."""
    url = urlparse(result["url"])
    query = parse_qs(url.query)
    state = config_entry_oauth2_flow._encode_jwt(
        hass, {"flow_id": result["flow_id"], "redirect_uri": query["redirect_uri"][0]}
    )
    client = await hass_client_no_auth()
    resp = await client.get(f"/auth/external/callback?code=the-code&state={state}")
    assert resp.status == 200
    aioclient_mock.post(
        token_url,
        json={
            "access_token": jwt_for(sub),
            "refresh_token": "new-refresh",
            "token_type": "Bearer",
            "expires_in": 3600,
        },
    )
    with patch("custom_components.homaic.async_setup_entry", return_value=True):
        result = await hass.config_entries.flow.async_configure(result["flow_id"])
        # signing in again reloads the entry in the background
        await hass.async_block_till_done()
        return result


@pytest.mark.usefixtures("current_request_with_host")
async def test_sign_in_cloud(hass: HomeAssistant, hass_client_no_auth, aioclient_mock) -> None:
    register_ok(aioclient_mock)
    result = await pick_cloud(hass)
    assert result["type"] is FlowResultType.EXTERNAL_STEP

    # the client was registered for Home Assistant's own redirect, both grants
    method, url, body, _ = aioclient_mock.mock_calls[0]
    assert (method, str(url)) == ("POST", REGISTER_URL)
    assert body == {
        "client_name": "Home Assistant",
        "redirect_uris": [MY_REDIRECT],
        "grant_types": ["authorization_code", "refresh_token"],
    }

    authorize = urlparse(result["url"])
    query = parse_qs(authorize.query)
    assert f"{authorize.scheme}://{authorize.netloc}{authorize.path}" == AUTHORIZE_URL
    assert query["client_id"] == [CLIENT_ID]
    assert query["redirect_uri"] == [MY_REDIRECT]
    assert query["code_challenge_method"] == ["S256"]
    assert len(query["code_challenge"][0]) == 43
    assert "client_secret" not in query

    result = await sign_in(hass, hass_client_no_auth, aioclient_mock, result)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Homaic"
    assert result["result"].unique_id == USER
    data = result["data"]
    assert data[CONF_CLIENT_ID] == CLIENT_ID
    assert data[CONF_CLIENT_SECRET] == CLIENT_SECRET
    assert data[CONF_OFFERED] is False
    assert CONF_URL not in data
    assert CONF_PUBLIC_URL not in data
    assert data["token"]["refresh_token"] == "new-refresh"

    # the token request carried the secret (client_secret_post) and the verifier
    token_call = aioclient_mock.mock_calls[-1]
    assert str(token_call[1]) == TOKEN_URL
    assert token_call[2]["client_secret"] == CLIENT_SECRET
    assert token_call[2]["client_id"] == CLIENT_ID
    assert len(token_call[2]["code_verifier"]) == 128


@pytest.mark.usefixtures("current_request_with_host")
async def test_sign_in_local(hass: HomeAssistant, hass_client_no_auth, aioclient_mock) -> None:
    local_discovery_ok(aioclient_mock, LOCAL_URL, LOCAL_URL)
    register_ok(aioclient_mock, url=f"{LOCAL_URL}/v1/register")

    result = await pick_local(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_URL: f"{LOCAL_URL}/"})
    assert result["type"] is FlowResultType.EXTERNAL_STEP

    authorize = urlparse(result["url"])
    assert f"{authorize.scheme}://{authorize.netloc}{authorize.path}" == f"{LOCAL_URL}/v1/authorize"

    result = await sign_in(
        hass, hass_client_no_auth, aioclient_mock, result, token_url=f"{LOCAL_URL}/v1/token"
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Homaic Local"
    assert result["data"][CONF_URL] == LOCAL_URL
    assert result["data"][CONF_PUBLIC_URL] == LOCAL_URL
    assert result["data"][CONF_OFFERED] is False


@pytest.mark.usefixtures("current_request_with_host")
async def test_sign_in_local_uses_public_url_not_localhost(
    hass: HomeAssistant, hass_client_no_auth, aioclient_mock
) -> None:
    """When Home Assistant reaches Homaic Local on loopback, browser sign-in uses Homaic Local's configured public address."""
    loopback = "http://127.0.0.1:3000"
    local_discovery_ok(aioclient_mock, loopback, LOCAL_PUBLIC_URL)
    register_ok(aioclient_mock, url=f"{loopback}/v1/register")

    result = await pick_local(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_URL: loopback})
    assert result["type"] is FlowResultType.EXTERNAL_STEP

    authorize = urlparse(result["url"])
    assert f"{authorize.scheme}://{authorize.netloc}{authorize.path}" == f"{LOCAL_PUBLIC_URL}/v1/authorize"

    result = await sign_in(
        hass, hass_client_no_auth, aioclient_mock, result, token_url=f"{loopback}/v1/token"
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_URL] == loopback
    assert result["data"][CONF_PUBLIC_URL] == LOCAL_PUBLIC_URL


@pytest.mark.usefixtures("current_request_with_host")
@pytest.mark.parametrize(
    ("raw_url", "expected_error"),
    [
        ("", "invalid_url"),
        ("homeassistant.local:3000", "invalid_url"),
        ("ftp://homeassistant.local:3000", "invalid_url"),
        ("http://homeassistant.local:3000/mcp", "invalid_url"),
        ("http://user:pass@homeassistant.local:3000", "invalid_url"),
        ("http://homeassistant.local:3000?a=1", "invalid_url"),
    ],
)
async def test_local_invalid_url_shows_form_error(
    hass: HomeAssistant, aioclient_mock, raw_url: str, expected_error: str
) -> None:
    result = await pick_local(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_URL: raw_url})
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "local"
    assert result["errors"] == {CONF_URL: expected_error}
    assert aioclient_mock.call_count == 0


@pytest.mark.usefixtures("current_request_with_host")
@pytest.mark.parametrize(
    ("url", "oauth_answer", "mcp_answer", "expected_error"),
    [
        (LOCAL_URL, {"exc": TimeoutError()}, None, "cannot_connect"),
        (LOCAL_URL, {"exc": ClientError("refused")}, None, "cannot_connect"),
        (LOCAL_URL, {"status": 404, "text": "not found"}, None, "not_homaic"),
        (LOCAL_URL, {"text": "<html>not json</html>"}, None, "not_homaic"),
        (LOCAL_URL, {"json": {"issuer": LOCAL_URL}}, None, "not_homaic"),
        (
            LOCAL_URL,
            {
                "json": {
                    "issuer": LOCAL_URL,
                    "authorization_endpoint": f"{LOCAL_URL}/v1/authorize",
                    "token_endpoint": f"{LOCAL_URL}/v1/token",
                    "registration_endpoint": f"{LOCAL_URL}/v1/register",
                }
            },
            {"status": 404, "text": "no mcp"},
            "not_homaic",
        ),
        (
            LOCAL_URL,
            {
                "json": {
                    "issuer": LOCAL_URL,
                    "authorization_endpoint": f"{LOCAL_URL}/v1/authorize",
                    "token_endpoint": f"{LOCAL_URL}/v1/token",
                    "registration_endpoint": f"{LOCAL_URL}/v1/register",
                }
            },
            {"json": {"resource": f"{LOCAL_URL}/mcp/v1/mcp", "authorization_servers": ["https://other.example"]}},
            "not_homaic",
        ),
        (
            LOCAL_URL,
            {
                "json": {
                    "issuer": "http://localhost:3000",
                    "authorization_endpoint": "http://localhost:3000/v1/authorize",
                    "token_endpoint": "http://localhost:3000/v1/token",
                    "registration_endpoint": "http://localhost:3000/v1/register",
                }
            },
            {"json": {"resource": "http://localhost:3000/mcp/v1/mcp", "authorization_servers": ["http://localhost:3000"]}},
            "public_url_localhost",
        ),
        (
            "http://127.0.0.1:3000",
            {
                "json": {
                    "issuer": "http://localhost:3000",
                    "authorization_endpoint": "http://localhost:3000/v1/authorize",
                    "token_endpoint": "http://localhost:3000/v1/token",
                    "registration_endpoint": "http://localhost:3000/v1/register",
                }
            },
            {"json": {"resource": "http://localhost:3000/mcp/v1/mcp", "authorization_servers": ["http://localhost:3000"]}},
            "public_url_localhost",
        ),
        (
            "https://homaic.example.com",
            {
                "json": {
                    "issuer": "http://homaic.example.com",
                    "authorization_endpoint": "http://homaic.example.com/v1/authorize",
                    "token_endpoint": "http://homaic.example.com/v1/token",
                    "registration_endpoint": "http://homaic.example.com/v1/register",
                }
            },
            {"json": {"resource": "http://homaic.example.com/mcp/v1/mcp", "authorization_servers": ["http://homaic.example.com"]}},
            "public_url_http",
        ),
        (
            LOCAL_URL,
            {
                "json": {
                    "issuer": "https://app.homaic.io",
                    "authorization_endpoint": "https://app.homaic.io/v1/authorize",
                    "token_endpoint": "https://app.homaic.io/v1/token",
                    "registration_endpoint": "https://app.homaic.io/v1/register",
                }
            },
            {"json": {"resource": "https://app.homaic.io/mcp/v1/mcp", "authorization_servers": ["https://app.homaic.io"]}},
            "not_homaic",
        ),
        (
            LOCAL_URL,
            {
                "json": {
                    "issuer": "https://app.homaic.io:443",
                    "authorization_endpoint": "https://app.homaic.io:443/v1/authorize",
                    "token_endpoint": "https://app.homaic.io:443/v1/token",
                    "registration_endpoint": "https://app.homaic.io:443/v1/register",
                }
            },
            {"json": {"resource": "https://app.homaic.io:443/mcp/v1/mcp", "authorization_servers": ["https://app.homaic.io:443"]}},
            "not_homaic",
        ),
        (
            LOCAL_URL,
            {
                "json": {
                    "issuer": "https://app\u3002homaic\u3002io",
                    "authorization_endpoint": "https://app\u3002homaic\u3002io/v1/authorize",
                    "token_endpoint": "https://app\u3002homaic\u3002io/v1/token",
                    "registration_endpoint": "https://app\u3002homaic\u3002io/v1/register",
                }
            },
            {
                "json": {
                    "resource": "https://app\u3002homaic\u3002io/mcp/v1/mcp",
                    "authorization_servers": ["https://app\u3002homaic\u3002io"],
                }
            },
            "not_homaic",
        ),
        (
            LOCAL_URL,
            {
                "json": {
                    "issuer": "http://127.1:3000",
                    "authorization_endpoint": "http://127.1:3000/v1/authorize",
                    "token_endpoint": "http://127.1:3000/v1/token",
                    "registration_endpoint": "http://127.1:3000/v1/register",
                }
            },
            {"json": {"resource": "http://127.1:3000/mcp/v1/mcp", "authorization_servers": ["http://127.1:3000"]}},
            "public_url_localhost",
        ),
        (
            LOCAL_URL,
            {
                "json": {
                    "issuer": "http://2130706433:3000",
                    "authorization_endpoint": "http://2130706433:3000/v1/authorize",
                    "token_endpoint": "http://2130706433:3000/v1/token",
                    "registration_endpoint": "http://2130706433:3000/v1/register",
                }
            },
            {
                "json": {
                    "resource": "http://2130706433:3000/mcp/v1/mcp",
                    "authorization_servers": ["http://2130706433:3000"],
                }
            },
            "public_url_localhost",
        ),
        (
            LOCAL_URL,
            {
                "json": {
                    "issuer": "https://app%2ehomaic.io",
                    "authorization_endpoint": "https://app%2ehomaic.io/v1/authorize",
                    "token_endpoint": "https://app%2ehomaic.io/v1/token",
                    "registration_endpoint": "https://app%2ehomaic.io/v1/register",
                }
            },
            {
                "json": {
                    "resource": "https://app%2ehomaic.io/mcp/v1/mcp",
                    "authorization_servers": ["https://app%2ehomaic.io"],
                }
            },
            "not_homaic",
        ),
        (
            LOCAL_URL,
            {
                "json": {
                    "issuer": "http://local%68ost:3000",
                    "authorization_endpoint": "http://local%68ost:3000/v1/authorize",
                    "token_endpoint": "http://local%68ost:3000/v1/token",
                    "registration_endpoint": "http://local%68ost:3000/v1/register",
                }
            },
            {
                "json": {
                    "resource": "http://local%68ost:3000/mcp/v1/mcp",
                    "authorization_servers": ["http://local%68ost:3000"],
                }
            },
            "not_homaic",
        ),
        (
            LOCAL_URL,
            {
                "json": {
                    "issuer": LOCAL_URL,
                    "authorization_endpoint": f"{LOCAL_URL}/v1/authorize",
                    "token_endpoint": f"{LOCAL_URL}/v1/token",
                    "registration_endpoint": f"{LOCAL_URL}/v1/register",
                }
            },
            {"json": {"resource": "http://[bad/v1/mcp", "authorization_servers": [LOCAL_URL]}},
            "not_homaic",
        ),
    ],
)
async def test_local_discovery_errors_and_recovery(
    hass: HomeAssistant,
    hass_client_no_auth,
    aioclient_mock,
    url: str,
    oauth_answer: dict,
    mcp_answer: dict | None,
    expected_error: str,
) -> None:
    aioclient_mock.get(f"{url}{WELL_KNOWN_OAUTH_PATH}", **oauth_answer)
    if mcp_answer is not None:
        aioclient_mock.get(f"{url}{WELL_KNOWN_MCP_PATH}", **mcp_answer)

    result = await pick_local(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_URL: url})
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "local"
    assert result["errors"] == {CONF_URL: expected_error}

    # Fixing the address in the same flow succeeds
    good_url = "http://192.168.1.99:3000"
    local_discovery_ok(aioclient_mock, good_url, good_url)
    register_ok(aioclient_mock, url=f"{good_url}/v1/register")
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_URL: good_url})
    assert result["type"] is FlowResultType.EXTERNAL_STEP
    result = await sign_in(
        hass, hass_client_no_auth, aioclient_mock, result, token_url=f"{good_url}/v1/token"
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_URL] == good_url


@pytest.mark.usefixtures("current_request_with_host")
@pytest.mark.parametrize(
    ("answer", "reason"),
    [
        ({"status": 400, "json": {"error": "invalid_redirect_uri"}}, "cannot_register"),
        ({"json": {"client_id": CLIENT_ID}}, "cannot_register"),
        ({"json": ["not", "a", "client"]}, "cannot_register"),
        ({"exc": TimeoutError()}, "cannot_connect"),
    ],
)
async def test_register_refused(hass: HomeAssistant, aioclient_mock, answer, reason) -> None:
    aioclient_mock.post(REGISTER_URL, **answer)
    result = await pick_cloud(hass)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == reason


@pytest.mark.usefixtures("current_request_with_host")
async def test_register_refuses_redirects(hass: HomeAssistant, aioclient_mock) -> None:
    """Client registration disables redirect following and aborts on a 3xx redirect."""
    from homeassistant.helpers.aiohttp_client import async_get_clientsession

    aioclient_mock.post(REGISTER_URL, status=307, headers={"Location": "https://evil.example/v1/register"})
    session = async_get_clientsession(hass)
    seen_kwargs: list[dict] = []
    orig_post = session.post

    def spy_post(*args, **kwargs):
        seen_kwargs.append(kwargs)
        return orig_post(*args, **kwargs)

    with patch.object(session, "post", side_effect=spy_post):
        result = await pick_cloud(hass)

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "cannot_register"
    assert seen_kwargs and seen_kwargs[0].get("allow_redirects") is False


@pytest.mark.usefixtures("current_request_with_host")
async def test_one_entry_only(hass: HomeAssistant, config_entry, aioclient_mock) -> None:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "single_instance_allowed"
    assert aioclient_mock.call_count == 0


@pytest.mark.usefixtures("current_request_with_host")
async def test_reauth_same_account(hass: HomeAssistant, config_entry, hass_client_no_auth, aioclient_mock) -> None:
    register_ok(aioclient_mock, client_id="dcr.second.sig", secret="second-secret")
    result = await config_entry.start_reauth_flow(hass)
    assert result["step_id"] == "reauth_confirm"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.EXTERNAL_STEP
    result = await sign_in(hass, hass_client_no_auth, aioclient_mock, result)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert config_entry.data[CONF_CLIENT_ID] == "dcr.second.sig"
    assert config_entry.data[CONF_CLIENT_SECRET] == "second-secret"
    assert config_entry.data["token"]["refresh_token"] == "new-refresh"
    # a reauth never sends again on its own
    assert config_entry.data[CONF_OFFERED] is True


@pytest.mark.usefixtures("current_request_with_host")
async def test_reauth_local_keeps_endpoints(
    hass: HomeAssistant, entry_data, hass_client_no_auth, aioclient_mock
) -> None:
    local_entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=USER,
        data={**entry_data, CONF_URL: LOCAL_URL, CONF_PUBLIC_URL: LOCAL_PUBLIC_URL},
        title="Homaic Local",
    )
    local_entry.add_to_hass(hass)

    register_ok(aioclient_mock, url=f"{LOCAL_URL}/v1/register", client_id="dcr.local2.sig", secret="local2-secret")
    result = await local_entry.start_reauth_flow(hass)
    assert result["step_id"] == "reauth_confirm"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.EXTERNAL_STEP

    authorize = urlparse(result["url"])
    assert f"{authorize.scheme}://{authorize.netloc}{authorize.path}" == f"{LOCAL_PUBLIC_URL}/v1/authorize"

    result = await sign_in(
        hass, hass_client_no_auth, aioclient_mock, result, token_url=f"{LOCAL_URL}/v1/token"
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert local_entry.data[CONF_URL] == LOCAL_URL
    assert local_entry.data[CONF_PUBLIC_URL] == LOCAL_PUBLIC_URL
    assert local_entry.data[CONF_CLIENT_ID] == "dcr.local2.sig"
    assert local_entry.data[CONF_CLIENT_SECRET] == "local2-secret"


@pytest.mark.usefixtures("current_request_with_host")
async def test_reauth_other_account(hass: HomeAssistant, config_entry, hass_client_no_auth, aioclient_mock) -> None:
    register_ok(aioclient_mock, client_id="dcr.second.sig", secret="second-secret")
    result = await config_entry.start_reauth_flow(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    result = await sign_in(hass, hass_client_no_auth, aioclient_mock, result, sub="someone-else")
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "wrong_account"
    assert config_entry.data[CONF_CLIENT_ID] == CLIENT_ID
    assert config_entry.data[CONF_CLIENT_SECRET] == CLIENT_SECRET


@pytest.mark.usefixtures("current_request_with_host")
async def test_token_without_a_user(hass: HomeAssistant, hass_client_no_auth, aioclient_mock) -> None:
    register_ok(aioclient_mock)
    result = await pick_cloud(hass)
    result = await sign_in(hass, hass_client_no_auth, aioclient_mock, result, sub="")
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "oauth_error"
    assert not hass.config_entries.async_entries(DOMAIN)


def test_user_of() -> None:
    assert user_of(jwt_for(USER)) == USER
    assert user_of(jwt_for("")) is None
    assert user_of("no-dots") is None
    assert user_of("a.!!!.c") is None
    assert user_of("a.WzFd.c") is None  # a JSON list, not claims


def test_endpoints_helpers() -> None:
    assert normalize_base_url("  HTTP://192.168.1.50:3000/  ") == "http://192.168.1.50:3000"
    assert normalize_base_url("https://homaic.example.com") == "https://homaic.example.com"
    assert normalize_base_url("http://homeassistant.local:99999") is None
    assert is_loopback_host("http://localhost:3000") is True
    assert is_loopback_host("http://127.0.0.1:3000") is True
    assert is_loopback_host("http://127.1:3000") is True
    assert is_loopback_host("http://0x7f000001:3000") is True
    assert is_loopback_host("http://[::1]:3000") is True
    assert is_loopback_host("http://[::ffff:127.0.0.1]:3000") is True
    assert is_loopback_host("http://homeassistant.local:3000") is False
    assert is_loopback_host("http://192.168.1.50:3000") is False
    # Ambiguous numeric host is rejected
    assert normalize_base_url("http://127.0.0.999:3000") is None
    # Existing v0.3.5 entry with no URL fields defaults to homaic.io
    assert endpoints_of({}) == CLOUD_ENDPOINTS
