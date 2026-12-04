"""Channel library: each channel, profile or playlist is an album of videos you can browse, pick from and
download. Listing is read-only (no downloads); picking videos goes through the normal job queue, so retries,
de-duplication, pacing and the circuit breaker all apply."""
import asyncio
import logging
import time
from typing import Optional

from .config import Settings
from .db import ACTIVE, Repo
from .errors import AppError, classify
from .infra import EventBus, fetch_thumbnail
from .jobs import JobService
from .security import SITES, validate_url

log = logging.getLogger("stashd.channels")


class ChannelService:
    def __init__(self, s: Settings, repo: Repo, engine, jobs: JobService, bus: EventBus):
        self.s, self.repo, self.engine, self.jobs, self.bus = s, repo, engine, jobs, bus
        self.bg: set[asyncio.Task] = set()
        self.img_sem = asyncio.Semaphore(4)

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
                c, s = validate_url(it["url"])
            except AppError:
                continue
            if s == site and c not in seen:
                seen.add(c)
                items.append({**it, "url": c, "thumb_url": it.get("thumbnail")})
        if not items:
            raise AppError("login_required", message="No videos were listed. The link may be wrong, private, or need a cookie file for this site.")
        return {"name": meta.get("name") or "", "avatar": meta.get("avatar"), "items": items}

    async def add(self, url: str) -> dict:
        canon, site = validate_url(url)
        meta = await self._list(canon, site, self.s.max_expand)
        ch = self.repo.upsert_channel(site, meta["name"], canon, meta["avatar"])
        created = self.repo.upsert_videos(ch["id"], meta["items"], reposition=True)
        self._fetch_images(ch, created, meta["items"])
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
        # "Load more" that finds nothing new means the channel is fully listed
        self.repo.channel_update(cid, complete=1 if (more and not created) else (0 if created else ch["complete"]))
        self._fetch_images(self.repo.channel_get(cid), created, meta["items"], meta["avatar"])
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
                 "updated_at": c["updated_at"]} for c in self.repo.channels_list()]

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
                "can_more": bool(ch["url"]) and not ch["complete"] and self.s.max_expand <= n < self.s.max_channel_videos,
                "videos": videos}

    async def download(self, cid: str, video_ids: Optional[list], kind: str, quality: str, save: bool) -> Optional[dict]:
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
                job, created = self.jobs.submit(v["url"], kind, quality)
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

    def delete(self, cid: str) -> bool:
        if not self.repo.channel_get(cid):
            return False
        for vid in self.repo.channel_delete(cid):
            (self.s.thumbs_dir / f"cv_{vid}.img").unlink(missing_ok=True)
        (self.s.thumbs_dir / f"ca_{cid}.img").unlink(missing_ok=True)
        self.bus.publish("channel", {"id": cid, "removed": True})
        return True
