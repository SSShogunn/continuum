import unicodedata
from urllib.parse import urlsplit

APP_SCHEMES = frozenset({"cursor"})
LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
MAX_REDIRECT_URI = 2000
MAX_CLIENT_NAME = 80


def redirect_uri_allowed(uri: str) -> bool:
    if not uri or len(uri) > MAX_REDIRECT_URI or not uri.isascii() or not uri.isprintable():
        return False
    if any(char in uri for char in (" ", "\\", "#")):
        return False
    try:
        parts = urlsplit(uri)
        parts.port
    except ValueError:
        return False
    if "@" in parts.netloc:
        return False
    if parts.scheme == "https":
        return bool(parts.hostname)
    if parts.scheme == "http":
        return parts.hostname in LOOPBACK_HOSTS
    return parts.scheme in APP_SCHEMES or "." in parts.scheme


def client_display_name(name: str | None) -> str:
    visible = "".join(char for char in name or "" if not unicodedata.category(char).startswith("C"))
    return " ".join(visible.split())[:MAX_CLIENT_NAME]
