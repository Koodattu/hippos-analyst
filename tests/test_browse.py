import unittest

from hippos_analyst import browse
from hippos_analyst.server import Archive, endpoint
import test_server
from test_server import DAY, HORSE


class BrowseTests(unittest.TestCase):
    setUp = test_server.ArchiveTests.setUp
    tearDown = test_server.ArchiveTests.tearDown
    save = test_server.ArchiveTests.save

    def read(self, path, **params):
        return endpoint(Archive(self.db), '/api/' + path,
                        {key: [str(value)] for key, value in {'today': DAY, **params}.items()})

    def field(self, count=35):
        self.save('runners', [{**self.runner, 'horseId': str(n), 'horseName': f'Hevonen {n:02}',
            'programNumber': str(n), 'driverId': str(n), 'driverName': f'Nimi {n:02}',
            'trainerId': str(n), 'trainerName': f'Nimi {n:02}', 'distance': str(2100+n),
            'placing': str(n), 'kilometerTime': f'{n},5', 'price': str(n*10)} for n in range(1,count+1)])

    def test_directory_sort_and_filter_before_pagination(self):
        self.field()
        first = self.read('directory/horses', sort='name', dir='desc')
        second = self.read('directory/horses', sort='name', dir='desc', offset=30)
        self.assertEqual(first['rows'][0]['id'], '35')
        self.assertEqual(second['rows'][-1]['id'], '1')
        self.assertEqual((first['total'], len(first['rows']), len(second['rows'])), (35,30,5))
        self.assertEqual(self.read('directory/horses', q='HEVONEN 35', offset=30)['offset'], 0)
        self.assertEqual(self.read('directory/horses', q='%')['total'], 0)
        self.assertEqual(self.read('directory/horses', min_age=1)['total'], 0)
        self.assertEqual(self.read('directory/horses', upcoming=1)['total'], 0)

    def test_people_union_joins_roles_by_person_id_but_not_name_groups(self):
        self.field(2)
        self.db.execute("INSERT INTO horse_profiles VALUES('1','{}',100)")
        for role in ('owner','breeder'):
            self.db.execute('INSERT INTO horse_parties VALUES(?,?,?,?)', ('1',role,'Nimi 01','a'*64))
        data = self.read('directory/people', q='nimi 01')
        self.assertEqual(data['total'],3)
        self.assertEqual({(*r['roles'],r['id']) for r in data['rows']},
                         {('driver','trainer','1'),('owner','a'*64),('breeder','a'*64)})
        self.assertEqual(self.read('directory/people',role='owner')['total'],1)
        self.assertIsNone(next(r for r in data['rows'] if r['role']=='owner')['entries'])

    def pair(self):
        """Person 5 drives their own horse, drives for a namesake and trains for driver 6."""
        runner = {**self.runner, 'driverId':'5', 'driverName':'Aino Test', 'trainerId':'5', 'trainerName':'Aino Test'}
        self.save('runners', [{**runner, 'placing':'1'},
            {**runner, 'horseId':'2', 'programNumber':'2', 'placing':'2', 'trainerId':'7'},
            {**runner, 'horseId':'3', 'programNumber':'3', 'placing':'3', 'trainerId':'7'},
            {**runner, 'horseId':'4', 'programNumber':'4', 'placing':'4', 'driverId':'6', 'driverName':'Muu'}])

    def test_one_row_per_person_keeps_totals_per_role_and_never_joins_namesakes(self):
        self.pair()
        rows = {r['id']:r for r in self.read('directory/people', sort='driver_entries', dir='desc')['rows']}
        self.assertEqual(list(rows), ['5','6','7'])
        self.assertEqual((rows['5']['role'], rows['5']['roles']), ('driver', ['driver','trainer']))
        self.assertEqual((rows['5']['driver_entries'], rows['5']['trainer_entries']), (3,2))
        self.assertEqual((rows['7']['name'], rows['7']['roles'], rows['7']['driver_entries']), ('Aino Test', ['trainer'], None))
        self.assertEqual({r['id'] for r in self.read('directory/people', role='trainer')['rows']}, {'5','7'})
        with self.assertRaises(ValueError):
            self.read('directory/people', role='trainer', sort='driver_entries')

    def test_lists_show_career_form_and_the_next_start(self):
        race = {**self.races[0], 'startType':'TOTO', 'status':'2'}
        self.save('races', [race])
        self.pair()
        later = {'date':'2099-01-02', 'startNumber':'4'}
        self.save('calendar', [{**self.meeting, 'date':later['date']}], day=later['date'])
        self.save('races', [{**self.races[0], **later}], day=later['date'])
        self.save('runners', [{**self.runner, **later, 'horseId':'3'}], day=later['date'], number='4')
        horses = self.read('directory/horses', sort='wins', dir='desc')['rows']
        self.assertEqual((horses[0]['id'], horses[0]['starts'], horses[0]['wins'], horses[0]['rate']), (HORSE, 1, 1, 1))
        self.assertEqual([s['data']['placing'] for s in horses[0]['recent']], ['1'])
        self.assertIsNone(horses[0]['next'])
        following = next(h for h in horses if h['id'] == '3')['next']
        self.assertEqual((following['date'], following['track'], following['race_number']), ('2099-01-02', 'H', '4'))
        person = next(r for r in self.read('directory/people')['rows'] if r['id'] == '5')
        self.assertEqual([person[key] for key in ('driver_starts', 'driver_wins', 'trainer_starts', 'trainer_wins')], [3, 1, 2, 1])
        self.assertEqual(self.read('directory/people', role='trainer', sort='wins', dir='desc')['rows'][0]['id'], '5')
        career = self.read('activity', role='driver', id='5')['career']
        self.assertEqual((career['starts'], career['wins'], career['podiums']), (3, 1, 3))

    def test_ponies_show_their_own_races(self):
        self.save('races', [{**self.races[0], 'startType':'PONI', 'eventType':'A_PONIT', 'status':'2'}])
        self.save('runners', [{**self.runner, 'placing':'1', 'price':'100'},
            {**self.runner, 'horseId':'2', 'programNumber':'2', 'placing':'hpl', 'disqualifiedCode':'hpl'},
            {**self.runner, 'horseId':'3', 'programNumber':'3', 'absent':True}])
        rows = {r['id']: r for r in self.read('directory/horses')['rows']}
        shown = lambda identity: [rows[identity][key] for key in ('starts', 'wins', 'rate', 'money')]
        self.assertEqual((shown(HORSE), shown('2')[:3], shown('3')), ([1, 1, 1, 100], [1, 0, 0], [None] * 4))
        self.assertEqual(self.read('activity', role='horse', id=HORSE)['career']['wins'], 1)
        self.assertEqual(self.read('analytics', role='horse')['rows'], [])

    def test_breed_filter_accepts_several_codes(self):
        self.field(3)
        for identity, breed in (('1', 'A'), ('2', 'R'), ('3', 'K')):
            self.db.execute('UPDATE horses SET breed=? WHERE id=?', (breed, identity))
        rows = self.read('directory/horses', breed='A,R', sort='name')['rows']
        self.assertEqual([r['id'] for r in rows], ['1', '2'])

    def test_profile_lists_both_roles_and_the_starts_they_share(self):
        self.pair()
        for role, results in (('driver',3), ('trainer',2)):
            data = self.read('activity', role=role, id='5', period='history')
            self.assertEqual(data['roles'], [{'role':'driver','entries':3}, {'role':'trainer','entries':2}])
            self.assertEqual((data['own_starts'], data['summary']['results']), (1, results))
        self.assertEqual([r['role'] for r in self.read('activity', role='driver', id='6')['roles']], ['driver'])

    def test_dates_distinguish_past_from_future_and_removed_membership(self):
        self.save('runners',[{**self.runner,'driverId':'123','driverName':'Ääni'}])
        data=self.read('directory/people',role='driver',q='ÄÄNI')
        self.assertIsNone(data['rows'][0]['last_date'])
        self.assertEqual(data['rows'][0]['next_date'],DAY)
        self.assertEqual(self.read('directory/people',activity='past')['total'],0)
        self.save('races',[])
        self.assertEqual(self.read('directory/people')['total'],0)
        self.assertEqual(self.read('directory/horses')['rows'][0]['entries'],0)

    def test_removed_race_cannot_change_a_visible_persons_name_or_directory_counts(self):
        entry = dict(self.runner, driverId='41', driverName='A Korpi', driverFirstName='Antti',
                     driverLastName='Korpi', trainerId='41', trainerName='Antti Korpi')
        self.save('runners', [entry])
        self.save('runners', [entry], number='10')
        self.save('runners', [dict(entry, horseId='22', driverFirstName='Ari',
                                   driverName='Ari Korpi', trainerName='Ari Korpi')], number='2')
        self.save('races', self.races[:2])
        rows = self.read('directory/people')['rows']
        self.assertEqual([(r['name'], r['driver_entries'], r['driver_horses'],
                           r['trainer_entries'], r['trainer_horses']) for r in rows], [('Antti Korpi', 2, 1, 2, 1)])
        counts = {r['id']: r['entries'] for r in self.read('directory/horses')['rows']}
        self.assertEqual(counts, {HORSE: 2, '22': 0})

    def test_zero_placing_disqualification_is_a_result_not_an_upcoming_start(self):
        self.save('runners',[{**self.runner,'placing':'0','disqualifiedCode':'hpl','driverId':'123','driverName':'Test'}])
        activity=self.read('activity',role='driver',id='123',period='history')
        self.assertEqual(activity['summary']['results'],1)
        self.assertEqual(activity['summary']['wins'],0)
        self.assertEqual(activity['summary']['upcoming'],0)
        self.assertEqual(activity['rows'][0]['data']['disqualifiedCode'],'hpl')
        horses=self.read('directory/horses')
        self.assertEqual(horses['rows'][0]['last_date'],DAY)
        self.assertIsNone(horses['rows'][0]['next_date'])
        people=self.read('directory/people',role='driver')
        self.assertIsNone(people['rows'][0]['next_date'])
        legacy=Archive(self.db).person('driver','123',DAY)
        self.assertEqual(legacy['summary']['results'],1)
        self.assertEqual(legacy['summary']['upcoming'],0)

    def test_directory_updates_match_backfill_for_replays_corrections_and_removals(self):
        from hippos_analyst import api, directory_index, store
        one = dict(self.runner, driverId='7', driverName='A Korpi', trainerId='7', trainerName='Antti Korpi')
        two = dict(one, horseId='22', programNumber='2', placing='1')
        def snapshot():
            return [tuple(row) for row in self.db.execute(
                'SELECT * FROM directory_activity ORDER BY role,id')]
        def check():
            incremental = snapshot()
            self.db.execute('DELETE FROM directory_activity')
            directory_index.refresh(self.db)
            self.assertEqual(snapshot(), incremental)
        self.save('runners', [one, two])
        self.save('runners', [one], number='10')
        tomorrow = '2026-10-24'
        self.save('calendar', [dict(self.meeting, date=tomorrow)], day=tomorrow)
        self.save('races', [dict(self.races[0], date=tomorrow)], day=tomorrow)
        self.save('runners', [dict(one, date=tomorrow)], day=tomorrow)
        dates = self.read('directory/people', role='driver', today=tomorrow)['rows'][0]
        self.assertEqual((dates['horses'], dates['last_date'], dates['next_date']), (2, DAY, tomorrow))
        check()
        self.save('runners', [one, two])
        check()
        self.save('runners', [dict(two, driverId='9', trainerName='Corrected Name')])
        check()
        self.save('calendar', [])
        self.assertEqual(self.read('directory/people', role='driver')['rows'][0]['entries'], 1)
        self.save('calendar', [self.meeting])
        check()
        self.save('runners', [], number='10')
        check()
        self.db.execute('SAVEPOINT observation')
        before = snapshot()
        path = api.runners_path(DAY, 'H', '1')
        job = self.db.execute('SELECT * FROM jobs WHERE path=?', (path,)).fetchone()
        request = self.db.execute('INSERT INTO requests(path,started_at) VALUES(?,?)', (path,999)).lastrowid
        store.save_response(self.db, job, [], request, 999)
        self.assertNotEqual(snapshot(), before)
        self.db.execute('ROLLBACK TO observation')
        self.assertEqual(snapshot(), before)

    def test_activity_global_numeric_sort_and_stale_page(self):
        self.field()
        # One trainer is associated with all runners; the driver IDs remain distinct.
        self.db.execute("UPDATE entries SET data=json_set(data,'$.trainerId','777')")
        result=self.read('activity',role='trainer',id='777',period='history',sort='placing',dir='desc')
        self.assertEqual(result['rows'][0]['placing'],'35')
        self.assertEqual(result['summary']['entries'],35)
        self.assertEqual(self.read('activity',role='trainer',id='777',period='history',offset=999)['offset'],30)
        horses=self.read('activity',role='trainer',id='777',period='horses',sort='name',dir='desc')
        self.assertEqual(horses['total'],35)
        self.assertEqual(horses['rows'][0]['id'],'35')

    def test_related_horses_count_shared_starts_and_wins(self):
        one = dict(self.runner, driverId='7', driverName='A Korpi', placing='1')
        self.save('runners', [one, dict(one, horseId='22', horseName='Toinen', programNumber='2', placing='4')])
        self.save('runners', [dict(one, startNumber='10', placing='2')], number='10')
        tomorrow = '2026-10-24'
        self.save('calendar', [dict(self.meeting, date=tomorrow)], day=tomorrow)
        self.save('races', [dict(self.races[0], date=tomorrow)], day=tomorrow)
        self.save('runners', [dict(one, date=tomorrow, placing=None)], day=tomorrow)
        data = self.read('activity', role='driver', id='7', period='horses', sort='entries', dir='desc')
        self.assertEqual(data['total'], 2)
        self.assertEqual([[row[key] for key in ('id','entries','wins','last_date','next_date')] for row in data['rows']],
                         [[self.runner['horseId'],3,1,DAY,tomorrow], ['22',1,0,DAY,None]])
        found = self.read('activity', role='driver', id='7', period='horses', q='toin')
        self.assertEqual([row['name'] for row in found['rows']], ['Toinen'])

    def test_legacy_activity_totals_backfill_preserves_results_and_names(self):
        from hippos_analyst import directory_index
        self.save('runners', [dict(self.runner,driverId='7',driverName=' J Korpi '),
                              dict(self.runner,horseId='22',programNumber='2',driverId='7',
                                   driverName='J Korpi',absent=True)])
        expected = self.read('activity',role='driver',id='7')
        legacy = Archive(self.db).person('driver','7',DAY)
        self.assertEqual(legacy['summary'],expected['summary'])
        self.assertEqual(legacy['person']['source_name'],expected['person']['source_name'].strip(' '))
        self.db.execute("UPDATE directory_activity SET stats_at=NULL,wins=NULL,results=NULL")
        self.assertEqual(self.read('activity',role='driver',id='7'),expected)
        self.assertEqual(Archive(self.db).person('driver','7',DAY),legacy)
        directory_index.backfill_activity(self.db)
        self.assertEqual(self.read('activity',role='driver',id='7'),expected)
        self.assertIsNotNone(self.db.execute("SELECT stats_at FROM directory_activity WHERE role='driver' AND id='7'").fetchone()[0])

    def test_preview_is_bounded_and_excludes_selected_day(self):
        self.save('runners',[self.runner])
        for n in range(1,8):
            day=f'2026-10-{n:02}'
            self.save('calendar',[{**self.meeting,'date':day}],day=day)
            self.save('races',[{**self.races[0],'date':day}],day=day)
            self.save('runners',[{**self.runner,'date':day,'placing':'1'}],day=day)
        result=self.read('preview',kind='horse',id=HORSE,before='2026-10-07')
        self.assertEqual(result['starts'],[])
        self.assertEqual(result['pedigree'],{})
        self.assertEqual(len(result['activity']['rows']),5)
        self.assertEqual(result['activity']['rows'][0]['date'],'2026-10-06')
        self.assertTrue(all(r['date']<'2026-10-07' for r in result['activity']['rows']))
        profile=self.read('horse',id=HORSE,section='activity')
        self.assertEqual(profile['starts'],[])

    def test_invalid_filters_and_sorts_are_rejected(self):
        for path,params in [('directory/horses',{'sort':'name; DELETE FROM horses'}),
                            ('directory/horses',{'dir':'sideways'}),
                            ('directory/horses',{'min_age':'-1'}),
                            ('directory/people',{'role':'person'}),
                            ('directory/people',{'activity':'yesterday'}),
                            ('activity',{'role':'owner','id':'1'}),
                            ('preview',{'kind':'unknown','id':'1'})]:
            with self.subTest(path=path,params=params),self.assertRaises(ValueError):
                self.read(path,**params)
        self.assertIsNone(browse.numeric('hyl'))
        self.assertEqual(browse.numeric('14,5a'),14.5)
        self.assertEqual(browse.numeric('1='),1)

    def test_directory_cache_refreshes_with_observations_and_does_not_merge_searches(self):
        self.field(2)
        cache = {}
        params = {'today':DAY}
        self.assertEqual(browse.directory(Archive(self.db,cache),'people',params)['total'],2)
        self.assertEqual(browse.directory(Archive(self.db,cache),'people',{**params,'q':'01'})['total'],1)
        self.save('runners',[{**self.runner,'driverId':'9','driverName':'Uusi'}])
        result = browse.directory(Archive(self.db,cache),'people',params)
        self.assertEqual(result['total'],1)
        self.assertEqual(result['rows'][0]['name'],'Uusi')
        self.assertEqual(browse.directory(Archive(self.db,cache),'people',{**params,'q':'01'})['total'],0)

    def test_finnish_order_and_missing_values_remain_last(self):
        self.save('runners',[{**self.runner,'horseId':str(n),'programNumber':str(n),'horseName':name}
                             for n,name in enumerate(['Ö','Ä','Å','Z'],1)])
        rows = self.read('directory/horses')['rows']
        self.assertEqual([r['name'] for r in rows],['Z','Å','Ä','Ö'])
        self.db.execute("INSERT INTO horse_profiles VALUES('1',?,100)", ('{"birthDate":"2020-01-01","gender":"T"}',))
        for direction in ('asc','desc'):
            rows = self.read('directory/horses',sort='age',dir=direction)['rows']
            self.assertEqual(rows[0]['id'],'1')
            self.assertTrue(all(r['age'] is None for r in rows[1:]))

    def test_completed_today_is_latest_activity_not_an_upcoming_entry(self):
        self.save('runners',[{**self.runner,'placing':'1','driverId':'1','driverName':'Ohjastaja'}])
        for kind in ('horses','people'):
            row=self.read('directory/'+kind)['rows'][0]
            self.assertEqual(row['last_date'],DAY)
            self.assertIsNone(row['next_date'])

    def test_relationship_tables_sort_across_pages(self):
        self.field()
        for n in range(1,36):
            self.db.execute('INSERT INTO horse_profiles VALUES(?,?,?)',(str(n),'{}',n))
            self.db.execute('INSERT INTO horse_parties VALUES(?,?,?,?)',(str(n),'owner','Omistaja','a'*64))
            if n>1:
                self.db.execute('INSERT INTO horse_parents VALUES(?,?,?,?)',(str(n),'sire','1','Hevonen 01'))
        # An opened row can be the first request of a connection.
        opened=self.read('preview',kind='owner',id='a'*64)
        self.assertEqual([h['id'] for h in opened['horses']],['1','2','3','4','5'])
        party=self.read('party',role='owner',id='a'*64,sort='name',dir='desc')
        self.assertEqual(party['horses'][0]['id'],'35')
        party=self.read('party',role='owner',id='a'*64,sort='observed',dir='asc',offset=30)
        self.assertEqual(party['horses'][0]['id'],'31')
        children=self.read('horse',id='1',section='family',sort='name',dir='desc',offspring_offset=30)['offspring']
        self.assertEqual((children['total'],children['horses'][-1]['id']),(34,'2'))


if __name__ == '__main__':
    unittest.main()
