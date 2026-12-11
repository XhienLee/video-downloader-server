"""Small replaceable infrastructure pieces. Each has a narrow interface so it can be swapped
(Storage -> S3/MinIO, EventBus -> Redis pub/sub, Health -> shared store) without touching the pipeline."""
import asyncio
import http.client
import ipaddress
import shutil
import socket
import ssl
import time
import zipfile
from urllib.parse import urljoin, urlsplit
from collections import defaultdict, deque
from pathlib import Path
from typing import Optional


class LocalStorage:
    """put / path / delete / usage. An S3 version adds presign_get() and the API redirects to it."""

    def __init__(self, root: Path):
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def path(self, key: str) -> Path:
        p = (self.root / key).resolve()
        if self.root not in p.parents:
            raise ValueError("bad storage key")
        return p

    def put(self, key: str, src: Path) -> int:
        dest = self.path(key)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), dest)
        return dest.stat().st_size

    def delete(self, key: str) -> None:
        """Remove the file and its sidecars (subtitles, thumbnail ...), which live in the same folder."""
        p = self.path(key)
        p.unlink(missing_ok=True)
        if p.parent != self.root:
            shutil.rmtree(p.parent, ignore_errors=True)

    def usage(self) -> tuple[int, int]:
        used = sum(f.stat().st_size for f in self.root.rglob("*") if f.is_file())
        return used, shutil.disk_usage(self.root).total


class _Sink:
    """A write-only target for ZipFile that hands the bytes back instead of storing them."""

    def __init__(self):
        self.parts: list[bytes] = []

    def write(self, b) -> int:
        self.parts.append(bytes(b))
        return len(b)

    def flush(self) -> None:
        pass

    def take(self) -> bytes:
        out, self.parts = b"".join(self.parts), []
        return out


def zip_stream(files: list):
    """Yield a ZIP built from [(name in the zip, Path)] without writing it to disk. Videos are already
    compressed, so files are stored as they are, which is fast and needs no extra space."""
    sink = _Sink()
    with zipfile.ZipFile(sink, "w", zipfile.ZIP_STORED, allowZip64=True) as z:
        for name, path in files:
            try:
                src = open(path, "rb")
            except OSError:
                continue
            with src:
                info = zipfile.ZipInfo.from_file(path, name)
                info.compress_type = zipfile.ZIP_STORED
                with z.open(info, "w") as dst:
                    while chunk := src.read(1 << 20):
                        dst.write(chunk)
                        if data := sink.take():
                            yield data
            if data := sink.take():
                yield data
    if data := sink.take():
        yield data


class EventBus:
    """Fan-out of job events to SSE subscribers. publish() is safe to call from worker threads."""

    def __init__(self):
        self.subs: set[asyncio.Queue] = set()
        self.loop: Optional[asyncio.AbstractEventLoop] = None
        self.seq = 0

    def bind(self, loop: asyncio.AbstractEventLoop):
        self.loop = loop

    def publish(self, event: str, data: dict):
        if self.loop:
            self.loop.call_soon_threadsafe(self._fanout, event, data)

    def _fanout(self, event: str, data: dict):
        self.seq += 1
        for q in list(self.subs):
            try:
                q.put_nowait((self.seq, event, data))
            except asyncio.QueueFull:
                self.subs.discard(q)  # slow consumer dropped; the browser reconnects and refetches

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=500)
        self.subs.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue):
        self.subs.discard(q)


PLATFORM_CODES = {"extractor_broken", "bot_check", "rate_limited"}
COOLDOWN_S = 300


def cookie_days_left(path: Path) -> Optional[int]:
    """Days until the earliest-expiring cookie in a Netscape cookies.txt, or None if no file / no expiry."""
    if not path.is_file():
        return None
    soon = None
    for line in path.read_text(errors="ignore").splitlines():
        parts = line.split("\t")
        if len(parts) >= 7 and (not line.startswith("#") or line.startswith("#HttpOnly_")):
            try:
                exp = int(parts[4])
            except ValueError:
                continue
            if exp > 0:
                soon = exp if soon is None else min(soon, exp)
    return None if soon is None else max(0, int((soon - time.time()) // 86400))


class Health:
    """Recent results per platform plus the circuit breaker. With a repo the history is saved,
    so a restart keeps the "X of last 20 succeeded" line and a platform that was paused stays paused."""

    def __init__(self, window: int = 20, repo=None):
        self.window, self.repo = window, repo
        self.win: dict[str, deque] = defaultdict(lambda: deque(maxlen=window))
        self.opened: dict[str, float] = {}
        if repo:
            for site, events in repo.health_load().items():
                self.win[site].extend(events[-window:])
                self._check(site)

    def _check(self, site: str):
        w = self.win[site]
        bad = sum(1 for _, c in w if c in PLATFORM_CODES)
        if len(w) >= 5 and bad / len(w) >= 0.7:
            self.opened[site] = w[-1][0]

    def record(self, site: str, code: Optional[str] = None):
        now = time.time()
        self.win[site].append((now, code))
        if self.repo:
            try:
                self.repo.health_add(site, now, code, self.window)
            except Exception:  # statistics must never break a download
                pass
        if code is None:
            self.opened.pop(site, None)
            return
        w = self.win[site]
        bad = sum(1 for _, c in w if c in PLATFORM_CODES)
        if len(w) >= 5 and bad / len(w) >= 0.7:
            self.opened[site] = now

    def is_open(self, site: str) -> bool:
        t = self.opened.get(site)
        return t is not None and time.time() - t < COOLDOWN_S

    def remaining(self, site: str) -> float:
        """Seconds until a paused platform gets its trial job (0 when it is not paused)."""
        t = self.opened.get(site)
        return max(0.0, COOLDOWN_S - (time.time() - t)) if t is not None else 0.0

    def allow(self, site: str) -> bool:
        """Closed: yes. Open: no. After the cooldown one trial job is let through (half-open)."""
        t = self.opened.get(site)
        if t is None:
            return True
        if time.time() - t < COOLDOWN_S:
            return False
        self.opened[site] = time.time()
        return True

    def snapshot(self, site: str, cookie_days: Optional[int]) -> dict:
        w = self.win[site]
        ok = sum(1 for _, c in w if c is None)
        recent_login = any(c == "login_required" and time.time() - t < 3600 for t, c in w)
        if self.is_open(site):
            return {"status": "bad", "label": "Paused", "detail": "Too many platform errors; retrying in a few minutes"}
        if recent_login:
            d = "No cookie file for this site yet" if cookie_days is None else f"Cookie file expires in {cookie_days} days"
            return {"status": "warn", "label": "Needs login", "detail": d}
        if cookie_days is not None and cookie_days <= 3:
            return {"status": "warn", "label": "Cookie expiring", "detail": f"Cookie file expires in {cookie_days} days"}
        detail = f"{ok} of last {len(w)} succeeded" if w else "No downloads yet"
        return {"status": "ok", "label": "Healthy", "detail": detail}


def image_mime(head: bytes) -> Optional[str]:
    """Only these formats are ever stored or served (no SVG, which can carry scripts)."""
    if head.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp"
    if head[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    return None


def _public_addresses(host: str) -> list:
    """Every address the name resolves to, or [] unless all of them are public."""
    try:
        infos = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
        addrs = list(dict.fromkeys(i[4][0].split("%")[0] for i in infos))
        return addrs if addrs and all(ipaddress.ip_address(a).is_global for a in addrs) else []
    except (OSError, ValueError):
        return []


class _Pinned(http.client.HTTPSConnection):
    """Connects to one address we already checked, but still sends the host name for the Host header,
    TLS SNI and certificate verification. The name is never looked up a second time, so DNS cannot
    answer differently between the check and the connection (DNS rebinding)."""

    def __init__(self, host: str, ip: str, timeout: float):
        super().__init__(host, 443, timeout=timeout, context=ssl.create_default_context())
        self._ip = ip

    def connect(self):
        sock = socket.create_connection((self._ip, 443), self.timeout)
        self.sock = self._context.wrap_socket(sock, server_hostname=self.host)


def fetch_thumbnail(url: str, dest: Path, max_bytes: int = 2_000_000, timeout: int = 8) -> bool:
    """Download a thumbnail the platform listed for a video. https only, public addresses only
    (so a crafted link can't make the server call its own network), size capped, and the bytes must
    really be an image. The name is resolved once per hop and the connection goes to that checked address;
    every redirect is checked again the same way."""
    for _ in range(4):
        u = urlsplit(url)
        if u.scheme != "https" or not u.hostname or u.port not in (None, 443):
            return False
        data, loc = None, None
        for ip in _public_addresses(u.hostname):  # empty list: not public, nothing is contacted
            conn = _Pinned(u.hostname, ip, timeout)
            try:
                conn.request("GET", (u.path or "/") + (f"?{u.query}" if u.query else ""), headers={"User-Agent": "Mozilla/5.0"})
                r = conn.getresponse()
                if r.status in (301, 302, 303, 307, 308):
                    loc = r.getheader("Location")
                elif r.status == 200:
                    data = r.read(max_bytes + 1)
                break
            except (OSError, http.client.HTTPException):
                continue  # this address did not answer; try the next checked one
            finally:
                conn.close()
        if data is not None:
            break
        if not loc:
            return False
        url = urljoin(url, loc)
    else:
        return False
    if len(data) > max_bytes or not image_mime(data[:12]):
        return False
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(data)
    return True
