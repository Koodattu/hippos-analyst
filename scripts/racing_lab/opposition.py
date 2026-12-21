"""Revalue previous fields when former opponents have run again before the prediction date."""

import argparse
from pathlib import Path

import numpy as np

from .blocks import Blocks
from .dataset import Dataset

COLUMNS = (
    'count rate wins places gallops dq beating win_surprise clock previous_support new_support '
    'support_change strongest last_grade beaten_win beaten_top beating_win won_again'
).split()


def latest_index(horse, days, known):
    """Search the settled history by (division-specific horse, date), strictly left of the race day."""
    # Adjacent keys are separated by more than the range of dates in the archive.
    width = int(np.max(days) - np.min(days)) + 2
    day = days.astype(np.int64) - int(days.min()) + 1
    key = horse.astype(np.int64) * width + day
    entries = np.flatnonzero(known & (horse > 0))
    order = entries[np.argsort(key[entries], kind='stable')]
    dates = key[order]

    def earlier(then, today):
        if not len(order):
            return np.full_like(then, -1)
        query = horse[then].astype(np.int64) * width + day[today]
        at = np.searchsorted(dates, query, side='left') - 1
        found = order[at]
        valid = (at >= 0) & (horse[then] == horse[found]) & (day[found] > day[then])
        return np.where(valid, found, -1)

    return earlier


def mean(values, valid):
    count = valid.sum(axis=1)
    return np.where(count > 0, np.where(valid, values, 0.0).sum(axis=1) / count.clip(1), np.nan)


def build(data):
    ids, starts = data.ids, data.starts[:-1]
    memory = data.load('history')
    sequence = data.load('sequence')
    horse = data.load('entities')[:, 2]
    grade = data.load('grade')[:, 2]
    earlier = latest_index(horse, sequence[:, 0], data.label('win') >= 0)

    # A runner seen in a previous race contributes only their latest intervening start.
    # The archive is retrospective. We can enforce event dates, not original publication dates.
    def measures(previous, current, n):
        rivals = starts[ids[previous], None] + np.arange(n)
        own = horse[previous, None] == horse[rivals]
        later = earlier(rivals, current[:, None])
        yes = ~own & (later != -1)
        later = later.clip(0)
        position = sequence[rivals, 1]
        who_won = sequence[later, 2]
        price = sequence[later, 13]
        past = sequence[rivals, 13]
        shift = np.log(price * sequence[later, 16]) - np.log(past * n)
        behind = yes & (position > sequence[previous, 1, None])
        ahead = yes & (position < sequence[previous, 1, None])

        def avg(column, mask=yes):
            return mean(column, mask & np.isfinite(column))

        top = np.where(yes & np.isfinite(price), price, -1.0).max(axis=1)
        return np.column_stack(
            (
                yes.sum(axis=1),
                yes.sum(axis=1) / (n - 1),
                avg(who_won),
                avg(sequence[later, 3]),
                avg(sequence[later, 4]),
                avg(sequence[later, 5]),
                avg(1 - sequence[later, 1]),
                avg(who_won - price),
                avg(sequence[later, 7] - sequence[rivals, 7]),
                avg(past),
                avg(price),
                avg(shift),
                np.where(top > 0, top, np.nan),
                avg(grade[later] - grade[rivals]),
                avg(who_won, behind),
                avg(sequence[later, 3], behind),
                avg(who_won, ahead),
                avg(who_won, yes & (sequence[rivals, 2] > 0)),
            )
        )

    first = np.full((len(ids), len(COLUMNS)), np.nan, dtype='f')
    total = np.zeros_like(first)
    count = np.zeros_like(first, dtype='i')
    for lookback in range(1, 4):
        index = memory[:, -lookback]
        sizes = np.where(index >= 0, data.sizes[ids[index]], 0)
        for size in np.unique(sizes[sizes > 0]):
            rows = np.flatnonzero(sizes == size)
            for offset in range(0, len(rows), 16000):
                i = rows[offset : offset + 16000]
                values = measures(index[i], i, size)
                if lookback == 1:
                    first[i] = values
                total[i] += np.nan_to_num(values)
                count[i] += np.isfinite(values)
    result = np.column_stack((first, np.where(count > 0, total / count.clip(1), np.nan))).astype('f')
    names = [f'{t}_{k}' for t in ('last', 'last_three') for k in COLUMNS]
    sink = Blocks(data, {'network': names})
    sink.values['network'].frombytes(result.tobytes())
    sink.save()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    args = parser.parse_args()
    build(Dataset(args.folder))
