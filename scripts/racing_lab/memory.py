"""More history for the recurrent model. Access archive only through prior-day indices."""

import argparse
import json
from pathlib import Path

import numpy as np

from .dataset import Dataset
from .blocks import Blocks


def extended_history(data):
    """Extra measurements for networks with longer feature vectors per start."""
    seq = data.load('sequence')
    starts, ids = data.starts[:-1], data.ids
    pos = data.label('position')
    n = data.sizes[ids]
    frac = np.where(pos > 0, (pos - 1) / (n - 1), 1)
    km = seq[:, 7]
    observed = np.isfinite(km)
    mean = np.add.reduceat(np.nan_to_num(km), starts) / np.add.reduceat(observed, starts).clip(1)
    winners = np.flatnonzero(data.label('win') == 1)
    winner_km = np.full(len(data.races), np.nan, dtype='f')
    winner_km[ids[winners]] = km[winners]
    leader_won = np.full(len(data.races), np.nan, dtype='f')
    lead = data.label('lead')
    leader_won[ids[winners]] = lead[winners]
    columns = {
        'base': [
            'rating',
            'driver_win',
            'trainer_win',
            'field_size',
            'rest',
            'km_mean',
            'past_odds5',
            'wins5',
        ],
        'grade': ['log_prize', 'drop_from_median', 'income_class'],
        'rivals': ['opponent_rating', 'starter_quality'],
        'risk': ['horse_break', 'horse_dq'],
        'pace': ['predicted_front', 'lead_chance'],
        'decisions': ['driver_change', 'trainer_change'],
        'ability': ['market_relative', 'merit_relative', 'clock_relative'],
    }
    history = dict(
        km_vs_winner=km - winner_km[ids],
        vs_field=km - mean[ids],
        delta=frac - 0.5,
        fastest=km - np.fmin.reduceat(km, starts)[ids],
        lost_by_gallop=(data.label('gallop') == 1) & (pos != 1),
        leader_won=np.where(lead >= 0, leader_won[ids], np.nan),
    )
    for block, keys in columns.items():
        names = (
            data.info['features']
            if block == 'base'
            else json.loads((data.folder / (block + '.columns.json')).read_text())['columns']
        )
        rows = data.load(block)
        for key in keys:
            history[block + '_' + key] = rows[:, names.index(key)]
    return history


def build(data, *, draw_only=False):
    tables = {'draw': draw_features(data.base, data.starts[:-1], data.sizes, data.load('pace')[:, 19])}
    if not draw_only:
        tables['archive'] = extended_history(data)
    sink = Blocks(data, {name: list(rows) for name, rows in tables.items()})
    for name, rows in tables.items():
        sink.values[name].frombytes(np.column_stack(list(rows.values())).astype(np.float32).tobytes())
    sink.save()


def draw_features(base, starts, sizes, chance):
    """Same gate, handicap and predicted lead contrasts for saved and newly arriving fields."""
    lane, back = base[:, 0], base[:, 2]
    draw = dict(
        back_metres=back,
        distance_from_front=back / base[:, 1].clip(1000),
        second_row=(lane >= 9) & (base[:, 4] == 0),
    )
    inner, outer, front, mark, wall, speed = [np.zeros(len(base), 'f') for _ in range(6)]
    for size in np.unique(sizes):
        indices = starts[sizes == size, None] + np.arange(size)
        gates, marks, pressure = lane[indices], back[indices], chance[indices]
        same = marks[:, :, None] == marks[:, None, :]
        left = gates[:, :, None] > gates[:, None, :]
        right = gates[:, :, None] < gates[:, None, :]
        inner[indices] = (same & left).sum(axis=2)
        outer[indices] = (same & right).sum(axis=2)
        front[indices] = (marks[:, :, None] > marks[:, None, :]).sum(axis=2)
        mark[indices] = same.sum(axis=2)
        wall[indices] = ((same & left) * pressure[:, None, :]).sum(axis=2)
        speed[indices] = np.where(same & right, pressure[:, None, :], 0).max(axis=2)
    draw.update(inner=inner, outer=outer, in_front=front, on_mark=mark, inner_lead=wall, outer_max=speed)
    return draw


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    parser.add_argument(
        '--draw-only', action='store_true', help='Skip extended start history for the portable model'
    )
    args = parser.parse_args()
    build(Dataset(args.folder), draw_only=args.draw_only)
