"""Private, offline model comparisons. No write path to the live predictor."""

import gzip
import json
from collections import defaultdict
from datetime import datetime, timezone
from itertools import groupby
from pathlib import Path

from . import learning, prediction_features as f, race_results, rolling


def forecasts(directory):
    """Fixed 24-hour lead, UTC. No observed race-time weather or reanalysis."""
    result = {}
    if directory:
        for path in Path(directory).glob('rolling-weather-*.json.gz'):
            code = path.name.split('-')[2]
            with gzip.open(path) as source:
                hourly = json.load(source)
            keys = ['temperature_2m','precipitation','wind_speed_10m']
            for stamp,*values in zip(hourly['time'],*(hourly[k+'_previous_day1'] for k in keys),strict=True):
                if None not in values:
                    result[code,stamp] = values
    return result


def context_rows(source, fields, weather):
    """Pairing, calendar and venue effects, using only previous days' results."""
    counters = defaultdict(lambda: [0,0])
    fields = iter(fields)
    target = next(fields)
    for day,batch in groupby(learning.read_private(source),lambda g:g['key'][0]):
        seen = []
        for g in batch:
            if g['key'] != target.key:
                continue
            race = g['race']
            stamp = f.scheduled_at(race)
            hour = datetime.fromtimestamp(stamp,timezone.utc).strftime('%Y-%m-%dT%H:00') if stamp else ''
            conditions = weather.get((g['key'][1],hour))
            month = int(day[5:7])
            season = (month%12)//3
            clock = int(race['plannedTime'][:2]) if stamp else -1
            runners = [e for e in g['entries'] if not e.get('absent')]
            if tuple(str(e['programNumber']) for e in runners) != target.numbers:
                raise ValueError('Runner order changed')
            for e in runners:
                div = rolling.division(race)
                horse,driver,trainer = (e.get(k) for k in ('horseId','driverId','trainerId'))
                keys = [('hd',horse,driver),('dt',driver,trainer),('ht',horse,trainer),
                        ('venue',horse,g['key'][1]),('season',horse,season),('hour',horse,clock//4)]
                row = []
                for key in keys:
                    if rolling.valid_identity(key[1]) and (key[0] not in ('hd','dt','ht') or rolling.valid_identity(key[2])):
                        n,wins = counters[div,key]
                        seen.append(((div,key),int(race_results.winner(e))))
                    else:
                        n = wins = 0
                    row.extend([n,(wins+1)/(n+10)])
                yield row+[month,clock,datetime.fromisoformat(day).weekday(),*(conditions or [float('nan')]*3)]
            target = next(fields,None)
            if not target:
                return
        for key,win in seen:
            counters[key][0] += 1
            counters[key][1] += win
    raise ValueError('Dataset and source disagree')


def conditional(data, x, end):
    """Regularized conditional logit, one softmax per race."""
    import numpy as np
    from scipy.optimize import minimize
    # Field constants cancel in conditional logit. Transform skewed features, mark missing.
    a = x[:,[0,2,7,8,9,10,11,12,13,14,17,18,19,20,21,22,23,24,25,26,31,32]].astype(float)
    a[:,3:6] = np.log1p(np.maximum(a[:,3:6],0))
    a[:,11:18] = np.log1p(np.maximum(a[:,11:18],0))
    a[:,20:] = np.where(a[:,20:]==-999,0,a[:,20:])
    stop = data.cut(end)
    mean, std = a[:stop].mean(0),a[:stop].std(0)
    a = np.clip((a-mean)/np.maximum(std,.00001),-5,5)
    y, ids, train = data.y[:stop],data.ids[:stop],a[:stop]
    def objective(w):
        scores = train @ w
        weights = np.exp(scores)
        sums = np.bincount(ids,weights)
        loss = np.log(sums).sum()-scores@y+5*(w@w)
        return loss, train.T@(weights/sums[ids]-y)+10*w
    fit = minimize(objective,np.zeros(a.shape[1]),method='L-BFGS-B',jac=True)
    if not fit.success:
        raise RuntimeError(fit.message)
    return a[stop:] @ fit.x


def trees(data,x,end,kind,threads):
    import lightgbm as lgb
    import numpy as np
    stop = data.cut(end)
    params = dict(objective=kind,learning_rate=.075,num_leaves=23,min_data_in_leaf=150,
                  lambda_l2=5,verbosity=-1,num_threads=threads,seed=42)
    groups = np.bincount(data.ids[:stop]) if kind=='lambdarank' else None
    dataset = lgb.Dataset(x[:stop],label=data.y[:stop],group=groups)
    model = lgb.train(params,dataset,num_boost_round=160)
    return model.predict(x[stop:],raw_score=True,num_threads=threads)


def compare(data,context,threads=3):
    """2022–24 is development. Report 2025 weather separately on its matched subset."""
    import numpy as np
    start,stop = [next(i for i,g in enumerate(data.fields) if g.key[0] >= day)
                  for day in ('2022-01-01','2025-01-01')]
    def evaluate(scores,first,last,weather_only=False):
        items = []
        for field in data.fields[first:last]:
            if weather_only and (field.key[0][:4]!='2025' or not np.isfinite(context[field.start,-1])):
                continue
            pos = field.start-data.cut(first)
            items.append((field,learning.p.softmax(scores[pos:pos+len(field.numbers)])))
        return learning.stats(items)
    def test(name,x,kind='binary'):
        scores = trees(data,x,start,kind,threads)
        print(name,json.dumps(evaluate(scores,start,stop)),flush=True)
    x = data.x
    print('conditional',json.dumps(evaluate(conditional(data,x,start),start,stop)),flush=True)
    test('lambda',x,'lambdarank')
    test('binary',x)
    for name,drop in [('no_driver',[23,24,36]),('no_trainer',[25,26,37]),
                      ('no_past_odds',[18,19,33,34]),('no_times',[15,16,17,31,32]),
                      ('no_earnings',[20,21,22,35]),('no_rating',[7,28])]:
        test(name,np.delete(x,drop,axis=1))
    for label,cols in [('pairs',slice(0,6)),('venue',slice(6,8)),('season', [8,9,12]),
                       ('hour',[10,11,13,14]),('all_context',slice(0,15))]:
        test(label,np.column_stack([x,context[:,cols]]))
    if np.isfinite(context[:,-1]).any():
        for label,cols in [('weather_control',15),('weather',18)]:
            scores = trees(data,np.column_stack([x,context[:,:cols]]),stop,'binary',threads)
            print(label,json.dumps(evaluate(scores,stop,len(data.fields),True)),flush=True)


def ranker_tests(data,context,threads=3):
    """Check selected changes with the production ranker on the development period."""
    import numpy as np
    from copy import copy
    start,stop = [next(i for i,g in enumerate(data.fields) if g.key[0] >= day)
                  for day in ('2022-01-01','2025-01-01')]
    for label,cols in [('base',0),('pairs',6),('context',15)]:
        trial = copy(data)
        trial.x = np.column_stack([data.x,context[:,:cols]])
        model = trial.fit(start,threads)
        print(label,json.dumps(learning.stats(trial.score(model,start,stop,threads))),flush=True)
    if np.isfinite(context[:,-1]).any():
        for label,cols in [('weather_control',15),('weather',18)]:
            trial = copy(data)
            trial.x = np.column_stack([data.x,context[:,:cols]])
            model = trial.fit(stop,threads)
            items = ((g,ps) for g,ps in trial.score(model,stop,len(data.fields),threads)
                     if g.key[0][:4]=='2025' and np.isfinite(context[g.start,-1]))
            print(label,json.dumps(learning.stats(items)),flush=True)


if __name__ == '__main__':
    import argparse
    import numpy as np
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source',type=Path)
    parser.add_argument('--before',required=True)
    parser.add_argument('--weather',type=Path)
    args = parser.parse_args()
    data = learning.Dataset(learning.read_private(args.source),args.before)
    context = np.asarray(list(context_rows(args.source,data.fields,forecasts(args.weather))),dtype=np.float32)
    if not np.array_equal(data.x[:,38:],context[:,:6]):
        raise ValueError('Production and experiment pairing features disagree')
    data.x = data.x[:,:38]
    compare(data,context)
    ranker_tests(data,context)
