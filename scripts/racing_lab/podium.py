"""Audit a frozen forward replay, with separate denominators for wins and podiums."""

import argparse
import gzip
import json
import math
from collections import Counter, defaultdict
from pathlib import Path

from hippos_analyst import learning, predictions, race_results

EPS = 1e-12


def finish(starters):
    """Only unambiguous, complete 1–2–3 results. A DQ position is never a place."""
    order = {}
    for i, runner in enumerate(starters):
        place = race_results.outcome(runner)['place']
        if place in (1, 2, 3):
            if place in order or '=' in str(runner['placing']):
                return None
            order[place] = i
    return (order[1], order[2], order[3]) if len(order) == 3 else None


def measure(scores, podium):
    """Expected credit over all permutations within tied forecast ranks."""
    k = 3
    boundary = sorted(scores, reverse=True)[k - 1]
    fixed = {i for i, p in enumerate(scores) if p > boundary + EPS}
    tied = {i for i, p in enumerate(scores) if abs(p - boundary) <= EPS}
    actual = set(podium)
    open_slots = k - len(fixed)
    correct_set = fixed <= actual <= fixed | tied
    exact = 1.0
    remaining = list(range(len(scores)))
    for i in podium:
        high = max(scores[j] for j in remaining)
        if abs(scores[i] - high) > EPS:
            exact = 0.0
            break
        exact /= sum(abs(scores[j] - high) <= EPS for j in remaining)
        remaining.remove(i)
    top = best(scores)
    return dict(
        win=int(podium[0] in top) / len(top),
        pick_places=len(top & actual) / len(top),
        winner_covered=int(podium[0] in fixed) + int(podium[0] in tied) * open_slots / len(tied),
        overlap=len(actual & fixed) + len(actual & tied) * open_slots / len(tied),
        set=int(correct_set) / math.comb(len(tied), open_slots),
        order=exact,
    )


def best(ps):
    high = max(ps)
    return {i for i, p in enumerate(ps) if abs(p - high) < EPS}


def scores_for(starters, ps, winner):
    i = best(ps)
    hit = int(winner in i) / len(i)
    subset = [starters[j] for j in i]
    return dict(
        n=1,
        hits=hit,
        loss=-math.log(max(ps[winner], 1e-15)),
        confidence=max(ps),
        gallop=sum(map(race_results.galloped, subset)) / len(i),
        dq=sum(race_results.outcome(e)['kind'] == 'disqualified' for e in subset) / len(i),
    )


def replay_fields(source, replay):
    """Streaming merge. Signatures protect against stale fields and runner order changes."""
    with gzip.open(replay) as stream:
        next(stream)
        records = (json.loads(row) for row in stream)
        forecast = next(records, None)
        for group in learning.read_private(source):
            if forecast is None:
                break
            key, signature, numbers, counts, probs = forecast
            if tuple(key) != group['key']:
                continue
            starters = [e for e in group['entries'] if not e.get('absent')]
            if signature != group['signature'] or numbers != [str(e['programNumber']) for e in starters]:
                raise ValueError('Replay and source disagree')
            if len(probs) != len(numbers) or len(counts) != len(numbers) or not math.isclose(sum(probs), 1):
                raise ValueError('Invalid prediction')
            group.update(starters=starters, history=counts, probabilities=probs)
            yield group
            forecast = next(records, None)
        if forecast is not None:
            raise ValueError('Unmatched replay row')


def audit(source, replay):
    stats = defaultdict(Counter)
    for g in replay_fields(source, replay):
        ps, starters = g['probabilities'], g['starters']
        m = predictions.market_probs(g)
        actual = finish(starters)
        (w,) = [i for i, e in enumerate(starters) if race_results.winner(e)]
        day = g['key'][0]
        periods = ['archive', day[:4]]
        if day >= '2025':
            periods.append('recent')
        metrics = scores_for(starters, ps, w)
        odds = scores_for(starters, m, w) if m else None
        a, b = best(ps), best(m) if m else set()
        for period in periods:

            def add(section, **kwargs):
                stats[f'{period}/{section}'].update(kwargs)

            add('win/all', **metrics)
            if actual:
                add('podium/all', n=1, **measure(ps, actual))
            if not m:
                continue
            add('win/paired', **metrics)
            add('win/market', **odds)
            if actual:
                n = len(ps)
                add('podium/paired', n=1, **measure(ps, actual))
                add('podium/market', n=1, **measure(m, actual))
                add(
                    'podium/random',
                    n=1,
                    win=1 / n,
                    pick_places=3 / n,
                    winner_covered=3 / n,
                    overlap=9 / n,
                    set=1 / math.comb(n, 3),
                    order=1 / math.perm(n, 3),
                )
                if n > 3:
                    add('competitive/paired', n=1, **measure(ps, actual))
                    add('competitive/market', n=1, **measure(m, actual))
            if len(a) != 1 or len(b) != 1:
                add('decisions', tied_forecast=1)
                continue
            (i,) = a
            (j,) = b
            category = (
                'both' if w == i == j else 'model_only' if w == i else 'market_only' if w == j else 'neither'
            )
            add('decisions', **{category: 1})
            add(
                'errors/' + category,
                n=1,
                model_gallop=metrics['gallop'],
                model_dq=metrics['dq'],
                market_gallop=odds['gallop'],
                market_dq=odds['dq'],
                same_pick=int(i == j),
                model_winner_rank=1 + sum(v > ps[w] + EPS for v in ps),
                market_winner_rank=1 + sum(v > m[w] + EPS for v in m),
            )
            groups = [
                'agree' if i == j else 'disagree',
                g['race']['eventType'],
                g['race']['startForm'],
                'monte' if g['race']['monte'] else 'sulky',
                'history_short' if g['history'][i] < 3 else 'history_long',
                'n_small' if len(ps) <= 8 else 'n_mid' if len(ps) <= 12 else 'n_large',
                'close' if max(ps) - sorted(ps)[-2] < 0.05 else 'clear',
                'confidence_' + str(int(max(ps) * 10)),
            ]
            if i != j and max(m) > 0.4:
                groups.append('strong_against')
            for label in groups:
                add(
                    'group/' + label,
                    **metrics,
                    market_hits=odds['hits'],
                    market_loss=odds['loss'],
                    market_gallop=odds['gallop'],
                    market_dq=odds['dq'],
                )
    return dict(stats)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('replay', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    result = audit(args.source, args.replay)
    if not result:
        raise ValueError('No matching fields')
    args.output.parent.mkdir(exist_ok=True, parents=True)
    with args.output.open('x', encoding='utf-8') as file:
        json.dump(result, file, allow_nan=False, sort_keys=True, indent=2)
    for name, row in result.items():
        if name.split('/')[0] in ('archive', 'recent') and '/group/' not in name:
            print(name, dict(row))
