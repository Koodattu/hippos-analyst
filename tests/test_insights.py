import unittest

import test_photos
import test_server
from hippos_analyst import compact, insights, photos, store
from hippos_analyst.server import Archive, endpoint
from test_server import DAY, HORSE

LAST_YEAR = '2025-10-20'
OTHER = '222'


class InsightTests(unittest.TestCase):
    setUp = test_server.ArchiveTests.setUp
    tearDown = test_server.ArchiveTests.tearDown
    save = test_server.ArchiveTests.save

    def read(self, path, cache=None, **params):
        return endpoint(Archive(self.db, cache), '/api/' + path,
                        {key: [str(value)] for key, value in {'today': DAY, **params}.items()})

    def both_formats(self):
        """The same archive as the local database and as the packed one in production."""
        yield 'legacy'
        self.db.close()
        self.path = compact.migrate(self.path, self.path.parent / 'packed', pack=True)
        self.db = store.connect(self.path)
        yield 'packed'

    def seed(self):
        def race(day, number, kind='TOTO', **data):
            return {'date': day, 'trackCode': 'H', 'startNumber': number, 'status': '2', 'startType': kind,
                    'eventType': 'LAMMINVERISET', 'startForm': 'RYHMALAHTO', 'baseDistance': '2100', 'plannedTime': '18:00', **data}

        def runner(day, number, horse, place, **data):
            return {**self.runner, 'date': day, 'startNumber': number, 'programNumber': horse[:1], 'horseId': horse,
                    'horseName': f'Hevonen {horse[:1]}', 'placing': place, 'driverId': '12', 'driverName': 'Aino Ajuri',
                    'price': '1000' if place == '1' else '0', 'kilometerTime': '1.15.0', **data}
        self.save('calendar', [dict(self.meeting, date=LAST_YEAR)], day=LAST_YEAR)
        self.save('races', [race(LAST_YEAR, '1')], day=LAST_YEAR)
        self.save('runners', [runner(LAST_YEAR, '1', HORSE, '1', kilometerTime='1.17.0')], day=LAST_YEAR)
        self.save('races', [race(DAY, '1'), race(DAY, '2', 'PONI', eventType='A_PONIT', baseDistance='1400'), race(DAY, '10')])
        self.save('runners', [runner(DAY, '1', HORSE, '1'), runner(DAY, '1', OTHER, '1', disqualifiedCode='hpl')])
        self.save('runners', [runner(DAY, '2', '333', '1')], number='2')
        self.save('runners', [runner(DAY, '10', HORSE, '', kilometerTime='')], number='10')

    def test_overview_counts_only_settled_races_by_year_in_both_formats(self):
        self.seed()
        for storage in self.both_formats():
            with self.subTest(storage):
                everything = self.read('insights')
                self.assertEqual([(y['year'], y['races'], y['types']) for y in everything['years']],
                                 [('2025', 1, {'toto': 1}), ('2026', 2, {'toto': 1, 'pony': 1})])
                self.assertIsNone(everything['previous'])
                year = self.read('insights', year='2026')
                self.assertEqual((year['totals']['races'], year['totals']['meetings']), (2, 1))
                self.assertEqual((year['breeds'], year['distances']), ({'warm': 1, 'pony': 1}, {'2': 1, '0': 1}))
                self.assertEqual((year['months'][9], sum(year['weekdays'])), (2, 2))
                self.assertEqual([(t['code'], t['races'], t['meetings']) for t in year['tracks']], [('H', 2, 1)])
                # A running year is compared up to the same day, and a disqualified "winner" has no winning time.
                self.assertEqual((year['previous']['to'], year['previous']['races']), ('2025-10-23', 1))
                self.assertEqual([p['warm'] for p in year['pace']],
                                 [{'seconds': 77.0, 'races': 1}, {'seconds': 75.0, 'races': 1}])

    def test_overview_rejects_bad_years_and_survives_an_empty_archive(self):
        empty = self.read('insights')
        self.assertEqual((empty['totals']['races'], empty['first'], empty['years']), (0, None, []))
        self.seed()
        with self.assertRaises(ValueError):
            self.read('insights', year='20x6')
        with self.assertRaises(LookupError):
            self.read('insights', year='1999')

    def test_expired_cache_rebuilds_only_after_new_data(self):
        self.seed()
        cache = {}
        self.read('insights', cache)

        def expire():
            cache['insights'] = (cache['insights'][0] - insights.REFRESH_SECONDS - 1, *cache['insights'][1:])
            before = cache['insights'][2]
            self.read('insights', cache)
            return cache['insights'][2] is before
        self.assertTrue(expire())
        self.save('runners', [dict(self.runner, horseId='444', placing='1', kilometerTime='1.14.0')], number='10')
        self.assertFalse(expire())
        self.assertEqual(self.read('insights', cache, year='2026')['totals']['races'], 3)

    def test_journey_keeps_order_and_matches_the_leaderboard(self):
        self.seed()
        for storage in self.both_formats():
            with self.subTest(storage):
                data = self.read('journey', role='horse', id=HORSE)
                self.assertEqual([(r['date'], r['number']) for r in data['route']], [(LAST_YEAR, '1'), (DAY, '1')])
                board = self.read('analytics', role='horse', period='all')
                leader = next(r for r in board['rows'] if r['id'] == HORSE)
                for key in ('starts', 'wins', 'podiums', 'money'):
                    self.assertEqual(sum(t[key] for t in data['tracks']), leader[key])
                    self.assertEqual(sum(y[key] for y in data['years']), leader[key])
                driver = self.read('journey', role='driver', id='12')
                self.assertEqual((driver['route'], driver['tracks'][0]['starts']), ([], 3))
                self.assertEqual(self.read('journey', role='trainer', id='999')['tracks'], [])
        for bad in ({'role': 'owner', 'id': '1'}, {'role': 'horse', 'id': '1 OR 1'}):
            with self.assertRaises(ValueError):
                self.read('journey', **bad)

    def test_front_page_shows_next_races_latest_winners_and_leaders(self):
        self.seed()
        for storage in self.both_formats():
            with self.subTest(storage):
                data = self.read('home')
                self.assertEqual([(m['date'], [r['number'] for r in m['races']]) for m in data['meetings']],
                                 [(DAY, ['1', '2', '10'])])
                self.assertEqual([(m['date'], [(r['number'], r['winner']['horseId']) for r in m['races'] if r['winner']])
                                  for m in data['meetings']], [(DAY, [('1', HORSE)])])
                self.assertEqual([[(w['startNumber'], w['horseId']) for w in m['winners']] for m in data['results']],
                                 [[('1', HORSE)], [('1', HORSE)]])
                self.assertEqual([m['date'] for m in data['results']], [DAY, LAST_YEAR])
                self.assertEqual((data['leaders']['driver'][0]['id'], data['leaders']['driver'][0]['wins']), ('12', 1))

    def test_front_page_without_any_races(self):
        data = self.read('home', today='2027-03-01')
        self.assertEqual((data['meetings'], data['results']), ([], []))


class AvatarTests(unittest.TestCase):
    setUp = test_photos.PhotoTests.setUp
    tearDown = test_photos.PhotoTests.tearDown
    importer = test_photos.PhotoTests.importer

    def test_avatars_use_exact_photo_then_coat_and_stay_empty_otherwise(self):
        photo, _ = self.importer()
        with self.db:
            self.db.execute("""INSERT INTO horse_profiles VALUES('456','{"color":"rautias"}',100)""")
        faces = photos.avatars(self.db, {'horse': ['123', '456', '789', None], 'driver': ['123']})
        self.assertEqual(faces, {'horse': {'123': {'photo': photo['url']}, '456': {'coat': 'rautias'}}})


if __name__ == '__main__':
    unittest.main()
