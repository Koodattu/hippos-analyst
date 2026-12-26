"""Synthetic compact archives for paired, pre-race forecasts."""

import gzip
import hashlib
import json
import unittest
from contextlib import closing
from unittest.mock import patch

import test_server
from test_predictions import group
from hippos_analyst import compact, fieldnet, packing, prediction_features as f, prediction_results as results
from hippos_analyst import prediction_store as store
from scripts.racing_lab import neural_replay


class LiveTests(unittest.TestCase):
    def setUp(self):
        fixture = test_server.ArchiveTests()
        fixture.setUp()
        self.addCleanup(fixture.tearDown)
        race = group(test_server.DAY)
        for e in race['entries']:
            e['horseName'] = 'Testi ' + e['programNumber']
        fixture.save('races', [race['race']])
        fixture.save('runners', race['entries'])
        race['request_id'] = fixture.db.execute('SELECT max(id) FROM requests').fetchone()[0]
        fixture.db.close()
        self.path = compact.migrate(fixture.path, fixture.path.parent / 'compact', pack=True)
        self.race = race
        self.info = dict(models={'six': {'sha256': '0123456789abcdef'}}, through='2026-07-31', races=5000)
        self.model = fieldnet.report(self.info)
        self.card = dict(
            key=race['key'],
            signature=race['signature'],
            counts=[1, 2],
            numbers=['1', '2'],
            heads=[[0] * 5, [1] * 5],
            win=[0.8, 0.2],
        )
        with closing(store.connect(self.path)) as db, db:
            db.execute(store.FIELDNET_SCHEMA)
            db.execute('INSERT INTO fieldnet VALUES(1,?,?,?,NULL,0)', (json.dumps(self.info), b'w', b'h'))
            self.cat = dict(self.model, id='rank4-test', created_at=1)
            store.register_model(db, 'fixture', self.cat)
            race.update(starters=race['entries'], x=[[0] * 9] * 2)
            store.save(db, self.cat['id'], race, [0.2, 0.8], 'forecast', race['request_id'], race['field_at'] + 1, self.cat)

    def publish(self, now, token=2, tree=None):
        upcoming = dict(
            self.race,
            race=dict(self.race['race'], status='0'),
            entries=[dict(e, placing='0') for e in self.race['entries']],
        )
        with (
            patch.object(f, 'iter_groups', return_value=[upcoming]),
            patch.object(fieldnet.time, 'time', return_value=now),
        ):
            fieldnet.publish(self.path, dict(cards=[self.card], manifest=tree or self.info, source=token),
                             mode='cat5' if tree else 'neural')

    def test_original_forecasts_explain_changes_without_scoring_the_changed_field(self):
        self.publish(self.race['field_at'] + 2)
        first, second = self.race['entries']
        changed = [dict(first, absent=True), dict(second, driverId='99')]
        with closing(packing.readonly(self.path)) as db:
            view = store.read_race(db, self.race['race'], changed)
            for saved, chance in [(view, 0.2), (view['neural'], 0.8)]:
                self.assertEqual(saved['status'], 'changed_field')
                self.assertEqual(saved['changes'], [['withdrawn', '1'], ['driver', '2']])
                self.assertEqual(saved['runners'][0]['probability'], chance)
                self.assertNotIn('heads', saved)
            replacement = [dict(first, horseId='700'), second]
            view = store.read_race(db, self.race['race'], replacement)
            self.assertEqual(view['changes'], [['replaced', '1']])
            self.assertEqual([r['number'] for r in view['runners']], ['2'])
            race = dict(self.race['race'], plannedTime='18:05')
            self.assertEqual(store.read_race(db, race, self.race['entries'])['changes'], [['time', None]])
            new = [first, dict(second, driverId='99')]
            current = dict(self.race, entries=new, signature=f.signature(self.race['race'], new))
            with patch.object(results, 'matched_fields', return_value=[current]):
                paired = results.evaluate(db, test_server.DAY, test_server.DAY, 'forecast')['paired']
            self.assertEqual((paired['races'], paired['saved']), (0, 1))

    def test_expanded_comparison_requires_three_matching_pre_race_forecasts(self):
        tree = dict(through=self.info['through'], races=5000, sha256='1234567890abcdef')
        with closing(store.connect(self.path)) as db, db:
            db.execute(store.CAT5_SCHEMA)
            db.execute('INSERT INTO cat5 VALUES(1,?,?,NULL,0)', (json.dumps(tree), b'weights'))
        now = self.race['field_at'] + 2
        self.publish(now)
        with closing(packing.readonly(self.path)) as db:
            paired = results.evaluate(db, test_server.DAY, test_server.DAY, 'forecast')['paired']
            self.assertEqual((paired['races'], paired['expanded']['races']), (1, 0))
        self.card['win'] = [0.65, 0.35]
        self.publish(now, tree=tree)
        self.publish(now+1, 3, tree)
        with closing(packing.readonly(self.path)) as db:
            paired = results.evaluate(db, test_server.DAY, test_server.DAY, 'forecast')['paired']
            self.assertEqual(paired['expanded'], dict(races=1, saved=1, neural=1, cat=0, cat5=1, market=1))
            view = store.read_race(db, self.race['race'], self.race['entries'])
            self.assertEqual([x['runners'][0]['probability'] for x in (view, view['neural'], view['cat5'])],
                             [0.2, 0.8, 0.65])
            changed = [dict(e, driverId='99') for e in self.race['entries']]
            self.assertEqual(store.read_race(db, self.race['race'], changed)['cat5']['status'], 'changed_field')
        plain = compact.migrate(self.path, self.path.parent / 'plain', pack=False)
        with closing(packing.readonly(store.path_for(plain))) as db:
            self.assertEqual(db.execute('SELECT weights FROM cat5').fetchone()[0], b'weights')
            self.assertEqual(db.execute("SELECT count(*) FROM predictions WHERE mode='cat5'").fetchone()[0], 1)

    def test_replay_is_paired_by_field_and_kept_out_of_live_forecasts(self):
        old = group('2026-10-22')
        day = old['key'][0]
        stats = dict(n=1, matched=1, market_hits=1, hits=0, model_hits=0)
        simulation = dict(stats, last_block=stats, groups={'year': {'2026': stats}})
        cat = dict(self.cat, simulation=simulation)
        with closing(store.connect(self.path)) as db, db:
            db.execute('UPDATE models SET report=? WHERE id=?', (json.dumps(cat), cat['id']))
            body = json.dumps(['2026-07-01', ['1','2'], [0,0], [0.2,0.8]])
            packing.insert_prediction(db, (None, cat['id'], *old['key'], 'replay', old['signature'], 1, 1, body))

        def install(cutoff='2026-07-31', sig=old['signature'], ps=(0.8,0.2)):
            scores = dict(stats, hits=1, model_hits=1)
            summary = dict(scores, last_block=scores, groups={'year': {'2026': scores}},
                           blocks=[dict(scored=2)], model_loss=0.2)
            card = [cutoff, ['1','2'], [2,3], ps]
            records = [[cat['id'], 1], [old['key'], sig, card],
                       [self.race['key'], self.race['signature'], card], summary]
            data = gzip.compress(('\n'.join(map(json.dumps, records))+'\n').encode())
            neural_replay.install(self.path, data, hashlib.sha256(data).hexdigest())

        for invalid in [dict(cutoff=day), dict(sig='wrong field'), dict(ps=[0.6,0.6])]:
            with self.assertRaises(ValueError):
                install(**invalid)
        install()
        with self.assertRaisesRegex(ValueError, 'already installed'):
            install()
        with closing(packing.readonly(self.path)) as db:
            view = store.read_race(db, old['race'], old['entries'])
            self.assertEqual((view['mode'], view['neural']['mode']), ('replay','neural_replay'))
            self.assertEqual(view['neural']['training_end'], '2026-07-31')
            self.assertEqual(view['neural']['runners'][0]['probability'], 0.8)
            changed = [dict(e, driverId='99') for e in old['entries']]
            self.assertNotIn('neural', store.read_race(db, old['race'], changed))
            self.assertNotIn('neural', store.read_race(db, self.race['race'], self.race['entries']))
            data = results.evaluate(db, day, test_server.DAY, 'forecast')
            self.assertEqual(data['paired']['saved'], 0)
            year = data['simulation']['groups']['year']['2026']
            self.assertEqual((year['model_hits'], year['net_model_hits']), (0, 1))

    def test_scored_once_private_heads_and_roundtrip(self):
        self.publish(self.race['field_at'] + 2)
        self.publish(self.race['field_at'] + 3, 3)
        with closing(packing.readonly(self.path)) as db:
            data = results.evaluate(db, test_server.DAY, test_server.DAY, 'forecast')
            self.assertEqual(data['paired'], dict(races=1, saved=1, neural=1, cat=0, market=1))
            self.assertNotIn('paired', results.evaluate(db, test_server.DAY, test_server.DAY))
            view = store.read_race(db, self.race['race'], self.race['entries'])
            self.assertEqual(view['model_id'], self.cat['id'])
            self.assertEqual(view['neural']['runners'][0]['probability'], 0.8)
            self.assertNotIn('heads', view['neural'])
        plain = compact.migrate(self.path, self.path.parent / 'plain', pack=False)
        with closing(packing.readonly(store.path_for(plain))) as db:
            self.assertEqual(db.execute('SELECT weights,history FROM fieldnet').fetchone(), (b'w', b'h'))
            self.assertEqual(
                db.execute("SELECT count(*) FROM predictions WHERE mode='neural'").fetchone()[0], 1
            )

    def test_late_changed_or_unpriced_are_never_counted(self):
        self.publish(f.scheduled_at(self.race['race']) - 300)
        self.card['signature'] = 'earlier field'
        self.publish(self.race['field_at'] + 2)
        with closing(packing.readonly(store.path_for(self.path))) as db:
            self.assertFalse(db.execute("SELECT 1 FROM predictions WHERE mode='neural'").fetchone())
        self.card['signature'] = self.race['signature']
        self.publish(self.race['field_at'] + 2)
        self.race['entries'][1].pop('winOdds')
        with (
            closing(packing.readonly(self.path)) as db,
            patch.object(results, 'matched_fields', return_value=[self.race]),
        ):
            paired = results.evaluate(db, test_server.DAY, test_server.DAY, 'forecast')['paired']
            self.assertEqual((paired['races'], paired['saved']), (0, 1))
