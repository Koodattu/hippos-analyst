import copy
import io
import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from http.client import IncompleteRead
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

from hippos_analyst import api, collector, maintenance, store
from hippos_analyst.__main__ import main
from hippos_analyst.server import Archive


# Synthetic records shaped like the observed API, not downloaded personal data.
DAY = "2025-10-22"
HORSE_ID = "7616196635396808820"
CALENDAR = [{"raceDate": DAY, "events": [{
    "date": DAY, "trackCode": "H", "finnishTrack": True, "trackCity": "Helsinki",
    "startTime": "18:00:00", "name": "Test meeting", "canceled": False,
}]}]
RACES = [{"race": {"date": DAY, "trackCode": "H", "startNumber": "1",
                      "eventType": "LAMMINVERISET", "baseDistance": "2100"}}]
RUNNERS = [{"date": DAY, "trackCode": "H", "startNumber": "1", "programNumber": "7",
            "horseId": HORSE_ID, "horseName": "Test Horse", "horseBreed": "L",
            "placing": "1", "kilometerTime": "1.17.8", "price": "2000", "absent": False,
            "ownerName": "Test Ownership", "chipNo": "Do not retain", "commentText": "Do not retain"}]


class Clock:
    def __init__(self):
        self.now = 1761177600.0
        self.waits = []

    def __call__(self):
        return self.now

    def sleep(self, delay):
        self.waits.append(delay)
        self.now += delay


def response(payload):
    return api.Response(200, json.dumps(payload).encode(), {"content-type": "application/json;charset=UTF-8"})


class CollectorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "test.sqlite3"
        self.db = store.connect(self.path)
        self.clock = Clock()
        self.calls = []
        self.payloads = {
            api.calendar_path(DAY): CALENDAR,
            api.races_path(DAY, "H"): RACES,
            api.runners_path(DAY, "H", "1"): RUNNERS,
        }
        self.seed()

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def seed(self, refresh=False):
        with self.db:
            return store.enqueue(self.db, api.calendar_path(DAY), "calendar", {"date": DAY}, refresh=refresh)

    def fetch(self, path):
        self.calls.append((path, self.clock()))
        return response(self.payloads[path])

    def run_worker(self, **kwargs):
        options = dict(max_requests=10, delay=15, daily_budget=500, fetch=self.fetch,
                       clock=self.clock, sleep=self.clock.sleep, emit=lambda _: None)
        options.update(kwargs)
        return collector.run(self.db, **options)

    def test_end_to_end_discovery_and_string_ids(self):
        self.assertEqual(self.run_worker(), "idle")
        self.assertEqual(len(self.calls), 3)
        counts = store.status(self.db)["counts"]
        self.assertEqual((counts["meetings"], counts["races"], counts["entries"], counts["horses"]), (1, 1, 1, 1))
        row = self.db.execute("SELECT horse_id,placing,kilometer_time,prize FROM entries").fetchone()
        self.assertEqual(tuple(row), (HORSE_ID, "1", "1.17.8", "2000"))
        for before, after in zip(self.calls, self.calls[1:]):
            self.assertGreaterEqual(after[1] - before[1], 15)

    def test_archives_exclude_irrelevant_personal_fields(self):
        self.run_worker()
        bodies = " ".join(row[0] for row in self.db.execute("SELECT body FROM snapshots"))
        self.assertNotIn("Do not retain", bodies)
        self.assertIn("Test Ownership", bodies)
        self.assertNotIn("chipNo", bodies)
        self.assertNotIn("commentText", bodies)
        self.assertIn("Test Horse", bodies)

    def test_restart_resumes_without_redownloading_done_jobs(self):
        self.run_worker(max_requests=1)
        self.db.close()
        self.db = store.connect(self.path)
        self.assertEqual(self.seed(), 0)
        self.run_worker()
        self.assertEqual(len(self.calls), 3)
        self.run_worker()
        self.assertEqual(len(self.calls), 3)

    def test_refresh_deduplicates_snapshots_but_records_each_observation(self):
        self.run_worker()
        self.seed(refresh=True)
        self.run_worker()
        counts = store.status(self.db)["counts"]
        self.assertEqual(counts["snapshots"], 3)
        self.assertEqual(counts["requests"], 6)
        self.assertEqual(counts["entries"], 1)

    def test_correction_preserves_old_snapshot(self):
        self.run_worker()
        changed = copy.deepcopy(RUNNERS)
        changed[0]["placing"] = "2"
        self.payloads[api.runners_path(DAY, "H", "1")] = changed
        self.seed(refresh=True)
        self.run_worker()
        self.assertEqual(self.db.execute("SELECT placing FROM entries").fetchone()[0], "2")
        bodies = [json.loads(row[0]) for row in self.db.execute("SELECT body FROM snapshots WHERE path=? ORDER BY id", (api.runners_path(DAY, "H", "1"),))]
        self.assertEqual([body[0]["placing"] for body in bodies], ["1", "2"])

    def test_removed_participant_is_not_left_in_current_field(self):
        self.run_worker()
        self.payloads[api.runners_path(DAY, "H", "1")] = []
        self.seed(refresh=True)
        self.run_worker()
        self.assertEqual(self.db.execute("SELECT count(*) FROM entries").fetchone()[0], 0)
        self.assertEqual(self.db.execute("SELECT count(*) FROM snapshots").fetchone()[0], 4)

    def test_scratch_refresh_replaces_current_entry_and_preserves_previous_evidence(self):
        self.run_worker()
        changed=copy.deepcopy(RUNNERS);changed[0]['absent']=True
        self.payloads[api.runners_path(DAY,'H','1')]=changed
        self.seed(refresh=True);self.run_worker()
        self.assertEqual(self.db.execute('SELECT absent FROM entries').fetchone()[0],1)
        bodies=[json.loads(r[0]) for r in self.db.execute('SELECT body FROM snapshots WHERE path=? ORDER BY id',(api.runners_path(DAY,'H','1'),))]
        self.assertEqual([b[0]['absent'] for b in bodies],[False,True])

    def test_daily_budget_survives_restart_and_resets_next_utc_day(self):
        self.assertEqual(self.run_worker(daily_budget=1), "budget")
        self.db.close()
        self.db = store.connect(self.path)
        self.assertEqual(self.run_worker(daily_budget=1), "budget")
        self.assertEqual(len(self.calls), 1)
        self.clock.now += 86400
        self.run_worker(daily_budget=1)
        self.assertEqual(len(self.calls), 2)

    def test_rate_limit_pauses_across_runs_and_keeps_retry_after(self):
        def limited(path):
            self.calls.append(path)
            return api.Response(429, headers={"retry-after": "120"})
        self.assertEqual(self.run_worker(fetch=limited), "paused")
        self.assertEqual(self.run_worker(fetch=limited), "paused")
        self.assertEqual(len(self.calls), 1)
        state = self.db.execute("SELECT * FROM control").fetchone()
        self.assertEqual(state["paused_until"], self.clock() + 120)

    def test_access_denial_stops_before_other_jobs(self):
        self.assertEqual(self.run_worker(fetch=lambda _: api.Response(403)), "paused")
        self.assertEqual(self.db.execute("SELECT count(*) FROM requests").fetchone()[0], 1)

    def test_transient_failure_retries_later_and_opens_circuit(self):
        for attempt in range(5):
            self.assertEqual(self.run_worker(fetch=lambda _: api.Response(503)), "retry")
            due = self.db.execute("SELECT next_attempt FROM jobs").fetchone()[0]
            self.assertGreater(due, self.clock())
            self.clock.now = due
        self.assertEqual(self.run_worker(), "paused")
        self.assertEqual(len(self.calls), 0)

    def three_fields(self):
        self.payloads[api.races_path(DAY, "H")] = [
            {"race": dict(RACES[0]["race"], startNumber=n)} for n in "123"]
        for n in "23":
            self.payloads[api.runners_path(DAY, "H", n)] = [
                dict(RUNNERS[0], startNumber=n, horseId=n)]
        return api.runners_path(DAY, "H", "2"), api.runners_path(DAY, "H", "3")

    def test_duplicate_number_isolates_whole_field_until_manual_retry(self):
        bad, other = self.three_fields()
        good = self.payloads[bad]
        self.payloads[bad] = good + [dict(good[0], horseId="8", placing="2")]
        self.assertEqual(self.run_worker(), "idle")
        state = store.status(self.db)
        self.assertIsNone(state["control"]["paused_reason"])
        self.assertEqual(state["jobs"], {"done": 4, "failed": 1})
        self.assertEqual(state["failed_jobs"][0]["path"], bad)
        self.assertIn("manual retry", state["failed_jobs"][0]["last_error"])
        self.assertEqual(self.calls[-1][0], other)
        self.assertEqual(state["counts"]["entries"], 2)
        self.assertEqual(state["counts"]["horses"], 2)
        self.assertEqual(tuple(self.db.execute(
            "SELECT outcome,snapshot_id FROM requests WHERE path=?", (bad,)).fetchone()),
            ("schema_error", None))
        self.db.close()
        self.db = store.connect(self.path)
        self.payloads[bad] = good
        self.assertEqual(self.run_worker(), "idle")
        self.assertEqual(len(self.calls), 5)
        with redirect_stdout(io.StringIO()):
            self.assertEqual(main(["--db", str(self.path), "retry", bad]), 0)
        self.assertEqual(self.run_worker(), "idle")
        self.assertEqual(store.status(self.db)["jobs"], {"done": 5})
        self.assertEqual(self.db.execute("SELECT count(*) FROM entries").fetchone()[0], 3)

    def test_duplicate_refresh_preserves_previous_observation_and_stops_on_second_race(self):
        first, second = self.three_fields()
        self.run_worker()
        before = list(self.db.execute("SELECT * FROM entries ORDER BY race_number"))
        for path in (first, second):
            field = self.payloads[path]
            self.payloads[path] = field + [dict(field[0], placing="2")]
            store.enqueue(self.db, path, "runners",
                          {"date": DAY, "track": "H", "number": field[0]["startNumber"]}, refresh=True)
        self.assertEqual(self.run_worker(), "paused")
        self.assertEqual(list(self.db.execute("SELECT * FROM entries ORDER BY race_number")), before)
        state = store.status(self.db)
        self.assertEqual(state["counts"]["snapshots"], 5)
        self.assertEqual([j["path"] for j in state["failed_jobs"]], [second, first])
        self.assertTrue(store.has_blocking_failure(self.db))
        self.assertEqual(self.run_worker(), "paused")

    def test_duplicate_without_peer_pauses(self):
        path = api.runners_path(DAY, "H", "1")
        self.payloads[path] = RUNNERS * 2
        self.assertEqual(self.run_worker(), "paused")
        self.assertTrue(store.has_blocking_failure(self.db))

    def previous_meeting(self, early="2005-10-22"):
        # A backfill worker finishes ten healthy fields before reaching the
        # first runner list of the next historical meeting.
        self.payloads[api.profile_path(HORSE_ID)] = {"id": HORSE_ID, "name": "Test Horse"}
        self.payloads[api.races_path(DAY, "H")] = [
            {"race": dict(RACES[0]["race"], startNumber=str(n))} for n in range(1,11)]
        for n in range(1,11):
            self.payloads[api.runners_path(DAY, "H", n)] = [dict(RUNNERS[0], startNumber=str(n))]
        self.assertEqual(self.run_worker(queue="history",max_requests=12), "limit")
        with self.db:
            store.enqueue(self.db,api.calendar_path(early),"calendar",{"date":early})
        self.payloads[api.calendar_path(early)] = [
            {"raceDate":early,"events":[dict(CALENDAR[0]["events"][0],date=early)]}]
        self.payloads[api.races_path(early, "H")] = [
            {"race":dict(RACES[0]["race"],date=early,startNumber=n)} for n in ("1","2")]
        first,second = [api.runners_path(early,"H",n) for n in ("1","2")]
        self.payloads[first] = [dict(RUNNERS[0],date=early)]*2
        self.payloads[second] = [dict(RUNNERS[0],date=early,startNumber="2")]
        return first,second

    def test_first_historical_duplicate_after_healthy_meeting_is_isolated(self):
        first,second = self.previous_meeting()
        self.assertEqual(self.run_worker(queue="history"), "idle")
        self.assertFalse(store.has_blocking_failure(self.db))
        self.assertEqual(store.status(self.db)["failed_jobs"][0]["path"],first)
        self.assertEqual(self.calls[-1][0],second)
        self.assertEqual(tuple(self.db.execute("SELECT outcome,snapshot_id FROM requests WHERE path=?",
                                               (first,)).fetchone()),("schema_error",None))

    def test_first_historical_duplicate_still_stops_on_cluster(self):
        first,second = self.previous_meeting()
        self.payloads[second] *= 2
        self.assertEqual(self.run_worker(queue="history"), "paused")
        self.assertEqual(self.calls[-1][0],second)
        self.assertTrue(store.has_blocking_failure(self.db))

    def meeting_with_duplicate_fields(self, duplicates=("22", "25")):
        numbers = ("1", "10", "2", "21", "22", "25", "3", "4")
        self.payloads[api.races_path(DAY, "H")] = [
            {"race": dict(RACES[0]["race"], startNumber=n)} for n in numbers]
        for n in numbers:
            self.payloads[api.runners_path(DAY, "H", n)] = [
                dict(RUNNERS[0], startNumber=n)] * (2 if n in duplicates else 1)

    def test_two_historical_duplicates_with_saved_meeting_peers_are_isolated(self):
        self.clock.now += 30 * 86400
        self.meeting_with_duplicate_fields()
        self.assertEqual(self.run_worker(queue="history", max_requests=7), "limit")
        self.db.close()
        self.db = store.connect(self.path)
        self.assertEqual(self.run_worker(queue="history"), "idle")
        self.assertFalse(store.has_blocking_failure(self.db))
        self.assertEqual(self.db.execute("SELECT count(*) FROM entries").fetchone()[0], 6)
        failed = self.db.execute("""SELECT j.path, r.outcome, r.snapshot_id FROM jobs j
            JOIN requests r USING(path) WHERE j.status='failed' ORDER BY j.path""")
        self.assertEqual([tuple(row) for row in failed], [
            (api.runners_path(DAY, "H", n), "schema_error", None) for n in ("22", "25")])

    def test_third_historical_duplicate_stops_even_with_saved_peers(self):
        self.clock.now += 30 * 86400
        self.meeting_with_duplicate_fields(("22", "25", "3"))
        self.assertEqual(self.run_worker(queue="history"), "paused")
        self.assertEqual(self.calls[-1][0], api.runners_path(DAY, "H", "3"))
        self.assertTrue(store.has_blocking_failure(self.db))

    def test_two_recent_duplicates_still_pause_with_saved_peers(self):
        self.meeting_with_duplicate_fields()
        self.assertEqual(self.run_worker(queue="history"), "paused")
        self.assertEqual(self.calls[-1][0], api.runners_path(DAY, "H", "25"))
        self.assertTrue(store.has_blocking_failure(self.db))

    def test_scheduled_history_review_survives_restart_without_blocking_refresh(self):
        first, second = self.previous_meeting()
        self.payloads[second] *= 2
        # A third pending field must wait for the backfill cooldown.
        third = api.runners_path("2005-10-22", "H", "3")
        self.payloads[api.races_path("2005-10-22", "H")].append(
            {"race": dict(RACES[0]["race"], date="2005-10-22", startNumber="3")})
        self.payloads[third] = [dict(RUNNERS[0], date="2005-10-22", startNumber="3")]

        def scheduled():
            return maintenance.run(self.db, DAY, clock=self.clock, sleep=self.clock.sleep,
                emit=lambda _: None, fetch=lambda path: self.fetch(path) if path in self.payloads else response([]))

        self.assertEqual(scheduled(), "limit")
        self.assertFalse(store.has_blocking_failure(self.db))
        self.assertEqual(self.calls[-1][0], second)
        self.db.close()
        self.db = store.connect(self.path)
        with self.db:
            store.enqueue(self.db, api.calendar_path(DAY), "calendar",
                          {"date": DAY, "refresh_after": 3600}, refresh=True)
        count = len(self.calls)
        self.assertEqual(scheduled(), "limit")
        self.assertEqual(self.calls[count][0], api.calendar_path(DAY))
        self.assertNotIn(third, [p for p,_ in self.calls])
        self.clock.now += 3601
        self.assertEqual(scheduled(), "limit")
        self.assertIn(third, [p for p,_ in self.calls])
        for path in (first, second):
            self.assertEqual(sum(p == path for p,_ in self.calls), 1)

    def test_scheduled_history_still_stops_on_other_schema_errors(self):
        first, _ = self.previous_meeting()
        self.payloads[first].append(dict(self.payloads[first][0], absent=0))
        result = maintenance.run(self.db, DAY, clock=self.clock, sleep=self.clock.sleep,
            emit=lambda _: None, fetch=lambda path: self.fetch(path) if path in self.payloads else response([]))
        self.assertEqual(result, "paused")
        self.assertTrue(store.has_blocking_failure(self.db))
        self.assertEqual(self.calls[-1][0], first)
        self.assertIn("absent", store.status(self.db)["failed_jobs"][0]["last_error"])

    def test_operator_can_review_more_than_twenty_isolated_jobs(self):
        with self.db:
            for n in range(1,23):
                path = api.runners_path(DAY, "H", n)
                store.enqueue(self.db, path, "runners", {"date": DAY, "track": "H", "number": str(n)})
                self.db.execute("UPDATE jobs SET status='failed',last_error=? WHERE path=?",
                                (store.ISOLATED_DUPLICATE_ERROR, path))
        self.assertEqual(len(store.status(self.db)["failed_jobs"]), 20)
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertEqual(main(["--db", str(self.path), "status", "--all-failed"]), 0)
        self.assertEqual(len(json.loads(output.getvalue())["failed_jobs"]), 22)
        self.assertFalse(store.has_blocking_failure(self.db))

    def test_old_peer_evidence_cannot_authorize_history_isolation(self):
        first,_ = self.previous_meeting()
        self.clock.now += 86400
        self.assertEqual(self.run_worker(queue="history"), "paused")
        self.assertEqual(self.calls[-1][0],first)
        self.assertTrue(store.has_blocking_failure(self.db))

    def test_recent_meeting_still_requires_a_same_meeting_peer(self):
        first,_ = self.previous_meeting(early="2025-10-21")
        self.assertEqual(self.run_worker(queue="history"), "paused")
        self.assertEqual(self.calls[-1][0],first)
        self.assertTrue(store.has_blocking_failure(self.db))

    def test_ten_successes_for_one_path_are_not_ten_healthy_fields(self):
        first,_ = self.previous_meeting()
        with self.db:
            self.db.executemany("""INSERT INTO requests(path,started_at,finished_at,status,outcome)
                VALUES(?,?,?,200,'ok')""",[(api.runners_path(DAY,"H","1"),self.clock(),self.clock())]*10)
        self.assertEqual(self.run_worker(queue="history"), "paused")
        self.assertEqual(self.calls[-1][0],first)
        self.assertTrue(store.has_blocking_failure(self.db))

    def test_manual_retry_of_previous_duplicate_keeps_operator_pause(self):
        bad, other = self.three_fields()
        self.payloads[bad] *= 2
        self.assertEqual(self.run_worker(max_requests=3), "limit")
        # A previous collector stopped here without saving the rejected field.
        with self.db:
            self.db.execute("INSERT INTO requests(path,started_at,status,outcome) VALUES(?,?,200,'schema_error')",
                            (bad, self.clock()))
            self.db.execute("UPDATE jobs SET status='failed',attempts=1,last_error='Duplicate participant number' "
                            "WHERE path=?", (bad,))
            collector.pause(self.db, "Operator stop")
        self.assertTrue(store.has_blocking_failure(self.db))
        with redirect_stdout(io.StringIO()):
            self.assertEqual(main(["--db", str(self.path), "retry", bad]), 0)
            self.assertEqual(self.run_worker(), "paused")
            self.assertEqual(main(["--db", str(self.path), "resume"]), 0)

        def stop_during_request(path):
            with self.db:
                collector.pause(self.db, "Later stop", self.clock() + 120)
            return self.fetch(path)

        self.assertEqual(self.run_worker(fetch=stop_during_request), "paused")
        state = store.status(self.db)
        self.assertEqual(state["control"]["paused_reason"], "Later stop")
        self.assertEqual(state["control"]["paused_until"], self.clock() + 120)
        self.assertFalse(store.has_blocking_failure(self.db))
        self.assertEqual(state["failed_jobs"][0]["attempts"], 2)
        self.assertNotIn(other, [path for path, _ in self.calls])

    def test_duplicate_cannot_hide_malformed_later_runner(self):
        bad, _ = self.three_fields()
        self.payloads[bad] *= 2
        self.payloads[bad].append(dict(RUNNERS[0], startNumber="2", absent=0))
        self.assertEqual(self.run_worker(), "paused")
        self.assertIn("absent", store.status(self.db)["failed_jobs"][0]["last_error"])

    def test_isolated_runner_500_survives_restart_until_explicit_retry(self):
        bad = api.runners_path(DAY, "H", "1")
        other = api.runners_path(DAY, "H", "2")
        self.payloads[api.races_path(DAY, "H")] = RACES + [{"race": dict(RACES[0]["race"], startNumber="2")}]
        self.payloads[other] = []
        self.run_worker(max_requests=2)
        paths = []

        def fetch(path):
            paths.append(path)
            if path == bad:
                return api.Response(500, headers={"retry-after": "300"})
            return self.fetch(path)

        for _ in range(3):
            self.assertEqual(self.run_worker(fetch=fetch), "retry")
            self.assertEqual(store.status(self.db)["control"]["paused_until"], self.clock()+300)
            self.assertEqual(self.run_worker(fetch=fetch), "retry")
            self.clock.now += 300
        self.assertEqual(paths, [bad, other, bad, bad])
        self.db.close()
        self.db = store.connect(self.path)
        state = store.status(self.db)
        self.assertEqual(state["jobs"], {"done": 3, "failed": 1})
        self.assertEqual(state["failed_jobs"][0]["path"], bad)
        self.assertIn("500", state["failed_jobs"][0]["last_error"])
        self.assertIsNone(state["failed_jobs"][0]["last_success"])
        day = Archive(self.db).coverage()["days"][0]
        self.assertEqual((day["fields"], day["races"]), (1, 2))
        self.assertEqual(self.run_worker(), "idle")
        self.assertEqual(store.status(self.db)["counts"]["requests"], 6)
        with redirect_stdout(io.StringIO()):
            self.assertEqual(main(["--db", str(self.path), "retry", bad]), 0)
        self.assertEqual(self.run_worker(), "idle")
        self.assertEqual(store.status(self.db)["jobs"], {"done": 4})
        self.assertEqual(store.status(self.db)["counts"]["entries"], 1)
        self.assertEqual(Archive(self.db).coverage()["days"][0]["fields"], 2)

    def test_runner_500_streak_resets_after_successful_refresh(self):
        path = api.runners_path(DAY, "H", "1")
        self.payloads[api.races_path(DAY, "H")] = RACES + [{"race": dict(RACES[0]["race"], startNumber="2")}]
        self.payloads[api.runners_path(DAY, "H", "2")] = []
        self.run_worker(max_requests=2)
        for _ in range(2):
            self.assertEqual(self.run_worker(fetch=lambda p: api.Response(500) if p == path else self.fetch(p)), "retry")
            self.clock.now += 60
        self.assertEqual(self.run_worker(), "idle")
        self.seed(refresh=True)
        self.assertEqual(self.run_worker(max_requests=2), "limit")
        self.assertEqual(self.run_worker(fetch=lambda _: api.Response(500)), "retry")
        self.assertEqual(store.status(self.db)["jobs"], {"done": 2, "pending": 2})
        self.assertEqual(store.status(self.db)["counts"]["entries"], 1)

    def test_widespread_runner_500s_still_pause_after_five_requests(self):
        self.payloads[api.races_path(DAY, "H")] = [
            {"race": dict(RACES[0]["race"], startNumber=str(n))} for n in range(1, 7)]
        self.run_worker(max_requests=2)
        for _ in range(5):
            self.assertEqual(self.run_worker(fetch=lambda _: api.Response(500)), "retry")
            self.clock.now = store.status(self.db)["control"]["paused_until"]
        self.assertEqual(self.run_worker(), "paused")
        self.assertEqual(self.db.execute("SELECT count(DISTINCT path) FROM requests WHERE status=500").fetchone()[0], 5)
        self.assertEqual(store.status(self.db)["jobs"], {"done": 2, "pending": 6})

    def test_runner_500_without_a_healthy_peer_still_stops_collection(self):
        self.run_worker(max_requests=2)
        for _ in range(5):
            self.assertEqual(self.run_worker(fetch=lambda _: api.Response(500)), "retry")
            self.clock.now = store.status(self.db)["control"]["paused_until"]
        self.assertEqual(self.run_worker(), "paused")
        self.assertEqual(store.status(self.db)["jobs"], {"done": 2, "pending": 1})

    def test_service_cooldown_blocks_other_jobs_after_restart(self):
        for header in ('120', 'Thu, 23 Oct 2025 00:02:00 GMT'):
            with self.subTest(header=header):
                with self.db:
                    store.enqueue(self.db, api.calendar_path('2025-10-21'), 'calendar', {'date': '2025-10-21'})
                started = self.clock()
                self.assertEqual(self.run_worker(fetch=lambda _: api.Response(503, headers={'retry-after': header})), 'retry')
                self.db.close()
                self.db = store.connect(self.path)
                reserved = self.db.execute('SELECT count(*) FROM requests').fetchone()[0]
                self.clock.now += 119
                self.assertEqual(self.run_worker(), 'retry')
                self.assertEqual(self.db.execute('SELECT count(*) FROM requests').fetchone()[0], reserved)
                self.assertEqual(self.calls, [])
                self.clock.now = started + 120
                self.assertEqual(self.run_worker(max_requests=1), 'limit')
                self.assertEqual(len(self.calls), 1)
                # A fresh fixture for the alternative header form.
                with self.db:
                    self.db.execute('DELETE FROM requests')
                    self.db.execute('DELETE FROM jobs')
                    self.db.execute('UPDATE control SET last_request_at=0,paused_until=0,consecutive_failures=0')
                self.clock = Clock()
                self.calls.clear()
                self.seed()

    def test_transient_backoff_is_service_wide_without_retry_after(self):
        with self.db:
            store.enqueue(self.db, api.calendar_path('2025-10-21'), 'calendar', {'date': '2025-10-21'})
        self.assertEqual(self.run_worker(fetch=lambda _: api.Response(0)), 'retry')
        self.clock.now += 59
        self.assertEqual(self.run_worker(), 'retry')
        self.assertEqual(self.calls, [])

    def test_semantic_type_drift_is_rejected(self):
        context = {'date': DAY, 'track': 'H', 'number': '1'}
        for change in ({'absent': 'false'}, {'absent': 0}, {'absent': None},
                       {'monte': 'false'}, {'programNumber': True}, {'programNumber': 1.5},
                       {'programNumber': ''}, {'startNumber': True}, {'horseId': False}):
            with self.subTest(change=change), self.assertRaises(api.SchemaError):
                api.normalize('runners', [{**RUNNERS[0], **change}], context)
        missing_absent = {k:v for k,v in RUNNERS[0].items() if k != 'absent'}
        with self.assertRaises(api.SchemaError):
            api.normalize('runners', [missing_absent], context)
        for key in ('canceled', 'hasPublishedResults'):
            event = {**CALENDAR[0]['events'][0], key: 'false'}
            with self.subTest(key=key), self.assertRaises(api.SchemaError):
                api.normalize('calendar', [{'raceDate': DAY, 'events': [event]}], {'date': DAY})
        # Optional booleans can be absent, but a supplied value must be boolean.
        clean = api.normalize('runners', [dict(RUNNERS[0], programNumber=7, placing='1=')], context)
        self.assertEqual((clean[0]['programNumber'], clean[0]['placing']), ('7', '1='))

    def test_bad_scratch_refresh_pauses_and_preserves_previous_field(self):
        self.run_worker()
        before = [tuple(r) for r in self.db.execute('SELECT data FROM entries')]
        snapshots = self.db.execute('SELECT count(*) FROM snapshots').fetchone()[0]
        self.seed(refresh=True)
        self.payloads[api.runners_path(DAY, 'H', '1')] = [dict(RUNNERS[0], absent='false')]
        self.assertEqual(self.run_worker(), 'paused')
        self.assertEqual([tuple(r) for r in self.db.execute('SELECT data FROM entries')], before)
        self.assertEqual(self.db.execute('SELECT count(*) FROM snapshots').fetchone()[0], snapshots)
        self.assertEqual(self.db.execute('SELECT outcome FROM requests ORDER BY id DESC LIMIT 1').fetchone()[0], 'schema_error')

    def test_schema_change_does_not_erase_previous_data(self):
        self.run_worker()
        self.seed(refresh=True)
        self.payloads[api.runners_path(DAY, "H", "1")] = {"error": "not a field"}
        self.assertEqual(self.run_worker(), "paused")
        self.assertEqual(self.db.execute("SELECT count(*) FROM entries").fetchone()[0], 1)
        self.assertEqual(store.status(self.db)["jobs"]["failed"], 1)

    def test_mid_response_invalid_record_is_atomic(self):
        broken = copy.deepcopy(RUNNERS)
        broken.append(dict(RUNNERS[0], horseId="invalid", programNumber="8"))
        self.payloads[api.runners_path(DAY, "H", "1")] = broken
        self.assertEqual(self.run_worker(), "paused")
        self.assertEqual(self.db.execute("SELECT count(*) FROM entries").fetchone()[0], 0)
        self.assertEqual(self.db.execute("SELECT count(*) FROM horses").fetchone()[0], 0)

    def test_interrupted_request_remains_pending_and_counts_against_budget(self):
        def interrupted(_):
            raise KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.run_worker(fetch=interrupted)
        self.assertEqual(self.db.execute("SELECT status FROM jobs").fetchone()[0], "pending")
        self.assertEqual(self.run_worker(daily_budget=1), "budget")

    def test_manual_pause_while_waiting_sends_nothing_more(self):
        self.run_worker(max_requests=1)
        def stop(delay):
            self.clock.sleep(delay)
            with self.db:
                collector.pause(self.db, "Provider requested a stop")
        self.assertEqual(self.run_worker(sleep=stop), "paused")
        self.assertEqual(len(self.calls), 1)

    def test_worker_lock_prevents_second_worker(self):
        with collector.worker_lock(self.path):
            with self.assertRaises(RuntimeError):
                with collector.worker_lock(self.path):
                    pass
        with collector.worker_lock(self.path):
            pass

    def test_cli_seed_is_offline_and_rejects_reversed_dates(self):
        with redirect_stdout(io.StringIO()):
            self.assertEqual(main(["--db", str(self.path), "seed", "--from", DAY, "--to", DAY]), 0)
        with redirect_stderr(io.StringIO()):
            self.assertEqual(main(["--db", str(self.path), "seed", "--from", DAY, "--to", "2025-10-21"]), 2)
        self.assertEqual(self.db.execute("SELECT count(*) FROM requests").fetchone()[0], 0)

    def test_cli_local_reads_and_resume_respects_server_cooldown(self):
        self.run_worker()
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertEqual(main(["--db", str(self.path), "race", "--date", DAY, "--track", "H", "--number", "1"]), 0)
        self.assertEqual(json.loads(output.getvalue())["entries"][0]["data"]["horseId"], HORSE_ID)
        with self.db:
            collector.pause(self.db, "HTTP 429", 9999999999)
        with redirect_stderr(io.StringIO()):
            self.assertEqual(main(["--db", str(self.path), "resume"]), 2)
        self.assertIsNotNone(self.db.execute("SELECT paused_reason FROM control").fetchone()[0])

    def test_html_error_with_status_200_pauses_without_archiving(self):
        html = api.Response(200, b"<html>Access limited</html>", {"content-type": "text/html"})
        self.assertEqual(self.run_worker(fetch=lambda _: html), "paused")
        self.assertEqual(self.db.execute("SELECT count(*) FROM snapshots").fetchone()[0], 0)

    def test_missing_endpoint_is_failed_not_an_empty_success(self):
        self.assertEqual(self.run_worker(fetch=lambda _: api.Response(404)), "failed")
        self.assertEqual(store.status(self.db)["jobs"], {"failed": 1})
        self.assertEqual(self.db.execute("SELECT count(*) FROM snapshots").fetchone()[0], 0)

    def test_incomplete_http_transfer_is_a_transient_transport_failure(self):
        with patch("hippos_analyst.api.build_opener") as opener:
            opener.return_value.open.side_effect = IncompleteRead(b"partial")
            self.assertEqual(api.fetch(api.calendar_path(DAY)).status, 0)

    def test_http_error_preserves_retry_delay_and_closes_response(self):
        body = io.BytesIO(b"not archived")
        error = HTTPError(api.BASE_URL, 429, "Limited", {"Retry-After": "120"}, body)
        with patch("hippos_analyst.api.build_opener") as opener:
            opener.return_value.open.side_effect = error
            result = api.fetch(api.calendar_path(DAY))
        self.assertEqual(result.status, 429)
        self.assertEqual(result.headers["retry-after"], "120")
        self.assertEqual(result.body, b"")
        self.assertTrue(body.closed)

    def test_cli_emits_finnish_text_as_utf8_in_pipes(self):
        calendar = copy.deepcopy(CALENDAR)
        calendar[0]["events"][0]["name"] = "Tähtihevosen lähtö"
        self.payloads[api.calendar_path(DAY)] = calendar
        self.run_worker(max_requests=1)
        result = subprocess.run([sys.executable, "-m", "hippos_analyst", "--db", str(self.path),
                                 "calendar", "--from", DAY, "--to", DAY], capture_output=True, check=True)
        self.assertEqual(json.loads(result.stdout.decode("utf-8"))[0]["name"], "Tähtihevosen lähtö")

    def test_fetch_rejects_unrelated_endpoints_before_network_access(self):
        with patch("hippos_analyst.api.build_opener") as opener:
            for path in ("https://example.com/", "/person/123", "/race/../../private", "/race/2025-10-22/H/start/1?extra=1"):
                with self.assertRaises(ValueError):
                    api.fetch(path)
            opener.assert_not_called()

    def test_retains_tied_placings_and_disqualification_codes(self):
        records = [dict(RUNNERS[0], programNumber=str(i), horseId=str(i), placing=placing)
                   for i, placing in enumerate(["1", "1", "hll"], 1)]
        cleaned = api.normalize("runners", records, {"date": DAY, "track": "H", "number": "1"})
        self.assertEqual([r["placing"] for r in cleaned], ["1", "1", "hll"])

    def test_foreign_meetings_are_not_queued(self):
        self.payloads[api.calendar_path(DAY)] = [{"raceDate": DAY, "events": [dict(CALENDAR[0]["events"][0], finnishTrack=False)]}]
        self.run_worker()
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.db.execute("SELECT count(*) FROM meetings").fetchone()[0], 0)

    def test_http_date_retry_after_and_invalid_value(self):
        self.assertEqual(collector.retry_after({"retry-after": "Thu, 23 Oct 2025 00:02:00 GMT"}, self.clock()), self.clock() + 120)
        self.assertEqual(collector.retry_after({"retry-after": "invalid"}, self.clock()), self.clock())

    def test_mismatched_race_and_duplicate_program_number_are_rejected(self):
        context = {"date": DAY, "track": "H", "number": "1"}
        for records in ([dict(RUNNERS[0], trackCode="T")], RUNNERS + RUNNERS):
            with self.assertRaises(api.SchemaError):
                api.normalize("runners", records, context)

    def test_identical_scratches_are_counted_once_but_conflicts_fail(self):
        context = {"date": DAY, "track": "H", "number": "1"}
        scratched = dict(RUNNERS[0], absent=True, placing="0")
        self.assertEqual(api.normalize("runners", [scratched, scratched], context),
                         api.normalize("runners", [scratched], context))
        for conflict in (dict(scratched, horseId="2"), dict(scratched, placing="1"), RUNNERS[0]):
            with self.assertRaisesRegex(api.SchemaError, "Duplicate participant"):
                api.normalize("runners", [scratched, conflict], context)


if __name__ == "__main__":
    unittest.main()
