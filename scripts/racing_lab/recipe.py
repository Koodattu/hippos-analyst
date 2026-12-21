"""Reproduce the selected model from prepared matrices, without any development trial directory."""

import argparse
import json
from pathlib import Path

BASE = (
    'base grade market speed pace people risk form qualifying rivals decisions pairs gear venue '
    'relative bridge transfer ability selection context draw feedback'
).split()
EXTENDED = BASE + 'extended_marks clocks faults simulation'.split()
NETWORK = (
    EXTENDED
    + (
        'circuit absences time_meeting company fitness people_field past_book votes ratings network draw_bias'
    ).split()
)
CALIBRATION = ('2022', '2025')


def plans(name, start, end, *, six_cpu=False):
    """The frozen four networks, ordinal tree and four auxiliary trees. No private parameters."""
    if start >= end or not name or Path(name).name != name or name in ('.', '..'):
        raise ValueError('Expected a run name and an increasing date range')
    shared = dict(start=start, end=end, blind=True, save=True)
    nets = []
    for key, seed, width, dropout, members, teacher, memory in [
        ('six', 89, 176, 0.16, 6, 9, True),
        ('wide', 4, 256, 0.22, 4, 9, True),
        ('support', 89, 192, 0.18, 5, 13, True),
        ('history', 222, 192, 0.2, 3, 9, 'extended'),
    ]:
        nets.append(
            dict(
                **shared,
                name='replicate_' + key,
                blocks=NETWORK,
                context='attention',
                epochs=16,
                stop_at=16,
                save_at=[],
                decay=True,
                preprocess='signed_log',
                lr=0.0015,
                seed=seed,
                hidden=width,
                dropout=dropout,
                members=members,
                teacher=teacher,
                favourite=1.75,
                memory=memory,
            )
        )
    if six_cpu:
        job = dict(nets[0], device='cpu', compact=True, micro_batch=32, skip_padding=True)
        return dict(nets=[job], groups=dict(net=[name + '/nets/' + job['name'] + '_16']))
    trees = [
        dict(
            **shared,
            device='CPU',
            name='ratings',
            kind='lgb_pl',
            label='ordered',
            blocks=EXTENDED + ['ratings'],
            depth=6,
            steps=540,
            lr=0.06,
            penalty=10,
        )
    ]
    groups = dict(net=[name + '/nets/' + job['name'] + '_16' for job in nets], tree=[name + '/trees/ratings'])
    for target in ('place', 'lead', 'gallop', 'dq'):
        lead = target == 'lead'
        trees.append(
            dict(
                **shared,
                device='CPU',
                name='alt_' + target,
                blocks=BASE,
                label=target,
                kind='lgb_group' if lead else 'lgb_binary',
                steps=320 if lead else 300,
                lr=0.075,
            )
        )
        groups[target if target == 'place' else target + '_tree'] = [name + '/trees/alt_' + target]
    return dict(nets=nets, trees=trees, groups=groups)


def calibration(folder, groups):
    """Re-estimate exactly the mixture and probability scales, before the final test period."""
    from . import ensemble
    from .dataset import Dataset
    from .scoring import Period

    p = Period(Dataset(folder), *CALIBRATION)
    root = folder.parent
    for files in groups.values():
        for stem in files:
            meta = json.loads((root / (stem + '.json')).read_text())
            if (meta['first'], meta['last']) != (p.first, p.last):
                raise ValueError('Calibration needs separate scores trained through 2021')
    scores = ensemble.panel(p, root, groups)
    return dict(weights=ensemble.recipe(p, scores, 'dual'))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run', type=Path, help='New directory beside the prepared matrices')
    parser.add_argument('--dates', nargs=2, default=CALIBRATION, metavar=('START', 'END'))
    choice = parser.add_mutually_exclusive_group()
    choice.add_argument('--calibrate', type=Path, help='Read previously fitted scores for the 2022–24 fields')
    choice.add_argument('--six-cpu', action='store_true', help='Train only the six-way winner network on CPU')
    args = parser.parse_args()
    if args.calibrate:
        if args.run.parent.resolve() != args.calibrate.parent.resolve():
            parser.error('The run must be beside the prepared matrices')
        groups = json.loads((args.run / 'groups.json').read_text())
        output = {'calibration': calibration(args.calibrate, groups)}
    else:
        output = plans(args.run.name, *args.dates, six_cpu=args.six_cpu)
        args.run.mkdir()
    for name, value in output.items():
        with (args.run / (name + '.json')).open('x') as out:
            json.dump(value, out, allow_nan=False, indent=2)
