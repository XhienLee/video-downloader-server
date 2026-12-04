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
    assert classify(Exception("ERROR: Private video. Sign in if you've been granted access")).code == "login_required"  # ambiguous text -> login hint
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

    repo.update(job["id"], expires_at=time.time() - 1)  # retention
    assert svc.expire_old() == 1 and repo.get(job["id"])["state"] == "expired"
    assert not (s.files_dir / a["file_key"]).exists()
    assert svc.retry(job["id"]) and repo.get(job["id"])["state"] == "queued"

    svc.remove(job["id"]); assert repo.get(job["id"]) is None
    await svc.stop()


def test_pipeline():
    asyncio.run(_pipeline())


if __name__ == "__main__":
    test_validate_url(); test_classify(); test_pipeline(); print("ok")
