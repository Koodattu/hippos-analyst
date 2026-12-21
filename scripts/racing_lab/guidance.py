"""Did learning from past forecasts help? Local development controls, through 2024 only."""

import argparse
import json
from pathlib import Path

import numpy as np

from . import feedback, recipe, removals
from .dataset import Dataset
from .evaluate import comparable
from .models import softmax
from .scoring import Period, Span
from .stability import repeat


PORTABLE = 'base form speed grade market rivals pace venue gear relative bridge transfer ability selection context draw'.split()
ARMS = {
    'guided': dict(guidance=0.35),
    'portable': dict(blocks=PORTABLE),
    'portable_guided': dict(blocks=PORTABLE, guidance=0.35),
    'portable_small': dict(blocks=PORTABLE, members=3, hidden=112),
    'portable_small_guided': dict(blocks=PORTABLE, members=3, hidden=112, guidance=0.35),
}


def targets(data, cutoff, spec):
    """Distil uncalibrated network scores without using any in-sample or price-adjusted outputs."""
    first = feedback.warmup(data)
    if first >= cutoff:
        raise ValueError('Missing training history after warm-up')
    root = data.folder.parent
    protocol = spec['protocol']
    forecasts = dict(spec['previous'])
    forecasts[protocol['dates'][1]] = protocol['test']
    edges = sorted(start for start in forecasts if start < cutoff)
    if not edges or edges[0] != first or cutoff > data.info['before']:
        raise ValueError('Missing warm-up or incomplete training period')
    values = np.zeros(data.starts[data.cut(cutoff)], dtype='f')
    for start, end in zip(edges, edges[1:] + [cutoff], strict=True):
        span = Span(data, start, end)
        scores = []
        for stem in forecasts[start]['net']:
            path = root / stem
            record = json.loads(path.with_suffix('.json').read_text())
            if (
                record['first'] != span.first
                or data.cut(record['config']['start']) != span.first
                or record['last'] < span.last
                or record['config'].get('guidance')
            ):
                raise ValueError('Wrong prediction origin or incomplete teacher scores')
            scores.append(span.read(path))
        if not scores:
            raise ValueError('Missing network scores')
        values[span.rows] = softmax(np.mean(scores, axis=0), span.sizes)
    return values


def jobs():
    base = recipe.plans('guidance', *recipe.CALIBRATION)['nets'][0]
    return [
        dict(base, name=f'{arm}_{seed}', favourite=0.0, seed=seed, save=False, blind=False, **options)
        for arm, options in ARMS.items()
        for seed in removals.REFERENCES
    ]


def compare(data):
    period = Period(data, *recipe.CALIBRATION)
    root = data.folder.parent

    def load(stem, expected):
        metadata = json.loads((root / (stem + '.json')).read_text())
        if (metadata['first'], metadata['last']) != (period.first, period.last) or comparable(
            metadata['config']
        ) != expected:
            raise ValueError('Different model settings or scoring span for ' + stem)
        return period.read(root / stem)

    predictions = {'full': {}}
    for seed, ref in removals.REFERENCES.items():
        base = comparable(json.loads((root / (ref + '.json')).read_text())['config'])
        base['favourite'] = 0.0
        predictions['full'][seed] = load(f'controls/favourite_{seed}_16', base)
        for arm, opts in ARMS.items():
            stem = f'guidance/{arm}_{seed}_16'
            predictions.setdefault(arm, {})[seed] = load(stem, dict(base, **opts))
    stats = {k: {i: period.evaluate(scores) for i, scores in runs.items()} for k, runs in predictions.items()}
    report = {k: repeat(period, list(series.values())) for k, series in predictions.items()}
    contrasts = {}
    for left, right in [
        ('guided', 'full'),
        ('portable', 'full'),
        ('portable_guided', 'portable'),
        ('portable_small', 'portable'),
        ('portable_small_guided', 'portable_small'),
    ]:
        contrasts[left] = dict(reference=right, **removals.effect(period, stats[left], stats[right]))
    return dict(n=len(period.days), seeds=list(removals.REFERENCES), results=report, deltas=contrasts)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--plan', action='store_true')
    args = parser.parse_args()
    result = jobs() if args.plan else compare(Dataset(args.folder))
    with args.output.open('x') as out:
        json.dump(result, out, indent=2, allow_nan=False)
    print(len(result) if args.plan else {k: v['hits'] for k, v in result['results'].items()})
