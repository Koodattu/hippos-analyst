"""Pair the locked six-way walk-forward scores with a specific CatBoost archive release.

Build privately on the research machine. Install only the scores and totals on the
predictor, without loading weights or changing either live forecast stream.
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


def windows(data, root, spec):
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
        paths = archive.checked_groups(period, root, protocol, origins[start], ('leader',))
        stem, = paths['leader']
        cfg = json.loads((root / (stem + '.json')).read_text())['config']
        cutoff = data.days[period.first - 1]
        if (cfg['start'], cfg['end'], cfg['members']) != (start, stop, 6) or cutoff >= period.days[0]:
            raise ValueError('Invalid neural training window')
        yield period, cutoff, models.softmax(period.read(root / stem), period.sizes)


def build(root, snapshot, release, output):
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
        print(encode([report['id'], data.info['source']]), file=out)
        for period, cutoff, probs in windows(data, root, spec):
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
        attach(trial, stats)
        print(encode(stats), file=out)
    print(hashlib.sha256(output.read_bytes()).hexdigest(), stats['n'], stats['hits'], stats['model_hits'])


def attach(trial, stats):
    """Keep CatBoost totals unchanged. Require identical priced cohorts in every slice."""
    def pair(old, new):
        if any(old[k] != new[k] for k in ('n', 'matched', 'market_hits')):
            raise ValueError('Unmatched comparison')
        old.update(net_hits=new['hits'], net_model_hits=new['model_hits'])

    pair(trial, stats)
    pair(trial['last_block'], stats['last_block'])
    for axis, groups in trial['groups'].items():
        if axis != 'interval':
            for key, group in groups.items():
                pair(group, stats['groups'][axis][key])
    trial.update(net_blocks=stats['blocks'], net_model_loss=stats['model_loss'],
                 net_interval=stats['groups'].get('interval'))


def install(path, payload, expected):
    if hashlib.sha256(payload).hexdigest() != expected:
        raise ValueError('Incorrect replay digest')
    with gzip.open(io.BytesIO(payload)) as source, closing(prediction_store.connect(path)) as db:
        cat, token = json.loads(next(source))
        with closing(packing.readonly(path)) as archive:
            if token > archive.execute('SELECT max(id) FROM requests').fetchone()[0]:
                raise ValueError('Archive is older than the replay')
        report = json.loads(db.execute('SELECT report FROM models WHERE id=?', (cat,)).fetchone()[0])
        trial = report['simulation']
        if 'net_blocks' in trial:
            raise ValueError('Replay already installed')
        now = time.time()
        model = f'six-replay-{token}'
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
                    raise ValueError('Invalid neural replay')
                db.execute('INSERT INTO stage VALUES(?,?,?,?,?)', (*key, signature, encode(body)))
                total += 1
            else:
                raise ValueError('Missing replay totals')
            if source.read(1) or total != sum(b['scored'] for b in stats['blocks']):
                raise ValueError('Replay count mismatch')
        attach(trial, stats)
        keys = 'prediction_keys' if packing.enabled(db) else 'predictions'
        matched = db.execute(f"""SELECT count(*) FROM {keys} k JOIN stage s
            ON (s.day,s.track,s.number,s.sig)=(k.date,k.track,k.number,k.signature)
            WHERE k.model_id=? AND k.mode='replay'""", (cat,)).fetchone()[0]
        if matched != trial['n']:
            raise ValueError('Different installed CatBoost replay')
        with db:
            db.execute('BEGIN IMMEDIATE')
            if db.execute(f"SELECT 1 FROM {keys} WHERE mode='neural_replay' LIMIT 1").fetchone():
                raise ValueError('Replay already installed')
            rows = db.execute("SELECT NULL,?,day,track,number,'neural_replay',sig,?,?,body FROM stage",
                              (model, token, now))
            if packing.enabled(db):
                columns = 'id,model_id,date,track,number,mode,signature,source_request,created_at,body'
                compact.pack_bodies(db, 'predictions', columns, rows)
            else:
                db.executemany('INSERT INTO predictions VALUES(?,?,?,?,?,?,?,?,?,?)', rows)
            if db.execute("SELECT count(*) FROM predictions WHERE mode='neural_replay'").fetchone()[0] != total:
                raise ValueError('Incomplete installation')
            db.execute('UPDATE models SET report=? WHERE id=?', (encode(report), cat))
    print(encode(dict(replayed=total, compared=matched, model=model)))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    cmd = parser.add_subparsers(required=True, dest='action')
    create = cmd.add_parser('build')
    for name in ('root', 'snapshot', 'release', 'output'):
        create.add_argument(name, type=Path)
    publish = cmd.add_parser('install')
    publish.add_argument('path', type=Path)
    publish.add_argument('sha256')
    args = parser.parse_args()
    if args.action == 'build':
        build(args.root, args.snapshot, args.release, args.output)
    else:
        install(args.path, sys.stdin.buffer.read(), args.sha256)
