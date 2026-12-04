from __future__ import annotations

import os
import re
import ssl
from dataclasses import dataclass
from urllib.parse import urlparse

_USERNAME = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_DISABLED = 0x2
_IN_CHAIN = "1.2.840.113556.1.4.1941"


class AdError(Exception):
    pass


@dataclass(frozen=True)
class AdConfig:
    servers: tuple[str, ...]
    starttls: bool
    domain: str
    base_dn: str
    group_dn: str | None
    ca_bundle: str | None
    timeout: float


@dataclass(frozen=True)
class AdUser:
    username: str
    full_name: str | None
    email: str | None


def config() -> AdConfig | None:
    raw = (os.environ.get("SEA_AD_URL") or "").strip()
    if not raw:
        return None
    servers = tuple(s.strip() for s in raw.split(",") if s.strip())
    starttls = (os.environ.get("SEA_AD_STARTTLS") or "").strip().lower() in ("1", "true", "sim")
    for s in servers:
        scheme = urlparse(s).scheme
        if scheme == "ldap" and not starttls:
            raise AdError("ldap:// sem StartTLS manda a senha aberta: use ldaps:// ou "
                          "SEA_AD_STARTTLS=true.")
        if scheme not in ("ldap", "ldaps"):
            raise AdError(f"SEA_AD_URL inválido: {s}")
    domain = (os.environ.get("SEA_AD_DOMAIN") or "").strip()
    base_dn = (os.environ.get("SEA_AD_BASE_DN") or "").strip()
    if not domain or not base_dn:
        raise AdError("Falta configurar SEA_AD_DOMAIN e SEA_AD_BASE_DN.")
    try:
        timeout = float(os.environ.get("SEA_AD_TIMEOUT") or 10)
    except ValueError:
        timeout = 10.0
    return AdConfig(servers=servers, starttls=starttls, domain=domain, base_dn=base_dn,
                    group_dn=(os.environ.get("SEA_AD_GROUP_DN") or "").strip() or None,
                    ca_bundle=(os.environ.get("SEA_AD_CA_BUNDLE") or "").strip() or None,
                    timeout=min(max(timeout, 2.0), 60.0))


def enabled() -> bool:
    try:
        return config() is not None
    except AdError:
        return True


def _bind_name(cfg: AdConfig, username: str) -> str:
    if cfg.domain.startswith("@"):
        return f"{username}{cfg.domain}"
    return f"{cfg.domain}\\{username}"


def _connect(cfg: AdConfig, bind_name: str, password: str):
    import ldap3
    from ldap3.core.exceptions import LDAPException, LDAPSocketOpenError

    tls = ldap3.Tls(validate=ssl.CERT_REQUIRED, version=ssl.PROTOCOL_TLS_CLIENT,
                    ca_certs_file=cfg.ca_bundle)
    servers = []
    for url in cfg.servers:
        parsed = urlparse(url)
        servers.append(ldap3.Server(parsed.hostname, port=parsed.port,
                                    use_ssl=parsed.scheme == "ldaps", tls=tls,
                                    connect_timeout=cfg.timeout, get_info=ldap3.NONE))
    pool = ldap3.ServerPool(servers, ldap3.FIRST, active=1, exhaust=True)
    conn = ldap3.Connection(pool, user=bind_name, password=password,
                            authentication=ldap3.SIMPLE, receive_timeout=cfg.timeout,
                            raise_exceptions=False)
    try:
        if cfg.starttls:
            conn.open()
            if not conn.start_tls():
                raise AdError("O AD não aceitou o StartTLS.")
        if not conn.bind():
            return None
    except LDAPSocketOpenError as exc:
        raise AdError(f"Sem conexão com o AD: {exc}") from None
    except LDAPException as exc:
        raise AdError(f"Erro no AD: {type(exc).__name__}") from None
    return conn


def authenticate(username: str, password: str) -> AdUser | None:
    from ldap3.utils.conv import escape_filter_chars

    cfg = config()
    if cfg is None:
        raise AdError("O login pelo AD não está configurado.")
    username = (username or "").strip()
    if not password or not _USERNAME.match(username):
        return None
    conn = _connect(cfg, _bind_name(cfg, username), password)
    if conn is None:
        return None
    try:
        account = escape_filter_chars(username)
        search = f"(&(objectCategory=person)(objectClass=user)(sAMAccountName={account}))"
        if cfg.group_dn:
            search = (f"(&(objectCategory=person)(objectClass=user)(sAMAccountName={account})"
                      f"(memberOf:{_IN_CHAIN}:={escape_filter_chars(cfg.group_dn)}))")
        conn.search(cfg.base_dn, search,
                    attributes=["sAMAccountName", "displayName", "mail", "userAccountControl"],
                    size_limit=2)
        entries = [e for e in (conn.response or []) if e.get("type") == "searchResEntry"]
        if len(entries) != 1:
            return None
        attrs = entries[0].get("attributes", {})
        if int(_first(attrs.get("userAccountControl")) or 0) & _DISABLED:
            return None
        return AdUser(username=str(_first(attrs.get("sAMAccountName")) or username).lower(),
                      full_name=_first(attrs.get("displayName")),
                      email=_first(attrs.get("mail")))
    finally:
        conn.unbind()


def _first(value):
    if isinstance(value, list):
        return value[0] if value else None
    return value or None
