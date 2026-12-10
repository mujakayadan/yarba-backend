"""Normalize job URLs before description extraction."""

from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlparse, urlunparse

from core.utils.url import url_has_domain

_BLOCKED_HOSTNAMES = frozenset({"localhost", "metadata.google.internal"})


def _is_blocked_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Return True if an IP address is loopback, private, link-local, or reserved."""
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def validate_safe_external_url(url: str) -> str:
    """Validate that a URL targets a public HTTP(S) host (SSRF protection)."""
    parsed = urlparse(url)
    scheme = parsed.scheme.lower()
    if scheme not in {"http", "https"}:
        raise ValueError(f"Unsupported URL scheme: {parsed.scheme or 'none'}")

    hostname = (parsed.hostname or "").strip().lower().rstrip(".")
    if not hostname:
        raise ValueError("URL must include a hostname")

    if (
        hostname in _BLOCKED_HOSTNAMES
        or hostname.endswith(".local")
        or hostname.endswith(".internal")
    ):
        raise ValueError(f"Blocked internal hostname: {hostname}")

    try:
        literal_ip = ipaddress.ip_address(hostname)
    except ValueError:
        literal_ip = None

    if literal_ip is not None:
        if _is_blocked_ip(literal_ip):
            raise ValueError(f"Blocked non-public IP address: {hostname}")
        return url

    port = parsed.port or (443 if scheme == "https" else 80)
    try:
        addr_infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise ValueError(f"Unable to resolve hostname: {hostname}") from exc

    if not addr_infos:
        raise ValueError(f"No DNS records found for hostname: {hostname}")

    for _, _, _, _, sockaddr in addr_infos:
        resolved_ip_str = sockaddr[0]
        resolved_ip = ipaddress.ip_address(resolved_ip_str)
        if _is_blocked_ip(resolved_ip):
            raise ValueError(
                f"Blocked hostname '{hostname}' resolving to non-public IP {resolved_ip_str}"
            )

    return url


def job_posting_url_for_extraction(job_url: str) -> str:
    """Return a URL suitable for scraping the job description.

    Some ATS links (e.g. Workday) point at ``/apply`` application flows.
    Extraction needs the posting page instead.
    """
    parsed = urlparse(job_url)
    path = parsed.path.rstrip("/")

    if url_has_domain(job_url, "myworkdayjobs.com") and path.endswith("/apply"):
        path = path[: -len("/apply")]
        return urlunparse((parsed.scheme, parsed.netloc, path, "", "", ""))

    return job_url
