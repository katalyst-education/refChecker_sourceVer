"""Which callers the server answers while nobody has to sign in.

Every caller is then the local administrator. A website open in the user's browser
reaches the server too, so the API and WebSockets answer only the own web UI, and only
under a name that no other site can point at this computer.
"""
import ipaddress
import logging
import re
from typing import Iterable, Optional, Tuple

from starlette.datastructures import Headers
from starlette.responses import JSONResponse, PlainTextResponse
from starlette.websockets import WebSocket

from .auth import get_available_providers

logger = logging.getLogger(__name__)

HOST_REFUSED = "This host name is not allowed. Add it to REFCHECKER_ALLOWED_HOSTS."
SITE_REFUSED = "Request from another website refused."

_DEFAULT_PORTS = {"http": 80, "https": 443}
_HOST = re.compile(r"(?:\[([0-9a-f:.]+)\]|([a-z0-9_-]+(?:\.[a-z0-9_-]+)*)\.?)(?::([0-9]{1,5}))?")


def _split_host(value: str) -> Optional[Tuple[str, Optional[int]]]:
    """Return the name and port of a Host value, or None if it is not exactly that."""
    match = _HOST.fullmatch(value.lower())
    if not match:
        return None
    ipv6, name, port = match.groups()
    if ipv6:
        try:
            name = str(ipaddress.IPv6Address(ipv6))
        except ValueError:
            return None
    return name, int(port) if port else None


def _split_origin(value: str) -> Optional[Tuple[str, str, int]]:
    """Return scheme, name and port of a web origin; None for "null" and anything else."""
    scheme, _, address = value.partition("://")
    default_port = _DEFAULT_PORTS.get(scheme.lower())
    host = _split_host(address)
    if default_port is None or host is None:
        return None
    return scheme.lower(), host[0], default_port if host[1] is None else host[1]


def _is_local_name_or_address(name: str) -> bool:
    if name == "localhost" or name.endswith(".localhost"):
        return True
    try:
        ipaddress.ip_address(name)
    except ValueError:
        return False
    return True


class RequestOriginMiddleware:
    """Refuse HTTP requests and WebSockets of other websites before any handler runs."""

    def __init__(self, app, allowed_origins: Iterable[str] = (), allowed_hosts: str = ""):
        self.app = app
        # SITE_URL may end in a slash or a path.
        self.allowed_origins = set()
        for address in allowed_origins:
            origin = _split_origin("/".join(address.split("/")[:3]))
            if origin:
                self.allowed_origins.add(origin)
            elif address != "/":  # the default of SITE_URL
                logger.warning("SITE_URL: %r is not an address like https://refs.example.org, so its host is not allowed", address)
        self.allowed_names = {name for _, name, _ in self.allowed_origins}
        for entry in filter(None, map(str.strip, allowed_hosts.split(","))):
            host = _split_host(entry)
            if host:
                self.allowed_names.add(host[0])
            else:
                logger.warning("REFCHECKER_ALLOWED_HOSTS: %r is not a host name and is ignored", entry)

    async def __call__(self, scope, receive, send):
        refusal = None
        if scope["type"] in ("http", "websocket") and not get_available_providers():
            refusal = self._refusal(scope)
        if refusal is None:
            await self.app(scope, receive, send)
        elif scope["type"] == "websocket":
            await WebSocket(scope, receive, send).close(code=1008, reason=refusal)
        elif scope["path"].startswith("/api/"):
            await JSONResponse({"detail": refusal}, status_code=403)(scope, receive, send)
        else:
            await PlainTextResponse(refusal, status_code=403)(scope, receive, send)

    def _refusal(self, scope) -> Optional[str]:
        headers = Headers(scope=scope)
        hosts = headers.getlist("host")
        host = _split_host(hosts[0]) if len(hosts) == 1 else None
        if host is None or not (host[0] in self.allowed_names or _is_local_name_or_address(host[0])):
            return HOST_REFUSED
        # Any site may link to a page. Reading the API can start work, such as rendering a preview.
        method = scope.get("method")
        if method == "OPTIONS" or method in ("GET", "HEAD") and not scope["path"].startswith("/api/"):
            return None

        sent_origins = headers.getlist("origin")
        if not sent_origins:
            # Scripts and the command line send neither header.
            return None if headers.get("sec-fetch-site", "none") in ("none", "same-origin") else SITE_REFUSED
        origin = _split_origin(sent_origins[0]) if len(sent_origins) == 1 else None
        if origin is None:
            return SITE_REFUSED
        # Behind a proxy that ends TLS only the browser knows the scheme, so it sets the default port.
        name, port = host
        own = (name, _DEFAULT_PORTS[origin[0]] if port is None else port)
        return None if origin[1:] == own or origin in self.allowed_origins else SITE_REFUSED
