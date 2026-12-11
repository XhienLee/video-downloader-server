import ipaddress
import re
import socket
import time
from collections import defaultdict, deque
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from .errors import AppError

SITES = {
    "youtube": ("YouTube", ("youtube.com", "youtu.be", "youtube-nocookie.com")),
    "tiktok": ("TikTok", ("tiktok.com",)),
    "instagram": ("Instagram", ("instagram.com",)),
    "facebook": ("Facebook", ("facebook.com", "fb.watch")),
    "other": ("Other sites", ()),
}
OTHER = "other"
_LOCAL_SUFFIXES = (".local", ".localhost", ".internal", ".lan", ".home", ".home.arpa", ".corp", ".intranet")
_resolved: dict[str, tuple[float, bool]] = {}
_DROP_PARAMS = {"si", "fbclid", "igshid", "igsh", "feature", "ref", "pp", "_r", "is_from_webapp"}


def _resolve(host: str) -> list[str]:
    return [i[4][0] for i in socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)]


def public_host(host: str) -> bool:
    """True when the name looks public and every address it resolves to is a public one (cached for 10 minutes)."""
    hit = _resolved.get(host)
    if hit and time.monotonic() - hit[0] < 600:
        return hit[1]
    ok = "." in host and not host.endswith(_LOCAL_SUFFIXES)
    if ok:
        try:
            addrs = _resolve(host)
            ok = bool(addrs) and all(ipaddress.ip_address(a.split("%")[0]).is_global for a in addrs)
        except (OSError, ValueError):
            ok = False
    if len(_resolved) > 2000:
        _resolved.clear()
    _resolved[host] = (time.monotonic(), ok)
    return ok


def validate_url(raw: str, allow_any: bool = False) -> tuple[str, str]:
    """Return (canonical_url, site) or raise AppError. Host must be an allowlisted domain
    or a true subdomain of one (never a substring match). No userinfo, odd ports or IP literals.
    With allow_any, other hosts are accepted as site "other" if they resolve only to public addresses."""
    raw = (raw or "").strip()
    if not raw or len(raw) > 2048:
        raise AppError("invalid_url")
    try:
        u = urlsplit(raw)
        port = u.port
    except ValueError:
        raise AppError("invalid_url")
    if u.scheme not in ("http", "https") or not u.hostname or u.username or u.password:
        raise AppError("invalid_url")
    if port not in (None, 80, 443):
        raise AppError("invalid_url")
    host = u.hostname.lower().rstrip(".")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        raise AppError("unsupported_url", message="IP addresses aren’t accepted. Use the platform’s normal link.")
    site = next((k for k, (_, doms) in SITES.items() if any(host == d or host.endswith("." + d) for d in doms)), None)
    if not site and allow_any:
        if not public_host(host):
            raise AppError("unsupported_url", message=f"{host} can’t be used: it must be a public website that resolves.")
        site = OTHER
    if not site:
        raise AppError("unsupported_url", message=f"{host} isn’t on this server’s allowlist. Supported: YouTube, TikTok, Instagram and Facebook.")
    query = sorted((k, v) for k, v in parse_qsl(u.query) if not (k.startswith("utm_") or k in _DROP_PARAMS))
    canon_host = host[4:] if host.startswith("www.") else host
    path = re.sub(r"/{2,}", "/", u.path).rstrip("/") or "/"
    if canon_host == "youtu.be" and path != "/":  # same video, one canonical form, so dedupe works
        query = sorted([("v", path.lstrip("/").split("/")[0]), *query])
        canon_host, path = "youtube.com", "/watch"
    elif canon_host in ("m.youtube.com", "music.youtube.com"):
        canon_host = "youtube.com"
    return urlunsplit(("https", canon_host, path, urlencode(query), "")), site


def safe_filename(title: str, limit: int = 120) -> str:
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', " ", title or "video")
    name = re.sub(r"\s+", " ", name).strip(" .") or "video"
    return name[:limit].rstrip(" .")


class RateLimiter:
    """Sliding window per key, in memory. Idle keys are dropped and at most max_keys are tracked, so memory stays bounded.
    While the table is full of active clients, new clients are refused instead of pushing an old one out, so nobody
    gets a fresh window by flooding the limiter with other keys. Swap for Redis when running more than one API replica."""

    def __init__(self, per_minute: int, max_keys: int = 10_000):
        self.per_minute, self.max_keys = per_minute, max_keys
        self.hits: dict[str, deque] = {}
        self._swept = time.monotonic()

    def _sweep(self, now: float) -> None:
        self._swept = now
        for k in [k for k, q in self.hits.items() if not q or now - q[-1] > 60]:
            del self.hits[k]

    def blocked(self, key: str) -> bool:
        """True when this key is already over the limit. Looks only; it does not count a hit."""
        q, now = self.hits.get(key), time.monotonic()
        return bool(q) and sum(1 for t in q if now - t <= 60) >= self.per_minute

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        if now - self._swept > 300 or len(self.hits) >= self.max_keys:
            self._sweep(now)
        q = self.hits.get(key)
        if q is None:
            if len(self.hits) >= self.max_keys:
                return False
            q = self.hits[key] = deque()
        while q and now - q[0] > 60:
            q.popleft()
        if len(q) >= self.per_minute:
            return False
        q.append(now)
        return True


DEFAULT_PROXIES = "127.0.0.0/8,::1/128,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,fc00::/7"


def parse_networks(text: str) -> tuple:
    """"10.0.0.0/8, 192.168.1.5" -> network objects. A bad entry is a start-up error, not a silent hole."""
    return tuple(ipaddress.ip_network(x.strip(), strict=False) for x in text.split(",") if x.strip())


def real_client(peer, forwarded, trust_proxy: bool, hops: int = 1, trusted: tuple = ()) -> str:
    """The address the rate limits and the password lockout are counted against.

    X-Forwarded-For is only believed when the TCP peer is one of our trusted proxies (loopback and private
    ranges by default), so someone who reaches the port directly cannot invent a new address on every request.
    Each proxy appends the address it saw, so with `hops` proxies in a row the client is `hops` entries from the
    right (1 = one proxy, the last entry). A missing, short or unparsable chain falls back to the peer."""
    peer = peer or "unknown"
    if not (trust_proxy and forwarded):
        return peer
    try:
        addr = ipaddress.ip_address(peer.split("%")[0])
        if getattr(addr, "ipv4_mapped", None):
            addr = addr.ipv4_mapped
        if not any(addr in net for net in trusted):
            return peer
        parts = [x.strip() for x in forwarded.split(",") if x.strip()]
        if not parts:
            return peer
        return str(ipaddress.ip_address(parts[max(len(parts) - max(hops, 1), 0)]))
    except ValueError:
        return peer
