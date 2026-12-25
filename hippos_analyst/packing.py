"""Lossless SQLite payload blocks. Only complete blocks leave the recent row set."""
from functools import lru_cache
import json
import sqlite3
import zlib


def encode_block(rows, runners):
    if not runners:
        # A literal NUL cannot occur in JSON text, including escaped strings.
        return b'Z' + zlib.compress('\0'.join(rows).encode())
    from .store import encode
    # Store each ordered set of keys once. A missing key selects a different
    # shape, while explicit null remains a value. Decode only the requested field.
    shapes = {}
    fields = []
    for row in rows:
        fields.append(encode([[shapes.setdefault(tuple(entry), len(shapes)), *entry.values()]
                              for entry in json.loads(row)]))
    return b'R' + zlib.compress('\0'.join([encode(list(shapes)), *fields]).encode())


@lru_cache(maxsize=96)
def decode_block(blob):
    # Immutable bytes, never row IDs, key the cache across requests and rollbacks.
    if blob[:1] in (b'R', b'Z'):
        parts = zlib.decompress(blob[1:]).split(b'\0')
        if blob[:1] == b'R':
            return json.loads(parts[0]), parts[1:]
        return None, parts
    raise ValueError('Unknown archive block')


@lru_cache(maxsize=128)
def decode_field(blob, slot):
    shapes, fields = decode_block(blob)
    field = fields[slot]
    if shapes is not None:
        return [dict(zip(shapes[k], values, strict=True)) for k, *values in json.loads(field)]
    return field.decode()


def current_field(db, key):
    """Return one current race without serializing its rows through the SQL view."""
    body, blob = db.execute("""SELECT s.body,b.payload FROM fields f
        JOIN snapshot_rows s ON s.id=f.id LEFT JOIN blocks b ON b.id=s.block_id
        WHERE f.date=? AND f.track=? AND f.race_number=?""", key).fetchone()
    field = body if blob is None else decode_field(blob, int(body))
    return json.loads(field) if isinstance(field, str) else [entry.copy() for entry in field]


@lru_cache(maxsize=256)
def read_block(blob, slot, position):
    from .store import encode
    field = decode_field(blob, int(slot))
    if isinstance(field, str):
        if position is None:
            return field
        field = json.loads(field)
    return encode(field if position is None else field[position])


def register(db):
    db.create_function('read_block', 3, read_block, deterministic=True)
    return db


def readonly(path):
    return register(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=10))


def enabled(db):
    return db.execute('PRAGMA user_version').fetchone()[0] == 2


def version(db):
    """The latest successful observation. Commits with the data it describes."""
    return db.execute("SELECT max(id) FROM requests WHERE outcome='ok'").fetchone()[0]


def flush(db, table, rows):
    """Replace raw bodies by offsets pointing into one immutable block, atomically."""
    bodies = [r[1] for r in rows]
    runners = table == 'snapshot_rows' and all('/start/' in r[2] for r in rows)
    payload = encode_block(bodies, runners)
    if [read_block(payload, i, None) for i in range(len(rows))] != bodies:
        raise sqlite3.IntegrityError('Block failed lossless verification')
    block = db.execute('INSERT INTO blocks(payload) VALUES(?)', (payload,)).lastrowid
    db.executemany(f'UPDATE {table} SET block_id=?,body=? WHERE id=?',
                   ((block, str(i), r[0]) for i, r in enumerate(rows)))


def compact_recent(db, *, predictions=False):
    """Called under the inserting transaction. At most one small batch per write."""
    table, size, path = ('prediction_rows', 16, 'NULL') if predictions else ('snapshot_rows', 8, 'path')
    rows = db.execute(f'SELECT id,body,{path} FROM {table} WHERE block_id IS NULL ORDER BY id LIMIT ?',
                      (size,)).fetchall()
    if len(rows) == size:
        flush(db, table, rows)


def pair_id(db):
    if not enabled(db):
        return None
    row, = db.execute('SELECT generation FROM storage_pair')
    return row[0]


def install(db, generation, *, predictions=False):
    """Install only on an empty, private migration destination."""
    register(db)
    db.executescript("""
        CREATE TABLE blocks(id INTEGER PRIMARY KEY,payload BLOB NOT NULL);
        CREATE TABLE storage_pair(generation TEXT NOT NULL);
        PRAGMA user_version=2;
    """)
    db.executescript(PREDICTION_SCHEMA if predictions else ARCHIVE_SCHEMA)
    with db:
        db.execute('INSERT INTO storage_pair VALUES(?)', (generation,))


PREDICTION_SCHEMA = """
    DROP TABLE predictions;
    CREATE TABLE prediction_keys(
        id INTEGER PRIMARY KEY,model_id TEXT NOT NULL,date TEXT NOT NULL,track TEXT NOT NULL,
        number TEXT NOT NULL,mode TEXT NOT NULL,signature TEXT NOT NULL,
        UNIQUE(date,track,number,mode,model_id,signature));
    CREATE TABLE prediction_rows(
        id INTEGER PRIMARY KEY,field INTEGER NOT NULL REFERENCES prediction_keys(id),
        source_request INTEGER NOT NULL,created_at REAL NOT NULL,body TEXT NOT NULL,
        block_id INTEGER REFERENCES blocks(id),UNIQUE(field,source_request));
    CREATE INDEX recent ON prediction_rows(id) WHERE block_id IS NULL;
    CREATE INDEX predictions_race ON prediction_rows(field,id DESC);
    CREATE VIEW predictions AS
        SELECT r.id,k.model_id,k.date,k.track,k.number,k.mode,k.signature,r.source_request,r.created_at,
            CASE WHEN r.block_id IS NULL THEN r.body
                 ELSE read_block((SELECT payload FROM blocks WHERE id=r.block_id),r.body,NULL) END AS body
        FROM prediction_rows r JOIN prediction_keys k ON k.id=r.field;
"""


def insert_prediction(db, row, block=None):
    rowid, model, date, track, number, mode, signature, request, created, body = row
    key = (model, date, track, number, mode, signature)
    db.execute('INSERT OR IGNORE INTO prediction_keys VALUES(NULL,?,?,?,?,?,?)', key)
    db.execute("""INSERT OR IGNORE INTO prediction_rows
        SELECT ?,id,?,?,?,? FROM prediction_keys
        WHERE (model_id,date,track,number,mode,signature)=(?,?,?,?,?,?)""",
        (rowid, request, created, body, block, *key))


# A field owns the current membership and observation time. Source snapshots are immutable.
# Dictionary keys distinguish spelling changes for the same public identity.
ARCHIVE_SCHEMA = """
    ALTER TABLE snapshots RENAME TO snapshot_rows;
    ALTER TABLE snapshot_rows ADD COLUMN block_id INTEGER REFERENCES blocks(id);
    CREATE INDEX recent ON snapshot_rows(id) WHERE block_id IS NULL;
    CREATE VIEW snapshots AS SELECT id,path,sha256,first_seen,
        CASE WHEN block_id IS NULL THEN body
             ELSE read_block((SELECT payload FROM blocks WHERE id=block_id),body,NULL) END AS body,
        parser_version FROM snapshot_rows;
    CREATE TRIGGER add_snapshot INSTEAD OF INSERT ON snapshots BEGIN
        INSERT INTO snapshot_rows(path,sha256,first_seen,body,parser_version)
        VALUES(NEW.path,NEW.sha256,NEW.first_seen,NEW.body,NEW.parser_version);
    END;
    ALTER TABLE races RENAME TO race_rows;
    ALTER TABLE race_rows ADD COLUMN list_id INTEGER REFERENCES snapshot_rows(id);
    ALTER TABLE race_rows ADD COLUMN planned_time TEXT;
    CREATE VIEW races AS
        SELECT r.date,r.track,r.number,r.breed,r.start_form,r.distance,
            CASE WHEN r.list_id IS NULL THEN r.data
                 ELSE json_extract((SELECT body FROM snapshots WHERE id=r.list_id),'$['||r.data||']') END AS data,
            r.fetched_at FROM race_rows r;
    DROP TABLE leaderboard_days;
    CREATE TABLE scores(
        role INTEGER,day INTEGER,subject INTEGER REFERENCES actors(id),label INTEGER REFERENCES actors(id),
        starts INTEGER NOT NULL,wins INTEGER NOT NULL,podiums INTEGER NOT NULL,money REAL,
        PRIMARY KEY(role,day,subject)) WITHOUT ROWID;
    CREATE VIEW leaderboard_days AS
        SELECT printf('%04d-%02d-%02d',day/10000,day/100%100,day%100) AS date,
            CASE role WHEN 0 THEN 'horse' WHEN 1 THEN 'driver' ELSE 'trainer' END AS role,
            a.identity AS id,l.identity AS name,starts,wins,podiums,money
        FROM scores s JOIN actors a ON a.id=s.subject LEFT JOIN actors l ON l.id=s.label;
    DROP TABLE entries;
    CREATE TABLE fields(
        id INTEGER PRIMARY KEY REFERENCES snapshot_rows(id),date TEXT NOT NULL,track TEXT NOT NULL,
        race_number TEXT NOT NULL,fetched_at REAL NOT NULL,UNIQUE(date,track,race_number),
        FOREIGN KEY(date,track,race_number) REFERENCES race_rows(date,track,number));
    CREATE TABLE actors(
        id INTEGER PRIMARY KEY,identity TEXT NOT NULL,evidence TEXT NOT NULL,UNIQUE(identity,evidence));
    CREATE TABLE runners(
        id INTEGER PRIMARY KEY,field INTEGER NOT NULL REFERENCES fields(id) ON DELETE CASCADE,
        pos INTEGER NOT NULL,horse INTEGER NOT NULL REFERENCES actors(id),
        driver INTEGER NOT NULL REFERENCES actors(id),trainer INTEGER NOT NULL REFERENCES actors(id),
        program TEXT NOT NULL,placing TEXT,km TEXT,prize TEXT,absent INTEGER,dq TEXT,
        UNIQUE(field,program));
    CREATE INDEX by_horse ON runners(horse);
    CREATE INDEX by_driver ON runners(driver);
    CREATE INDEX by_trainer ON runners(trainer);
    CREATE VIEW entries AS
        SELECT f.date,f.track,f.race_number,r.program AS program_number,h.identity AS horse_id,
            r.placing,r.km AS kilometer_time,r.prize,r.absent,
            CASE WHEN s.block_id IS NULL THEN json_extract(s.body,'$['||r.pos||']')
                 ELSE read_block((SELECT payload FROM blocks WHERE id=s.block_id),s.body,r.pos) END AS data,
            f.fetched_at,r.id AS rowid,d.identity AS driver_id,t.identity AS trainer_id,r.dq,
            json_extract(d.evidence,'$[2]') AS driver_label,json_extract(t.evidence,'$[0]') AS trainer_label
        FROM runners r JOIN fields f ON f.id=r.field JOIN snapshot_rows s ON s.id=f.id
        JOIN actors h ON h.id=r.horse JOIN actors d ON d.id=r.driver JOIN actors t ON t.id=r.trainer;
"""


def actor(db, identity, evidence):
    key = ('' if identity is None else str(identity), json.dumps(evidence, ensure_ascii=False))
    db.execute('INSERT OR IGNORE INTO actors(identity,evidence) VALUES(?,?)', key)
    return db.execute('SELECT id FROM actors WHERE identity=? AND evidence=?', key).fetchone()[0]


ROLES = ('horse', 'driver', 'trainer')


def save_scores(db, rows):
    def values():
        for day, role, identity, name, starts, wins, podiums, money in rows:
            yield (ROLES.index(role), int(day.replace('-', '')), actor(db, identity, None),
                   actor(db, name, None) if name is not None else None, starts, wins, podiums, money)
    db.executemany('INSERT INTO scores VALUES(?,?,?,?,?,?,?,?)', values())


def save_field(db, key, sid, records, now, rowids=None):
    db.execute('DELETE FROM fields WHERE (date,track,race_number)=(?,?,?)', key)
    if records:
        db.execute('INSERT INTO fields VALUES(?,?,?,?,?)', (sid, *key, now))
    for pos, r in enumerate(records):
        horse = actor(db, r['horseId'], None)
        driver = actor(db, r.get('driverId'), [r.get('driverFirstName'), r.get('driverLastName'), r.get('driverName')])
        trainer = actor(db, r.get('trainerId'), [r.get('trainerName')])
        program = str(r['programNumber'])
        rowid = None if rowids is None else rowids[program]
        db.execute('INSERT INTO runners VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
                   (rowid, sid, pos, horse, driver, trainer, program, r.get('placing'), r.get('kilometerTime'),
                    r.get('price'), r.get('absent'), r.get('disqualifiedCode')))


def identity(db, role, prefix=''):
    if role == 'horse' or enabled(db):
        return prefix + role + '_id'
    return f"CAST(json_extract({prefix}data,'$.{role}Id') AS TEXT)"


def public_entry(row):
    # Keep the original API projection even for SQL paths using e.*.
    for name in ('rowid', 'driver_id', 'trainer_id', 'dq', 'driver_label', 'trainer_label'):
        row.pop(name, None)
    return row
