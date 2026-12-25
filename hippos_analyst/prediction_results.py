"""Score immutable predictions against current verified results, without refitting."""

import json
import math
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path

from . import packing, prediction_features as features, prediction_store, predictions, race_results, rolling


def fitting_cutoff(report):
    # Tree fitting, early stopping and calibration all learn from labels.
    if report.get('feature_version') == 4:
        return report['splits']['train']['end']
    return max(report['splits'][part]['end'] for part in ('train', 'tune', 'calibration'))


def score_field(group, prediction, report):
    if group['key'][0] <= fitting_cutoff(report):
        return None, 'fitting_overlap'
    if group['signature'] != prediction['signature']:
        return None, 'changed_field'
    body = json.loads(prediction['body'])
    if body['mode'] in prediction_store.LIVE:
        start = body.get('scheduled_at')
        race = group['race']
        actual = features.scheduled_at(dict(race,plannedTime=race.get('actualTime')))
        if (start is None or body['created_at'] >= min(start,actual or start)-300
                or body['field_observed_at'] > body['created_at']):
            return None, 'invalid_forecast_time'
    entries = [e for e in group['entries'] if not e.get('absent')]
    quotes = {(str(r['horse_id']),str(r['number'])):r['probability'] for r in body['runners']}
    identities = [(str(e['horseId']),str(e['programNumber'])) for e in entries]
    if len(quotes) != len(body['runners']) or set(quotes) != set(identities):
        return None, 'identity_mismatch'
    ps = [quotes[key] for key in identities]
    if any(not isinstance(p,(int,float)) or not math.isfinite(p) or not 0 <= p <= 1 for p in ps) or abs(sum(ps)-1)>1e-6:
        return None, 'invalid_probabilities'
    winner = next(i for i,e in enumerate(entries) if race_results.winner(e))
    top = [i for i,p in enumerate(ps) if abs(p-max(ps))<1e-12]
    def runner(i):
        e=entries[i]
        return {'id':str(e['horseId']), 'number':str(e['programNumber']), 'name':e.get('horseName',''),
                'probability':ps[i], 'model_odds':1/ps[i] if ps[i]>0 else None}
    g = {**group, 'starters':entries, 'y':[int(i==winner) for i in range(len(entries))]}
    market = predictions.market_probs(g)
    market_top = [i for i,p in enumerate(market) if abs(p-max(market))<1e-12] if market else []
    return {'date':group['key'][0], 'track':group['key'][1], 'number':group['key'][2],
            'favorites':[runner(i) for i in market_top],
            'picks':[runner(i) for i in top], 'winner':runner(winner),
            'winner_rank':1+sum(p>ps[winner]+1e-12 for p in ps),
            'hit_credit':1/len(top) if winner in top else 0,
            'market_credit':(1/len(market_top) if winner in market_top else 0) if market else None,
            'log_loss':-math.log(max(ps[winner],1e-15)),
            'brier':sum((p-y)**2 for p,y in zip(ps,g['y'])),
            'market_log_loss':-math.log(max(market[winner],1e-15)) if market else None,
            'mode':body['mode'], 'created_at':body['created_at'], 'fit_cutoff':fitting_cutoff(report)}, None


def matched_fields(db, saved, start, end, excluded, expanded=False):
    # Older read-only archives may not yet have run the report backfill.
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='report_fields'").fetchone():
        for group in features.iter_groups(db, start, end):
            reason = rolling.reason(group) if expanded else features.result_reason(group['race'],group['entries'])
            if reason or group['key'] not in saved:
                excluded[reason or 'no_prediction'] += 1
            else:
                yield group
        return
    for reason, count in db.execute("""SELECT exclusion,count(*) FROM report_fields
            WHERE date BETWEEN ? AND ? GROUP BY exclusion""", (start,end)):
        if reason != 'canceled_meeting':
            excluded[reason or 'no_prediction'] = count
    matches = db.execute("""SELECT r.date,r.track,r.number,r.data FROM json_each(?) k
        JOIN report_fields f ON f.date=json_extract(k.value,'$[0]') AND f.track=json_extract(k.value,'$[1]')
            AND f.number=json_extract(k.value,'$[2]')
        JOIN races r USING(date,track,number) WHERE f.exclusion IS NULL""", (json.dumps(list(saved)),))
    compact = packing.enabled(db)
    if expanded:
        # The original report index encodes the narrower v3 eligibility rules.
        # Recheck only previously unsupported fields within this model's lifetime.
        for day,track,number,data in db.execute("""SELECT f.date,f.track,f.number,r.data FROM report_fields f
                JOIN races r USING(date,track,number) WHERE f.date BETWEEN ? AND ? AND f.exclusion='unsupported_type'""",
                (start,end)):
            race = json.loads(data)
            if not rolling.supported(race):
                continue
            key = (day,track,number)
            entries = packing.current_field(db,key) if compact else [json.loads(row[0]) for row in db.execute(
                'SELECT data FROM entries WHERE date=? AND track=? AND race_number=?',key)]
            why = features.result_reason(race,entries,check_type=False)
            excluded['unsupported_type'] -= 1
            if why or key not in saved:
                excluded[why or 'no_prediction'] += 1
            else:
                yield dict(key=key,race=race,entries=entries,signature=features.signature(race,entries))
        if not excluded['unsupported_type']:
            excluded.pop('unsupported_type',None)
    for day,track,number,data in matches:
        key = (day,track,number)
        race = json.loads(data)
        if compact:
            # One field decode avoids a view lookup and serialization per runner.
            entries = sorted(packing.current_field(db, key), key=lambda e: int(e['programNumber']))
        else:
            entries = [json.loads(row[0]) for row in db.execute("""SELECT data FROM entries
                WHERE date=? AND track=? AND race_number=? ORDER BY CAST(program_number AS INTEGER)""", key)]
        excluded['no_prediction'] -= 1
        yield {'key':key,'race':race,'entries':entries,'signature':features.signature(race,entries)}
    if not excluded['no_prediction']:
        excluded.pop('no_prediction',None)


def comparison(rows):
    """Always compare first picks over exactly the same fields."""
    return {'races':len(rows), 'model':sum(r['hit_credit'] for r in rows),
            'market':sum(r['market_credit'] for r in rows)}


def timeline(rows):
    if not rows:
        return []
    weekly = (date.fromisoformat(rows[0]['date']) - date.fromisoformat(rows[-1]['date'])).days <= 120
    periods = defaultdict(list)
    for row in rows:
        day = date.fromisoformat(row['date'])
        first = day - timedelta(days=day.weekday()) if weekly else day.replace(day=1)
        periods[first].append(row)
    return [dict(comparison([r for r in group if r['market_credit'] is not None]),
                 first=first.isoformat(), weekly=weekly, evaluated=len(group))
            for first,group in sorted(periods.items())]


def paired_forecasts(archive, db, models, start, end, version):
    """Use one latest pre-race pick per family, across automatic replacements."""
    summary = dict(races=0, neural=0, cat=0, market=0, saved=0)
    source = 'prediction_keys' if packing.enabled(db) else 'predictions'
    first,last = db.execute(f"""SELECT min(date),max(date) FROM {source}
        WHERE mode IN ('neural','cat5') AND date BETWEEN ? AND ?""", (start,end)).fetchone()
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='cat5'").fetchone():
        summary['expanded'] = dict(races=0, neural=0, cat5=0, cat=0, market=0, saved=0)
    if not first:
        return summary
    saved = defaultdict(dict)
    for row in db.execute("""SELECT * FROM predictions WHERE id IN (
            SELECT max(id) FROM predictions WHERE date BETWEEN ? AND ?
            AND (mode IN ('neural','cat5') OR (mode='forecast' AND (? IS NULL OR model_id=?)))
            GROUP BY date,track,number,mode)""", (first,last,version,version)):
        saved[row['date'],row['track'],row['number']][row['mode']] = row
    pairs = {key:pair for key,pair in saved.items() if 'forecast' in pair and 'neural' in pair}
    if 'expanded' in summary:
        summary['expanded']['saved'] = sum('cat5' in pair for pair in saved.values())
    summary['saved'] = sum('neural' in pair for pair in saved.values())
    if not pairs:
        return summary
    reports = {m['id']:m for m in models}
    days = [key[0] for key in pairs]
    for group in matched_fields(archive,pairs,min(days),max(days),Counter(),expanded=True):
        pair = pairs[group['key']]
        forecast, net = pair['forecast'], pair['neural']
        cat_report = reports.get(forecast['model_id'])
        if not cat_report:
            continue
        cat, _ = score_field(group,forecast,cat_report)
        if not cat or cat['market_credit'] is None:
            continue
        cutoff = json.loads(net['body'])['training_end']
        neural, _ = score_field(group,net,dict(feature_version=4,splits=dict(train=dict(end=cutoff))))
        if neural:
            summary['races'] += 1
            summary['neural'] += neural['hit_credit']
            summary['cat'] += cat['hit_credit']
            summary['market'] += cat['market_credit']
            if 'cat5' in pair and 'expanded' in summary:
                row = pair['cat5']
                cutoff = json.loads(row['body'])['training_end']
                tree, _ = score_field(group, row, dict(feature_version=4, splits=dict(train=dict(end=cutoff))))
                if tree:
                    common = summary['expanded']
                    common['races'] += 1
                    common['neural'] += neural['hit_credit']
                    common['cat5'] += tree['hit_credit']
                    common['cat'] += cat['hit_credit']
                    common['market'] += cat['market_credit']
    return summary


def evaluate(archive_db, start, end, mode='backtest', offset=0, *, cache=None, recorded=False, version=None,
             pinned=None):
    if mode not in ('backtest','forecast') or not 0 <= offset <= 10_000_000 or start>end:
        raise ValueError('Invalid prediction evaluation filter')
    filename = archive_db.execute('PRAGMA database_list').fetchone()[2]
    path = prediction_store.path_for(filename) if filename else None
    result={'rows':[], 'total':0, 'offset':0, 'limit':30, 'mode':mode, 'from':start, 'to':end,
            'model_id':None, 'fit_cutoff':None, 'summary':{}, 'excluded':{}}
    if path is None or not path.exists():
        return result
    with closing(packing.readonly(path)) as db:
        db.row_factory=sqlite3.Row
        db.execute('BEGIN')
        models = [json.loads(r[0]) for r in db.execute('SELECT report FROM models ORDER BY created_at DESC')]
        if not models:
            return result
        if version:
            report = next((r for r in models if r['id']==version),None)
            if not report:
                raise ValueError('Unknown model')
        elif mode=='backtest':
            report = next((r for r in models if r.get('feature_version')!=4),models[0])
        else:
            report = models[0]
        result['versions'] = [dict(id=r['id'],train=r['splits']['train'],version=r.get('feature_version',1))
                              for r in models]
        result['simulation'] = next((r['simulation'] for r in models if 'simulation' in r),None)
        from . import adaptive
        training = models[0].get('feature_version') == 4
        validation = (adaptive.today(),adaptive.last_validation(Path(filename),models[0])) if training else None
        expanded = report.get('feature_version') == 4
        if cache is not None and packing.enabled(db):
            # Both watermarks are read in the transactions that supply the rows.
            # Forecast freshness checks do not change historical scoring.
            token = (start, end, recorded, version, validation, report['id'],tuple(r['id'] for r in models),
                     (db.execute('SELECT max(id) FROM prediction_rows').fetchone()[0],
                      packing.version(archive_db)) if pinned is None else pinned)
            cached = cache.get(('results', mode))
            if cached and cached[0] == token:
                return result_page(cached[1], cached[2], offset)
        else:
            cache = None
        result.update(model_id=report['id'],fit_cutoff=fitting_cutoff(report))
        if training:
            result['training'] = adaptive.progress(archive_db,Path(filename),models[0])
        # Multiple revisions of a prediction count as one race in each mode.
        source = 'prediction_keys' if packing.enabled(db) else 'predictions'
        result['inventory'] = {kind:dict(first=first,last=last,races=count)
            for kind,first,last,count in db.execute(f"""SELECT mode,min(date),max(date),count(*) FROM (
                SELECT mode,date,track,number FROM {source} WHERE date>? AND model_id=? AND mode IN ('forecast','backtest')
                GROUP BY date,track,number,mode
            ) GROUP BY mode""", (result['fit_cutoff'] if expanded else '',report['id']))}
        if mode == 'forecast':
            left,right = ('0001','9999') if recorded else (start,end)
            result['paired'] = paired_forecasts(archive_db, db, models, left, right, version)
        if recorded and mode in result['inventory']:
            span = result['inventory'][mode]
            start, end = span['first'], span['last']
            result.update({'from':start, 'to':end})
        saved={}
        for row in db.execute('''SELECT * FROM predictions WHERE id IN (
            SELECT max(id) FROM predictions WHERE model_id=? AND mode=? AND date BETWEEN ? AND ?
            GROUP BY date,track,number)''',(report['id'],mode,start,end)):
            saved[(row['date'],row['track'],row['number'])] = row
    rows,excluded=[],Counter()
    matched=0
    if expanded:
        start = max(start,(date.fromisoformat(result['fit_cutoff'])+timedelta(days=1)).isoformat())
    for group in matched_fields(archive_db,saved,start,end,excluded,expanded):
        matched+=1
        row,reason=score_field(group,saved[group['key']],report)
        if reason:
            excluded[reason]+=1
        else:
            rows.append(row)
    eligible=matched+excluded['no_prediction']
    rows.sort(key=lambda r:(r['date'],r['track'],int(r['number'])),reverse=True)
    market_rows=[r for r in rows if r['market_credit'] is not None]
    summary={'eligible':eligible, 'evaluated':len(rows), 'unscored':eligible-len(rows),
             'saved':len(saved), 'comparison':comparison(market_rows), 'timeline':timeline(rows),
             'ranks':[sum(r['winner_rank']==rank for r in rows) for rank in (1,2,3)]
                     + [sum(r['winner_rank']>3 for r in rows)],
             'hits':sum(r['hit_credit'] for r in rows),
             'hit_rate':sum(r['hit_credit'] for r in rows)/len(rows) if rows else None,
             'log_loss':sum(r['log_loss'] for r in rows)/len(rows) if rows else None,
             'brier':sum(r['brier'] for r in rows)/len(rows) if rows else None,
             'market_races':len(market_rows),
             'market_hit_rate':sum(r['market_credit'] for r in market_rows)/len(market_rows) if market_rows else None,
             'market_log_loss':sum(r['market_log_loss'] for r in market_rows)/len(market_rows) if market_rows else None,
             'model_market_log_loss':sum(r['log_loss'] for r in market_rows)/len(market_rows) if market_rows else None}
    if not expanded and archive_db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='report_fields'").fetchone():
        summary['after_fit'] = archive_db.execute("""SELECT count(*) FROM report_fields
            WHERE date>? AND exclusion IS NULL""", (result['fit_cutoff'],)).fetchone()[0]
    result.update(total=len(rows), summary=summary, excluded=dict(excluded))
    if cache is not None and len(rows) <= 1500:
        cache['results', mode] = token, result, rows
    return result_page(result, rows, offset)


def result_page(result, rows, offset):
    offset=min(offset,max(0,(len(rows)-1)//30*30))
    return {**result,'rows':rows[offset:offset+30], 'offset':offset}
