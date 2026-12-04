from urllib.parse import urlsplit, urlunsplit


_DEFAULT_PORTS = {"http": 80, "https": 443}


def canonicalize_delivery_url(url: str) -> str:
    parts = urlsplit(url)
    scheme = parts.scheme.lower()

    host = (parts.hostname or "").lower()
    port = parts.port
    if port is not None and _DEFAULT_PORTS.get(scheme) == port:
        port = None

    userinfo = ""
    if parts.username is not None:
        userinfo = parts.username
        if parts.password is not None:
            userinfo += ":" + parts.password
        userinfo += "@"

    netloc = userinfo + host
    if port is not None:
        netloc += ":" + str(port)

    path = parts.path or "/"
    if path != "/" and path.endswith("/"):
        path = path.rstrip("/") or "/"

    return urlunsplit((scheme, netloc, path, parts.query, ""))
