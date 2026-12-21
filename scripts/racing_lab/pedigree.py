"""Age and family sensitivity analysis. Profile coverage is retrospective and highly selected."""

import argparse
from collections import defaultdict
from itertools import groupby
from pathlib import Path

import numpy as np

from hippos_analyst import prediction_features as f, race_results, rolling
from .blocks import Blocks
from .dataset import Dataset
from .sport import NA

ROLES = ('sire', 'dam')
KEYS = ('all', 'debut', 'age', 'trip', 'start')
COLUMNS = dict(
    offspring=[
        f'{role}_{group}_{item}'
        for role in ROLES
        for group in KEYS
        for item in ('siblings', 'win', 'top', 'gallop', 'dq', 'rank')
    ],
    development=['age2', 'first_season', 'new_young', 'female_age', 'developing', 'declining'],
)


def contexts(r, e, age, n):
    d = f.number(e.get('distance'))
    return [
        ('all',),
        ('debut',) if n < 3 else None,
        ('age', min(age, 10)),
        ('trip', 0 if d < 1900 else 1 if d <= 2300 else 2),
        ('start', r['startForm']),
    ]


class Kin:
    """Each other sibling gets one vote. A frequently raced horse cannot dominate the family."""

    def __init__(self):
        self.by_horse = {}
        self.total = np.zeros(5)

    def inputs(self, h):
        n = len(self.by_horse) - int(h in self.by_horse)
        if not n:
            return [0] + [NA] * 5
        own = self.by_horse[h] if h in self.by_horse else None
        return [n, *((self.total - own[1] / own[0]) / n if own else self.total / n)]

    def observe(self, h, outcomes):
        n, previous = self.by_horse.get(h, (0, 0))
        if n:
            self.total -= previous / n
        accumulated = previous + outcomes
        self.by_horse[h] = n + 1, accumulated
        self.total += accumulated / (n + 1)


def build(data, source):
    stats = defaultdict(Kin)
    sink = Blocks(data, COLUMNS)
    for iso, batch in groupby(data.aligned(source), lambda g: g['key'][0]):
        queued = []
        for g in batch:
            division = rolling.division(g['race'])
            number = len(g['starters'])
            for e, x in zip(g['starters'], g['x'], strict=True):
                if not e.get('born'):
                    sink.append('offspring', [NA] * len(COLUMNS['offspring']))
                    sink.append('development', [NA] * len(COLUMNS['development']))
                    continue
                age = int(iso[:4]) - e['born']
                h = e['horseId']
                status = race_results.outcome(e)
                pos = status['place'] or number
                actual = np.asarray(
                    [
                        pos == 1,
                        bool(status['place'] and pos <= 3),
                        race_results.galloped(e),
                        status['kind'] == 'disqualified',
                        (number - pos) / (number - 1),
                    ]
                )
                row = []
                for role in ROLES:
                    parent = e.get(role)
                    # Always read the debut record. Only the first three starts update it.
                    for context in contexts(g['race'], e, age, x[8]):
                        if not parent:
                            row.extend([NA] * 6)
                            continue
                        group = stats[division, role, parent, context or ('debut',)]
                        row.extend(group.inputs(h))
                        if context and not g.get('unlabelled'):
                            queued.append((group, h, actual))
                sink.append('offspring', row)
                sink.append(
                    'development',
                    [
                        age**2,
                        int(x[8] == 0),
                        int(age <= 5 and x[8] < 4),
                        age if e.get('female') else 0,
                        max(0, 6 - age),
                        max(0, age - 9),
                    ],
                )
        for group, h, actual in queued:
            group.observe(h, actual)
    sink.save()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('folder', type=Path)
    args = parser.parse_args()
    build(Dataset(args.folder), args.source)
