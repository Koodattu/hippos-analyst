"""Expanded CPU ranker. Share FieldNet's daily matrices, never its training process."""
import argparse
import base64
import hashlib
import json
import shutil
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
from catboost import CatBoostRanker, Pool

from hippos_analyst import adaptive, fieldnet, packing, prediction_store as store
from . import models, recipe
from .dataset import Dataset
from .live import metrics, validation_start
from .probes import columns
from .scoring import Period, Span


RECIPE = dict(steps=600, depth=6, lr=0.065, penalty=6, seed=42)
WIDTH = 1133


def check_recipe(cfg):
    expected = dict(RECIPE, blocks=recipe.NETWORK, device='CPU', kind='cat', label='win', train_since='')
    if any(cfg[k] != v for k, v in expected.items()):
        raise ValueError('Different CatBoost V5 recipe')


def schema(data):
    names = [(k, columns(data, k)) for k in recipe.NETWORK]
    if sum(len(cols) for _, cols in names) != WIDTH:
        raise ValueError('Unexpected V5 column count')
    return hashlib.sha256(json.dumps(names).encode()).hexdigest()


def manifest(data, first, weights):
    return dict(through=data.days[first-1], races=first, source=data.info['source'],
                schema=schema(data), sha256=hashlib.sha256(weights).hexdigest())


def seed(root, source):
    data = Dataset(root / 'stable-pc')
    stem = root / 'finalCats' / 'expanded'
    record = json.loads(stem.with_suffix('.json').read_text())
    cfg = record['config']
    check_recipe(cfg)
    span = Span(data, data.info['before'], '9999')
    if (cfg['source'] != source or data.info['source'] != source or cfg['start'] != data.info['before']
            or record['first'] != span.first or record['train_rows'] != span.rows.start):
        raise ValueError('V5 seed and training matrix disagree')
    weights = stem.with_suffix('.cbm').read_bytes()
    info = manifest(data, span.first, weights)
    model = load(info, weights)
    raw = model.predict(inputs(span), thread_count=1)
    np.testing.assert_allclose(raw, np.load(stem.with_suffix('.npy')), atol=1e-8, rtol=1e-8)
    return dict(manifest=info, weights=base64.b64encode(weights).decode('ascii'))


def verify_seed(seed, source):
    info, weights = seed['manifest'], base64.b64decode(seed['weights'], validate=True)
    if info['source'] != source or info['races'] < 500 or info['through'] >= adaptive.today():
        raise ValueError('Invalid training horizon')
    load(info, weights)
    return info, weights


def load(info, weights):
    if hashlib.sha256(weights).hexdigest() != info['sha256']:
        raise ValueError('Wrong CatBoost V5 digest')
    model = adaptive.load_model(base64.b64encode(weights))
    if (model.tree_count_ != RECIPE['steps'] or len(model.feature_names_) != WIDTH
            or model.get_params()['loss_function'] != 'QuerySoftMax'):
        raise ValueError('Wrong V5 checkpoint')
    return model


def inputs(span):
    return np.column_stack([x[span.rows] for x in models.input_blocks(span.data, recipe.NETWORK)])


def predict(model, info, span):
    if info['through'] >= span.days[0] or info['schema'] != schema(span.data):
        raise ValueError('Training overlap or changed V5 inputs')
    logits = model.predict(inputs(span), thread_count=1)
    if not np.isfinite(logits).all():
        raise ValueError('Nonfinite V5 scores')
    return models.softmax(logits, span.sizes)


def fit(data, first, work):
    """Fortran-order float32 lets Pool borrow file-backed columns instead of copying 4 GB."""
    rows = data.starts[first]
    labels = data.label('win')[:rows]
    models.check_origin(data, recipe.NETWORK, first)
    if first < 1 or (labels < 0).any() or not (np.add.reduceat(labels, data.starts[:first]) == 1).all():
        raise ValueError('V5 requires settled races with one winner')
    with TemporaryDirectory(dir=work) as folder:
        path = Path(folder) / 'columns.bin'
        with path.open('wb') as out:
            for x in models.input_blocks(data, recipe.NETWORK, limit=rows):
                if x.dtype != np.float32:
                    raise ValueError('Expected single-precision input')
                np.ascontiguousarray(x.T).tofile(out)
        matrix = np.memmap(path, dtype='f', mode='r', shape=(rows, WIDTH), order='F')
        pool = Pool(matrix, label=labels, group_id=data.ids[:rows], thread_count=1)
        model = CatBoostRanker(loss_function='QuerySoftMax', iterations=RECIPE['steps'], depth=RECIPE['depth'],
                               learning_rate=RECIPE['lr'], l2_leaf_reg=RECIPE['penalty'], random_seed=RECIPE['seed'],
                               border_count=64, thread_count=1, allow_writing_files=False)
        model.fit(pool, verbose=False)
        checkpoint = Path(folder) / 'expanded.cbm'
        model.save_model(str(checkpoint))
        weights = checkpoint.read_bytes()
        info = manifest(data, first, weights)
        restored = load(info, weights)
        sample = np.ascontiguousarray(matrix[-64:])
        np.testing.assert_allclose(model.predict(sample, thread_count=1),
                                   restored.predict(sample, thread_count=1), atol=1e-9, rtol=1e-9)
        del pool, matrix
    return restored, info, weights


def current(path):
    with closing(packing.readonly(store.path_for(path))) as db:
        raw, weights, decision = db.execute('SELECT manifest,weights,decision FROM cat5').fetchone()
    info = json.loads(raw)
    return info, load(info, weights), json.loads(decision)['through'] if decision else info['through']


def score(path, data):
    info, model, _ = current(path)
    stop = data.info['before']
    cards = []
    if data.cut(stop) < len(data.races):
        span = Span(data, stop, '9999')
        ps = predict(model, info, span)
        counts = data.base[span.rows, 8]
        for race, a in zip(span.races, span.starts, strict=True):
            b = a + race['n']
            cards.append(dict(key=race['key'], signature=race['signature'], numbers=race['numbers'],
                              counts=counts[a:b].astype(int).tolist(), win=ps[a:b].tolist()))
    if stop == adaptive.today():
        fieldnet.publish(path, dict(manifest=info, cards=cards, source=data.info['source']), mode='cat5')


def challenge(path, work, data):
    info, incumbent, since = current(path)
    start = validation_start(data, since)
    if not start:
        return
    span = Period(data, start, data.info['before'])
    required = int(data.starts[span.last]) * WIDTH * 4 + 2 * 1024**3
    if shutil.disk_usage(work).free < required:
        print('CatBoost V5 training deferred for disk space', flush=True)
        return
    candidate, trial, _ = fit(data, span.first, work)
    a = metrics(span, predict(incumbent, info, span))
    b = metrics(span, predict(candidate, trial, span))
    decision = dict(through=str(span.days[-1]), start=start, incumbent=a, candidate=b,
                    promoted=adaptive.better(b, a))
    if decision['promoted']:
        _, new, weights = fit(data, span.last, work)
        if new['through'] != decision['through']:
            raise ValueError('Changed training horizon')
    with closing(store.connect(path)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        raw, previous = db.execute('SELECT manifest,decision FROM cat5').fetchone()
        if json.loads(raw) != info or (previous and json.loads(previous)['through'] != since):
            raise ValueError('Stale V5 validation')
        if decision['promoted']:
            db.execute('UPDATE cat5 SET manifest=?,weights=?,refreshed=0', (json.dumps(new), weights))
        db.execute('UPDATE cat5 SET decision=?', (json.dumps(decision, allow_nan=False),))
    print(json.dumps(dict(cat5=decision)), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('score', 'challenge'))
    parser.add_argument('path', type=Path)
    parser.add_argument('work', type=Path)
    args = parser.parse_args()
    data = Dataset(args.work / 'matrix')
    if args.action == 'score':
        score(args.path, data)
    else:
        challenge(args.path, args.work, data)
