"""One-factor and specialist comparisons. All selection and calibration here ends in 2024."""

import argparse
import csv
import json
from pathlib import Path

import numpy as np

from . import comparisons as compare, tuning
from .dataset import Dataset
from .scoring import Period

FOLDERS = (
    'reference methods connections ablation treeStudy leafStudy neuralDev netStudy '
    'extended grouped scenes feedbackStudy feedbackTrees sportStudy specials learned '
    'forest catNew sweep accuracy ratingTrees positions compactGPU cpuPacked cpuReduced '
    'architecture equalNets equalTrees cpuPortable replicate confirm cpuTreeDev'
).split()
GROUPS = (
    'grade speed market pace form relative qualifying gear rivals venue people pairs risk decisions'
).split()


def one_change(rows, root):
    deltas = {}
    for i, block in enumerate(GROUPS):
        folder = 'ablation' if i < 10 else 'connections'
        row = {}
        for kind in ('cat', 'lgb', 'xgb'):
            reference = 'methods/' + kind + ('' if kind == 'cat' else '_graded')
            key = folder + '/' + kind + '_' + block
            configs = [json.loads((root / (s + '.json')).read_text())['config'] for s in (reference, key)]
            for name in (
                'kind',
                'label',
                'seed',
                'depth',
                'steps',
                'lr',
                'penalty',
                'device',
                'start',
                'end',
            ):
                if configs[0][name] != configs[1][name]:
                    raise ValueError(f'Unmatched pair {key}: {name}')
            if configs[1]['blocks'] != configs[0]['blocks'] + [block]:
                raise ValueError(f'Not a single change for {key}')
            row[kind] = {
                k: {v: rows[key][k][v] - rows[reference][k][v] for v in ('hit', 'loss')}
                for k in ('dev', 'paired')
            }
        deltas[block] = row
    return deltas


def specialist(data, root, base, member):
    """Apply the same race filter to the general and the specialist model."""
    cfg = json.loads((root / (member + '.json')).read_text())['config']
    breeds, discipline = cfg.get('division'), cfg.get('mounted')
    if not breeds and discipline is None:
        raise ValueError('Missing specialist definition')
    early, late = Period(data, '2022', '2024'), Period(data, '2024', '2025')

    def group(period):
        return np.array(
            [
                (not breeds or r['breed'] in breeds) and (discipline is None or r['monte'] == discipline)
                for r in period.races
            ]
        )

    a, b = group(early), group(late)
    x, y = [late.read(root / k) * early.fit(early.read(root / k), mask=a)[0] for k in (base, member)]
    return dict(
        pooled=compare.describe(late, x, b),
        specialist=compare.describe(late, y, b),
        delta=compare.paired(late, y, x, b),
    )


def studied(data, root, folders):
    early, late = Period(data, '2022', '2024'), Period(data, '2024', '2025')
    rows = tuning.evaluate(data, root, folders)
    specialists = {}
    for name in ('lamm_9', 'cold_9', 'pony_14'):
        specialists[name] = specialist(data, root, 'extended/rich_9', 'extended/' + name)
    for name in ('lamm_9', 'kylma_9', 'pony_15', 'monte_11', 'sulky_9'):
        if 'sweep/' + name in rows:
            specialists['sweep_' + name] = specialist(data, root, 'sweep/complete_9', 'sweep/' + name)
    # Keep one record per training run, using its latest saved checkpoint.
    runs = {}
    for name, record in rows.items():
        facts = json.loads((root / (name + '.json')).read_text())
        cfg = facts['config']
        run = name
        if record['algorithm'] == 'network' and cfg.get('epochs'):
            run = name.rsplit('_', 1)[0]
            record['checkpoint'] = cfg['epochs']
            record['specialist'] = bool(cfg.get('division') or cfg.get('mounted') is not None)
        if run not in runs or cfg.get('epochs', 0) > runs[run].get('epochs', 0):
            runs[run] = cfg
    specifications = set()
    for cfg in runs.values():
        identity = {k: v for k, v in cfg.items() if k not in ('name', 'source')}
        if 'epochs' in cfg:
            identity.setdefault('schedule_epochs', cfg['epochs'])
            # Earlier trials predate some optional arguments. An explicit sulky
            # filter (mounted=False) is different from the absence of a filter.
            identity = {k: v for k, v in identity.items() if v or (k == 'mounted' and v is False)}
            if identity.get('members') == 1:
                del identity['members']
        specifications.add(json.dumps(identity, sort_keys=True))
    return dict(
        n=len(early.days) + len(late.days),
        matched=int(early.paired.sum() + late.paired.sum()),
        calibration=len(early.days),
        validation=len(late.days),
        final_paired=int(late.paired.sum()),
        variants=len(runs),
        distinct_specs=len(specifications),
        scores=len(rows),
        groups=one_change(rows, root),
        specialists=specialists,
        models=rows,
    )


def table(summary, path):
    with path.open('x', encoding='utf-8-sig', newline='') as stream:
        writer = csv.writer(stream)
        writer.writerow(
            [
                'trial',
                'method',
                'target',
                'epoch',
                'specialist',
                'n_2022_24',
                'win_rate',
                'log_loss',
                'n_priced',
                'priced_win_rate',
                'n_2024',
                'win_rate_2024',
                'calibrated_log_loss_2024',
                'priced_win_rate_2024',
                'seconds',
                'inputs',
            ]
        )
        for name, row in sorted(summary['models'].items()):
            writer.writerow(
                [
                    name,
                    row['algorithm'],
                    row['label'],
                    row.get('checkpoint'),
                    row.get('specialist', False),
                    summary['n'],
                    row['dev']['hit'],
                    row['dev']['loss'],
                    summary['matched'],
                    row['paired']['hit'],
                    summary['validation'],
                    row['last']['hit'],
                    row['last']['loss'],
                    row['last_paired']['hit'],
                    row['train_seconds'],
                    ' '.join(row['blocks']),
                ]
            )


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--folders', nargs='+', default=FOLDERS)
    args = parser.parse_args()
    result = studied(Dataset(args.folder), args.folder.parent, args.folders)
    table(result, args.output.with_suffix('.csv'))
    with args.output.with_suffix('.json').open('x') as out:
        json.dump(result, out, indent=2, allow_nan=False)
    print(result['variants'], 'model variants and', result['scores'], 'score files')
    for name, row in result['specialists'].items():
        print(name, row['specialist']['n'], row['pooled']['hits'], row['specialist']['hits'])
    tuning.display(result['models'], 12)
