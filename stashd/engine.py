"""The only module that knows about yt-dlp. Everything else talks to the Engine interface,
so a fallback provider (for example a Cobalt instance) can be added without touching the rest."""
import logging
import os
import re
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional
from urllib.parse import urlsplit

from .config import Settings
from .errors import AppError, classify

log = logging.getLogger("stashd.engine")

VIDEO_HEIGHTS = (1080, 720, 480)
EXTRAS = ("subs", "description", "thumb", "meta")
SIDECAR_SUFFIXES = {".srt", ".vtt", ".ass", ".lrc", ".description", ".json", ".jpg", ".jpeg", ".png", ".webp"}
PARTIAL_SUFFIXES = {".part", ".ytdl", ".temp"}
AUDIO_BYTES_PER_S = {"mp3": 24_000, "m4a": 16_000}  # rough 192 / 128 kbps, only for size estimates


class Cancelled(Exception):
    pass


@dataclass
class Probe:
    title: str
    uploader: str
    duration: int
    thumbnail: Optional[str] = None
    channel_url: Optional[str] = None
    video_qualities: list = field(default_factory=lambda: [f"{h}p" for h in VIDEO_HEIGHTS])
    est_bytes: dict = field(default_factory=dict)


@dataclass
class Request:
    kind: str     # video | audio
    quality: str  # 1080p | 720p | 480p | mp3 | m4a
    extras: tuple = ()  # any of EXTRAS: saved next to the video as subtitle, description, thumbnail and info files


@dataclass
class Progress:
    done: int
    total: Optional[int]
    speed: Optional[float]
    eta: Optional[int]


ProgressCb = Callable[[Progress], None]
StageCb = Callable[[str], None]
CancelCb = Callable[[], bool]


def _https(u) -> Optional[str]:
    return u if isinstance(u, str) and u.startswith("https://") else None


def _pick_thumb(e: dict) -> Optional[str]:
    """A card-sized thumbnail: the first one 200-700px wide, else the last (usually the largest)."""
    thumbs = [t for t in (e.get("thumbnails") or []) if _https(t.get("url"))]
    for t in thumbs:
        if 200 <= (t.get("width") or 0) <= 700:
            return t["url"]
    return thumbs[-1]["url"] if thumbs else _https(e.get("thumbnail"))


def _pick_avatar(info: dict) -> Optional[str]:
    thumbs = [t for t in (info.get("thumbnails") or []) if _https(t.get("url")) and "avatar" in str(t.get("id", ""))]
    thumbs.sort(key=lambda t: (t.get("id") != "avatar_uncropped", -(t.get("width") or 0)))
    return thumbs[0]["url"] if thumbs else None


def _upload_date(e: dict) -> Optional[str]:
    d = e.get("upload_date")
    if d and re.fullmatch(r"\d{8}", str(d)):
        return str(d)
    ts = e.get("timestamp") or e.get("release_timestamp")
    return time.strftime("%Y%m%d", time.gmtime(ts)) if isinstance(ts, (int, float)) else None


def main_file(workdir: Path) -> Path:
    """The video or audio file among everything yt-dlp wrote (never a subtitle, thumbnail or info file)."""
    files = [p for p in workdir.iterdir() if p.is_file() and p.suffix not in PARTIAL_SUFFIXES]
    media = [p for p in files if p.suffix.lower() not in SIDECAR_SUFFIXES]
    if not (media or files):
        raise AppError("too_large")
    return max(media or files, key=lambda p: p.stat().st_size)


def video_codec(path: Path) -> Optional[str]:
    """The codec of the first video stream (h264, av1, vp9...), or None if ffprobe is missing or finds none."""
    if not shutil.which("ffprobe"):
        return None
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=codec_name",
                        "-of", "csv=p=0", str(path)], capture_output=True, text=True, timeout=60)
    return r.stdout.strip().splitlines()[0] if r.returncode == 0 and r.stdout.strip() else None


def to_h264(path: Path, on_stage: StageCb, cancelled: CancelCb) -> None:
    """Re-encode an AV1 or VP9 video to H.264 + AAC in place, so it plays on every phone, TV and player.
    Keeps the original if ffmpeg is missing or fails: a file that plays in fewer places beats no file."""
    codec = video_codec(path)
    if codec in (None, "h264") or not shutil.which("ffmpeg"):
        return
    on_stage("processing")
    tmp = path.with_name(path.stem + ".h264.temp")  # .temp is never picked up as the video or a sidecar
    cmd = ["ffmpeg", "-y", "-v", "error", "-i", str(path), "-map", "0:v:0", "-map", "0:a:0?",
           "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
           "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2",  # H.264 in 4:2:0 needs even width and height
           "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", "-f", "mp4", str(tmp)]
    log.info("converting %s from %s to h264", path.name, codec)
    proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    try:
        while proc.poll() is None:
            if cancelled():
                proc.kill()
                raise Cancelled()
            time.sleep(0.5)
        if proc.returncode == 0 and tmp.exists() and tmp.stat().st_size > 0:
            os.replace(tmp, path)
        else:
            err = (proc.stderr.read() or b"").decode(errors="replace")[-300:]
            log.warning("h264 conversion of %s failed, keeping the %s file: %s", path.name, codec, err)
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait()
        if proc.stderr:
            proc.stderr.close()
        tmp.unlink(missing_ok=True)


VIDEO_FORMAT = "bv*+ba/b"  # no codec filter here: a filter would override the quality the user picked


def video_sort(height):
    return [f"res:{height}", "vcodec:h264", "acodec:aac"]


class YtDlpEngine:
    name = "yt-dlp"

    def __init__(self, s: Settings):
        import yt_dlp  # imported lazily so the demo engine works without it

        self.yt, self.s = yt_dlp, s
        self.version = yt_dlp.version.__version__

    def _opts(self, site: str) -> dict:
        o = {
            "quiet": True, "no_warnings": True, "noplaylist": True,
            "socket_timeout": 20, "retries": 3, "fragment_retries": 3,
            "max_filesize": self.s.max_filesize_mb * 1024 * 1024,
            "match_filter": self.yt.utils.match_filter_func(f"duration <=? {self.s.max_duration_s}"),
        }
        cookies = self.s.cookies_dir / f"{site}.txt"  # per-site profile: cookie-less unless you add the file
        if cookies.is_file():
            o["cookiefile"] = str(cookies)
        return o

    def probe(self, url: str, site: str) -> Probe:
        try:
            with self.yt.YoutubeDL({**self._opts(site), "skip_download": True}) as y:
                info = y.extract_info(url, download=False)
        except Exception as e:
            raise classify(e)
        if info and info.get("entries"):
            info = next(iter(info["entries"]), None)
        if not info:
            raise AppError("private_or_removed")
        dur = int(info.get("duration") or 0)
        if dur and dur > self.s.max_duration_s:
            raise AppError("too_long")

        fmts = info.get("formats") or []
        size = lambda f: f.get("filesize") or f.get("filesize_approx")
        vids = [f for f in fmts if f.get("vcodec") not in (None, "none")]
        auds = [f for f in fmts if f.get("acodec") not in (None, "none") and f.get("vcodec") in (None, "none")]
        best_a = max(auds, key=lambda f: f.get("abr") or 0, default=None)
        maxh = max((f.get("height") or 0 for f in vids), default=0)
        offered = [h for h in VIDEO_HEIGHTS if maxh >= h] or ([480] if maxh else list(VIDEO_HEIGHTS))
        est: dict = {}
        for h in offered:
            c = [f for f in vids if (f.get("height") or 0) <= h]
            best = max(c, key=lambda f: ((f.get("height") or 0), f.get("tbr") or 0), default=None)
            s = size(best) if best else None
            if s and best_a and best.get("acodec") in (None, "none"):
                s += size(best_a) or 0
            est[f"{h}p"] = s
        for a, rate in AUDIO_BYTES_PER_S.items():
            est[a] = dur * rate if dur else None
        return Probe(
            title=info.get("title") or "Untitled", uploader=info.get("uploader") or info.get("channel") or "",
            duration=dur, thumbnail=info.get("thumbnail"),
            channel_url=info.get("channel_url") or info.get("uploader_url"),
            video_qualities=[f"{h}p" for h in offered], est_bytes=est,
        )

    def expand(self, url: str, site: str, limit: int) -> list:
        """List the videos behind a channel, profile or playlist link (flat: no per-video requests)."""
        if site == "youtube" and re.fullmatch(r"/(@[^/]+|channel/[^/]+|c/[^/]+|user/[^/]+)", urlsplit(url).path):
            url = url.rstrip("/") + "/videos"  # the channel root only lists tabs, not videos
        o = {**self._opts(site), "noplaylist": False, "extract_flat": "in_playlist", "skip_download": True,
             "playlistend": limit}
        o.pop("match_filter", None)
        o.pop("max_filesize", None)
        try:
            with self.yt.YoutubeDL(o) as y:
                info = y.extract_info(url, download=False)
        except Exception as e:
            raise classify(e)
        out: list = []

        def walk(e):
            if not e or len(out) >= limit:
                return
            if e.get("entries") is not None:
                for x in e["entries"]:
                    walk(x)
                return
            link = e.get("webpage_url") or e.get("url")
            if link and str(link).startswith("http"):
                out.append({"url": link, "title": e.get("title") or ""})

        walk(info)
        return out

    def list_channel(self, url: str, site: str, limit: int) -> dict:
        """A channel, profile or playlist as an album: its name, picture and videos with thumbnail, length,
        date and views where the platform gives them. Flat listing, so no per-video requests."""
        u = urlsplit(url)
        playlist = site == "youtube" and ("list=" in u.query or u.path.startswith("/playlist"))
        if site == "youtube" and not playlist and re.fullmatch(r"/(@[^/]+|channel/[^/]+|c/[^/]+|user/[^/]+)", u.path):
            url = url.rstrip("/") + "/videos"
        o = {**self._opts(site), "noplaylist": False, "extract_flat": "in_playlist", "skip_download": True, "playlistend": limit}
        o.pop("match_filter", None)
        o.pop("max_filesize", None)
        try:
            with self.yt.YoutubeDL(o) as y:
                info = y.extract_info(url, download=False)
        except Exception as e:
            raise classify(e)
        items: list = []

        def walk(e):
            if not e or len(items) >= limit:
                return
            if e.get("entries") is not None:
                for x in e["entries"]:
                    walk(x)
                return
            link = e.get("webpage_url") or e.get("url")
            if link and str(link).startswith("http"):
                items.append({"url": link, "title": e.get("title") or "", "duration": int(e["duration"]) if e.get("duration") else None,
                              "upload_date": _upload_date(e), "views": e.get("view_count"), "thumbnail": _pick_thumb(e),
                              "uploader": e.get("uploader") or e.get("channel")})

        walk(info)
        info = info or {}
        name = info.get("title") if playlist else (info.get("channel") or info.get("uploader"))
        name = name or next((i["uploader"] for i in items if i.get("uploader")), None) or info.get("title") or ""
        name = re.sub(r"\s+-\s+(Videos|Shorts|Live)$", "", name).strip()
        return {"name": name, "avatar": _pick_avatar(info), "items": items}

    def _add_extras(self, o: dict, extras: tuple) -> None:
        pps = o.setdefault("postprocessors", [])
        if "subs" in extras:
            langs = [x.strip() for x in self.s.sub_langs.split(",") if x.strip()] or ["en"]
            o.update(writesubtitles=True, writeautomaticsub=True, subtitleslangs=langs, subtitlesformat="srt/best")
            pps.append({"key": "FFmpegSubtitlesConvertor", "format": "srt", "when": "before_dl"})
        if "description" in extras:
            o["writedescription"] = True
        if "thumb" in extras:
            o["writethumbnail"] = True
            pps.append({"key": "FFmpegThumbnailsConvertor", "format": "jpg", "when": "before_dl"})
        if "meta" in extras:
            o["writeinfojson"] = True
        if not pps:
            o.pop("postprocessors", None)

    def download(self, url: str, site: str, req: Request, workdir: Path,
                 on_progress: ProgressCb, on_stage: StageCb, cancelled: CancelCb) -> Path:
        def hook(d):
            if cancelled():
                raise Cancelled()
            if d.get("status") == "downloading":
                total = d.get("total_bytes") or d.get("total_bytes_estimate")
                on_progress(Progress(d.get("downloaded_bytes") or 0, total, d.get("speed"), d.get("eta")))

        def pp_hook(d):
            if d.get("status") == "started" and d.get("postprocessor") not in ("FFmpegSubtitlesConvertor", "FFmpegThumbnailsConvertor"):
                on_stage("processing")

        o = {**self._opts(site), "outtmpl": str(workdir / "%(id)s.%(ext)s"),
             "progress_hooks": [hook], "postprocessor_hooks": [pp_hook]}
        if req.kind == "video":
            h = int(req.quality.rstrip("p"))
            # "res" is the shorter side, so a 720x1280 vertical video counts as 720p (a height filter would skip it).
            # H.264 + AAC only wins ties at that quality; anything else is converted to H.264 afterwards.
            o["format"] = VIDEO_FORMAT
            o["format_sort"] = video_sort(h)
            o["merge_output_format"] = "mp4"
            o["postprocessor_args"] = {"merger+ffmpeg_o": ["-movflags", "+faststart"]}  # lets the file stream before it is fully loaded
        else:
            o["format"] = "ba/b"
            o["postprocessors"] = [{"key": "FFmpegExtractAudio", "preferredcodec": req.quality, "preferredquality": "192"}]
        self._add_extras(o, req.extras)
        try:
            with self.yt.YoutubeDL(o) as y:
                info = y.extract_info(url, download=True)
        except Cancelled:
            raise
        except Exception as e:
            ei = getattr(e, "exc_info", None) or (None, None, None)
            if isinstance(e.__cause__, Cancelled) or isinstance(ei[1], Cancelled):
                raise Cancelled()
            raise classify(e)
        if info is None:
            raise AppError("too_long")
        path = main_file(workdir)  # an empty folder means max_filesize skipped it silently
        if req.kind == "video" and self.s.convert_h264:
            to_h264(path, on_stage, cancelled)
        return path


class DemoEngine:
    """Simulated engine so the whole pipeline (queue, progress, retention) runs with no network and no yt-dlp."""
    name = "demo"
    version = "demo"
    _TITLES = {
        "youtube": ("Rainforest at dawn, 4K time-lapse", "Canopy Films", 252, 410),
        "tiktok": ("Sourdough in 23 seconds", "@maker", 23, 14),
        "instagram": ("Studio tour, reel", "@studio.notes", 41, 22),
        "facebook": ("Harbour market, public video", "Harbour Market", 125, 48),
        "other": ("Open-air concert, full set", "Riverside Sessions", 310, 120),
    }
    _PATTERNS = {
        "youtube": "https://www.youtube.com/watch?v=demo{}", "tiktok": "https://www.tiktok.com/@maker/video/70000000{}",
        "instagram": "https://www.instagram.com/reel/demo{}/", "facebook": "https://www.facebook.com/reel/90000{}",
        "other": "https://videos.example.org/watch/demo{}",
    }

    def __init__(self, s: Settings):
        self.s = s

    def probe(self, url: str, site: str) -> Probe:
        if "private" in url.lower():
            raise AppError("login_required" if site == "instagram" else "private_or_removed")
        title, by, dur, mb = self._TITLES[site]
        mb_bytes = mb * 1_000_000
        est = {"1080p": mb_bytes, "720p": int(mb_bytes * .6), "480p": int(mb_bytes * .35),
               "mp3": int(mb_bytes * .12), "m4a": int(mb_bytes * .14)}
        time.sleep(0.4)
        return Probe(title=title, uploader=by, duration=dur, est_bytes=est)

    def expand(self, url, site, limit):
        u = url.lower()
        if any(k in u for k in ("/video/", "watch?v=", "/reel/", "/shorts/")) or not any(
                k in u for k in ("channel", "playlist", "/@", "/user/", "/c/")):
            return [{"url": url, "title": ""}]
        pat = self._PATTERNS[site]
        return [{"url": pat.format(i), "title": f"Demo video {i}"} for i in range(1, min(limit, 6) + 1)]

    def list_channel(self, url, site, limit) -> dict:
        u = url.lower()
        name = self._TITLES[site][1]
        if any(k in u for k in ("/video/", "watch?v=", "/reel/", "/shorts/")) or not any(
                k in u for k in ("channel", "playlist", "/@", "/user/", "/c/")):
            return {"name": name, "avatar": None, "items": [{"url": url, "title": self._TITLES[site][0], "duration": self._TITLES[site][2]}]}
        pat = self._PATTERNS[site]
        items = [{"url": pat.format(i), "title": f"Demo video {i}", "duration": 30 + i * 47, "views": i * 1234,
                  "upload_date": time.strftime("%Y%m%d", time.gmtime(time.time() - i * 86400 * 3))} for i in range(1, min(limit, 12) + 1)]
        return {"name": name, "avatar": None, "items": items}

    def download(self, url, site, req, workdir, on_progress, on_stage, cancelled) -> Path:
        total = self._TITLES[site][3] * 1_000_000
        steps = 24
        for i in range(steps + 1):
            if cancelled():
                raise Cancelled()
            on_progress(Progress(total * i // steps, total, 2_400_000.0, max(0, (steps - i) // 4)))
            time.sleep(0.15)
        on_stage("processing")
        time.sleep(0.6)
        ext = "mp4" if req.kind == "video" else req.quality
        out = workdir / f"demo.{ext}"
        out.write_bytes(b"stashd demo file\n" * 64)
        if "subs" in req.extras:
            (workdir / "demo.en.srt").write_text("1\n00:00:00,000 --> 00:00:02,000\nDemo subtitle\n", encoding="utf-8")
        if "description" in req.extras:
            (workdir / "demo.description").write_text("Demo description\n", encoding="utf-8")
        if "thumb" in req.extras:
            (workdir / "demo.jpg").write_bytes(b"\xff\xd8\xff\xe0demo")
        if "meta" in req.extras:
            (workdir / "demo.info.json").write_text('{"title": "demo", "padding": "' + "x" * 4000 + '"}', encoding="utf-8")
        return out


def make_engine(s: Settings):
    if s.engine in ("auto", "yt-dlp"):
        try:
            return YtDlpEngine(s)
        except ImportError:
            if s.engine == "yt-dlp":
                raise
            log.warning("yt-dlp is not installed; running the demo engine. Nothing will really download.")
    return DemoEngine(s)
