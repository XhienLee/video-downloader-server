"""Stable error codes. The UI shows title + message; raw detail stays server-side."""

# code: (title, message, retryable)
ERRORS = {
    "invalid_url": ("Not a valid link", "Paste the full address, starting with https://.", False),
    "unsupported_url": ("Unsupported site", "Supported: YouTube, TikTok, Instagram and Facebook.", False),
    "private_or_removed": ("Private or removed video", "The owner has not made this public, or it was deleted, so it can’t be fetched.", False),
    "login_required": ("Login required", "This post needs a signed-in session. Add a cookie file for this site, then retry.", False),
    "age_restricted": ("Age-restricted", "This video needs a signed-in account. Add a cookie file for this site, then retry.", False),
    "geo_blocked": ("Not available in this region", "The platform blocks this video where the server is located.", False),
    "rate_limited": ("Rate limited", "The platform asked this server to slow down. It will retry automatically.", True),
    "bot_check": ("Bot check", "The platform asked for proof of a real visitor. Adding a cookie file for this site may help.", True),
    "extractor_broken": ("Extractor needs an update", "The platform changed something. Update yt-dlp and retry.", False),
    "too_large": ("File too large", "The file is over this server’s size limit.", False),
    "too_long": ("Video too long", "The video is over this server’s duration limit.", False),
    "network": ("Network problem", "The connection dropped. It will retry automatically.", True),
    "storage_error": ("Could not save the file", "The server could not store the result. It will retry automatically.", True),
    "disk_full": ("Server is full", "There is not enough free disk space right now. Try again later.", False),
    "queue_full": ("Queue is full", "Too many downloads are waiting. Try again in a few minutes.", False),
    "platform_degraded": ("Platform paused", "Too many recent failures on this platform. Try again in a few minutes.", False),
    "nothing_to_zip": ("Nothing to zip", "None of these videos has a downloaded file yet. Download them first.", False),
    "unknown": ("Something went wrong", "An unexpected error occurred. Check the server log.", True),
}

# Order matters: first match wins.
PATTERNS = [
    ("bot_check", ("not a bot", "confirm you’re not", "captcha")),
    ("unsupported_url", ("unsupported url",)),
    ("age_restricted", ("confirm your age", "age-restricted", "age restricted")),
    ("geo_blocked", ("not available in your country", "geo restrict", "blocked it in your country")),
    ("rate_limited", ("http error 429", "too many requests", "rate-limit", "rate limit")),
    ("login_required", ("login required", "log in", "sign in to", "use --cookies", "empty media response", "requires authentication")),
    ("private_or_removed", ("private video", "is private", "video unavailable", "has been removed", "no longer available", "does not exist", "not available")),
    ("too_large", ("larger than max-filesize", "file is larger")),
    ("too_long", ("does not pass filter",)),
    ("network", ("timed out", "timeout", "connection reset", "connection aborted", "temporary failure", "unable to download")),
    ("extractor_broken", ("unable to extract", "regex", "unexpected response", "failed to parse json", "unable to parse json")),
]


class AppError(Exception):
    def __init__(self, code: str, detail: str = "", message: str | None = None):
        super().__init__(detail or code)
        self.code = code if code in ERRORS else "unknown"
        self.detail = detail[:500]
        self._message = message

    @property
    def title(self) -> str:
        return ERRORS[self.code][0]

    @property
    def message(self) -> str:
        return self._message or ERRORS[self.code][1]

    @property
    def retryable(self) -> bool:
        return ERRORS[self.code][2]


EngineError = AppError


def classify(exc: BaseException) -> AppError:
    if isinstance(exc, AppError):
        return exc
    text = " ".join(str(e).lower() for e in (exc, exc.__cause__) if e)
    for code, needles in PATTERNS:
        if any(n in text for n in needles):
            return AppError(code, str(exc))
    return AppError("unknown", f"{type(exc).__name__}: {exc}")
