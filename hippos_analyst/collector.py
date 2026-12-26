"""Bounded, single-worker collection with persistent rate limits and stops."""

import json
import os
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

from . import api, store, toto

MIN_HIPPOS_DELAY = 1
RUNNER_500_LIMIT = 3


@contextmanager
def worker_lock(database):
    """OS lock is released even if a process crashes; the file may remain."""
    path = Path(database).with_suffix(".collector.lock")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as handle:
        handle.seek(0, 2)
        if handle.tell() == 0:
            handle.write(b"0")
            handle.flush()
        handle.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise RuntimeError("Another collector is using this database") from exc
        try:
            yield
        finally:
            handle.seek(0)
            if os.name == "nt":
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def retry_after(headers, now):
    value = (headers or {}).get("retry-after", "")
    try:
        return now + max(0, int(value))
    except ValueError:
        try:
            parsed = parsedate_to_datetime(value)
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return max(now, parsed.timestamp())
        except (ValueError, TypeError, OverflowError):
            return now


def pause(db, reason, until=0):
    db.execute("UPDATE control SET paused_reason=?,paused_until=? WHERE id=1", (reason, until))


def isolate_runner_failures(db, emit):
    """Also recognize pending failures left by older workers, even if deferred."""
    candidates = db.execute("""SELECT path FROM jobs WHERE status='pending' AND kind='runners'
        AND last_error='HTTP 500' AND attempts>=?""", (RUNNER_500_LIMIT,)).fetchall()
    for (path,) in candidates:
        # Attempts are lifetime totals, including successful refreshes. Only count
        # the uninterrupted run of HTTP 500s on this path in the request ledger.
        failures = 0
        for request in db.execute("SELECT id,status,outcome FROM requests WHERE path=? ORDER BY id DESC", (path,)):
            if request['status'] != 500 or request['outcome'] != 'http_error':
                break
            failures += 1
            first = request['id']
        if failures < RUNNER_500_LIMIT:
            continue
        if not db.execute("""SELECT 1 FROM requests WHERE id>? AND outcome='ok'
                AND path GLOB '/race/*/start/*' AND path!=? LIMIT 1""", (first, path)).fetchone():
            continue
        db.execute("UPDATE jobs SET status='failed',last_error=? WHERE path=?", (store.ISOLATED_RUNNER_ERROR, path))
        emit(f"Isolated {path} after {failures} HTTP 500 responses. Review before using retry.")


def first_historical_field(job, queue, now):
    """Only new backfill work outside the rolling three-day refresh window."""
    if queue != "history" or job["kind"] != "runners" or job["attempts"] != 0:
        return False
    oldest_refresh = datetime.fromtimestamp(now, timezone.utc).date() - timedelta(days=3)
    return json.loads(job["context"])["date"] < oldest_refresh.isoformat()


def healthy_runner_peers(db, job, historical, now):
    """Keep live fields strict and distinguish local duplicates from wider failures."""
    path = job["path"]
    meeting = path.rsplit("/", 1)[0] + "/"
    peers = db.execute("""SELECT path,outcome,finished_at,snapshot_id FROM requests
        WHERE path GLOB '/race/*/start/*' AND path!=? ORDER BY id DESC LIMIT 10""", (path,)).fetchall()
    errors = [peer for peer in peers if peer["outcome"] != "ok"]
    if errors:
        # Two rejected lists can belong to one otherwise healthy old meeting.
        # Never count an unrelated schema error, a retry or a failed download.
        if not historical or len(errors) != 1:
            return False
        prior = errors[0]
        if prior["outcome"] != "schema_error" or not prior["path"].startswith(meeting):
            return False
        saved = {p["path"] for p in peers if p["path"].startswith(meeting)
                 and p["outcome"] == "ok" and p["snapshot_id"] is not None
                 and p["finished_at"] and now-3600 <= p["finished_at"] <= now}
        return len(saved) >= 2 and db.execute("""SELECT 1 FROM jobs WHERE path=?
            AND kind='runners' AND status='failed' AND attempts=1 AND last_error=?""",
            (prior["path"],store.ISOLATED_DUPLICATE_ERROR)).fetchone() is not None
    if any(peer["path"].startswith(meeting) for peer in peers):
        return True
    # Ten distinct, recent successes rule out a cold start or repeated probes.
    return (historical
            and len({peer["path"] for peer in peers}) == 10
            and all(peer["finished_at"] and now - 3600 <= peer["finished_at"] <= now for peer in peers))


def run(db, *, max_requests=25, delay=15, daily_budget=500,
        fetch=None, clock=time.time, sleep=time.sleep, emit=print, provider='hippos', queue='all',
        pace_budget=False, auto_toto=False, scheduled=False):
    if provider not in ('hippos', 'toto'):
        raise ValueError('Unknown collection provider')
    if queue not in ('all','refresh','profiles','history') or (provider=='toto' and queue!='all'):
        raise ValueError('Invalid collection queue')
    queue_filter = {'all':'1', 'refresh':"kind IN ('calendar','races','runners') AND json_extract(context,'$.refresh_after') IS NOT NULL",
                    'profiles':"kind IN ('profile','horse_photo')", 'history':"kind IN ('calendar','races','runners') AND json_extract(context,'$.refresh_after') IS NULL"}[queue]
    if provider == 'toto' and (delay < toto.MIN_DELAY or daily_budget > 200 or max_requests > 20):
        raise ValueError('Toto requires at least 60-second spacing, at most 20 requests/run and 200 combined requests/day')
    if provider == 'toto':
        queue_filter = "json_extract(context,'$.automatic') IS NOT 1"
    if auto_toto and (provider!='hippos' or queue=='all' or max_requests>20):
        raise ValueError('Automatic Toto requests require bounded maintenance queues')
    if not 1 <= max_requests <= 500 or not 1 <= daily_budget <= 10000 or not MIN_HIPPOS_DELAY <= delay <= 3600:
        raise ValueError(f"Use 1–500 requests/run, a 1–10000 daily budget and a {MIN_HIPPOS_DELAY}–3600 second delay")
    toto_limit = toto.CHECKPOINT_BUDGET if auto_toto=='checkpoints' else toto.DAILY_BUDGET
    completed = 0
    for _ in range(max_requests):
        control = db.execute("SELECT * FROM control WHERE id=1").fetchone()
        if control["paused_reason"]:
            emit(f"Paused: {control['paused_reason']}")
            return "paused"
        now = clock()
        if control['paused_until'] > now:
            emit('Service cooldown has not elapsed; no request sent.')
            return 'retry'
        if store.has_blocking_failure(db):
            emit('Failed jobs require investigation; no request sent.')
            return 'failed'
        if provider == 'hippos' and queue == 'all' and completed == 0:
            with db:
                isolate_runner_failures(db, emit)
        # After cooldown, give another due path a turn before repeating a 500.
        private_job = None
        if auto_toto:
            with db:
                private_job = toto.due(db,now,toto_limit)
        use_toto = private_job is not None or provider == 'toto'
        job = private_job or db.execute("SELECT * FROM jobs WHERE status='pending' AND next_attempt<=? "
                         "AND (path LIKE 'toto:%')=? AND (" + queue_filter + ") "
                         "ORDER BY CASE WHEN ? AND kind='runners' AND last_error='HTTP 500' THEN 1 ELSE 0 END,"
                         "priority,date(json_extract(context,'$.date')) DESC,path LIMIT 1",
                         (now, provider == 'toto', control['consecutive_failures'])).fetchone()
        if job is None:
            emit(f"No jobs due; completed {completed} requests in this run.")
            return "idle"
        next_request = control["last_request_at"] + delay
        if pace_budget:
            midnight = now - now % 86400
            used = db.execute('SELECT count(*) FROM requests WHERE started_at>=?', (midnight,)).fetchone()[0]
            if used >= daily_budget:
                return 'budget'
            # Spread a full day's work across UTC slots. On restart, honor both
            # the ledger and the last request; unused morning slots cannot burst.
            spacing = 86400 / daily_budget
            next_request = max(next_request, midnight + used * spacing,
                               min(midnight + 86400, control["last_request_at"] + spacing))
        wait = next_request - now
        # Check for a manual stop frequently while waiting.
        while wait > 0:
            sleep(min(wait, 1))
            if db.execute("SELECT paused_reason FROM control WHERE id=1").fetchone()[0]:
                emit("Paused by operator")
                return "paused"
            wait = next_request - clock()
        now = clock()
        midnight = datetime.fromtimestamp(now, timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
        with db:
            used = db.execute("SELECT count(*) FROM requests WHERE started_at>=?", (midnight,)).fetchone()[0]
            if used >= daily_budget:
                emit(f"UTC daily budget reached ({used}/{daily_budget}); no request sent.")
                return "budget"
            if private_job is not None and not toto.in_window(db,json.loads(job['context']),now):
                toto.expire(db,job)
                continue
            if use_toto:
                provider_used = db.execute("SELECT count(*) FROM requests WHERE started_at>=? AND path LIKE 'toto%'", (midnight,)).fetchone()[0]
                if provider_used >= toto_limit:
                    emit(f'Toto daily budget reached ({provider_used}/{toto_limit}); no request sent.')
                    return 'budget'
            if db.execute("SELECT paused_reason FROM control WHERE id=1").fetchone()[0]:
                return "paused"
            request_id = db.execute("INSERT INTO requests(path,started_at) VALUES(?,?)", (job["path"], now)).lastrowid
            db.execute("UPDATE jobs SET attempts=attempts+1 WHERE path=?", (job["path"],))
            db.execute("UPDATE control SET last_request_at=? WHERE id=1", (now,))
        emit(f"GET {job['path']} ({used + 1}/{daily_budget} today)")
        try:
            request = fetch or (toto.fetch if use_toto else api.fetch)
            response = request(job["path"])
            with db:
                db.execute("UPDATE requests SET status=?,finished_at=? WHERE id=?", (response.status, clock(), request_id))
            if response.status == 200:
                normalize = toto.normalize if use_toto else api.normalize
                if job['kind'] == 'horse_photo':
                    from . import photos
                    payload = None
                    records = [photos.hippos_metadata(response,json.loads(job['context']))]
                else:
                    payload = response.json()
                    records = normalize(job["kind"], payload, json.loads(job["context"]))
                with db:
                    if not use_toto and payload is not None:
                        # Audit names, never unreviewed values (e.g. contact/free text).
                        for name, retained in api.source_field_inventory(job['kind'],payload).items():
                            db.execute('''INSERT INTO source_fields VALUES(?,?,?,?,?)
                                ON CONFLICT(kind,name) DO UPDATE SET retained=excluded.retained,last_seen=excluded.last_seen''',
                                (job['kind'],name,retained,clock(),clock()))
                    if job['kind'] == 'horse_photo':
                        photos.save_hippos(db,records[0],response.body,json.loads(job['context']))
                    store.save_response(db, job, records, request_id, clock())
                completed += 1
                emit(f"Saved {len(records)} {job['kind']} records")
                continue
            now = clock()
            with db:
                db.execute("UPDATE requests SET outcome='http_error' WHERE id=?", (request_id,))
                db.execute("UPDATE jobs SET last_error=? WHERE path=?", (f"HTTP {response.status}", job["path"]))
                if response.status in (401, 403, 429) or 300 <= response.status < 400:
                    pause(db, f"HTTP {response.status}: investigate before resuming", retry_after(response.headers, now))
                    emit(f"Stopped and persistently paused on HTTP {response.status}.")
                    return "paused"
                if response.status in (404, 410):
                    db.execute("UPDATE jobs SET status='failed' WHERE path=?", (job["path"],))
                    emit(f"Missing endpoint ({response.status}); job recorded as failed.")
                    return "failed"
                if response.status == 0 or response.status >= 500 or response.status == 408:
                    failures = db.execute("SELECT consecutive_failures FROM control").fetchone()[0] + 1
                    next_attempt = max(now + min(3600, 60 * 2 ** min(failures - 1, 6)), retry_after(response.headers, now))
                    db.execute("UPDATE jobs SET next_attempt=? WHERE path=?", (next_attempt, job["path"]))
                    db.execute("UPDATE control SET consecutive_failures=?,paused_until=max(paused_until,?) WHERE id=1",
                               (failures, next_attempt))
                    if response.status == 500 and job['kind'] == 'runners':
                        isolate_runner_failures(db, emit)
                    reason = "Transport error" if response.status == 0 else f"HTTP {response.status}"
                    emit(f"{reason} on {job['path']}. Consecutive failures {failures}. Cooldown {next_attempt-now:.0f}s.")
                    if failures >= 5:
                        pause(db, "Five consecutive transient failures; investigate before resuming", next_attempt)
                        emit("Collection paused. Investigate before resuming.")
                    return "retry"
                pause(db, f"Unexpected HTTP {response.status}; investigate before resuming")
                return "paused"
        except (api.SchemaError, ValueError) as exc:
            # Error text is ours; response bodies (including error pages) stay out of logs.
            with db:
                db.execute("UPDATE requests SET outcome='schema_error',finished_at=? WHERE id=?", (clock(), request_id))
                duplicate = isinstance(exc, api.DuplicateParticipant)
                historical = duplicate and first_historical_field(job, queue, now)
                isolated = duplicate and healthy_runner_peers(db, job, historical, now)
                # The scheduler can suspend backfill independently. A standalone
                # run has no other queues to serve and keeps its strict stop.
                defer_history = scheduled and historical and not isolated
                if defer_history:
                    db.execute("INSERT OR REPLACE INTO maintenance_state VALUES('history_deferred_until',?)",
                               (str(clock()+3600),))
                    isolated = True
                error = store.ISOLATED_DUPLICATE_ERROR if isolated else str(exc)
                db.execute("UPDATE jobs SET status='failed',last_error=? WHERE path=?", (error, job["path"]))
                if not isolated:
                    db.execute("UPDATE control SET paused_reason=? WHERE id=1 AND paused_reason IS NULL",
                               ("Unexpected response schema; inspect failed job before resuming",))
            if isolated:
                emit(f"{job['path']} {error}")
                if defer_history:
                    emit("Historical collection deferred for one hour. Current refreshes remain scheduled.")
                    return "idle"
                continue
            emit(f"Stopped on schema change: {exc}")
            return "paused"
    emit(f"Run limit reached; completed {completed} requests. Remaining work is saved.")
    return "limit"
