import base64
import copy
import gzip
import importlib.util
import io
import json
import sqlite3
import unittest
from contextlib import closing
from datetime import date, timedelta
from unittest.mock import patch

from hippos_analyst import adaptive, compact, learning, prediction_results, prediction_store, predictions, rolling
from test_predictions import group
import test_server


class RollingTests(unittest.TestCase):
    def test_hot_forecasts_match_full_history_and_rebuild_after_corrections(self):
        days = [group('2026-07-31'),group(),group('2026-08-02')]
        cache = adaptive.ForecastHistory()
        def fields(db, start='', end='9999'):
            return (copy.deepcopy(g) for g in days if start<=g['key'][0]<=end)
        with closing(sqlite3.connect(':memory:')) as db, patch.object(adaptive,'today',return_value='2026-08-01'), \
                patch.object(adaptive.f,'iter_groups',side_effect=fields):
            db.execute('CREATE TABLE requests(id INTEGER PRIMARY KEY,path TEXT,outcome TEXT)')
            for token,path in enumerate(['/race/2026-07-31/H/races','/race/2026-08-01/H/start/1',
                                         '/race/search/2026-07-31/2026-07-31/','/race/2026-07-31/H/start/1'],1):
                db.execute("INSERT INTO requests VALUES(?,?,'ok')",(token,path))
                if token==2:
                    days[1]['entries'][0]['price'] = 250
                if token>=3:
                    days[0]['entries'][0]['price'] = token*100
                old = cache.history
                warm = cache.select(db,token,lambda g:True)
                full = list(rolling.stream(fields(db),lambda g:g['key'][0]>='2026-08-01'))
                self.assertEqual(warm,full)
                self.assertEqual(old is cache.history,token==2)

    def test_context_uses_prior_pairings_and_scheduled_utc_hour(self):
        from types import SimpleNamespace
        from hippos_analyst import experiments
        groups = [group(),group(number='2'),group('2026-08-02')]
        fields = [SimpleNamespace(key=g['key'],numbers=('1','2')) for g in groups]
        weather = {('H','2026-08-02T15:00'):[20,1,7]}
        with patch.object(learning,'read_private',return_value=iter(groups)):
            rows = list(experiments.context_rows(None,fields,weather))
        self.assertEqual([row[0] for row in rows],[0,0,0,0,2,2])
        self.assertEqual(rows[-1][-3:],[20,1,7])
        self.assertEqual(learning.credit([.5,.5],1),.5)

    def test_strictly_previous_days_and_separate_disciplines(self):
        items = [group(),group(number='2'),group('2026-08-02'),group('2026-08-03'),group('2026-08-04')]
        items[2]['race']['monte'] = True
        items[3]['race']['eventType'] = 'KYLMAVERISET'
        for g in items:
            g['entries'][0]['price'] = '500'
        def features(data):
            return [r['x'] for r in rolling.stream(copy.deepcopy(data),lambda g: True)]
        before = features(items)
        self.assertEqual([x[0][8] for x in before], [0,0,0,0,2])
        self.assertEqual([x[0][23] for x in before], [0,0,0,0,2])
        for e in items[0]['entries']:
            e.update(placing='0',winOdds=900,price=0,kilometerTime='1.99.0',gallop=True,horsePriceSum=8000)
        after = features(items)
        self.assertEqual(before[:4],after[:4])
        self.assertNotEqual(before[-1],after[-1])
        with self.assertRaises(ValueError):
            features(list(reversed(items)))

    def test_competitive_fields_only_and_market_missing(self):
        for kind,breed in [('PONI','A_PONIT'),('TOTO','SUOMENHEVOSET'),('PAIKALLIS','KYLMAVERISET'),
                           ('LOUNAS','LAMMINVERISET')]:
            g = group()
            g['race'].update(startType=kind,eventType=breed)
            self.assertIsNone(rolling.reason(g))
            g['entries'][0]['winOdds'] = '0'
            self.assertIsNone(predictions.market_probs(dict(starters=g['entries'])))
            g['entries'][1]['placing'] = '1'
            self.assertEqual(rolling.reason(g),'winner_not_unique')
        for kind in ('KOE','OPETUS','NUORET'):
            self.assertFalse(rolling.supported(dict(group()['race'],startType=kind)))

    def test_promotion_requires_both_metrics_and_same_sufficient_sample(self):
        ref = dict(n=250,hits=85,loss=420)
        self.assertTrue(adaptive.better(dict(ref,loss=419),ref))
        for change in (dict(loss=421),dict(loss=419,hits=84),dict(n=249,loss=418)):
            self.assertFalse(adaptive.better(dict(ref,**change),ref))

    def test_walk_never_splits_dates(self):
        from types import SimpleNamespace
        fields = [SimpleNamespace(key=((date(2020,1,1)+timedelta(days=i//3)).isoformat(),))
                  for i in range(3000)]
        folds = list(learning.windows(fields))
        self.assertEqual(folds[0][0],501)
        self.assertEqual(sum(b-a for a,b in folds),2499)
        for start,end in folds:
            self.assertLess(fields[start-1].key[0],fields[start].key[0])


@unittest.skipUnless(importlib.util.find_spec('catboost'),'Optional ML environment required')
class AdaptiveTests(unittest.TestCase):
    def test_challenger_uses_fresh_days_and_only_refits_after_promotion(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from hippos_analyst import store
        days = [(date(2020,1,1)+timedelta(days=i)).isoformat() for i in range(110)]
        groups = [group(day,str(i)) for day in days for i in range(10)]
        data = learning.Dataset(copy.deepcopy(groups),'2021-01-01')
        fit = learning.Dataset.fit
        with TemporaryDirectory() as tmp:
            path = Path(tmp)/'archive.sqlite3'
            store.connect(path).close()
            report = dict(id='model',created_at=1,splits={'train':{'end':days[59]}})
            file = path.parent/'seed.cbm'
            fit(data,600,iterations=2).save_model(str(file))
            encoded = base64.b64encode(file.read_bytes()).decode()
            with closing(prediction_store.connect(path)) as db,db:
                prediction_store.register_model(db,'cbm4:'+encoded,report)
            calls = []
            def short_fit(dataset,end):
                calls.append(end)
                return fit(dataset,end,iterations=3)
            with patch.object(adaptive.os,'nice',create=True), patch.object(adaptive,'due',return_value=True), \
                    patch.object(adaptive.f,'iter_groups',return_value=groups), \
                    patch.object(learning.Dataset,'fit',short_fit):
                adaptive.challenge(path)
                _,active = adaptive.current(path)
                self.assertEqual(calls,[850,1100])
                self.assertEqual(active['challenge']['start'],days[85])
                self.assertEqual(active['splits']['train']['end'],days[-1])
                self.assertEqual(adaptive.last_validation(path,report),days[-1])
                with self.assertRaisesRegex(ValueError,'fresh'):
                    adaptive.challenge(path)

    def test_compact_install_replay_forecast_and_version_scoring(self):
        fixture = test_server.ArchiveTests()
        fixture.setUp()
        self.addCleanup(fixture.tearDown)
        day = test_server.DAY
        race = group(day)
        race['race']['startType'] = 'LOUNAS'
        for entry in race['entries']:
            entry['horseName'] = 'Synthetic'
        from hippos_analyst import prediction_features as f
        race['signature'] = f.signature(race['race'],race['entries'])
        fixture.save('races',[race['race']])
        fixture.save('runners',race['entries'])
        fixture.db.close()
        path = compact.migrate(fixture.path,fixture.path.parent/'adaptive',pack=True)
        source = path.parent/'input.gz'
        learning.extract(path,source)
        field, = learning.read_private(source)
        self.assertEqual(field['signature'],race['signature'])
        self.assertNotIn('horseName',field['entries'][0])
        data = learning.Dataset([group(),group('2026-08-02'),race],'2026-10-24')
        model = data.fit(3,iterations=3)
        file = path.parent/'test.cbm'
        model.save_model(str(file))
        report = learning.report_for(data,1,'rank4-test',100)
        report['simulation'] = dict(n=1,last_block=dict(n=1),blocks=[
            dict(first=day,last=day,scored=1,cutoff='2026-08-02')])
        def bundle(ps):
            lines = [json.dumps([report,base64.b64encode(file.read_bytes()).decode()]),
                     json.dumps([race['key'],race['signature'],['1','2'],[0,0],ps])]
            return io.BytesIO(gzip.compress(('\n'.join(lines)+'\n').encode()))
        with self.assertRaises(ValueError):
            adaptive.install(path,bundle([.8,.4]))
        self.assertIsNone(adaptive.current(path))
        adaptive.install(path,bundle([.6,.4]))
        with closing(adaptive.packing.readonly(path)) as db:
            replay = prediction_store.read_race(db,race['race'],race['entries'])
            self.assertEqual((replay['mode'],replay['training_end']),('replay','2026-08-02'))
            self.assertEqual(replay['runners'][0]['horse_id'],'1')
            changed = [dict(e,driverId='99') for e in race['entries']]
            self.assertNotEqual(prediction_store.read_race(db,race['race'],changed)['status'],'ready')
            with patch.object(adaptive,'today',return_value='2026-12-01'):
                earlier = {'splits':{'train':{'end':'2026-08-01'}}}
                self.assertEqual(adaptive.progress(db,path,earlier)['races'],1)
                adaptive.marker(path).write_text(json.dumps({'through':day}))
                self.assertEqual(adaptive.progress(db,path,earlier)['races'],0)
        encoded, saved = adaptive.current(path)
        self.assertEqual(saved, report)
        upcoming = group('2099-12-01')
        upcoming['race'].update(status='0',startType='PONI',eventType='A_PONIT')
        for entry in upcoming['entries']:
            entry['placing']='0'
        upcoming['signature'] = f.signature(upcoming['race'],upcoming['entries'])
        with patch.object(f,'iter_groups',return_value=iter([upcoming])), \
                patch.object(adaptive.time,'time',return_value=upcoming['field_at']+1):
            self.assertEqual(adaptive.predict(path,encoded,saved),1)
        with closing(adaptive.packing.readonly(path)) as db:
            live = prediction_store.read_race(db,upcoming['race'],upcoming['entries'],upcoming['field_at']+5)
            self.assertEqual(live['mode'],'forecast')
            self.assertAlmostEqual(sum(r['probability'] for r in live['runners']),1)
            result = prediction_results.evaluate(db,day,day,'forecast',version=saved['id'])
            self.assertEqual(result['summary']['evaluated'],0)
            self.assertEqual(result['inventory']['forecast']['races'],1)
            self.assertNotIn('replay',result['inventory'])
