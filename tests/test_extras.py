"""Extras (subtitles, description, thumbnail, info file), zip download, following channels and any-site mode.
Stdlib + pytest only (demo engine): pytest -q"""
import asyncio, io, sqlite3, sys, tempfile, threading, time, zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from stashd import jobs as jobs_mod, security
from stashd.errors import AppError
from stashd.infra import zip_stream
from stashd.db import Repo
from stashd.security import validate_url
from test_channels import make, wait

ALL_EXTRAS = ("subs", "description", "thumb", "meta")
SIDE = (".en.srt", ".description", ".jpg", ".info.json")


async def _extras_and_zip():
    d = Path(tempfile.mkdtemp())
    s, repo, jobs, ch = make(d)
    await jobs.start()

    job, created = jobs.submit("https://www.youtube.com/watch?v=demo1", "video", "480p", ALL_EXTRAS)
    assert created and jobs.public(job)["extras"] == list(ALL_EXTRAS)
    again, created2 = jobs.submit("https://www.youtube.com/watch?v=demo1", "video", "480p", ALL_EXTRAS)
    assert not created2 and again["id"] == job["id"], "same options reuse the job"
    plain, created3 = jobs.submit("https://www.youtube.com/watch?v=demo1", "video", "480p")
    assert created3 and plain["id"] != job["id"], "asking for extras is a different request"

    j = await wait(repo, job["id"], {"done"})
    folder = jobs.storage.path(j["file_key"]).parent
    stem = Path(j["filename"]).stem
    assert j["filename"].endswith(".mp4") and sorted(p.name for p in folder.iterdir()) == sorted([j["filename"]] + [stem + x for x in SIDE])
    assert j["size_bytes"] == jobs.storage.path(j["file_key"]).stat().st_size, "the size is the video's alone"

    assert jobs.keep_job(job["id"])
    saved = sorted(p.name for p in s.saved_dir.rglob("*") if p.is_file())
    assert saved == sorted([j["filename"]] + [stem + x for x in SIDE]), saved

    assert jobs.remove(job["id"]) and not folder.exists(), "removing a download removes its extras too"

    r = await ch.add("https://www.youtube.com/@somechannel")
    ids = [v["id"] for v in r["videos"][:2]]
    res = await ch.download(r["id"], ids, "video", "480p", False, ("subs", "description"))
    assert res["queued"] == 2
    for v in ch.detail(r["id"])["videos"][:2]:
        await wait(repo, v["job_id"], {"done"})

    z = ch.make_zip(r["id"], None)
    name, files = ch.zip_for(z["url"].rsplit("/", 1)[1])
    assert name == "Canopy Films.zip" and z["videos"] == 2 and z["files"] == 6
    data = b"".join(zip_stream(files))
    zf = zipfile.ZipFile(io.BytesIO(data))
    assert zf.testzip() is None
    names = zf.namelist()
    assert len(names) == len(set(n.casefold() for n in names)) == 6, names
    assert sum(n.endswith(".mp4") for n in names) == 2 and sum(n.endswith(".en.srt") for n in names) == 2
    assert zf.read([n for n in names if n.endswith(".description")][0]).decode().strip() == "Demo description"
    assert ch.zip_for("not-a-token") is None

    picked = ch.make_zip(r["id"], ids[:1])
    assert picked["videos"] == 1 and picked["files"] == 3
    try:
        ch.make_zip(r["id"], [r["videos"][4]["id"]])
        raise AssertionError("zipped a video that was never downloaded")
    except AppError as e:
        assert e.code == "nothing_to_zip"
    await jobs.stop()


def test_extras_and_zip():
    asyncio.run(_extras_and_zip())


def test_zip_survives_a_file_that_vanished():
    d = Path(tempfile.mkdtemp())
    (d / "a.bin").write_bytes(b"a" * 3_000_000)
    (d / "b.bin").write_bytes(b"b" * 10)
    out = b"".join(zip_stream([("gone.bin", d / "missing.bin"), ("a.bin", d / "a.bin"), ("b.bin", d / "b.bin")]))
    zf = zipfile.ZipFile(io.BytesIO(out))
    assert zf.testzip() is None and zf.namelist() == ["a.bin", "b.bin"] and len(zf.read("a.bin")) == 3_000_000


async def _follow():
    d = Path(tempfile.mkdtemp())
    s, repo, jobs, ch = make(d, auto_download_max=2)
    await jobs.start()
    r = await ch.add("https://www.youtube.com/@somechannel")
    cid = r["id"]
    assert r["follow"]["on"] is False and not ch.list_view()[0]["following"]

    await ch.auto_check(cid)
    assert repo.channel_get(cid)["last_checked"] is None, "a channel that is not followed is left alone"

    d1 = ch.set_follow(cid, True, True, "video", "480p", False, ("description",))
    assert d1["follow"]["on"] and d1["follow"]["auto_download"] and d1["follow"]["extras"] == ["description"]
    assert ch.list_view()[0]["following"]
    assert repo.videos_pending_auto(cid, 99) == [], "videos that were already listed are never auto-downloaded"
    assert repo.channels_due(time.time() + 1)[0]["id"] == cid and repo.channels_due(time.time() - 3600) == []

    orig = ch.engine.list_channel
    fresh = [{"url": f"https://www.youtube.com/watch?v=demo9{i}", "title": f"Fresh upload {i}", "duration": 60} for i in range(4)]

    def listing(url, site, limit):
        m = orig(url, site, limit)
        m["items"] = fresh + m["items"]
        return m
    ch.engine.list_channel = listing

    await ch.auto_check(cid)
    det = ch.detail(cid)
    assert len(det["videos"]) == 9 and det["follow"]["last_checked"] and det["follow"]["last_error"] is None
    queued = [v for v in det["videos"] if v["job_id"]]
    assert len(queued) == 2, "no more than STASHD_AUTO_DOWNLOAD_MAX per check"
    assert all(jobs.repo.get(v["job_id"])["extras"] == "description" and jobs.repo.get(v["job_id"])["quality"] == "480p" for v in queued)
    for v in queued:
        await wait(repo, v["job_id"], {"done"})

    await ch.auto_check(cid)
    assert len([v for v in ch.detail(cid)["videos"] if v["job_id"]]) == 4, "the next check takes the rest, never a video twice"
    await ch.auto_check(cid)
    assert len([v for v in ch.detail(cid)["videos"] if v["job_id"]]) == 4

    more = await ch.refresh(cid, more=True)
    assert len(more["videos"]) >= 9 and repo.videos_pending_auto(cid, 99) == [], "older videos from Load more are not auto-downloaded"

    ch.engine.list_channel = orig
    off = ch.set_follow(cid, False)
    assert not off["follow"]["on"] and not off["follow"]["auto_download"]
    try:
        ch.set_follow(cid, True, False, "video", "999p")
        raise AssertionError("accepted a bad quality")
    except AppError as e:
        assert e.code == "invalid_url"
    assert ch.set_follow("0" * 32, True) is None
    await jobs.stop()


def test_follow_and_auto_download():
    asyncio.run(_follow())


async def _pressure_and_restart():
    d = Path(tempfile.mkdtemp())
    url = "https://www.youtube.com/@somechannel"
    fresh = [{"url": f"https://www.youtube.com/watch?v=demo8{i}", "title": f"Fresh {i}", "duration": 60} for i in range(2)]

    def patch(service):
        orig = service.engine.list_channel
        service.engine.list_channel = lambda u, s, n: {**orig(u, s, n), "items": fresh + orig(u, s, n)["items"]}

    s, repo, jobs, ch = make(d, max_active_jobs=0)
    await jobs.start()
    cid = (await ch.add(url))["id"]
    ch.set_follow(cid, True, True, "video", "480p", False, ("meta",))
    patch(ch)
    await ch.auto_check(cid)
    assert [v for v in ch.detail(cid)["videos"] if v["job_id"]] == [], "a full queue queues nothing"
    assert len(repo.videos_pending_auto(cid, 99)) == 2, "and the videos wait for the next check instead of being lost"
    await jobs.stop()

    s2, repo2, jobs2, ch2 = make(d)
    await jobs2.start()
    f = ch2.detail(cid)["follow"]
    assert f["on"] and f["auto_download"] and f["quality"] == "480p" and f["extras"] == ["meta"], "follow settings survive a restart"
    patch(ch2)
    await ch2.auto_check(cid)
    queued = [v for v in ch2.detail(cid)["videos"] if v["job_id"]]
    assert len(queued) == 2
    for v in queued:
        j = await wait(repo2, v["job_id"], {"done"})
        assert j["extras"] == "meta" and j["quality"] == "480p"
    await ch2.auto_check(cid)
    assert len([v for v in ch2.detail(cid)["videos"] if v["job_id"]]) == 2, "never queued twice"
    await jobs2.stop()


def test_auto_download_waits_out_a_full_queue_and_survives_restart():
    asyncio.run(_pressure_and_restart())


async def _auto_error():
    d = Path(tempfile.mkdtemp())
    s, repo, jobs, ch = make(d)
    await jobs.start()
    cid = (await ch.add("https://www.youtube.com/@somechannel"))["id"]
    ch.set_follow(cid, True)

    def broken(url, site, limit):
        raise AppError("rate_limited")
    ch.engine.list_channel = broken
    await ch.auto_check(cid)
    c = repo.channel_get(cid)
    assert c["last_error"] == "Rate limited" and c["last_checked"] is not None
    await jobs.stop()


def test_failed_check_is_noted_not_raised():
    asyncio.run(_auto_error())


def test_any_site_mode(monkeypatch=None):
    calls = []

    def fake(host):
        calls.append(host)
        return {"videos.example.org": ["93.184.216.34"], "mixed.example.org": ["93.184.216.34", "10.0.0.5"],
                "v6.example.org": ["2606:2800:220:1:248:1893:25c8:1946"], "lan.example.org": ["192.168.1.20"],
                "loop.example.org": ["127.0.0.1"], "meta.example.org": ["169.254.169.254"], "v6loop.example.org": ["::1"]}.get(host.removeprefix("www.")) or (_ for _ in ()).throw(OSError("no such host"))
    real, security._resolve = security._resolve, fake
    security._resolved.clear()
    try:
        assert validate_url("https://www.Videos.Example.org/watch/abc/?utm_source=x&b=2&a=1#t", True) == \
            ("https://videos.example.org/watch/abc?a=1&b=2", "other")
        assert validate_url("https://v6.example.org/x", True)[1] == "other"
        assert validate_url("https://www.youtube.com/watch?v=abc", True)[1] == "youtube", "named sites keep their own handling"
        n = len(calls)
        validate_url("https://www.videos.example.org/watch/def", True)
        assert len(calls) == n, "lookups are cached"

        for bad in ("https://videos.example.org/watch/abc", ):
            try:
                validate_url(bad, False)
                raise AssertionError("accepted with the option off")
            except AppError as e:
                assert e.code == "unsupported_url"
        for bad in ("https://mixed.example.org/x", "https://lan.example.org/x", "https://loop.example.org/x", "https://meta.example.org/x",
                    "https://v6loop.example.org/x", "https://nowhere.example.org/x", "https://localhost/x", "https://intranet/x",
                    "https://printer.local/x", "https://app.internal/x", "https://127.0.0.1/x", "https://[::1]/x",
                    "https://user:pw@videos.example.org/x", "https://videos.example.org:8080/x", "ftp://videos.example.org/x", "file:///etc/passwd"):
            try:
                validate_url(bad, True)
                raise AssertionError("accepted " + bad)
            except AppError as e:
                assert e.code in ("unsupported_url", "invalid_url"), bad
    finally:
        security._resolve = real
        security._resolved.clear()


async def _other_site():
    d = Path(tempfile.mkdtemp())
    real, security._resolve = security._resolve, lambda host: ["93.184.216.34"]
    security._resolved.clear()
    try:
        s, repo, jobs, ch = make(d, allow_any_site=True)
        await jobs.start()
        job, _ = jobs.submit("https://videos.example.org/watch/demo1", "video", "480p")
        assert job["site"] == "other" and jobs.public(job)["site_name"] == "Other sites"
        j = await wait(repo, job["id"], {"done"})
        r = await ch.add("https://videos.example.org/channel/riverside")
        assert r["name"] == "Riverside Sessions" and r["site"] == "other" and len(r["videos"]) == 5
        assert jobs.keep_job(job["id"]) and list(s.saved_dir.rglob("*.mp4"))[0].parent.parent.name == "Other sites"
        assert repo.stats_all()["other"]["done"] == 1
        await jobs.stop()
    finally:
        security._resolve = real
        security._resolved.clear()


def test_other_sites_work_end_to_end():
    asyncio.run(_other_site())


def test_parallel_saves_with_the_same_title_never_overwrite():
    d = Path(tempfile.mkdtemp())
    s, repo, jobs, ch = make(d)
    real = jobs_mod.shutil.copy2

    def slow_copy(src, dst, **kw):
        time.sleep(0.05)
        return real(src, dst, **kw)
    jobs_mod.shutil.copy2 = slow_copy
    try:
        for i in range(6):
            key = f"job{i}/Same title.mp4"
            p = jobs.storage.path(key)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(b"x" * (i + 1))
        threads = [threading.Thread(target=jobs._export, args=(str(d / "out"), "youtube", "Chan", "Same title.mp4", f"job{i}/Same title.mp4", f"{i:032x}")) for i in range(6)]
        [t.start() for t in threads]
        [t.join() for t in threads]
    finally:
        jobs_mod.shutil.copy2 = real
    out = list((d / "out").rglob("*.mp4"))
    assert len(out) == 6 and sorted(p.stat().st_size for p in out) == [1, 2, 3, 4, 5, 6]


def test_old_channel_tables_get_the_new_columns():
    d = Path(tempfile.mkdtemp()) / "old.db"
    c0 = sqlite3.connect(d)
    c0.executescript("""
create table channels(id text primary key, site text not null, name text not null, name_key text not null, url text,
  avatar_url text, has_avatar integer not null default 0, complete integer not null default 0,
  created_at real not null, updated_at real not null, unique(site, name_key));
create table channel_videos(id text primary key, channel_id text not null, url text not null, title text, duration integer,
  upload_date text, views integer, thumb_url text, has_thumb integer not null default 0,
  position integer not null default 0, added_at real not null, unique(channel_id, url));
insert into channels(id,site,name,name_key,url,created_at,updated_at) values('c1','youtube','Old','old','https://youtube.com/@old',1,1);
insert into channel_videos(id,channel_id,url,title,added_at) values('v1','c1','https://youtube.com/watch?v=a','t',1);""")
    c0.commit(); c0.close()
    r = Repo(d)
    c = r.channel_get("c1")
    assert c["follow"] == 0 and c["auto_dl"] == 0 and c["last_checked"] is None
    assert r.channel_videos("c1")[0]["auto_done"] == 0
    r.channel_set("c1", follow=1)
    assert [x["id"] for x in r.channels_due(time.time())] == ["c1"]


if __name__ == "__main__":
    for f in (test_extras_and_zip, test_zip_survives_a_file_that_vanished, test_follow_and_auto_download,
              test_failed_check_is_noted_not_raised, test_auto_download_waits_out_a_full_queue_and_survives_restart, test_any_site_mode, test_other_sites_work_end_to_end,
              test_parallel_saves_with_the_same_title_never_overwrite, test_old_channel_tables_get_the_new_columns):
        f()
    print("ok")