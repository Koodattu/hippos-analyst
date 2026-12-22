"""Private, read-only evaluation of live forecasts against timestamped Toto books."""

import argparse
import json
import math
import sqlite3
import time
from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path

from . import api, packing, prediction_features as features, prediction_store, predictions
from . import race_results, toto


def book(observation, minutes, race, entries):
    """Align quotes to active starters, without filling gaps from other observations."""
    body = json.loads(observation['body'])
    planned = features.scheduled_at(race)
    actual = features.scheduled_at(dict(race, plannedTime=race.get('actualTime')))
    if not planned or (race.get('actualTime') and not actual):
        return None, 'unknown_start'
    start = min(planned, observation['scheduled_start'], body['scheduled_by_provider'])
    cutoff = start - minutes * 60
    at = observation['observed_at']
    if (observation['phase'] != 'before_scheduled_start' or body['pool_status'] not in ('OPEN', 'CONNECTED')
            or not 0 < body['updated'] <= at < cutoff or not 0 < body['field_at'] <= at
            or (actual and at >= actual-300)):
        return None, 'invalid_time_or_pool'
    withdrawn = {str(e['programNumber']) for e in entries if e.get('absent')}
    active = [e for e in entries if not e.get('absent')]
    ids = {str(e['programNumber']): str(e['horseId']) for e in entries}
    if (withdrawn != set(body['scratched']) or len(ids) != len(entries) or len(active) < 2
            or len(set(ids.values())) != len(entries)
            or any(ids.get(q['number']) != str(q['horse_id']) for q in body['odds'])):
        return None, 'changed_field'
    odds = {q['number']: q['probable'] for q in body['odds']}
    if len(odds) != len(body['odds']) or any(not odds.get(str(e['programNumber'])) for e in active):
        return None, 'incomplete_prices'
    weights = [1 / odds[str(e['programNumber'])] for e in active]
    total = sum(weights)
    return ([v/total for v in weights], cutoff, at, body['updated']), None


def forecasts(db, key, race, entries, starters, cutoffs):
    """Use the last live version available per checkpoint, never a replay or a later correction."""
    result = {m: {} for m in cutoffs}
    signature = features.signature(race, entries)
    actual = features.scheduled_at(dict(race, plannedTime=race.get('actualTime')))
    seen = set()
    for mode, saved, created, raw in db.execute("""
            SELECT p.mode,p.signature,p.created_at,p.body FROM predictions p
            WHERE date=? AND track=? AND number=? AND mode IN ('forecast','neural','cat5')
            ORDER BY created_at DESC,id DESC""", key):
        eligible = [m for m, cutoff in cutoffs.items() if created < cutoff and (m,mode) not in seen]
        seen.update((m,mode) for m in eligible)
        if not eligible or saved != signature:
            continue
        b = json.loads(raw)
        if (b['mode'] != mode or b['created_at'] != created or not b['scheduled_at']
                or not 0 < b['field_observed_at'] <= created
                or max(b['training_end'],b['calibration_end']) >= key[0]
                or (actual and created >= actual-300)):
            continue
        values = {(str(r['number']),str(r['horse_id'])): r['probability'] for r in b['runners']}
        ps = [values.get((str(e['programNumber']),str(e['horseId']))) for e in starters]
        if (len(ps) != len(values) or len(ps) != len(b['runners'])
                or any(p is None or not 0 <= p <= 1 for p in ps) or abs(sum(ps)-1)>1e-6):
            continue
        for minutes in eligible:
            if created < b['scheduled_at']-minutes*60:
                result[minutes][mode] = ps
    return result


def leaders(ps):
    return {i for i,p in enumerate(ps) if abs(p-max(ps)) < 1e-12}


def average(*vectors):
    return [sum(row)/len(row) for row in zip(*vectors, strict=True)]


def compare(rows):
    """All candidates within a comparison share exactly the same races."""
    if not rows:
        return {'races': 0}
    groups = [{'y': y} for y,_ in rows]
    metrics = {}
    for name in rows[0][1]:
        score = predictions.metrics(groups, [ps[name] for _,ps in rows])
        metrics[name] = {k: round(score[k],6) for k in ('top_pick_rate','log_loss','brier')}
        metrics[name]['winner_credit'] = round(score['top_pick_rate']*len(rows),4)
    return {'races': len(rows), 'scores': metrics}


def evaluate(db, models, first, last):
    db.row_factory = sqlite3.Row
    now = time.time()
    coverage = Counter(targeted=0,snapshots=0,with_complete_book=0,all_four=0)
    complete = Counter()
    missing = defaultdict(Counter)
    all_four = []
    exclusions = Counter()
    outcomes = defaultdict(lambda: defaultdict(list))
    changes = defaultdict(Counter)
    targets = db.execute("""
        SELECT t.date,t.track,t.number,t.race_id,t.pool_id,t.match_status,t.note,t.scheduled_start,
               r.data AS race FROM toto_targets t
        JOIN jobs j ON j.path='toto:/cards/date/'||t.date||'@'||t.track
        JOIN races r USING(date,track,number)
        WHERE t.date BETWEEN ? AND ? AND json_extract(j.context,'$.automatic')=1
        ORDER BY t.date,t.track,t.number""",(first,last))
    for target in targets:
        key = (target['date'],target['track'],target['number'])
        coverage['targeted'] += 1
        if target['match_status'] != 'matched':
            exclusions[target['note'] or target['match_status']] += 1
        # Older manual-only archives predate report_fields and have no automatic targets.
        if not db.execute("""SELECT 1 FROM report_fields WHERE date=? AND track=? AND number=?
                AND exclusion IS NOT 'canceled_meeting'""", key).fetchone():
            exclusions['canceled_or_unlisted'] += 1
            continue
        race = json.loads(target['race'])
        starts = [s for s in (features.scheduled_at(race),target['scheduled_start']) if s]
        entries = packing.current_field(db,key) if packing.enabled(db) else [
            json.loads(r[0]) for r in db.execute(
                'SELECT data FROM entries WHERE date=? AND track=? AND race_number=?',key)]
        starters = [e for e in entries if not e.get('absent')]
        observations = defaultdict(list)
        for row in db.execute("""SELECT *,json_extract(body,'$.window') AS window
                FROM toto_observations WHERE race_id=? AND pool_id=?""",(target['race_id'],target['pool_id'])):
            observations[row['window']].append(row)
        books = {}
        for minutes in toto.CHECKPOINTS:
            rows = observations[f'm{minutes}']
            if not rows:
                status = 'upcoming' if starts and now < min(starts)-60*minutes else 'missed'
                missing[minutes][status] += 1
                continue
            coverage['snapshots'] += len(rows)
            if len(rows) != 1:
                exclusions['duplicate_window'] += 1
                continue
            data, reason = book(rows[0],minutes,race,entries)
            if reason:
                exclusions[reason] += 1
                continue
            books[minutes] = data
            complete[minutes] += 1
        if not books:
            continue
        coverage['with_complete_book'] += 1
        coverage['all_four'] += int(len(books)==len(toto.CHECKPOINTS))
        reason = features.result_reason(race,entries,check_type=False)
        if reason:
            exclusions[reason] += 1
        else:
            y = [int(race_results.winner(e)) for e in starters]
            live = forecasts(models,key,race,entries,starters,{m:v[1] for m,v in books.items()})
            final = predictions.market_probs({'starters':starters})
            if len(books)==len(toto.CHECKPOINTS):
                all_four.append((y,{f'm{m}':v[0] for m,v in books.items()}))
        for minutes,(market,_,at,updated) in books.items():
            first_book = books.get(60)
            movement = (minutes != 60 and first_book and first_book[2] < at and first_book[3] <= updated)
            if movement:
                early = first_book[0]
                changes[minutes]['paired'] += 1
                changes[minutes]['favourite_changed'] += int(leaders(early) != leaders(market))
                changes[minutes]['unchanged_source_time'] += int(updated == first_book[3])
            if reason:
                continue
            groups = outcomes[minutes]
            groups['market'].append((y,dict(toto=market)))
            if final:
                groups['closing_benchmark'].append((y,dict(toto=market,hippos_final=final)))
            if movement:
                # A fixed baseline extrapolating half the observed change in log market shares.
                trend = predictions.softmax([1.5*math.log(v)-0.5*math.log(u) for u,v in zip(early,market)])
                groups['movement'].append((y,dict(m60=early,toto=market,trend=trend)))
            for name,ps in live[minutes].items():
                pair = dict(toto=market,model=ps,blend=average(market,ps))
                groups[name].append((y,pair))
                if leaders(market).isdisjoint(leaders(ps)):
                    groups[name+'_disagreements'].append((y,pair))
            if {'neural','cat5'} <= live[minutes].keys():
                net,tree = live[minutes]['neural'],live[minutes]['cat5']
                groups['combined'].append((y,dict(toto=market,neural=net,cat5=tree,
                    models=average(net,tree),blend=average(market,net,tree))))
    windows = {}
    for m in toto.CHECKPOINTS:
        groups = outcomes[m]
        for name in ('market','forecast','neural','cat5','combined'):
            groups.setdefault(name,[])
        windows[f'm{m}'] = dict(complete=complete[m],missing=dict(missing[m]),changes_from_m60=dict(changes[m]),
                                comparisons={name:compare(rows) for name,rows in groups.items()})
    return dict(start=first,end=last,coverage=dict(coverage),diagnostics=dict(exclusions),
                same_races_all_four=compare(all_four),windows=windows)


def report(path, first, last):
    prediction_store.check_pair(path)
    with closing(packing.readonly(path)) as db, closing(packing.readonly(prediction_store.path_for(path))) as models:
        db.execute('BEGIN')
        models.execute('BEGIN')
        return evaluate(db,models,first,last)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db',type=Path,required=True)
    parser.add_argument('--from',dest='first',type=api.iso_date,default='2026-12-20')
    parser.add_argument('--to',dest='last',type=api.iso_date,default='9999-12-31')
    args = parser.parse_args()
    if args.first > args.last:
        parser.error('Invalid date range')
    print(json.dumps(report(args.db,args.first,args.last),indent=2,allow_nan=False))


if __name__ == '__main__':
    main()
