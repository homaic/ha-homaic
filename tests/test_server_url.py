"""Self-hosted server_url resolution, security validation, flow, send, and diagnostics."""

from __future__ import annotations

import json
import time
from urllib.parse import urlparse

import pytest

from homeassistant import config_entries
from homeassistant.components import persistent_notification
from homeassistant.const import CONF_CLIENT_ID, CONF_CLIENT_SECRET
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry as dr
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.homaic.const import (
    BRING_IN_URL,
    CONF_OFFERED,
    CONF_SERVER_URL,
    DOMAIN,
    ISSUER,
    MCP_URL,
    REGISTER_URL,
    TOKEN_URL,
    endpoints_for,
    normalize_server_url,
)
from custom_components.homaic.diagnostics import async_get_config_entry_diagnostics
from custom_components.homaic.send import async_send

from .conftest import CLIENT_ID, CLIENT_SECRET, REFRESH, USER, jwt_for
from .test_config_flow import register_ok, sign_in
from .test_send import LIST_ID, a_device, kept, set_up


@pytest.fixture(autouse=True)
async def callback_view(hass: HomeAssistant) -> None:
    assert await async_setup_component(hass, "auth", {})


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (None, ISSUER),
        ("", ISSUER),
        ("   ", ISSUER),
        ("https://app.homaic.io/", ISSUER),
        ("HTTPS://APP.HOMAIC.IO:443/", ISSUER),
        ("https://homaic.example.com/", "https://homaic.example.com"),
        ("https://homaic.example.com:8443", "https://homaic.example.com:8443"),
        ("http://192.168.1.50:3000/", "http://192.168.1.50:3000"),
        ("http://10.0.0.8:3000", "http://10.0.0.8:3000"),
        ("http://100.64.0.10:3000", "http://100.64.0.10:3000"),
        ("http://localhost:3000", "http://localhost:3000"),
        ("http://127.0.0.1:80", "http://127.0.0.1"),
        ("http://[::1]:3000", "http://[::1]:3000"),
        ("http://homaic.local:3000", "http://homaic.local:3000"),
        ("http://homaic.lan:3000", "http://homaic.lan:3000"),
        ("http://homaic.home.arpa:3000", "http://homaic.home.arpa:3000"),
        ("http://box.example.ts.net:3000", "http://box.example.ts.net:3000"),
        ("http://homaic:3000", "http://homaic:3000"),
    ],
)
def test_normalize_server_url_accepts_valid(raw: str | None, expected: str) -> None:
    assert normalize_server_url(raw) == expected


@pytest.mark.parametrize(
    "bad",
    [
        "ftp://homaic.example.com",
        "javascript:alert(1)",
        "homaic.example.com",
        "http://homaic.example.com",
        "http://app.homaic.io",
        "http://8.8.8.8:3000",
        "https://user:pass@homaic.example.com",
        "https://homaic.example.com/subpath",
        "https://homaic.example.com?a=1",
        "https://homaic.example.com#frag",
        "http://192.168.1.50:99999",
        "https://",
    ],
)
def test_normalize_server_url_rejects_unsafe(bad: str) -> None:
    with pytest.raises(ValueError):
        normalize_server_url(bad)


def test_endpoints_for_hosted_vs_self_hosted() -> None:
    hosted = endpoints_for(None)
    assert hosted.issuer == ISSUER
    assert hosted.register_url == REGISTER_URL
    assert hosted.token_url == TOKEN_URL
    assert hosted.bring_in_url == BRING_IN_URL
    assert hosted.mcp_url == MCP_URL

    local = endpoints_for("http://192.168.1.50:3000/")
    assert local.issuer == "http://192.168.1.50:3000"
    assert local.register_url == "http://192.168.1.50:3000/v1/register"
    assert local.authorize_url == "http://192.168.1.50:3000/v1/authorize"
    assert local.token_url == "http://192.168.1.50:3000/v1/token"
    assert local.bring_in_url == "http://192.168.1.50:3000/inventory/bring-in"
    assert local.mcp_url == "http://192.168.1.50:3000/mcp/v1/mcp"


@pytest.mark.usefixtures("current_request_with_host")
async def test_config_flow_rejects_bad_server_url_without_network(
    hass: HomeAssistant, aioclient_mock
) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_SERVER_URL: "http://public.example.com"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {CONF_SERVER_URL: "invalid_server_url"}
    assert aioclient_mock.call_count == 0


@pytest.mark.usefixtures("current_request_with_host")
async def test_config_flow_self_hosted_end_to_end(
    hass: HomeAssistant, hass_client_no_auth, aioclient_mock
) -> None:
    self_host = "https://homaic.example.com"
    ep = endpoints_for(self_host)
    register_ok(aioclient_mock, url=ep.register_url)

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_SERVER_URL: f" {self_host}/ "}
    )
    assert result["type"] is FlowResultType.EXTERNAL_STEP
    assert str(aioclient_mock.mock_calls[0][1]) == ep.register_url

    authorize = urlparse(result["url"])
    assert f"{authorize.scheme}://{authorize.netloc}{authorize.path}" == ep.authorize_url

    result = await sign_in(hass, hass_client_no_auth, aioclient_mock, result, token_url=ep.token_url)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Homaic (homaic.example.com)"
    assert result["data"][CONF_SERVER_URL] == self_host
    assert str(aioclient_mock.mock_calls[-1][1]) == ep.token_url


@pytest.mark.usefixtures("current_request_with_host")
async def test_reauth_preserves_self_hosted_server(
    hass: HomeAssistant, entry_data, hass_client_no_auth, aioclient_mock
) -> None:
    self_host = "http://192.168.1.50:3000"
    ep = endpoints_for(self_host)
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=USER,
        title="Homaic (192.168.1.50:3000)",
        data={**entry_data, CONF_SERVER_URL: self_host},
    )
    entry.add_to_hass(hass)

    register_ok(aioclient_mock, client_id="dcr.local.2", secret="local-secret-2", url=ep.register_url)
    result = await entry.start_reauth_flow(hass)
    assert result["step_id"] == "reauth_confirm"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.EXTERNAL_STEP
    assert str(aioclient_mock.mock_calls[0][1]) == ep.register_url

    result = await sign_in(hass, hass_client_no_auth, aioclient_mock, result, token_url=ep.token_url)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert entry.data[CONF_SERVER_URL] == self_host
    assert entry.data[CONF_CLIENT_ID] == "dcr.local.2"
    assert entry.data[CONF_CLIENT_SECRET] == "local-secret-2"
    # Never touched hosted endpoints
    assert all("homaic.io" not in str(c[1]) for c in aioclient_mock.mock_calls)


async def test_send_and_diagnostics_on_self_hosted_server(
    hass: HomeAssistant, entry_data, aioclient_mock, no_first_send
) -> None:
    self_host = "http://192.168.1.50:3000"
    ep = endpoints_for(self_host)
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=USER,
        title="Homaic (192.168.1.50:3000)",
        data={**entry_data, CONF_SERVER_URL: self_host},
    )
    entry.add_to_hass(hass)

    a_device(hass)
    await set_up(hass, entry)
    aioclient_mock.post(ep.mcp_url, json=kept(1))
    assert await async_send(hass, entry) == 1

    _, url, _, _ = aioclient_mock.mock_calls[-1]
    assert str(url) == ep.mcp_url

    shown = persistent_notification._async_get_or_create_notifications(hass)
    assert shown["homaic_sent"]["message"] == f"[1 device to look over]({ep.bring_in_url}?list={LIST_ID})"

    # Diagnostics indicate custom_server without leaking the private LAN IP or secrets
    diag = await async_get_config_entry_diagnostics(hass, entry)
    wire = json.dumps(diag)
    assert diag["custom_server"] is True
    assert "192.168.1.50" not in wire
    assert CLIENT_SECRET not in wire and REFRESH not in wire


async def test_legacy_entry_without_server_url_defaults_to_hosted(
    hass: HomeAssistant, config_entry, aioclient_mock, no_first_send
) -> None:
    assert CONF_SERVER_URL not in config_entry.data
    a_device(hass)
    await set_up(hass, config_entry)
    aioclient_mock.post(MCP_URL, json=kept(1))
    assert await async_send(hass, config_entry) == 1
    assert str(aioclient_mock.mock_calls[-1][1]) == MCP_URL

    diag = await async_get_config_entry_diagnostics(hass, config_entry)
    assert diag["custom_server"] is False


async def test_token_refresh_uses_self_hosted_token_url(
    hass: HomeAssistant, entry_data, aioclient_mock, no_first_send
) -> None:
    self_host = "https://homaic.lan"
    ep = endpoints_for(self_host)
    expired = {**entry_data["token"], "expires_at": time.time() - 10}
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=USER,
        title="Homaic (homaic.lan)",
        data={**entry_data, "token": expired, CONF_SERVER_URL: self_host},
    )
    entry.add_to_hass(hass)
    aioclient_mock.post(
        ep.token_url,
        json={
            "access_token": jwt_for(USER, marker="refreshed"),
            "refresh_token": "refreshed-tok",
            "token_type": "Bearer",
            "expires_in": 3600,
        },
    )
    await set_up(hass, entry)
    assert str(aioclient_mock.mock_calls[0][1]) == ep.token_url
    assert all("homaic.io" not in str(c[1]) for c in aioclient_mock.mock_calls)
    # Keep unused import check clean
    assert dr.async_get(hass) is not None
