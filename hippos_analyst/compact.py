"""Offline conversion of a stopped Hippos archive into a new directory."""
import argparse
from contextlib import closing
import hashlib
from itertools import groupby, islice, zip_longest
import json
from pathlib import Path
import shutil
import sqlite3
from tempfile import TemporaryDirectory
from uuid import uuid4

from . import api, backup, packing, prediction_store, store


def require(ok, message):
    if not ok:
        raise ValueError(message)


def offline_files(path):
    files = [path, prediction_store.path_for(path)]
    result = {}
    for file in files:
        for suffix in ('-wal', '-journal'):
            journal = Path(str(file) + suffix)
            require(not journal.exists() or not journal.stat().st_size,
                    'Close all writers and checkpoint the databases before converting.')
        if file.exists():
            stat = file.stat()
            result[file] = (stat.st_size, stat.st_mtime_ns, stat.st_ino)
    require(path in result and path != files[1], 'Choose the main archive file.')
    return result


def schema(db):
    result = {}
    for name, in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"):
        require(name.isidentifier(), 'Unexpected table name')
        columns = list(db.execute(f'PRAGMA table_info({name})'))
        names = [c[1] for c in columns]
        require(all(c.isidentifier() for c in names), 'Unexpected column name')
        keys = [c[1] for c in sorted(columns, key=lambda c: c[5]) if c[5]]
        if name == 'entries':
            names.insert(0, 'rowid')
            keys = ['rowid']
        if name == 'snapshots':
            keys = ['path', 'sha256']
        if name == 'predictions':
            keys = ['date', 'track', 'number', 'id DESC']
        result[name] = (','.join(names), ','.join(keys))
    return result


def pack_bodies(target, name, columns, rows):
    # Avoid a large transient raw payload table in the destination.
    fields = columns.split(',')
    body = fields.index('body')
    size = 8 if name == 'snapshots' else 16
    placeholders = ','.join('?' for _ in fields)
    while batch := list(islice(rows, size)):
        runners = name == 'snapshots' and all('/start/' in r[1] for r in batch)
        payload = packing.encode_block([r[body] for r in batch], runners)
        block = target.execute('INSERT INTO blocks(payload) VALUES(?)', (payload,)).lastrowid
        if name == 'predictions':
            for i, row in enumerate(batch):
                packing.insert_prediction(target, (*row[:body], str(i)), block)
        else:
            target.executemany(f'INSERT INTO snapshot_rows({columns},block_id) VALUES({placeholders},?)',
                               ((*r[:body], str(i), *r[body+1:], block) for i, r in enumerate(batch)))


def pack_races(source, target, rows):
    for key, group in groupby(rows, lambda r: r[:2]):
        head = source.execute("""SELECT s.id,s.body FROM requests q JOIN snapshots s ON s.id=q.snapshot_id
            WHERE q.path=? AND q.outcome='ok' ORDER BY q.id DESC LIMIT 1""", (api.races_path(*key),)).fetchone()
        positions = {store.encode(r): i for i, r in enumerate(json.loads(head[1]))} if head else {}
        for row in group:
            # Previously listed races can be absent from today's list. Keep their original text.
            if row[6] in positions:
                values = (*row[:6], positions[row[6]], row[7], head[0])
            else:
                values = (*row, None)
            target.execute('INSERT INTO race_rows VALUES(?,?,?,?,?,?,?,?,?,?)',
                           (*values, json.loads(row[6]).get('plannedTime')))


def pack_entries(source, target):
    rows = source.execute("""SELECT date,track,race_number,program_number,rowid FROM entries
                             ORDER BY date,track,race_number,program_number""")
    for key, group in groupby(rows, lambda r: r[:3]):
        head = source.execute("""SELECT s.id,s.body,q.finished_at FROM requests q
            JOIN snapshots s ON s.id=q.snapshot_id WHERE q.path=? AND q.outcome='ok'
            ORDER BY q.id DESC LIMIT 1""", (api.runners_path(*key),)).fetchone()
        require(head is not None, 'A current field has no source snapshot.')
        sid, body, observed = head
        packing.save_field(target, key, sid, json.loads(body), observed, {r[3]: r[4] for r in group})


def verify(source, target, tables):
    require(target.execute('PRAGMA integrity_check').fetchone()[0] == 'ok', 'Integrity check failed')
    require(target.execute('PRAGMA foreign_key_check').fetchone() is None, 'Foreign key check failed')
    for name, (columns, order) in tables.items():
        sql = f'SELECT {columns} FROM {name} ORDER BY {order}'
        for a, b in zip_longest(source.execute(sql), target.execute(sql)):
            require(a == b, f'Conversion changed {name}')
            if name == 'snapshots':
                _, _, digest, _, body, parser = a
                raw = body if parser == 1 else f'{parser}:{body}'
                require(hashlib.sha256(raw.encode()).hexdigest() == digest, 'Snapshot digest mismatch')


def convert(source, target, pack, predictions, generation):
    source.row_factory = target.row_factory = None
    require(packing.enabled(source) != pack, 'Choose the opposite conversion direction.')
    if predictions and 'fieldnet' in schema(source):
        target.execute(prediction_store.FIELDNET_SCHEMA)
    if predictions and 'cat5' in schema(source):
        target.execute(prediction_store.CAT5_SCHEMA)
    tables = schema(target)
    if pack:
        require(schema(source) == tables, 'Unexpected source schema. Use the matching application version.')
        packing.install(target, generation, predictions=predictions)
    else:
        replaced = {'predictions'} if predictions else {'entries', 'races', 'snapshots', 'leaderboard_days'}
        physical = ({'prediction_rows', 'prediction_keys'} if predictions else
                    {'runners', 'fields', 'actors', 'race_rows', 'snapshot_rows', 'scores'})
        expected = (tables.keys() - replaced) | physical | {'blocks', 'storage_pair'}
        require(schema(source).keys() == expected, 'Unexpected compact tables. Use the matching application version.')
    target.execute('PRAGMA foreign_keys=OFF')
    target.execute('PRAGMA journal_mode=DELETE')
    with target:
        for name, (columns, order) in tables.items():
            if pack and name == 'entries':
                continue
            rows = source.execute(f'SELECT {columns} FROM {name} ORDER BY {order}')
            if pack and name in ('snapshots', 'predictions'):
                pack_bodies(target, name, columns, rows)
            elif pack and name == 'races':
                pack_races(source, target, rows)
            elif pack and name == 'leaderboard_days':
                packing.save_scores(target, rows)
            else:
                target.execute(f'DELETE FROM {name}')
                placeholders = ','.join('?' for _ in columns.split(','))
                target.executemany(f'INSERT INTO {name}({columns}) VALUES({placeholders})', rows)
        if pack and not predictions:
            pack_entries(source, target)
    target.execute('PRAGMA foreign_keys=ON')
    verify(source, target, tables)


def migrate(database, output, *, pack, model=None):
    """Publish a verified pair together. The original, including its sidecars, stays untouched."""
    database = Path(database).resolve()
    output = Path(output).absolute()
    require(not output.exists() and not output.is_symlink(), 'Choose a new output directory.')
    original = offline_files(database)
    with TemporaryDirectory(prefix='.hippos-convert-', dir=output.parent) as tmp:
        staging = Path(tmp)
        ready = staging / 'ready'
        ready.mkdir()
        for path in original:
            shutil.copyfile(path, staging / path.name)
        require(offline_files(database) == original, 'The source changed during copying.')
        source = staging / database.name
        target = ready / database.name
        with closing(sqlite3.connect(source)) as db:
            require(db.execute('PRAGMA user_version').fetchone()[0] == (1 if pack else 2),
                    'Choose a Hippos archive in the expected format.')
            require(db.execute("SELECT 1 FROM sqlite_master WHERE name='requests'").fetchone(),
                    'Choose a Hippos archive.')
        prediction_store.check_pair(source)
        generation = uuid4().hex
        # Build the sibling first so a compact archive never needs an implicit
        # empty prediction store, even while converting.
        for connect in (prediction_store.connect, store.connect):
            with closing(connect(source)) as src, closing(connect(target)) as dst:
                convert(src, dst, pack, connect is prediction_store.connect, generation)
        prediction_store.check_pair(target)
        if model is not None:
            destination = ready / 'models' / model.name
            destination.mkdir(parents=True)
            for name in ('model.cbm', 'report.json'):
                shutil.copyfile(model / name, destination / name)
                require(backup.digest(model / name) == backup.digest(destination / name), 'Model changed during copy')
            backup.check_model(destination, prediction_store.path_for(target))
        require(offline_files(database) == original, 'The source changed during conversion.')
        require(not output.exists(), 'Choose a new output directory.')
        ready.rename(output)
    return output / database.name


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('pack', 'unpack'))
    parser.add_argument('--db', type=Path, required=True, help='Stopped main archive')
    parser.add_argument('--output', type=Path, required=True, help='New directory for the verified copy')
    parser.add_argument('--model', type=Path, help='Include the selected model and report')
    args = parser.parse_args()
    print(migrate(args.db, args.output, pack=args.action == 'pack', model=args.model))


if __name__ == '__main__':
    main()
