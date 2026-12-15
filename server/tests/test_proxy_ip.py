"""Which address the rate limits and the password lockout count against: pytest -q tests/test_proxy_ip.py"""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from stashd.gate import PasswordGate
from stashd.security import DEFAULT_PROXIES, parse_networks, real_client

T = parse_networks(DEFAULT_PROXIES)


def test_off_unless_trusted_proxy_mode():
    assert real_client("203.0.113.9", "1.2.3.4", False, 1, T) == "203.0.113.9"
    assert real_client("203.0.113.9", None, True, 1, T) == "203.0.113.9"
    assert real_client(None, None, True, 1, T) == "unknown"


def test_forwarded_header_only_believed_from_a_trusted_peer():
    assert real_client("127.0.0.1", "198.51.100.7", True, 1, T) == "198.51.100.7"
    assert real_client("172.18.0.2", "198.51.100.7", True, 1, T) == "198.51.100.7"  # docker network
    assert real_client("::1", "198.51.100.7", True, 1, T) == "198.51.100.7"
    assert real_client("::ffff:127.0.0.1", "198.51.100.7", True, 1, T) == "198.51.100.7"
    assert real_client("203.0.113.9", "198.51.100.7", True, 1, T) == "203.0.113.9"  # direct client: header ignored
    assert real_client("testclient", "198.51.100.7", True, 1, T) == "testclient"  # not an address


def test_the_last_entry_is_the_one_our_proxy_added():
    assert real_client("127.0.0.1", "6.6.6.6, 198.51.100.7", True, 1, T) == "198.51.100.7"  # a forged first entry is ignored


def test_two_proxies_in_a_row():
    chain = "198.51.100.7, 104.16.0.1"  # client, then the outer proxy as the inner one saw it
    assert real_client("10.0.0.5", chain, True, 2, T) == "198.51.100.7"
    assert real_client("10.0.0.5", chain, True, 1, T) == "104.16.0.1"  # default would count the proxy, not the person
    assert real_client("10.0.0.5", "198.51.100.7", True, 2, T) == "198.51.100.7"  # shorter chain than expected: leftmost


def test_garbage_falls_back_to_the_peer():
    for bad in ("not-an-ip", "1.2.3.4, <script>", " , ,"):
        assert real_client("127.0.0.1", bad, True, 1, T) == "127.0.0.1", bad


def test_custom_trusted_list():
    only = parse_networks("192.0.2.10")
    assert real_client("192.0.2.10", "198.51.100.7", True, 1, only) == "198.51.100.7"
    assert real_client("127.0.0.1", "198.51.100.7", True, 1, only) == "127.0.0.1"


def test_lockout_cannot_be_dodged_by_rotating_a_fake_forwarded_header():
    async def inner(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    gate = PasswordGate(inner, lambda: "secret", lambda host, fwd: real_client(host, fwd, True, 1, T), wrong_per_minute=3)

    async def hit(peer, fwd, auth=b"Basic d3Jvbmc6d3Jvbmc="):  # wrong:wrong
        out = []

        async def send(m):
            out.append(m)

        async def receive():
            return {"type": "http.request"}

        await gate({"type": "http", "path": "/", "client": (peer, 5), "headers": [(b"authorization", auth), (b"x-forwarded-for", fwd.encode())]}, receive, send)
        return out[0]["status"]

    async def go():
        codes = [await hit("203.0.113.9", f"9.9.9.{i}") for i in range(8)]  # direct client, new fake address each time
        assert codes[:3] == [401] * 3 and set(codes[4:]) == {429}, codes
        assert await hit("127.0.0.1", "198.51.100.7") == 401  # a real client behind the proxy is counted on its own

    asyncio.run(go())
