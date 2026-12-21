"""Within-horse weather effects on surprises relative to prior event-time predictions."""

import argparse
import json
from pathlib import Path

import numpy as np
from scipy.special import expit

from .dataset import Dataset
from .models import softmax
from .signals import Evidence
from .weather_analysis import read_audit


class Prior:
    """Cumulative information within an entity, excluding every event on the target date."""

    def __init__(self, entities, days):
        self.order = np.argsort(entities, kind='stable')
        codes, dates = entities[self.order], days[self.order]
        changed = codes[1:] != codes[:-1]
        new_day = changed | (dates[1:] != dates[:-1])
        idx = np.arange(len(codes))
        self.start = np.maximum.accumulate(idx * np.r_[True, changed])
        self.end = np.maximum.accumulate(idx * np.r_[True, new_day])
        self.start[codes == 0] = self.end[codes == 0]

    def sums(self, values):
        total = np.zeros((len(values) + 1, values.shape[1]))
        np.cumsum(values[self.order], axis=0, out=total[1:])
        out = np.empty_like(total[:-1])
        out[self.order] = total[self.end] - total[self.start]
        return out

    def sensitivity(self, condition, outcome, forecast, prior=4.0):
        """Shrink within-runner slopes towards zero, then compare the forecast with prior exposure."""
        valid = np.isfinite(condition) & np.isfinite(outcome)
        x, y = np.where(valid, condition, 0.0), np.where(valid, outcome, 0.0)
        m = self.sums(np.column_stack((valid, x, y, x * y, x * x)))
        n, sx, sy, sxy, sxx = m.T
        mean = sx / n.clip(1)
        slope = (sxy - mean * sy) / (prior + np.maximum(0.0, sxx - mean * sx))
        return np.where((n >= 2) & np.isfinite(forecast), (forecast - mean) * slope, 0.0)


def results(evidence):
    p = evidence.p
    chance = softmax(evidence.raw, p.sizes)
    # Expected fraction of the field beaten under the paired choice model.
    expectation = np.zeros(len(chance))
    for size in np.unique(p.sizes):
        idx = p.starts[p.sizes == size, None] + np.arange(size)
        a = chance[idx]
        odds = a[:, :, None] / (a[:, :, None] + a[:, None, :])
        expectation[idx] = (odds.sum(axis=2) - 0.5) / (size - 1)
    sequence = evidence.load('sequence')
    km = sequence[:, 7]
    norm = evidence.load('base')[:, 16]
    gap = np.where((norm > 0) & (p.label('gallop') == 0), (km - norm).clip(-5.0, 6.0), np.nan)
    daily = np.add.reduceat(np.nan_to_num(gap), p.starts) / np.add.reduceat(np.isfinite(gap), p.starts).clip(
        1
    )
    return dict(
        order=(1 - sequence[:, 1]) - expectation,
        win=p.winner - chance,
        clock=gap - daily[p.ids],
        gallop=p.label('gallop') - expit(evidence.gait),
        dq=p.label('dq') - expit(evidence.dq),
    )


def weather(w, p, prefix):
    def value(key):
        return w[prefix + '_' + key][p.first : p.last][p.ids]

    def flag(x, level):
        return np.where(np.isfinite(x), x >= level, np.nan)

    t = value('t')
    return [
        (t / 10).clip(-2, 3),
        flag(value('r'), 0.2),
        flag(value('w'), 20),
        flag(value('6h'), 1.0),
        flag(-t, 0),
    ]


def study(evidence, w):
    p = evidence.p
    y = results(evidence)
    prediction = weather(w, p, 'forecast')
    measured = weather(w, p, 'measured')
    paired = [np.isfinite(x) & np.isfinite(z) for x, z in zip(prediction, measured, strict=True)]
    dates = evidence.load('sequence')[:, 0]
    entities = evidence.load('entities')
    prior = Prior(entities[:, 2], dates)
    has = np.isfinite(prediction[0][p.starts])
    history = {}
    for key, source in [('expected', prediction), ('actual', measured), ('long', measured)]:
        designs = []
        for j, x in enumerate(source):
            past = x if key == 'long' else np.where(paired[j], x, np.nan)
            designs.extend(prior.sensitivity(past, v, prediction[j]) for v in y.values())
        history[key] = np.column_stack(designs).astype('f')
    for key, actor in [('driver', 0), ('trainer', 1)]:
        role = Prior(entities[:, actor], dates)
        features = [
            role.sensitivity(measured[j], v, prediction[j], prior=12)
            for j in (0, 1, 3, 4)
            for v in (y['order'], y['gallop'])
        ]
        history[key] = np.column_stack(features).astype('f')
    prior_surface = [w[k][p.first : p.last][p.ids] for k in ('heavy', 'winter')]
    history['official'] = np.column_stack(
        [
            prior.sensitivity(x, v, estimate)
            for x, estimate in zip(prior_surface, prediction[-2:], strict=True)
            for v in y.values()
        ]
    )
    history['weather_clock'] = history['long'][:, 2::5]
    history['rain'] = history['long'][:, np.r_[5:10, 15:20]]
    history['all'] = np.column_stack([history[k] for k in ('long', 'driver', 'trainer', 'official')])
    return evidence.test(
        has & (p.days < '2025'), has & (p.days >= '2025'), history, penalty=0.005, risks=True
    )


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--alternate', type=Path)
    args = parser.parse_args()
    dataset = Dataset(args.folder)
    if args.alternate:
        dataset.folder = args.alternate / 'blocks'
    audit = read_audit(dataset)
    dataset.folder = args.folder
    report = study(Evidence(dataset), audit)
    with args.output.open('x') as out:
        json.dump(report, out, allow_nan=False, indent=2)
    print(report['n'], report['baseline'])
    for k, item in report['tests'].items():
        print(
            k,
            round(item['wins'] - report['n'] * report['baseline']['hit']),
            round(item['loss'] - report['baseline']['loss'], 5),
        )
