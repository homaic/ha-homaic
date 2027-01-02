"""Resolve Homaic endpoints for homaic.io (cloud) or Homaic Local."""

from __future__ import annotations

import ipaddress
import unicodedata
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


def _parse_ipv4_number(part: str) -> int | None:
    """Parse one WHATWG URL IPv4 component (decimal, 0x hex, or 0 octal)."""
    if not part:
        return None
    radix = 10
    digits = part
    if len(part) >= 2 and part[:2].lower() == "0x":
        radix = 16
        digits = part[2:]
        if not digits:
            return 0
    elif len(part) >= 2 and part[0] == "0":
        radix = 8
        digits = part[1:]
    try:
        return int(digits, radix)
    except ValueError:
        return None


def _parse_whatwg_ipv4(ascii_host: str) -> tuple[bool, str | None]:
    """Check if an ASCII host ends in a number per WHATWG URL IPv4 rules.

    Returns (is_ipv4_candidate, canonical_dotted_quad_or_None).
    If is_ipv4_candidate is True and the second item is None, the host is an
    ambiguous/malformed numeric address and must be rejected.
    """
    parts = ascii_host.split(".")
    if parts and parts[-1] == "":
        parts.pop()
    if not parts:
        return True, None
    last = parts[-1]
    # WHATWG "ends in a number": all ASCII digits, or 0x followed by hex digits
    ends_numeric = last.isascii() and (
        last.isdigit()
        or (len(last) >= 2 and last[:2].lower() == "0x" and all(c in "0123456789abcdefABCDEF" for c in last[2:]))
    )
    if not ends_numeric:
        return False, None
    if len(parts) > 4:
        return True, None
    nums: list[int] = []
    for part in parts:
        val = _parse_ipv4_number(part)
        if val is None or val < 0:
            return True, None
        nums.append(val)
    if any(n > 255 for n in nums[:-1]):
        return True, None
    if nums[-1] >= 256 ** (5 - len(nums)):
        return True, None
    ipv4 = nums[-1]
    for idx, n in enumerate(nums[:-1]):
        ipv4 += n * (256 ** (3 - idx))
    return True, str(ipaddress.IPv4Address(ipv4))


def canonical_host(url: str) -> str | None:
    """Return a browser-consistent canonical ASCII host, or None if ambiguous/invalid."""
    try:
        parsed = urlsplit(url)
        _ = parsed.port
    except ValueError:
        return None
    raw_host = parsed.hostname
    if not raw_host:
        return None

    # IPv6 literal
    if ":" in raw_host:
        try:
            addr = ipaddress.IPv6Address(raw_host)
        except ValueError:
            return None
        if addr.ipv4_mapped is not None:
            return str(addr.ipv4_mapped)
        return str(addr)

    # Normalize Unicode compatibility forms and IDNA dot separators (e.g. U+3002)
    normalized = unicodedata.normalize("NFKC", raw_host).strip()
    if not normalized or any(ord(ch) <= 0x20 or ch in "/\\?#@[]%" for ch in normalized):
        return None
    try:
        ascii_host = normalized.encode("idna").decode("ascii").lower()
    except UnicodeError:
        return None

    # Reject empty labels (other than a single trailing root dot)
    stripped = ascii_host[:-1] if ascii_host.endswith(".") else ascii_host
    if not stripped or ".." in stripped or stripped.startswith("."):
        return None

    is_ipv4, ipv4_str = _parse_whatwg_ipv4(ascii_host)
    if is_ipv4:
        return ipv4_str
    return stripped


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
    if canonical_host(text) is None:
        return None
    return f"{scheme}://{parsed.netloc}"


def is_loopback_host(url: str) -> bool:
    """Whether a URL's canonical host is localhost, loopback, or unspecified."""
    host = canonical_host(url)
    if host is None:
        return False
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        addr = ipaddress.ip_address(host)
        return addr.is_loopback or addr.is_unspecified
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


def _origin_key(url: str) -> tuple[str, str, int] | None:
    """Return canonical (scheme, canonical_host, effective_port), or None if ambiguous."""
    host = canonical_host(url)
    if host is None:
        return None
    parsed = urlsplit(url)
    scheme = parsed.scheme.lower()
    port = parsed.port if parsed.port is not None else (443 if scheme == "https" else 80)
    return (scheme, host, port)


def _is_hosted_sign_in_origin(url: str) -> bool:
    """Whether a URL points at the hosted homaic.io sign-in origin (fail closed on parse error)."""
    hosted = _origin_key(ISSUER)
    cand = _origin_key(url)
    if hosted is None or cand is None:
        return True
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
