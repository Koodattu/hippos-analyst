"""Audit scheduled and recorded starts, card age and historical availability. Diagnostics only."""

import argparse
import json
from pathlib import Path

import numpy as np

from hippos_analyst import prediction_features as f
from . import comparisons as compare, ensemble
from .dataset import Dataset
from .scoring import Period


def stamps(race):
    scheduled = f.scheduled_at(race)
    actual = f.scheduled_at(dict(race, plannedTime=race.get('actualTime') or 'invalid'))
    if not scheduled or not actual or abs(actual - scheduled) > 7200:
        actual = None
    before = race.get('before')
    latest = max(before[k] for k in ('field_at', 'meeting_at', 'card_at')) if before else None
    strict = bool(before and actual and latest <= min(scheduled, actual) - 300)
    return (
        scheduled,
        actual,
        before['field_at'] if before else None,
        latest,
        race.get('result_seen'),
        bool(before),
        bool(before and before.get('same')),
        strict,
        race.get('startType') == 'TOTO',
    )


def distribution(x):
    valid = x[np.isfinite(x)]
    return (
        dict(
            n=len(valid),
            median=float(np.median(valid)),
            p95=float(np.percentile(valid, 95)),
            p05=float(np.percentile(valid, 5)),
        )
        if len(valid)
        else dict(n=0)
    )


def timing(data, source, protocol):
    times = np.asarray([stamps(g['race']) for g in data.aligned(source)], dtype=float)
    scheduled, actual, field, latest, seen = times[:, :5].T
    before, same, strict, toto = times[:, 5:].astype(bool).T
    if not np.array_equal(same, [row['same'] for row in data.races]):
        raise ValueError('Different source of pre-race evidence')
    delay = (actual - scheduled) / 60

    def describe(mask):
        p = delay[mask]
        return dict(
            total=int(mask.sum()),
            scheduled=int(np.isfinite(scheduled[mask]).sum()),
            **distribution(p),
            early=int((p < 0).sum()),
            early5=int((p <= -5).sum()),
            late5=int((p >= 5).sum()),
            late15=int((p >= 15).sum()),
        )

    train, start, end = protocol['dates']
    p = Period(data, start, end)
    if before[: p.first].any() or before[p.last :].any():
        raise ValueError('Expected pre-race captures within the later comparison only')
    recent = np.zeros(len(times), bool)
    recent[p.first : p.last] = True
    result = dict(
        times={
            k: describe(mask)
            for k, mask in [
                ('archive', np.ones(len(times), bool)),
                ('recent', recent),
                ('toto', recent & toto),
                ('before', before),
                ('matched', same),
            ]
        }
    )
    summary = {}
    history = data.load('history')
    scores = {
        name: p.read(data.folder.parent / stems[0])
        for name, stems in protocol['test'].items()
        if name in ('leader', 'current', 'expanded')
    }

    def panel(span, side):
        return {
            key: np.mean([span.read(data.folder.parent / stem) for stem in protocol[side][key]], axis=0)
            for key in ('net', 'tree')
        }

    early = Period(data, train, start)
    weights = ensemble.winner_weights(early, panel(early, 'fit'), protocol['proposal'])
    scores['model'] = ensemble.combine(weights, panel(p, 'test'))
    scores['market'] = np.log(p.market.clip(1e-14))
    if not same.any():
        raise ValueError('No matching captured fields to audit')
    pointers = np.zeros((len(data.races), 3), dtype='i')
    for i in np.flatnonzero(same):
        h = history[data.starts[i] : data.starts[i + 1]]
        past = data.ids[h[h >= 0]]
        if any(data.days[j] >= data.days[i] for j in past):
            raise ValueError('Later race present in runner history')
        cutoff = min(scheduled[i], actual[i]) - 300 if strict[i] else scheduled[i] - 300
        pointers[i] = (len(past), (~np.isfinite(seen[past])).sum(), (seen[past] > cutoff).sum())
    # This can rule out known late versions, but never proves the remaining
    # history was accessible then. Missing timestamps remain counted as unknown.
    for k, mask in [
        ('matched', same),
        ('strict', strict & same),
        ('filtered', strict & same & (pointers[:, 2] == 0)),
    ]:
        total, unknown, late = pointers[mask].sum(axis=0).tolist()
        counts = dict(
            pointers=total, unknown=unknown, late=late, fields_with_late=int((pointers[mask, 2] > 0).sum())
        )
        fields = mask[p.first : p.last]
        priced = fields & p.paired
        summary[k] = dict(
            n=int(fields.sum()),
            runner_age=distribution((scheduled - field)[mask] / 60),
            latest_lead=distribution((actual - latest)[mask] / 60),
            history=counts,
            all={key: compare.describe(p, s, fields) for key, s in scores.items() if key != 'market'}
            if fields.any()
            else {},
            priced={key: compare.describe(p, s, priced) for key, s in scores.items()} if priced.any() else {},
        )
    result['evidence'] = summary
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    parser.add_argument('source', type=Path)
    parser.add_argument('protocol', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    result = timing(Dataset(args.folder), args.source, json.loads(args.protocol.read_text()))
    with args.output.open('x') as out:
        json.dump(result, out, indent=2, allow_nan=False)
    print(result['times'])
