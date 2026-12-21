"""Calibrated forecasts from earlier validation races. Closing prices are for diagnostics only."""

import argparse
import json
from pathlib import Path

import numpy as np
from scipy.special import expit

from . import comparisons as compare
from .dataset import Dataset
from .models import softmax
from .scoring import Period, inclusion, rank_fit
from .signals import binary_fit

TASKS = ('teacher', 'lead', 'gallop', 'dq', 'second', 'third')
WIN = ('net', 'tree', 'teacher', 'lead', 'gallop', 'dq', 'second', 'third', 'place')
PROPOSALS = dict(
    neural=('net',),
    trees=('tree',),
    dual=('net', 'tree'),
    price_proxy=('net', 'tree', 'teacher'),
    full=WIN,
    calibrated=WIN,
    interactions=(*WIN, 'rookie', 'relative', 'volatility', 'dominance'),
)


def panel(span, root, groups):
    """Construct from saved scores and pre-race context only. No current market input."""
    values = {}
    for key, files in groups.items():
        if not files or key in {*TASKS, 'market'}:
            raise ValueError(f'Bad model group {key}')
        values[key] = np.mean([span.read(root / item) for item in files], axis=0)
        if key == 'net':
            for task in TASKS:
                values[task] = np.mean([span.read(root / item, task) for item in files], axis=0)
    if not set(WIN).issubset(values):
        raise ValueError('Missing model component')
    starts, ids = span.starts, span.ids
    x = span.data.base[span.rows]
    center = values['net'] - (np.add.reduceat(values['net'], starts) / span.sizes)[ids]
    values['rookie'] = (x[:, 8] < 3) * (values['net'] - values['teacher'])
    values['relative'] = (x[:, 8] < 3) * center
    risk = expit(values['gallop'])
    values['volatility'] = center * (risk - 0.2)
    values['dominance'] = center * np.maximum.reduceat(softmax(values['net'], span.sizes), starts)[ids]
    return values


def array(values, keys):
    return np.column_stack([values[k] for k in keys])


def combine(weights, values):
    return array(values, weights) @ np.array(list(weights.values()))


def calibrate(period, values, keys, position=1, mask=None, signed=False, penalty=0.001):
    w = period.fit(array(values, keys), mask=mask, position=position, signed=signed, penalty=penalty)
    return dict(zip(keys, w.tolist(), strict=True))


def winner_weights(period, values, proposal):
    """Optionally refine very close contests among the two or three strongest contenders."""
    if proposal not in ('pair', 'triple'):
        return calibrate(
            period, values, PROPOSALS[proposal], signed=proposal in ('calibrated', 'interactions')
        )
    width = 2 if proposal == 'pair' else 3
    initial = calibrate(period, values, WIN)
    forecast = combine(initial, values)
    order = np.lexsort((-forecast, period.ids))
    rank = np.arange(len(order)) - period.starts[period.ids]
    included = np.zeros(len(order), bool)
    included[order[rank < width]] = True
    # Conditional likelihood on the fitting races in which a contender actually won.
    # At inference the correction applies to all participants with no knowledge of the result.
    modeled = included[period.winner]
    rows = included & modeled[period.ids]
    correction = rank_fit(
        array(values, WIN)[rows],
        period.winner[rows],
        period.sizes[modeled].clip(max=width),
        signed=True,
        penalty=0.005,
        offset=forecast[rows],
    )
    return {k: float(initial[k] + c) for k, c in zip(WIN, correction, strict=True)}


def recipe(period, values, proposal):
    """One frozen fit. Different conditional distributions for first, second and third."""
    win = winner_weights(period, values, proposal)
    ranks = ('net', 'second', 'third', 'teacher', 'tree', 'place', 'lead', 'gallop', 'dq')
    params = dict(
        win=win,
        second=calibrate(period, values, ranks, 2, signed=True),
        third=calibrate(period, values, ranks, 3, signed=True),
    )
    lead = period.label('lead')
    ok = lead[period.starts] >= 0
    lead_keys = [k for k in ('lead', 'lead_tree') if k in values]
    coef = rank_fit(array(values, lead_keys)[ok[period.ids]], lead[ok[period.ids]], period.sizes[ok])
    params['lead'] = dict(zip(lead_keys, coef.tolist(), strict=True))
    for k in ('gallop', 'dq'):
        names = [name for name in (k, k + '_tree') if name in values]
        a = dict(**values, constant=np.ones(len(lead)))
        names.append('constant')
        coeffs = binary_fit(period.label(k), array(a, names), penalty=0.0001)
        params[k] = dict(zip(names, coeffs.tolist(), strict=True))
    return params


def ordered_logits(params, values):
    return np.column_stack([combine(params[k], values) for k in ('win', 'second', 'third')])


def marginals(scores, sizes):
    """Unavailable for races of fewer than three. All other fields have three expected places."""
    ok = sizes >= 3
    rows = np.repeat(ok, sizes)
    out = np.full(len(rows), np.nan)
    if ok.any():
        out[rows] = inclusion(scores[rows], sizes[ok])
    return out


def predict(params, values, sizes):
    """Shared scoring path for unlabelled cards and historical evaluation."""
    ranks = ordered_logits(params, values)
    a = dict(**values, constant=np.ones(len(ranks)))
    result = dict(
        win=softmax(ranks[:, 0], sizes),
        place=marginals(ranks, sizes),
        lead=softmax(combine(params['lead'], a), sizes),
        gallop=expit(combine(params['gallop'], a)),
        dq=expit(combine(params['dq'], a)),
    )
    for k, vector in result.items():
        acceptable = (np.repeat(sizes, sizes) >= 3) if k == 'place' else np.ones(len(ranks), bool)
        v = vector[acceptable]
        if not np.isfinite(v).all() or np.any((v < 0) | (v > 1)):
            raise ValueError('Invalid event probabilities')
    return result


def retrospective(train, test, a, b, weights):
    """Evaluate the same price books, without feeding any of them to the forecast path."""

    def inputs(p, scores):
        return dict(
            market=np.log(p.market.clip(1e-14)), model=combine(weights, scores), teacher=scores['teacher']
        )

    left, right = inputs(train, a), inputs(test, b)
    results, params = {}, {}
    for name, keys in [
        ('adjusted', ('market',)),
        ('blend', ('market', 'model')),
        ('residual', ('market', 'model', 'teacher')),
    ]:
        params[name] = calibrate(train, left, keys, mask=train.paired, signed=name == 'residual')
        results[name] = combine(params[name], right)
    return results, params


def compare_recipes(early, late, a, b):
    if early.days[-1] >= late.days[0]:
        raise ValueError('Cannot select a model from its fitting dates')
    full = np.ones(len(late.days), bool)
    results = {}
    for key in (*PROPOSALS, 'pair', 'triple'):
        w = winner_weights(early, a, key)
        scores = combine(w, b)
        post, _ = retrospective(early, late, a, b, w)
        results[key] = dict(
            weights=w,
            all=compare.describe(late, scores, full),
            paired=compare.describe(late, scores, late.paired),
            with_price=compare.describe(late, post['residual'], late.paired),
        )
        print(
            key,
            *(
                round(results[key][group][metric], 5)
                for group in ('all', 'paired', 'with_price')
                for metric in ('hit', 'loss')
            ),
            flush=True,
        )
    return results


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    parser.add_argument('groups', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    data = Dataset(args.folder)
    groups = json.loads(args.groups.read_text())
    train, test = Period(data, '2022', '2024'), Period(data, '2024', '2025')
    results = compare_recipes(
        train, test, panel(train, args.folder.parent, groups), panel(test, args.folder.parent, groups)
    )
    with args.output.open('x') as out:
        json.dump(results, out, indent=2, allow_nan=False)
