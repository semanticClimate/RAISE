"""Unit tests for Nginx reverse proxy configuration and trusted proxy IP resolution."""

from __future__ import annotations

import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from src.security.ip_resolver import extract_edge_telemetry, resolve_client_ip


def test_nginx_config_enforces_https_rate_limits_and_sse_unbuffered() -> None:
    conf_path = BACKEND_DIR / "deploy" / "nginx" / "raise.conf"
    compose_path = BACKEND_DIR / "deploy" / "nginx" / "docker-compose.nginx.yml"

    assert conf_path.is_file()
    assert compose_path.is_file()

    text = conf_path.read_text(encoding="utf-8")
    assert text.count("{") == text.count("}"), "Unbalanced braces in raise.conf"
    assert "listen 443 ssl http2;" in text
    assert "return 301 https://$host$request_uri;" in text
    assert "limit_req_zone $binary_remote_addr zone=raise_api_limit" in text
    assert "limit_req_zone $binary_remote_addr zone=raise_chat_limit" in text
    assert "limit_req_status 429;" in text
    assert "proxy_buffering off;" in text
    assert "proxy_set_header Upgrade $http_upgrade;" in text
    assert "X-Forwarded-Proto $scheme;" in text


def test_resolve_client_ip_supports_configured_nginx_cidr_while_blocking_spoofs(monkeypatch) -> None:
    headers = {
        "x-forwarded-for": "203.0.113.99, 172.18.0.5",
        "x-real-ip": "203.0.113.99",
        "x-forwarded-proto": "https",
        "x-request-id": "req-nginx-01",
    }

    # Without RAISE_TRUSTED_PROXIES, non-loopback Docker bridge IP is NOT trusted (anti-spoofing preserved)
    monkeypatch.delenv("RAISE_TRUSTED_PROXIES", raising=False)
    assert resolve_client_ip({"client": ("172.18.0.5", 443)}, headers) == "172.18.0.5"

    # When Docker Nginx subnet is explicitly configured, forwarded client IP is honored
    monkeypatch.setenv("RAISE_TRUSTED_PROXIES", "172.16.0.0/12")
    assert resolve_client_ip({"client": ("172.18.0.5", 443)}, headers) == "203.0.113.99"

    # Arbitrary untrusted public IP still cannot spoof headers
    assert resolve_client_ip({"client": ("198.51.100.44", 5555)}, headers) == "198.51.100.44"

    telem = extract_edge_telemetry(headers)
    assert telem["ray_id"] == "req-nginx-01"
    assert telem["forwarded_proto"] == "https"
