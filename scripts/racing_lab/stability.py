"""Sensitivity to tiny numerical corrections and initialization. No model selection."""

import argparse
import json
from pathlib import Path

import numpy as np

from . import comparisons as compare, ensemble
from .dataset import Dataset
from .evaluate import comparable
from .removals import effect
from .scoring import Period


def checked(period, root, stem, expected, *, blind=True):
    """Only score the stated configuration on the exact same races."""
    record = json.loads((root / (stem + '.json')).read_text())
    cfg = record['config']
    if (
        (record['first'], record['last']) != (period.first, period.last)
        or period.data.cut(cfg['start']) != period.first
        or period.data.cut(cfg['end']) != period.last
    ):
        raise ValueError('Different evaluation fields for ' + stem)
    if blind and record.get('metrics') is not None:
        raise ValueError('Expected unevaluated scores for ' + stem)
    if comparable(cfg) != expected:
        raise ValueError('Different recipe for ' + stem)
    return period.read(root / stem)


def settings(root, stem):
    return comparable(json.loads((root / (stem + '.json')).read_text())['config'])


def control(period, root, stem, reference, seed):
    """Allow only the seed and file label to differ within a family."""
    return checked(period, root, stem, dict(settings(root, reference), seed=seed))


def cpu_comparison(data, protocol):
    """Keep the original GPU / CatBoost benchmarks for both periods."""
    root = data.folder.parent
    result = {}
    for window, stem, skip in [('fit', 'cpuSixBounded/six_16', False), ('test', 'cpuSixLate/six_16', True)]:
        start = 0 if window == 'fit' else 1
        period = Period(data, *protocol['dates'][start : start + 2])
        (net,) = protocol[window]['leader']
        expected = dict(settings(root, net), device='cpu', compact=True, micro_batch=32)
        if skip:
            expected['skip_padding'] = True
        cpu = checked(period, root, stem, expected, blind=window == 'test')
        cell = {}
        for key, mask in [('all', np.ones(len(period.sizes), bool)), ('priced', period.paired)]:
            panel = {'cpu': compare.describe(period, cpu, mask)}
            for name in ('leader', 'expanded', 'current'):
                (other,) = protocol[window][name]
                scores = period.read(root / other)
                panel[name] = dict(
                    scores=compare.describe(period, scores, mask),
                    delta=compare.paired(period, cpu, scores, mask),
                    choices=compare.head_to_head(period, cpu, scores, mask),
                )
            cell[key] = panel
        result[window] = cell
    return result


def tree_memory(data, protocol):
    """Reproduce the two-by-two comparison on development races only."""
    root = data.folder.parent
    p = Period(data, *protocol['dates'][:2])
    (ref,) = protocol['fit']['expanded']
    base = settings(root, ref)
    if base['label'] != 'win' or base['kind'] != 'cat':
        raise ValueError('Expected the deeper winner-only CatBoost')
    earlier = checked(p, root, 'stabilityCat/cat_fit_42', base)
    scores = {'baseline': earlier}
    for name in ('starts', 'support', 'starts_support'):
        opts = dict(base)
        if 'starts' in name:
            opts['blocks'] = [*opts['blocks'], 'prior_starts']
        if 'support' in name:
            opts['label'] = 'teacher'
        scores[name] = checked(p, root, 'treeMemory/' + name, opts, blind=False)
    all_races = np.ones(len(p.sizes), bool)
    return {
        k: dict(
            all=compare.describe(p, values, all_races),
            priced=compare.describe(p, values, p.paired),
            change=compare.paired(p, values, earlier, all_races),
        )
        for k, values in scores.items()
    }


def repeat(period, series):
    """Keep separate the expected single fit and the decision of a committee."""
    metrics = [period.evaluate(v) for v in series]
    mask = np.ones(len(period.sizes), bool)

    def hits(use):
        return [float(v['hit'][use].sum()) for v in metrics]

    return dict(
        hits=hits(mask),
        priced=hits(period.paired),
        average_loss=float(np.mean([v['loss'].mean() for v in metrics])),
        averaged_scores=compare.describe(period, np.mean(series, axis=0), mask),
    )


def robustness(data, protocol):
    root = data.folder.parent
    pilot, final, end = protocol['dates']
    fit, test = Period(data, pilot, final), Period(data, final, end)
    if pilot >= final or final >= end or protocol['proposal'] != 'dual':
        raise ValueError('Expected a separate calibration period and the frozen model')

    def panels(phase, name):
        groups = protocol[name]
        return {
            key: np.mean([phase.read(root / stem) for stem in groups[key]], axis=0)
            for key in ('net', 'tree', 'leader', 'expanded')
        }

    a, b = panels(fit, 'fit'), panels(test, 'test')
    original = ensemble.combine(ensemble.winner_weights(fit, a, 'dual'), b)
    (cat_ref,) = protocol['test']['expanded']
    (net_ref,) = protocol['test']['leader']
    (tree_ref,) = protocol['test']['tree']
    first = control(fit, root, 'stabilityCat/cat_fit_42', cat_ref, 42)
    trees = []
    cats = []
    nets = [b['leader']]
    combinations = []
    weights = []
    for seed in [42, 551, 201]:
        cats.append(control(test, root, f'stabilityCat/cat_test_{seed}', cat_ref, seed))
        if seed != 42:
            nets.append(control(test, root, f'stabilityNet/six_test_{seed}_16', net_ref, seed))

        def tree(phase, tag):
            name = f'cleanTrees/{tag}_ratings' if seed == 42 else f'stabilityTree/tree_{tag}_{seed}'
            return control(phase, root, name, tree_ref, seed)

        # Refit the mixing weights from the same earlier forecasts for each changed tree.
        weights.append(ensemble.winner_weights(fit, dict(a, tree=tree(fit, 'fit')), 'dual'))
        trees.append(tree(test, 'test'))
        combinations.append(ensemble.combine(weights[-1], dict(b, tree=trees[-1])))

    def paired(left, right):
        def metrics(series):
            return {i: test.evaluate(v) for i, v in enumerate(series)}

        return effect(test, metrics(left), metrics(right))

    def changes(p, left, right):
        mask = np.ones(len(p.sizes), bool)
        return dict(
            before=compare.describe(p, right, mask),
            after=compare.describe(p, left, mask),
            delta=compare.paired(p, left, right, mask),
            choices=compare.head_to_head(p, left, right, mask),
        )

    return dict(
        corrected=dict(
            cat_fit=changes(fit, first, a['expanded']),
            cat=changes(test, cats[0], b['expanded']),
            tree=changes(test, trees[0], b['tree']),
            model=changes(test, combinations[0], original),
        ),
        network=repeat(test, nets),
        cat=repeat(test, cats),
        tree=repeat(test, trees),
        combination=repeat(test, combinations),
        weights=weights,
        net_cat=paired(nets, cats),
        combination_net=paired(combinations, nets),
    )


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    parser.add_argument('protocol', type=Path)
    parser.add_argument('output', type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--cpu', action='store_true', help='Compare compressed CPU fits with frozen benchmarks')
    mode.add_argument(
        '--tree-memory', action='store_true', help='Use 12 earlier starts in development tree fits'
    )
    args = parser.parse_args()
    analyse = cpu_comparison if args.cpu else tree_memory if args.tree_memory else robustness
    result = analyse(Dataset(args.folder), json.loads(args.protocol.read_text()))
    with args.output.open('x') as out:
        json.dump(result, out, indent=2, allow_nan=False)
    print(args.output)
