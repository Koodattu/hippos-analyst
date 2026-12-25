import hashlib
import json
import os
import unittest
from contextlib import closing
from unittest.mock import patch
from zipfile import ZipFile

import test_collector
import test_predictions
import test_prediction_results
import test_server
from hippos_analyst import api, backup, compact, packing, prediction_features, prediction_store, predictions
from hippos_analyst import server, store


class StorageTests(unittest.TestCase):
    setUp = test_server.ArchiveTests.setUp
    tearDown = test_server.ArchiveTests.tearDown
    save = test_server.ArchiveTests.save

    def switch(self, name='packed', pack=True):
        self.db.close()
        self.path = compact.migrate(self.path, self.path.parent / name, pack=pack)
        self.db = store.connect(self.path)

    def test_profile_roots_stop_after_latest_days_and_deduplicate_identities(self):
        older = '2025-01-01'
        self.save('calendar', [dict(self.meeting, date=older)], day=older)
        races = [dict(self.races[0], date=older, startNumber=str(i)) for i in range(1, 81)]
        self.save('races', races, day=older)
        for race in races:
            entries = [dict(self.runner, date=older, startNumber=race['startNumber'],
                            programNumber=str(i), horseId=str(i)) for i in range(1, 17)]
            self.save('runners', entries, day=older, number=race['startNumber'])
        self.save('runners', [dict(self.runner, horseId='40')])
        self.save('runners', [dict(self.runner, startNumber='2', horseName='Alias', horseId='40'),
                              dict(self.runner, startNumber='2', programNumber='8', horseId='50'),
                              dict(self.runner, startNumber='2', programNumber='9', horseId='30')], number='2')
        self.switch()
        with self.db:
            store.enqueue_profile(self.db, '30')
            # The newest day suffices. A full history sort exceeds this generous instruction budget.
            self.db.set_progress_handler(lambda: 1, 10000)
            try:
                self.assertEqual(store.seed_profiles(self.db, 2), 2)
            finally:
                self.db.set_progress_handler(None, 0)
        self.assertEqual([r[0] for r in self.db.execute(
            "SELECT path FROM jobs WHERE kind='profile' ORDER BY path")], ['/horse/30','/horse/40','/horse/50'])

    def test_selective_field_decode_keeps_omissions_types_and_empty_fields(self):
        fields = [[], [{'id': '001', 'v': None}, {'id': '1'}, {'v': False},
                       {'v': 0}, {'v': ''}, {}, {'v': ['\u00c5\0', 1.0, {'nested': True}]}], []]
        bodies = [store.encode(field) for field in fields]
        for runners in (True, False):
            payload = packing.encode_block(bodies, runners)
            for slot, field in enumerate(fields):
                self.assertEqual(packing.read_block(payload, slot, None), bodies[slot])
                for pos, runner in enumerate(field):
                    self.assertEqual(packing.read_block(payload, slot, pos), store.encode(runner))

    def test_deployment_requires_selected_pair_and_rollback_refuses_unknown_tables(self):
        missing = self.path.parent / 'empty.sqlite3'
        with patch.dict(os.environ, HIPPOS_DB=str(missing), HIPPOS_REQUIRE_ARCHIVE='1'):
            with self.assertRaises(ValueError):
                server.deployment_app()
        self.assertFalse(missing.exists())
        self.switch()
        with patch.dict(os.environ, HIPPOS_DB=str(self.path), HIPPOS_REQUIRE_ARCHIVE='1'):
            self.assertTrue(callable(server.deployment_app()))
        with self.db:
            self.db.execute('CREATE TABLE newer_state(id INTEGER PRIMARY KEY)')
        self.db.close()
        with self.assertRaisesRegex(ValueError, 'Unexpected compact tables'):
            compact.migrate(self.path, self.path.parent / 'unpacked', pack=False)

    def test_mixed_generations_fail_before_writing(self):
        self.db.close()
        first = compact.migrate(self.path, self.path.parent / 'first', pack=True)
        second = compact.migrate(self.path, self.path.parent / 'second', pack=True)
        prediction_store.path_for(first).rename(first.parent / 'unmatched')
        prediction_store.path_for(second).rename(prediction_store.path_for(first))
        with self.assertRaisesRegex(ValueError, 'mismatched'):
            prediction_store.connect(first)
        with self.assertRaisesRegex(ValueError, 'mismatched'):
            compact.migrate(first, self.path.parent / 'rollback', pack=False)

    def test_incomplete_or_unmatched_compact_pair_fails_closed(self):
        self.switch()
        sibling = prediction_store.path_for(self.path)
        self.db.close()
        sibling.rename(self.path.parent / 'offline')
        with self.assertRaises(ValueError):
            compact.migrate(self.path, self.path.parent / 'unsafe', pack=False)
        with self.assertRaises(ValueError):
            backup.backup(self.path, self.path.parent / 'backups')
        self.assertFalse(sibling.exists())
        with closing(prediction_store.connect(self.path.parent / 'other.sqlite3')):
            pass
        prediction_store.path_for(self.path.parent / 'other.sqlite3').rename(sibling)
        with self.assertRaises(ValueError):
            backup.backup(self.path, self.path.parent / 'backups')
        self.db = store.connect(self.path)

    def test_restore_rejects_bundle_missing_member(self):
        self.switch()
        output = self.path.parent / 'backups'
        bundle = backup.backup(self.path, output)
        bad = output / 'partial.zip'
        with ZipFile(bundle) as original, ZipFile(bad, 'x') as changed:
            for name in original.namelist():
                if name != prediction_store.path_for(self.path).name:
                    changed.writestr(name, original.read(name))
        with self.assertRaises(ValueError):
            backup.restore(bad, output / 'partial')
        self.assertFalse((output / 'partial').exists())

    def test_cached_results_follow_both_databases(self):
        day = test_server.DAY
        group = test_predictions.group(day)
        for runner in group['entries']:
            runner['horseName'] = 'Test'
        self.save('races', [group['race']])
        self.save('runners', group['entries'])
        self.switch()
        report = test_prediction_results.report()
        prediction_features.build_features([group])
        cache = {}
        def hits():
            return server.endpoint(server.Archive(self.db, cache), '/api/predictions/results',
                                   {'from': [day], 'to': [day]})['summary']['hits']
        with closing(prediction_store.connect(self.path)) as output:
            with output:
                output.execute("INSERT INTO models VALUES('v1',1,'unused',?)", (json.dumps(report),))
                prediction_store.save(output, 'v1', group, [.7,.3], 'backtest', 1, 100, report)
            self.assertEqual(hits(), 1)
            self.assertEqual(hits(), 1)
            with output:
                prediction_store.save(output, 'v1', group, [.3,.7], 'backtest', 2, 101, report)
            self.assertEqual(hits(), 0)
        first, second = group['entries']
        self.save('runners', [dict(first, placing='2'), dict(second, placing='1')])
        self.assertEqual(hits(), 1)
        self.save('calendar', [])
        self.assertEqual(hits(), 0)

    def test_existing_reports_updates_and_reappearing_fields(self):
        day = test_server.DAY
        self.save('races', [dict(self.races[0], status='2', startType='TOTO')])
        runner = dict(self.runner, driverId='12', trainerId='34', driverName='J. Test',
                      driverFirstName='Jane', driverLastName='Test', trainerName='Rae Trainer',
                      price='100', placing='1', record=None)
        own = dict(runner, horseId='77', programNumber='9', placing='2', driverId='56', trainerId='56')
        self.save('runners', [runner, own])
        def read():
            archive = server.Archive(self.db)
            return [archive.race(day, 'H', '1'), archive.person('driver', '12', day),
                    archive.horse(test_server.HORSE),
                    server.endpoint(archive, '/api/followed', dict(today=[day], driver=['12'], person=['34','56'])),
                    server.endpoint(archive, '/api/activity', dict(today=[day], role=['driver'], id=['56'])),
                    server.endpoint(archive, '/api/activity', dict(today=[day], role=['trainer'], id=['34'])),
                    server.endpoint(archive, '/api/analytics', dict(today=[day], role=['driver']))]
        expected = read()
        self.assertEqual(expected[4]['own_starts'], 1)
        old = self.path
        self.switch()
        self.assertEqual(read(), expected)
        self.assertTrue(old.exists())
        for n in range(10):
            self.save('runners', [dict(runner, price=str(n), driverId='98')])
        self.save('races', [])
        self.assertEqual(server.Archive(self.db).people('driver')['total'], 0)
        self.assertEqual(server.Archive(self.db).horse(test_server.HORSE)['starts'], [])
        self.assertEqual(server.endpoint(server.Archive(self.db), '/api/followed',
                                         dict(today=[day], owner=['unknown']))[0]['recent'], [])
        self.save('races', [dict(self.races[0], status='2', startType='TOTO')])
        self.save('runners', [runner, own])
        current = read()
        self.assertEqual(current[0]['entries'][0]['driverId'], '12')
        self.assertEqual(current[-1]['rows'][0]['money'], 100)
        self.assertEqual(self.db.execute("SELECT count(*) FROM snapshot_rows WHERE block_id IS NOT NULL").fetchone()[0], 12)
        self.switch('rollback', False)
        self.assertEqual(read(), current)
        self.assertFalse(packing.enabled(self.db))
        self.switch('repack')
        self.assertEqual(read(), current)

    def test_compact_activity_numeric_sort_and_cached_leaderboard_refresh(self):
        self.switch()
        self.save('races', [dict(self.races[0], status='2', startType='TOTO')])
        records = [dict(self.runner, horseId=str(i), programNumber=str(i), trainerId='777', placing=str(i))
                   for i in range(1, 36)]
        self.save('runners', records)
        cache = {}
        def read(route, **params):
            args = dict(today=test_server.DAY, role='trainer', **params)
            return server.endpoint(server.Archive(self.db, cache), '/api/' + route, {k: [v] for k,v in args.items()})
        page = read('activity', id='777', period='history', sort='placing', dir='desc')
        self.assertEqual((page['total'], page['rows'][0]['placing']), (35, '35'))
        self.assertEqual(read('activity', id='777', period='history', offset='999')['offset'], 30)
        self.assertEqual(read('analytics')['rows'][0]['starts'], 35)
        self.save('runners', records[:2])
        self.assertEqual(read('analytics')['rows'][0]['starts'], 2)

    def test_compact_watchlist_busy_trainer_sparse_dates_and_corrections(self):
        self.switch()
        for n in range(1, 23):
            day = f'2026-10-{n:02}'
            self.save('calendar', [dict(self.meeting, date=day)], day)
            self.save('races', [dict(self.races[0], date=day, plannedTime='18:00')], day)
            field = [dict(self.runner, date=day, trainerId='34', trainerName='Rae Trainer',
                          driverId=str(i), horseId=str(i), programNumber=str(i), placing=str(i))
                     for i in range(1, 25)]
            self.save('runners', field, day)

        def watch(today):
            return server.endpoint(server.Archive(self.db), '/api/followed',
                                   dict(today=[today], horse=['12'], trainer=['34']))

        for today in ('2026-10-23', '2027-01-01'):
            horse, trainer = watch(today)
            self.assertEqual([row['date'] for row in horse['recent']],
                             [f'2026-10-{n}' for n in range(22,17,-1)])
            self.assertEqual([row['program_number'] for row in trainer['recent']], ['24','23','22','21','20'])
            self.assertEqual(trainer['name'], 'Rae Trainer')
        self.save('calendar', [], '2026-10-22')
        self.assertEqual(watch('2026-10-23')[1]['recent'][0]['date'], '2026-10-21')
        self.save('calendar', [dict(self.meeting, date=day)], day)
        self.save('runners', [dict(field[0], placing='0', absent=True), field[1]], day)
        trainer = watch(day)[1]
        self.assertEqual(trainer['upcoming'], [])
        self.assertTrue(trainer['recent'][1]['data']['absent'])

    def test_leaderboard_cached_order_keeps_ties_across_pages_and_metric_changes(self):
        self.switch()
        self.save('races', [dict(self.races[0], status='2', startType='TOTO')])
        self.save('runners', [dict(self.runner, horseId=str(i), horseName=f'Runner {i:02}',
                                   programNumber=str(i), placing=str(i), price=str(i)) for i in range(1,33)])
        cache = {}

        def page(metric, offset=0):
            return server.endpoint(server.Archive(self.db, cache), '/api/analytics',
                                   dict(today=[test_server.DAY], metric=[metric], offset=[str(offset)]))['rows']

        self.assertEqual(page('wins')[0]['id'], '1')
        self.assertEqual([r['rank'] for r in page('wins', 30)], [2,2])
        self.assertEqual(page('money')[0]['id'], '32')
        self.assertEqual(page('wins')[0]['id'], '1')

    def test_interruption_refuses_overwrite_and_invalid_sources(self):
        self.db.close()
        output = self.path.parent / 'destination'
        original = self.path.read_bytes()
        with patch.object(compact, 'verify', side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                compact.migrate(self.path, output, pack=True)
        self.assertFalse(output.exists())
        self.assertEqual(self.path.read_bytes(), original)
        result = compact.migrate(self.path, output, pack=True)
        with self.assertRaises(ValueError):
            compact.migrate(self.path, output, pack=True)
        with self.assertRaises(ValueError):
            compact.migrate(result, output / 'wrong', pack=True)
        self.db = store.connect(self.path)
        with self.db:
            self.db.execute("UPDATE snapshots SET sha256='invalid'")
        with self.assertRaises(ValueError):
            compact.migrate(self.path, output / 'busy', pack=True)
        self.db.close()
        with self.assertRaises(ValueError):
            compact.migrate(self.path, output / 'corrupt', pack=True)
        self.assertFalse((output / 'corrupt').exists())

    def test_bad_backup_is_not_published(self):
        target = self.path.parent / 'restored'
        bundle = self.path.parent / 'bad.zip'
        with ZipFile(bundle, 'x') as out:
            out.writestr('../outside.sqlite3', b'bad')
        with self.assertRaises(ValueError):
            backup.restore(bundle, target)
        self.assertFalse(target.exists())
        self.switch()
        with self.db:
            self.db.execute("UPDATE blocks SET payload=x'00'")
        with self.assertRaises(ValueError):
            backup.backup(self.path, target)
        self.assertFalse(list(target.iterdir()))

    def test_prediction_batches_freshness_backup_and_restore(self):
        self.switch()
        g = prediction_features.build_features([test_predictions.group()])[0][0]
        report = {'splits': {'train': {'end': '2026-06-01'}, 'calibration': {'end': '2026-07-01'}}, 'test': {}}
        with closing(prediction_store.connect(self.path)) as output:
            for i in range(1, 18):
                with output:
                    prediction_store.save(output, 'v1', g, [.6, .4] if i % 2 else [.7, .3],
                                          'forecast', i, g['field_at'] + i, report)
            with output:
                prediction_store.save(output, 'v1', g, [.6, .4], 'forecast', 18, g['field_at'] + 18, report)
            self.assertEqual(output.execute('SELECT count(*) FROM blocks').fetchone()[0], 1)
            self.assertEqual(output.execute('SELECT count(*) FROM predictions').fetchone()[0], 17)
            bundle = backup.backup(self.path, self.path.parent / 'backups')
        restored = self.path.parent / 'restored'
        backup.restore(bundle, restored)
        with self.assertRaises(FileExistsError):
            backup.restore(bundle, restored)
        self.db.close()
        self.path = restored / self.path.name
        self.db = store.connect(self.path)
        self.assertEqual(prediction_store.read_race(self.db, g['race'], g['entries'])['runners'][0]['probability'], .6)
        with closing(predictions.snapshot(self.path)) as snap:
            self.assertEqual(json.loads(snap.execute('SELECT body FROM snapshots WHERE id=1').fetchone()[0]),
                             [self.meeting])
        self.switch('rollback', False)
        with closing(prediction_store.connect(self.path)) as db:
            self.assertEqual(db.execute('SELECT source_request FROM forecast_checks').fetchone()[0], 18)
            self.assertEqual(json.loads(db.execute('SELECT body FROM predictions WHERE id=2').fetchone()[0])
                             ['runners'][0]['probability'], .7)


class CollectorTests(unittest.TestCase):
    setUp = test_collector.CollectorTests.setUp
    tearDown = test_collector.CollectorTests.tearDown
    seed = test_collector.CollectorTests.seed
    fetch = test_collector.CollectorTests.fetch
    run_worker = test_collector.CollectorTests.run_worker

    def test_collect_reopen_and_abort_batch(self):
        self.db.close()
        self.path = compact.migrate(self.path, self.path.parent / 'packed', pack=True)
        self.db = store.connect(self.path)
        self.assertEqual(self.run_worker(), 'idle')
        day = test_collector.DAY
        path = api.runners_path(day, 'H', '1')
        for n in range(4):
            self.payloads[path] = [dict(test_collector.RUNNERS[0], price=str(n))]
            self.seed(refresh=True)
            self.assertEqual(self.run_worker(), 'idle')
        self.assertEqual(self.db.execute('SELECT count(*) FROM snapshots').fetchone()[0], 7)
        with self.assertRaises(RuntimeError):
            with self.db:
                self.db.execute("INSERT INTO snapshots(path,sha256,first_seen,body,parser_version) VALUES(?,?,1,'[]',1)",
                                ('/unused', hashlib.sha256(b'[]').hexdigest()))
                packing.compact_recent(self.db)
                self.assertEqual(self.db.execute('SELECT count(*) FROM blocks').fetchone()[0], 1)
                raise RuntimeError('interrupted')
        self.db.close()
        self.db = store.connect(self.path)
        self.assertEqual(self.db.execute('SELECT count(*) FROM blocks').fetchone()[0], 0)
        self.payloads[path] = [dict(test_collector.RUNNERS[0], price='900')]
        self.seed(refresh=True)
        self.assertEqual(self.run_worker(), 'idle')
        self.assertEqual(self.db.execute('SELECT count(*) FROM blocks').fetchone()[0], 1)
        self.assertEqual(server.Archive(self.db).race(day, 'H', '1')['entries'][0]['price'], '900')
        self.assertEqual(self.db.execute('PRAGMA foreign_key_check').fetchall(), [])
