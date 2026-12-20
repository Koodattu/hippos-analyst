"""Bounded numeric CatBoost training with forward-only race groups."""

import gzip
import json
from array import array
from collections import Counter
from dataclasses import dataclass

from . import predictions as p, race_results, rolling


@dataclass(slots=True)
class Field:
    key: tuple
    signature: str
    breed: str
    kind: str
    monte: bool
    distance: int
    start: int
    numbers: tuple
    winner: int
    market: list | None


def extract(database, destination):
    """Write a private, versioned training input without names or provider IDs."""
    import sqlite3
    from contextlib import closing
    from . import packing, prediction_features
    race_keys = 'date trackCode startNumber plannedTime startType eventType monte startForm baseDistance status'.split()
    runner_keys = ('programNumber horseId trainerId driverId lane distance absent placing '
                   'disqualifiedCode kilometerTime price gallop winOdds').split()
    ids = {}
    with closing(packing.readonly(database)) as db, gzip.open(destination,'xt',encoding='utf-8',compresslevel=2) as out:
        db.row_factory = sqlite3.Row
        db.execute('BEGIN')
        print(db.execute("SELECT max(id) FROM requests WHERE outcome='ok'").fetchone()[0],file=out)
        for g in prediction_features.iter_groups(db):
            race = {k:g['race'].get(k) for k in race_keys}
            entries = []
            for entry in g['entries']:
                row = {k:entry.get(k) for k in runner_keys}
                for k in ('horseId','trainerId','driverId'):
                    if rolling.valid_identity(row[k]):
                        row[k] = ids.setdefault((k,str(row[k])),len(ids)+1)
                entries.append(row)
            print(json.dumps([race,entries,g['signature']],separators=(',',':')),file=out)


def read_private(source):
    """Read the minimal pseudonymized extract in event order."""
    with gzip.open(source) as stream:
        int(next(stream))
        for line in stream:
            race, entries, signature = json.loads(line)
            yield dict(key=(race['date'],str(race['trackCode']),str(race['startNumber'])),
                       race=race,entries=entries,signature=signature)


class Dataset:
    def __init__(self, groups, today):
        import numpy as np
        rows, labels, indices = array('f'), array('f'), array('i')
        self.fields, self.excluded = [], Counter()
        for g in rolling.stream(groups, lambda g:not g['reason'] and g['key'][0] < today, self.excluded):
            r, entries = g['race'], g['starters']
            winner = next(i for i,e in enumerate(entries) if race_results.winner(e))
            self.fields.append(Field(g['key'],g['signature'],r['eventType'],r['startType'],r['monte'],
                                     int(g['x'][0][1]-g['x'][0][2]),len(labels),
                                     tuple(str(e['programNumber']) for e in entries),winner,p.market_probs(g)))
            for i,row in enumerate(g['x']):
                rows.extend(row)
                labels.append(int(i==winner))
                indices.append(len(self.fields)-1)
        if not self.fields:
            raise ValueError('No eligible races')
        self.x = np.frombuffer(rows,dtype=np.float32).reshape(len(labels),-1)
        self.y = np.frombuffer(labels,dtype=np.float32)
        self.ids = np.frombuffer(indices,dtype=np.int32)

    def cut(self, offset):
        return self.fields[offset].start if offset < len(self.fields) else len(self.y)

    def fit(self, end, threads=1, iterations=300, depth=5):
        from catboost import CatBoostRanker, Pool
        stop = self.cut(end)
        pool = Pool(self.x[:stop], label=self.y[:stop], group_id=self.ids[:stop], thread_count=threads)
        model = CatBoostRanker(loss_function='QuerySoftMax', iterations=iterations, depth=depth,
                               learning_rate=.09, l2_leaf_reg=4, random_seed=42, border_count=64,
                               thread_count=threads, allow_writing_files=False)
        model.fit(pool, verbose=False)
        return model

    def score(self, model, start, end, threads=1):
        first = self.cut(start)
        scores = model.predict(self.x[first:self.cut(end)],thread_count=threads)
        for field in self.fields[start:end]:
            pos = field.start-first
            yield field, p.softmax(scores[pos:pos+len(field.numbers)])


def credit(ps, winner):
    best = max(ps)
    return 1/sum(abs(v-best)<1e-12 for v in ps) if abs(ps[winner]-best)<1e-12 else 0.


def stats(scored):
    import math
    n = hits = loss = matched = model_hits = market_hits = model_loss = market_loss = 0
    for field, ps in scored:
        w = field.winner
        hit = credit(ps,w)
        cost = -math.log(max(ps[w],1e-15))
        hits += hit
        loss += cost
        n += 1
        if field.market:
            matched += 1
            model_hits += hit
            market_hits += credit(field.market,w)
            model_loss += cost
            market_loss -= math.log(max(field.market[w],1e-15))
    return dict(n=n,hits=hits,loss=loss,matched=matched,model_hits=model_hits,
                market_hits=market_hits,model_loss=model_loss,market_loss=market_loss)

def breakdown(scored):
    """Sizes, absolute hit credits and losses are additive across time and groups."""
    from collections import defaultdict
    from random import Random
    by = defaultdict(lambda: defaultdict(list))
    meetings = defaultdict(list)
    for field, ps in scored:
        day, track, _ = field.key
        for key,value in (('year',day[:4]), ('track',track), ('breed',field.breed),
                          ('type',field.kind), ('discipline','monte' if field.monte else 'sulky'),
                          ('distance',str(field.distance))):
            by[key][value].append((field,ps))
        if field.market:
            w = field.winner
            meetings[day,track].append(credit(ps,w)-credit(field.market,w))
    result = {k:{label:stats(items) for label,items in groups.items()} for k,groups in by.items()}
    blocks = [(sum(values),len(values)) for values in meetings.values()]
    if blocks:
        rng = Random(42)
        deltas = []
        for _ in range(500):
            sample = rng.choices(blocks,k=len(blocks))
            deltas.append(sum(v for v,n in sample)/sum(n for v,n in sample))
        result['interval'] = [sorted(deltas)[i] for i in (12,487)]
    return result


def windows(fields):
    """One initial learning period, then freeze each fit until the next two-year block."""
    if len(fields) <= 500 or fields[499].key[0] == fields[-1].key[0]:
        raise ValueError('Need a later evaluation day after the initial 500 races')
    warmup = fields[499].key[0]
    start = next(i for i,g in enumerate(fields) if g.key[0] > warmup)
    year = int(fields[start].key[0][:4])
    next_year = year+1 if year%2==0 else year+2
    for i in range(start,len(fields)):
        if int(fields[i].key[0][:4]) >= next_year:
            yield start,i
            start = i
            next_year = int(fields[i].key[0][:4])+2
    yield start,len(fields)


def report_for(dataset, token, identity, now):
    first, last = dataset.fields[0].key[0], dataset.fields[-1].key[0]
    return dict(id=identity, created_at=now, source_request=token, feature_version=4,
                features=dataset.x.shape[1], experimental=True, temperature=1, test={},
                splits={'train':dict(start=first,end=last,races=len(dataset.fields),runners=len(dataset.y))},
                excluded=dict(dataset.excluded))


def release(dataset, token, folds, model_file, destination):
    """Package the final weights separately from the forward-only simulation outputs."""
    import base64
    import time
    from uuid import uuid4
    scored, blocks = [], []
    for (first,end), (a,b,ps) in zip(windows(dataset.fields),folds,strict=True):
        if (a,b) != (first,end):
            raise ValueError('Fold boundaries do not match')
        cutoff = dataset.fields[first-1].key[0]
        if cutoff >= dataset.fields[first].key[0]:
            raise ValueError('Training and replay overlap')
        scored.extend(zip(dataset.fields[first:end],ps,strict=True))
        blocks.append(dict(cutoff=cutoff,first=dataset.fields[first].key[0],last=dataset.fields[end-1].key[0],
                           trained=first,scored=end-first))
    now = time.time()
    report = report_for(dataset,token,'rank4-'+uuid4().hex[:12],now)
    report['simulation'] = dict(stats(scored),groups=breakdown(scored),blocks=blocks,
                                warmup=blocks[0]['trained'], last_block=stats(scored[-blocks[-1]['scored']:]))
    model = base64.b64encode(model_file.read_bytes()).decode('ascii')
    with gzip.open(destination,'xt',encoding='utf-8',compresslevel=3) as out:
        print(json.dumps([report,model],allow_nan=False),file=out)
        for field,ps in scored:
            counts = [int(x[8]) for x in dataset.x[field.start:field.start+len(ps)]]
            print(json.dumps([field.key,field.signature,field.numbers,counts,ps],
                             separators=(',',':'),allow_nan=False),file=out)
    return report


def build(source, destination, today, threads):
    from pathlib import Path
    from tempfile import TemporaryDirectory
    with gzip.open(source) as stream:
        token = int(next(stream))
    data = Dataset(read_private(source),today)
    def folds():
        for start,end in windows(data.fields):
            # Lock the original recipe during model selection. Use the selected
            # parameters only on folds beginning after the validation period.
            from copy import copy
            trial = copy(data)
            if data.fields[start].key[0]<'2025-01-01':
                trial.x = data.x[:,:38]
                model = trial.fit(start,threads,160,6)
            else:
                model = trial.fit(start,threads)
            yield start,end,[ps for _,ps in trial.score(model,start,end,threads)]
    with TemporaryDirectory() as tmp:
        path = Path(tmp)/'model.cbm'
        data.fit(len(data.fields),threads).save_model(str(path))
        return release(data,token,folds(),path,destination)
