"""Write a private, dated forecast for unlabelled cards from an offline capture."""

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from . import ensemble
from .dataset import Dataset
from .scoring import Span


def cards(span, probs):
    winner_only = set(probs) == {'win'}
    if not winner_only and set(probs) != {'win', 'lead', 'place', 'gallop', 'dq'}:
        raise ValueError('Expected only win probabilities or a complete forecast')
    if any(v.shape != (int(sum(span.sizes)),) for v in probs.values()):
        raise ValueError('Expected one probability per starter')
    sums = [('win', 1)] if winner_only else [('win', 1), ('lead', 1), ('place', 3)]
    result = []
    for race, a, n in zip(span.races, span.starts, span.sizes, strict=True):
        if (
            not race.get('unlabelled')
            or race['winner'] is not None
            or race['podium'] is not None
            or race['market']
        ):
            raise ValueError('Expected only cards with no outcome or prices')
        if len(set(race['numbers'])) != n or len(race['numbers']) != n:
            raise ValueError('Missing or duplicate program number')
        for k, total in sums:
            if (k != 'place' or n >= 3) and not np.isclose(probs[k][a : a + n].sum(), total):
                raise ValueError('Invalid probabilities for ' + k)
        ranked = []
        for j, number in enumerate(race['numbers']):
            row = {k: float(v[a + j]) if k != 'place' or n >= 3 else None for k, v in probs.items()}
            if any(not 0 <= value <= 1 for value in row.values() if value is not None):
                raise ValueError('Invalid runner probability')
            ranked.append(dict(program=number, **row))
        result.append(dict(key=race['key'], runners=sorted(ranked, key=lambda r: -r['win'])))
    return result


def unlabelled(data):
    span = Span(data, data.info['before'], '9999')
    if not span.first or not data.info.get('captured') or (data.labels[span.rows] != -1).any():
        raise ValueError('Expected an unlabelled capture')
    return span


def save(span, probs, path):
    data = span.data
    stamp = datetime.fromtimestamp(data.info['captured'], timezone.utc).isoformat()
    result = dict(
        captured_utc=stamp,
        source=data.info['source'],
        training_races=span.first,
        training_starts=int(span.rows.start),
        through=data.days[span.first - 1],
        historical_snapshot=True,
        races=cards(span, probs),
    )
    with path.open('x') as out:
        json.dump(result, out, allow_nan=False, indent=2)
    print(stamp, span.first, span.rows.start, len(span.races), span.sizes.sum())


def build(data, params, groups, output):
    from . import serving

    span = unlabelled(data)
    if not set(groups) <= set(('net', 'tree', 'place', 'lead_tree', 'gallop_tree', 'dq_tree')):
        raise ValueError('Unexpected forecast source')
    root = data.folder.parent
    if params is None:
        if set(groups) != {'net'} or len(groups['net']) != 1:
            raise ValueError('Only a standalone network may omit calibration')
        from .models import softmax

        path = serving.path_for(root, groups['net'][0], '')
        probs = {'win': softmax(span.read(path), span.sizes)}
    else:
        values = ensemble.panel(span, root, groups)
        probs = ensemble.predict(params, values, span.sizes)
    serving.export(span, root, groups, output, params)
    save(span, probs, output / 'forecasts.json')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    parser.add_argument('assessment', type=Path, nargs='?', help='Omit for a standalone winner network')
    parser.add_argument('groups', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    params = json.loads(args.assessment.read_text())['weights'] if args.assessment else None
    build(Dataset(args.folder), params, json.loads(args.groups.read_text()), args.output)
