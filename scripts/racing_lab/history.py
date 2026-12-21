"""Separate, earlier qualification records, prior-start memory and observed timing checks."""

import argparse
import math
from collections import defaultdict, deque
from datetime import date
from itertools import groupby
from pathlib import Path

import numpy as np

from hippos_analyst import learning, prediction_features as f, predictions, race_results, rolling
from .blocks import Blocks
from .dataset import Dataset, first_leader
from .sport import log_prize, NA

LOOKBACK = 12
TRIALS = ('KOE', 'OPETUS', 'NUORET')
COLUMNS = dict(
    qualifying=[
        f'{kind}_{stat}'
        for kind in TRIALS
        for stat in ('count', 'days', 'km', 'valid', 'break', 'latest_accepted')
    ],
    sequence='days position win placed gallop dq ran km distance back lane logprize lnpaid '
    'market market_rank leader n auto previous_driver previous_trainer'.split(),
    declared='front rear sulky changed_driver expected_win expected_place'.split(),
)


def trials(source):
    for group in learning.read_private(source):
        race = group['race']
        if race['startType'] not in TRIALS or race['status'] != '2':
            continue
        day = date.fromisoformat(group['key'][0]).toordinal()
        for e in group['entries']:
            if not e.get('absent'):
                yield day, e, race


def trial_key(race, e):
    return race['startType'], e['horseId'], race['monte']


def qualifying(race, e, logs, day):
    row = []
    for kind in TRIALS:
        record = logs.get((kind, e['horseId'], race['monte']))
        if record:
            count, when, km, accepted, gallop, breed = record
            if breed in (race['eventType'], 'YHDISTETTY', 'YHDISTETTY_NR'):
                row.extend([count, day - when, km, accepted, gallop, int(accepted == 1 and day - when <= 90)])
                continue
        row.extend([0, NA, NA, NA, NA, 0])
    return row


def declared(race, runner):
    """Describe only timestamped declarations. Missing as-of rows stay missing."""
    earlier = race.get('before', {})
    if not earlier.get('same'):
        return [NA] * 6
    key = str(runner['programNumber'])
    values = earlier['gear'][key]
    target = earlier['expectations'].get(key)
    return [
        *({'K': 1, 'E': 0}.get(v, NA) for v in values),
        int(key in earlier['changes']),
        int(target == 'VOITTO') if target else NA,
        int(target in ('VOITTO', 'TOP3')) if target else NA,
    ]


def event(group, day, index, leader, market):
    r, es = group['race'], group['starters']
    e = es[index]
    result = race_results.outcome(e)
    place = result['place']
    n = len(es)
    return [
        day,
        ((place or n) - 1) / (n - 1),
        int(place == 1),
        int(0 < (place or 0) <= 3),
        int(race_results.galloped(e)),
        int(result['kind'] == 'disqualified'),
        int(place is not None),
        (f.kilometre_seconds(e.get('kilometerTime')) or NA) if place else NA,
        f.number(e.get('distance')),
        f.number(e.get('distance')) - f.number(r['baseDistance']),
        f.number(e.get('lane')),
        log_prize(r),
        math.log1p(max(0, f.number(e.get('price')))),
        market[index] if market else NA,
        1 + sum(v > market[index] for v in market) if market else NA,
        int(leader == index) if leader is not None else NA,
        n,
        int(r['startForm'] == 'RYHMALAHTO'),
        e.get('driverId') or 0,
        e.get('trainerId') or 0,
    ]


def build(data, source):
    sink = Blocks(data, COLUMNS)
    memory = np.full((len(data.ids), LOOKBACK), -1, dtype=np.int32)
    history = defaultdict(lambda: deque(maxlen=LOOKBACK))
    logs = {}
    trial = iter(trials(source))
    latest = next(trial, None)
    index = 0
    for iso, items in groupby(data.aligned(source), lambda g: g['key'][0]):
        day = date.fromisoformat(iso).toordinal()
        while latest and latest[0] < day:
            when, e, race = latest
            key = trial_key(race, e)
            logs[key] = (
                logs.get(key, (0,))[0] + 1,
                when,
                f.kilometre_seconds(e.get('kilometerTime')) or NA,
                {'K': 1, 'E': 0}.get(e.get('testStartAccepted'), NA),
                int(race_results.galloped(e)),
                race['eventType'],
            )
            latest = next(trial, None)
        update = []
        for g in items:
            r, es = g['race'], g['starters']
            leader = first_leader(r, es)
            market = None if g.get('unlabelled') else predictions.market_probs(g)
            for i, e in enumerate(es):
                key = rolling.division(r), e['horseId']
                prior = history[key]
                if prior:
                    memory[index, -len(prior) :] = list(prior)
                sink.append('qualifying', qualifying(r, e, logs, day))
                sink.append('declared', declared(r, e))
                if g.get('unlabelled'):
                    # The recurrent reader uses only day and identity comparisons for this row.
                    sink.append(
                        'sequence',
                        [
                            day,
                            *([NA] * (len(COLUMNS['sequence']) - 3)),
                            e.get('driverId') or 0,
                            e.get('trainerId') or 0,
                        ],
                    )
                else:
                    sink.append('sequence', event(g, day, i, leader, market))
                    update.append((key, index))
                index += 1
        for key, row in update:
            history[key].append(row)
    if index != len(data.ids):
        raise ValueError('History and features disagree')
    # Sequence values are past-result records, deliberately outside the feature block allowlist.
    with (data.folder / 'history.npy').open('xb') as f_out:
        np.save(f_out, memory, allow_pickle=False)
    sink.save()


def prior_columns(data):
    """Give trees the same previous starts as the GRU, without raw identifiers."""
    from .serving import prior

    fields = COLUMNS['sequence'][1:-2] + ['log_age', 'same_driver', 'same_trainer', 'valid']
    keys = [f'prior_{n}_{k}' for n in range(LOOKBACK, 0, -1) for k in fields]
    source = data.load('history')
    if source.shape != (len(data.ids), LOOKBACK):
        raise ValueError('History and features disagree')
    sink = Blocks(data, {'prior_starts': keys}, bounded=True)
    for i in range(0, len(source), 4096):
        rows = np.arange(i, min(i + 4096, len(source)))
        # prior() verifies the date on every reference, including within training.
        values = prior(data, rows, source[rows], extended=False)
        if values.shape != (len(rows), LOOKBACK, len(fields)):
            raise ValueError('Unexpected prior event fields')
        sink.values['prior_starts'].frombytes(values.tobytes())
        sink.flush('prior_starts')
    sink.save()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path, nargs='?', help='Omit with --prior-starts')
    parser.add_argument('folder', type=Path)
    parser.add_argument(
        '--prior-starts', action='store_true', help='Flatten already prepared history for trees'
    )
    args = parser.parse_args()
    if args.prior_starts == bool(args.source):
        parser.error('Supply a source or --prior-starts')
    if args.prior_starts:
        prior_columns(Dataset(args.folder))
    else:
        build(Dataset(args.folder), args.source)
