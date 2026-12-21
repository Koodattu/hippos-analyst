"""One change at a time, fit a regularized correction to earlier out-of-time forecasts."""

import argparse
import json
from pathlib import Path

import numpy as np

from .dataset import Dataset
from .scoring import Period, rank_fit, summarize


def standardize(x, stop):
    """Use only the training prefix to select, center and scale columns."""
    values = np.asarray(x, dtype='d').copy()
    values[values == -999] = np.nan
    absent = np.isnan(values)
    keep = (~absent[:stop]).sum(axis=0) > 10
    values = values[:, keep]
    if not keep.any():
        return values
    train = values[:stop]
    lo, hi = np.nanpercentile(train, [1, 99], axis=0)
    scale = np.clip(train, lo, hi)
    mean, std = np.nanmean(scale, axis=0), np.nanstd(scale, axis=0)
    features = np.nan_to_num((values - mean) / std.clip(0.01)).clip(-4, 4)
    indicators = absent[:, keep]
    columns = np.column_stack((features, indicators))
    return columns[:, columns[:stop].std(axis=0) > 1e-6]


def columns(data, name):
    return (
        data.info['features']
        if name == 'base'
        else json.loads((data.folder / (name + '.columns.json')).read_text())['columns']
    )


def separate(data, period):
    """Small, specific hypotheses. Closely correlated sets are not independent evidence."""

    def take(name, includes=None):
        keys = columns(data, name)
        array = data.load(name)[period.rows]
        if includes is None:
            return array
        return array[:, [i for i, k in enumerate(keys) if k.startswith(tuple(includes.split()))]]

    for role in ('driver', 'trainer'):
        for family in ('life', 'last12', '30', '90', '365', 'median'):
            yield role + '_' + family, take('people', role + '_' + family)
    for pair in ('hd', 'dt', 'ht'):
        for window in ('life', 'last10'):
            yield pair + '_' + window, take('pairs', pair + '_' + window)
    for name, prefix in {
        'short': 'last3 median5 tops3 breaks3 dq3 form14 win30',
        'medium': 'median12 tops10 breaks10 dq10 form60',
        'long': 'form180 win365 place365 peak_form',
        'rest': 'starts7 starts28 starts90 starts365 cold_return previous_gap mean_rest max_rest',
        'clean': 'clean_ last_clean last_gallop last_dq',
        'early': 'first3 span',
    }.items():
        yield 'horse_' + name, take('form', prefix)
    for name, prefix in {
        'season': 'month same_season season_',
        'hour': 'hour weekday same_hour',
        'venue': 'venue_ recent_venue',
        'travel': 'today_trip km_last km28',
        'ground': 'cold_ heavy_',
        'method': 'auto_ volt_ handicap_ new_method',
        'distance': 'same_distance new_distance delta_distance',
    }.items():
        yield name, take('venue', prefix)
    for role in ('horse', 'driver', 'trainer', 'hd', 'dt', 'ht', 'lane'):
        yield 'gait_' + role, take('risk', role)
    for name in (
        'market',
        'form',
        'decisions',
        'speed',
        'relative',
        'qualifying',
        'grade',
        'rivals',
        'gear',
        'draw',
        'pace',
        'ability',
        'bridge',
        'transfer',
        'selection',
        'feedback',
        'risk',
        'people',
        'pairs',
    ):
        yield name, take(name)
    for role in ('horse', 'driver', 'trainer', 'hd', 'dt', 'last'):
        yield 'error_' + role, take('feedback', role + '_')
    for role in ('front', 'rear', 'sulky'):
        yield 'gear_' + role, take('gear', role + '_')
    for role in ('horse', 'driver', 'trainer'):
        yield role + '_circuit', take('circuit', role + 'Id_')
    for name in (
        'absences',
        'circuit',
        'draw_bias',
        'network',
        'time_raw',
        'time_going',
        'time_meeting',
        'extended_marks',
        'faults',
        'clocks',
        'simulation',
    ):
        yield name, take(name)
    for name, fragment in [
        ('opposition', 'rival_ driver_ trainer_ mixed_'),
        ('meet_again', 'rematches repeated_ peer_ last_rematch'),
        ('next_out', 'next_'),
    ]:
        yield name, take('rivals', fragment)


def adjust(training, test, z0, z1, cols, penalty=0.03):
    n = len(z0)
    design = standardize(cols, n)
    if not design.shape[1]:
        raise ValueError('No informative columns')
    w = rank_fit(design[:n], training.winner, training.sizes, penalty=penalty, signed=True, offset=z0)
    return z1 + design[n:] @ w


def examine(data, root):
    period = Period(data, '2022', '2025')
    training, test = Period(data, '2022', '2024'), Period(data, '2024', '2025')
    result = {}
    tasks = [
        ('reference/incumbent', 'current'),
        ('extended/teacher_9', 'network'),
        ('specials/public_12', 'enhanced'),
    ]
    for file, name in tasks:
        early, later = training.read(root / file), test.read(root / file)
        temp = training.fit(early)[0]
        early *= temp
        later *= temp

        def metrics(z):
            values = test.evaluate(z)
            return dict(all=summarize(values), paired=summarize(values, test.paired))

        runs = dict(unadjusted=metrics(later))
        for key, x in separate(data, period):
            runs[key] = metrics(adjust(training, test, early, later, x))
        for key in ('lead', 'gallop', 'dq', 'incident', 'place', 'clean', 'market'):
            x = period.read(root / f'treeStudy/cat_{key}')
            runs['pred_' + key] = metrics(adjust(training, test, early, later, x[:, None]))
        result[name] = runs
        benchmark = runs['unadjusted']['all']
        for k, r in sorted(runs.items(), key=lambda x: x[1]['all']['loss'])[:13]:
            print(
                name,
                k,
                round((r['all']['hit'] - benchmark['hit']) * len(test.sizes)),
                round(r['all']['loss'] - benchmark['loss'], 6),
                flush=True,
            )
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    result = examine(Dataset(args.folder), args.folder.parent)
    with args.output.open('x') as out:
        json.dump(result, out, allow_nan=False, indent=2)
