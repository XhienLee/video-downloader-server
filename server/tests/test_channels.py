"""Channels, saved statistics and health history. Stdlib + pytest only (demo engine): pytest -q"""
import asyncio, sys, tempfile, time
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from stashd.channels import ChannelService
from stashd.config import Settings
from stashd.db import Repo
from stashd.engine import DemoEngine
from stashd.errors import AppError
from stashd.infra import EventBus, Health, LocalStorage
from stashd.jobs import JobService


def make(d, **kw):
    s = replace(Settings(), data_dir=d, workers=2, min_interval_s=0.0, max_expand=5, export_dir="", **kw)
    repo, bus = Repo(s.db_path), EventBus()
    health = Health(repo=repo)
    jobs = JobService(s, repo, DemoEngine(s), LocalStorage(s.files_dir), bus, health)
    return s, repo, jobs, ChannelService(s, repo, DemoEngine(s), jobs, bus)


async def wait(repo, jid, states, secs=30):
    for _ in range(secs * 10):
        j = repo.get(jid)
        if j["state"] in states:
            return j
        await asyncio.sleep(0.1)
    raise AssertionError(repo.get(jid))


async def _channels():
    d = Path(tempfile.mkdtemp())
    s, repo, jobs, ch = make(d)
    await jobs.start()

    r = await ch.add("https://www.youtube.com/@somechannel")
    assert r["name"] == "Canopy Films" and len(r["videos"]) == 5 and r["can_more"] and r["can_refresh"]
    assert all(v["state"] == "new" for v in r["videos"]) and r["videos"][0]["title"] == "Demo video 1"
    again = await ch.add("https://www.youtube.com/@somechannel")
    assert again["id"] == r["id"] and len(again["videos"]) == 5, "adding twice does not duplicate"

    more = await ch.refresh(r["id"], more=True)
    assert len(more["videos"]) == 10 and [v["title"] for v in more["videos"]][:2] == ["Demo video 1", "Demo video 2"]
    assert not more["can_more"] or len(more["videos"]) >= 10
    assert len(ch.list_view()) == 1 and ch.list_view()[0]["video_count"] == 10

    ids = [v["id"] for v in more["videos"][:2]]
    res = await ch.download(r["id"], ids, "video", "480p", save=True)
    assert res["queued"] == 2 and res["failed"] == 0
    res2 = await ch.download(r["id"], ids[:1], "video", "480p", save=False)
    assert res2["queued"] == 0 and res2["existing"] == 1, "same video + options reuses the job"
    for v in ch.detail(r["id"])["videos"][:2]:
        await wait(repo, v["job_id"], {"done"})
    det = ch.detail(r["id"])
    assert [v["state"] for v in det["videos"][:3]] == ["done", "done", "new"] and det["videos"][0]["kept"]
    saved = list(s.saved_dir.rglob("*.mp4"))
    assert len(saved) == 2 and saved[0].parent.name == "Canopy Films", saved

    job, _ = jobs.submit("https://youtube.com/watch?v=lonely", "audio", "mp3")
    await wait(repo, job["id"], {"done"})
    assert len(ch.list_view()) == 1 and len(ch.detail(r["id"])["videos"]) == 11

    st = repo.stats_all()
    assert st["all"]["done"] == 3 and st["youtube"]["done"] == 3 and st["all"]["bytes"] > 0 and st["all"]["peak_bps"] > 0

    n = ch.remove_downloads(r["id"], ids)
    by_id = {v["id"]: v["state"] for v in ch.detail(r["id"])["videos"]}
    assert n == 2 and [by_id[i] for i in ids] == ["new", "new"] and "done" in by_id.values(), "the other download is untouched"
    assert repo.stats_all()["all"]["done"] == 3, "removing never lowers the totals"

    assert ch.delete(r["id"]) and ch.detail(r["id"]) is None and repo.get(job["id"]) is not None
    try:
        await ch.add("https://evil.test/@x")
        raise AssertionError("accepted")
    except AppError as e:
        assert e.code == "unsupported_url"
    await jobs.stop()


def test_channels():
    asyncio.run(_channels())


async def _restart():
    d = Path(tempfile.mkdtemp())
    s, repo, jobs, ch = make(d)
    await jobs.start()
    job, _ = jobs.submit("https://www.tiktok.com/@maker/video/7000000001", "video", "720p")
    await wait(repo, job["id"], {"done"})
    for _ in range(5):
        jobs.health.record("instagram", "rate_limited")
    peak = repo.stats_all()["tiktok"]["peak_bps"]
    await jobs.stop()

    s2, repo2, jobs2, _ = make(d)  # a new process on the same data folder
    await jobs2.start()
    st = repo2.stats_all()
    assert st["all"]["done"] == 1 and st["tiktok"]["peak_bps"] == peak and peak > 0
    snap = jobs2.health.snapshot("tiktok", None)
    assert snap["detail"] == "1 of last 1 succeeded", snap
    assert jobs2.health.is_open("instagram"), "a paused platform stays paused after a restart"
    assert [c["name"] for c in repo2.channels_list()] == ["Canopy Films"] or repo2.channels_list()[0]["site"] == "tiktok"
    repo2.stat_peak("all", 1.0)
    assert repo2.stats_all()["all"]["peak_bps"] >= peak, "peak never goes down"
    repo2.stats_reset()
    assert repo2.stats_all() == {}
    await jobs2.stop()


def test_stats_and_health_survive_restart():
    asyncio.run(_restart())


def test_old_database_gets_new_columns(tmp_path):
    import sqlite3
    old = tmp_path / "old.db"
    c0 = sqlite3.connect(old)
    c0.execute("create table jobs(id text primary key, url text not null, canonical_url text not null, site text not null, "
               "kind text not null, quality text not null, request_hash text not null, state text not null, "
               "stage text not null default 'queued', attempt integer not null default 0, title text, uploader text, duration integer, "
               "percent real default 0, bytes_done integer, bytes_total integer, speed_bps real, eta_s integer, error_code text, "
               "error_detail text, filename text, file_key text, size_bytes integer, created_at real not null, updated_at real not null, "
               "finished_at real, expires_at real)")
    c0.execute("insert into jobs(id,url,canonical_url,site,kind,quality,request_hash,state,uploader,title,created_at,updated_at) "
               "values('a','u','https://youtube.com/watch?v=a','youtube','video','720p','h','done','Old Channel','Old video',1,1)")
    c0.commit(); c0.close()
    r = Repo(old)
    row = r.get("a")
    assert row["has_thumb"] == 0 and row["keep"] == 0
    assert r.stats_all() == {} and r.channels_list() == []


if __name__ == "__main__":
    test_channels(); test_stats_and_health_survive_restart(); print("ok")
