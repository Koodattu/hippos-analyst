"""Compare retraining policies, holding daily feature updates, recipe and evaluation fields fixed."""

import argparse
import json
from pathlib import Path

import numpy as np

from . import comparisons as compare
from .dataset import Dataset
from .scoring import Period


def milestones(days, threshold):
    """Refresh at the next date after enough confirmed races. Never split a meeting day."""
    if threshold <= 0 or not len(days):
        raise ValueError('Expected a positive update threshold and a nonempty period')
    start = 0
    for i in range(1, len(days)):
        if days[i] < days[i - 1]:
            raise ValueError('Dates must be ordered')
        if i - start >= threshold and days[i] > days[i - 1]:
            yield str(days[i])
            start = i


def policies(period):
    months = [f'{year}-{month:02d}-01' for year in (2023, 2024) for month in (1, 4, 7, 10)]
    return dict(
        fixed=['2023'],
        annual=['2023', '2024-01-01'],
        semiannual=['2023', *months[2::2]],
        quarterly=['2023', *months[1:]],
        after_500=['2023', *milestones(period.days, 500)],
    )


def stem(start):
    if start == '2023':
        return 'annual/ranked2023_12'
    return 'updates/ranked' + start.replace('-', '') + '_12'


def jobs(root, schedule):
    methods = json.loads((root / 'accuracy.json').read_text())
    (base,) = [trial for trial in methods if trial['name'] == 'ranked']
    # Share identical fits. Score only the needed period before the next refresh.
    cutoffs = {}
    for edges in schedule.values():
        for start, end in zip(edges, edges[1:] + ['2025'], strict=True):
            if start != '2023':
                cutoffs[start] = max(cutoffs.get(start, ''), end)
    return [
        dict(base, name=stem(k).split('/')[1].removesuffix('_12'), start=k, end=v, blind=True, save_at=[])
        for k, v in sorted(cutoffs.items())
    ]


def score(period, root, schedule):
    from .evaluate import comparable

    all_fields = np.ones(len(period.sizes), bool)
    result = {}
    reference = period.read(root / stem('2023'))
    config = json.loads((root / stem('2023')).with_suffix('.json').read_text())['config']
    for strategy, dates in schedule.items():
        series = []
        for start, end in zip(dates, dates[1:] + ['2025'], strict=True):
            span = Period(period.data, start, end)
            file = root / stem(start)
            recipe = json.loads(file.with_suffix('.json').read_text())
            if recipe['first'] != span.first or comparable(recipe['config']) != comparable(config):
                raise ValueError('Wrong origin or recipe for this retraining policy')
            series.append(span.read(file))
        scores = np.concatenate(series)
        result[strategy] = dict(
            dates=dates,
            all=compare.describe(period, scores, all_fields),
            paired=compare.describe(period, scores, period.paired),
            delta=compare.paired(period, scores, reference, all_fields),
        )
    return result


def refresh(data, root, spec):
    """Keep the original mixing weights fixed. Only the base models may learn from new outcomes."""
    from . import ensemble
    from .archive import checked_panel

    protocol = spec['protocol']
    if protocol['dates'] != ['2022', '2025', '2027'] or set(spec['origins']) != {
        '2025-07-01',
        '2026',
        '2026-07-01',
    }:
        raise ValueError('Missing or unexpected refresh dates')
    early = Period(data, '2022', '2025')
    p = Period(data, '2025', '2027')
    design = checked_panel(early, root, protocol, protocol['fit'])
    weights = ensemble.winner_weights(early, design, protocol['proposal'])
    base = checked_panel(p, root, protocol, protocol['test'])
    fixed = ensemble.combine(weights, base)
    annual = fixed.copy()
    half = fixed.copy()
    for start in sorted(spec['origins']):
        span = Period(data, start, '2026' if start < '2026' else '2027')
        inputs = checked_panel(span, root, protocol, spec['origins'][start])
        values = ensemble.combine(weights, inputs)
        region = slice(span.rows.start - p.rows.start, span.rows.stop - p.rows.start)
        if start == '2026':
            annual[region] = values
        half[region] = values
    all_fields = np.ones(len(p.sizes), bool)
    market = np.log(p.market.clip(1e-14))
    result = {}
    for name, pred in [('fixed', fixed), ('annual', annual), ('semiannual', half)]:
        result[name] = dict(
            all=compare.describe(p, pred, all_fields),
            paired=compare.describe(p, pred, p.paired),
            versus_market=compare.paired(p, pred, market, p.paired),
            delta=compare.paired(p, pred, fixed, all_fields),
            picks=compare.head_to_head(p, pred, fixed, all_fields),
            years={year: compare.describe(p, pred, p.days.astype('U4') == year) for year in ['2025', '2026']},
        )
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    parser.add_argument('output', type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--plan', action='store_true')
    mode.add_argument('--refresh', type=Path, help='Secondary replay of the locked model in 2025 and 2026')
    args = parser.parse_args()
    data = Dataset(args.folder)
    if args.refresh:
        result = refresh(data, args.folder.parent, json.loads(args.refresh.read_text()))
    else:
        p = Period(data, '2023', '2025')
        rules = policies(p)
        result = jobs(args.folder.parent, rules) if args.plan else score(p, args.folder.parent, rules)
    with args.output.open('x') as out:
        json.dump(result, out, indent=2, allow_nan=False)
    print(len(result), 'refits' if args.plan else 'policies')
