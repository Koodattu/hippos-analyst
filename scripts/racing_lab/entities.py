"""Anonymous categories for an embedding experiment. No numeric identity is an input feature."""

import argparse
import json
from pathlib import Path

import numpy as np

from hippos_analyst import rolling
from .dataset import Dataset

COLUMNS = ('driver', 'trainer', 'horse', 'track', 'dt', 'hd', 'ht')


def build(data, source):
    indices = [dict() for _ in COLUMNS]
    values = np.zeros((len(data.ids), len(COLUMNS)), dtype=np.int32)
    i = 0
    for g in data.aligned(source):
        div = rolling.division(g['race'])
        for e in g['starters']:
            h, d, t = (e.get(k) for k in ('horseId', 'driverId', 'trainerId'))
            keys = [(d,), (t,), (h,), (g['key'][1],), (d, t), (h, d), (h, t)]
            for j, key in enumerate(keys):
                if all(key):
                    mapping = indices[j]
                    values[i, j] = mapping.setdefault((div, key), len(mapping) + 1)
            i += 1
    if i != len(values):
        raise ValueError('Entity order changed')
    with (data.folder / 'entities.npy').open('xb') as f:
        np.save(f, values, allow_pickle=False)
    with (data.folder / 'entities.json').open('x') as out:
        json.dump({'source': data.info['source'], 'columns': COLUMNS}, out)


def encode(data, selected, stop, finish, minimum=12):
    """The vocabulary, frequencies and unknown indices depend on training data alone."""
    info = json.loads((data.folder / 'entities.json').read_text())
    if info['source'] != data.info['source'] or tuple(info['columns']) != COLUMNS:
        raise ValueError('Stale entity table')
    raw = data.load('entities')[:finish]
    result, vocab = [], []
    for name in selected:
        column = raw[:, COLUMNS.index(name)]
        counts = np.bincount(column[:stop])
        counts[0] = 0
        mapping = np.zeros(len(counts), dtype=np.int32)
        keep = counts >= minimum
        mapping[keep] = np.arange(1, keep.sum() + 1)
        mapped = mapping[np.where(column < len(mapping), column, 0)]
        result.append(mapped)
        vocab.append(mapping)
    return np.column_stack(result), vocab


def past_starts(days, entities, count=12):
    """Positions for exactly one role and division. Skip the entire current date."""
    days, entities = np.asarray(days), np.asarray(entities)
    if days.shape != entities.shape or np.any(days[1:] < days[:-1]) or count <= 0:
        raise ValueError('Expected aligned chronological rows')
    order = np.argsort(entities, kind='stable')
    codes = entities[order]
    dates = days[order]
    changed = (codes[1:] != codes[:-1]) | (dates[1:] != dates[:-1])
    index = np.arange(len(order), dtype=np.int32)
    stop = np.maximum.accumulate(index * np.r_[True, changed])
    table = np.empty((len(days), count), np.int32)
    for column in range(count):
        j = stop - count + column
        valid = (j >= 0) & (codes != 0) & (codes[j.clip(0)] == codes)
        table[order, column] = np.where(valid, order[j.clip(0)], -1)
    return table


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('folder', type=Path)
    args = parser.parse_args()
    build(Dataset(args.folder), args.source)
