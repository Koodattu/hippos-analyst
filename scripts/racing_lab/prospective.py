"""Freeze local forecasts before the scheduled start. Score only the exact original fields."""

import argparse
import hashlib
import json
import math
import time
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

from hippos_analyst import learning, prediction_features as f, predictions, race_results, rolling
from . import podium


def validate(record):
    """Refuse backdating, duplicate fields and incomplete probabilities."""
    issued = record['issued']
    if not record['captured'] <= issued or not record['models'] or 'market' in record['models']:
        raise ValueError('Invalid forecast time or model set')
    fields = {}
    for card in record['races']:
        key = tuple(card['key'])
        order = card['programs']
        if (
            key in fields
            or key[0] <= record['through']
            or card['scheduled'] <= issued + 300
            or len(order) < 2
            or len(order) != len(set(order))
            or not card['signature']
        ):
            raise ValueError('Field or cutoff mismatch')
        if set(card['win']) != set(record['models']):
            raise ValueError('Missing model estimates')
        for p in card['win'].values():
            if (
                len(p) != len(order)
                or not all(0 <= v <= 1 for v in p)
                or not math.isclose(sum(p), 1.0, abs_tol=1.0e-7)
            ):
                raise ValueError('Incomplete probabilities')
        fields[key] = card
    if not fields:
        raise ValueError('No unlabelled cards ahead of the forecast cutoff')
    return fields


def freeze(source, folder, models):
    """Use a fixed local capture and the actual clock. No predictions read from disk."""
    from . import dataset, preview, serving

    data = dataset.Dataset(folder)
    span = preview.unlabelled(data)
    serving.torch.set_num_threads(1)
    results, versions = {}, {}
    for alias, path in models.items():
        engine = serving.Runtime(path.parent, path)
        _, scores = engine.from_matrix(span)
        results[alias] = scores['win']
        versions[alias] = serving.checksum(path / 'manifest.json')
    # Read dates from the same raw cards. Dataset.aligned checks signatures,
    # entry counts and the source watermark before issuing a prediction.
    races = []
    step = 0
    for group in data.aligned(source):
        if not group['unlabelled']:
            continue
        row = span.races[len(races)]
        programs = [str(e['programNumber']) for e in group['starters']]
        if row['numbers'] != programs:
            raise ValueError('Starter order changed')
        stop = step + len(programs)
        races.append(
            dict(
                key=group['key'],
                signature=group['signature'],
                programs=programs,
                scheduled=f.scheduled_at(group['race']),
                win={k: v[step:stop].tolist() for k, v in results.items()},
            )
        )
        step = stop
    if step != len(span.ids) or len(races) != len(span.races):
        raise ValueError('Missing forecast rows')
    issued = time.time()
    record = dict(
        captured=data.info['captured'],
        issued=issued,
        source=data.info['source'],
        through=data.days[span.first - 1],
        models=versions,
        training=span.first,
        races=[c for c in races if c['scheduled'] > issued + 300],
        excluded=sum(c['scheduled'] <= issued + 300 for c in races),
    )
    validate(record)
    return record


def evaluate(record, groups):
    fields = validate(record)
    counts, stats, seen = Counter(), defaultdict(Counter), set()
    for g in groups:
        key = g['key']
        if key not in fields:
            continue
        if key in seen:
            raise ValueError('Duplicate result')
        seen.add(key)
        card = fields[key]
        if g['signature'] != card['signature'] or f.scheduled_at(g['race']) != card['scheduled']:
            counts['changed'] += 1
            continue
        reason = rolling.reason(g)
        if reason:
            counts[reason] += 1
            continue
        actual = f.scheduled_at(dict(g['race'], plannedTime=g['race'].get('actualTime') or 'invalid'))
        if actual and abs(actual - card['scheduled']) <= 7200 and actual <= record['issued'] + 300:
            counts['too_late'] += 1
            continue
        if not actual or abs(actual - card['scheduled']) > 7200:
            counts['scheduled_only'] += 1
        by_number = {str(e['programNumber']): e for e in g['entries'] if not e.get('absent')}
        if set(by_number) != set(card['programs']) or len(by_number) != sum(
            not e.get('absent') for e in g['entries']
        ):
            raise ValueError('Starter set disagrees with field signature')
        starters = [by_number[n] for n in card['programs']]
        (i,) = [j for j, e in enumerate(starters) if race_results.winner(e)]
        places = podium.finish(starters)
        market = predictions.market_probs(dict(g, starters=starters))
        counts['evaluated'] += 1
        predictions_by_name = dict(card['win'])
        if market:
            predictions_by_name['market'] = market
            counts['priced'] += 1
        for name, p in predictions_by_name.items():
            score = podium.scores_for(starters, p, i)
            for cohort, include in [('all', name != 'market'), ('priced', bool(market))]:
                if include:
                    stats[f'{cohort}/{name}/win'].update(score)
                    if places:
                        stats[f'{cohort}/{name}/podium'].update(n=1, **podium.measure(p, places))
    counts['missing'] = len(fields) - len(seen)
    return dict(
        submitted=len(fields),
        counts=counts,
        metrics={
            name: dict(n=row['n'], **{k: v / row['n'] for k, v in row.items() if k != 'n'})
            for name, row in stats.items()
        },
    )


def digest(path):
    with path.open('rb') as src:
        return hashlib.file_digest(src, 'sha256').hexdigest()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest='mode', required=True)
    issue = modes.add_parser('freeze')
    issue.add_argument('source', type=Path)
    issue.add_argument('folder', type=Path)
    issue.add_argument('output', type=Path)
    issue.add_argument('models', nargs='+', type=Path)
    check = modes.add_parser('score')
    check.add_argument('record', type=Path)
    check.add_argument('digest')
    check.add_argument('source', type=Path)
    check.add_argument('output', type=Path)
    args = parser.parse_args()
    if args.mode == 'freeze':
        models = {p.name: p for p in args.models}
        if len(models) != len(args.models):
            parser.error('Expected distinct model folders')
        answer = freeze(args.source, args.folder, models)
        print(
            datetime.fromtimestamp(answer['issued'], timezone.utc).isoformat(),
            len(answer['races']),
            'fields',
            answer['excluded'],
            'too late',
        )
    else:
        if digest(args.record) != args.digest:
            parser.error('Forecast file changed')
        answer = evaluate(json.loads(args.record.read_text()), learning.read_private(args.source))
        print(answer['counts'])
    with args.output.open('x') as out:
        json.dump(answer, out, indent=2, allow_nan=False)
    print(digest(args.output))
