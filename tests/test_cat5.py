"""Small chronological fields exercise the CPU ranker without private study data."""

import gzip
import hashlib
import importlib.util
import json
import sqlite3
import unittest
from bisect import bisect_left
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from hippos_analyst import prediction_store as store


@unittest.skipUnless(all(importlib.util.find_spec(m) for m in ('numpy', 'catboost', 'scipy')), 'ML environment')
class ExpandedTests(unittest.TestCase):
    def setUp(self):
        import numpy as np
        from scripts.racing_lab import cat5

        self.tree = cat5
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.path = self.work / 'archive.sqlite3'
        # 500 new races. The holdout begins partway through a day, so include all 251.
        days = ['2025-01-01'] * 10 + ['2025-01-02'] * 249 + ['2025-01-03'] * 251 + ['2025-01-04']
        n = len(days)
        y = np.tile([1, 0], n).astype('f')
        y[-2:] = -1
        self.data = SimpleNamespace(
            days=days, cut=lambda day: bisect_left(days, day), info=dict(before=days[-1], features=['a','b'],
            source=1, captured=1), starts=np.arange(n+1)*2, ids=np.repeat(np.arange(n), 2),
            races=[dict(n=2, winner=0)] * n, sizes=np.full(n, 2), base=np.tile([[1, 2], [0, 3]], (n, 1)).astype('f'),
            label=lambda name: y if name == 'win' else np.zeros(len(y)))
        self.enterContext(patch.object(cat5.recipe, 'NETWORK', ['base']))
        self.enterContext(patch.object(cat5, 'WIDTH', 2))

    def test_reload_and_holdout_omit_later_results_and_preview(self):
        tree, data = self.tree, self.data
        start = tree.validation_start(data, data.days[0])
        self.assertEqual(start, '2025-01-03')
        self.assertIsNone(tree.validation_start(data, start))
        period = tree.Period(data, start, data.info['before'])
        model, info, weights = tree.fit(data, period.first, self.work)
        self.assertEqual((info['through'], info['races']), ('2025-01-02', 259))
        ps = tree.predict(model, info, period)
        self.assertEqual(tree.metrics(period, ps)['hits'], 251)
        self.assertAlmostEqual(sum(ps[:2]), 1)
        with self.assertRaises(ValueError):
            tree.predict(model, dict(info, through=start), period)
        with self.assertRaises(ValueError):
            tree.load(info, weights+b'x')
        with self.assertRaises(ValueError):
            tree.fit(data, len(data.days), self.work)

    def test_install_requires_matching_windows_and_seed_before_publishing(self):
        from scripts.racing_lab import neural_replay

        with closing(sqlite3.connect(self.path)) as archive, archive:
            archive.execute('PRAGMA user_version=1')
            archive.execute('CREATE TABLE requests(id INTEGER PRIMARY KEY)')
            archive.execute('INSERT INTO requests VALUES(1)')
        blocks = [dict(trained=500, scored=1, last='2025-01-03')]
        stats = dict(n=1, matched=1, market_hits=1, hits=1, model_hits=1)
        trial = dict(stats, last_block=stats, groups={}, net_blocks=blocks)
        key = ['2025-01-03', 'A', '1']
        with closing(store.connect(self.path)) as db, db:
            store.register_model(db, 'fixture', dict(id='v4', created_at=1, simulation=trial))
            for mode in ('replay','neural_replay'):
                db.execute('INSERT INTO predictions VALUES(NULL,?,?,?,?,?,?,1,1,?)',
                           ('v4', *key, mode, 'sig', '[]'))

        def publish(windows, races):
            scores = dict(trial, blocks=windows, model_loss=0.1)
            rows = [['v4', 1, {}], [key, 'sig', ['2025-01-01', ['1','2'], [1,2], [.9,.1]]], scores]
            payload = gzip.compress(('\n'.join(map(json.dumps, rows))+'\n').encode())
            info = dict(through='2025-01-03', races=races)
            with patch.object(self.tree, 'verify_seed', return_value=(info,b'weights')):
                neural_replay.install(self.path, payload, hashlib.sha256(payload).hexdigest())

        with self.assertRaisesRegex(ValueError, 'windows'):
            publish([dict(blocks[0], trained=501)], 502)
        with self.assertRaisesRegex(ValueError, 'horizons'):
            publish(blocks, 502)
        publish(blocks, 501)
        with self.assertRaisesRegex(ValueError, 'already installed'):
            publish(blocks, 501)
        with closing(store.connect(self.path)) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM predictions').fetchone()[0], 3)
            self.assertEqual(db.execute('SELECT weights FROM cat5').fetchone()[0], b'weights')

    def test_promotion_requires_better_validation_and_never_reuses_the_holdout(self):
        tree = self.tree
        info = dict(through='2025-01-01')
        old = dict(n=251, hits=80, loss=2)
        for hits in (79, 81):
            with closing(store.connect(self.path)) as db, db:
                if hits == 79:
                    db.execute(store.CAT5_SCHEMA)
                    db.execute('INSERT INTO cat5 VALUES(1,?,?,NULL,123)', (json.dumps(info), b'old'))
                else:
                    db.execute('UPDATE cat5 SET decision=NULL')
            def train(data, first, work):
                return None, dict(through=data.days[first-1]), b'new'
            with (patch.object(tree, 'current', return_value=(info, None, info['through'])),
                  patch.object(tree, 'fit', side_effect=train) as fit,
                  patch.object(tree, 'predict'), patch.object(tree, 'metrics', side_effect=[old, dict(old,hits=hits,loss=1)]),
                  patch.object(tree.shutil, 'disk_usage', return_value=SimpleNamespace(free=10**10))):
                tree.challenge(self.path, self.work, self.data)
            with closing(store.connect(self.path)) as db:
                weights, decision, stamp = db.execute('SELECT weights,decision,refreshed FROM cat5').fetchone()
            self.assertEqual(json.loads(decision)['through'], '2025-01-03')
            self.assertIsNone(tree.validation_start(self.data, json.loads(decision)['through']))
            self.assertEqual((weights, stamp, fit.call_count), (b'old', 123, 1) if hits == 79 else (b'new', 0, 2))
