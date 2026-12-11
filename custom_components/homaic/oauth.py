"""Homaic's OAuth: authorization code with PKCE and a client secret."""

from __future__ import annotations

from homeassistant.core import HomeAssistant
from homeassistant.helpers.config_entry_oauth2_flow import LocalOAuth2ImplementationWithPkce

from .const import DOMAIN, endpoints_for


class HomaicImplementation(LocalOAuth2ImplementationWithPkce):
    """The one way in: Sign in with Homaic."""

    @property
    def name(self) -> str:
        return "Homaic"


def implementation(
    hass: HomeAssistant,
    client_id: str,
    client_secret: str,
    server_url: str | None = None,
) -> HomaicImplementation:
    endpoints = endpoints_for(server_url)
    return HomaicImplementation(
        hass,
        DOMAIN,
        client_id,
        endpoints.authorize_url,
        endpoints.token_url,
        client_secret=client_secret,
    )
