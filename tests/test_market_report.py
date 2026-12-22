"""Paired, time-safe private Toto evaluation on synthetic archive and forecast files."""
import json
import unittest
from contextlib import closing

from hippos_analyst import market_report, prediction_features, prediction_store
from test_collector import DAY, HORSE_ID
import test_toto


class MarketTests(unittest.TestCase):
    def setUp(self):
        f = test_toto.TotoTests()
        f.setUp()
        self.addCleanup(f.tearDown)
        f.prepare_live()
        f.add_runner()
        self.path, self.db, self.start = f.path, f.db, f.start
        for lead in (10000,9900,7200,7100,3645,1845,945,345):
            f.clock.now=f.start-lead
            f.odds['updated']=int(f.clock()*1000)
            f.odds['odds'][0]['probable']=200 if lead>2000 else 600
            f.odds['odds'][1]['probable']=400 if lead>2000 else 200
            f.auto_pass('checkpoints')
        with self.db:
            self.db.execute("UPDATE races SET data=json_set(data,'$.status','2')")
            self.db.execute("UPDATE entries SET data=json_set(data,'$.placing',CASE program_number WHEN '7' THEN '1' ELSE '2' END)")
        race = json.loads(self.db.execute("SELECT data FROM races").fetchone()[0])
        entries = [json.loads(r[0]) for r in self.db.execute("SELECT data FROM entries")]
        self.signature = prediction_features.signature(race,entries)
        self.add_forecast('neural',3900,0.8)
        self.add_forecast('cat5',1200,0.5)
        self.add_forecast('neural_replay',4000,0.1)

    def add_forecast(self,mode,lead,prob,*,signature=None,end='2025-10-21'):
        created = self.start-lead
        body = dict(mode=mode,scheduled_at=self.start,created_at=created,field_observed_at=created-60,
                    training_end='2025-10-01',calibration_end=end,
                    runners=[dict(number='8',horse_id='808',probability=1-prob),
                             dict(number='7',horse_id=HORSE_ID,probability=prob)])
        with closing(prediction_store.connect(self.path)) as db,db:
            db.execute("INSERT INTO predictions VALUES(NULL,'model',?,'H','1',?,?,?,?,?)",
                       (DAY,mode,signature or self.signature,lead,created,json.dumps(body)))

    def report(self):
        return market_report.report(self.path, DAY, DAY)

    def test_paired_results_movement_and_ties(self):
        report = self.report()
        self.assertEqual(report['coverage']['all_four'],1)
        self.assertEqual(report['same_races_all_four']['scores']['m60']['winner_credit'],1)
        self.assertEqual(report['same_races_all_four']['scores']['m5']['winner_credit'],0)
        early = report['windows']['m60']['comparisons']
        self.assertEqual(early['combined']['races'],0)
        self.assertEqual(early['neural']['scores']['toto']['winner_credit'],1)
        self.assertAlmostEqual(early['neural']['scores']['toto']['brier'],2/9,places=5)
        late = report['windows']['m5']
        self.assertEqual(late['changes_from_m60']['favourite_changed'],1)
        scores = late['comparisons']['combined']['scores']
        self.assertEqual(scores['cat5']['winner_credit'],0.5)
        self.assertEqual(scores['neural']['winner_credit'],1)
        self.assertEqual(scores['toto']['winner_credit'],0)
        self.assertEqual(scores['blend']['winner_credit'],1)
        self.assertEqual(late['comparisons']['neural_disagreements']['races'],1)
        self.assertEqual(late['comparisons']['movement']['scores']['trend']['winner_credit'],0)
        self.assertNotIn(HORSE_ID,json.dumps(report))

    def test_latest_available_before_each_cutoff_only(self):
        self.add_forecast('neural',1900,0.1)
        self.add_forecast('neural',1000,0.2,signature='changed')
        self.add_forecast('cat5',500,0.9,end=DAY)
        windows = self.report()['windows']
        self.assertEqual(windows['m60']['comparisons']['neural']['scores']['model']['winner_credit'],1)
        self.assertEqual(windows['m30']['comparisons']['neural']['scores']['model']['winner_credit'],0)
        self.assertEqual(windows['m15']['comparisons']['neural']['races'],0)
        self.assertEqual(windows['m5']['comparisons']['cat5']['races'],0)

    def test_open_race_and_invalid_books(self):
        with self.db:
            self.db.execute("UPDATE races SET data=json_set(data,'$.status','0')")
            for window,key,value in [('m60','$.updated',self.start),('m30','$.odds[1].probable',0),
                                     ('m15','$.odds[0].horse_id','wrong')]:
                self.db.execute("UPDATE toto_observations SET body=json_set(body,?,?) WHERE json_extract(body,'$.window')=?",
                                (key,value,window))
        report = self.report()
        self.assertEqual(report['coverage']['all_four'],0)
        self.assertEqual([report['windows'][w]['complete'] for w in ('m60','m30','m15','m5')],[0,0,0,1])
        self.assertEqual(report['windows']['m5']['comparisons']['market']['races'],0)
        self.assertEqual(report['diagnostics']['unsettled_status'],1)

    def test_early_actual_start_and_no_unique_winner(self):
        with self.db:
            self.db.execute("UPDATE races SET data=json_set(data,'$.actualTime','16:31:20')")
            self.db.execute("UPDATE entries SET data=json_set(data,'$.placing','1')")
        report = self.report()
        self.assertEqual(report['diagnostics']['winner_not_unique'],1)
        self.assertEqual(report['windows']['m5']['complete'],0)
        self.assertEqual(report['windows']['m15']['comparisons']['market']['races'],0)

    def test_partial_coverage_and_no_matching_dates(self):
        with self.db:
            self.db.execute("DELETE FROM toto_observations WHERE json_extract(body,'$.window')='m15'")
        report = self.report()
        self.assertEqual(report['windows']['m15']['missing']['missed'],1)
        self.assertEqual(report['same_races_all_four']['races'],0)
        self.assertEqual(report['windows']['m5']['comparisons']['market']['races'],1)
        self.assertEqual(market_report.report(self.path,'2024-01-01','2024-12-31')['coverage']['targeted'],0)
