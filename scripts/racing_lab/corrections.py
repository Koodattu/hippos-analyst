"""Second-stage error models trained only on out-of-time predictions and later labels."""

import argparse
import json
from pathlib import Path

import numpy as np
from scipy.special import expit

from . import comparisons as compare, feedback
from .dataset import Dataset
from .models import grouped_loss, matrix, softmax, THREADS
from .scoring import Period, summarize

SPORT = [
    'base',
    'speed',
    'grade',
    'clocks',
    'ability',
    'risk',
    'pace',
    'market',
    'relative',
    'qualifying',
    'bridge',
    'feedback',
    'draw',
    'context',
    'simulation',
    'rivals',
    'decisions',
    'selection',
    'faults',
]


def meta(period, read):
    """No price, position, gallop or lead from the target field is used in this matrix."""
    scores = read(None)
    simulated = read('teacher')
    columns = [expit(read(k)) for k in ('gallop', 'dq')]
    for x in (scores, simulated, read('second'), read('third'), read('lead')):
        p = softmax(x, period.sizes)
        peak = np.maximum.reduceat(p, period.starts)[period.ids]
        columns.extend([p, peak, p - peak, np.log(p.clip(1e-12))])
    columns.append(columns[2] - columns[6])
    return np.column_stack(columns).astype('f'), scores, simulated


def learn(x, y, groups, offset, test, depth=3):
    import lightgbm as lgb

    if sum(groups) != len(y) or len(y) != len(x) or len(offset) != len(x):
        raise ValueError('Unaligned adjustment')
    likelihood = grouped_loss(y, groups, False)

    def objective(predictions, dataset):
        return likelihood(offset + predictions, dataset)

    params = dict(
        objective=objective,
        learning_rate=0.055,
        num_leaves=2**depth - 1,
        min_data_in_leaf=300,
        lambda_l2=15,
        verbosity=-1,
        num_threads=THREADS,
        seed=637,
        force_col_wise=True,
    )
    data = lgb.Dataset(x, label=y, group=groups)
    model = lgb.train(params, data, num_boost_round=180)
    for count in (25, 70, 180):
        yield count, model.predict(test, raw_score=True, num_iteration=count, num_threads=THREADS)


def run(data, early, late, holdout):
    root = data.folder.parent
    first = '2015'
    a, b = Period(data, first, early), Period(data, early, late)
    start = a.rows.start - data.starts[data.cut(feedback.warmup(data))]
    x, z, t = meta(
        a, lambda task: feedback.fold_series(data, root / 'walk', 'teacher', task, through=early)[start:]
    )
    q, v, u = meta(b, lambda task: b.read(root / holdout, task))

    # A full set of conditional odds is a diagnostic only, never a deployment input.
    def compare_models(market, experiment):
        train = a.paired if market else np.ones(len(a.sizes), bool)
        test = b.paired if market else np.ones(len(b.sizes), bool)
        i, j = train[a.ids], test[b.ids]
        inputs, valid = x, q
        design, external = z[:, None], v[:, None]
        if market:
            price, last = [np.log(p.market.clip(1e-12)) for p in (a, b)]
            inputs, valid = np.column_stack((x, price, price - t)), np.column_stack((q, last, last - u))
            design, external = np.column_stack((z, t, price)), np.column_stack((v, u, last))
        beta = a.fit(design, mask=train, signed=True, penalty=0.001)
        offset, base = design @ beta, external @ beta
        benchmark = b.evaluate(base)
        result = dict(
            training=int(train.sum()),
            tested=int(test.sum()),
            weights=beta.tolist(),
            initial=summarize(benchmark, test),
            methods={},
        )
        for label, blocks in [('calibration', []), ('details', SPORT)]:
            if blocks:
                table = matrix(data, blocks, limit=b.rows.stop)
                inputs = np.column_stack((inputs, table[a.rows]))
                valid = np.column_stack((valid, table[b.rows]))
                del table
            for n, improvement in learn(
                inputs[i].astype('f'),
                a.winner[i].astype('f'),
                a.sizes[train],
                offset[i],
                valid[j].astype('f'),
            ):
                scores = base.copy()
                scores[j] += improvement
                row = dict(
                    **summarize(b.evaluate(scores), test), deltas=compare.paired(b, scores, base, test)
                )
                result['methods'][label + str(n)] = row
                print(experiment, label, n, round(row['hit'], 5), round(row['loss'], 6), flush=True)
        return result

    return dict(model=compare_models(False, 'model'), post=compare_models(True, 'post'))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--start', default='2022')
    parser.add_argument('--end', default='2025')
    parser.add_argument('--base', default='extended/teacher_12')
    args = parser.parse_args()
    result = run(Dataset(args.folder), args.start, args.end, args.base)
    with args.output.open('x') as out:
        json.dump(result, out, indent=2, allow_nan=False)
