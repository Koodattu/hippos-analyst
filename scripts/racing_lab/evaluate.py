"""One chronological evaluation of a specified ensemble. Write anonymous aggregates only."""

import argparse
import json
from pathlib import Path

import numpy as np
from scipy.special import expit

from . import comparisons as compare, ensemble, podium, trios, weather_analysis
from .dataset import Dataset
from .models import softmax
from .scoring import Period, paired_interval, race_metrics, summarize

CONTROLS = (
    'current',
    'bare',
    'prior',
    'research',
    'net',
    'tree',
    'single',
    'mentor',
    'leader',
    'plain',
    'wide',
    'sport',
    'features',
    'matched',
    'expanded',
    'portable',
)


def comparable(config):
    """Time and filenames change between fits. Model settings must stay fixed."""
    defaults = dict(
        compact=False,
        expected=0.0,
        members=1,
        bends=0.0,
        residual=0.0,
        margins=0.0,
        challenge=0.0,
        runner_up=0.0,
        price_error=0.0,
        mounted=None,
        omit=[],
        links=[],
        attentive=False,
        input_drop=0.0,
        half_life=0.0,
        contrast=0.0,
    )
    return {k: v for k, v in {**defaults, **config}.items() if k not in ('start', 'end', 'name')}


def verify_plan(data, protocol):
    root = data.folder.parent
    dates = protocol['dates']
    if len(dates) != 3 or dates[0] >= dates[1] or dates[1] >= dates[2]:
        raise ValueError('Expected chronological calibration and test dates')
    if protocol['fit'].keys() != protocol['test'].keys():
        raise ValueError('Model groups changed between evaluation periods')
    for key, earlier in protocol['fit'].items():
        for left, right in zip(earlier, protocol['test'][key], strict=True):
            records = [json.loads((root / (stem + '.json')).read_text()) for stem in (left, right)]
            for record, start, end in zip(records, dates[:-1], dates[1:], strict=True):
                if record['first'] != data.cut(start) or record['last'] != data.cut(end):
                    raise ValueError('Prediction horizon mismatch in ' + key)
            if comparable(records[0]['config']) != comparable(records[1]['config']):
                raise ValueError('Model settings changed in ' + key)
            if records[1].get('metrics') is not None and key not in ('current',):
                raise ValueError('A test-period score file was already evaluated in ' + key)


def incidence(p, forecast, values):
    result = {}
    for key in ('gallop', 'dq'):
        actual = p.label(key)
        sources = {'combined': forecast[key], 'net': expit(values[key])}
        if key + '_tree' in values:
            sources['tree'] = expit(values[key + '_tree'])
        result[key] = {k: compare.binary(actual, prob) for k, prob in sources.items()}
    y = p.label('lead')
    ok = y[p.starts] >= 0
    known = ok[p.ids]
    m = race_metrics(forecast['lead'][known], p.sizes[ok], y[known].astype(bool))
    result['lead'] = dict(n=int(ok.sum()), **summarize(m))
    leader = np.flatnonzero(y == 1)
    result['lead']['win'] = float(p.winner[leader].mean())
    result['lead']['baseline'] = float((1 / p.sizes[ok]).mean())
    return result


def compare_top_three(p, first, second, mask):
    """Day-level differences between two forecasts in the same clear podiums."""
    take = mask & p.complete
    results = []
    for z in first, second:
        rows = []
        for i in np.flatnonzero(take):
            j = p.starts[i]
            rows.append(podium.measure(z[j : j + p.sizes[i]].tolist(), p.races[i]['podium']))
        results.append({k: np.array([r[k] for r in rows]) for k in rows[0]})
    a, b = results
    return {k: paired_interval(p.days[take], a[k] - b[k], n=2500) for k in a}


def errors(p, forecasts, hazard):
    result = {}
    for name in ('current', 'model'):
        result[name] = compare.reason_groups(p, forecasts[name], hazard)
    expected = p.label('market')
    truth = p.winner
    result['support'] = {}
    for name in ('model', 'market'):
        a = softmax(forecasts[name], p.sizes)
        b = expected if name == 'model' else softmax(forecasts['model'], p.sizes)
        rows = []
        for lo, hi in zip(
            (0, 0.01, 0.025, 0.05, 0.1, 0.2, 0.3, 0.4, 0.5, 0.7),
            (0.01, 0.025, 0.05, 0.1, 0.2, 0.3, 0.4, 0.5, 0.7, 1.001),
        ):
            mask = p.paired[p.ids] & (a >= lo) & (a < hi)
            if mask.any():
                rows.append(
                    dict(
                        lo=lo,
                        hi=min(hi, 1.0),
                        n=int(mask.sum()),
                        wins=int(truth[mask].sum()),
                        actual=float(truth[mask].mean()),
                        predicted=float(a[mask].mean()),
                        other=float(b[mask].mean()),
                        gallop=float(p.label('gallop')[mask].mean()),
                    )
                )
        result['support'][name] = rows
    return result


def evaluate(early, late, a, b, proposal, w=None):
    if early.days[-1] >= late.days[0] or late.first != early.last:
        raise ValueError('Expected consecutive nonoverlapping periods')
    params = ensemble.recipe(early, a, proposal)
    predictive = ensemble.predict(params, b, late.sizes)
    proxy, weights = ensemble.retrospective(early, late, a, b, params['win'])
    base = {k: b[k] for k in CONTROLS if k in b}
    base['model'] = ensemble.combine(params['win'], b)
    alternatives = {}
    if 'leader' in base and 'expanded' in base:
        for key, columns in [
            ('leader_cat', ('leader', 'expanded')),
            ('net_cat', ('net', 'expanded')),
            ('net_trees', ('net', 'tree', 'expanded')),
        ]:
            alternatives[key] = ensemble.calibrate(early, a, columns)
            base[key] = ensemble.combine(alternatives[key], b)
    early_base = dict(
        model=ensemble.combine(params['win'], a),
        current=a['current'],
        market=np.log(early.market.clip(1e-14)),
    )
    market = np.log(late.market.clip(1e-14))
    scores = dict(**base, market=market, **proxy)
    all_races = np.ones(len(late.days), bool)
    matched = late.paired
    result = dict(
        start=str(late.days[0]),
        end=str(late.days[-1]),
        calibration=len(early.days),
        days=len(np.unique(late.days)),
        n=len(late.days),
        runners=len(late.winner),
        matched=int(matched.sum()),
        paired_runners=int(matched[late.ids].sum()),
        clear=int(late.complete.sum()),
        both=int((late.complete & matched).sum()),
        weights=params,
        retrospective=weights,
        all={},
        paired={},
        deltas={},
    )
    if alternatives:
        result['alternative_weights'] = alternatives
        result['head_to_head'] = {}
        for period, values, label in [(early, a, 'development'), (late, b, 'test')]:
            mask = np.ones(len(period.sizes), bool)
            net, cat = values['leader'], values['expanded']
            result['head_to_head'][label] = dict(
                **compare.head_to_head(period, net, cat, mask),
                net=compare.describe(period, net, mask),
                cat=compare.describe(period, cat, mask),
                hit=compare.paired(period, net, cat, mask)['hit'],
            )
    for key, z in scores.items():

        def stats(mask):
            return dict(
                win=compare.describe(late, z, mask),
                podium=compare.places(late, z, mask),
                calibration=compare.reliability(late, z, mask),
            )

        if key in base:
            result['all'][key] = stats(all_races)
        result['paired'][key] = stats(matched)
        print(key, *(round(result['paired'][key]['win'][m], 6) for m in ('hits', 'hit', 'loss')), flush=True)
    for left, right in [
        ('model', 'current'),
        ('model', 'market'),
        ('model', 'adjusted'),
        ('model', 'net'),
        ('model', 'bare'),
        ('model', 'prior'),
        ('model', 'single'),
        ('prior', 'bare'),
        ('mentor', 'prior'),
        ('residual', 'market'),
        ('blend', 'market'),
        ('model', 'research'),
        ('model', 'portable'),
        ('model', 'expanded'),
        ('matched', 'current'),
        ('plain', 'current'),
        ('wide', 'matched'),
        ('sport', 'wide'),
        ('features', 'wide'),
        ('single', 'wide'),
        ('single', 'sport'),
        ('single', 'features'),
        ('leader', 'single'),
        ('model', 'leader'),
        ('expanded', 'matched'),
        ('wide', 'expanded'),
        ('model', 'tree'),
        ('leader', 'market'),
        ('leader', 'expanded'),
        ('leader', 'matched'),
        ('leader_cat', 'leader'),
        ('net_cat', 'net'),
        ('net_trees', 'model'),
    ]:
        if not (left in scores and right in scores):
            continue
        for subset, mask in [('paired', matched), ('all', all_races)]:
            if subset == 'all' and not (left in base and right in base):
                continue
            result['deltas'][left + '_' + right + '_' + subset] = compare.paired(
                late, scores[left], scores[right], mask
            )
    result['podium_deltas'] = {
        k: compare_top_three(late, base['model'], scores[k], matched) for k in ('current', 'market')
    }
    dedicated = ensemble.ordered_logits(params, b)
    trio = trios.scores(early, late, early_base, scores)
    trio['neural'] = dedicated
    result['place'] = trios.compare_places(late, matched, trio, b['place'])
    all_methods = {k: v for k, v in trio.items() if not k.startswith('market')}
    result['place_all'] = trios.compare_places(late, all_races, all_methods, b['place'])
    result['place_gain'] = compare_top_three(late, predictive['place'], base['model'], matched)
    result['place_market'] = compare_top_three(late, predictive['place'], market, matched)
    same = np.array([race['same'] for race in late.races], dtype=bool)
    result['card_check'] = {}
    for name, mask in [('current', same), ('market', same & matched)]:
        if len(np.unique(late.days[mask])) >= 2:
            result['card_check'][name] = dict(
                n=int(mask.sum()),
                model=compare.describe(late, base['model'], mask),
                benchmark=compare.describe(late, scores[name], mask),
                picks=compare.head_to_head(late, base['model'], scores[name], mask),
                delta=compare.paired(late, base['model'], scores[name], mask),
            )
    result['incidents'] = incidence(late, predictive, b)
    result['errors'] = errors(late, scores, predictive['gallop'])
    subset = {k: base[k] for k in ('model', 'current', 'net', 'bare') if k in base}
    result['groups'] = compare.subgroups(late, subset, all_races)
    result['paired_groups'] = compare.subgroups(late, dict(**subset, residual=proxy['residual']), matched)
    if w is not None:
        result['weather'] = weather_analysis.surprises(late, subset, w)
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    parser.add_argument('plan', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--weather', type=Path, help='Directory containing weather-audit.npz')
    args = parser.parse_args()
    protocol = json.loads(args.plan.read_text())
    data = Dataset(args.folder)
    verify_plan(data, protocol)
    dates = protocol['dates']
    early, late = Period(data, *dates[:2]), Period(data, *dates[1:])
    a, b = [
        ensemble.panel(p, args.folder.parent, protocol[key]) for p, key in [(early, 'fit'), (late, 'test')]
    ]
    w = None
    if args.weather:
        data.folder = args.weather / 'blocks'
        w = weather_analysis.read_audit(data)
        data.folder = args.folder
    results = evaluate(early, late, a, b, protocol['proposal'], w)
    with args.output.open('x') as out:
        json.dump(results, out, indent=2, allow_nan=False)
