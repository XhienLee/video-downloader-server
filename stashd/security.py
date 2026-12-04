import ipaddress
import re
import time
from collections import defaultdict, deque
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from .errors import AppError

# site key -> (display name, allowed registrable domains)
SITES = {
    "youtube": ("YouTube", ("youtube.com", "youtu.be", "youtube-nocookie.com")),
    "tiktok": ("TikTok", ("tiktok.com",)),
    "instagram": ("Instagram", ("instagram.com",)),
    "facebook": ("Facebook", ("facebook.com", "fb.watch")),
}
_DROP_PARAMS = {"si", "fbclid", "igshid", "igsh", "feature", "ref", "pp", "_r", "is_from_webapp"}


def validate_url(raw: str) -> tuple[str, str]:
    """Return (canonical_url, site) or raise AppError. Host must be an allowlisted domain
    or a true subdomain of one (never a substring match). No userinfo, odd ports or IP literals."""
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
    """Sliding window per key, in memory. Swap for Redis when running more than one API replica."""

    def __init__(self, per_minute: int):
        self.per_minute = per_minute
        self.hits: dict[str, deque] = defaultdict(deque)

    def allow(self, key: str) -> bool:
        now, q = time.monotonic(), self.hits[key]
        while q and now - q[0] > 60:
            q.popleft()
        if len(q) >= self.per_minute:
            return False
        q.append(now)
        return True
