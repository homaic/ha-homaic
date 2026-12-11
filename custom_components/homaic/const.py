"""Constants and server endpoint resolution for the Homaic integration."""

from __future__ import annotations

from dataclasses import dataclass
import ipaddress
from typing import Final
from urllib.parse import urlsplit

DOMAIN: Final = "homaic"

ISSUER: Final = "https://app.homaic.io"
REGISTER_URL: Final = f"{ISSUER}/v1/register"
AUTHORIZE_URL: Final = f"{ISSUER}/v1/authorize"
TOKEN_URL: Final = f"{ISSUER}/v1/token"
BRING_IN_URL: Final = f"{ISSUER}/inventory/bring-in"
MCP_URL: Final = "https://mcp.homaic.io/v1/mcp"

CONF_SERVER_URL: Final = "server_url"

_CGNAT_NET: Final = ipaddress.ip_network("100.64.0.0/10")
_LOCAL_SUFFIXES: Final = (".localhost", ".local", ".lan", ".internal", ".home.arpa", ".ts.net")


@dataclass(frozen=True, slots=True)
class Endpoints:
    """Resolved OAuth, dashboard, and MCP endpoints for one Homaic server."""

    issuer: str
    register_url: str
    authorize_url: str
    token_url: str
    bring_in_url: str
    mcp_url: str


def _is_local_host(hostname: str) -> bool:
    """True for loopback, private LAN, Tailscale CGNAT, or local DNS names."""
    host = hostname.lower().rstrip(".")
    if host == "localhost" or host.endswith(_LOCAL_SUFFIXES) or "." not in host:
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    if ip.is_loopback or ip.is_private or ip.is_link_local:
        return True
    return isinstance(ip, ipaddress.IPv4Address) and ip in _CGNAT_NET


def normalize_server_url(raw: str | None) -> str:
    """Validate and normalize a Homaic server origin. Empty defaults to hosted ISSUER."""
    text = (raw or "").strip().rstrip("/")
    if not text:
        return ISSUER
    parsed = urlsplit(text)
    scheme = parsed.scheme.lower()
    if scheme not in ("https", "http"):
        raise ValueError("invalid_scheme")
    if parsed.username or parsed.password:
        raise ValueError("credentials_not_allowed")
    if parsed.path or parsed.query or parsed.fragment:
        raise ValueError("origin_only")
    hostname = parsed.hostname
    if not hostname:
        raise ValueError("missing_host")
    port = parsed.port  # raises ValueError on out-of-range or non-numeric port
    if scheme == "http" and not _is_local_host(hostname):
        raise ValueError("https_required")
    host_out = f"[{hostname}]" if ":" in hostname else hostname.lower()
    default_port = (scheme == "https" and port == 443) or (scheme == "http" and port == 80)
    netloc = host_out if (port is None or default_port) else f"{host_out}:{port}"
    return f"{scheme}://{netloc}"


def endpoints_for(server_url: str | None = None) -> Endpoints:
    """Resolve OAuth, bring-in, and MCP endpoints for hosted or self-hosted Homaic."""
    base = normalize_server_url(server_url)
    if base == ISSUER:
        return Endpoints(
            issuer=ISSUER,
            register_url=REGISTER_URL,
            authorize_url=AUTHORIZE_URL,
            token_url=TOKEN_URL,
            bring_in_url=BRING_IN_URL,
            mcp_url=MCP_URL,
        )
    return Endpoints(
        issuer=base,
        register_url=f"{base}/v1/register",
        authorize_url=f"{base}/v1/authorize",
        token_url=f"{base}/v1/token",
        bring_in_url=f"{base}/inventory/bring-in",
        mcp_url=f"{base}/mcp/v1/mcp",
    )

# The name Homaic shows on its consent page and under Settings, Your AI.
CLIENT_NAME: Final = "Home Assistant"
TOOL: Final = "devices_offer"
# a battery low, a filter due, water found (signals.py)
SIGNAL_TOOL: Final = "signal_offer"

# Homaic's own limits (devices_offer): more is refused there, so it is
# refused here first, never cut.
MAX_DEVICES: Final = 2000
MAX_BODY_BYTES: Final = 1024 * 1024

# The entity domains that name a device's kind. Homaic accepts these and no
# others (apps/mcp-server/lib/ha-kinds.js).
KIND_DOMAINS: Final = frozenset(
    {
        "lock",
        "climate",
        "camera",
        "media_player",
        "fan",
        "light",
        "cover",
        "vacuum",
        "switch",
        "binary_sensor",
        "sensor",
    }
)

CONF_OFFERED: Final = "offered"
SERVICE_SEND: Final = "send_devices"
