"""Job pipeline: queued -> extracting -> downloading -> processing -> done | failed | cancelled | expired.
The API only validates, writes a row and enqueues. Workers do everything slow."""
import asyncio
import hashlib
import logging
import shutil
import threading
import time
import uuid
from collections import defaultdict
from pathlib import Path

from .config import Settings
from .db import ACTIVE, ALL, Repo
from .engine import EXTRAS, PARTIAL_SUFFIXES, Cancelled, Probe, Request
from .errors import ERRORS, AppError, classify
from .infra import EventBus, Health, LocalStorage, fetch_thumbnail
from .security import SITES, safe_filename, validate_url

log = logging.getLogger("stashd.jobs")
VIDEO_Q = ("1080p", "720p", "480p")
AUDIO_Q = ("mp3", "m4a")


class JobService:
    def __init__(self, s: Settings, repo: Repo, engine, storage: LocalStorage, bus: EventBus, health: Health):
        self.s, self.repo, self.engine, self.storage, self.bus, self.health = s, repo, engine, storage, bus, health
        self.queue: asyncio.Queue = asyncio.Queue()
        self.cancel: set[str] = set()
        self.busy = 0
        self.sems = {k: asyncio.Semaphore(s.per_site_concurrency) for k in SITES}  # per-site cap protects cookies and IPs
        self.pace_locks = {k: asyncio.Lock() for k in SITES}
        self.last = defaultdict(lambda: -1e9)
        self.cache: dict[str, tuple[float, Probe]] = {}
        self.tasks: list[asyncio.Task] = []
        self.bg: set[asyncio.Task] = set()
        self._export_lock = threading.Lock()
        self._peak: dict[str, float] = {}

    async def start(self):
        self.bus.bind(asyncio.get_running_loop())
        shutil.rmtree(self.s.tmp_dir, ignore_errors=True)
        self.s.tmp_dir.mkdir(parents=True, exist_ok=True)
        self.s.thumbs_dir.mkdir(parents=True, exist_ok=True)
        self._peak = {k: r["peak_bps"] or 0.0 for k, r in self.repo.stats_all().items()}
        try:
            await asyncio.to_thread(self.backfill_library)
        except Exception:
            log.exception("could not file existing downloads under their channels")
        loop = asyncio.get_running_loop()
        for j in self.repo.by_states(ACTIVE):  # crash recovery: anything mid-flight starts over
            self.repo.update(j["id"], state="queued", stage="queued", percent=0)
            wait = (j.get("retry_at") or 0) - time.time()
            if wait > 0:  # a retry that was waiting out its backoff keeps waiting, so a restart does not hammer the platform
                loop.call_later(wait, self.queue.put_nowait, j["id"])
            else:
                self.queue.put_nowait(j["id"])
        self.tasks = [asyncio.create_task(self._worker(i)) for i in range(self.s.workers)]
        self.tasks.append(asyncio.create_task(self._janitor()))

    async def stop(self):
        for t in self.tasks:
            t.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)

    def public(self, j: dict) -> dict:
        err = None
        if j["error_code"]:
            title, msg, retry = ERRORS.get(j["error_code"], ERRORS["unknown"])
            err = {"code": j["error_code"], "title": title, "message": msg, "retryable": retry}
        return {
            "id": j["id"], "title": j["title"], "site": j["site"], "site_name": SITES[j["site"]][0],
            "kind": j["kind"], "quality": j["quality"], "state": j["state"], "stage": j["stage"],
            "percent": j["percent"] or 0, "bytes": j["bytes_done"], "total": j["bytes_total"],
            "speed_bps": j["speed_bps"], "eta_s": j["eta_s"], "size_bytes": j["size_bytes"],
            "filename": j["filename"], "thumb": bool(j["has_thumb"]), "attempt": j["attempt"], "error": err,
            "url": j["canonical_url"], "kept": bool(j.get("keep")), "extras": [x for x in (j.get("extras") or "").split(",") if x],
            "created_at": j["created_at"], "expires_at": j["expires_at"],
        }

    def emit(self, jid: str):
        j = self.repo.get(jid)
        if j:
            self.bus.publish("job", self.public(j))

    async def _probe(self, url: str, site: str) -> Probe:
        hit = self.cache.get(url)
        if hit and time.monotonic() - hit[0] < self.s.probe_ttl_s:
            return hit[1]
        try:
            pr = await asyncio.to_thread(self.engine.probe, url, site)
        except Exception as e:
            raise classify(e)
        if len(self.cache) > 500:
            self.cache.clear()
        self.cache[url] = (time.monotonic(), pr)
        return pr

    async def probe(self, url: str) -> dict:
        canon, site = validate_url(url, self.s.allow_any_site)
        if self.health.is_open(site):
            raise AppError("platform_degraded")
        try:
            pr = await self._probe(canon, site)
        except AppError as e:
            self.health.record(site, e.code)
            raise
        return {
            "canonical_url": canon, "site": site, "site_name": SITES[site][0], "title": pr.title,
            "uploader": pr.uploader, "duration": pr.duration, "thumbnail": pr.thumbnail,
            "video_qualities": pr.video_qualities, "audio_qualities": list(AUDIO_Q), "est_bytes": pr.est_bytes,
        }

    async def expand(self, url: str) -> dict:
        canon, site = validate_url(url, self.s.allow_any_site)
        if self.health.is_open(site):
            raise AppError("platform_degraded")
        try:
            items = await asyncio.to_thread(self.engine.expand, canon, site, self.s.max_expand)
        except Exception as e:
            err = classify(e)
            self.health.record(site, err.code)
            raise err
        out, seen = [], set()
        for it in items:
            try:
                c, s = validate_url(it["url"], self.s.allow_any_site)
            except AppError:
                continue
            if c not in seen:
                seen.add(c)
                out.append({"url": c, "site": s, "title": it.get("title", "")})
        return {"site": site, "site_name": SITES[site][0], "count": len(out),
                "capped": len(items) >= self.s.max_expand, "items": out}

    def submit_many(self, urls: list, kind: str, quality: str, extras=()) -> list:
        results = []
        for u in urls[: self.s.max_bulk]:
            try:
                job, created = self.submit(u, kind, quality, extras)
                results.append({"url": u, "created": created, "job": self.public(job)})
            except AppError as e:
                results.append({"url": u, "error": {"code": e.code, "title": e.title, "message": e.message}})
        return results

    def submit(self, url: str, kind: str, quality: str, extras=()) -> tuple[dict, bool]:
        canon, site = validate_url(url, self.s.allow_any_site)
        quality = quality.lower()
        if quality not in (VIDEO_Q if kind == "video" else AUDIO_Q):
            raise AppError("invalid_url", message="Choose a valid quality for this type.")
        extras = tuple(x for x in EXTRAS if x in set(extras or ()))
        h = hashlib.sha256((f"{canon}|{kind}|{quality}" + (f"|{','.join(extras)}" if extras else "")).encode()).hexdigest()
        existing = self.repo.find_reusable(h)
        if existing:
            return existing, False
        if len(self.repo.by_states(ACTIVE)) >= self.s.max_active_jobs:
            raise AppError("queue_full")
        if shutil.disk_usage(self.s.data_dir).free < self.s.min_free_mb * 1024 * 1024:
            raise AppError("disk_full")
        jid, now = uuid.uuid4().hex, time.time()
        self.repo.insert(id=jid, url=url.strip(), canonical_url=canon, site=site, kind=kind, quality=quality,
                         request_hash=h, state="queued", stage="queued", created_at=now, updated_at=now,
                         extras=",".join(extras) or None)
        self.queue.put_nowait(jid)
        self.emit(jid)
        return self.repo.get(jid), True

    def retry(self, jid: str):
        if not self.repo.get(jid):
            return None
        ok = self.repo.transition(
            jid, ("failed", "cancelled", "expired"), "queued", attempt=0, error_code=None, error_detail=None,
            percent=0, bytes_done=None, bytes_total=None, speed_bps=None, eta_s=None, finished_at=None,
            expires_at=None, file_key=None, filename=None, size_bytes=None, exported=0, retry_at=None)
        if ok:
            self.cancel.discard(jid)
            self.queue.put_nowait(jid)
            self.emit(jid)
        return ok

    def cancel_job(self, jid: str):
        j = self.repo.get(jid)
        if not j:
            return None
        if j["state"] not in ACTIVE:
            return False
        if self.repo.transition(jid, ("queued",), "cancelled", finished_at=time.time()):
            self.emit(jid)
        else:
            self.cancel.add(jid)
        return True

    def remove(self, jid: str) -> bool:
        j = self.repo.get(jid)
        if not j:
            return False
        if j["state"] in ACTIVE:
            self.cancel.add(jid)
        if j["file_key"]:
            self.storage.delete(j["file_key"])
        (self.s.thumbs_dir / f"{jid}.img").unlink(missing_ok=True)
        self.repo.delete(jid)
        self.bus.publish("removed", {"id": jid})
        return True

    async def _worker(self, n: int):
        while True:
            jid = await self.queue.get()
            try:
                await self._run(jid)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("worker %s crashed on job %s", n, jid)

    async def _pace(self, site: str):
        async with self.pace_locks[site]:
            wait = self.last[site] + self.s.min_interval_s - time.monotonic()
            if wait > 0:
                await asyncio.sleep(wait)
            self.last[site] = time.monotonic()

    async def _run(self, jid: str):
        job = self.repo.get(jid)
        if not job or job["state"] != "queued":
            return
        site = job["site"]
        if not self.health.allow(site):
            if time.time() - job["updated_at"] > 3600:  # a paused platform gets an hour to recover (counted from the last retry); then give up
                self.repo.transition(jid, ("queued",), "failed", error_code="platform_degraded", finished_at=time.time())
                self.emit(jid)
            else:
                asyncio.get_running_loop().call_later(self.health.remaining(site) + 1, self.queue.put_nowait, jid)
            return
        sem = self.sems[site]
        if sem.locked():  # this platform is at its limit: put the job back so the worker can serve another platform
            asyncio.get_running_loop().call_later(2, self.queue.put_nowait, jid)
            return
        async with sem:
            await self._pace(site)
            self.busy += 1
            try:
                await self._pipeline(job)
            finally:
                self.busy -= 1

    async def _pipeline(self, job: dict):
        jid, site = job["id"], job["site"]
        attempt = job["attempt"] + 1
        workdir = self.s.tmp_dir / jid
        cancelled = lambda: jid in self.cancel  # noqa: E731
        try:
            if not self.repo.transition(jid, ("queued",), "extracting", attempt=attempt, error_code=None, percent=0, retry_at=None):
                return
            self.emit(jid)
            pr = await self._probe(job["canonical_url"], site)
            if cancelled():
                raise Cancelled()
            self.repo.transition(jid, ("extracting",), "downloading", title=pr.title, uploader=pr.uploader, duration=pr.duration)
            self.emit(jid)
            workdir.mkdir(parents=True, exist_ok=True)
            self._attach(site, job["canonical_url"], pr)
            if pr.thumbnail:
                t = asyncio.create_task(self._thumb(jid, pr.thumbnail, job["canonical_url"]))  # never delays or fails the download
                self.bg.add(t)
                t.add_done_callback(self.bg.discard)

            last = [0.0]

            def on_progress(p):  # runs in the download thread
                now = time.monotonic()
                if now - last[0] < 0.5:
                    return
                last[0] = now
                self._note_speed(site, p.speed)
                pct = min(100.0, p.done * 100 / p.total) if p.total else 0.0
                self.repo.update(jid, percent=pct, bytes_done=p.done, bytes_total=p.total, speed_bps=p.speed, eta_s=p.eta)
                self.emit(jid)

            def on_stage(stage):
                if self.repo.transition(jid, ("downloading",), "processing", percent=100):
                    self.emit(jid)

            path = await asyncio.to_thread(
                self.engine.download, job["canonical_url"], site,
                Request(job["kind"], job["quality"], tuple(x for x in (job.get("extras") or "").split(",") if x)),
                workdir, on_progress, on_stage, cancelled)
            if cancelled():
                raise Cancelled()
            filename = safe_filename(pr.title) + path.suffix
            key = f"{jid}/{filename}"
            stem = Path(filename).stem
            try:
                size = await asyncio.to_thread(self.storage.put, key, path)
                for side in sorted(workdir.iterdir()):
                    if side.is_file() and side != path and side.name.startswith(path.stem + ".") and side.suffix not in PARTIAL_SUFFIXES:
                        await asyncio.to_thread(self.storage.put, f"{jid}/{stem}{side.name[len(path.stem):]}", side)
            except OSError as e:
                raise AppError("storage_error", str(e))
            keep = bool((self.repo.get(jid) or {}).get("keep"))  # read again: "save" may have been chosen while it ran
            base = self.s.export_dir or (str(self.s.saved_dir) if keep else "")
            if base and self.repo.claim_export(jid):
                await asyncio.to_thread(self._export, base, site, pr.uploader, filename, key, jid)
            now = time.time()
            if self.repo.transition(jid, ("downloading", "processing"), "done", percent=100, filename=filename, file_key=key,
                                    size_bytes=size, finished_at=now, expires_at=now + self.s.retention_days * 86400,
                                    speed_bps=None, eta_s=None):
                self.repo.stat_done(site, size)
                if not self.s.export_dir and (self.repo.get(jid) or {}).get("keep") and self.repo.claim_export(jid):
                    # "save" was pressed after the check above and before the job finished: copy it now
                    await asyncio.to_thread(self._export, str(self.s.saved_dir), site, pr.uploader, filename, key, jid)
            self.health.record(site)
            self.emit(jid)
        except Cancelled:
            self.repo.transition(jid, ACTIVE, "cancelled", finished_at=time.time())
            self.emit(jid)
        except Exception as e:
            self._fail_or_retry(jid, attempt, classify(e))
        finally:
            self.cancel.discard(jid)
            shutil.rmtree(workdir, ignore_errors=True)

    async def _thumb(self, jid: str, url: str, canon: str = ""):
        dest = self.s.thumbs_dir / f"{jid}.img"
        if dest.is_file() or await asyncio.to_thread(fetch_thumbnail, url, dest):
            self.repo.update(jid, has_thumb=1)
            if canon:
                self._share_thumb(canon, dest)
            self.emit(jid)

    def _share_thumb(self, canon: str, src: Path):
        """Give the channel page the same picture the queue already has (no second download)."""
        for v in self.repo.videos_by_url(canon):
            if not v["has_thumb"]:
                try:
                    shutil.copy2(src, self.s.thumbs_dir / f"cv_{v['id']}.img")
                    self.repo.video_update(v["id"], has_thumb=1)
                except OSError:
                    log.exception("could not copy thumbnail for video %s", v["id"])

    def _attach(self, site: str, canon: str, pr: Probe):
        """File a video under its uploader's channel (created on first sight), so every download shows up in Channels."""
        name = (pr.uploader or "").strip()
        if not name:
            return
        curl = None
        if pr.channel_url:
            try:
                c, s2 = validate_url(pr.channel_url, self.s.allow_any_site)
                curl = c if s2 == site else None
            except AppError:
                pass
        try:
            ch = self.repo.upsert_channel(site, name, curl)
            created = self.repo.upsert_videos(ch["id"], [{"url": canon, "title": pr.title, "duration": pr.duration or None, "thumb_url": pr.thumbnail}])
            if created:
                self.repo.videos_mark_auto(ch["id"], [c["id"] for c in created])
                self.bus.publish("channel", {"id": ch["id"]})
        except Exception:
            log.exception("could not file %s under a channel", canon)

    def backfill_library(self):
        """Runs on start: downloads made before channels existed get their album too. Safe to run again."""
        for j in self.repo.jobs_with_uploader():
            if j["site"] not in SITES:
                continue
            ch = self.repo.upsert_channel(j["site"], j["uploader"])
            created = self.repo.upsert_videos(ch["id"], [{"url": j["canonical_url"], "title": j["title"], "duration": j["duration"] or None}])
            self.repo.videos_mark_auto(ch["id"], [c["id"] for c in created])
            src = self.s.thumbs_dir / f"{j['id']}.img"
            if j["has_thumb"] and src.is_file():
                self._share_thumb(j["canonical_url"], src)

    def _note_speed(self, site: str, bps):
        """Called from the download thread. Writes only when a new record is set, so it is cheap."""
        if not bps:
            return
        for scope in (site, ALL):
            if bps > self._peak.get(scope, 0.0):
                self._peak[scope] = bps
                self.repo.stat_peak(scope, bps)

    def keep_job(self, jid: str) -> bool:
        """"Download and save": keep a permanent copy of this job's file outside the 7-day storage."""
        j = self.repo.get(jid)
        if not j:
            return False
        if j["keep"]:
            return True  # saved already: never copy twice
        self.repo.update(jid, keep=1)
        # with an export folder set, the finished file was copied when it completed
        if j["state"] == "done" and not self.s.export_dir and j["file_key"] and self.storage.path(j["file_key"]).is_file() \
                and self.repo.claim_export(jid):
            self._export(str(self.s.saved_dir), j["site"], j["uploader"], j["filename"], j["file_key"], jid)
        self.emit(jid)
        return True

    def _export(self, base: str, site: str, uploader: str, filename: str, key: str, jid: str):
        """Copy the finished file into <base>/<Site>/<uploader>/. A failure here never fails the job."""
        try:
            folder = Path(base) / SITES[site][0] / safe_filename(uploader or "unknown", 60)
            folder.mkdir(parents=True, exist_ok=True)
            src = self.storage.path(key)
            with self._export_lock:
                dest, n = folder / filename, 0
                while dest.exists():
                    dest = folder / f"{Path(filename).stem} [{jid[:6]}{f'-{n}' if n else ''}]{Path(filename).suffix}"
                    n += 1
                shutil.copy2(src, dest)
                for side in sorted(src.parent.iterdir()):
                    if side.is_file() and side != src:
                        shutil.copy2(side, folder / (dest.stem + side.name[len(src.stem):]))
        except Exception:
            log.exception("export of job %s failed", jid)

    def _fail_or_retry(self, jid: str, attempt: int, err: AppError):
        site = (self.repo.get(jid) or {}).get("site")
        if site:
            self.health.record(site, err.code)
        log.warning("job %s attempt %s failed: %s (%s)", jid, attempt, err.code, err.detail)
        retry = err.retryable and attempt < self.s.max_attempts and (err.code != "unknown" or attempt < 2)
        if retry:
            delay = self.s.backoff_s[min(attempt - 1, len(self.s.backoff_s) - 1)]
            if self.repo.transition(jid, ACTIVE, "queued", error_code=err.code, error_detail=err.detail, percent=0, retry_at=time.time() + delay):
                asyncio.get_running_loop().call_later(delay, self.queue.put_nowait, jid)
        else:
            if self.repo.transition(jid, ACTIVE, "failed", error_code=err.code, error_detail=err.detail, finished_at=time.time()) and site:
                self.repo.stat_failed(site, err.code)
        self.emit(jid)

    async def _janitor(self):
        while True:
            try:
                self.expire_old()
            except Exception:
                log.exception("janitor failed")
            await asyncio.sleep(600)

    def expire_old(self) -> int:
        now, n = time.time(), 0
        for j in self.repo.by_states(("done",)):
            if j["expires_at"] and j["expires_at"] < now:
                if j["file_key"]:
                    self.storage.delete(j["file_key"])
                if self.repo.transition(j["id"], ("done",), "expired", file_key=None):
                    self.emit(j["id"])
                    n += 1
        cutoff = now - self.s.retention_days * 86400
        for j in self.repo.by_states(("failed", "cancelled", "expired")):
            if (j["finished_at"] or j["updated_at"]) < cutoff:
                self.remove(j["id"])
        return n
