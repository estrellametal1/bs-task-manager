"""Aggregate local counters only. No text, lane IDs, paths or model names in history."""
from contextlib import closing
from datetime import datetime, timezone
import math
import os
from pathlib import Path
import sqlite3
import threading
import time

MINUTE = 60_000
DAY = 1_440 * MINUTE
RANGES = {"1h": (60, MINUTE), "24h": (24, 60 * MINUTE),
          "7d": (7, DAY), "14d": (14, DAY), "30d": (30, DAY), "90d": (90, DAY)}


def hermes_days(database, first, last):
    """Use only the existing daily output counter. No session or message access."""
    if not database:
        return {}
    try:
        if not database.is_file():
            return {}
        with closing(sqlite3.connect(database.as_uri()+"?mode=ro", uri=True, timeout=.8)) as db:
            db.execute("PRAGMA query_only=ON")
            db.execute("PRAGMA trusted_schema=OFF")
            limit = time.monotonic() + 1.5
            db.set_progress_handler(lambda: int(time.monotonic() > limit), 2500)
            rows = db.execute("""
                SELECT period_start, sum(value) FROM counter_aggregates
                 WHERE metric_name='hermes.model_tokens.sum'
                   AND period_start BETWEEN ? AND ?
                   AND json_extract(dimensions_json,'$.token_type')='output'
                   AND typeof(value) IN ('integer','real') AND value >= 0
                 GROUP BY period_start LIMIT 90
            """, (first, last))
            return {day: int(count) for day, count in rows if count <= 10**16}
    except (OSError, ValueError, OverflowError, sqlite3.Error):
        return None


class History:
    def __init__(self, database=None, hermes=None):
        home = os.environ.get("LOCALAPPDATA")
        self.path = database or (Path(home)/"DeusTaskManager"/"ai-history-v1.sqlite3" if home else None)
        root = Path(os.environ.get("HERMES_HOME") or Path.home()/".hermes")
        self.hermes = hermes or root/"telemetry"/"shared_metrics"/"metrics.sqlite3"
        self.stop = threading.Event()
        self.thread = None
        self.issue = False
        self.last_purge = None
        self.last_stamp = None
        self.previous_requests = None
        self.lock = threading.Lock()
        self.cached = {}

    def start(self, sample):
        def collect():
            while not self.stop.is_set():
                try:
                    self.observe(sample(), int(time.time()*1000))
                except (OSError, sqlite3.Error, ValueError, OverflowError):
                    self.issue = True
                self.stop.wait(1)
        self.thread = threading.Thread(target=collect, daemon=True, name="Deus-system-history")
        self.thread.start()

    def observe(self, sample, now):
        if not self.path or not sample.get("available") or sample.get("loading") or sample.get("loaded") is False:
            return
        stamp, rate = sample.get("sampled_at_ms"), sample.get("aggregate_decode_tok_s")
        if type(stamp) not in (float, int) or not -1000 <= now-stamp <= 8000:
            return
        if rate is None and sample.get("active_slots") == 0:
            rate = 0
        if type(rate) not in (float, int) or not 0 <= rate <= 10**9 or not math.isfinite(rate):
            return
        stamp = int(stamp)
        if self.last_stamp == stamp:
            return
        # The engine counter is cumulative. Never assign backlog across a gap,
        # a counter reset or a monitor restart. Missing queue readings stay missing.
        def counter(field):
            v = sample.get(field)
            return int(v) if type(v) in (int, float) and 0 <= v <= 10**12 and int(v) == v else None
        req = counter("requests_total")
        delta = None
        if (self.last_stamp is not None and 0 < stamp-self.last_stamp <= 5000
                and self.previous_requests is not None and req is not None and req >= self.previous_requests):
            delta = req - self.previous_requests
        bucket = stamp // MINUTE
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path, timeout=.5)) as db, db:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("BEGIN IMMEDIATE")
            db.execute("""CREATE TABLE IF NOT EXISTS minutes(
              minute INTEGER PRIMARY KEY, last_ms INTEGER, last_rate REAL, seen INTEGER,
              active INTEGER, total REAL, peak REAL, estimate REAL, covered REAL)""")
            prev = db.execute("SELECT last_ms,last_rate FROM minutes ORDER BY minute DESC LIMIT 1").fetchone()
            if prev and stamp <= prev[0]:
                return
            # Integrate consecutive readings only, splitting at minute boundaries.
            # A long outage never earns tokens or turns into an idle bar.
            span = 0
            approx = 0
            if prev and stamp - prev[0] <= 5000:
                start = max(prev[0], bucket*MINUTE)
                mean = (prev[1] + rate) / 2
                if start > prev[0]:
                    early = (start-prev[0])/1000
                    db.execute("UPDATE minutes SET estimate=estimate+?, covered=covered+? WHERE minute=?",
                               (mean*early, early, bucket-1))
                span = (stamp-start)/1000
                approx = mean*span
            db.execute("""INSERT INTO minutes VALUES(?,?,?,1,?,?,?,?,?)
              ON CONFLICT(minute) DO UPDATE SET
              last_ms=excluded.last_ms,last_rate=excluded.last_rate,seen=seen+1,
              active=active+excluded.active,total=total+excluded.total,
              peak=max(peak,excluded.peak),estimate=estimate+excluded.estimate,
              covered=covered+excluded.covered""",
                       (bucket,stamp,rate,int(rate>0),rate,rate,approx,span))
            db.execute("""CREATE TABLE IF NOT EXISTS workload(
              minute INTEGER PRIMARY KEY, lanes INTEGER, queued INTEGER, requests INTEGER)""")
            db.execute("""INSERT INTO workload VALUES(?,?,?,?)
                ON CONFLICT(minute) DO UPDATE SET
                lanes=CASE WHEN lanes IS NULL OR excluded.lanes>lanes THEN excluded.lanes ELSE lanes END,
                queued=CASE WHEN queued IS NULL OR excluded.queued>queued THEN excluded.queued ELSE queued END,
                requests=CASE WHEN excluded.requests IS NULL THEN requests
                              ELSE coalesce(requests,0)+excluded.requests END""",
                       (bucket, counter("active_slots"), counter("slots_queued"), delta))
            if self.last_purge != stamp // DAY:
                db.execute("DELETE FROM workload WHERE minute < ?", ((stamp//DAY-89)*1440,))
                db.execute("DELETE FROM minutes WHERE minute < ?", ((stamp//DAY-89)*1440,))
        self.last_stamp = stamp
        self.previous_requests = req
        self.last_purge = stamp // DAY
        self.issue = False

    def series(self, key, now=None):
        if key not in RANGES:
            return {"error": "Unknown interval"}
        current = int(time.time()*1000) if now is None else now
        n, size = RANGES[key]
        first = (current//size - n + 1)*size
        with self.lock:
            prior = self.cached.get(key)
            if prior and prior["start"] == first and 0 <= current-prior["as_of"] < 5000:
                return prior
            minutes = size//MINUTE
            values, loads = {}, {}
            try:
                if self.path and self.path.exists():
                    with closing(sqlite3.connect(self.path.as_uri()+"?mode=ro", uri=True, timeout=.3)) as db:
                        db.execute("PRAGMA trusted_schema=OFF")
                        rows = db.execute("""SELECT minute / ?,sum(seen),sum(active),sum(total),
                            max(peak),sum(estimate),sum(covered)
                            FROM minutes WHERE minute BETWEEN ? AND ? GROUP BY 1""",
                            (minutes, first//MINUTE, current//MINUTE))
                        values = {k: row for k,*row in rows}
                        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='workload'").fetchone():
                            detail = db.execute("""SELECT minute / ?,max(lanes),max(queued),sum(requests)
                                FROM workload WHERE minute BETWEEN ? AND ? GROUP BY 1""",
                                (minutes, first//MINUTE, current//MINUTE))
                            loads = {k: row for k,*row in detail}
            except (sqlite3.Error, OSError, ValueError):
                self.issue = True
            def day(t):
                return datetime.fromtimestamp(t/1000, timezone.utc).date().isoformat()
            actual = hermes_days(self.hermes, day(first), day(current)) if size==DAY else {}
            daily_error = actual is None
            if daily_error and prior and prior["start"] == first and prior["daily"]:
                actual = {day(x["at"]): x["output"] for x in prior["bars"] if x["output"] is not None}
            bars = []
            for i in range(n):
                t = first + i*size
                seen, active, total, peak, estimate, seconds = values.get(t//size, (0,)*6)
                lanes, queue, requests = loads.get(t//size, (None, None, None))
                bars.append(dict(at=t, lanes=lanes, queued=queue, requests=requests, samples=seen, active=active, mean=round(total/active, 2) if active else None,
                                 peak=peak if seen else None, seconds=round(seconds, 2),
                                 estimated=round(estimate) if seconds else None,
                                 output=actual.get(day(t)) if actual else None))
            result = dict(period=key, start=first, size=size, as_of=current, bars=bars,
                          daily=bool(actual), daily_error=daily_error, storage_error=self.issue)
            self.cached[key] = result
            return result
