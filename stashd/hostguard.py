"""Host and Origin checks, so a web page you happen to visit cannot drive a Stashd that has no password.

Two attacks this closes:
  * DNS rebinding: a page on evil.example re-points its own name at 127.0.0.1 and then talks to Stashd as if it
    were same-origin. The request still carries "Host: evil.example", so refusing unknown host names stops it.
  * Cross-site requests: a page can POST to http://127.0.0.1:8000/api/v1/jobs/<id>/cancel without reading the
    reply (no CORS needed). Browsers always attach an Origin header to such a request, so a state-changing call
    whose Origin is not this server is refused.

Plain ASGI like gate.py, so streaming responses (events, ZIP) pass through untouched. Calls with no Origin header
(curl, scripts, the same page's own GETs) are not affected."""
import ipaddress
from typing import Callable, Iterable, Optional
from urllib.parse import urlsplit

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
EXTENSION_SCHEMES = ("chrome-extension", "moz-extension", "safari-web-extension")


def split_host(value: str) -> str:
    """The host name from a Host header or an Origin authority: lower case, no port, no brackets, no trailing dot."""
    value = (value or "").strip().lower()
    if value.startswith("["):  # [::1]:8000
        return value[1:].split("]", 1)[0]
    return value.rsplit(":", 1)[0].rstrip(".") if value.count(":") == 1 else value.rstrip(".")


def host_allowed(host: str, extra: Iterable[str] = ()) -> bool:
    """localhost, any IP address (a rebinding page cannot make a browser send an IP it does not control as the
    name of its own site), and anything listed in STASHD_ALLOWED_HOSTS."""
    if not host:
        return False
    if host == "localhost" or host.endswith(".localhost") or host in extra:
        return True
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return False


CLIENT_HEADER = b"x-stashd-client"


def origin_allowed(origin: str, host_header: str, extra: Iterable[str] = (), client_marked: bool = True) -> bool:
    """The Origin of a state-changing call must be this same server, a listed host, or Stashd Sender.
    An extension must also send X-Stashd-Client: a custom header needs permission for this host, which only the
    extension the user approved has. Any other installed extension could otherwise fire body-less POSTs (cancel, retry)."""
    try:
        u = urlsplit(origin)
    except ValueError:
        return False
    if u.scheme in EXTENSION_SCHEMES:
        return client_marked  # Stashd Sender sends the marker; an extension without host permission cannot
    if u.scheme not in ("http", "https") or not u.netloc:
        return False  # includes the literal "null" a sandboxed or redirected page sends
    return u.netloc.lower() == (host_header or "").strip().lower() or split_host(u.netloc) in extra


async def _refuse(send, status: int, text: str):
    body = text.encode()
    await send({"type": "http.response.start", "status": status,
                "headers": [(b"content-type", b"text/plain; charset=utf-8"), (b"content-length", str(len(body)).encode())]})
    await send({"type": "http.response.body", "body": body})


class HostGuard:
    """Refuses requests for an unknown Host name and cross-site state-changing requests.
    enabled() is false behind a trusted reverse proxy, where the public name is not known here."""

    def __init__(self, app, allowed: Callable[[], Iterable[str]], enabled: Callable[[], bool] = lambda: True,
                 open_paths: tuple = ("/healthz", "/readyz")):
        self.app, self.allowed, self.enabled, self.open_paths = app, allowed, enabled, open_paths

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not self.enabled() or scope["path"] in self.open_paths:
            return await self.app(scope, receive, send)
        headers = dict(scope["headers"])
        host_header = headers.get(b"host", b"").decode("latin-1")
        extra = {h.lower() for h in self.allowed()}
        if not host_allowed(split_host(host_header), extra):
            return await _refuse(send, 403, "Unknown host name. Open Stashd by its IP address or localhost, "
                                            "or add the name to STASHD_ALLOWED_HOSTS.")
        origin: Optional[str] = headers.get(b"origin", b"").decode("latin-1") or None
        if origin is not None and scope["method"] not in SAFE_METHODS and not origin_allowed(origin, host_header, extra, CLIENT_HEADER in headers):
            return await _refuse(send, 403, "Cross-site request refused.")
        await self.app(scope, receive, send)
