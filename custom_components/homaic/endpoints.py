"""Resolve Homaic endpoints for homaic.io (cloud) or Homaic Local."""

from __future__ import annotations

import ipaddress
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from homeassistant.const import CONF_URL

from .const import AUTHORIZE_URL, BRING_IN_URL, CONF_PUBLIC_URL, ISSUER, MCP_URL, REGISTER_URL, TOKEN_URL


@dataclass(frozen=True, slots=True)
class HomaicEndpoints:
    """All URLs one Homaic connection talks to."""

    register_url: str
    authorize_url: str
    token_url: str
    mcp_url: str
    bring_in_url: str
    is_local: bool


CLOUD_ENDPOINTS = HomaicEndpoints(
    register_url=REGISTER_URL,
    authorize_url=AUTHORIZE_URL,
    token_url=TOKEN_URL,
    mcp_url=MCP_URL,
    bring_in_url=BRING_IN_URL,
    is_local=False,
)


def normalize_base_url(raw: str) -> str | None:
    """Return a clean scheme://host[:port] base URL, or None if invalid."""
    text = raw.strip()
    if not text:
        return None
    try:
        parsed = urlsplit(text)
        _ = parsed.port
    except ValueError:
        return None
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https"):
        return None
    if not parsed.hostname or parsed.username is not None or parsed.password is not None:
        return None
    if parsed.query or parsed.fragment or parsed.path not in ("", "/"):
        return None
    return f"{scheme}://{parsed.netloc}"


def is_loopback_host(url: str) -> bool:
    """Whether a URL's host is localhost or a loopback IP address."""
    host = (urlsplit(url).hostname or "").lower().rstrip(".")
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def local_endpoints(base_url: str, public_url: str | None = None) -> HomaicEndpoints:
    """Endpoints for a Homaic Local instance.

    Server-to-server calls (register, token, MCP) use the address Home Assistant
    reached (`base_url`). Browser links (authorize, bring-in) use Homaic Local's
    configured public address (`public_url`) when present so sign-in never sends
    a browser to localhost.
    """
    base = base_url.rstrip("/")
    pub = (public_url or base).rstrip("/")
    return HomaicEndpoints(
        register_url=f"{base}/v1/register",
        authorize_url=f"{pub}/v1/authorize",
        token_url=f"{base}/v1/token",
        mcp_url=f"{base}/mcp/v1/mcp",
        bring_in_url=f"{pub}/inventory/bring-in",
        is_local=True,
    )


def endpoints_of(data: Mapping[str, Any]) -> HomaicEndpoints:
    """Endpoints for a config entry; entries with no URL stay on homaic.io."""
    base = data.get(CONF_URL)
    if not isinstance(base, str) or not base:
        return CLOUD_ENDPOINTS
    pub = data.get(CONF_PUBLIC_URL)
    return local_endpoints(base, pub if isinstance(pub, str) and pub else None)


def parse_oauth_metadata(oauth_meta: Any) -> str | None:
    """Return normalized issuer if OAuth metadata looks like Homaic, else None."""
    if not isinstance(oauth_meta, dict):
        return None
    raw_issuer = oauth_meta.get("issuer")
    if not isinstance(raw_issuer, str):
        return None
    issuer = normalize_base_url(raw_issuer)
    if issuer is None:
        return None
    if (
        oauth_meta.get("authorization_endpoint") != f"{issuer}/v1/authorize"
        or oauth_meta.get("token_endpoint") != f"{issuer}/v1/token"
        or oauth_meta.get("registration_endpoint") != f"{issuer}/v1/register"
    ):
        return None
    return issuer


def _origin_key(url: str) -> tuple[str, str, int]:
    """Return normalized (scheme, hostname, effective_port) for a valid http(s) URL."""
    parsed = urlsplit(url)
    scheme = parsed.scheme.lower()
    host = (parsed.hostname or "").lower().rstrip(".")
    port = parsed.port if parsed.port is not None else (443 if scheme == "https" else 80)
    return (scheme, host, port)


def _is_hosted_sign_in_origin(url: str) -> bool:
    """Whether a URL points at the hosted homaic.io sign-in origin."""
    hosted = _origin_key(ISSUER)
    cand = _origin_key(url)
    return cand == hosted or cand[1] == hosted[1]


def parse_discovery(
    entered_url: str, oauth_meta: Any, resource_meta: Any
) -> tuple[str | None, str | None]:
    """Validate Homaic Local OAuth + MCP discovery metadata.

    Returns (public_url, None) on success, or (None, error_key) on failure.
    """
    issuer = parse_oauth_metadata(oauth_meta)
    if issuer is None or not isinstance(resource_meta, dict):
        return None, "not_homaic"

    if _is_hosted_sign_in_origin(issuer):
        return None, "not_homaic"

    resource = resource_meta.get("resource")
    if not isinstance(resource, str) or not resource.endswith("/v1/mcp"):
        return None, "not_homaic"
    try:
        res_parsed = urlsplit(resource)
        _ = res_parsed.port
    except ValueError:
        return None, "not_homaic"
    if res_parsed.scheme.lower() not in ("http", "https") or not res_parsed.hostname:
        return None, "not_homaic"
    if res_parsed.username is not None or res_parsed.password is not None:
        return None, "not_homaic"

    auth_servers = resource_meta.get("authorization_servers")
    if not isinstance(auth_servers, list) or issuer not in [
        s.rstrip("/") for s in auth_servers if isinstance(s, str)
    ]:
        return None, "not_homaic"

    if is_loopback_host(issuer):
        return None, "public_url_localhost"

    if urlsplit(entered_url).scheme == "https" and urlsplit(issuer).scheme != "https":
        return None, "public_url_http"

    return issuer, None
