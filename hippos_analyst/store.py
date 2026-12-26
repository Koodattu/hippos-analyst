"""SQLite queue, minimized response snapshots and current racing records."""

import hashlib
import json
import sqlite3
from pathlib import Path

from . import directory_index, packing, report_index
from .api import races_path, runners_path, profile_path, horse_id

# Persisted in jobs.last_error. All other failed jobs remain blocking.
ISOLATED_RUNNER_ERROR = "HTTP 500 (isolated race, manual retry required)"
ISOLATED_DUPLICATE_ERROR = "Duplicate participant number (isolated race, manual retry required)"
ISOLATED_RUNNER_ERRORS = (ISOLATED_RUNNER_ERROR, ISOLATED_DUPLICATE_ERROR)


def isolated_runner(job):
    return (job['status'] == 'failed' and job['kind'] == 'runners'
            and job['last_error'] in ISOLATED_RUNNER_ERRORS)


def has_blocking_failure(db):
    return any(not isolated_runner(job) for job in db.execute(
        "SELECT status,kind,last_error FROM jobs WHERE status='failed'"))


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def connect(path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=10)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    db.execute("PRAGMA journal_mode = WAL")
    version = db.execute("PRAGMA user_version").fetchone()[0]
    if version == 2:
        packing.register(db)
        db.execute("CREATE INDEX IF NOT EXISTS requests_path_success ON requests(path,id DESC) WHERE outcome='ok'")
        directory_index.initialize(db)
        report_index.initialize(db)
        return db
    if version not in (0, 1):
        db.close()
        raise ValueError(f"Unsupported database version: {version}")
    db.executescript("""
        CREATE TABLE IF NOT EXISTS control (
            id INTEGER PRIMARY KEY CHECK(id = 1),
            paused_reason TEXT, paused_until REAL NOT NULL DEFAULT 0,
            last_request_at REAL NOT NULL DEFAULT 0,
            consecutive_failures INTEGER NOT NULL DEFAULT 0
        );
        INSERT OR IGNORE INTO control(id) VALUES (1);
        CREATE TABLE IF NOT EXISTS jobs (
            path TEXT PRIMARY KEY, kind TEXT NOT NULL, context TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','done','failed')),
            priority INTEGER NOT NULL DEFAULT 100, attempts INTEGER NOT NULL DEFAULT 0,
            next_attempt REAL NOT NULL DEFAULT 0, last_error TEXT, last_success REAL
        );
        CREATE INDEX IF NOT EXISTS jobs_due ON jobs(status, next_attempt, priority);
        CREATE INDEX IF NOT EXISTS jobs_calendar_date ON jobs(json_extract(context,'$.date')) WHERE kind='calendar';
        CREATE TABLE IF NOT EXISTS snapshots (
            id INTEGER PRIMARY KEY, path TEXT NOT NULL, sha256 TEXT NOT NULL,
            first_seen REAL NOT NULL, body TEXT NOT NULL, parser_version INTEGER NOT NULL DEFAULT 1,
            UNIQUE(path, sha256)
        );
        CREATE TABLE IF NOT EXISTS requests (
            id INTEGER PRIMARY KEY, path TEXT NOT NULL, started_at REAL NOT NULL,
            finished_at REAL, status INTEGER, outcome TEXT NOT NULL DEFAULT 'interrupted',
            snapshot_id INTEGER REFERENCES snapshots(id)
        );
        CREATE INDEX IF NOT EXISTS requests_time ON requests(started_at);
        CREATE INDEX IF NOT EXISTS requests_finished ON requests(finished_at) WHERE outcome='ok';
        CREATE INDEX IF NOT EXISTS requests_path_success ON requests(path, id DESC) WHERE outcome='ok';
        CREATE TABLE IF NOT EXISTS source_fields (
            kind TEXT NOT NULL, name TEXT NOT NULL, retained INTEGER NOT NULL,
            first_seen REAL NOT NULL, last_seen REAL NOT NULL, PRIMARY KEY(kind,name)
        );
        CREATE TABLE IF NOT EXISTS meetings (
            date TEXT NOT NULL, track TEXT NOT NULL, name TEXT, start_time TEXT, city TEXT,
            canceled INTEGER, data TEXT NOT NULL, fetched_at REAL NOT NULL,
            PRIMARY KEY(date, track)
        );
        CREATE TABLE IF NOT EXISTS calendar_tracks (
            date TEXT NOT NULL,track TEXT NOT NULL,start_time TEXT,label TEXT NOT NULL,
            PRIMARY KEY(date,track)
        ) WITHOUT ROWID;
        CREATE TABLE IF NOT EXISTS races (
            date TEXT NOT NULL, track TEXT NOT NULL, number TEXT NOT NULL,
            breed TEXT, start_form TEXT, distance TEXT, data TEXT NOT NULL, fetched_at REAL NOT NULL,
            PRIMARY KEY(date, track, number),
            FOREIGN KEY(date, track) REFERENCES meetings(date, track)
        );
        CREATE TABLE IF NOT EXISTS horses (
            id TEXT PRIMARY KEY, name TEXT NOT NULL, breed TEXT, country TEXT, fetched_at REAL NOT NULL
        );
        CREATE INDEX IF NOT EXISTS horses_name ON horses(name);
        CREATE TABLE IF NOT EXISTS entries (
            date TEXT NOT NULL, track TEXT NOT NULL, race_number TEXT NOT NULL,
            program_number TEXT NOT NULL, horse_id TEXT NOT NULL REFERENCES horses(id),
            placing TEXT, kilometer_time TEXT, prize TEXT, absent INTEGER,
            data TEXT NOT NULL, fetched_at REAL NOT NULL,
            PRIMARY KEY(date, track, race_number, program_number),
            FOREIGN KEY(date, track, race_number) REFERENCES races(date, track, number)
        );
        CREATE INDEX IF NOT EXISTS entries_horse ON entries(horse_id, date);
        CREATE TABLE IF NOT EXISTS toto_targets (
            date TEXT NOT NULL, track TEXT NOT NULL, number TEXT NOT NULL,
            card_id TEXT, race_id TEXT UNIQUE, scheduled_start REAL, race_status TEXT,
            match_status TEXT NOT NULL DEFAULT 'pending', runners TEXT, runners_at REAL,
            pool_id TEXT, note TEXT,
            PRIMARY KEY(date,track,number),
            FOREIGN KEY(date,track,number) REFERENCES races(date,track,number)
        );
        CREATE TABLE IF NOT EXISTS toto_observations (
            request_id INTEGER PRIMARY KEY REFERENCES requests(id),
            race_id TEXT NOT NULL REFERENCES toto_targets(race_id), pool_id TEXT NOT NULL,
            observed_at REAL NOT NULL, scheduled_start REAL NOT NULL,
            phase TEXT NOT NULL, body TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS toto_observations_race ON toto_observations(race_id,observed_at DESC);
        CREATE TABLE IF NOT EXISTS horse_profiles (
            horse_id TEXT PRIMARY KEY REFERENCES horses(id), data TEXT NOT NULL, fetched_at REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS horse_parties (
            horse_id TEXT NOT NULL REFERENCES horse_profiles(horse_id),
            role TEXT NOT NULL CHECK(role IN ('owner','breeder')), label TEXT NOT NULL,
            party_key TEXT NOT NULL, PRIMARY KEY(horse_id,role)
        );
        CREATE INDEX IF NOT EXISTS profiles_trainer ON horse_profiles(CAST(json_extract(data,'$.trainerId') AS TEXT));
        CREATE INDEX IF NOT EXISTS parties_lookup ON horse_parties(role,party_key,horse_id);
        CREATE TABLE IF NOT EXISTS horse_parents (
            horse_id TEXT NOT NULL REFERENCES horse_profiles(horse_id),
            role TEXT NOT NULL CHECK(role IN ('sire','dam')), parent_id TEXT REFERENCES horses(id),
            name TEXT, PRIMARY KEY(horse_id,role)
        );
        CREATE INDEX IF NOT EXISTS parents_lookup ON horse_parents(parent_id,horse_id);
        CREATE TABLE IF NOT EXISTS maintenance_state (
            name TEXT PRIMARY KEY, value TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS directory_hidden_races (
            date TEXT NOT NULL, track TEXT NOT NULL, number TEXT NOT NULL,
            PRIMARY KEY(date,track,number)
        ) WITHOUT ROWID;
        CREATE TABLE IF NOT EXISTS directory_activity (
            role TEXT NOT NULL, id TEXT NOT NULL, name TEXT, entries INTEGER NOT NULL, horses INTEGER,
            fetched_at REAL NOT NULL, last_entry TEXT NOT NULL, last_result TEXT, open_dates TEXT NOT NULL,
            PRIMARY KEY(role,id)
        ) WITHOUT ROWID;
        CREATE TABLE IF NOT EXISTS report_fields (
            date TEXT NOT NULL,track TEXT NOT NULL,number TEXT NOT NULL,fetched_at REAL NOT NULL,
            entry_count INTEGER NOT NULL,has_results INTEGER NOT NULL,competitive INTEGER NOT NULL,
            exclusion TEXT,PRIMARY KEY(date,track,number)
        ) WITHOUT ROWID;
        CREATE TABLE IF NOT EXISTS leaderboard_days (
            date TEXT NOT NULL,role TEXT NOT NULL,id TEXT NOT NULL,name TEXT,starts INTEGER NOT NULL,
            wins INTEGER NOT NULL,podiums INTEGER NOT NULL,money REAL,PRIMARY KEY(role,id,date)
        ) WITHOUT ROWID;
        CREATE INDEX IF NOT EXISTS leaderboard_date ON leaderboard_days(date);
        CREATE TABLE IF NOT EXISTS tracks (
            id TEXT PRIMARY KEY, hippos_code TEXT NOT NULL UNIQUE,
            data TEXT NOT NULL, fetched_at REAL
        );
        CREATE TABLE IF NOT EXISTS photo_assets (
            sha256 TEXT PRIMARY KEY, image BLOB NOT NULL,
            width INTEGER NOT NULL, height INTEGER NOT NULL, metadata TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS profile_photos (
            kind TEXT NOT NULL CHECK(kind IN ('horse','driver','trainer')), entity_id TEXT NOT NULL,
            asset_hash TEXT NOT NULL REFERENCES photo_assets(sha256),
            expected_name TEXT NOT NULL, identity_note TEXT NOT NULL,
            PRIMARY KEY(kind,entity_id)
        );
        PRAGMA user_version = 1;
    """)
    # Keep the name evidence covered while allowing a bounded newest-start lookup.
    # Replace each legacy index under the same name so older readers can keep using it.
    with db:
        db.execute("BEGIN IMMEDIATE")
        for role, fields in [('driver',('driverFirstName','driverLastName')), ('trainer',('trainerName',))]:
            name = f'entries_{role}_names'
            columns = list(db.execute(f'PRAGMA index_info({name})'))
            if len(columns)>1 and columns[1][2]=='date':
                continue
            db.execute(f'DROP INDEX IF EXISTS {name}')
            evidence = ','.join(f"nullif(json_extract(data,'$.{field}'),'')" for field in fields)
            db.execute(f"CREATE INDEX {name} ON entries(CAST(json_extract(data,'$.{role}Id') AS TEXT),date,{evidence})")
    from . import tracks
    tracks.initialize(db)
    with db:
        db.execute('BEGIN IMMEDIATE')
        latest = db.execute("SELECT coalesce(max(id),0) FROM requests WHERE outcome='ok' AND path GLOB '/race/search/*'").fetchone()[0]
        marker = db.execute("SELECT value FROM maintenance_state WHERE name='calendar_tracks'").fetchone()
        if marker is None or int(marker[0]) != latest:
            db.execute('DELETE FROM calendar_tracks')
            db.execute("""INSERT INTO calendar_tracks SELECT m.date,m.track,m.start_time,
                coalesce(nullif(json_extract(m.data,'$.formattedTrackName'),''),nullif(m.city,''),m.track)
                """ + directory_index.listed_meetings())
            db.execute("INSERT OR REPLACE INTO maintenance_state VALUES('calendar_tracks',?)", (str(latest),))
    directory_index.initialize(db)
    report_index.initialize(db)
    return db


def enqueue(db, path, kind, context, priority=100, refresh=False):
    cursor = db.execute(
        "INSERT OR IGNORE INTO jobs(path,kind,context,priority) VALUES(?,?,?,?)",
        (path, kind, encode(context), priority),
    )
    added = cursor.rowcount
    if refresh:
        added += db.execute(
            "UPDATE jobs SET status='pending',next_attempt=0,last_error=NULL,priority=?,context=? "
            "WHERE path=? AND status='done'", (priority, encode(context), path),
        ).rowcount
    # Failed jobs require deliberate diagnosis instead of silently being retried.
    return added


def enqueue_refresh(db, path, kind, context, priority, now, interval=86400):
    """Refresh stale successful jobs; preserve pending cooldowns and failed jobs."""
    context = {**context, 'refresh_after': interval}
    job = db.execute('SELECT status,last_success FROM jobs WHERE path=?', (path,)).fetchone()
    if job and job['status'] == 'pending':
        db.execute('UPDATE jobs SET context=?,priority=min(priority,?) WHERE path=?',
                   (encode(context), priority, path))
        return 0
    if job and (job['status'] == 'failed' or (job['last_success'] is not None and job['last_success'] > now-interval)):
        return 0
    return enqueue(db, path, kind, context, priority, True)


def save_response(db, job, records, request_id, now):
    """Called inside a transaction: archive, materialize and discover together."""
    body = encode(records)
    from .api import PARSER_VERSIONS
    version = PARSER_VERSIONS.get(job['kind'],1)
    # Separate parser generations even for empty fields; never relabel old evidence.
    digest = hashlib.sha256((body if version == 1 else str(version)+':'+body).encode("utf-8")).hexdigest()
    db.execute("INSERT OR IGNORE INTO snapshots(path,sha256,first_seen,body,parser_version) VALUES(?,?,?,?,?)",
               (job["path"], digest, now, body, version))
    compact = packing.enabled(db)
    if compact:
        packing.compact_recent(db)
    directory_index.catch_up(db)
    report_index.catch_up(db)
    snapshot_id = db.execute("SELECT id FROM snapshots WHERE path=? AND sha256=?",
                             (job["path"], digest)).fetchone()[0]
    context = json.loads(job["context"])
    if job['kind'].startswith('toto_'):
        from . import toto
        toto.save_response(db, job, records, request_id, now)
    day = context.get("date")
    changed_fields = []
    changed_report = False
    if job['kind'] in ('calendar','races','runners'):
        previous = db.execute("""SELECT snapshot_id FROM requests WHERE path=? AND outcome='ok'
                                 ORDER BY id DESC LIMIT 1""", (job['path'],)).fetchone()
        changed_report = not previous or previous[0] != snapshot_id
    def discover(path, kind, child_context):
        if context.get('refresh_after'):
            return enqueue_refresh(db, path, kind, child_context, job['priority'], now, context['refresh_after'])
        return enqueue(db, path, kind, child_context, job['priority'], True)
    for position, record in enumerate(records):
        data = encode(record)
        if job["kind"] == "calendar":
            track = record["trackCode"]
            from .tracks import observe
            observe(db, record, now)
            db.execute("""INSERT INTO meetings VALUES(?,?,?,?,?,?,?,?)
                ON CONFLICT(date,track) DO UPDATE SET name=excluded.name,start_time=excluded.start_time,
                city=excluded.city,canceled=excluded.canceled,data=excluded.data,fetched_at=excluded.fetched_at""",
                (day, track, record.get("name"), record.get("startTime"), record.get("trackCity"),
                 record.get("canceled"), data, now))
            discover(races_path(day, track), "races", {"date": day, "track": track})
        elif job["kind"] == "races":
            track, number = context["track"], record["startNumber"]
            row = (day, track, number, record.get("eventType"), record.get("startForm"),
                   record.get("baseDistance"))
            update = """ ON CONFLICT(date,track,number) DO UPDATE SET breed=excluded.breed,
                start_form=excluded.start_form,distance=excluded.distance,data=excluded.data,
                fetched_at=excluded.fetched_at"""
            if compact:
                db.execute("INSERT INTO race_rows VALUES(?,?,?,?,?,?,?,?,?,?)" + update +
                           ",list_id=excluded.list_id,planned_time=excluded.planned_time",
                           (*row, position, now, snapshot_id, record.get('plannedTime')))
            else:
                db.execute("INSERT INTO races VALUES(?,?,?,?,?,?,?,?)" + update, (*row, data, now))
            discover(runners_path(day, track, number), "runners",
                     {"date": day, "track": track, "number": number})
    if job['kind'] == 'calendar':
        db.execute('DELETE FROM calendar_tracks WHERE date=?', (day,))
        db.executemany('INSERT INTO calendar_tracks VALUES(?,?,?,?)',
                       ((day,r['trackCode'],r.get('startTime'),
                         r.get('formattedTrackName') or r.get('trackCity') or str(r['trackCode'])) for r in records))
        db.execute("UPDATE maintenance_state SET value=? WHERE name='calendar_tracks'", (str(request_id),))
    if job["kind"] == "runners":
        # A response is the entire current field. Historical versions remain in snapshots.
        key = (day, context["track"], context["number"])
        changed_fields = directory_index.field_ids(db, *key)
        if not compact:
            db.execute("DELETE FROM entries WHERE date=? AND track=? AND race_number=?", key)
        for record in records:
            db.execute("""INSERT INTO horses VALUES(?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET
                name=excluded.name,breed=excluded.breed,country=excluded.country,fetched_at=excluded.fetched_at""",
                (record["horseId"], record["horseName"], record.get("horseBreed"),
                 record.get("horseRegistrationCountry"), now))
            if not compact:
                db.execute("INSERT INTO entries VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                    (*key, record["programNumber"], record["horseId"], record.get("placing"),
                     record.get("kilometerTime"), record.get("price"), record.get("absent"), encode(record), now))
        if compact:
            packing.save_field(db, key, snapshot_id, records, now)
        new = not changed_fields
        if (new or not changed_report) and directory_index.merge_field(db, key, records, now, new=new):
            changed_fields = []
        else:
            changed_fields.extend(directory_index.field_ids(db, *key))
    if job['kind'] == 'profile':
        record = records[0]
        db.execute("""INSERT INTO horses VALUES(?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET
            name=excluded.name,breed=coalesce(excluded.breed,horses.breed),
            country=coalesce(excluded.country,horses.country),fetched_at=excluded.fetched_at""",
            (record['id'], record['name'], record.get('breedCode'), record.get('registrationCountry'), now))
        db.execute('INSERT INTO horse_profiles VALUES(?,?,?) ON CONFLICT(horse_id) DO UPDATE SET data=excluded.data,fetched_at=excluded.fetched_at',
                   (record['id'], encode(record), now))
        db.execute('DELETE FROM horse_parties WHERE horse_id=?', (record['id'],))
        for role in ('owner', 'breeder'):
            label = record.get(role + 'Name')
            if label:
                key = hashlib.sha256(label.encode('utf-8')).hexdigest()
                db.execute('INSERT INTO horse_parties VALUES(?,?,?,?)', (record['id'], role, label, key))
        db.execute('DELETE FROM horse_parents WHERE horse_id=?', (record['id'],))
        for role in ('sire', 'dam'):
            parent = record.get(role)
            if not parent:
                continue
            if parent['id']:
                db.execute('INSERT OR IGNORE INTO horses VALUES(?,?,NULL,NULL,?)', (parent['id'], parent['name'] or parent['id'], now))
            db.execute('INSERT INTO horse_parents VALUES(?,?,?,?)', (record['id'], role, parent['id'], parent['name']))
        discover_parents(db, record['id'], context.get('remaining', 0), job['priority'])
        photo = record.get('photo') or {}
        if photo.get('photoExist') and photo.get('photoUrl') and not db.execute(
                "SELECT 1 FROM profile_photos WHERE kind='horse' AND entity_id=?",(record['id'],)).fetchone():
            from .api import horse_photo_path
            enqueue(db,horse_photo_path(record['id'],photo['photoUrl']),'horse_photo',
                    {'id':record['id'],'name':record['name'],'lastModified':photo.get('lastModified')},job['priority'])
    db.execute("UPDATE requests SET outcome='ok',snapshot_id=?,finished_at=? WHERE id=?",
               (snapshot_id, now, request_id))
    if job['kind'] in ('calendar', 'races'):
        changed_fields = directory_index.reconcile_day(db, day)
    directory_index.refresh(db, changed_fields)
    if changed_report:
        report_index.refresh_day(db, day)
    elif job['kind'] == 'runners':
        db.execute("UPDATE report_fields SET fetched_at=? WHERE date=? AND track=? AND number=?", (now,*key))
    db.execute("UPDATE maintenance_state SET value=max(CAST(value AS INTEGER),?) WHERE name IN ('directory_index_v1','reports_v1')",
               (request_id,))
    db.execute("UPDATE jobs SET status='done',last_success=?,last_error=NULL,next_attempt=0 WHERE path=?",
               (now, job["path"]))
    db.execute("UPDATE control SET consecutive_failures=0 WHERE id=1")


def history_deferred_until(db):
    row = db.execute("SELECT value FROM maintenance_state WHERE name='history_deferred_until'").fetchone()
    return float(row[0]) if row else 0


def status(db, *, all_failed=False):
    from . import toto
    return {
        "toto": toto.coverage(db),
        "control": dict(db.execute("SELECT * FROM control").fetchone()),
        "history_deferred_until": history_deferred_until(db),
        "jobs": {row[0]: row[1] for row in db.execute("SELECT status,count(*) FROM jobs GROUP BY status")},
        "counts": {table: db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                   for table in ("meetings", "races", "entries", "horses", "snapshots", "requests", "horse_profiles", "horse_parties", "horse_parents")},
        "failed_jobs": [dict(row) for row in db.execute(
            "SELECT path,last_error,attempts,last_success FROM jobs WHERE status='failed' "
            "ORDER BY kind='runners' AND coalesce(last_error IN (?,?),0),path LIMIT ?",
            (*ISOLATED_RUNNER_ERRORS, -1 if all_failed else 20))],
    }


def enqueue_profile(db, value, remaining=2, priority=110, refresh=False):
    value = horse_id(value)
    if not 0 <= remaining <= 2:
        raise ValueError('Collect at most two ancestor generations per root')
    path = profile_path(value)
    added = enqueue(db, path, 'profile', {'id': value, 'remaining': remaining}, priority, refresh)
    existing = db.execute('SELECT context,status FROM jobs WHERE path=?', (path,)).fetchone()
    context = json.loads(existing['context'])
    if remaining > context.get('remaining', 0):
        context['remaining'] = remaining
        db.execute('UPDATE jobs SET context=? WHERE path=?', (encode(context), path))
    # Already collected ancestors can be reused without requesting their profile again.
    # Remaining depth strictly decreases, so shared ancestors and cycles terminate.
    if existing['status'] == 'done':
        added += discover_parents(db, value, remaining, priority)
    return added


def discover_parents(db, value, remaining, priority):
    if remaining <= 0:
        return 0
    return sum(enqueue_profile(db, row[0], remaining - 1, priority)
               for row in db.execute('SELECT parent_id FROM horse_parents WHERE horse_id=? AND parent_id IS NOT NULL', (value,)).fetchall())


def seed_profiles(db, limit=10, generations=2, priority=110):
    if not 1 <= limit <= 100 or not 0 <= generations <= 2:
        raise ValueError('Use 1–100 roots and 0–2 ancestor generations')
    # Only race participants seed new roots; ancestor stubs never grow an unbounded tree.
    if packing.enabled(db):
        # Drive the join from the date index. SQLite only sorts ties within
        # one day, and the first occurrence of each identity is its latest.
        roots = []
        for (day,) in db.execute('SELECT DISTINCT date FROM fields ORDER BY date DESC'):
            candidates = db.execute("""SELECT DISTINCT h.identity FROM fields f
                JOIN runners r ON r.field=f.id JOIN actors h ON h.id=r.horse
                WHERE f.date=? AND NOT EXISTS (SELECT 1 FROM jobs j WHERE j.path='/horse/'||h.identity)
                ORDER BY h.identity LIMIT ?""", (day, limit))
            for (identity,) in candidates:
                if identity not in roots:
                    roots.append(identity)
                if len(roots) == limit:
                    break
            if len(roots) == limit:
                break
    else:
        roots = [r[0] for r in db.execute("""SELECT e.horse_id FROM entries e
            WHERE NOT EXISTS (SELECT 1 FROM jobs j WHERE j.path='/horse/'||e.horse_id)
            GROUP BY e.horse_id ORDER BY max(e.date) DESC,e.horse_id LIMIT ?""", (limit,))]
    return sum(enqueue_profile(db, identity, generations, priority) for identity in roots)
