from __future__ import annotations
"""Job repository. SQLite for this slice; the method set is the contract a Postgres version would keep.
State changes go through transition(), a conditional UPDATE, so duplicate deliveries and races are safe."""
import sqlite3
import threading
import time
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
  has_thumb integer not null default 0,
  error_code text, error_detail text, filename text, file_key text, size_bytes integer,
  created_at real not null, updated_at real not null, finished_at real, expires_at real);
create index if not exists jobs_hash on jobs(request_hash);
create index if not exists jobs_state on jobs(state);
"""


class Repo:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.c = sqlite3.connect(path, check_same_thread=False)
        self.c.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        with self.lock:
            self.c.execute("pragma journal_mode=wal")
            self.c.executescript(SCHEMA)
            cols = {r[1] for r in self.c.execute("pragma table_info(jobs)")}
            if "has_thumb" not in cols:  # database created by an older version
                self.c.execute("alter table jobs add column has_thumb integer not null default 0")
                self.c.commit()

    def _run(self, sql: str, args: Iterable = ()) -> sqlite3.Cursor:
        with self.lock:
            cur = self.c.execute(sql, tuple(args))
            self.c.commit()
            return cur

    def insert(self, **f) -> None:
        cols = ",".join(f)
        self._run(f"insert into jobs({cols}) values({','.join('?' * len(f))})", f.values())

    def get(self, jid: str) -> Optional[dict]:
        with self.lock:
            r = self.c.execute("select * from jobs where id=?", (jid,)).fetchone()
        return dict(r) if r else None

    def list(self, limit: int = 200) -> list[dict]:
        with self.lock:
            rows = self.c.execute("select * from jobs order by created_at desc limit ?", (limit,)).fetchall()
        return [dict(r) for r in rows]

    def by_states(self, states: Iterable[str]) -> list[dict]:
        states = tuple(states)
        with self.lock:
            rows = self.c.execute(
                f"select * from jobs where state in ({','.join('?' * len(states))}) order by created_at", states
            ).fetchall()
        return [dict(r) for r in rows]

    def find_reusable(self, request_hash: str) -> Optional[dict]:
        """A live job (or a finished one whose file still exists) for the same URL and options."""
        with self.lock:
            r = self.c.execute(
                f"select * from jobs where request_hash=? and state in ({','.join('?' * len(LIVE))}) "
                "and (state!='done' or expires_at>?) order by created_at desc limit 1",
                (request_hash, *LIVE, time.time()),
            ).fetchone()
        return dict(r) if r else None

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

    def update(self, jid: str, **fields) -> None:
        fields["updated_at"] = time.time()
        sets = ",".join(f"{k}=?" for k in fields)
        self._run(f"update jobs set {sets} where id=?", (*fields.values(), jid))

    def delete(self, jid: str) -> None:
        self._run("delete from jobs where id=?", (jid,))

    def ping(self) -> bool:
        self._run("select 1")
        return True
