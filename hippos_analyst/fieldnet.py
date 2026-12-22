"""Bounded FieldNet batches. Only the predictor imports ML dependencies, in short-lived children."""

import argparse
import hashlib
import io
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time
from contextlib import closing
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from . import adaptive, packing, prediction_features as features, prediction_store as store, predictions


def identity(info):
    if 'models' not in info:
        return 'rank5-' + info['sha256'][:16]
    return 'fieldnet-' + info['models']['six']['sha256'][:16]


def report(info):
    return dict(
        id=identity(info),
        feature_version=4,
        test=None,
        splits=dict(train=dict(end=info['through'], races=info['races'])),
    )


def install(path, payload, expected):
    """One-time private bootstrap. Keep weights and past scores in the paired, backed-up database."""
    if hashlib.sha256(payload).hexdigest() != expected:
        raise ValueError('Incorrect seed digest')
    with ZipFile(io.BytesIO(payload)) as seed:
        info = json.loads(seed.read('manifest.json'))
        weights = seed.read('six.pt')
        history = seed.read('history.npz')
    meta = info['models']['six']
    if (
        hashlib.sha256(weights).hexdigest() != meta['sha256']
        or meta['config']['start'] <= info['through']
        or info['races'] < 500
    ):
        raise ValueError('Invalid seed model')
    with closing(store.connect(path)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        db.execute(store.FIELDNET_SCHEMA)
        db.execute('INSERT INTO fieldnet VALUES(1,?,?,?,NULL,0)', (json.dumps(info), weights, history))
    print(identity(info), info['through'], info['races'])


def fields(db, info, now):
    db.row_factory = sqlite3.Row
    db.execute('BEGIN')
    active = report(info)
    for group in features.iter_groups(db, adaptive.today()):
        group['starters'] = [e for e in group['entries'] if not e.get('absent')]
        if predictions.forecast_eligible(group, active, now):
            yield group


def cat5_state(db):
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='cat5'").fetchone():
        manifest, refreshed, decision = db.execute('SELECT manifest,refreshed,decision FROM cat5').fetchone()
        info = json.loads(manifest)
        return info, refreshed, json.loads(decision)['through'] if decision else info['through']


def overnight():
    return datetime.now(features.ZoneInfo('Europe/Helsinki')).hour < 5


def pending(path):
    with closing(packing.readonly(store.path_for(path))) as saved:
        if not saved.execute("SELECT 1 FROM sqlite_master WHERE name='fieldnet'").fetchone():
            return False
        manifest, refreshed = saved.execute('SELECT manifest,refreshed FROM fieldnet').fetchone()
        active = [('neural', json.loads(manifest), refreshed)]
        tree = cat5_state(saved)
        if tree:
            active.append(('cat5', *tree[:2]))
        now = time.time()
        today = adaptive.today()
        zone = features.ZoneInfo('Europe/Helsinki')
        with closing(packing.readonly(path)) as db:
            # Even without open cards, a newly completed day can trigger validation.
            if tree and overnight() and datetime.fromtimestamp(tree[1], zone).date().isoformat() < today:
                if db.execute('SELECT count(*) FROM races WHERE date>? AND date<?', (tree[2], today)).fetchone()[0] >= 500:
                    return True
            earliest = min((m for _, m, _ in active), key=lambda m: m['through'])
            for g in fields(db, earliest, now):
                for mode, info, stamp in active:
                    if g['key'][0] <= info['through']:
                        continue
                    if now - stamp > 12 * 3600 or datetime.fromtimestamp(stamp, zone).date().isoformat() != today:
                        return True
                    last = saved.execute(
                        """SELECT signature FROM predictions WHERE date=? AND track=? AND number=?
                        AND mode=? AND model_id=? ORDER BY id DESC LIMIT 1""",
                        (*g['key'], mode, identity(info)),
                    ).fetchone()
                    if not last or last[0] != g['signature']:
                        return True
    return False


def publish(path, output, mode='neural'):
    """Recheck the live field, clock and eligibility after rebuilding features."""
    table = {'neural': 'fieldnet', 'cat5': 'cat5'}[mode]
    info = output['manifest']
    forecasts = {tuple(r['key']): r for r in output['cards']}
    active = report(info)
    count = 0
    with closing(packing.readonly(path)) as archive, closing(store.connect(path)) as db, db:
        current = list(fields(archive, info, time.time()))
        db.execute('BEGIN IMMEDIATE')
        if identity(json.loads(db.execute(f'SELECT manifest FROM {table}').fetchone()[0])) != active['id']:
            raise ValueError('Model replaced during batch')
        for g in current:
            card = forecasts.get(g['key'])
            if not card or card['signature'] != g['signature']:
                continue
            if card['numbers'] != [str(e['programNumber']) for e in g['starters']]:
                raise ValueError('Changed runner order')
            g['history_counts'] = card['counts']
            if mode == 'neural':
                g['heads'] = card['heads']
            now = time.time()
            if predictions.forecast_eligible(g, active, now):
                store.save(db, active['id'], g, card['win'], mode, output['source'], now, active)
                count += 1
        db.execute(f'UPDATE {table} SET refreshed=?', (time.time(),))
    print(json.dumps({table: active['id'], 'eligible': count, 'prepared': len(forecasts)}), flush=True)


def batch(path, work):
    raw, matrix = work / 'source.gz', work / 'matrix'
    day = adaptive.today()

    def run(stage, *args, stdout=subprocess.DEVNULL):
        print('FieldNet', stage, flush=True)
        subprocess.run(
            [sys.executable, '-m', 'scripts.racing_lab.' + stage, *args], check=True, stdout=stdout
        )

    with raw.open('xb') as out:
        run('snapshot', path, stdout=out)
    run('dataset', raw, matrix, '--before', day, '--include-preview')
    for stage in (
        'history',
        'strength',
        'sport',
        'entities',
        'ratings',
        'connections',
        'memory',
        'opposition',
        'circuits',
        'clocking',
    ):
        args = [matrix] if stage in ('ratings', 'memory', 'opposition') else [raw, matrix]
        run(stage, *args, *(['--bounded'] if stage == 'sport' else []))
    run('live', 'feedback', path, work)
    run('track_speed', matrix, work / 'conditions.json', '--meeting-only', raw)
    run('matchups', matrix)
    run('live', 'score', path, work)
    output = json.loads((work / 'cards.json').read_text())
    if day != adaptive.today():
        return  # Rebuild with the newly completed day on the next tick.
    publish(path, output)
    with closing(packing.readonly(store.path_for(path))) as saved:
        tree = cat5_state(saved)
    if tree:
        run('cat5', 'score', path, work, stdout=None)
        if overnight():
            run('cat5', 'challenge', path, work, stdout=None)
    # Leave daytime batches available for new cards and withdrawals.
    if output.get('validate') and overnight():
        run('live', 'validate', path, work, stdout=None)
        if (work / 'promote').exists():
            run('live', 'refit', path, work, stdout=None)


def refresh(path):
    import fcntl

    os.nice(10)
    with path.with_suffix('.fieldnet.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        parent = path.parent / '.fieldnet-scratch'
        parent.mkdir(exist_ok=True, mode=0o700)
        # Reclaim only interrupted batches in this worker's dedicated directory.
        for old in parent.glob('batch-*'):
            if old.is_dir() and not old.is_symlink():
                shutil.rmtree(old)
        if not pending(path):
            return
        if shutil.disk_usage(parent).free < 8 * 1024**3:
            raise OSError('Insufficient free space for FieldNet scratch')
        with TemporaryDirectory(dir=parent, prefix='batch-') as work:
            batch(path, Path(work))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('refresh', 'install'))
    parser.add_argument('path', type=Path)
    parser.add_argument('--sha256')
    args = parser.parse_args()
    if args.action == 'install':
        install(args.path, sys.stdin.buffer.read(), args.sha256)
    else:
        refresh(args.path)
