"""
RAISE (Research Assessment Intelligence & Semantic Extraction)
Security Subsystem — Real Client IP & Edge Header Resolver
Resolves real client WAN IPs and Nginx / Cloudflare proxy headers with defensive precedence.
"""

import ipaddress
import os
from typing import Any, Dict, Optional

_LOOPBACK_PROXIES = {"127.0.0.1", "::1", "localhost"}


def _is_trusted_proxy_ip(socket_ip: str) -> bool:
    if socket_ip in _LOOPBACK_PROXIES:
        return True
    raw_trusted = os.getenv("RAISE_TRUSTED_PROXIES", "").strip()
    if not raw_trusted:
        return False
    try:
        addr = ipaddress.ip_address(socket_ip)
    except ValueError:
        return False
    for token in raw_trusted.split(","):
        entry = token.strip()
        if not entry:
            continue
        try:
            if "/" in entry:
                if addr in ipaddress.ip_network(entry, strict=False):
                    return True
            elif addr == ipaddress.ip_address(entry):
                return True
        except ValueError:
            continue
    return False


def resolve_client_ip(scope: Dict[str, Any], headers: Optional[Dict[str, str]] = None) -> str:
    """
    Defensively extracts the real client IP address.
    Only trusts proxy headers (CF-Connecting-IP, X-Forwarded-For, X-Real-IP)
    when the incoming socket originates from a trusted loopback or configured proxy
    (e.g. local Nginx, Docker Nginx listed in RAISE_TRUSTED_PROXIES, or cloudflared).
    Direct or LAN connections use the raw socket IP.
    """
    if headers is None:
        raw_headers = scope.get("headers", [])
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in raw_headers}

    client = scope.get("client")
    socket_ip = (
        str(client[0]).strip()
        if client and isinstance(client, (list, tuple)) and len(client) > 0 and client[0]
        else "127.0.0.1"
    )

    if _is_trusted_proxy_ip(socket_ip):
        cf_ip = headers.get("cf-connecting-ip")
        if cf_ip and cf_ip.strip():
            return cf_ip.strip()

        xff = headers.get("x-forwarded-for")
        if xff and xff.strip():
            parts = [p.strip() for p in xff.split(",") if p.strip()]
            if parts:
                return parts[0]

        x_real = headers.get("x-real-ip")
        if x_real and x_real.strip():
            return x_real.strip()

    return socket_ip


def extract_edge_telemetry(headers: Dict[str, str]) -> Dict[str, str]:
    """
    Extracts edge proxy / Cloudflare telemetry headers for tracking and session identification.
    """
    return {
        "country": headers.get("cf-ipcountry", "LOCAL").strip().upper() or "LOCAL",
        "ray_id": (headers.get("cf-ray") or headers.get("x-request-id") or "LOCAL_DIRECT").strip() or "LOCAL_DIRECT",
        "platform_hint": headers.get("sec-ch-ua-platform", "").strip().replace('"', ""),
        "forwarded_proto": headers.get("x-forwarded-proto", "").strip().lower(),
    }
