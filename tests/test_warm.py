import sqlite3
import unittest
from contextlib import closing
from datetime import datetime
from unittest.mock import patch

from hippos_analyst import browse, insights, packing, warm
from hippos_analyst.server import Archive, endpoint
import test_server
from test_server import DAY, HORSE


class WarmTests(unittest.TestCase):
    setUp = test_server.ArchiveTests.setUp
    tearDown = test_server.ArchiveTests.tearDown
    save = test_server.ArchiveTests.save

    def connect(self):
        db = packing.readonly(self.path)
        db.row_factory = sqlite3.Row
        return db

    def prepared(self):
        shared = warm.Warm(self.connect, lambda db, values, version, path, params:
                           endpoint(Archive(db, values, version), path, params))
        clock = patch.object(warm, 'datetime')
        clock.start().now.return_value = datetime.fromisoformat(DAY)
        self.addCleanup(clock.stop)
        return shared

    def read(self, shared, path, **params):
        version, values = shared.current
        with closing(self.connect()) as db:
            return endpoint(Archive(db, values, version), '/api/' + path,
                            {key: [value] for key, value in {'today': DAY, **params}.items()})

    def runner_named(self, name):
        return {**self.runner, 'driverId': '9', 'driverName': name, 'placing': '1'}

    def test_lists_wait_for_the_next_round_while_races_and_profiles_stay_live(self):
        self.save('runners', [self.runner_named('Eka Kuski')])
        shared = self.prepared()
        shared.refresh()
        self.save('runners', [self.runner_named('Toka Kuski')])
        names = lambda: [r['name'] for r in self.read(shared, 'directory/people', role='driver')['rows']]
        self.assertEqual(names(), ['Eka Kuski'])
        self.assertEqual(self.read(shared, 'race', date=DAY, track='H', number='1')['entries'][0]['driverName'], 'Toka Kuski')
        self.assertEqual(self.read(shared, 'activity', role='driver', id='9')['person']['name'], 'Toka Kuski')
        shared.refresh()
        self.assertEqual(names(), ['Toka Kuski'])

    def test_prepared_requests_match_live_ones_and_repeat_no_archive_scan(self):
        self.save('runners', [self.runner_named('Eka Kuski')])
        shared = self.prepared()
        live = warm.Warm(None, None)
        shared.refresh()
        for path, params in warm.pages(DAY):
            with self.subTest(path=path, params=params):
                name = path.removeprefix('/api/')
                self.assertEqual(self.read(shared, name, **params), self.read(live, name, **params))
        with patch.object(insights, 'race_details', side_effect=AssertionError('scanned')), \
                patch.object(insights, 'horse_totals', side_effect=AssertionError('scanned')), \
                patch.object(browse, 'compact_recent_ids', side_effect=AssertionError('scanned')), \
                patch.object(browse, 'visible', side_effect=AssertionError('scanned')):
            self.read(shared, 'directory/people', sort='entries', dir='desc')
            self.read(shared, 'insights')
            self.read(shared, 'insights', year=DAY[:4])

    def test_unchanged_archive_is_not_rebuilt_and_a_failure_keeps_the_last_values(self):
        self.save('runners', [self.runner_named('Eka Kuski')])
        shared = self.prepared()
        shared.refresh()
        first = shared.current
        shared.refresh()
        self.assertIs(shared.current, first)
        self.save('runners', [self.runner_named('Toka Kuski')])
        with patch.object(shared, 'read', side_effect=RuntimeError), self.assertRaises(RuntimeError):
            shared.refresh()
        self.assertIs(shared.current, first)

    def test_waiting_values_are_read_again_without_being_replaced(self):
        self.save('runners', [self.runner_named('Eka Kuski')])
        shared = self.prepared()
        with patch.object(shared, 'read') as read:
            shared.touch()
            read.assert_not_called()
        self.assertTrue(shared.refresh())
        self.assertFalse(shared.refresh())
        first = shared.current
        with patch.object(shared, 'read', wraps=shared.read) as read:
            shared.touch()
        self.assertEqual([call.args[3] for call in read.call_args_list], [path for path, _ in warm.pages(DAY)])
        self.assertIs(shared.current, first)

    def test_statistics_are_kept_until_they_expire_even_when_the_archive_changes(self):
        self.save('runners', [self.runner_named('Eka Kuski')])
        shared = self.prepared()
        shared.refresh()
        facts = shared.current[1]['insights']
        self.save('runners', [self.runner_named('Toka Kuski')])
        shared.refresh()
        self.assertIs(shared.current[1]['insights'], facts)
        self.save('runners', [self.runner_named('Kolmas Kuski')])
        with patch.object(insights, 'REFRESH_SECONDS', 0):
            shared.refresh()
        self.assertIsNot(shared.current[1]['insights'], facts)


if __name__ == '__main__':
    unittest.main()
