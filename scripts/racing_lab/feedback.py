"""Learn from *previous* out-of-time misses. Never use same-day predictions as history."""

import argparse
from collections import defaultdict
from datetime import date
from itertools import groupby
from pathlib import Path

import numpy as np
from scipy.special import expit

from hippos_analyst import rolling
from .blocks import Blocks
from .dataset import Dataset
from .models import softmax
from .scoring import Period


FIELDS = (
    'win_miss market_miss log_gap p_gap ignored favourite both model_only '
    'market_only neither expected_gallop expected_dq expected_lead'
).split()
COLUMNS = dict(
    feedback=[
        f'{party}_{key}'
        for party in ('horse', 'driver', 'trainer', 'hd', 'dt')
        for key in ['weight', *FIELDS]
    ]
    + [f'last_{key}' for key in FIELDS]
)


def warmup(data):
    """Same initial 500-race learning period as the production replay."""
    from bisect import bisect_right

    return data.days[bisect_right(data.days, data.days[499])]


def fold_series(data, folder, stem, task=None, through='2027', epoch=12):
    """Match every score to the correct earlier fit, with no gaps or duplicate races."""
    start = warmup(data)
    year = int(start[:4])
    years = [str(n) for n in range(year + 1 + year % 2, int(through[:4]) + 1, 2)]
    edges = [start, *[y for y in years if y < through], through]
    output = []
    for left, right in zip(edges, edges[1:]):
        p = Period(data, left, right)
        path = folder / (stem + left[:4] + (f'_{epoch}' if epoch else ''))
        output.append(p.read(path, task))
    return np.concatenate(output)


def past_errors(data, folder):
    """Current race mistakes are *targets*. The caller stores them after scoring the date."""
    cutoff = data.info['before']
    p = Period(data, warmup(data), cutoff)
    return from_scores(p, historical_scores(data, folder))


def historical_scores(data, folder):
    return np.column_stack(
        [
            fold_series(data, folder, 'teacher', key, through=data.info['before'])
            for key in (None, 'teacher', 'gallop', 'dq', 'lead')
        ]
    )


def from_scores(p, scores):
    data = p.data
    score, teacher, *heads = scores.T
    model = softmax(score, p.sizes)
    estimated = softmax(teacher, p.sizes)
    price = p.market
    truth = p.winner.astype(float)
    pick = model == np.maximum.reduceat(model, p.starts)[p.ids]
    fav = price == np.maximum.reduceat(price, p.starts)[p.ids]
    clear = p.paired & (np.add.reduceat(pick, p.starts) == 1) & (np.add.reduceat(fav, p.starts) == 1)
    selected = (pick | fav) & clear[p.ids]
    model_ok, market_ok = pick[p.winner][p.ids], fav[p.winner][p.ids]

    def priced(x):
        return np.where(price > 0, x, np.nan)

    def pair(x):
        return np.where(selected, x, np.nan)

    lead = p.label('lead')
    rows = np.column_stack(
        (
            truth - model,
            priced(truth - price),
            priced(np.log(price.clip(1e-8) / estimated.clip(1e-8)).clip(-4, 4)),
            priced(price - model),
            priced((price < 0.05) & p.winner),
            priced(fav),
            pair(model_ok & market_ok),
            pair(model_ok & ~market_ok),
            pair(~model_ok & market_ok),
            pair(~model_ok & ~market_ok),
            p.label('gallop') - expit(heads[0]),
            p.label('dq') - expit(heads[1]),
            np.where(lead >= 0, lead - softmax(heads[2], p.sizes), np.nan),
        )
    )
    if rows.shape != (len(p.ids), len(FIELDS)):
        raise ValueError('Missing prior scores')
    rows[~np.isfinite(model)] = np.nan
    # No predictions before the warm-up cutoff.
    return np.pad(rows, ((p.rows.start, len(data.ids) - p.rows.stop), (0, 0)), constant_values=np.nan)


class Residuals:
    """Exponentially weighted statistics. Unobserved prices are never zero surprises."""

    def __init__(self):
        self.day = 0
        self.sums = np.zeros(len(FIELDS))
        self.mass = np.zeros(len(FIELDS))
        self.last = np.full(len(FIELDS), np.nan)

    def inputs(self, day):
        if self.day >= day:
            raise ValueError('Current-day error in runner features')
        shrink = 2 * 2 ** (min(day - self.day, 3600) / 90)
        return [self.mass[0] * 2 / shrink, *(self.sums / (self.mass + shrink))]

    def observe(self, day, row):
        discount = 2 ** ((self.day - day) / 90)
        self.sums *= discount
        self.mass *= discount
        valid = np.isfinite(row)
        self.sums[valid] += row[valid]
        self.mass += valid
        self.day, self.last = day, row


def build(data, source, folder):
    write_history(data, source, past_errors(data, folder))


def write_history(data, source, errors):
    stop = data.starts[data.cut(data.info['before'])]
    if errors.shape != (len(data.ids), len(FIELDS)) or not np.isnan(errors[stop:]).all():
        raise ValueError('Historical mistakes must end before the open cards')
    sink = Blocks(data, COLUMNS)
    records = defaultdict(Residuals)
    index = 0
    for iso, batch in groupby(data.aligned(source), lambda g: g['key'][0]):
        day = date.fromisoformat(iso).toordinal()
        observed = []
        for g in batch:
            division = rolling.division(g['race'])
            for e in g['starters']:
                h, d, t = (e.get(k) for k in ('horseId', 'driverId', 'trainerId'))
                keys = [('horse', h), ('driver', d), ('trainer', t), ('hd', h, d), ('dt', d, t)]
                values = []
                for key in keys:
                    if not all(key[1:]):
                        values.extend([0] * (len(FIELDS) + 1))
                        continue
                    state = records[division, key]
                    values.extend(state.inputs(day))
                    if np.isfinite(errors[index, 0]):
                        observed.append((state, errors[index]))
                sink.append('feedback', [*values, *records[division, keys[0]].last])
                index += 1
        for state, row in observed:
            state.observe(day, row)
    sink.save()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('folder', type=Path)
    parser.add_argument('walk', type=Path)
    args = parser.parse_args()
    build(Dataset(args.folder), args.source, args.walk)
