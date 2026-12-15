"""Runs with the stdlib only (demo engine): pytest -q  or  python tests/test_pipeline.py"""
import asyncio, sys, tempfile, time
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from stashd.config import Settings
from stashd.db import Repo
from stashd.engine import DemoEngine
from stashd.errors import AppError, classify
from stashd.infra import EventBus, Health, LocalStorage
from stashd.jobs import JobService
from stashd.security import validate_url


def test_validate_url():
    assert validate_url("https://www.youtube.com/watch?v=abc&utm_source=x&si=1") == ("https://youtube.com/watch?v=abc", "youtube")
    assert validate_url("https://vm.tiktok.com/ZM123/")[1] == "tiktok"
    assert validate_url("https://fb.watch/abc/")[1] == "facebook"
    for bad in ["https://youtube.com.evil.test/x", "https://evilyoutube.com/x", "http://127.0.0.1/x",
                "https://user:pw@youtube.com/x", "ftp://youtube.com/x", "https://youtube.com:8080/x", "nonsense", ""]:
        try:
            validate_url(bad)
        except AppError:
            continue
        raise AssertionError(f"accepted {bad}")


def test_classify():
    assert classify(Exception("Sign in to confirm you’re not a bot")).code == "bot_check"
    assert classify(Exception("ERROR: Private video. Sign in if you've been granted access")).code == "private_or_removed"
    assert classify(Exception("Sign in to view this post. Use --cookies-from-browser or --cookies for the authentication")).code == "login_required"
    assert classify(Exception("video does not pass filter (duration<=3600), skipping")).code == "too_long"
    assert classify(Exception("Unable to download webpage: the cookies banner took too long")).code != "login_required"
    assert classify(Exception("Failed to parse JSON")).code == "extractor_broken"
    assert classify(Exception("Unexpected duration value in the response header")).code != "too_long"
    assert classify(Exception("HTTP Error 429: Too Many Requests")).code == "rate_limited"
    assert classify(Exception("boom")).code == "unknown"


async def _pipeline():
    d = Path(tempfile.mkdtemp())
    s = replace(Settings(), data_dir=d, workers=2, min_interval_s=0.0, retention_days=7)
    repo, bus = Repo(s.db_path), EventBus()
    svc = JobService(s, repo, DemoEngine(s), LocalStorage(s.files_dir), bus, Health())
    await svc.start()
    q = bus.subscribe()

    job, created = svc.submit("https://www.tiktok.com/@maker/video/7000000000", "video", "720p")
    again, created2 = svc.submit("https://tiktok.com/@maker/video/7000000000?utm_x=1", "video", "720p")
    assert created and not created2 and again["id"] == job["id"], "idempotent submit"

    bad, _ = svc.submit("https://www.instagram.com/reel/private-sample/", "video", "720p")
    for _ in range(100):
        await asyncio.sleep(0.2)
        a, b = repo.get(job["id"]), repo.get(bad["id"])
        if a["state"] == "done" and b["state"] == "failed":
            break
    assert a["state"] == "done" and a["size_bytes"] > 0 and (s.files_dir / a["file_key"]).is_file()
    assert b["error_code"] == "login_required" and b["stage"] == "extracting"

    seen = set()
    while not q.empty():
        _, ev, data = q.get_nowait()
        if ev == "job" and data["id"] == job["id"]:
            seen.add(data["state"])
    assert {"queued", "extracting", "downloading", "processing", "done"} <= seen, seen

    repo.update(job["id"], expires_at=time.time() - 1)
    assert svc.expire_old() == 1 and repo.get(job["id"])["state"] == "expired"
    assert not (s.files_dir / a["file_key"]).exists()
    assert svc.retry(job["id"]) and repo.get(job["id"])["state"] == "queued"

    svc.remove(job["id"]); assert repo.get(job["id"]) is None
    await svc.stop()


def test_pipeline():
    asyncio.run(_pipeline())


if __name__ == "__main__":
    test_validate_url(); test_classify(); test_pipeline(); print("ok")


async def _paused_and_busy():
    d = Path(tempfile.mkdtemp())
    s = replace(Settings(), data_dir=d, workers=2, min_interval_s=0.0, per_site_concurrency=1, retention_days=7)
    repo, bus = Repo(s.db_path), EventBus()
    health = Health()
    svc = JobService(s, repo, DemoEngine(s), LocalStorage(s.files_dir), bus, health)
    await svc.start()
    try:
        # a site at its limit must not hold a worker: another site's job still runs
        await svc.sems["youtube"].acquire()
        a, _ = svc.submit("https://www.youtube.com/watch?v=aaaaaaaaaaa", "video", "720p")
        b, _ = svc.submit("https://www.tiktok.com/@maker/video/1234567890", "video", "720p")
        for _ in range(100):
            await asyncio.sleep(0.1)
            if repo.get(b["id"])["state"] == "done":
                break
        assert repo.get(b["id"])["state"] == "done", "a busy platform blocked the other one"
        assert repo.get(a["id"])["state"] == "queued"
        svc.sems["youtube"].release()
        for _ in range(100):
            await asyncio.sleep(0.1)
            if repo.get(a["id"])["state"] == "done":
                break
        assert repo.get(a["id"])["state"] == "done"
        # a paused platform makes jobs wait; they are not failed for good
        for _ in range(10):
            health.record("instagram", "rate_limited")
        assert health.is_open("instagram") and health.remaining("instagram") > 0
        c, _ = svc.submit("https://www.instagram.com/reel/abcdefghijk/", "video", "720p")
        await asyncio.sleep(0.5)
        assert repo.get(c["id"])["state"] == "queued", "a paused platform failed the job instead of waiting"
    finally:
        await svc.stop()


def test_busy_and_paused_sites_do_not_stall_or_fail():
    asyncio.run(_paused_and_busy())


def test_export_claimed_once():
    d = Path(tempfile.mkdtemp())
    repo = Repo(d / "db.sqlite")
    now = 1.0
    repo.insert(id="a" * 32, url="u", canonical_url="u", site="youtube", kind="video", quality="720p", request_hash="h",
                state="done", stage="done", created_at=now, updated_at=now)
    assert repo.claim_export("a" * 32) is True
    assert repo.claim_export("a" * 32) is False


async def _retry_wait_survives_restart():
    d = Path(tempfile.mkdtemp())
    s = replace(Settings(), data_dir=d, workers=1, min_interval_s=0.0, retention_days=7)
    repo = Repo(s.db_path)
    import time as _t
    now = _t.time()
    repo.insert(id="b" * 32, url="u", canonical_url="https://www.youtube.com/watch?v=aaaaaaaaaaa", site="youtube", kind="video",
                quality="720p", request_hash="h", state="queued", stage="queued", created_at=now, updated_at=now, retry_at=now + 3600)
    svc = JobService(s, repo, DemoEngine(s), LocalStorage(s.files_dir), EventBus(), Health())
    await svc.start()
    try:
        await asyncio.sleep(0.5)
        assert repo.get("b" * 32)["state"] == "queued", "a retry waiting out its backoff ran at once after a restart"
    finally:
        await svc.stop()


def test_retry_backoff_survives_a_restart():
    asyncio.run(_retry_wait_survives_restart())
