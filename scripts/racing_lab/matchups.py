"""What stands out in this field? Compare with the strongest *other* runner and count conflicting signals."""

import argparse
from pathlib import Path

import numpy as np

from .blocks import Blocks
from .dataset import Dataset
from .probes import columns

# Positive values always point in the direction represented by the statistic.
# Negative signs orient speed and fault measures consistently for the consensus experiment.
VIEWS = {
    'company': {
        'grade': 'earnings30 earnings90 high_class_starts wins_same_or_up avg_first3_prize',
        'ability': 'merit clock next_score last_merit last_clock merit_peak',
        'form': 'form14 form180 median5 tops3 place365',
    },
    'fitness': {
        'clocks': '-same_start -same_trip -expected -fast -median_gap -last_recovery',
        'time_meeting': '-expected -fastest -mean_three',
        'speed': '-clean_speed -last_total_gap -speed_best60',
        'simulation': 'p -time_uncertainty',
    },
    'people_field': {
        'people': 'driver_30_wins driver_90_strength trainer_30_wins trainer_90_strength',
        'selection': 'driver_strength trainer_strength hd_strength dt_strength ht_strength',
        'risk': '-horse_break -driver_break -trainer_break -horse_dq',
        'decisions': 'driver_form_delta trainer_form_delta',
    },
    'past_book': {
        'market': 'last_share median_share recent_share last_log_support max_implied_level',
        'ability': 'market last_market market_peak',
        'selection': 'driver_book trainer_book hd_book dt_book ht_book',
        'feedback': 'horse_log_gap horse_win_miss',
    },
}


def relative(values):
    """Field x starter x statistic. Tied ranks share credit and unknown comparisons stay missing."""
    v = np.asarray(values, dtype='f')
    mask = np.isfinite(v)
    n = mask.sum(axis=1, keepdims=True)
    total = np.where(mask, v, 0.0).sum(axis=1, keepdims=True)
    diff = np.where(mask, v - total / n.clip(1), 0.0)
    var = np.square(diff).sum(axis=1, keepdims=True) / n.clip(1)
    z = diff / np.sqrt(var).clip(0.0001)
    above = (v[:, None, :, :] > v[:, :, None, :]).sum(axis=2)
    tied = (v[:, None, :, :] == v[:, :, None, :]).sum(axis=2) - 1
    score = 1 - (above + tied / 2) / (n - 1).clip(1)
    top = np.sort(np.where(mask, v, -np.inf), axis=1)[:, -2:]
    strongest_other = np.where(v == top[:, 1:2], top[:, :1], top[:, 1:2])
    gap = v - strongest_other
    return np.where((mask & (n >= 2))[..., None], np.stack((score, z, gap), axis=-1), np.nan).astype('f')


def compare(data, config):
    names, values = [], []
    for block, selected in config.items():
        labels = columns(data, block)
        features = data.load(block)
        for key in selected.split():
            column = key.lstrip('-')
            x = features[:, labels.index(column)]
            values.append(-x if key.startswith('-') else x)
            names.append(block + '_' + column)
    inputs = np.column_stack(values)
    result = np.empty((*inputs.shape, 3), dtype='f')
    for size in np.unique(data.sizes):
        matches = data.starts[:-1][data.sizes == size, None] + np.arange(size)
        for i in range(0, len(matches), 512):
            rows = matches[i : i + 512]
            result[rows] = relative(inputs[rows])
    return names, result


def consensus(scores):
    count = np.isfinite(scores).sum(axis=1).clip(1)
    mean = np.nansum(scores, axis=1) / count
    spread = np.sqrt(np.nansum((scores - mean[:, None]) ** 2, axis=1) / count)
    values = np.column_stack(
        (
            mean,
            spread,
            (scores == 1).sum(axis=1) / count,
            (scores >= 0.8).sum(axis=1) / count,
            (scores <= 0.2).sum(axis=1) / count,
        )
    )
    values[~np.isfinite(scores).any(axis=1)] = np.nan
    return values.astype('f')


def build(data):
    votes = []
    for key, config in VIEWS.items():
        names, values = compare(data, config)
        labels = [f'{stat}_{metric}' for stat in names for metric in ('rank', 'standard', 'margin')]
        sink = Blocks(data, {key: labels})
        sink.values[key].frombytes(values.tobytes())
        sink.save()
        votes.append(values[:, :, 0].copy())
        del values, sink
    results = [consensus(x) for x in [*votes, np.column_stack(votes)]]
    labels = [
        f'{k}_{metric}'
        for k in [*VIEWS, 'joint']
        for metric in ('score', 'disagreement', 'first', 'strong', 'weak')
    ]
    sink = Blocks(data, {'votes': labels})
    sink.values['votes'].frombytes(np.column_stack(results).tobytes())
    sink.save()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    args = parser.parse_args()
    build(Dataset(args.folder))
