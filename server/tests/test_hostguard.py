"""Host and Origin guard: pytest -q tests/test_hostguard.py"""
import asyncio
import os, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from stashd.hostguard import HostGuard, host_allowed, origin_allowed, split_host


def run(coro):
    return asyncio.run(coro)


def make(allowed=(), proxied=False):
    seen = []

    async def inner(scope, receive, send):
        seen.append(scope["path"])
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    return HostGuard(inner, lambda: allowed, lambda: proxied), seen


async def call(guard, host="127.0.0.1:8000", method="GET", origin=None, path="/api/v1/jobs", marked=False, fwd_host=None):
    headers = [(b"host", host.encode())] if host is not None else []
    if fwd_host is not None:
        headers.append((b"x-forwarded-host", fwd_host.encode()))
    if marked:
        headers.append((b"x-stashd-client", b"1"))
    if origin is not None:
        headers.append((b"origin", origin.encode()))
    out = []

    async def send(m):
        out.append(m)

    async def receive():
        return {"type": "http.request"}

    await guard({"type": "http", "method": method, "path": path, "headers": headers}, receive, send)
    return out[0]["status"]


def test_split_host():
    assert split_host("localhost:8000") == "localhost"
    assert split_host("[::1]:8000") == "::1"
    assert split_host("Example.COM.") == "example.com"
    assert split_host("::1") == "::1"


def test_host_allowed():
    for ok in ("localhost", "app.localhost", "127.0.0.1", "192.168.1.20", "::1", "nas"):
        assert host_allowed(ok, {"nas"}), ok
    for bad in ("", "evil.example", "127.0.0.1.evil.example", "localhost.evil.example"):
        assert not host_allowed(bad, {"nas"}), bad


def test_origin_allowed():
    h = "127.0.0.1:8000"
    assert origin_allowed("http://127.0.0.1:8000", h)
    assert origin_allowed("chrome-extension://abcdef", h) and origin_allowed("moz-extension://abc-123", h)
    assert not origin_allowed("chrome-extension://abcdef", h, client_marked=False), "an extension must send the marker header"
    assert origin_allowed("http://nas:8000", "nas:8000")
    assert origin_allowed("http://nas", "other:1", {"nas"})
    for bad in ("null", "https://evil.example", "http://127.0.0.1:9999", "http://127.0.0.1", "ftp://127.0.0.1:8000", "garbage"):
        assert not origin_allowed(bad, h), bad


def test_unknown_host_refused():
    g, seen = make()
    assert run(call(g, host="evil.example:8000")) == 403
    assert run(call(g, host=None)) == 403
    assert run(call(g, host="localhost:8000")) == 200
    assert run(call(g, host="[::1]:8000")) == 200
    assert seen == ["/api/v1/jobs"] * 2


def test_listed_host_allowed():
    g, _ = make(allowed={"stashd.lan"})
    assert run(call(g, host="stashd.lan:8000")) == 200
    assert run(call(g, host="other.lan:8000")) == 403


def test_cross_site_post_refused():
    g, seen = make()
    assert run(call(g, method="POST", origin="https://evil.example")) == 403
    assert run(call(g, method="DELETE", origin="null")) == 403
    assert run(call(g, method="POST", origin="http://127.0.0.1:8000")) == 200
    assert run(call(g, method="POST", origin="chrome-extension://abcdef", marked=True)) == 200
    assert run(call(g, method="POST", origin="chrome-extension://abcdef")) == 403, "an extension without the marker header is refused"
    assert run(call(g, method="POST")) == 200  # curl: no Origin
    assert len(seen) == 3  # same-origin, extension with marker, curl


def test_reads_with_foreign_origin_pass_the_origin_check():
    g, _ = make()
    assert run(call(g, method="GET", origin="https://evil.example")) == 200  # unreadable without CORS headers


def test_health_paths_open():
    g, _ = make()
    assert run(call(g, host="evil.example", path="/healthz")) == 200


def test_proxy_mode_skips_the_host_name_check_only():
    g, _ = make(proxied=True)
    assert run(call(g, host="stash.example.com")) == 200  # any public name: the proxy decides it
    assert run(call(g, host="stash.example.com", method="POST", origin="https://stash.example.com")) == 200  # same site
    assert run(call(g, host="stash.example.com", method="POST", origin="https://evil.example")) == 403  # cross-site still refused
    assert run(call(g, host="stash.example.com", method="DELETE", origin="null")) == 403
    assert run(call(g, host="stash.example.com", method="POST")) == 200  # curl, scripts: no Origin
    assert run(call(g, host="stash.example.com", method="POST", origin="chrome-extension://abcdef", marked=True)) == 200
    assert run(call(g, host="stash.example.com", method="POST", origin="chrome-extension://abcdef")) == 403


def test_proxy_that_rewrites_host_can_pass_x_forwarded_host_or_a_listed_name():
    g, _ = make(proxied=True)  # nginx default: Host becomes the upstream
    assert run(call(g, host="stashd:8000", method="POST", origin="https://stash.example.com")) == 403
    assert run(call(g, host="stashd:8000", method="POST", origin="https://stash.example.com", fwd_host="stash.example.com")) == 200
    assert run(call(g, host="stashd:8000", method="POST", origin="https://evil.example", fwd_host="stash.example.com")) == 403
    g, _ = make(allowed={"stash.example.com"}, proxied=True)
    assert run(call(g, host="stashd:8000", method="POST", origin="https://stash.example.com")) == 200


def test_x_forwarded_host_is_ignored_when_not_behind_a_proxy():
    g, _ = make()
    assert run(call(g, method="POST", origin="https://evil.example", fwd_host="evil.example")) == 403


def test_security_headers_on_every_response():
    from stashd.headers import SecurityHeaders

    async def inner(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": [(b"content-type", b"text/plain")]})
        await send({"type": "http.response.body", "body": b"ok"})

    out = []

    async def send(m):
        out.append(m)

    async def receive():
        return {"type": "http.request"}

    run(SecurityHeaders(inner)({"type": "http", "method": "GET", "path": "/", "headers": []}, receive, send))
    h = dict(out[0]["headers"])
    assert b"script-src 'self'" in h[b"content-security-policy"] and b"frame-ancestors 'none'" in h[b"content-security-policy"]
    assert h[b"x-content-type-options"] == b"nosniff" and h[b"content-type"] == b"text/plain"
