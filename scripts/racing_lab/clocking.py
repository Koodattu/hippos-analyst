"""Restore verified pony times, model handicap costs and separate different kinds of break."""

import argparse
import math
from collections import Counter, defaultdict, deque
from itertools import groupby
from pathlib import Path
from statistics import median

import numpy as np

from hippos_analyst import prediction_features as f, race_results, rolling
from .blocks import Blocks
from .dataset import Dataset
from .sport import avg, med, NA, recent, seconds

SPLITS = (
    'lead named_later lost_lead fast_opening slow_finish early_again later_win '
    'lead_changed won_behind leader_fast win_fast win_slow'
).split()
CODES = ('hpl hll hlo hml other_dq unfinished recovered break_win dq_rank dq_km').split()
SPEED = (
    'n last median best fastest_n median_absolute_deviation same_start same_trip recent '
    'expected fast average_trip same_mark median_gap last_gap last_recovery'
).split()
COLUMNS = dict(
    extended_marks=SPLITS,
    faults=[
        f'{kind}_{period}_{code}'
        for kind in ('horse', 'driver', 'trainer')
        for period in ('short', 'long')
        for code in CODES
    ],
    clocks=SPEED,
    pony=SPEED,
    simulation='p margin favourite margin_fast margin_same projected_rank time_uncertainty'.split(),
)


def measured(r, e):
    if not race_results.outcome(e)['place']:
        return None
    original = f.kilometre_seconds(e.get('kilometerTime'))
    if original or r['startType'] != 'PONI':
        return original
    km, actual = seconds(e.get('kilometerTime')), seconds(e.get('totalTime'))
    d = f.number(e.get('distance'))
    if km > 180 and d > 0 and abs(km - actual * 1000 / d) < 0.2:
        return km
    return None


def split_history(events):
    if not events:
        return [NA] * len(SPLITS)
    starts = [v for v in events if v[0]]
    behind = [v for v in events if v[1]]
    fast = [v for v in events if v[4] < -1]
    slow = [v for v in events if v[4] > 1]
    return [
        avg([v[0] for v in events]),
        avg([v[1] for v in events]),
        avg([v[2] for v in starts]),
        avg([v[4] for v in events]),
        avg([v[5] for v in events]),
        events[-1][0],
        avg([v[3] for v in behind]),
        avg([v[2] for v in events]),
        avg([v[3] for v in events if not v[0]]),
        avg([v[4] for v in starts]),
        avg([v[3] for v in fast]),
        avg([v[3] for v in slow]),
    ]


def fault(runner, n):
    result = race_results.outcome(runner)
    code = result.get('code', '')
    broke = race_results.galloped(runner)
    place = result.get('recorded_position')
    km = f.kilometre_seconds(runner.get('kilometerTime'))
    return [
        *(int(code == k) for k in CODES[:4]),
        int(code not in CODES[:4] and result['kind'] == 'disqualified'),
        int(result['kind'] == 'nonfinish'),
        int(broke and bool(result['place'])),
        int(broke and result['place'] == 1),
        (n - place) / (n - 1) if place and 1 <= place <= n else NA,
        km if km and result['kind'] == 'disqualified' else NA,
    ]


def fault_rates(history):
    if not history:
        return [0.0] * (len(CODES) - 2) + [NA, NA]
    return [
        *(sum(v) / (len(history) + 3) for v in list(zip(*history))[:-2]),
        *(med([row[k] for row in history if math.isfinite(row[k])]) for k in (-2, -1)),
    ]


def speed_history(times, form, base, distance):
    if not times:
        return [NA] * len(SPEED)
    values = [v[0] for v in times]
    recent_km = values[-6:]
    usual = median(recent_km)
    start = [v[0] for v in times if v[1] == form]
    similar = [v[0] for v in times if abs(v[2] - distance) <= 200]
    marked = [v[0] for v in times if abs(v[3] - (distance - base)) < 10]
    gaps = [v[4] for v in times if math.isfinite(v[4])]
    steady = [v[0] for v in times if not v[5]]
    return [
        len(times),
        values[-1],
        usual,
        min(values),
        min(recent_km),
        median(abs(v - usual) for v in recent_km),
        med(start[-6:]),
        med(similar[-6:]),
        avg(values[-3:]),
        usual * distance / base,
        min(recent_km) * distance / base,
        med(similar[-6:]) * distance / base,
        med(marked[-6:]) * distance / base,
        med(gaps[-5:]),
        recent(gaps),
        recent(steady),
    ]


def simulate(data, clocks):
    """Fixed-seed hypothetical performances for a field, grouped by field size."""
    x = data.base
    rows = np.zeros((len(data.ids), len(COLUMNS['simulation'])), 'f')
    risk = data.load('risk')[:, 2]
    for n in np.unique(data.sizes):
        # Separate streams for size and event type keep earlier fields identical on append.
        clock = np.random.default_rng([413, int(n)])
        faults = np.random.default_rng([577, int(n)])
        field_rows = data.starts[:-1][data.sizes == n, None] + np.arange(n)
        for offset in range(0, len(field_rows), 256):
            idx = field_rows[offset : offset + 256]
            pace = clocks[idx, 9]
            enough = np.isfinite(pace)
            known = np.nan_to_num(pace).sum(axis=1) / enough.sum(axis=1).clip(1)
            mean = np.where(enough, pace, known[:, None])
            expected = np.where(np.isfinite(clocks[idx, 11]), clocks[idx, 11], mean)
            fast = np.where(enough, clocks[idx, 10], mean)
            center = 0.5 * mean + 0.25 * expected + 0.25 * fast
            floor = np.select([x[idx, 6] == 3, x[idx, 6] == 4, x[idx, 6] == 0], [3.0, 1.9, 0.95], default=1.4)
            std = np.nan_to_num(1.48 * clocks[idx, 5], nan=0.0).clip(floor, 4 * floor)
            # Strongly shrink starters with little history. Incidents are probabilistic.
            weight = np.nan_to_num(clocks[idx, 0]).clip(0, 5) / 5
            center = center * weight + center.mean(axis=1, keepdims=True) * (1 - weight)
            shape = (*idx.shape, 160)
            sample = center[:, :, None] + clock.standard_normal(shape) * std[:, :, None]
            sample += (faults.random(shape) < risk[idx, None]) * 1000
            chance = (sample == sample.min(axis=1, keepdims=True)).mean(axis=2)
            rank = (center[:, :, None] > center[:, None, :]).sum(axis=2) / n
            rows[idx] = np.stack(
                (
                    chance,
                    center - center.mean(axis=1, keepdims=True),
                    center - center.min(axis=1, keepdims=True),
                    fast - fast.mean(axis=1, keepdims=True),
                    expected - expected.mean(axis=1, keepdims=True),
                    rank,
                    std,
                ),
                axis=-1,
            )
            rows[idx[~enough], 1:] = NA
    return rows


def build(data, source):
    sink = Blocks(data, COLUMNS)
    faults = defaultdict(lambda: deque(maxlen=50))
    times = defaultdict(lambda: deque(maxlen=16))
    splits = defaultdict(lambda: deque(maxlen=10))
    counts = Counter()
    for iso, batch in groupby(data.aligned(source), lambda g: g['key'][0]):
        groups = list(batch)
        updates = []
        for g in groups:
            r, es = g['race'], g['starters']
            div = rolling.division(r)
            form, base = r['startForm'], f.number(r['baseDistance'])
            raw = [measured(r, e) for e in es]
            best = min(
                (k * f.number(e.get('distance')) / base for k, e in zip(raw, es, strict=True) if k),
                default=NA,
            )
            mid = med([v for v in raw if v])
            marks = r['marks']
            for e, km in zip(es, raw, strict=True):
                key = div, e['horseId']
                roles = [(div, role, e.get(role)) for role in ('horseId', 'driverId', 'trainerId')]
                previous = []
                for party in roles:
                    history = list(faults[party]) if party[-1] else []
                    for records in [history[-5:], history]:
                        previous.extend(fault_rates(records))
                sink.append('faults', previous)
                sink.append('extended_marks', split_history(splits[key]))
                d = f.number(e.get('distance'))
                speed = speed_history(times[key], form, base, d)
                sink.append('clocks', speed)
                sink.append('pony', speed if r['startType'] == 'PONI' else [NA] * len(speed))
                if g.get('unlabelled'):
                    continue
                event = fault(e, len(es))
                for party in roles:
                    if party[-1]:
                        updates.append((faults[party], event))
                if km:
                    counts['valid'] += 1
                    counts['restored'] += int(km > 180)
                    updates.append(
                        (times[key], (km, form, d, d - base, km * d / base - best, race_results.galloped(e)))
                    )
                if 2 <= len(marks) <= 5 and marks[0][1] and math.isfinite(mid):
                    num = str(e['programNumber'])
                    second = {v[1] for v in marks[1:] if v[1]}
                    updates.append(
                        (
                            splits[key],
                            (
                                int(marks[0][1] == num),
                                int(num in second),
                                int(bool(second)),
                                int(race_results.winner(e)),
                                marks[0][0] - mid,
                                marks[-1][0] - mid,
                            ),
                        )
                    )
        for memory, value in updates:
            memory.append(value)
    clocks = np.frombuffer(sink.values['clocks'], dtype='f').reshape(-1, len(SPEED))
    sink.values['simulation'].frombytes(simulate(data, clocks).tobytes())
    sink.save()
    print(counts)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('folder', type=Path)
    args = parser.parse_args()
    build(Dataset(args.folder), args.source)
