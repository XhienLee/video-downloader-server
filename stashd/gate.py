"""Optional password for the whole site (STASHD_PASSWORD). Plain ASGI, so it needs no web framework and
streaming responses (events, ZIP) pass through untouched."""
import base64
import secrets
from typing import Callable, Optional

from .security import RateLimiter

OPEN_PATHS = ("/healthz", "/readyz")


def password_ok(header: str, password: str) -> bool:
    """HTTP Basic: the user name is ignored, only the password counts."""
    if not password or header[:6].lower() != "basic ":
        return False
    try:
        given = base64.b64decode(header[6:].strip(), validate=True).decode().partition(":")[2]
    except Exception:
        return False
    return secrets.compare_digest(given.encode(), password.encode())


async def _reply(send, status: int, text: str, headers: tuple = ()):
    body = text.encode()
    await send({"type": "http.response.start", "status": status,
                "headers": [(b"content-type", b"text/plain; charset=utf-8"), (b"content-length", str(len(body)).encode()), *headers]})
    await send({"type": "http.response.body", "body": body})


class PasswordGate:
    """Asks for the password on every request except the health checks. Does nothing while no password is set.
    Wrong passwords are limited per client, so the password can't be guessed by trying many."""

    def __init__(self, app, password: Callable[[], str], client_ip: Callable[[Optional[str], Optional[str]], str], wrong_per_minute: int = 10):
        self.app, self.password, self.client_ip = app, password, client_ip
        self.wrong = RateLimiter(wrong_per_minute)

    async def __call__(self, scope, receive, send):
        pw = self.password()
        if scope["type"] != "http" or not pw or scope["path"] in OPEN_PATHS:
            return await self.app(scope, receive, send)
        headers = dict(scope["headers"])
        given = headers.get(b"authorization", b"").decode("latin-1")
        ip = self.client_ip((scope.get("client") or (None,))[0], headers.get(b"x-forwarded-for", b"").decode("latin-1") or None)
        if self.wrong.blocked(ip):  # locked out: refuse before checking, or a lucky guess would still get in
            return await _reply(send, 429, "Too many wrong passwords. Wait a minute and try again.")
        if password_ok(given, pw):
            return await self.app(scope, receive, send)
        if given:
            self.wrong.allow(ip)  # count this wrong try
        await _reply(send, 401, "Password required", ((b"www-authenticate", b'Basic realm="Stashd", charset="UTF-8"'),))
