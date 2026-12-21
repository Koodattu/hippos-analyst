"""Separate, immutable prediction records; safe to read without CatBoost installed."""

import json
import sqlite3
import time
from contextlib import closing
from pathlib import Path

from . import packing, rolling
from .prediction_features import signature, scheduled_at, result_reason, discipline


FIELDNET_SCHEMA = """CREATE TABLE fieldnet (
    id INTEGER PRIMARY KEY CHECK(id=1), manifest TEXT NOT NULL, weights BLOB NOT NULL,
    history BLOB NOT NULL, decision TEXT, refreshed REAL NOT NULL)"""


def path_for(database):
    return Path(database).with_suffix('.predictions.sqlite3')


def check_pair(database):
    database = Path(database)
    if not database.exists():
        return
    with closing(packing.readonly(database)) as archive:
        if archive.execute('PRAGMA user_version').fetchone()[0] not in (1, 2):
            raise ValueError('Unsupported archive version')
        generation = packing.pair_id(archive)
    sibling = path_for(database)
    other = None
    if sibling.exists():
        with closing(packing.readonly(sibling)) as db:
            if db.execute('PRAGMA user_version').fetchone()[0] not in (0, 2):
                raise ValueError('Unsupported prediction version')
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='models'").fetchone():
                raise ValueError('Invalid prediction database')
            other = packing.pair_id(db)
    if generation != other:
        raise ValueError('Missing or mismatched compact database pair')


def connect(database):
    # Offline scoring can initialize its output before the archive is populated.
    if Path(database).exists() and Path(database).stat().st_size:
        check_pair(database)
    db = sqlite3.connect(path_for(database), timeout=10)
    db.execute('PRAGMA journal_mode=WAL')
    if packing.enabled(db):
        db.execute('PRAGMA foreign_keys=ON')
        return packing.register(db)
    db.executescript('''
        CREATE TABLE IF NOT EXISTS models(id TEXT PRIMARY KEY,created_at REAL NOT NULL,
            artifact TEXT NOT NULL,report TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS predictions(id INTEGER PRIMARY KEY,model_id TEXT NOT NULL,
            date TEXT NOT NULL,track TEXT NOT NULL,number TEXT NOT NULL,mode TEXT NOT NULL,
            signature TEXT NOT NULL,source_request INTEGER NOT NULL,created_at REAL NOT NULL,
            body TEXT NOT NULL,UNIQUE(model_id,date,track,number,mode,signature,source_request));
        CREATE INDEX IF NOT EXISTS predictions_race ON predictions(date,track,number,id DESC);
        CREATE TABLE IF NOT EXISTS forecast_checks(prediction_id INTEGER PRIMARY KEY,
            checked_at REAL NOT NULL,field_observed_at REAL NOT NULL,source_request INTEGER NOT NULL);
    ''')
    return db


def register_model(db, artifact, report):
    db.execute('INSERT INTO models(id,created_at,artifact,report) VALUES(?,?,?,?) ON CONFLICT(id) DO NOTHING',
               (report['id'], report['created_at'], str(artifact), json.dumps(report)))


def save(db, model_id, group, probabilities, mode, source_request, now, report):
    if len(probabilities) != len(group['starters']) or abs(sum(probabilities)-1) > 1e-6:
        raise ValueError('Invalid field probabilities')
    if any(not 0 <= p <= 1 for p in probabilities):
        raise ValueError('Invalid probability')
    counts = (group['history_counts'] if mode == 'neural' else
              [row[8 if report.get('feature_version')==4 else 7] for row in group['x']])
    body = {'model_id': model_id, 'mode': mode, 'created_at': now,
            'field_observed_at': group['field_at'], 'field_request_id': group['request_id'],
            'source_request': source_request, 'scheduled_at': scheduled_at(group['race']),
            'training_end': report['splits']['train']['end'],
            'calibration_end': report['splits'].get('calibration',report['splits']['train'])['end'],
            'experimental': True, 'test_metrics': report['test'],
            'runners': [{'horse_id': str(e['horseId']), 'number': str(e['programNumber']),
                         'probability': float(p), 'history_count': int(count)}
                        for e, p, count in zip(group['starters'], probabilities, counts, strict=True)]}
    if mode == 'neural':
        body['heads'] = group['heads']
    if mode in ('forecast', 'neural'):
        if not db.in_transaction:
            db.execute('BEGIN IMMEDIATE')
        prior = db.execute("""SELECT p.id,p.signature,p.body,coalesce(c.source_request,p.source_request)
            FROM predictions p LEFT JOIN forecast_checks c ON c.prediction_id=p.id
            WHERE p.date=? AND p.track=? AND p.number=? AND p.model_id=? AND p.mode=?
            ORDER BY p.id DESC LIMIT 1""", (*group['key'],model_id,mode)).fetchone()
        if prior:
            last_id, last_signature, previous, last_request = prior
            if source_request <= last_request:
                return
            if last_signature == group['signature'] and json.loads(previous)['runners'] == body['runners']:
                db.execute("""INSERT INTO forecast_checks VALUES(?,?,?,?) ON CONFLICT(prediction_id)
                    DO UPDATE SET checked_at=excluded.checked_at,field_observed_at=excluded.field_observed_at,
                    source_request=excluded.source_request""", (last_id,now,group['field_at'],source_request))
                return
            db.execute('DELETE FROM forecast_checks WHERE prediction_id=?', (last_id,))
    row = (None, model_id, *group['key'], mode, group['signature'], source_request, now,
           json.dumps(body, allow_nan=False))
    if packing.enabled(db):
        packing.insert_prediction(db, row)
        packing.compact_recent(db, predictions=True)
    else:
        db.execute('INSERT OR IGNORE INTO predictions VALUES(?,?,?,?,?,?,?,?,?,?)', row)


def read_race(archive_db, race, entries, now=None):
    primary = _read(archive_db, race, entries, now, 'forecast')
    if primary['status'] not in ('unsupported','unknown_result'):
        # A retrospective score must never stand in for a missing live model.
        allow_replay = primary.get('mode') != 'forecast' and race.get('status') == '2'
        neural = _read(archive_db, race, entries, now, 'neural', allow_replay=allow_replay)
        if neural['status'] != 'unavailable':
            if neural.get('mode') == 'neural' and primary.get('mode') in ('replay','backtest'):
                primary = {'status': 'unavailable'}
            primary['neural'] = neural
    return primary


def _read(archive_db, race, entries, now, mode, *, allow_replay=True):
    if not rolling.supported(race):
        return {'status': 'unsupported'}
    if race.get('status') == '2' and result_reason(race,entries,check_type=False) == 'unknown_placing':
        return {'status':'unknown_result'}
    filename = archive_db.execute('PRAGMA database_list').fetchone()[2]
    path = path_for(filename) if filename else None
    if path is None or not path.exists():
        return {'status': 'unavailable'}
    now = time.time() if now is None else now
    try:
        with closing(packing.readonly(path)) as db:
            db.execute('BEGIN')
            lookup = '''SELECT p.signature,p.body,m.report,p.id FROM predictions p
                LEFT JOIN models m ON m.id=p.model_id
                WHERE date=? AND track=? AND number=? AND mode=? ORDER BY p.id DESC LIMIT 1'''
            key = (race['date'], str(race['trackCode']), str(race['startNumber']))
            row = db.execute(lookup, (*key,mode)).fetchone()
            if not row and allow_replay:
                replay_mode = 'replay' if mode == 'forecast' else 'neural_replay'
                replay = db.execute("""SELECT signature,body,model_id,created_at FROM predictions
                    WHERE date=? AND track=? AND number=? AND mode=? ORDER BY id DESC LIMIT 1""",
                                    (*key,replay_mode)).fetchone()
                if replay and replay[0] == signature(race,entries):
                    cutoff,numbers,counts,ps = json.loads(replay[1])
                    ids = {str(e['programNumber']):str(e['horseId']) for e in entries if not e.get('absent')}
                    if set(numbers) == set(ids) and cutoff < key[0]:
                        return dict(status='ready',mode=replay_mode,model_id=replay[2],created_at=replay[3],
                                    training_end=cutoff,experimental=True,runners=[
                                        dict(horse_id=ids[n],number=n,history_count=count,probability=p)
                                        for n,count,p in zip(numbers,counts,ps,strict=True)])
                if mode == 'forecast':
                    row = db.execute(lookup, (*key,'backtest')).fetchone()
            check = None
            if row and db.execute("SELECT 1 FROM sqlite_master WHERE name='forecast_checks'").fetchone():
                check = db.execute('SELECT checked_at,field_observed_at FROM forecast_checks WHERE prediction_id=?',
                                   (row[3],)).fetchone()
    except sqlite3.Error:
        return {'status': 'unavailable'}
    if not row:
        return {'status': 'unavailable'}
    if row[0] != signature(race, entries):
        return {'status': 'changed_field'}
    body = json.loads(row[1])
    report = json.loads(row[2]) if row[2] else {}
    kind = discipline(race)
    if kind in report.get('by_discipline', {}):
        body['test_metrics'] = report['by_discipline'][kind]
        body['evaluation_discipline'] = kind
    body.pop('heads', None)
    if body['mode'] in ('forecast','neural') and now < (body['scheduled_at'] or now):
        checked_at, observed_at = check or (body['created_at'], body['field_observed_at'])
        if now-checked_at > 86400 or now-observed_at > 86400:
            return {'status': 'stale'}
    return {'status': 'ready', **body}
