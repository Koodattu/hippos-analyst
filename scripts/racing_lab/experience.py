"""History in capped races, and separate evidence from related divisions.

Keep every rating and every per-start earning total within its original division.
Do not infer eligibility or true career earnings from an incomplete archive.
"""

import argparse
from collections import defaultdict
from itertools import groupby
from pathlib import Path

import numpy as np

from hippos_analyst import rolling
from .blocks import Blocks
from .dataset import Dataset
from .strength import COLD

CLASS = (
    'observed_earnings density12 span12 earnings_recent_frac '
    'obs_vs_cap mean_vs_cap recent_vs_cap change_cap change_prize '
    'last_capped days_capped old_cap prize_vs_cap high_cap_distance '
    'change_mark first_mark n_smaller_cap n_larger_cap times_paid'
).split()
LINK = (
    'n rest fresher prior_driver prior_trainer handicap km recent_km placing win '
    'recent_win recent_top recent_dq breakdown support previous_support leader purse_change '
    'earnings earnings_per_start driver trainer prior_ability prior_book'
).split()


def sources(div):
    breed, mounted = div
    other = (COLD[breed], mounted) if breed in COLD else None
    return [other, (breed, not mounted)]


def pointers(data, source):
    """Only store one earlier index per division. Fetch the rest via the same-code history."""
    older = np.full((len(data.ids), 2), -1, dtype=np.int32)
    previous = {}
    seen = defaultdict(int)
    i = 0
    for _, day in groupby(data.aligned(source), lambda g: g['key'][0]):
        update = []
        for g in day:
            div = rolling.division(g['race'])
            related = sources(div)
            for e in g['starters']:
                h = e['horseId']
                for j, channel in enumerate(related):
                    if channel is not None:
                        older[i, j] = previous.get((channel, h), -1)
                        if older[i, j] >= 0:
                            seen[j] += 1
                if not g.get('unlabelled'):
                    update.append(((div, h), i))
                i += 1
        previous.update(update)
    if i != len(older):
        raise ValueError('Misaligned history')
    print('Previous evidence by channel', dict(seen))
    return older


def summaries(data, other):
    seq = data.load('sequence')
    h = data.load('history')
    grade = data.load('grade')
    ratings = data.load('ratings')
    # Timestamp and role equality are the only current inputs taken from the result ledger.
    x = data.base
    rows = np.flatnonzero(other >= 0)
    out = np.full((len(x), len(LINK)), np.nan, dtype='f')
    out[:, 0] = 0.0
    for offset in range(0, len(rows), 30000):
        a = rows[offset : offset + 30000]
        last = other[a]
        history = np.column_stack((h[last, -4:], last))
        day = seq[a, 0]
        if (seq[last, 0] >= day).any() or (data.label('win')[last] < 0).any():
            raise ValueError('Invalid earlier event')
        valid = history >= 0

        def recent(col):
            values = seq[history, col]
            ok = valid & np.isfinite(values)
            n = ok.sum(axis=1)
            return np.where(n > 0, np.where(ok, values, 0.0).sum(axis=1) / n.clip(1), np.nan)

        n = x[last, 8] + 1
        income = x[last, 8] * x[last, 20] + np.expm1(seq[last, 12])
        rest = day - seq[last, 0]
        same = (seq[a, -2:] == seq[last, -2:]) & (seq[a, -2:] != 0)
        values = [
            n,
            rest,
            (x[a, 10] < 0) | (rest < x[a, 10]),
            *same.T,
            seq[last, 9],
            seq[last, 7],
            recent(7),
            recent(1),
            seq[last, 2],
            recent(2),
            recent(3),
            recent(5),
            recent(4),
            recent(13),
            seq[last, 13],
            recent(15),
            grade[last, 2] - grade[a, 2],
            income,
            income / n,
            x[last, 24],
            x[last, 26],
            ratings[last, 0],
            ratings[last, 15],
        ]
        out[a] = np.column_stack(values)
    return out


def class_path(data):
    seq = data.load('sequence')
    grade = data.load('grade')
    x = data.base
    h = data.load('history')
    rows = np.empty((len(x), len(CLASS)), dtype='f')
    for offset in range(0, len(x), 30000):
        a = slice(offset, offset + 30000)
        priors = h[a]
        valid = priors >= 0
        day = seq[a, 0]
        if (valid & (seq[priors, 0] >= day[:, None])).any():
            raise ValueError('Future class in history')
        money = x[a, 8] * x[a, 20]
        cap = grade[a, 1]
        earlier = np.where(valid, grade[priors, 1], np.nan)
        paid = (seq[priors, 12] > 0) & valid
        marked = np.isfinite(earlier)
        index = np.max(np.where(marked, priors, -1), axis=1)
        old = np.where(index >= 0, grade[index, 1], np.nan)
        span_days = np.where(valid, day[:, None] - seq[priors, 0], 0).max(axis=1)
        duration = np.where(x[a, 8] > 0, span_days, np.nan)
        n = valid.sum(axis=1)
        first = np.where(valid, priors, len(x)).min(axis=1).clip(max=len(x) - 1)
        last = priors[:, -1]
        rows[a] = np.column_stack(
            (
                money,
                n * 365 / (duration + 30),
                duration,
                grade[a, 12] / (1 + money),
                money / cap,
                x[a, 20] / cap,
                x[a, 21] / cap,
                np.log(cap / old),
                np.where(last >= 0, grade[a, 2] - grade[last, 2], np.nan),
                marked[:, -1],
                np.where(index >= 0, day - seq[index, 0], np.nan),
                old,
                grade[a, 0] / cap,
                np.where(index >= 0, np.log(np.fmax.reduce(earlier, axis=1) / cap), np.nan),
                np.where(last >= 0, x[a, 2] - x[last, 2], np.nan),
                np.where(n > 0, x[first, 2], np.nan),
                (earlier < cap[:, None]).sum(axis=1),
                (earlier > cap[:, None]).sum(axis=1),
                paid.sum(axis=1),
            )
        )
    return rows


def build(data, source):
    older = pointers(data, source)
    for name, columns, table in [
        ('class_path', CLASS, class_path(data)),
        ('related_cold', LINK, summaries(data, older[:, 0])),
        ('related_method', LINK, summaries(data, older[:, 1])),
    ]:
        sink = Blocks(data, {name: columns})
        sink.values[name].frombytes(table.tobytes())
        sink.save()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('folder', type=Path)
    args = parser.parse_args()
    build(Dataset(args.folder), args.source)
