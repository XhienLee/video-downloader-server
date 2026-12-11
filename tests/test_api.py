"""Web layer tests with the demo engine: pytest -q"""
import os, sys, tempfile, time
from pathlib import Path

os.environ.update(STASHD_DATA=tempfile.mkdtemp(), STASHD_ENGINE="demo",
                  STASHD_MIN_INTERVAL="0", STASHD_WORKERS="2", STASHD_MIN_FREE_MB="1", STASHD_RATE_PER_MIN="1000",
                  STASHD_EXPORT_DIR=tempfile.mkdtemp())
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import base64
import io
import zipfile
import pytest
from fastapi.testclient import TestClient
from stashd.main import app, repo, S
from stashd.security import validate_url

H = {}
A = "/api/v1"


@pytest.fixture(scope="module")
def c():
    with TestClient(app) as client:
        yield client


def wait_state(c, jid, want, secs=20):
    for _ in range(secs * 10):
        j = c.get(f"{A}/jobs/{jid}", headers=H).json()
        if j["state"] in want:
            return j
        time.sleep(0.1)
    raise AssertionError(j)


def test_no_login_required(c):
    assert c.get("/healthz").json() == {"ok": True}
    r = c.get(f"{A}/jobs")
    assert r.status_code == 200 and "www-authenticate" not in r.headers


def test_static_ui_served(c):
    r = c.get("/")
    assert r.status_code == 200 and "Stashd" in r.text


def test_error_shapes(c):
    r = c.post(f"{A}/probe", json={"url": "https://evil.test/x"}, headers=H)
    assert r.status_code == 400 and r.json()["error"]["code"] == "unsupported_url"
    r = c.post(f"{A}/probe", json={"url": "https://www.instagram.com/reel/private-x/"}, headers=H)
    assert r.status_code == 422 and r.json()["error"]["code"] == "login_required"
    r = c.post(f"{A}/jobs", json={"url": "https://youtube.com/watch?v=a", "kind": "video", "quality": "mp3"}, headers=H)
    assert r.status_code == 422 or r.status_code == 400
    assert c.get(f"{A}/jobs/nope", headers=H).status_code == 404


def test_probe_ok(c):
    r = c.post(f"{A}/probe", json={"url": "https://www.tiktok.com/@maker/video/1"}, headers=H).json()
    assert r["site"] == "tiktok" and "720p" in r["video_qualities"] and r["audio_qualities"] == ["mp3", "m4a"]


def test_job_lifecycle_download_range_expire_retry(c):
    r = c.post(f"{A}/jobs", json={"url": "https://youtu.be/abc123", "kind": "audio", "quality": "mp3"}, headers=H)
    assert r.status_code == 201
    jid = r.json()["id"]
    r2 = c.post(f"{A}/jobs", json={"url": "https://www.youtube.com/watch?v=abc123&si=zz", "kind": "audio", "quality": "mp3"}, headers=H)
    assert r2.status_code == 200 and r2.json()["id"] == jid

    assert c.get(f"{A}/jobs/{jid}/file", headers=H).status_code in (200, 409)
    wait_state(c, jid, {"done"})
    f = c.get(f"{A}/jobs/{jid}/file", headers=H)
    assert f.status_code == 200 and "attachment" in f.headers["content-disposition"] and len(f.content) > 0
    part = c.get(f"{A}/jobs/{jid}/file", headers={**H, "Range": "bytes=0-9"})
    assert part.status_code == 206 and len(part.content) == 10

    assert c.post(f"{A}/jobs/{jid}/retry", headers=H).status_code == 409

    (S.files_dir / repo.get(jid)["file_key"]).unlink()
    assert c.get(f"{A}/jobs/{jid}/file", headers=H).status_code == 410
    assert repo.get(jid)["state"] == "expired"
    assert c.post(f"{A}/jobs/{jid}/retry", headers=H).json()["state"] == "queued"
    wait_state(c, jid, {"done"})
    assert c.delete(f"{A}/jobs/{jid}", headers=H).status_code == 204
    assert c.get(f"{A}/jobs/{jid}", headers=H).status_code == 404


def test_cancel_running(c):
    jid = c.post(f"{A}/jobs", json={"url": "https://www.facebook.com/watch?v=999", "kind": "video", "quality": "1080p"}, headers=H).json()["id"]
    wait_state(c, jid, {"downloading"})
    assert c.post(f"{A}/jobs/{jid}/cancel", headers=H).json() == {"cancelled": True}
    assert wait_state(c, jid, {"cancelled"})["state"] == "cancelled"


def test_platforms_and_system(c):
    p = c.get(f"{A}/platforms/health", headers=H).json()
    assert {x["site"] for x in p} == {"youtube", "tiktok", "instagram", "facebook"}
    s = c.get(f"{A}/system", headers=H).json()
    assert s["engine"]["name"] == "demo" and s["workers"]["total"] == 2


def test_trusted_proxy_ip(monkeypatch):
    from stashd import main
    monkeypatch.setattr(main, "S", main.S.__class__(**{**main.S.__dict__, "trust_proxy": True}))
    assert main.client_ip("127.0.0.1", "198.51.100.7") == "198.51.100.7"  # our proxy: believe the header
    assert main.client_ip("203.0.113.9", "198.51.100.7") == "203.0.113.9"  # someone reaching the port directly: ignore it
    monkeypatch.setattr(main, "S", main.S.__class__(**{**main.S.__dict__, "trust_proxy": False}))
    assert main.client_ip("127.0.0.1", "198.51.100.7") == "127.0.0.1"


def test_url_canonical():
    assert validate_url("https://youtu.be/abc?si=1") == validate_url("https://www.youtube.com/watch?v=abc")
    assert validate_url("https://m.youtube.com/watch?v=abc")[0] == "https://youtube.com/watch?v=abc"


PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==")


def test_bulk_mixed_sites_and_errors(c):
    urls = ["https://www.youtube.com/watch?v=b1", "https://www.tiktok.com/@a/video/22",
            "https://www.instagram.com/reel/AbC/", "https://www.facebook.com/reel/333",
            "https://evil.test/x", "https://www.youtube.com/watch?v=b1&si=dup"]
    r = c.post(f"{A}/jobs/bulk", json={"urls": urls, "kind": "video", "quality": "480p"}, headers=H).json()
    assert r["created"] == 4 and r["failed"] == 1
    assert r["results"][4]["error"]["code"] == "unsupported_url"
    assert r["results"][5]["job"]["id"] == r["results"][0]["job"]["id"] and r["results"][5]["created"] is False
    assert c.post(f"{A}/jobs/bulk", json={"urls": []}, headers=H).status_code == 400
    assert c.post(f"{A}/jobs/bulk", json={"urls": ["https://youtube.com/watch?v=x"] * (S.max_bulk + 1)}, headers=H).status_code == 400
    for x in r["results"][:4]:
        wait_state(c, x["job"]["id"], {"done", "failed"})


def test_expand_channel_and_single(c):
    r = c.post(f"{A}/expand", json={"url": "https://www.youtube.com/@somechannel"}, headers=H).json()
    assert r["count"] == 6 and r["site"] == "youtube" and r["items"][0]["url"].startswith("https://youtube.com/watch")
    one = c.post(f"{A}/expand", json={"url": "https://www.tiktok.com/@a/video/5"}, headers=H).json()
    assert one["count"] == 1
    assert c.post(f"{A}/expand", json={"url": "https://evil.test/@x"}, headers=H).status_code == 400


def test_thumbnail_endpoint(c):
    jid = c.post(f"{A}/jobs", json={"url": "https://youtube.com/watch?v=thumb1", "kind": "video", "quality": "480p"}, headers=H).json()["id"]
    wait_state(c, jid, {"done"})
    assert c.get(f"{A}/jobs/{jid}", headers=H).json()["thumb"] is False
    assert c.get(f"{A}/jobs/{jid}/thumb", headers=H).status_code == 404
    S.thumbs_dir.mkdir(parents=True, exist_ok=True)
    (S.thumbs_dir / f"{jid}.img").write_bytes(PNG)
    repo.update(jid, has_thumb=1)
    r = c.get(f"{A}/jobs/{jid}/thumb", headers=H)
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"
    (S.thumbs_dir / f"{jid}.img").write_bytes(b"<svg onload=alert(1)>")
    assert c.get(f"{A}/jobs/{jid}/thumb", headers=H).status_code == 404
    assert c.get(f"{A}/jobs/../../etc/passwd/thumb", headers=H).status_code == 404
    (S.thumbs_dir / f"{jid}.img").write_bytes(PNG)
    c.delete(f"{A}/jobs/{jid}", headers=H)
    assert not (S.thumbs_dir / f"{jid}.img").exists()


def test_fetch_thumbnail_refuses_unsafe_targets(tmp_path):
    from stashd.infra import fetch_thumbnail
    for bad in ["http://example.com/a.jpg", "https://127.0.0.1/a.jpg", "https://localhost/a.jpg",
                "https://10.0.0.5/a.jpg", "https://169.254.169.254/latest/meta-data", "https://[::1]/a.jpg",
                "https://example.com:8443/a.jpg", "file:///etc/passwd"]:
        assert fetch_thumbnail(bad, tmp_path / "t.img") is False, bad
    assert not (tmp_path / "t.img").exists()


def test_retry_is_rate_limited(c, monkeypatch):
    from stashd import main
    monkeypatch.setattr(main, "limiter", main.RateLimiter(2))
    codes = [c.post(f"{A}/jobs/nope/retry", headers=H).status_code for _ in range(3)]
    assert codes == [404, 404, 429]


def test_export_folder_copy(c):
    jid = c.post(f"{A}/jobs", json={"url": "https://youtube.com/watch?v=export1", "kind": "video", "quality": "480p"}, headers=H).json()["id"]
    j = wait_state(c, jid, {"done"})
    files = list((Path(S.export_dir) / "YouTube").rglob(j["filename"]))
    assert len(files) == 1 and files[0].stat().st_size == j["size_bytes"]
    assert files[0].parent.name == "Canopy Films"


def test_old_database_is_migrated(tmp_path):
    import sqlite3
    from stashd.db import Repo
    old = tmp_path / "old.db"
    c0 = sqlite3.connect(old)
    c0.execute("create table jobs(id text primary key, url text not null, canonical_url text not null, site text not null, "
               "kind text not null, quality text not null, request_hash text not null, state text not null, "
               "stage text not null default 'queued', attempt integer not null default 0, title text, uploader text, duration integer, "
               "percent real default 0, bytes_done integer, bytes_total integer, speed_bps real, eta_s integer, error_code text, "
               "error_detail text, filename text, file_key text, size_bytes integer, created_at real not null, updated_at real not null, "
               "finished_at real, expires_at real)")
    c0.execute("insert into jobs(id,url,canonical_url,site,kind,quality,request_hash,state,created_at,updated_at) values('a','u','u','tiktok','video','720p','h','done',1,1)")
    c0.commit(); c0.close()
    r = Repo(old)
    assert r.get("a")["has_thumb"] == 0


def test_channels_api(c):
    assert c.post(f"{A}/channels", json={"url": "https://evil.test/@x"}, headers=H).status_code == 400
    r = c.post(f"{A}/channels", json={"url": "https://www.tiktok.com/@maker"}, headers=H)
    assert r.status_code == 200
    ch = r.json()
    assert ch["site"] == "tiktok" and len(ch["videos"]) >= 12 and ch["videos"][0]["state"] == "new"  # >=: earlier tests may have filed a TikTok download under @maker
    cid, vids = ch["id"], ch["videos"]
    assert any(x["id"] == cid for x in c.get(f"{A}/channels", headers=H).json())
    assert c.get(f"{A}/channels/{cid}", headers=H).json()["name"] == ch["name"]
    assert c.get(f"{A}/channels/nope", headers=H).status_code == 404

    pick = [v["id"] for v in vids[:2]]
    d = c.post(f"{A}/channels/{cid}/download", json={"video_ids": pick, "kind": "audio", "quality": "mp3", "save": True}, headers=H).json()
    assert d["queued"] == 2 and d["failed"] == 0 and d["saved"] is True
    assert c.post(f"{A}/channels/{cid}/download", json={"video_ids": [], "kind": "audio", "quality": "mp3"}, headers=H).status_code == 400
    assert c.post(f"{A}/channels/{cid}/download", json={"video_ids": pick, "kind": "video", "quality": "mp3"}, headers=H).json()["failed"] == 2
    for v in c.get(f"{A}/channels/{cid}", headers=H).json()["videos"][:2]:
        wait_state(c, v["job_id"], {"done"})
    det = c.get(f"{A}/channels/{cid}", headers=H).json()
    assert [v["state"] for v in det["videos"][:3]] == ["done", "done", "new"] and det["videos"][0]["kept"]
    assert list((S.saved_dir if not S.export_dir else Path(S.export_dir)).rglob("*.mp3"))

    assert c.post(f"{A}/channels/{cid}/remove", json={"video_ids": pick}, headers=H).json() == {"removed": 2}
    assert [v["state"] for v in c.get(f"{A}/channels/{cid}", headers=H).json()["videos"][:2]] == ["new", "new"]

    vid = vids[0]["id"]
    assert c.get(f"{A}/channel-videos/{vid}/thumb", headers=H).status_code == 404
    (S.thumbs_dir / f"cv_{vid}.img").write_bytes(PNG)
    assert c.get(f"{A}/channel-videos/{vid}/thumb", headers=H).headers["content-type"] == "image/png"
    (S.thumbs_dir / f"cv_{vid}.img").write_bytes(b"<svg onload=alert(1)>")
    assert c.get(f"{A}/channel-videos/{vid}/thumb", headers=H).status_code == 404
    assert c.get(f"{A}/channels/..%2F..%2Fx/avatar", headers=H).status_code == 404

    assert c.post(f"{A}/channels/{cid}/refresh", headers=H).status_code == 200
    assert c.delete(f"{A}/channels/{cid}", headers=H).status_code == 204
    assert c.get(f"{A}/channels/{cid}", headers=H).status_code == 404
    assert c.delete(f"{A}/channels/{cid}", headers=H).status_code == 404


def test_stats_api(c):
    s = c.get(f"{A}/system", headers=H).json()["totals"]
    assert s["done"] >= 1 and s["bytes"] > 0 and s["peak_bps"] > 0 and s["peak_at"]
    p = {x["site"]: x for x in c.get(f"{A}/platforms/health", headers=H).json()}
    assert p["youtube"]["stats"]["done"] >= 1 and p["tiktok"]["stats"]["peak_bps"] > 0
    assert c.post(f"{A}/stats/reset", headers=H).json() == {"ok": True}
    z = c.get(f"{A}/system", headers=H).json()["totals"]
    assert z["done"] == 0 and z["bytes"] == 0 and z["peak_bps"] == 0
    assert c.get(f"{A}/platforms/health", headers=H).json()[0]["detail"]


def test_follow_extras_and_zip_api(c):
    ch = c.post(f"{A}/channels", json={"url": "https://www.instagram.com/studio.notes/channel/"}, headers=H).json()
    cid, ids = ch["id"], [v["id"] for v in ch["videos"][:2]]
    assert ch["follow"]["on"] is False

    r = c.post(f"{A}/channels/{cid}/follow", json={"follow": True, "auto_download": True, "kind": "audio", "quality": "mp3", "extras": ["description"]}, headers=H)
    f = r.json()["follow"]
    assert r.status_code == 200 and f["on"] and f["auto_download"] and f["kind"] == "audio" and f["extras"] == ["description"]
    assert any(x["id"] == cid and x["following"] for x in c.get(f"{A}/channels", headers=H).json())
    assert c.post(f"{A}/channels/{cid}/follow", json={"follow": True, "quality": "999p"}, headers=H).status_code == 400
    assert c.post(f"{A}/channels/{cid}/follow", json={"follow": True, "extras": ["nope"]}, headers=H).status_code == 422
    assert c.post(f"{A}/channels/nope/follow", json={"follow": False}, headers=H).status_code == 404
    c.post(f"{A}/channels/{cid}/follow", json={"follow": False}, headers=H)

    assert c.post(f"{A}/channels/{cid}/zip", json={"video_ids": ids}, headers=H).json()["error"]["code"] == "nothing_to_zip"
    r = c.post(f"{A}/channels/{cid}/download", json={"video_ids": ids, "kind": "video", "quality": "480p", "extras": ["subs", "description"]}, headers=H)
    assert r.status_code == 200 and r.json()["queued"] == 2
    for v in c.get(f"{A}/channels/{cid}", headers=H).json()["videos"]:
        if v["id"] in ids:
            wait_state(c, v["job_id"], {"done"})
    job = [j for j in c.get(f"{A}/jobs", headers=H).json() if j["extras"]][0]
    assert job["extras"] == ["subs", "description"]

    z = c.post(f"{A}/channels/{cid}/zip", json={"video_ids": ids}, headers=H).json()
    assert z["videos"] == 2 and z["files"] == 6
    got = c.get(z["url"])
    assert got.status_code == 200 and got.headers["content-type"] == "application/zip" and "attachment" in got.headers["content-disposition"]
    zf = zipfile.ZipFile(io.BytesIO(got.content))
    assert zf.testzip() is None and sum(n.endswith(".en.srt") for n in zf.namelist()) == 2
    assert c.get(f"{A}/zips/not-a-token").status_code == 404

    one = c.get(f"{A}/jobs/{job['id']}/zip")
    assert one.status_code == 200 and len(zipfile.ZipFile(io.BytesIO(one.content)).namelist()) == 3
    assert c.get(f"{A}/jobs/nope/zip").status_code == 404


def test_system_reports_new_options(c):
    s = c.get(f"{A}/system", headers=H).json()
    assert s["allow_any_site"] is False and isinstance(s["auto_refresh_min"], int)
    assert "other" not in {x["site"] for x in c.get(f"{A}/platforms/health", headers=H).json()}


def test_password_protects_the_whole_site(c, monkeypatch):
    import dataclasses
    import stashd.main as m
    assert c.get(f"{A}/jobs").status_code == 200, "no password set: open, as before"
    monkeypatch.setattr(m, "S", dataclasses.replace(m.S, password="secret"))
    good = {"Authorization": "Basic " + base64.b64encode(b"me:secret").decode()}
    for path in ("/", f"{A}/jobs", f"{A}/system", f"{A}/zips/abc"):
        assert c.get(path).status_code == 401, path
    r = c.get(f"{A}/jobs")
    assert r.headers["www-authenticate"].startswith("Basic")
    assert c.get(f"{A}/jobs", headers=good).status_code == 200 and c.get("/", headers=good).status_code == 200
    assert c.get("/healthz").status_code == 200, "the Docker health check stays open"
    assert c.post(f"{A}/jobs", json={"url": "https://www.youtube.com/watch?v=abc"}).status_code == 401
