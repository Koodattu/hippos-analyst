"""Screen winner strategies on 2023 and 2024. The later assessment period is inaccessible."""

import argparse
import json
from pathlib import Path

import numpy as np

from . import comparisons as compare, ensemble
from .dataset import Dataset
from .scoring import Period


class CalibrationWindow(Period):
    """Share identical scores between candidate combinations for this window only."""

    def __init__(self, data, start, end):
        super().__init__(data, start, end)
        self.saved = {}

    def read(self, stem, task=None):
        key = (stem, task)
        if key not in self.saved:
            scores = super().read(stem, task)
            scores.setflags(write=False)
            self.saved[key] = scores
        return self.saved[key]


def assess(data, plan):
    lines = {}
    both = Period(data, '2023', '2025')
    periods = [
        (CalibrationWindow(data, '2022', str(year)), CalibrationWindow(data, str(year), str(year + 1)))
        for year in (2023, 2024)
    ]
    all_fields = np.ones(len(both.days), bool)
    for name, panel in plan['panels'].items():
        groups = dict(plan['common'], **panel)
        history = {}
        for train, test in periods:
            if train.last != test.first or train.days[-1] >= test.days[0]:
                raise ValueError('Training and evaluation overlap')
            a, b = [ensemble.panel(span, data.folder.parent, groups) for span in (train, test)]
            for mode in plan['methods']:
                weights = ensemble.winner_weights(train, a, mode)
                z = ensemble.combine(weights, b)
                history.setdefault(mode, []).append(z)
        for mode, series in history.items():
            joined = np.concatenate(series)
            yearly = [
                compare.describe(p, z, np.ones(len(p.days), bool))
                for (_, p), z in zip(periods, series, strict=True)
            ]
            lines[name + '/' + mode] = dict(
                all=compare.describe(both, joined, all_fields),
                paired=compare.describe(both, joined, both.paired),
                yearly=yearly,
            )
    return lines


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    parser.add_argument('plan', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    result = assess(Dataset(args.folder), json.loads(args.plan.read_text()))
    with args.output.open('x') as out:
        json.dump(result, out, indent=2, allow_nan=False)
    for title, record in sorted(result.items(), key=lambda z: (-z[1]['all']['hit'], z[1]['all']['loss']))[
        :12
    ]:
        print(
            title,
            record['all']['hits'],
            record['paired']['hits'],
            round(record['all']['loss'], 6),
            *(int(y['hits']) for y in record['yearly']),
        )
