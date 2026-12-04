import ipaddress
import logging
import socket
from typing import Iterable, List, Optional
from urllib.parse import urlparse

from . import env_validator


LOGGER = logging.getLogger("webhook_dispatcher.ssrf_guard")


_IMDS_V6_NET = ipaddress.ip_network("fd00:ec2::/32")


class SsrfRejected(Exception):
    pass


def _is_disallowed_address(addr_str: str) -> bool:
    try:
        addr = ipaddress.ip_address(addr_str)
    except ValueError:
        return True

    if (
        addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_unspecified
        or addr.is_multicast
        or addr.is_reserved
    ):
        return True

    if isinstance(addr, ipaddress.IPv6Address) and addr in _IMDS_V6_NET:
        return True

    return False


def is_private_address(addr_str: str) -> bool:
    return _is_disallowed_address(addr_str)


def resolve_url_addresses(url: str) -> List[str]:
    parsed = urlparse(url)
    host = parsed.hostname
    if not host:
        raise SsrfRejected(f"url has no host: {url!r}")

    try:
        results = socket.getaddrinfo(
            host,
            None,
            type=socket.SOCK_STREAM,
        )
    except socket.gaierror as exc:
        raise SsrfRejected(f"DNS resolution failed for {host!r}: {exc}")

    addrs: List[str] = []
    seen = set()
    for family, _socktype, _proto, _canonname, sockaddr in results:
        if family == socket.AF_INET:
            ip_str = sockaddr[0]
        elif family == socket.AF_INET6:
            ip_str = sockaddr[0]
            if "%" in ip_str:
                ip_str = ip_str.split("%", 1)[0]
        else:
            continue
        if ip_str in seen:
            continue
        seen.add(ip_str)
        addrs.append(ip_str)

    if not addrs:
        raise SsrfRejected(
            f"no usable address family in getaddrinfo result for {host!r}"
        )
    return addrs


def assert_url_safe(
    url: str,
    *,
    resolved_addresses: Optional[Iterable[str]] = None,
) -> List[str]:
    if env_validator.bool_var("SEA_ALLOW_INTERNAL_WEBHOOKS", default=False):
        return list(resolved_addresses) if resolved_addresses is not None else []

    addrs = (
        list(resolved_addresses)
        if resolved_addresses is not None
        else resolve_url_addresses(url)
    )

    rejected = [a for a in addrs if _is_disallowed_address(a)]
    if rejected:
        raise SsrfRejected(
            f"refusing to dispatch to {url!r}: resolved address(es) "
            f"{rejected} are in a private / loopback / link-local / "
            f"IMDS range"
        )
    return addrs
