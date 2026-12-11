"""Thumbnail downloads connect to the address that was checked: pytest -q tests/test_thumb_pin.py"""
import socket
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from stashd import infra

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 40
PUBLIC, PRIVATE = "93.184.216.34", "127.0.0.1"


def fake_dns(monkeypatch, answers):
    """answers: one list of addresses per lookup; the last one repeats. Returns the list of names looked up."""
    seen = []

    def getaddrinfo(host, port, **kw):
        seen.append(host)
        addrs = answers[min(len(seen) - 1, len(answers) - 1)]
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (a, port)) for a in addrs]

    monkeypatch.setattr(infra.socket, "getaddrinfo", getaddrinfo)
    return seen


def fake_server(monkeypatch, script):
    """Replaces the connection: script maps host -> (status, headers, body). Records (host, ip) of every connect."""
    connects = []

    class Resp:
        def __init__(self, status, headers, body):
            self.status, self._h, self._b = status, headers, body

        def getheader(self, k):
            return self._h.get(k)

        def read(self, n):
            return self._b[:n]

    class Conn:
        def __init__(self, host, ip, timeout):
            self.host, self.ip = host, ip
            connects.append((host, ip))

        def request(self, *a, **k):
            pass

        def getresponse(self):
            return Resp(*script[self.host])

        def close(self):
            pass

    monkeypatch.setattr(infra, "_Pinned", Conn)
    return connects


def test_dns_that_changes_after_the_check_cannot_redirect_the_connection(monkeypatch, tmp_path):
    seen = fake_dns(monkeypatch, [[PUBLIC], [PRIVATE]])  # a second lookup would return the private address
    connects = fake_server(monkeypatch, {"img.example.com": (200, {}, PNG)})
    assert infra.fetch_thumbnail("https://img.example.com/a.png", tmp_path / "t.img") is True
    assert seen == ["img.example.com"], "the name is resolved once"
    assert connects == [("img.example.com", PUBLIC)]


def test_mixed_answer_is_refused(monkeypatch, tmp_path):
    fake_dns(monkeypatch, [[PUBLIC, PRIVATE]])
    connects = fake_server(monkeypatch, {"img.example.com": (200, {}, PNG)})
    assert infra.fetch_thumbnail("https://img.example.com/a.png", tmp_path / "t.img") is False
    assert connects == [] and not (tmp_path / "t.img").exists()


def test_redirect_to_a_private_name_is_refused_before_connecting(monkeypatch, tmp_path):
    fake_dns(monkeypatch, [[PUBLIC], [PRIVATE]])
    connects = fake_server(monkeypatch, {"img.example.com": (302, {"Location": "https://internal.example.com/x"}, b""),
                                         "internal.example.com": (200, {}, PNG)})
    assert infra.fetch_thumbnail("https://img.example.com/a.png", tmp_path / "t.img") is False
    assert connects == [("img.example.com", PUBLIC)]


def test_redirect_to_another_public_name_is_followed(monkeypatch, tmp_path):
    fake_dns(monkeypatch, [[PUBLIC], ["93.184.216.35"]])
    connects = fake_server(monkeypatch, {"a.example.com": (301, {"Location": "https://cdn.example.com/p.png"}, b""),
                                         "cdn.example.com": (200, {}, PNG)})
    assert infra.fetch_thumbnail("https://a.example.com/a.png", tmp_path / "t.img") is True
    assert connects == [("a.example.com", PUBLIC), ("cdn.example.com", "93.184.216.35")]


def test_next_checked_address_is_tried_when_one_does_not_answer(monkeypatch, tmp_path):
    fake_dns(monkeypatch, [[PUBLIC, "93.184.216.35"]])
    tried = []

    class Conn:
        def __init__(self, host, ip, timeout):
            self.ip = ip
            tried.append(ip)

        def request(self, *a, **k):
            if self.ip == PUBLIC:
                raise OSError("connection refused")

        def getresponse(self):
            r = type("R", (), {"status": 200, "read": lambda self, n: PNG, "getheader": lambda self, k: None})()
            return r

        def close(self):
            pass

    monkeypatch.setattr(infra, "_Pinned", Conn)
    assert infra.fetch_thumbnail("https://img.example.com/a.png", tmp_path / "t.img") is True
    assert tried == [PUBLIC, "93.184.216.35"]


def test_pinned_connection_dials_the_ip_but_verifies_the_name(monkeypatch):
    dialed, wrapped = [], {}
    monkeypatch.setattr(infra.socket, "create_connection", lambda addr, timeout=None: dialed.append(addr) or "raw-socket")

    class Ctx:
        def wrap_socket(self, sock, server_hostname=None):
            wrapped.update(sock=sock, name=server_hostname)
            return "tls-socket"

    conn = infra._Pinned("img.example.com", PUBLIC, 5)
    conn._context = Ctx()
    conn.connect()
    assert dialed == [(PUBLIC, 443)]
    assert wrapped == {"sock": "raw-socket", "name": "img.example.com"}  # SNI and certificate check use the name
    assert conn.host == "img.example.com"  # and so does the Host header
