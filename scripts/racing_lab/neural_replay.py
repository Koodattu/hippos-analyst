"""Pair locked six-way or CatBoost V5 scores with a specific V4 archive release.

Build privately on the research machine. Install only the scores and totals on the
predictor. V5 includes its first live checkpoint. Existing predictions remain untouched.
"""
import argparse
import gzip
import hashlib
import io
import json
import sys
import time
from contextlib import closing
from pathlib import Path

from hippos_analyst import compact, learning, packing, prediction_store, predictions, race_results, rolling


def encode(value):
    return json.dumps(value, separators=(',', ':'), allow_nan=False)


def windows(data, root, spec, family):
    from . import archive, feedback, models

    first = feedback.warmup(data)
    protocol = spec['protocol']
    _, final, end = protocol['dates']
    origins = {**spec['previous'], final: protocol['test']}
    if min(origins) != first:
        raise ValueError('Missing warmup')
    starts = sorted(origins)
    for start, stop in zip(starts, starts[1:] + [end]):
        period = archive.Period(data, start, stop)
        paths = archive.checked_groups(period, root, protocol, origins[start], (family,))
        stem, = paths[family]
        cfg = json.loads((root / (stem + '.json')).read_text())['config']
        cutoff = data.days[period.first - 1]
        if (cfg['start'], cfg['end']) != (start, stop) or cutoff >= period.days[0]:
            raise ValueError('Invalid replay training window')
        if family == 'expanded':
            from .cat5 import check_recipe
            check_recipe(cfg)
        elif cfg['members'] != 6:
            raise ValueError('Expected six-way network')
        yield period, cutoff, models.softmax(period.read(root / stem), period.sizes)


def build(root, snapshot, release, output, *, cat5=False):
    from .dataset import Dataset

    data = Dataset(root / 'study')
    spec = json.loads((root / 'walkExtended.json').read_text())
    with gzip.open(snapshot) as raw:
        if int(next(raw)) != data.info['source']:
            raise ValueError('Wrong archive snapshot')
    with gzip.open(release) as raw:
        report, _ = json.loads(next(raw))
        cat = {tuple(key): (sig, numbers) for key, sig, numbers, _, _ in map(json.loads, raw)}
    trial = report['simulation']
    rows = (g for g in learning.read_private(snapshot) if not rolling.reason(g))
    scored, blocks = [], []
    with gzip.open(output, 'xt', encoding='utf-8', compresslevel=3) as out:
        header = [report['id'], data.info['source']]
        if cat5:
            from .cat5 import seed
            header.append(seed(root, data.info['source']))
        print(encode(header), file=out)
        for period, cutoff, probs in windows(data, root, spec, 'expanded' if cat5 else 'leader'):
            if not blocks:
                for _ in range(period.first):
                    next(rows)
            blocks.append(dict(cutoff=cutoff, trained=period.first, first=str(period.days[0]),
                               last=str(period.days[-1]), scored=len(period.races)))
            for race, start in zip(period.races, period.starts, strict=True):
                g = next(rows)
                key = g['key']
                runners = [e for e in g['entries'] if not e.get('absent')]
                numbers = [str(e['programNumber']) for e in runners]
                if (list(key) != race['key'] or g['signature'] != race['signature']
                        or len(numbers) != race['n'] or not race_results.winner(runners[race['winner']])):
                    raise ValueError('Snapshot and score matrix differ')
                stop = start + len(numbers)
                counts = data.base[period.rows][start:stop, 8].astype(int).tolist()
                ps = probs[start:stop].tolist()
                print(encode([key, g['signature'], [cutoff, numbers, counts, ps]]), file=out)
                if key in cat:
                    sig, bibs = cat.pop(key)
                    if sig != g['signature'] or bibs != numbers:
                        raise ValueError('Different CatBoost field')
                    market = predictions.market_probs(dict(starters=runners))
                    field = learning.Field(key, sig, race['breed'], race['kind'], race['monte'],
                                           int(race['distance']), 0, tuple(numbers), race['winner'], market)
                    scored.append((field, ps))
        if cat or len(scored) != trial['n'] or blocks[-1]['trained'] + blocks[-1]['scored'] != len(data.races):
            raise ValueError('Incomplete replay')
        stats = learning.stats(scored)
        stats.update(groups=learning.breakdown(scored), blocks=blocks,
                     last_block=learning.stats(scored[-trial['last_block']['n']:]))
        attach(trial, stats, 'v5' if cat5 else 'net')
        print(encode(stats), file=out)
    print(hashlib.sha256(output.read_bytes()).hexdigest(), stats['n'], stats['hits'], stats['model_hits'])


def attach(trial, stats, prefix):
    """Keep CatBoost totals unchanged. Require identical priced cohorts in every slice."""
    def pair(old, new):
        if any(old[k] != new[k] for k in ('n', 'matched', 'market_hits')):
            raise ValueError('Unmatched comparison')
        old[prefix + '_hits'] = new['hits']
        old[prefix + '_model_hits'] = new['model_hits']

    pair(trial, stats)
    pair(trial['last_block'], stats['last_block'])
    for axis, groups in trial['groups'].items():
        if axis != 'interval':
            for key, group in groups.items():
                pair(group, stats['groups'][axis][key])
    trial[prefix + '_blocks'] = stats['blocks']
    trial[prefix + '_model_loss'] = stats['model_loss']
    trial[prefix + '_interval'] = stats['groups'].get('interval')


def install(path, payload, expected):
    if hashlib.sha256(payload).hexdigest() != expected:
        raise ValueError('Incorrect replay digest')
    with gzip.open(io.BytesIO(payload)) as source, closing(prediction_store.connect(path)) as db:
        cat, token, *seed = json.loads(next(source))
        mode, prefix = ('cat5_replay', 'v5') if seed else ('neural_replay', 'net')
        with closing(packing.readonly(path)) as archive:
            if token > archive.execute('SELECT max(id) FROM requests').fetchone()[0]:
                raise ValueError('Archive is older than the replay')
        report = json.loads(db.execute('SELECT report FROM models WHERE id=?', (cat,)).fetchone()[0])
        trial = report['simulation']
        if prefix + '_blocks' in trial:
            raise ValueError('Replay already installed')
        now = time.time()
        model = f'cat5-replay-{token}' if seed else f'six-replay-{token}'
        # Stage privately before acquiring the writer lock shared with live predictions.
        # The compact release exceeds the worker's 32 MiB /tmp mount when decoded.
        db.execute('PRAGMA temp_store=MEMORY')
        db.execute('CREATE TEMP TABLE stage(day,track,number,sig,body,PRIMARY KEY(day,track,number))')
        with db:
            total = 0
            for record in map(json.loads, source):
                if isinstance(record, dict):
                    stats = record
                    break
                key, signature, body = record
                cutoff, numbers, counts, ps = body
                if (not cutoff < key[0] or len(ps) < 2 or len(ps) != len(numbers)
                        or len(ps) != len(set(numbers)) or len(counts) != len(ps)
                        or any(not 0 <= v <= 1 for v in ps) or abs(sum(ps) - 1) > 1e-6):
                    raise ValueError('Invalid historical scores')
                db.execute('INSERT INTO stage VALUES(?,?,?,?,?)', (*key, signature, encode(body)))
                total += 1
            else:
                raise ValueError('Missing replay totals')
            if source.read(1) or total != sum(b['scored'] for b in stats['blocks']):
                raise ValueError('Replay count mismatch')
        attach(trial, stats, prefix)
        keys = 'prediction_keys' if packing.enabled(db) else 'predictions'
        matched = db.execute(f"""SELECT count(*) FROM {keys} k JOIN stage s
            ON (s.day,s.track,s.number,s.sig)=(k.date,k.track,k.number,k.signature)
            WHERE k.model_id=? AND k.mode='replay'""", (cat,)).fetchone()[0]
        if matched != trial['n']:
            raise ValueError('Different installed CatBoost replay')
        if seed:
            from .cat5 import verify_seed
            checkpoint, = seed
            manifest, weights = verify_seed(checkpoint, token)
            if trial.get('net_blocks') != stats['blocks']:
                raise ValueError('V5 and FieldNet need the same historical windows')
            last = stats['blocks'][-1]
            if manifest['through'] != last['last'] or manifest['races'] != last['trained'] + last['scored']:
                raise ValueError('V5 training and replay horizons differ')
            paired = db.execute(f"""SELECT count(*) FROM {keys} k JOIN stage s
                ON (s.day,s.track,s.number,s.sig)=(k.date,k.track,k.number,k.signature)
                WHERE k.mode='neural_replay'""").fetchone()[0]
            if paired != total:
                raise ValueError('Different installed neural replay')
        with db:
            db.execute('BEGIN IMMEDIATE')
            if seed:
                db.execute(prediction_store.CAT5_SCHEMA)
                db.execute('INSERT INTO cat5 VALUES(1,?,?,NULL,0)', (encode(manifest), weights))
            if db.execute(f"SELECT 1 FROM {keys} WHERE mode=? LIMIT 1", (mode,)).fetchone():
                raise ValueError('Replay already installed')
            rows = db.execute("SELECT NULL,?,day,track,number,?,sig,?,?,body FROM stage",
                              (model, mode, token, now))
            if packing.enabled(db):
                columns = 'id,model_id,date,track,number,mode,signature,source_request,created_at,body'
                compact.pack_bodies(db, 'predictions', columns, rows)
            else:
                db.executemany('INSERT INTO predictions VALUES(?,?,?,?,?,?,?,?,?,?)', rows)
            if db.execute("SELECT count(*) FROM predictions WHERE mode=?", (mode,)).fetchone()[0] != total:
                raise ValueError('Incomplete installation')
            db.execute('UPDATE models SET report=? WHERE id=?', (encode(report), cat))
    print(encode(dict(replayed=total, compared=matched, model=model)))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    cmd = parser.add_subparsers(required=True, dest='action')
    create = cmd.add_parser('build')
    for name in ('root', 'snapshot', 'release', 'output'):
        create.add_argument(name, type=Path)
    create.add_argument('--cat5', action='store_true')
    publish = cmd.add_parser('install')
    publish.add_argument('path', type=Path)
    publish.add_argument('sha256')
    args = parser.parse_args()
    if args.action == 'build':
        build(args.root, args.snapshot, args.release, args.output, cat5=args.cat5)
    else:
        install(args.path, sys.stdin.buffer.read(), args.sha256)
