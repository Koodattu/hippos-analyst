"""Production bridge to the frozen six-way CPU recipe. No network or collection."""

import argparse
from bisect import bisect_right
import io
import json
from contextlib import closing
from pathlib import Path

import numpy as np

from hippos_analyst import adaptive, learning, packing, prediction_store as store
from . import feedback, recipe
from .dataset import Dataset
from .scoring import Period, Span


def align(period, history, live):
    """Match complete fields by signature. Changed fields and gaps stay missing."""
    signatures, sizes, logits = (history[k] for k in ('signatures', 'sizes', 'scores'))
    offsets = np.r_[0, np.cumsum(sizes)]
    if len(signatures) != len(sizes) or logits.shape != (offsets[-1], 5) or not np.isfinite(logits).all():
        raise ValueError('Invalid historical predictions')
    index = {s.decode(): i for i, s in enumerate(signatures)}
    out = np.full((len(period.ids), 5), np.nan)
    for race, start in zip(period.races, period.starts, strict=True):
        sig = race['signature']
        if sig in index:
            i = index[sig]
            rows = logits[offsets[i] : offsets[i + 1]]
        elif sig in live:
            rows = np.asarray(live[sig])
        else:
            continue
        if rows.shape != (race['n'], 5):
            raise ValueError('Wrong number of historical runners')
        out[start : start + len(rows)] = rows
    return out


def errors(path, work, data):
    stop = data.info['before']
    span = Period(data, feedback.warmup(data), stop)
    live = {}
    with closing(packing.readonly(store.path_for(path))) as db:
        (history,) = db.execute('SELECT history FROM fieldnet').fetchone()
        for day, sig, body in db.execute(
            """SELECT date,signature,body FROM predictions
                WHERE mode='neural' AND date<? ORDER BY id""",
            (stop,),
        ):
            r = json.loads(body)
            if (
                r['training_end'] < day
                and r['field_observed_at'] <= r['created_at'] < r['scheduled_at'] - 300
            ):
                live[sig] = r['heads']
    with np.load(io.BytesIO(history), allow_pickle=False) as archive:
        scores = align(span, archive, live)
    feedback.write_history(data, work / 'source.gz', feedback.from_scores(span, scores))


def predict(span, work, info):
    from . import serving

    cfg = info['models']['six']['config']
    if (
        info['through'] >= span.days[0]
        or cfg['start'] > span.days[0]
        or info['schema'] != serving.schema(span.data, [cfg])
    ):
        raise ValueError('FieldNet input drift or training overlap')
    runtime = serving.Runtime(work, work)
    raw, probabilities = runtime.predict(serving.feature_pack(span, [cfg]))
    if not np.isfinite(raw['six']).all():
        raise ValueError('Nonfinite runner forecast')
    return raw['six'], probabilities['win']


def validation_start(data, since):
    """Reserve whole completed days and never recycle a rejected test window."""
    end = data.cut(data.info['before'])
    if end - bisect_right(data.days, since) >= 500 and data.days[end - 250] > since:
        return data.days[end - 250]


def score(path, work, data):
    with closing(packing.readonly(store.path_for(path))) as db:
        manifest, weights, decision = db.execute('SELECT manifest,weights,decision FROM fieldnet').fetchone()
    info = json.loads(manifest)
    (work / 'manifest.json').write_text(manifest)
    (work / 'six.pt').write_bytes(weights)
    stop = data.info['before']
    cards = []
    end = data.cut(stop)
    output = dict(manifest=info, cards=cards, source=data.info['source'])
    if end < len(data.races):
        span = Span(data, stop, '9999')
        raw, ps = predict(span, work, info)
        for race, a in zip(span.races, span.starts, strict=True):
            b = a + race['n']
            cards.append(
                dict(
                    key=race['key'],
                    signature=race['signature'],
                    numbers=race['numbers'],
                    counts=data.base[span.rows][a:b, 8].astype(int).tolist(),
                    win=ps[a:b].tolist(),
                    heads=raw[a:b, :][:, [0, 6, 4, 5, 3]].tolist(),
                )
            )
        since = json.loads(decision)['through'] if decision else info['through']
        output['validate'] = validation_start(data, since)
    (work / 'cards.json').write_text(json.dumps(output, allow_nan=False))


def metrics(span, ps):
    hits = loss = 0
    for race, start in zip(span.races, span.starts, strict=True):
        field = ps[start : start + race['n']]
        hits += learning.credit(field, race['winner'])
        loss -= np.log(max(field[race['winner']], 1e-15))
    return dict(n=len(span.races), hits=float(hits), loss=float(loss / len(span.races)))


def train(path, work, data, validate):
    from . import neural, serving

    output = json.loads((work / 'cards.json').read_text())
    info = output['manifest']
    stop = data.info['before']
    start, end = (output['validate'], stop) if validate else (stop, '9999')
    directory = work / ('candidate' if validate else 'full')
    job = recipe.plans('production', start, end, six_cpu=True)['nets'][0]
    neural.train(data, directory, **job)
    index = data.cut(start)
    through = data.days[index - 1]
    del data
    full = Dataset(work / 'matrix')
    span = Span(full, start, end)
    name = f'{job["name"]}_{job["stop_at"]}'
    cfg = json.loads((directory / (name + '.json')).read_text())['config']
    weights = directory / (name + '.pt')
    model = dict(config=cfg, suffix='.pt', sha256=serving.checksum(weights))
    new = dict(info, models={'six': model}, through=through, races=index)
    weights.rename(directory / 'six.pt')
    encoded = json.dumps(new, allow_nan=False)
    (directory / 'manifest.json').write_text(encoded)
    raw, ps = predict(span, directory, new)
    np.testing.assert_allclose(raw[:, 0], np.load(directory / (name + '.npy')), atol=1e-4, rtol=1e-4)
    if validate:
        incumbent = metrics(span, predict(span, work, info)[1])
        candidate = metrics(span, ps)
        decision = dict(
            through=span.days[-1],
            start=start,
            incumbent=incumbent,
            candidate=candidate,
            promoted=adaptive.better(candidate, incumbent),
        )
        print(json.dumps(decision), flush=True)
        if decision['promoted']:
            (work / 'promote').write_text(json.dumps(decision))
            return
    else:
        decision = json.loads((work / 'promote').read_text())
        if not decision['promoted'] or decision['through'] != through:
            raise ValueError('Missing successful validation')
    with closing(store.connect(path)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        if json.loads(db.execute('SELECT manifest FROM fieldnet').fetchone()[0]) != info:
            raise ValueError('Stale training run')
        if not validate:
            db.execute(
                'UPDATE fieldnet SET manifest=?,weights=?,refreshed=0',
                (encoded, (directory / 'six.pt').read_bytes()),
            )
        db.execute('UPDATE fieldnet SET decision=?', (json.dumps(decision),))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('feedback', 'score', 'validate', 'refit'))
    parser.add_argument('path', type=Path)
    parser.add_argument('work', type=Path)
    args = parser.parse_args()
    if args.action in ('validate', 'refit'):
        train(
            args.path, args.work, Dataset(args.work / 'matrix', training_only=True), args.action == 'validate'
        )
    else:
        (errors if args.action == 'feedback' else score)(args.path, args.work, Dataset(args.work / 'matrix'))
