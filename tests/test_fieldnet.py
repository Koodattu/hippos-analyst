"""Synthetic compact archives for paired, pre-race forecasts."""

import json
import unittest
from contextlib import closing
from unittest.mock import patch

import test_server
from test_predictions import group
from hippos_analyst import compact, fieldnet, packing, prediction_features as f, prediction_results as results
from hippos_analyst import prediction_store as store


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
            store.save(db, self.cat['id'], race, [0.2, 0.8], 'forecast', 1, race['field_at'] + 1, self.cat)

    def publish(self, now, token=2):
        upcoming = dict(
            self.race,
            race=dict(self.race['race'], status='0'),
            entries=[dict(e, placing='0') for e in self.race['entries']],
        )
        with (
            patch.object(f, 'iter_groups', return_value=[upcoming]),
            patch.object(fieldnet.time, 'time', return_value=now),
        ):
            fieldnet.publish(self.path, dict(cards=[self.card], manifest=self.info, source=token))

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
