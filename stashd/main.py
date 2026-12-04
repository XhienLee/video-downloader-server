import asyncio
import json
import logging
import re
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .config import settings as S
from .db import Repo
from .engine import make_engine
from .errors import AppError
from .infra import EventBus, Health, LocalStorage, cookie_days_left, image_mime
from .jobs import JobService
from .security import SITES, RateLimiter

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
STATUS = {"invalid_url": 400, "unsupported_url": 400, "rate_limited": 429,
          "platform_degraded": 503, "disk_full": 503, "queue_full": 503}

repo = Repo(S.db_path)
bus, health = EventBus(), Health()
storage = LocalStorage(S.files_dir)
engine = make_engine(S)
svc = JobService(S, repo, engine, storage, bus, health)
limiter = RateLimiter(S.rate_per_min)


@asynccontextmanager
async def lifespan(_: FastAPI):
    await svc.start()
    yield
    await svc.stop()


app = FastAPI(title="Stashd", version="0.1.0", lifespan=lifespan)


api = APIRouter(prefix="/api/v1")


@app.exception_handler(AppError)
async def app_error(_: Request, e: AppError):
    body = {"error": {"code": e.code, "title": e.title, "message": e.message, "retryable": e.retryable}}
    return JSONResponse(body, status_code=STATUS.get(e.code, 422))


def throttle(request: Request):
    ip = request.client.host if request.client else "unknown"
    if S.trust_proxy and request.headers.get("x-forwarded-for"):
        ip = request.headers["x-forwarded-for"].split(",")[-1].strip()  # last hop = the one our proxy appended
    if not limiter.allow(ip):
        raise AppError("rate_limited", message="Too many requests from this address. Wait a minute and try again.")


def not_found():
    return JSONResponse({"error": {"code": "not_found", "title": "Not found", "message": "That job doesn’t exist.", "retryable": False}}, 404)


class ProbeIn(BaseModel):
    url: str


class JobIn(BaseModel):
    url: str
    kind: Literal["video", "audio"] = "video"
    quality: str = "1080p"


@api.post("/probe")
async def probe(body: ProbeIn, request: Request):
    throttle(request)
    return await svc.probe(body.url)


class BulkIn(BaseModel):
    urls: list[str]
    kind: Literal["video", "audio"] = "video"
    quality: str = "720p"


@api.post("/expand")
async def expand(body: ProbeIn, request: Request):
    throttle(request)
    return await svc.expand(body.url)


@api.post("/jobs/bulk")
async def create_bulk(body: BulkIn, request: Request):
    throttle(request)
    if not 1 <= len(body.urls) <= S.max_bulk:
        raise AppError("invalid_url", message=f"Send between 1 and {S.max_bulk} links at a time.")
    res = svc.submit_many(body.urls, body.kind, body.quality)
    return {"results": res, "created": sum(1 for r in res if r.get("created")),
            "failed": sum(1 for r in res if "error" in r)}


@api.get("/jobs/{jid}/thumb")
async def job_thumb(jid: str):
    p = S.thumbs_dir / f"{jid}.img"
    if not re.fullmatch(r"[0-9a-f]{32}", jid) or not p.is_file():
        return not_found()
    mime = image_mime(p.read_bytes()[:12])
    if not mime:
        return not_found()
    return FileResponse(p, media_type=mime, headers={"Cache-Control": "private, max-age=86400"})


@api.post("/jobs")
async def create_job(body: JobIn, request: Request):
    throttle(request)
    job, created = svc.submit(body.url, body.kind, body.quality)
    return JSONResponse(svc.public(job), status_code=201 if created else 200)


@api.get("/jobs")
async def list_jobs():
    return [svc.public(j) for j in repo.list()]


@api.get("/jobs/{jid}")
async def get_job(jid: str):
    j = repo.get(jid)
    return svc.public(j) if j else not_found()


@api.post("/jobs/{jid}/retry")
async def retry_job(jid: str):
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
    return FileResponse(path, filename=j["filename"])  # attachment + Range support; an S3 backend would 302 to a presigned URL


async def _stream(request: Request, job_id: str | None):
    q = bus.subscribe()
    try:
        yield "retry: 3000\n\n"
        while not await request.is_disconnected():
            try:
                seq, ev, data = await asyncio.wait_for(q.get(), 15)
            except asyncio.TimeoutError:
                yield ": ping\n\n"  # heartbeat keeps proxies from closing the stream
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


@api.get("/platforms/health")
async def platforms():
    return [{"site": k, "name": name, **health.snapshot(k, cookie_days_left(S.cookies_dir / f"{k}.txt"))}
            for k, (name, _) in SITES.items()]


_usage = [0.0, (0, 0)]


@api.get("/system")
async def system():
    if time.monotonic() - _usage[0] > 30:  # walking the files dir is not free; cache it
        _usage[1] = await asyncio.to_thread(storage.usage)
        _usage[0] = time.monotonic()
    used, total = _usage[1]
    return {"workers": {"busy": svc.busy, "total": S.workers}, "engine": {"name": engine.name, "version": engine.version},
            "retention_days": S.retention_days, "storage": {"used_bytes": used, "total_bytes": total}}


@app.get("/healthz")
async def healthz():
    return {"ok": True}


@app.get("/readyz")
async def readyz():
    return {"ok": repo.ping()}


app.include_router(api)
STATIC = Path(__file__).parent / "static"
app.mount("/", StaticFiles(directory=STATIC, html=True), name="ui")
