"""Automatic promotion and inference for the numeric ranker in the predictor service."""

import base64
import gzip
import json
import os
import sqlite3
import subprocess
import sys
import time
from contextlib import closing
from copy import deepcopy
from datetime import date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from . import learning, packing, prediction_features as f, prediction_store as store, predictions, rolling


def load_model(encoded):
    from catboost import CatBoostRanker
    model = CatBoostRanker()
    with TemporaryDirectory() as tmp:
        path = Path(tmp)/'model.cbm'
        path.write_bytes(base64.b64decode(encoded, validate=True))
        model.load_model(str(path))
    return model


def current(path):
    if not store.path_for(path).is_file():
        return None
    with closing(packing.readonly(store.path_for(path))) as db:
        row = db.execute("""SELECT artifact,report FROM models WHERE artifact LIKE 'cbm4:%'
                            ORDER BY created_at DESC LIMIT 1""").fetchone()
        if row:
            return row[0][5:],json.loads(row[1])


def install(path, stream):
    """Import a trusted offline release. Publish its model and replay in one transaction."""
    with gzip.open(stream,'rt',encoding='utf-8') as source, closing(store.connect(path)) as db:
        report, encoded = json.loads(next(source))
        model = load_model(encoded)
        if report['feature_version'] != 4 or len(model.feature_names_) != report['features'] or report['features'] != 44:
            raise ValueError('Incompatible model')
        trial = report['simulation']
        if not trial['last_block']['n']:
            raise ValueError('Empty evaluation')
        token = report['source_request']
        with closing(packing.readonly(path)) as archive:
            if token > archive.execute('SELECT max(id) FROM requests').fetchone()[0]:
                raise ValueError('Release requires a newer archive')
        with db:
            db.execute('BEGIN IMMEDIATE')
            if db.execute('SELECT 1 FROM models WHERE created_at>=?',(report['created_at'],)).fetchone():
                raise ValueError('A newer or identical model already exists')
            store.register_model(db,'cbm4:'+encoded,report)
            last = ''
            for block in trial['blocks']:
                if not block['cutoff'] < block['first'] <= block['last']:
                    raise ValueError('Invalid evaluation cutoff')
                for _ in range(block['scored']):
                    key, signature, numbers, counts, ps = json.loads(next(source))
                    day,track,number = key
                    if not (last <= day and block['first'] <= day <= block['last']):
                        raise ValueError('Unexpected replay date')
                    last = day
                    if (len(ps)<2 or len(ps)!=len(numbers) or len(ps)!=len(set(numbers))
                            or len(counts)!=len(ps) or any(not 0<=v<=1 for v in ps)
                            or abs(sum(ps)-1)>1e-6):
                        raise ValueError('Invalid replay probabilities')
                    body = json.dumps([block['cutoff'],numbers,counts,ps],separators=(',',':'))
                    row = (None, report['id'],day,track,number,'replay',signature,token,report['created_at'],body)
                    if packing.enabled(db):
                        packing.insert_prediction(db,row)
                        packing.compact_recent(db,predictions=True)
                    else:
                        db.execute('INSERT INTO predictions VALUES(?,?,?,?,?,?,?,?,?,?)',row)
            if source.read(1):
                raise ValueError('Extra replay records')
            count = db.execute("SELECT count(*) FROM predictions WHERE model_id=? AND mode='replay'",
                               (report['id'],)).fetchone()[0]
            if count != trial['n']:
                raise ValueError('Replay count mismatch')
        print(json.dumps(dict(model=report['id'],simulated=count)))


class ForecastHistory:
    """Keep the completed days in memory until a past request or midnight invalidates them."""

    def __init__(self):
        self.day = self.token = self.history = None

    def select(self, db, token, eligible):
        day = today()
        if self.day != day or not self.token or token < self.token or db.execute("""
                SELECT 1 FROM requests WHERE id>? AND outcome='ok' AND path GLOB '/race/*'
                AND CASE WHEN path GLOB '/race/search/*' THEN substr(path,14,10)
                         ELSE substr(path,7,10) END < ? LIMIT 1""",(self.token,day)).fetchone():
            self.history = rolling.History()
            end = (date.fromisoformat(day)-timedelta(days=1)).isoformat()
            for _ in rolling.stream(f.iter_groups(db,end=end),lambda g:False,history=self.history):
                pass
        self.day, self.token = day,token
        # Replay today's changing results anew. Only copy the histories touched by live fields.
        groups = list(f.iter_groups(db,start=day))
        local = rolling.History()
        for g in groups:
            if not rolling.supported(g['race']):
                continue
            div = rolling.division(g['race'])
            for entry in g['entries']:
                key = div,str(entry['horseId'])
                if key in self.history.horses:
                    local.horses[key] = deepcopy(self.history.horses[key])
                for pair in rolling.pair_keys(div,entry):
                    if pair in self.history.pairs:
                        local.pairs[pair] = self.history.pairs[pair]
                for role in ('driverId','trainerId'):
                    key = div,role,str(entry.get(role))
                    if key in self.history.people and key not in local.people:
                        local.people[key] = self.history.people[key].copy()
        return list(rolling.stream(groups,eligible,history=local))


def predict(path, encoded, report, history=None):
    now = time.time()
    cutoff = report['splits']['train']['end']
    with closing(packing.readonly(path)) as db:
        db.row_factory = sqlite3.Row
        db.execute('BEGIN')
        token = predictions.race_watermark(db)
        def eligible(g):
            return predictions.forecast_eligible(g,report,now) and g['key'][0] > cutoff
        selected = history.select(db,token,eligible) if history else list(rolling.stream(f.iter_groups(db),eligible))
    if not selected:
        return 0
    model = load_model(encoded)
    scores = model.predict([row for g in selected for row in g['x']],thread_count=1)
    pos = 0
    with closing(store.connect(path)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        if db.execute('SELECT id FROM models ORDER BY created_at DESC LIMIT 1').fetchone()[0] != report['id']:
            return 0
        for g in selected:
            n = len(g['x'])
            created = time.time()
            if predictions.forecast_eligible(g,report,created):
                store.save(db,report['id'],g,predictions.softmax(scores[pos:pos+n]),'forecast',token,created,report)
            pos += n
    return len(selected)


def today():
    return datetime.now(f.ZoneInfo('Europe/Helsinki')).date().isoformat()


def marker(path):
    return path.with_suffix('.challenger.json')


def last_validation(path, report):
    # Rejected candidates must wait for new days, too. Never repeatedly test on the same labels.
    since = report['splits']['train']['end']
    if marker(path).exists():
        since = max(since,json.loads(marker(path).read_text())['through'])
    return since


def progress(db, path, report):
    from collections import Counter
    from .prediction_results import matched_fields
    since = last_validation(path,report)
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='report_fields'").fetchone():
        return None
    # The v3 index excludes pony and lunch meetings. Recheck all recent fields instead.
    start = (date.fromisoformat(since)+timedelta(days=1)).isoformat()
    end = (date.fromisoformat(today())-timedelta(days=1)).isoformat()
    counts = Counter()
    list(matched_fields(db,{},start,end,counts,expanded=True))
    return dict(since=since, races=counts['no_prediction'], target=500)


def due(path, report):
    with closing(packing.readonly(path)) as db:
        db.row_factory = sqlite3.Row
        db.execute('BEGIN')
        info = progress(db,path,report)
        return info and info['races'] >= info['target']


def better(candidate, incumbent):
    return (candidate['n'] == incumbent['n'] and candidate['n'] >= 250
            and candidate['loss'] < incumbent['loss'] and candidate['hits'] >= incumbent['hits'])


def challenge(path):
    if hasattr(os,'nice'):
        os.nice(10)
    encoded, report = current(path)
    if not due(path,report):
        return
    with closing(packing.readonly(path)) as db:
        db.row_factory = sqlite3.Row
        db.execute('BEGIN')
        token = predictions.race_watermark(db)
        data = learning.Dataset(f.iter_groups(db),today())
    fields = data.fields
    first = len(fields)-250
    while first>0 and fields[first-1].key[0]==fields[first].key[0]:
        first -= 1
    if first < 500 or fields[first].key[0] <= last_validation(path,report):
        raise ValueError('Insufficient fresh validation races')
    def score(model):
        return learning.stats(data.score(model,first,len(fields)))
    incumbent = score(load_model(encoded))
    candidate = score(data.fit(first))
    decision = dict(through=fields[-1].key[0],start=fields[first].key[0],incumbent=incumbent,
                    candidate=candidate,promoted=better(candidate,incumbent))
    if decision['promoted']:
        final = data.fit(len(fields))
        with TemporaryDirectory() as tmp:
            file = Path(tmp)/'model.cbm'
            final.save_model(str(file))
            raw = base64.b64encode(file.read_bytes()).decode('ascii')
        replacement = learning.report_for(data,token,'rank4-'+uuid4().hex[:12],time.time())
        replacement['challenge'] = decision
        with closing(store.connect(path)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            if db.execute('SELECT id FROM models ORDER BY created_at DESC LIMIT 1').fetchone()[0] != report['id']:
                return
            store.register_model(db,'cbm4:'+raw,replacement)
    temporary = marker(path).with_suffix('.tmp')
    temporary.write_text(json.dumps(decision))
    temporary.replace(marker(path))
    print(json.dumps(decision),flush=True)


def watch(path, artifact):
    last, process, check_at = None, None, 0
    network = None
    retry = 0
    history = ForecastHistory()
    while True:
        active = current(path)
        with closing(packing.readonly(path)) as db:
            token = (predictions.race_watermark(db),active[1]['id'] if active else None)
        if token != last:
            count = predict(path,*active,history) if active else predictions.predict(path,artifact)
            print(json.dumps(dict(created_at=time.time(),eligible_forecasts=count,model=token[1])),flush=True)
            last = token
        if process and process.poll() is not None:
            print(json.dumps({'challenger_exit':process.returncode}),flush=True)
            process = None
            check_at = time.monotonic()+86400
        if network and network.poll() is not None:
            if network.returncode:
                print(json.dumps({'fieldnet_exit':network.returncode}),flush=True)
                retry = time.monotonic()+900
            network = None
        if active and not process and not network and time.monotonic()>=check_at:
            check_at = time.monotonic()+3600
            if due(path,active[1]):
                process = subprocess.Popen([sys.executable,'-m','hippos_analyst.adaptive','challenge',str(path)])
        if (os.getenv('HIPPOS_FIELDNET') == '1' and not network and not process
                and time.monotonic() >= retry):
            network = subprocess.Popen([sys.executable,'-m','hippos_analyst.fieldnet','refresh',str(path)])
        time.sleep(60)


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=['install','challenge','build','extract'])
    parser.add_argument('path',type=Path)
    parser.add_argument('--output',type=Path)
    parser.add_argument('--threads',type=int,default=1)
    parser.add_argument('--before',type=date.fromisoformat)
    args = parser.parse_args()
    if args.action == 'install':
        install(args.path,sys.stdin.buffer)
    elif args.action == 'challenge':
        challenge(args.path)
    else:
        if not args.output:
            parser.error('extract and build require --output')
        if args.action == 'extract':
            learning.extract(args.path,args.output)
        else:
            learning.build(args.path,args.output,args.before.isoformat() if args.before else today(),args.threads)
