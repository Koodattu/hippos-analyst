"""Aggregate coverage and limitations, with counts at the correct unit of observation."""

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path

from hippos_analyst import learning, prediction_features as f, predictions, race_results, rolling
from .dataset import first_leader
from .podium import finish
from .snapshot import EQUIPMENT
from .sport import coordinate
from .strength import COLD


def inventory(source):
    years, groups, codes = defaultdict(Counter), defaultdict(Counter), defaultdict(Counter)
    identities = defaultdict(set)
    starts = defaultdict(dict)
    exclusions, clocks = Counter(), Counter()
    for g in learning.read_private(source):
        r = g['race']
        day = g['key'][0]
        reason = rolling.reason(g)
        es = [e for e in g['entries'] if not e.get('absent')]
        if reason:
            exclusions[reason] += 1
            if r['startType'] in ('KOE', 'OPETUS', 'NUORET') and r['status'] == '2':
                for e in es:
                    codes['qualification_' + r['startType']][str(e.get('testStartAccepted'))] += 1
            if r['status'] == '0' and rolling.supported(r) and len(es) >= 2:
                groups['open'].update(n=1, field=len(es), profiles=sum(bool(e.get('born')) for e in es))
            continue
        prices = predictions.market_probs(dict(starters=es))
        order = finish(es)
        marks = r['marks']
        lead = first_leader(r, es)
        known = [str(m[1]) for m in marks if m[1]]
        primary = lead is not None
        a = r.get('before', {})
        outcome = [race_results.outcome(e) for e in es]
        winner = next(i for i, v in enumerate(outcome) if v['place'] == 1)
        measurements = dict(
            n=1,
            starters=len(es),
            podium=bool(order),
            market=bool(prices),
            both=bool(order and prices),
            profiles=sum(bool(e.get('born')) for e in es),
            all_profiles=all(e.get('born') and e.get('sire') and e.get('dam') for e in es),
            before=bool(a),
            same=bool(a.get('same')),
            prize=f.number(r.get('firstPrice')) > 0,
            ceiling=bool(r.get('ceiling')),
            prize_same=bool(a and a['prize'] == r['firstPrice']),
            gear=sum(runner.get('shoesFront') in ('K', 'E') for runner in es),
            sulky=sum(runner.get('americanSulkyKEX') in ('K', 'E') for runner in es),
            latitude=bool(coordinate(r)),
            surface=bool(r['trackCondition']),
            temperature=r.get('temperature') is not None,
            scheduled=bool(f.scheduled_at(r)),
            video_link=r['video'],
            raw_mark=r['timed'],
            parsed=bool(marks),
            early=primary,
            early_win=primary and lead == winner,
            early_podium=primary and bool(order) and lead in order,
            early_complete=primary and bool(order),
            early_market=primary and bool(prices),
            early_support=prices[lead] if prices and primary else 0,
            early_favourite=primary and bool(prices) and prices[lead] == max(prices),
            early_market_winner=primary and bool(prices) and lead == winner,
            named_twice=len(known) >= 2,
            new_leader=len(set(known)) >= 2,
            full_breakdown=bool(marks) and len(known) == len(marks),
            monte=bool(r['monte']),
        )
        if a.get('same'):
            clocks.update(
                active=len(es),
                field_changes=len(a['changes']),
                expectations=len(a['expectations']),
                known_surface=bool(a.get('condition')),
                price_book=bool(prices),
            )
            for e in es:
                key = str(e['programNumber'])
                early = a['gear'][key]
                clocks.update(gear_changed=early != [e.get(k) for k in EQUIPMENT])
                for old, k in zip(early, EQUIPMENT, strict=True):
                    clocks[k] += int(old != e.get(k))
        for key in ('all', day[:4], 'recent' if day >= '2025' else 'earlier'):
            years[key].update(measurements)
        for key in (r['eventType'], r['startForm'], r['startType']):
            groups[key].update(measurements)
        div = breed, mounted = rolling.division(r)
        for i, e in enumerate(es):
            for role in ('horse', 'driver', 'trainer'):
                if e.get(role + 'Id'):
                    identities[role].add(e[role + 'Id'])
            h = e['horseId']
            if e.get('born'):
                identities['profile'].add(h)
            for role in ('sire', 'dam'):
                if e.get(role):
                    identities[role].add(e[role])
                    identities['parents'].add(e[role])
            if div not in starts[h]:
                prior = starts[h]
                if (COLD.get(breed), mounted) in prior and prior[COLD[breed], mounted] < day:
                    codes['debut_after_related'][breed] += 1
                if (breed, not mounted) in prior and prior[breed, not mounted] < day:
                    codes['debut_after_other_discipline']['monte' if mounted else 'sulky'] += 1
            starts[h][div] = day
            broke = race_results.galloped(e)
            dq = outcome[i]['kind'] == 'disqualified'
            if dq:
                codes['dq'][str(e.get('disqualifiedCode'))] += 1
            for key in ('all', r['eventType'], r['startForm'], 'recent' if day >= '2025' else 'earlier'):
                groups[key + '_safety'].update(
                    n=1,
                    dq=dq,
                    gallop=broke,
                    both=dq and broke,
                    w_broke=broke and winner == i,
                    wins=winner == i,
                )
    people = {k: len(v) for k, v in identities.items()}
    for k in ('sire', 'dam', 'parents'):
        people[k + '_raced'] = len(identities[k] & identities['horse'])
    return dict(years=years, counts=people, groups=groups, codes=codes, pre=clocks, excluded=exclusions)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    result = inventory(args.source)
    with args.output.open('x') as out:
        json.dump(result, out, indent=2, allow_nan=False)
    print(result['counts'], result['pre'])
    print(dict(result['years']['all']))
