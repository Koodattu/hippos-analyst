"""Integrate over *predicted* lead and gait scenarios, keeping outcomes strictly in training."""

import argparse
import json
from pathlib import Path

import numpy as np
from scipy.special import expit

from .dataset import Dataset
from .models import fit, matrix, softmax, summarize, targets, trial

BLOCKS = ['base', 'speed', 'market', 'grade', 'rivals', 'relative', 'risk', 'pace', 'people']
STRUCTURAL = ['base', 'grade', 'pace', 'draw', 'ability', 'risk', 'bridge']


def leader_scenarios(sizes):
    """Expand each test race once per possible leader, each copy still a complete field."""
    start = np.r_[0, np.cumsum(sizes)[:-1]]
    counts = np.repeat(sizes, sizes)
    leaders = np.repeat(np.arange(sum(sizes)), counts)
    local = np.arange(len(leaders)) - np.repeat(np.cumsum(counts) - counts, counts)
    runners = np.repeat(start, sizes * sizes) + local
    return runners, leaders, counts


def given_leader(x, runners, leaders):
    """Leader-versus-runner context that is recomputed in every hypothetical field."""
    # The first block is the same 44-column rolling model in every experiment.
    own = x[runners]
    other = x[leaders, :28]
    return np.column_stack(
        (
            own,
            leaders == runners,
            other[:, [0, 2, 7, 9, 15, 18, 24]],
            own[:, 0] - other[:, 0],
            own[:, 2] - other[:, 2],
            own[:, 7] - other[:, 7],
        )
    ).astype('f')


def integrated_lead(leader_probability, conditionals, runners, leaders):
    # No winner, actual lead, actual pace or finishing times in this calculation.
    return np.bincount(
        runners, weights=conditionals * leader_probability[leaders], minlength=len(leader_probability)
    )


def integrated_gait(finish, break_given_finish, clean, broke, sizes):
    raw = finish * ((1 - break_given_finish) * clean + break_given_finish * broke)
    return softmax(np.log(raw.clip(1e-12)), sizes)


def run(data, folder, start='2022', end='2025', device='GPU', seed=42):
    first, last = data.cut(start), data.cut(end)
    if not 0 < first < last:
        raise ValueError('Bad train/test cut')
    a, b = data.starts[[first, last]]
    sizes = data.sizes[first:last]
    y = data.label('win')[:a]
    ids = data.ids[:a]
    folder.mkdir(exist_ok=True, parents=True)

    def prior(label):
        trial(
            data,
            folder,
            label,
            BLOCKS,
            start=start,
            end=end,
            kind='cat' if label == 'lead' else 'cat_binary',
            label=label,
            steps=430,
            lr=0.08,
            device=device,
            seed=seed,
        )
        return np.load(folder / (label + '.npy'), allow_pickle=False)

    def write(name, p):
        if not (
            np.isfinite(p).all()
            and (p >= 0).all()
            and np.allclose(np.add.reduceat(p, data.starts[first:last] - a), 1.0, atol=1e-5)
        ):
            raise ValueError('Scenario mixture does not sum to one')
        raw = np.log(p.clip(1e-15))
        stats = summarize(data, first, last, raw)
        result = dict(
            first=first,
            last=last,
            metrics=stats,
            config=dict(
                source=data.info['source'], start=start, end=end, blocks=STRUCTURAL, device=device, seed=seed
            ),
        )
        with (folder / (name + '.npy')).open('xb') as f:
            np.save(f, raw, allow_pickle=False)
        with (folder / (name + '.json')).open('x') as out:
            json.dump(result, out, allow_nan=False, indent=2)
        print(name, stats, flush=True)

    if not (folder / 'gait.json').exists():
        finish = expit(prior('finishes'))
        conditional = expit(prior('break_finisher'))
        x = matrix(data, BLOCKS)[:b]
        ok = targets(data, 'finishes')[:a].astype(bool)
        # One model learns from both realized cases on earlier days. Each test runner is
        # scored in BOTH states. This permits an occasional win despite breaking gait.
        training = np.column_stack((x[:a], data.label('gallop')[:a]))[ok]
        test = np.column_stack((np.tile(x[a:b], (2, 1)), np.repeat(np.array([0, 1], 'f'), b - a)))
        logits = fit(training, y[ok], ids[ok], test, 'cat_binary', 480, 6, seed, device, 0.075, 7)
        clean, broke = np.split(expit(logits), 2)
        write('gait', integrated_gait(finish, conditional, clean, broke, sizes))
        del x, training, test

    if not (folder / 'pace.json').exists():
        q = softmax(prior('lead'), sizes)
        x = matrix(data, STRUCTURAL)[:b]
        outcome = data.label('lead')[:a]
        observed = outcome >= 0
        leaders = np.flatnonzero(outcome == 1)
        n = data.sizes[:first][outcome[data.starts[:first]] >= 0]
        if len(leaders) != len(n) or sum(n) != sum(observed):
            raise ValueError('Missing or ambiguous opening leaders')
        train = given_leader(x, np.flatnonzero(observed), np.repeat(leaders, n))
        runners, hypothetical, counts = leader_scenarios(sizes)
        test = given_leader(x[a:b], runners, hypothetical)
        scores = fit(train, y[observed], ids[observed], test, 'cat', 480, 6, seed, device, 0.075, 7)
        write('pace', integrated_lead(q, softmax(scores, counts), runners, hypothetical))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--start', default='2022')
    parser.add_argument('--end', default='2025')
    parser.add_argument('--device', default='GPU', choices=('CPU', 'GPU'))
    args = parser.parse_args()
    run(Dataset(args.folder), args.output, args.start, args.end, args.device)
