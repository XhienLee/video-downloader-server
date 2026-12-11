"""All configuration comes from environment variables (see README)."""
import os
from dataclasses import dataclass
from pathlib import Path

from .security import DEFAULT_PROXIES, parse_networks


def _i(name: str, default: int) -> int:
    return int(os.getenv(name, default))


@dataclass(frozen=True)
class Settings:
    data_dir: Path = Path(os.getenv("STASHD_DATA", "./data"))
    engine: str = os.getenv("STASHD_ENGINE", "auto")  # auto | yt-dlp | demo
    workers: int = _i("STASHD_WORKERS", 3)
    per_site_concurrency: int = _i("STASHD_PER_SITE", 2)
    min_interval_s: float = float(os.getenv("STASHD_MIN_INTERVAL", "1.5"))
    retention_days: int = _i("STASHD_RETENTION_DAYS", 7)
    max_duration_s: int = _i("STASHD_MAX_DURATION", 7200)
    max_filesize_mb: int = _i("STASHD_MAX_FILESIZE_MB", 4096)
    probe_ttl_s: int = _i("STASHD_PROBE_TTL", 300)
    rate_per_min: int = _i("STASHD_RATE_PER_MIN", 30)
    trust_proxy: bool = os.getenv("STASHD_TRUST_PROXY", "0") == "1"  # behind a reverse proxy: read the client IP from X-Forwarded-For
    proxy_hops: int = _i("STASHD_PROXY_HOPS", 1)  # reverse proxies in a row in front of Stashd (Cloudflare then nginx = 2)
    trusted_proxies: tuple = parse_networks(os.getenv("STASHD_TRUSTED_PROXIES", DEFAULT_PROXIES))  # X-Forwarded-For is only believed from these addresses
    allowed_hosts: tuple = tuple(h.strip().lower() for h in os.getenv("STASHD_ALLOWED_HOSTS", "").split(",") if h.strip())  # extra host names Stashd answers to (localhost and IP addresses always work)
    min_free_mb: int = _i("STASHD_MIN_FREE_MB", 1024)
    max_active_jobs: int = _i("STASHD_MAX_ACTIVE_JOBS", 100)
    export_dir: str = os.getenv("STASHD_EXPORT_DIR", "")  # if set, finished files are also copied to <dir>/<Site>/<uploader>/
    max_bulk: int = _i("STASHD_MAX_BULK", 50)
    max_expand: int = _i("STASHD_MAX_EXPAND", 50)
    max_channel_videos: int = _i("STASHD_MAX_CHANNEL_VIDEOS", 500)  # most videos kept in one channel page ("Load more" stops here)
    password: str = os.getenv("STASHD_PASSWORD", "")  # empty = no login (the default); set to ask for a password on every page and call
    allow_any_site: bool = os.getenv("STASHD_ALLOW_ANY_SITE", "0") == "1"  # accept links from sites outside the four named ones
    auto_refresh_min: int = _i("STASHD_AUTO_REFRESH_MINUTES", 180)  # how often followed channels are checked; 0 turns it off
    auto_download_max: int = _i("STASHD_AUTO_DOWNLOAD_MAX", 10)  # most new videos queued per check of one channel
    convert_h264: bool = os.getenv("STASHD_CONVERT_H264", "1") == "1"  # re-encode AV1/VP9 videos to H.264 so every player can open them
    sub_langs: str = os.getenv("STASHD_SUB_LANGS", "en")  # subtitle languages for the Subtitles extra, comma separated
    max_attempts: int = _i("STASHD_MAX_ATTEMPTS", 3)
    backoff_s: tuple = tuple(int(x) for x in os.getenv("STASHD_BACKOFF", "30,120,600").split(","))

    @property
    def db_path(self) -> Path:
        return self.data_dir / "stashd.db"

    @property
    def files_dir(self) -> Path:
        return self.data_dir / "files"

    @property
    def thumbs_dir(self) -> Path:
        return self.data_dir / "thumbs"

    @property
    def saved_dir(self) -> Path:
        return self.data_dir / "saved"  # "Download and save" copies land here when STASHD_EXPORT_DIR is not set

    @property
    def tmp_dir(self) -> Path:
        return self.data_dir / "tmp"

    @property
    def cookies_dir(self) -> Path:
        return self.data_dir / "cookies"


settings = Settings()
