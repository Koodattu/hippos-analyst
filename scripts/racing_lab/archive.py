"""An expanding historical replay. Fresh weights every two years, daily runner histories."""

import argparse
import json
from pathlib import Path

import numpy as np

from . import comparisons as compare, feedback
from .dataset import Dataset
from .scoring import Period, summarize


def path_scores(data, root, end, models):
    """Combine only earlier-fitted forecasts. At the first origin there are no calibration data."""
    first = feedback.warmup(data)
    cuts = [first, *[str(y) for y in range(int(first[:4]) + 2, int(end[:4]) + 1, 2) if str(y) < end], end]
    combined, parameters = [], {}
    for a, b in zip(cuts, cuts[1:]):
        p = Period(data, a, b)
        forecasts = [p.read(root / item.format(year=a[:4])) for item in models]
        x = np.column_stack((np.mean(forecasts, axis=0), p.read(root / ('treeBack/tree' + a[:4]))))
        if combined:
            earlier = Period(data, first, a)
            history = np.vstack(combined)
            last_four = earlier.days >= str(int(a[:4]) - 4)
            weights = earlier.fit(history, last_four, penalty=0.005)
        else:
            weights = np.array([0.5, 0.5])
        parameters[a] = dict(weights=weights.tolist(), training=p.first, n=p.last - p.first)
        combined.append(x)
    model = np.vstack(combined)
    weights = np.repeat(
        [v['weights'] for v in parameters.values()], [v['n'] for v in parameters.values()], axis=0
    )
    period = Period(data, first, end)
    return (model * weights[period.ids]).sum(axis=1), parameters


def checked_groups(period, root, protocol, paths, keys):
    """Only accept the specified recipes trained through the day before this origin."""
    from .evaluate import comparable

    groups = {k: paths[k] for k in keys}
    for key, files in groups.items():
        for filename, original in zip(files, protocol['fit'][key], strict=True):
            expected = json.loads((root / (original + '.json')).read_text())['config']
            record = json.loads((root / (filename + '.json')).read_text())
            if (
                record['first'] != period.first
                or record['last'] != period.last
                or comparable(record['config']) != comparable(expected)
            ):
                raise ValueError('Different model or origin for ' + filename)
    return groups


def checked_panel(period, root, protocol, paths):
    from . import ensemble

    groups = checked_groups(period, root, protocol, paths, ('net', 'tree', 'place'))
    return ensemble.panel(period, root, groups)


def simple_closing(fit, test, history, forecast):
    """Same closing books and earlier calibration window, one predictor at a time."""
    from . import ensemble

    if fit.last != test.first or fit.days[-1] >= test.days[0]:
        raise ValueError('Price calibration must use an earlier period')
    earlier = dict(history, market=np.log(fit.market.clip(1e-14)))
    later = dict(forecast, market=np.log(test.market.clip(1e-14)))
    prices = {}
    coefficients = {}
    for label, columns in [
        ('cat_blend', ('market', 'expanded')),
        ('six_blend', ('market', 'leader')),
        ('six_residual', ('market', 'leader', 'support')),
    ]:
        weights = ensemble.calibrate(fit, earlier, columns, mask=fit.paired, signed='support' in columns)
        prices[label] = ensemble.combine(weights, later)
        coefficients[label] = weights
    return prices, coefficients


def frozen_scores(data, root, spec, *, closing=None, challengers=None):
    """Use the selected architecture at each historical origin, never its future weights.

    Calibration uses the latest three calendar years of earlier walk-forward
    scores. At the final origin use the already specified 2022–24 calibration,
    so the last two years reproduce the fixed comparison exactly.
    """
    from . import ensemble

    protocol = spec['protocol']
    pilot, final, end = protocol['dates']
    first = feedback.warmup(data)
    cuts = [first, *[str(y) for y in range(int(first[:4]) + 2, int(end[:4]) + 1, 2) if str(y) < end], end]
    if cuts[-2] != final or set(cuts[:-2]) != set(spec['previous']):
        raise ValueError('Missing historical origins')
    keys = ('net', 'tree', 'place')
    pieces, params = [], {}
    earlier = {key: [] for key in ensemble.WIN}
    separate = {'leader': [], 'expanded': []} if challengers is not None else {}
    support = []
    for start, stop in zip(cuts, cuts[1:]):
        p = Period(data, start, stop)
        paths = spec['previous'][start] if start != final else protocol['test']
        forecast = checked_panel(p, root, protocol, paths)
        if separate:
            for key, files in checked_groups(p, root, protocol, paths, separate).items():
                (filename,) = files
                separate[key].append(p.read(root / filename))
            if closing is not None:
                support.append(p.read(root / paths['leader'][0], 'teacher'))
        if start == first:
            weights = {'net': 0.5, 'tree': 0.5}
            calibration = 0
        else:
            if start == final:
                fit = Period(data, pilot, final)
                scores = ensemble.panel(fit, root, {k: protocol['fit'][k] for k in keys})
            else:
                fit = Period(data, max(first, str(int(start) - 3)), start)
                scores = {k: np.concatenate(v)[-len(fit.ids) :] for k, v in earlier.items()}
            if fit.last != p.first or fit.days[-1] >= p.days[0]:
                raise ValueError('Calibration must precede the forecast window')
            calibration = len(fit.days)
            weights = ensemble.winner_weights(fit, scores, protocol['proposal'])
        params[start] = dict(weights=weights, training=p.first, n=p.last - p.first, calibration=calibration)
        pieces.append(ensemble.combine(weights, forecast))
        # Closing prices have no path back into the sport forecasts. Skip the
        # initial window, when no earlier out-of-sample price comparison exists.
        if closing is not None and calibration:
            quotes, coefficients = ensemble.retrospective(fit, p, scores, forecast, weights)
            if separate:
                series = dict(separate, support=support)
                if start == final:
                    prior = {key: fit.read(root / protocol['fit'][key][0]) for key in separate}
                    prior['support'] = fit.read(root / protocol['fit']['leader'][0], 'teacher')
                else:
                    prior = {k: np.concatenate(v[:-1])[-len(fit.ids) :] for k, v in series.items()}
                extra, extra_params = simple_closing(fit, p, prior, {k: v[-1] for k, v in series.items()})
                quotes.update(extra)
                coefficients.update(extra_params)
            closing[start] = dict(**quotes, model=pieces[-1])
            params[start]['closing'] = coefficients
        for key in earlier:
            earlier[key].append(forecast[key])
    if separate:
        challengers.update({k: np.concatenate(v) for k, v in separate.items()})
    return np.concatenate(pieces), params


def closing_report(data, forecasts, through):
    """A benchmark with final prices. No partial price books or uncalibrated warmup fields."""
    starts = sorted(forecasts)
    span = Period(data, starts[0], through)
    series = {k: np.concatenate([forecasts[t][k] for t in starts]) for k in forecasts[starts[0]]}
    series['market'] = np.log(span.market.clip(1e-14))
    scores = {k: span.evaluate(v) for k, v in series.items()}

    def summary(mask, *, intervals=True):
        use = mask & span.paired
        n = int(use.sum())
        stats = {k: summarize(v, use) for k, v in scores.items()} if n else {}
        result = dict(n=n, eligible=int(mask.sum()), scores=stats)
        if intervals and len(np.unique(span.days[use])) >= 2:
            result['deltas'] = {
                k: compare.paired(span, series[k], series['market'], use)
                for k in series
                if k not in ('market', 'adjusted')
            }
            if 'six_residual' in series:
                result['six_vs_full'] = compare.paired(span, series['six_residual'], series['residual'], use)
            result['choices'] = compare.head_to_head(span, series['residual'], series['market'], use)
            result['switches'] = compare.changed_favourites(span, series['residual'], use)
            if (
                sum(v['n'] for v in result['switches'].values())
                != result['choices']['valid'] - result['choices']['agree']
            ):
                raise ValueError('Choice counts disagree')
        return result

    years = span.days.astype('U4')
    return dict(
        start=str(span.days[0]),
        end=str(span.days[-1]),
        all=summary(np.ones(len(years), bool)),
        early=summary(years < '2022'),
        development=summary((years >= '2022') & (years < '2025')),
        test=summary(years >= '2025'),
        years={str(y): summary(years == y, intervals=False) for y in np.unique(years)},
    )


def report(data, root, through, models, locked=None):
    first = feedback.warmup(data)
    p = Period(data, first, through)
    current = feedback.fold_series(
        data, root / 'cpuWalk', 'incumbent', through=min(through, '2025'), epoch=None
    )
    if through > '2025':
        extra = Period(data, '2025', through)
        current = np.concatenate((current, extra.read(root / 'reference/incumbent25')))
    prior = feedback.fold_series(data, root / 'walk', 'teacher', through=through)
    bare = feedback.fold_series(data, root / 'walk', 'noOdds', through=through)
    scores = dict(current=current, bare=bare, prior=prior)
    params = {}
    closing = {}
    if locked:
        if models or locked['protocol']['dates'][-1] != through:
            raise ValueError('Specify only the selected replay and its final date')
        separate = scores if locked.get('compare_challengers') else None
        scores['model'], params = frozen_scores(data, root, locked, closing=closing, challengers=separate)
    elif models:
        scores['model'], params = path_scores(data, root, through, models)
    scores['market'] = np.log(p.market.clip(1e-14))
    metrics = {k: p.evaluate(s) for k, s in scores.items()}
    years = p.days.astype('U4')

    def aggregate(mask):
        common = mask & p.paired
        return dict(
            n=int(mask.sum()),
            matched=int(common.sum()),
            all={k: summarize(m, mask) for k, m in metrics.items() if k != 'market'},
            paired={k: summarize(m, common) for k, m in metrics.items()} if common.any() else {},
        )

    all_races = np.ones(len(p.days), bool)
    result = dict(
        start=first,
        end=str(p.days[-1]),
        warmup=p.first,
        origins=params,
        runners=len(p.ids),
        aggregate=aggregate(all_races),
        selected=bool(locked),
        years={str(y): aggregate(years == y) for y in np.unique(years)},
        intervals={},
        podium={},
        podium_all={},
    )
    # Top-three by win-score order is distinct from the separate inclusion model.
    for k, s in scores.items():
        result['podium'][k] = compare.places(p, s, p.paired)
        if k != 'market':
            result['podium_all'][k] = compare.places(p, s, all_races)
    if closing:
        result['closing'] = closing_report(data, closing, through)
    if 'leader' in scores:
        result['families'] = {}
        for key, mask in [
            ('all', all_races),
            ('paired', p.paired),
            ('early', years < '2022'),
            ('development', (years >= '2022') & (years < '2025')),
            ('recent', years >= '2025'),
        ]:
            left, right = scores['leader'], scores['expanded']
            result['families'][key] = dict(
                net=compare.describe(p, left, mask),
                cat=compare.describe(p, right, mask),
                delta=compare.paired(p, left, right, mask),
                choices=compare.head_to_head(p, left, right, mask),
                favourites=compare.disagreements(p, left, right, mask),
            )
    for left, right in [
        ('prior', 'bare'),
        ('prior', 'current'),
        ('model', 'market'),
        ('model', 'current'),
        ('model', 'prior'),
    ]:
        if left in scores:
            result['intervals'][left + '_' + right] = compare.paired(p, scores[left], scores[right], p.paired)
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--end', default='2025')
    parser.add_argument('--locked', type=Path, help='Selected model and matching expanding-window fits')
    parser.add_argument('--members', nargs='+', help='Model score paths with a {year} placeholder')
    args = parser.parse_args()
    frozen = json.loads(args.locked.read_text()) if args.locked else None
    summary = report(Dataset(args.folder), args.folder.parent, args.end, args.members, frozen)
    with args.output.open('x') as out:
        json.dump(summary, out, indent=2, allow_nan=False)
    print(summary['warmup'], summary['aggregate'])
