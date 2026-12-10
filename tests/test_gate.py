"""The optional password. Stdlib + pytest only: pytest -q"""
import asyncio, base64, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from stashd.gate import PasswordGate, password_ok


def basic(user, pw):
    return "Basic " + base64.b64encode(f"{user}:{pw}".encode()).decode()


async def call(gate, path="/", auth=None, ip="1.2.3.4", extra=()):
    headers = [(b"authorization", auth.encode())] if auth is not None else []
    sent = []

    async def send(m):
        sent.append(m)

    async def receive():
        return {"type": "http.request"}
    await gate({"type": "http", "path": path, "headers": headers + list(extra), "client": (ip, 1)}, receive, send)
    start = sent[0]
    return start["status"], dict(start["headers"])


def make(password="secret", wrong=10):
    async def inner(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})
    state = {"pw": password}
    ip = lambda host, fwd: fwd or host or "unknown"
    return PasswordGate(inner, lambda: state["pw"], ip, wrong), state


def test_password_ok_checks_only_the_password():
    assert password_ok(basic("", "secret"), "secret") and password_ok(basic("anyone", "secret"), "secret")
    assert password_ok(basic("u", "se:cret"), "se:cret"), "a colon inside the password is fine"
    assert password_ok(basic("u", "pässwörd ✓"), "pässwörd ✓")
    for bad in (basic("u", "wrong"), basic("u", ""), "Basic !!!notbase64", "Bearer secret", "", "Basic"):
        assert not password_ok(bad, "secret"), bad
    assert not password_ok(basic("u", ""), ""), "an empty password never matches"


async def _gate():
    gate, state = make()
    assert (await call(gate))[0] == 401
    status, h = await call(gate)
    assert h[b"www-authenticate"].startswith(b"Basic realm=")
    assert (await call(gate, auth=basic("x", "secret")))[0] == 200
    assert (await call(gate, "/api/v1/jobs", auth=basic("x", "secret")))[0] == 200
    assert (await call(gate, "/api/v1/jobs/abc/file"))[0] == 401, "downloads need the password too"
    assert (await call(gate, "/healthz"))[0] == 200 and (await call(gate, "/readyz"))[0] == 200, "health checks stay open"
    assert (await call(gate, "/healthz/../api/v1/jobs"))[0] == 401

    for _ in range(10):
        assert (await call(gate, auth=basic("x", "wrong"), ip="9.9.9.9"))[0] == 401
    assert (await call(gate, auth=basic("x", "wrong"), ip="9.9.9.9"))[0] == 429, "guessing is slowed down"
    assert (await call(gate, auth=basic("x", "secret"), ip="9.9.9.9"))[0] == 429, "a locked-out client is refused even with the right password"
    assert (await call(gate, auth=basic("x", "secret"), ip="6.6.6.6"))[0] == 200, "the right password works from other clients"
    assert (await call(gate, auth=basic("x", "wrong"), ip="8.8.8.8"))[0] == 401, "other clients are not affected"
    for _ in range(30):
        assert (await call(gate, ip="7.7.7.7"))[0] == 401, "asking without a password is not counted as a wrong guess"

    state["pw"] = ""
    assert (await call(gate))[0] == 200, "no password set means no login"


def test_gate():
    asyncio.run(_gate())


def test_other_scope_types_pass_through():
    gate, _ = make()
    seen = []

    async def inner(scope, receive, send):
        seen.append(scope["type"])
    gate.app = inner
    asyncio.run(gate({"type": "lifespan"}, None, None))
    assert seen == ["lifespan"]


def test_rate_limiter_stays_small_without_forgetting_active_clients():
    from stashd import security
    clock = [1000.0]
    real, security.time.monotonic = security.time.monotonic, lambda: clock[0]
    try:
        rl = security.RateLimiter(2, max_keys=3)
        assert [rl.allow("a"), rl.allow("a"), rl.allow("a")] == [True, True, False], "the limit still works"
        assert rl.allow("b") and rl.allow("c")
        for i in range(50):
            assert not rl.allow(f"flood{i}"), "a new client is refused while the table is full of active ones"
        assert len(rl.hits) == 3 and not rl.allow("a"), "and flooding does not give a limited client a fresh window"
        clock[0] += 61
        assert rl.allow("flood0") and len(rl.hits) == 1, "idle clients are forgotten, so new ones fit again"
        clock[0] += 61
        assert rl.allow("a") and rl.allow("a") and not rl.allow("a")
    finally:
        security.time.monotonic = real
