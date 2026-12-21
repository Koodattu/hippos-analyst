"""Evaluate sequential first, second and third place forecasts without replacement."""

from itertools import combinations, permutations

import numpy as np

from . import comparisons as compare
from .ensemble import marginals
from .scoring import project_three


def joint(logits, sizes, podium):
    """Probabilities of the true and highest-probability trio, with or without order."""
    if len(logits) != sum(sizes) or min(sizes) < 3 or len(podium) != len(sizes):
        raise ValueError('Expected complete podiums')
    starts = np.r_[0, np.cumsum(sizes)[:-1]]
    result = np.zeros((len(sizes), 6))
    for n in np.unique(sizes):
        choices = np.array(list(combinations(range(n), 3)))
        orders = choices[:, list(permutations(range(3)))]
        a, b, c = orders.transpose(2, 0, 1)
        fields = np.flatnonzero(sizes == n)
        for offset in range(0, len(fields), 80):
            rows = fields[offset : offset + 80]
            z = logits[starts[rows, None] + np.arange(n)]
            weight = np.exp(np.maximum(z - z.max(axis=1, keepdims=True), -28))
            w, u, v = weight.transpose(2, 0, 1)
            w /= w.sum(axis=1, keepdims=True)
            second = u[:, b] / (u.sum(axis=1)[:, None, None] - u[:, a])
            third = v[:, c] / (v.sum(axis=1)[:, None, None] - v[:, a] - v[:, b])
            prob = w[:, a] * second * third
            actual = np.all(orders[None, :, :, :] == podium[rows, None, None, :], axis=3)
            if not np.allclose(prob.sum(axis=(1, 2)), 1.0) or not np.all(actual.sum(axis=(1, 2)) == 1):
                raise ValueError('Invalid trio probabilities or result')
            for j, (distribution, truth) in enumerate(
                [(prob, actual), (prob.sum(axis=2), actual.any(axis=2))]
            ):
                p = distribution.reshape(len(rows), -1)
                high = p.max(axis=1)
                tied = p >= high[:, None] - 1e-12
                outcome = truth.reshape(len(rows), -1)
                hits = (tied & outcome).sum(axis=1) / tied.sum(axis=1)
                result[rows, j * 3 : j * 3 + 3] = np.column_stack(
                    (hits, high, -np.log(p[outcome].clip(1e-15)))
                )
    return dict(
        n=len(sizes),
        **dict(
            zip(
                ('order', 'order_confidence', 'order_loss', 'set', 'set_confidence', 'set_loss'),
                result.mean(axis=0).tolist(),
                strict=True,
            )
        ),
    )


def scores(train, test, development, later):
    """Compare win-order lists with separate probability predictions for inclusion in the first three."""
    result = {}
    for key in ('model', 'current', 'market'):
        a, b = development[key], later[key]
        mask = train.paired if key == 'market' else None
        temp = [float(train.fit(a, mask, position=i)[0]) for i in (1, 2, 3)]
        result[key + '_temperature'] = b[:, None] * np.asarray(temp)
        result[key + '_same'] = np.tile(b[:, None], (1, 3))
    return result


def compare_places(test, cohort, methods, place):
    valid = test.complete & cohort
    keep = valid[test.ids]
    sizes = test.sizes[valid]
    truth = np.array([r['podium'] for i, r in enumerate(test.races) if valid[i]])
    result = {}
    for k, z in methods.items():
        probability = marginals(z, test.sizes)
        row = compare.trio_metrics(test, probability, valid)
        if k in ('neural', 'model_temperature', 'market_temperature', 'current_temperature'):
            row['joint'] = joint(z[keep], sizes, truth)
        result[k] = row
    if place is not None:
        raw = np.full(len(keep), np.nan)
        raw[keep] = project_three(place[keep], sizes)
        result['binary'] = compare.trio_metrics(test, raw, valid)
    return result
