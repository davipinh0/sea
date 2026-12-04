import ipaddress
import socket
import threading
from contextlib import contextmanager
from typing import Iterator
from urllib.parse import urlsplit

import requests


_BLOCKED_HOSTNAMES = frozenset({
    "localhost",
    "redis",
    "db",
    "api",
    "admin",
    "celery-worker",
    "sea-redis",
    "sea-db",
    "sea-api",
    "sea-admin",
    "sea-celery",
})


class BlockedDestinationError(requests.RequestException):
    pass


_DNS_PINS = threading.local()

_ORIGINAL_GETADDRINFO = socket.getaddrinfo


def _pinned_getaddrinfo(host, port, *args, **kwargs):
    entries = getattr(_DNS_PINS, "entries", None)
    if entries and host is not None:
        pinned = entries.get(host.lower())
        if pinned is not None:
            host = pinned
    return _ORIGINAL_GETADDRINFO(host, port, *args, **kwargs)


socket.getaddrinfo = _pinned_getaddrinfo


@contextmanager
def pinned_host(hostname: str, ip: str) -> Iterator[None]:
    entries = getattr(_DNS_PINS, "entries", None)
    if entries is None:
        entries = {}
        _DNS_PINS.entries = entries
    key = hostname.lower()
    had_prior = key in entries
    prior = entries.get(key)
    entries[key] = ip
    try:
        yield
    finally:
        if had_prior:
            entries[key] = prior
        else:
            entries.pop(key, None)


def _is_blocked_ip(ip: ipaddress._BaseAddress) -> bool:
    return (
        ip.is_loopback
        or ip.is_link_local
        or ip.is_private
        or ip.is_reserved
        or ip.is_multicast
        or ip.is_unspecified
    )


def assert_url_allowed(url: str) -> str:
    parts = urlsplit(url)
    scheme = (parts.scheme or "").lower()
    hostname = (parts.hostname or "").lower()

    if scheme not in ("http", "https"):
        raise BlockedDestinationError(
            f"Blocked: only http/https URLs are permitted, got scheme {scheme!r}"
        )
    if not hostname:
        raise BlockedDestinationError("Blocked: URL has no hostname")
    if hostname in _BLOCKED_HOSTNAMES:
        raise BlockedDestinationError(
            f"Blocked: hostname {hostname!r} is reserved for internal services"
        )

    try:
        literal_ip = ipaddress.ip_address(hostname)
    except ValueError:
        literal_ip = None

    if literal_ip is not None:
        if _is_blocked_ip(literal_ip):
            raise BlockedDestinationError(
                f"Blocked: destination {hostname} is a private or internal address"
            )
        return hostname

    try:
        infos = socket.getaddrinfo(hostname, None)
    except socket.gaierror as exc:
        raise BlockedDestinationError(
            f"Blocked: cannot resolve hostname {hostname!r}: {exc}"
        )

    safe_ip: str | None = None
    for _family, _type, _proto, _canon, sockaddr in infos:
        ip_str = sockaddr[0]
        if "%" in ip_str:
            ip_str = ip_str.split("%", 1)[0]
        try:
            ip = ipaddress.ip_address(ip_str)
        except ValueError:
            continue
        if _is_blocked_ip(ip):
            raise BlockedDestinationError(
                f"Blocked: {hostname!r} resolves to {ip_str}, which is a private or internal address"
            )
        if safe_ip is None:
            safe_ip = ip_str

    if safe_ip is None:
        raise BlockedDestinationError(
            f"Blocked: no usable address returned for {hostname!r}"
        )
    return safe_ip
