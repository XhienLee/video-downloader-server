from __future__ import annotations
"""Job repository. SQLite for this slice; the method set is the contract a Postgres version would keep.
State changes go through transition(), a conditional UPDATE, so duplicate deliveries and races are safe.
Also holds the channel library (albums of videos) and the saved statistics."""
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Iterable, Optional

ACTIVE = ("queued", "extracting", "downloading", "processing")
LIVE = ACTIVE + ("done",)

SCHEMA = """
create table if not exists jobs(
  id text primary key, url text not null, canonical_url text not null, site text not null,
  kind text not null, quality text not null, request_hash text not null,
  state text not null, stage text not null default 'queued', attempt integer not null default 0,
  title text, uploader text, duration integer,
  percent real default 0, bytes_done integer, bytes_total integer, speed_bps real, eta_s integer,
  has_thumb integer not null default 0, keep integer not null default 0, extras text, exported integer not null default 0, retry_at real,
  error_code text, error_detail text, filename text, file_key text, size_bytes integer,
  created_at real not null, updated_at real not null, finished_at real, expires_at real);
create index if not exists jobs_hash on jobs(request_hash);
create index if not exists jobs_state on jobs(state);
create index if not exists jobs_canon on jobs(canonical_url);

create table if not exists channels(
  id text primary key, site text not null, name text not null, name_key text not null, url text,
  avatar_url text, has_avatar integer not null default 0, complete integer not null default 0,
  follow integer not null default 0, auto_dl integer not null default 0, auto_kind text, auto_quality text,
  auto_save integer not null default 0, auto_extras text, last_checked real, last_error text,
  created_at real not null, updated_at real not null, unique(site, name_key));
create table if not exists channel_videos(
  id text primary key, channel_id text not null, url text not null, title text, duration integer,
  upload_date text, views integer, thumb_url text, has_thumb integer not null default 0,
  position integer not null default 0, auto_done integer not null default 0, added_at real not null, unique(channel_id, url));
create index if not exists cv_channel on channel_videos(channel_id, position);
create index if not exists cv_url on channel_videos(url);

create table if not exists stats(
  scope text primary key, done integer not null default 0, failed integer not null default 0,
  bytes integer not null default 0, peak_bps real not null default 0, peak_at real,
  last_ok real, last_fail real, last_code text);
create table if not exists health_events(
  id integer primary key autoincrement, site text not null, ts real not null, code text);
create index if not exists he_site on health_events(site, id);
"""

# columns added after the first release: (name, definition). Older databases get them on start.
COLUMNS = {
    "jobs": (("has_thumb", "integer not null default 0"), ("keep", "integer not null default 0"), ("extras", "text"),
             ("exported", "integer not null default 0"), ("retry_at", "real")),
    "channels": (("follow", "integer not null default 0"), ("auto_dl", "integer not null default 0"), ("auto_kind", "text"),
                 ("auto_quality", "text"), ("auto_save", "integer not null default 0"), ("auto_extras", "text"),
                 ("last_checked", "real"), ("last_error", "text")),
    "channel_videos": (("auto_done", "integer not null default 0"),),
}
ALL = "all"  # the stats row that adds up every platform


class Repo:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.c = sqlite3.connect(path, check_same_thread=False)
        self.c.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        with self.lock:
            self.c.execute("pragma journal_mode=wal")
            self.c.execute("pragma synchronous=normal")  # safe with WAL; avoids a disk flush on every progress write
            for table, wanted in COLUMNS.items():
                cols = {r[1] for r in self.c.execute(f"pragma table_info({table})")}
                if cols:  # database created by an older version: add what is missing before the indexes are made
                    for name, ddl in wanted:
                        if name not in cols:
                            self.c.execute(f"alter table {table} add column {name} {ddl}")
            self.c.commit()
            self.c.executescript(SCHEMA)

    def _run(self, sql: str, args: Iterable = ()) -> sqlite3.Cursor:
        with self.lock:
            cur = self.c.execute(sql, tuple(args))
            self.c.commit()
            return cur

    def _all(self, sql: str, args: Iterable = ()) -> list[dict]:
        with self.lock:
            return [dict(r) for r in self.c.execute(sql, tuple(args)).fetchall()]

    def _one(self, sql: str, args: Iterable = ()) -> Optional[dict]:
        with self.lock:
            r = self.c.execute(sql, tuple(args)).fetchone()
        return dict(r) if r else None

    def insert(self, **f) -> None:
        cols = ",".join(f)
        self._run(f"insert into jobs({cols}) values({','.join('?' * len(f))})", f.values())

    def get(self, jid: str) -> Optional[dict]:
        return self._one("select * from jobs where id=?", (jid,))

    def list(self, limit: int = 200) -> list[dict]:
        return self._all("select * from jobs order by created_at desc limit ?", (limit,))

    def by_states(self, states: Iterable[str]) -> list[dict]:
        states = tuple(states)
        return self._all(f"select * from jobs where state in ({','.join('?' * len(states))}) order by created_at", states)

    def find_reusable(self, request_hash: str) -> Optional[dict]:
        """A live job (or a finished one whose file still exists) for the same URL and options."""
        return self._one(
            f"select * from jobs where request_hash=? and state in ({','.join('?' * len(LIVE))}) "
            "and (state!='done' or expires_at>?) order by created_at desc limit 1",
            (request_hash, *LIVE, time.time()))

    def transition(self, jid: str, expected: Iterable[str], new: str, **fields) -> bool:
        """Move a job from one of the expected states to a new one. False means someone else got there first."""
        expected = tuple(expected)
        fields["state"] = new
        fields["updated_at"] = time.time()
        if new in ACTIVE:
            fields["stage"] = new
        sets = ",".join(f"{k}=?" for k in fields)
        cur = self._run(
            f"update jobs set {sets} where id=? and state in ({','.join('?' * len(expected))})",
            (*fields.values(), jid, *expected),
        )
        return cur.rowcount == 1

    def claim_export(self, jid: str) -> bool:
        """True for exactly one caller per job, so the permanent copy is made once even if two paths race to make it."""
        return self._run("update jobs set exported=1 where id=? and exported=0", (jid,)).rowcount == 1

    def update(self, jid: str, **fields) -> None:
        fields["updated_at"] = time.time()
        sets = ",".join(f"{k}=?" for k in fields)
        self._run(f"update jobs set {sets} where id=?", (*fields.values(), jid))

    def delete(self, jid: str) -> None:
        self._run("delete from jobs where id=?", (jid,))

    def jobs_with_uploader(self) -> list[dict]:
        return self._all("select * from jobs where uploader is not null and uploader!='' and title is not null order by created_at")

    def jobs_for_url(self, url: str) -> list[dict]:
        return self._all("select * from jobs where canonical_url=? order by created_at", (url,))

    def latest_jobs_for_urls(self, urls: list[str]) -> dict[str, dict]:
        """Newest job per URL, so a channel page can show what happened to each video."""
        out: dict[str, dict] = {}
        for i in range(0, len(urls), 400):
            chunk = urls[i:i + 400]
            for j in self._all(f"select * from jobs where canonical_url in ({','.join('?' * len(chunk))}) order by created_at", chunk):
                out[j["canonical_url"]] = j
        return out

    def upsert_channel(self, site: str, name: str, url: Optional[str] = None, avatar_url: Optional[str] = None) -> dict:
        """One album per (site, name). Same name on the same site is the same channel, however it was added."""
        name = (name or "").strip() or "Unknown channel"
        key, now = name.casefold(), time.time()
        with self.lock:
            row = self.c.execute("select * from channels where site=? and name_key=?", (site, key)).fetchone()
            if row:
                sets, args = ["updated_at=?"], [now]
                if url and not row["url"]:
                    sets.append("url=?"); args.append(url)
                if avatar_url and avatar_url != row["avatar_url"]:
                    sets.append("avatar_url=?"); args.append(avatar_url)
                    sets.append("has_avatar=0")
                self.c.execute(f"update channels set {','.join(sets)} where id=?", (*args, row["id"]))
                cid = row["id"]
            else:
                cid = uuid.uuid4().hex
                self.c.execute("insert into channels(id,site,name,name_key,url,avatar_url,created_at,updated_at) values(?,?,?,?,?,?,?,?)",
                               (cid, site, name, key, url, avatar_url, now, now))
            self.c.commit()
        return self.channel_get(cid)

    def channel_get(self, cid: str) -> Optional[dict]:
        return self._one("select * from channels where id=?", (cid,))

    def channels_list(self) -> list[dict]:
        return self._all(
            "select c.*, (select count(*) from channel_videos v where v.channel_id=c.id) as video_count, "
            "(select count(*) from channel_videos v where v.channel_id=c.id and exists("
            "  select 1 from jobs j where j.canonical_url=v.url and j.state='done')) as downloaded "
            "from channels c order by c.name collate nocase")

    def channel_update(self, cid: str, **fields) -> None:
        fields["updated_at"] = time.time()
        sets = ",".join(f"{k}=?" for k in fields)
        self._run(f"update channels set {sets} where id=?", (*fields.values(), cid))

    def channel_set(self, cid: str, **fields) -> None:
        """Like channel_update, but leaves updated_at alone (it versions the saved profile picture)."""
        sets = ",".join(f"{k}=?" for k in fields)
        self._run(f"update channels set {sets} where id=?", (*fields.values(), cid))

    def channels_due(self, before: float) -> list[dict]:
        return self._all("select * from channels where follow=1 and url is not null and coalesce(last_checked,0)<=? "
                         "order by coalesce(last_checked,0)", (before,))

    def videos_pending_auto(self, cid: str, limit: int) -> list[dict]:
        return self._all("select * from channel_videos where channel_id=? and auto_done=0 order by position, added_at desc limit ?",
                         (cid, limit))

    def videos_mark_auto(self, cid: str, ids: Optional[list[str]] = None) -> None:
        if ids is None:
            self._run("update channel_videos set auto_done=1 where channel_id=?", (cid,))
        elif ids:
            self._run(f"update channel_videos set auto_done=1 where id in ({','.join('?' * len(ids))})", ids)

    def channel_delete(self, cid: str) -> list[str]:
        """Remove the album and its video rows (never the downloads). Returns the video ids for image cleanup."""
        with self.lock:
            ids = [r[0] for r in self.c.execute("select id from channel_videos where channel_id=?", (cid,))]
            self.c.execute("delete from channel_videos where channel_id=?", (cid,))
            self.c.execute("delete from channels where id=?", (cid,))
            self.c.commit()
        return ids

    def channel_videos(self, cid: str) -> list[dict]:
        return self._all("select * from channel_videos where channel_id=? order by position, added_at desc", (cid,))

    def video_get(self, vid: str) -> Optional[dict]:
        return self._one("select * from channel_videos where id=?", (vid,))

    def videos_by_url(self, url: str) -> list[dict]:
        return self._all("select * from channel_videos where url=?", (url,))

    def video_update(self, vid: str, **fields) -> None:
        sets = ",".join(f"{k}=?" for k in fields)
        self._run(f"update channel_videos set {sets} where id=?", (*fields.values(), vid))

    def upsert_videos(self, cid: str, items: list[dict], reposition: bool = False) -> list[dict]:
        """Add or refresh videos of one channel. reposition=True means items are in the platform's order
        (newest first) and set the order of the page; otherwise new videos go on top and old ones keep their place.
        Returns the rows that were created."""
        created: list[dict] = []
        now = time.time()
        with self.lock:
            have = {r["url"]: r for r in self.c.execute("select * from channel_videos where channel_id=?", (cid,))}
            low = self.c.execute("select coalesce(min(position),0) from channel_videos where channel_id=?", (cid,)).fetchone()[0]
            new_count = sum(1 for it in items if it["url"] not in have)
            if reposition and new_count:  # videos not in this listing slide down to make room
                listed = {it["url"] for it in items}
                self.c.executemany("update channel_videos set position=position+? where id=?",
                                   [(new_count, r["id"]) for u, r in have.items() if u not in listed])
            for i, it in enumerate(items):
                row = have.get(it["url"])
                vals = (it.get("title") or "", it.get("duration"), it.get("upload_date"), it.get("views"), it.get("thumb_url"))
                if row:
                    self.c.execute(
                        "update channel_videos set title=coalesce(nullif(?,''),title), duration=coalesce(?,duration), "
                        "upload_date=coalesce(?,upload_date), views=coalesce(?,views), "
                        "thumb_url=coalesce(?,thumb_url)" + (", position=?" if reposition else "") + " where id=?",
                        (*vals, *((i,) if reposition else ()), row["id"]))
                else:
                    vid = uuid.uuid4().hex
                    pos = i if reposition else low - 1 - len(created)
                    self.c.execute("insert into channel_videos(id,channel_id,url,title,duration,upload_date,views,thumb_url,position,added_at) "
                                   "values(?,?,?,?,?,?,?,?,?,?)", (vid, cid, it["url"], *vals, pos, now))
                    created.append({"id": vid, "url": it["url"], "thumb_url": it.get("thumb_url")})
            self.c.commit()
        return created

    def stat_done(self, site: str, size: int) -> None:
        now = time.time()
        for scope in (site, ALL):
            self._run("insert into stats(scope,done,bytes,last_ok) values(?,1,?,?) on conflict(scope) do update set "
                      "done=done+1, bytes=bytes+excluded.bytes, last_ok=excluded.last_ok", (scope, size or 0, now))

    def stat_failed(self, site: str, code: str) -> None:
        now = time.time()
        for scope in (site, ALL):
            self._run("insert into stats(scope,failed,last_fail,last_code) values(?,1,?,?) on conflict(scope) do update set "
                      "failed=failed+1, last_fail=excluded.last_fail, last_code=excluded.last_code", (scope, now, code))

    def stat_peak(self, scope: str, bps: float) -> None:
        """Raise the saved peak speed. Never lowers it."""
        with self.lock:
            self.c.execute("insert or ignore into stats(scope) values(?)", (scope,))
            self.c.execute("update stats set peak_bps=?, peak_at=? where scope=? and peak_bps<?", (bps, time.time(), scope, bps))
            self.c.commit()

    def stats_all(self) -> dict[str, dict]:
        return {r["scope"]: r for r in self._all("select * from stats")}

    def stats_reset(self) -> None:
        self._run("delete from stats")

    def health_add(self, site: str, ts: float, code: Optional[str], keep: int = 20) -> None:
        with self.lock:
            self.c.execute("insert into health_events(site,ts,code) values(?,?,?)", (site, ts, code))
            self.c.execute("delete from health_events where site=? and id not in "
                           "(select id from health_events where site=? order by id desc limit ?)", (site, site, keep))
            self.c.commit()

    def health_load(self) -> dict[str, list[tuple[float, Optional[str]]]]:
        out: dict[str, list] = {}
        for r in self._all("select site,ts,code from health_events order by id"):
            out.setdefault(r["site"], []).append((r["ts"], r["code"]))
        return out

    def ping(self) -> bool:
        self._run("select 1")
        return True
