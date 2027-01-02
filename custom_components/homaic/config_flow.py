"""Sign in with Homaic (homaic.io or Homaic Local)."""

from __future__ import annotations

import asyncio
import base64
import json
import logging
from collections.abc import Mapping
from typing import Any

from aiohttp import ClientError
import voluptuous as vol

from homeassistant.config_entries import SOURCE_REAUTH, ConfigFlowResult
from homeassistant.const import CONF_CLIENT_ID, CONF_CLIENT_SECRET, CONF_URL
from homeassistant.helpers import config_entry_oauth2_flow
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import (
    CLIENT_NAME,
    CONF_OFFERED,
    CONF_PUBLIC_URL,
    DOMAIN,
    WELL_KNOWN_MCP_PATH,
    WELL_KNOWN_OAUTH_PATH,
)
from .endpoints import (
    CLOUD_ENDPOINTS,
    HomaicEndpoints,
    endpoints_of,
    local_endpoints,
    normalize_base_url,
    parse_discovery,
    parse_oauth_metadata,
)
from .oauth import implementation

REGISTER_TIMEOUT_S = 10


def user_of(access_token: str) -> str | None:
    """The Homaic user an access token speaks for (its `sub`), unverified.

    Homaic verifies the token; this only tells two accounts apart."""
    try:
        part = access_token.split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
    except (IndexError, ValueError):
        return None
    sub = claims.get("sub") if isinstance(claims, dict) else None
    return sub if isinstance(sub, str) and sub else None


class OAuth2FlowHandler(config_entry_oauth2_flow.AbstractOAuth2FlowHandler, domain=DOMAIN):
    """Choose homaic.io or Homaic Local, register a client, then sign in."""

    DOMAIN = DOMAIN

    def __init__(self) -> None:
        super().__init__()
        self._endpoints: HomaicEndpoints = CLOUD_ENDPOINTS
        self._local_url: str | None = None
        self._public_url: str | None = None

    @property
    def logger(self) -> logging.Logger:
        return logging.getLogger(__name__)

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return self.async_show_menu(step_id="user", menu_options=["cloud", "local"])

    async def async_step_cloud(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        self._endpoints = CLOUD_ENDPOINTS
        self._local_url = None
        self._public_url = None
        return await self._async_register_and_authorize()

    async def async_step_local(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        suggested = ""
        if user_input is not None:
            suggested = str(user_input.get(CONF_URL, ""))
            base_url = normalize_base_url(suggested)
            if base_url is None:
                errors[CONF_URL] = "invalid_url"
            else:
                public_url, err = await self._async_discover_local(base_url)
                if err is not None:
                    errors[CONF_URL] = err
                else:
                    self._local_url = base_url
                    self._public_url = public_url
                    self._endpoints = local_endpoints(base_url, public_url)
                    return await self._async_register_and_authorize()

        schema = vol.Schema({vol.Required(CONF_URL, default=suggested): str})
        return self.async_show_form(
            step_id="local",
            data_schema=schema,
            errors=errors,
            description_placeholders={
                "example_mdns": "http://homeassistant.local:3000",
                "example_ip": "http://192.168.1.50:3000",
            },
        )

    async def _async_discover_local(self, base_url: str) -> tuple[str | None, str | None]:
        """Verify Homaic Local OAuth + MCP endpoints and read its public address."""
        session = async_get_clientsession(self.hass)
        try:
            async with asyncio.timeout(REGISTER_TIMEOUT_S):
                oauth_resp = await session.get(
                    f"{base_url}{WELL_KNOWN_OAUTH_PATH}",
                    allow_redirects=False,
                )
                if oauth_resp.status >= 300:
                    return None, "not_homaic"
                oauth_meta = await oauth_resp.json(content_type=None)
                if parse_oauth_metadata(oauth_meta) is None:
                    return None, "not_homaic"

                mcp_resp = await session.get(
                    f"{base_url}{WELL_KNOWN_MCP_PATH}",
                    allow_redirects=False,
                )
                if mcp_resp.status >= 300:
                    return None, "not_homaic"
                resource_meta = await mcp_resp.json(content_type=None)
        except (ClientError, TimeoutError):
            return None, "cannot_connect"
        except ValueError:
            return None, "not_homaic"

        return parse_discovery(base_url, oauth_meta, resource_meta)

    async def _async_register_and_authorize(self) -> ConfigFlowResult:
        redirect_uri = config_entry_oauth2_flow.async_get_redirect_uri(self.hass)
        try:
            async with asyncio.timeout(REGISTER_TIMEOUT_S):
                resp = await async_get_clientsession(self.hass).post(
                    self._endpoints.register_url,
                    allow_redirects=False,
                    json={
                        "client_name": CLIENT_NAME,
                        "redirect_uris": [redirect_uri],
                        "grant_types": ["authorization_code", "refresh_token"],
                    },
                )
                if resp.status >= 300:
                    self.logger.warning("Homaic refused the client (%s)", resp.status)
                    return self.async_abort(reason="cannot_register")
                client = await resp.json(content_type=None)
        except (ClientError, TimeoutError, ValueError):
            return self.async_abort(reason="cannot_connect")
        client_id = client.get("client_id") if isinstance(client, dict) else None
        client_secret = client.get("client_secret") if isinstance(client, dict) else None
        if not isinstance(client_id, str) or not isinstance(client_secret, str):
            return self.async_abort(reason="cannot_register")
        self.async_register_implementation(
            self.hass,
            implementation(
                self.hass,
                client_id,
                client_secret,
                authorize_url=self._endpoints.authorize_url,
                token_url=self._endpoints.token_url,
            ),
        )
        return await super().async_step_user(None)

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is None:
            return self.async_show_form(step_id="reauth_confirm")
        reauth_entry = self._get_reauth_entry()
        self._endpoints = endpoints_of(reauth_entry.data)
        local_url = reauth_entry.data.get(CONF_URL)
        public_url = reauth_entry.data.get(CONF_PUBLIC_URL)
        self._local_url = local_url if isinstance(local_url, str) and local_url else None
        self._public_url = public_url if isinstance(public_url, str) and public_url else None
        return await self._async_register_and_authorize()

    async def async_oauth_create_entry(self, data: dict[str, Any]) -> ConfigFlowResult:
        user = user_of(data["token"].get("access_token", ""))
        if user is None:
            return self.async_abort(reason="oauth_error")
        await self.async_set_unique_id(user)
        creds: dict[str, Any] = {
            CONF_CLIENT_ID: self.flow_impl.client_id,
            CONF_CLIENT_SECRET: self.flow_impl.client_secret,
        }
        if self._local_url:
            creds[CONF_URL] = self._local_url
            if self._public_url:
                creds[CONF_PUBLIC_URL] = self._public_url
        if self.source == SOURCE_REAUTH:
            self._abort_if_unique_id_mismatch(reason="wrong_account")
            return self.async_update_reload_and_abort(
                self._get_reauth_entry(), data_updates={**data, **creds}
            )
        self._abort_if_unique_id_configured()
        title = "Homaic Local" if self._endpoints.is_local else "Homaic"
        return self.async_create_entry(title=title, data={**data, **creds, CONF_OFFERED: False})
