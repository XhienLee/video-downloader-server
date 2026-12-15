import asyncio
import json
import logging
import re
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal, Optional
from urllib.parse import quote

from fastapi import APIRouter, FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .channels import ChannelService
from .config import settings as S
from .db import Repo
from .engine import make_engine
from .errors import AppError
from .gate import PasswordGate
from .headers import SecurityHeaders
from .hostguard import HostGuard
from .infra import EventBus, Health, LocalStorage, cookie_days_left, image_mime, zip_stream
from .jobs import JobService
from .security import SITES, RateLimiter, real_client

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
STATUS = {"invalid_url": 400, "unsupported_url": 400, "rate_limited": 429,
          "platform_degraded": 503, "disk_full": 503, "queue_full": 503, "nothing_to_zip": 409}

repo = Repo(S.db_path)
bus, health = EventBus(), Health(repo=repo)
storage = LocalStorage(S.files_dir)
engine = make_engine(S)
svc = JobService(S, repo, engine, storage, bus, health)
channels = ChannelService(S, repo, engine, svc, bus)
limiter = RateLimiter(S.rate_per_min)


@asynccontextmanager
async def lifespan(_: FastAPI):
    await svc.start()
    channels.start()
    yield
    await channels.stop()
    await svc.stop()


app = FastAPI(title="Stashd", version="0.1.0", lifespan=lifespan)


api = APIRouter(prefix="/api/v1")


@app.exception_handler(AppError)
async def app_error(_: Request, e: AppError):
    body = {"error": {"code": e.code, "title": e.title, "message": e.message, "retryable": e.retryable}}
    return JSONResponse(body, status_code=STATUS.get(e.code, 422))


def client_ip(host: Optional[str], forwarded: Optional[str]) -> str:
    return real_client(host, forwarded, S.trust_proxy, S.proxy_hops, S.trusted_proxies)


def throttle(request: Request):
    if not limiter.allow(client_ip(request.client.host if request.client else None, request.headers.get("x-forwarded-for"))):
        raise AppError("rate_limited", message="Too many requests from this address. Wait a minute and try again.")


app.add_middleware(PasswordGate, password=lambda: S.password, client_ip=client_ip)
# Added last, so it runs first: an unknown Host or a cross-site POST is refused before the password check.
# Behind a trusted reverse proxy only the Host-name check is skipped (the proxy decides the public name);
# cross-site POSTs are still refused.
app.add_middleware(HostGuard, allowed=lambda: S.allowed_hosts, behind_proxy=lambda: S.trust_proxy)
app.add_middleware(SecurityHeaders)  # outermost: also on refusals


def not_found():
    return JSONResponse({"error": {"code": "not_found", "title": "Not found", "message": "That job doesn’t exist.", "retryable": False}}, 404)


class ProbeIn(BaseModel):
    url: str


Extra = Literal["subs", "description", "thumb", "meta"]


class JobIn(BaseModel):
    url: str
    kind: Literal["video", "audio"] = "video"
    quality: str = "1080p"
    extras: list[Extra] = []


@api.post("/probe")
async def probe(body: ProbeIn, request: Request):
    throttle(request)
    return await svc.probe(body.url)


class BulkIn(BaseModel):
    urls: list[str]
    kind: Literal["video", "audio"] = "video"
    quality: str = "720p"
    extras: list[Extra] = []


@api.post("/expand")
async def expand(body: ProbeIn, request: Request):
    throttle(request)
    return await svc.expand(body.url)


@api.post("/jobs/bulk")
async def create_bulk(body: BulkIn, request: Request):
    throttle(request)
    if not 1 <= len(body.urls) <= S.max_bulk:
        raise AppError("invalid_url", message=f"Send between 1 and {S.max_bulk} links at a time.")
    res = svc.submit_many(body.urls, body.kind, body.quality, body.extras)
    return {"results": res, "created": sum(1 for r in res if r.get("created")),
            "failed": sum(1 for r in res if "error" in r)}


class ChannelIn(BaseModel):
    url: str


class RefreshIn(BaseModel):
    more: bool = False


class PickIn(BaseModel):
    video_ids: Optional[list[str]] = None  # None = every video in the channel
    kind: Literal["video", "audio"] = "video"
    quality: str = "720p"
    save: bool = False
    extras: list[Extra] = []


class FollowIn(BaseModel):
    follow: bool
    auto_download: bool = False
    kind: Literal["video", "audio"] = "video"
    quality: str = "720p"
    save: bool = False
    extras: list[Extra] = []


class ZipIn(BaseModel):
    video_ids: Optional[list[str]] = None  # None = every downloaded video in the channel


class RemoveIn(BaseModel):
    video_ids: list[str]


def channel_gone():
    return JSONResponse({"error": {"code": "not_found", "title": "Not found", "message": "That channel doesn’t exist.", "retryable": False}}, 404)


def _image(path: Path, ident: str):
    if not re.fullmatch(r"[0-9a-f]{32}", ident) or not path.is_file():
        return not_found()
    with path.open("rb") as f:
        mime = image_mime(f.read(12))
    if not mime:
        return not_found()
    return FileResponse(path, media_type=mime, headers={"Cache-Control": "private, max-age=86400"})


@api.get("/channels")
async def channels_list():
    return channels.list_view()


@api.post("/channels")
async def channels_add(body: ChannelIn, request: Request):
    throttle(request)
    return await channels.add(body.url)


@api.get("/channels/{cid}")
async def channels_get(cid: str):
    d = channels.detail(cid)
    return d if d else channel_gone()


@api.post("/channels/{cid}/refresh")
async def channels_refresh(cid: str, request: Request, body: Optional[RefreshIn] = None):
    throttle(request)
    d = await channels.refresh(cid, bool(body and body.more))
    return d if d else channel_gone()


@api.post("/channels/{cid}/download")
async def channels_download(cid: str, body: PickIn, request: Request):
    throttle(request)
    r = await channels.download(cid, body.video_ids, body.kind, body.quality, body.save, body.extras)
    return r if r else channel_gone()


@api.post("/channels/{cid}/follow")
async def channels_follow(cid: str, body: FollowIn, request: Request):
    throttle(request)
    d = channels.set_follow(cid, body.follow, body.auto_download, body.kind, body.quality, body.save, body.extras)
    return d if d else channel_gone()


def _zip_response(name: str, files: list):
    plain = re.sub(r"[^A-Za-z0-9._ -]", "_", name)
    return StreamingResponse(zip_stream(files), media_type="application/zip",
                             headers={"Content-Disposition": f"attachment; filename=\"{plain}\"; filename*=UTF-8''{quote(name)}"})


@api.post("/channels/{cid}/zip")
async def channels_zip(cid: str, request: Request, body: Optional[ZipIn] = None):
    throttle(request)
    r = channels.make_zip(cid, body.video_ids if body else None)
    return r if r else channel_gone()


@api.get("/zips/{token}")
async def zip_download(token: str):
    z = channels.zip_for(token)
    return _zip_response(*z) if z else not_found()


@api.post("/channels/{cid}/remove")
async def channels_remove(cid: str, body: RemoveIn):
    n = channels.remove_downloads(cid, body.video_ids)
    return {"removed": n} if n is not None else channel_gone()


@api.delete("/channels/{cid}")
async def channels_delete(cid: str):
    return Response(status_code=204) if channels.delete(cid) else channel_gone()


@api.get("/channels/{cid}/avatar")
async def channel_avatar(cid: str):
    return _image(S.thumbs_dir / f"ca_{cid}.img", cid)


@api.get("/channel-videos/{vid}/thumb")
async def channel_video_thumb(vid: str):
    return _image(S.thumbs_dir / f"cv_{vid}.img", vid)


@api.get("/jobs/{jid}/thumb")
async def job_thumb(jid: str):
    p = S.thumbs_dir / f"{jid}.img"
    if not re.fullmatch(r"[0-9a-f]{32}", jid) or not p.is_file():
        return not_found()
    with p.open("rb") as f:
        mime = image_mime(f.read(12))
    if not mime:
        return not_found()
    return FileResponse(p, media_type=mime, headers={"Cache-Control": "private, max-age=86400"})


@api.post("/jobs")
async def create_job(body: JobIn, request: Request):
    throttle(request)
    job, created = svc.submit(body.url, body.kind, body.quality, body.extras)
    return JSONResponse(svc.public(job), status_code=201 if created else 200)


@api.get("/jobs")
async def list_jobs():
    return [svc.public(j) for j in repo.list()]


@api.get("/jobs/{jid}")
async def get_job(jid: str):
    j = repo.get(jid)
    return svc.public(j) if j else not_found()


@api.post("/jobs/{jid}/retry")
async def retry_job(jid: str, request: Request):
    throttle(request)  # a retry queues a whole download again
    r = svc.retry(jid)
    if r is None:
        return not_found()
    if r is False:
        return JSONResponse({"error": {"code": "conflict", "title": "Can’t retry", "message": "Only failed, cancelled or expired jobs can be retried.", "retryable": False}}, 409)
    return svc.public(repo.get(jid))


@api.post("/jobs/{jid}/cancel")
async def cancel_job(jid: str):
    r = svc.cancel_job(jid)
    return not_found() if r is None else {"cancelled": r}


@api.delete("/jobs/{jid}")
async def delete_job(jid: str):
    return Response(status_code=204) if svc.remove(jid) else not_found()


@api.get("/jobs/{jid}/file")
async def job_file(jid: str):
    j = repo.get(jid)
    if not j:
        return not_found()
    if j["state"] != "done" or not j["file_key"]:
        return JSONResponse({"error": {"code": "not_ready", "title": "File not ready", "message": "This job has no file to download.", "retryable": False}}, 409)
    path = storage.path(j["file_key"])
    if not path.is_file():
        repo.transition(jid, ("done",), "expired", file_key=None)
        svc.emit(jid)
        return JSONResponse({"error": {"code": "gone", "title": "File expired", "message": "The file was deleted. Retry to fetch it again.", "retryable": False}}, 410)
    return FileResponse(path, filename=j["filename"])


@api.get("/jobs/{jid}/zip")
async def job_zip(jid: str):
    j = repo.get(jid)
    if not j:
        return not_found()
    path = storage.path(j["file_key"]) if j["state"] == "done" and j["file_key"] else None
    if not path or not path.is_file():
        return JSONResponse({"error": {"code": "not_ready", "title": "File not ready", "message": "This job has no file to download.", "retryable": False}}, 409)
    files = [(path.name, path)] + [(f.name, f) for f in sorted(path.parent.iterdir()) if f.is_file() and f != path]
    return _zip_response(path.stem + ".zip", files)


async def _stream(request: Request, job_id: str | None):
    q = bus.subscribe()
    try:
        yield "retry: 3000\n\n"
        while not await request.is_disconnected():
            try:
                seq, ev, data = await asyncio.wait_for(q.get(), 15)
            except asyncio.TimeoutError:
                yield ": ping\n\n"
                continue
            if job_id and data.get("id") != job_id:
                continue
            yield f"id: {seq}\nevent: {ev}\ndata: {json.dumps(data)}\n\n"
    finally:
        bus.unsubscribe(q)


SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}


@api.get("/events")
async def events(request: Request):
    return StreamingResponse(_stream(request, None), media_type="text/event-stream", headers=SSE_HEADERS)


@api.get("/jobs/{jid}/events")
async def job_events(jid: str, request: Request):
    return StreamingResponse(_stream(request, jid), media_type="text/event-stream", headers=SSE_HEADERS)


def stat_view(row):
    row = row or {}
    return {"done": row.get("done") or 0, "failed": row.get("failed") or 0, "bytes": row.get("bytes") or 0,
            "peak_bps": row.get("peak_bps") or 0, "peak_at": row.get("peak_at")}


@api.get("/platforms/health")
async def platforms():
    st = repo.stats_all()
    return [{"site": k, "name": name, **health.snapshot(k, cookie_days_left(S.cookies_dir / f"{k}.txt")), "stats": stat_view(st.get(k))}
            for k, (name, _) in SITES.items() if k != "other" or S.allow_any_site or k in st]


@api.post("/stats/reset")
async def stats_reset():
    repo.stats_reset()  # counters and peak only; the health history that drives the circuit breaker stays
    svc._peak.clear()
    return {"ok": True}


_usage = [0.0, (0, 0)]


@api.get("/system")
async def system():
    if time.monotonic() - _usage[0] > 30:  # walking the files dir is not free; cache it
        _usage[1] = await asyncio.to_thread(storage.usage)
        _usage[0] = time.monotonic()
    used, total = _usage[1]
    return {"workers": {"busy": svc.busy, "total": S.workers}, "engine": {"name": engine.name, "version": engine.version},
            "retention_days": S.retention_days, "allow_any_site": S.allow_any_site, "auto_refresh_min": S.auto_refresh_min, "storage": {"used_bytes": used, "total_bytes": total},
            "totals": stat_view(repo.stats_all().get("all"))}


@app.get("/healthz")
async def healthz():
    return {"ok": True}


@app.get("/readyz")
async def readyz():
    return {"ok": repo.ping()}


app.include_router(api)
STATIC = Path(__file__).parent / "static"
app.mount("/", StaticFiles(directory=STATIC, html=True), name="ui")
