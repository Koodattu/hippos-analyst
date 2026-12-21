"""What helped the six-member network? Matched retraining in the development period only."""

import argparse
import json
from pathlib import Path

import numpy as np

from . import recipe
from .dataset import Dataset
from .evaluate import comparable
from .scoring import Period, paired_interval


REFERENCES = {89: 'replicate/six_16', 551: 'confirm/six551_16', 201: 'confirm/six201_16'}
# An omitted block does not necessarily remove all evidence of the concept.
# For example the last twelve starts still identify driver changes. Removing
# the prior error records also requires removing two downstream summaries.
CHANGES = dict(
    auxiliary=dict(podium_weight=0.0, extra=0.0, withheld=['public']),
    public=dict(withheld=['public']),
    favourite=dict(favourite=0.0),
    podium=dict(podium_weight=0.0),
    incidents=dict(withheld=['incidents']),
    lead=dict(withheld=['lead']),
    errors=dict(omit=['feedback', 'past_book', 'votes']),
    people=dict(omit=['people', 'decisions', 'pairs', 'people_field']),
    grade=dict(omit=['grade', 'company']),
)


def jobs():
    base = recipe.plans('controls', *recipe.CALIBRATION)['nets'][0]
    return [
        dict(base, name=f'{key}_{seed}', seed=seed, save=False, blind=False, **change)
        for key, change in CHANGES.items()
        for seed in REFERENCES
    ]


def effect(period, baseline, changed):
    """First average the paired differences across seeds, then resample whole days."""
    if set(changed) != set(baseline) or not baseline:
        raise ValueError('Missing paired seeds')

    def deltas(metric):
        return np.stack([baseline[k][metric] - changed[k][metric] for k in baseline])

    wins = deltas('hit')
    if wins.shape != (len(baseline), len(period.days)):
        raise ValueError('Missing paired races')
    result = {}
    for key, mask in [('all', np.ones(len(period.days), bool)), ('priced', period.paired)]:
        result[key] = dict(
            n=int(mask.sum()),
            gains=wins[:, mask].sum(axis=1).tolist(),
            hit=paired_interval(period.days[mask], wins[:, mask].mean(axis=0)),
            loss=paired_interval(period.days[mask], deltas('loss')[:, mask].mean(axis=0)),
        )
    return result


def compare(period, root):
    def checked(stem):
        path = root / stem
        metadata = json.loads(path.with_suffix('.json').read_text())
        if (metadata['first'], metadata['last']) != (period.first, period.last):
            raise ValueError('Expected development scores at the training cutoff')
        metrics = period.evaluate(period.read(path))
        if abs(metrics['hit'].sum() - metadata['metrics']['hits']) > 1.0e-4:
            raise ValueError('Stored winner count differs')
        return comparable(metadata['config']), metrics

    refs, original = {}, {}
    for seed, stem in REFERENCES.items():
        refs[seed], original[seed] = checked(stem)
        first = next(iter(refs.values()))
        if refs[seed] != dict(first, seed=seed):
            raise ValueError('Expected only the initialization to change')
    results = {}
    for key, change in CHANGES.items():
        removed = {}
        for seed in REFERENCES:
            config, removed[seed] = checked(f'controls/{key}_{seed}_16')
            if config != dict(refs[seed], **change):
                raise ValueError(f'Additional changes for {key} with seed {seed}')
        results[key] = effect(period, original, removed)
    return dict(
        seeds=list(REFERENCES),
        winners=[v['hit'].sum().item() for v in original.values()],
        n=len(period.days),
        changes=results,
    )


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--plan', action='store_true')
    args = parser.parse_args()
    result = (
        jobs()
        if args.plan
        else compare(Period(Dataset(args.folder), *recipe.CALIBRATION), args.folder.parent)
    )
    with args.output.open('x') as out:
        json.dump(result, out, indent=2, allow_nan=False)
    print(len(result) if args.plan else {k: v['all']['gains'] for k, v in result['changes'].items()})
