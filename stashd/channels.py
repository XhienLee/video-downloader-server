"""Channel library: each channel, profile or playlist is an album of videos you can browse, pick from and
download. Listing is read-only (no downloads); picking videos goes through the normal job queue, so retries,
de-duplication, pacing and the circuit breaker all apply."""
import asyncio
import logging
import secrets
import time
from pathlib import Path
from typing import Optional

from .config import Settings
from .db import ACTIVE, Repo
from .errors import AppError, classify
from .engine import EXTRAS
from .infra import EventBus, fetch_thumbnail
from .jobs import AUDIO_Q, VIDEO_Q, JobService
from .security import SITES, safe_filename, validate_url

log = logging.getLogger("stashd.channels")


class ChannelService:
    def __init__(self, s: Settings, repo: Repo, engine, jobs: JobService, bus: EventBus):
        self.s, self.repo, self.engine, self.jobs, self.bus = s, repo, engine, jobs, bus
        self.bg: set[asyncio.Task] = set()
        self.img_sem = asyncio.Semaphore(4)
        self.tasks: list[asyncio.Task] = []
        self.zips: dict[str, tuple[float, str, list]] = {}

    def start(self):
        self.tasks = [asyncio.create_task(self._auto_loop())]

    async def stop(self):
        for t in self.tasks:
            t.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)

    async def _auto_loop(self):
        while True:
            await asyncio.sleep(60)
            if self.s.auto_refresh_min <= 0:
                continue
            try:
                for ch in self.repo.channels_due(time.time() - self.s.auto_refresh_min * 60):
                    await self.auto_check(ch["id"])
                    await asyncio.sleep(5)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("automatic channel check failed")

    async def auto_check(self, cid: str) -> None:
        """One scheduled look at a followed channel. A failure is kept as a short note on the channel, never raised."""
        ch = self.repo.channel_get(cid)
        if not ch or not ch["follow"]:
            return
        try:
            await self.refresh(cid)
        except AppError as e:
            self.repo.channel_set(cid, last_checked=time.time(), last_error=e.title)
        except Exception:
            log.exception("automatic check of channel %s failed", cid)
            self.repo.channel_set(cid, last_checked=time.time(), last_error="Something went wrong")

    async def _auto_queue(self, cid: str) -> int:
        """Queue the videos that appeared since following started, in the options chosen for the channel."""
        ch = self.repo.channel_get(cid)
        if not ch or not (ch["follow"] and ch["auto_dl"]):
            return 0
        kind, quality = ch["auto_kind"] or "video", ch["auto_quality"] or "720p"
        extras = tuple(x for x in (ch["auto_extras"] or "").split(",") if x)
        handled, queued = [], 0
        for v in self.repo.videos_pending_auto(cid, self.s.auto_download_max):
            try:
                job, created = self.jobs.submit(v["url"], kind, quality, extras)
            except AppError as e:
                if e.code in ("queue_full", "disk_full"):
                    break
                handled.append(v["id"])
                continue
            handled.append(v["id"])
            queued += created
            if ch["auto_save"]:
                await asyncio.to_thread(self.jobs.keep_job, job["id"])
        self.repo.videos_mark_auto(cid, handled)
        return queued

    def set_follow(self, cid: str, on: bool, auto_download: bool = False, kind: str = "video", quality: str = "720p",
                   save: bool = False, extras=()) -> Optional[dict]:
        ch = self.repo.channel_get(cid)
        if not ch:
            return None
        if on and not ch["url"]:
            raise AppError("invalid_url", message="This channel was made from a downloaded video and has no channel link yet. Use Add channel with its link first.")
        if quality.lower() not in (VIDEO_Q if kind == "video" else AUDIO_Q):
            raise AppError("invalid_url", message="Choose a valid quality for this type.")
        auto = bool(on and auto_download)
        if auto and not ch["auto_dl"]:
            self.repo.videos_mark_auto(cid)
        fields = dict(follow=int(bool(on)), auto_dl=int(auto), auto_kind=kind, auto_quality=quality.lower(), auto_save=int(bool(save)),
                      auto_extras=",".join(x for x in EXTRAS if x in set(extras or ())) or None)
        if on and not ch["follow"]:
            fields.update(last_checked=time.time(), last_error=None)
        self.repo.channel_set(cid, **fields)
        self.bus.publish("channel", {"id": cid})
        return self.detail(cid)

    async def _list(self, canon: str, site: str, limit: int) -> dict:
        if self.jobs.health.is_open(site):
            raise AppError("platform_degraded")
        try:
            meta = await asyncio.to_thread(self.engine.list_channel, canon, site, limit)
        except Exception as e:
            err = classify(e)
            self.jobs.health.record(site, err.code)
            raise err
        items, seen = [], set()
        for it in meta["items"]:
            try:
                c, s = validate_url(it["url"], self.s.allow_any_site)
            except AppError:
                continue
            if s == site and c not in seen:
                seen.add(c)
                items.append({**it, "url": c, "thumb_url": it.get("thumbnail")})
        if not items:
            raise AppError("login_required", message="No videos were listed. The link may be wrong, private, or need a cookie file for this site.")
        return {"name": meta.get("name") or "", "avatar": meta.get("avatar"), "items": items}

    async def add(self, url: str) -> dict:
        canon, site = validate_url(url, self.s.allow_any_site)
        meta = await self._list(canon, site, self.s.max_expand)
        ch = self.repo.upsert_channel(site, meta["name"], canon, meta["avatar"])
        created = self.repo.upsert_videos(ch["id"], meta["items"], reposition=True)
        self._fetch_images(ch, created, meta["items"])
        await self._auto_queue(ch["id"])
        self.bus.publish("channel", {"id": ch["id"]})
        return self.detail(ch["id"])

    async def refresh(self, cid: str, more: bool = False) -> Optional[dict]:
        ch = self.repo.channel_get(cid)
        if not ch:
            return None
        if not ch["url"]:
            raise AppError("invalid_url", message="This channel was made from a downloaded video and has no channel link yet. Use Add channel with its link.")
        have = len(self.repo.channel_videos(cid))
        limit = min(self.s.max_channel_videos, have + self.s.max_expand) if more else max(self.s.max_expand, 1)
        meta = await self._list(ch["url"], ch["site"], limit)
        created = self.repo.upsert_videos(cid, meta["items"], reposition=True)
        if more:
            self.repo.videos_mark_auto(cid, [c["id"] for c in created])
        # "Load more" that finds nothing new means the channel is fully listed
        self.repo.channel_update(cid, complete=1 if (more and not created) else (0 if created else ch["complete"]))
        self.repo.channel_set(cid, last_checked=time.time(), last_error=None)
        self._fetch_images(self.repo.channel_get(cid), created, meta["items"], meta["avatar"])
        if not more:
            await self._auto_queue(cid)
        self.bus.publish("channel", {"id": cid})
        return self.detail(cid)

    def _fetch_images(self, ch: dict, created: list, items: list, avatar: Optional[str] = None):
        """Save our own copy of the channel picture and the video thumbnails, in the background."""
        jobs = []
        want_avatar = avatar or ch.get("avatar_url")
        if want_avatar and not ch["has_avatar"]:
            jobs.append((want_avatar, self.s.thumbs_dir / f"ca_{ch['id']}.img", ("channel", ch["id"])))
        ids = {c["url"]: c["id"] for c in created}
        for it in items:
            vid = ids.get(it["url"])
            if vid is None:
                row = next(iter(self.repo.videos_by_url(it["url"])), None)
                if row and not row["has_thumb"] and row["channel_id"] == ch["id"]:
                    vid = row["id"]
            if vid and it.get("thumb_url"):
                jobs.append((it["thumb_url"], self.s.thumbs_dir / f"cv_{vid}.img", ("video", vid)))
        if jobs:
            t = asyncio.create_task(self._images(ch["id"], jobs))
            self.bg.add(t)
            t.add_done_callback(self.bg.discard)

    async def _images(self, cid: str, jobs: list):
        async def one(url, dest, target):
            async with self.img_sem:
                ok = dest.is_file() or await asyncio.to_thread(fetch_thumbnail, url, dest)
            if ok:
                kind, ident = target
                if kind == "channel":
                    self.repo.channel_update(ident, has_avatar=1)
                else:
                    self.repo.video_update(ident, has_thumb=1)
            return ok

        results = await asyncio.gather(*(one(*j) for j in jobs), return_exceptions=True)
        if any(r is True for r in results):
            self.bus.publish("channel", {"id": cid})

    def list_view(self) -> list:
        return [{"id": c["id"], "name": c["name"], "site": c["site"], "site_name": SITES[c["site"]][0],
                 "video_count": c["video_count"], "downloaded": c["downloaded"], "has_avatar": bool(c["has_avatar"]),
                 "following": bool(c["follow"]), "updated_at": c["updated_at"]} for c in self.repo.channels_list()]

    def detail(self, cid: str) -> Optional[dict]:
        ch = self.repo.channel_get(cid)
        if not ch:
            return None
        vids = self.repo.channel_videos(cid)
        latest = self.repo.latest_jobs_for_urls([v["url"] for v in vids])
        videos = []
        for v in vids:
            j = latest.get(v["url"])
            videos.append({
                "id": v["id"], "url": v["url"], "title": v["title"], "duration": v["duration"], "upload_date": v["upload_date"],
                "views": v["views"], "thumb": bool(v["has_thumb"]),
                "state": j["state"] if j else "new", "stage": j["stage"] if j else None, "percent": (j["percent"] or 0) if j else 0,
                "job_id": j["id"] if j else None, "size_bytes": j["size_bytes"] if j else None,
                "kind": j["kind"] if j else None, "quality": j["quality"] if j else None, "kept": bool(j and j["keep"]),
            })
        n = len(videos)
        return {"id": ch["id"], "name": ch["name"], "site": ch["site"], "site_name": SITES[ch["site"]][0], "url": ch["url"],
                "has_avatar": bool(ch["has_avatar"]), "updated_at": ch["updated_at"],
                "can_refresh": bool(ch["url"]),
                "follow": {"on": bool(ch["follow"]), "auto_download": bool(ch["auto_dl"]), "kind": ch["auto_kind"] or "video",
                           "quality": ch["auto_quality"] or "720p", "save": bool(ch["auto_save"]),
                           "extras": [x for x in (ch["auto_extras"] or "").split(",") if x],
                           "last_checked": ch["last_checked"], "last_error": ch["last_error"], "interval_min": self.s.auto_refresh_min},
                "can_more": bool(ch["url"]) and not ch["complete"] and self.s.max_expand <= n < self.s.max_channel_videos,
                "videos": videos}

    async def download(self, cid: str, video_ids: Optional[list], kind: str, quality: str, save: bool, extras=()) -> Optional[dict]:
        if not self.repo.channel_get(cid):
            return None
        vids = self.repo.channel_videos(cid)
        if video_ids is not None:
            want = set(video_ids)
            vids = [v for v in vids if v["id"] in want]
        if not vids:
            raise AppError("invalid_url", message="Pick at least one video first.")
        queued = existing = failed = 0
        first_error = None
        for v in vids:
            try:
                job, created = self.jobs.submit(v["url"], kind, quality, extras)
            except AppError as e:
                failed += 1
                first_error = first_error or e
                if e.code in ("queue_full", "disk_full"):
                    failed += len(vids) - (queued + existing + failed)
                    break
                continue
            queued += created
            existing += (not created)
            if save:
                await asyncio.to_thread(self.jobs.keep_job, job["id"])
        out = {"queued": queued, "existing": existing, "failed": failed, "saved": bool(save)}
        if save:
            out["saved_to"] = self.s.export_dir or str(self.s.saved_dir)
        if first_error:
            out["error"] = {"code": first_error.code, "title": first_error.title, "message": first_error.message}
        return out

    def remove_downloads(self, cid: str, video_ids: list) -> Optional[int]:
        """Delete the files and queue entries of the chosen videos. The videos stay in the album."""
        if not self.repo.channel_get(cid):
            return None
        want, n = set(video_ids), 0
        for v in self.repo.channel_videos(cid):
            if v["id"] in want:
                for j in self.repo.jobs_for_url(v["url"]):
                    n += self.jobs.remove(j["id"])
        return n

    def make_zip(self, cid: str, video_ids: Optional[list]) -> Optional[dict]:
        """Plan a ZIP of the downloaded videos (and their subtitles, thumbnails ...). Returns a link token that works for 10 minutes (it can be reused until then)."""
        ch = self.repo.channel_get(cid)
        if not ch:
            return None
        vids = self.repo.channel_videos(cid)
        if video_ids is not None:
            want = set(video_ids)
            vids = [v for v in vids if v["id"] in want]
        files, used, count = [], set(), 0
        for v in vids:
            for j in reversed(self.repo.jobs_for_url(v["url"])):
                p = self.jobs.storage.path(j["file_key"]) if j["state"] == "done" and j["file_key"] else None
                if p and p.is_file():
                    break
            else:
                continue
            stem = p.stem if p.stem.casefold() not in used else f"{p.stem} [{j['id'][:6]}]"
            used.add(stem.casefold())
            count += 1
            files.append((stem + p.suffix, p))
            files += [(stem + f.name[len(p.stem):], f) for f in sorted(p.parent.iterdir()) if f.is_file() and f != p]
        if not files:
            raise AppError("nothing_to_zip")
        now = time.time()
        self.zips = {k: z for k, z in self.zips.items() if z[0] > now}
        token = secrets.token_urlsafe(18)
        self.zips[token] = (now + 600, safe_filename(ch["name"]) + ".zip", files)
        return {"url": f"/api/v1/zips/{token}", "files": len(files), "videos": count}

    def zip_for(self, token: str) -> Optional[tuple[str, list]]:
        z = self.zips.get(token)
        return (z[1], z[2]) if z and z[0] > time.time() else None

    def delete(self, cid: str) -> bool:
        if not self.repo.channel_get(cid):
            return False
        for vid in self.repo.channel_delete(cid):
            (self.s.thumbs_dir / f"cv_{vid}.img").unlink(missing_ok=True)
        (self.s.thumbs_dir / f"ca_{cid}.img").unlink(missing_ok=True)
        self.bus.publish("channel", {"id": cid, "removed": True})
        return True
