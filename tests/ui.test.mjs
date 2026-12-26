import { entity, formChips, forecastChanges } from '../hippos_analyst/web/ui.mjs';
import { coverageReport, predictionReport, study, liveComparison } from '../hippos_analyst/web/reports.mjs';
import { loadSaved, toggleSaved, loadPeople, togglePerson, followedQuery } from '../hippos_analyst/web/saved.mjs';
import { personReference, personReturnRoute, returnContext, sameView } from '../hippos_analyst/web/model.mjs';
import { showRaceDistance, podiumPlace, compareFollowed, raceState, byStartTime } from '../hippos_analyst/web/model.mjs';
import test from 'node:test';
import assert from 'node:assert/strict';
import { coverageState, hasResult, isWinner, historyStats, resultText, kilometerTime, splitStarts, orderEntries, localDay, addDays, route, parseRoute, dateRange, escapeHtml, calendarSelection, calendarParams, calendarPage, raceOrder, withRaceOrder, horseReturnRoute } from '../hippos_analyst/web/model.mjs';

test('historical study shows unmatched cohorts without inventing market rates', () => {
  const stats = {hits:3,n:8,model_hits:0,market_hits:0,matched:0};
  const simulation = {...stats,blocks:[{first:'2020',last:'2021',cutoff:'2019',scored:8}],
    warmup:500,last_block:stats,groups:{track:{A:stats},year:{2020:stats}}};
  const data = {simulation,versions:[{id:'one',train:{start:2019,end:2021,races:508,runners:2200}}],
    training:{since:'2021',races:66,target:500}};
  const html = study(data,'track',{A:'<bad>'},String);
  assert.match(html,/&lt;bad&gt;/);
  assert.match(html,/37,5/);
  assert.match(html,/66 \/ 500/);
  assert.doesNotMatch(html,/NaN|undefined|Infinity|<bad>/);
  assert.match(study(data,'constructor',{},String),/study=year" aria-current/);
});

test('expanded live comparison uses the common cohort and retains earlier paired totals', () => {
  const paired = {races:10,neural:3,cat:1,market:4,saved:12};
  const html = liveComparison({...paired,expanded:{races:4,neural:3,cat5:2,cat:0,market:1,saved:6}});
  assert.match(html,/CatBoost V5.*50\s*%.*2 \/ 4/s);
  assert.match(html,/CatBoost V4.*0 \/ 4/s);
  assert.match(html,/Voittajasuosikki.*1 \/ 4/s);
  assert.match(html,/<details>.*3 \/ 10/s);
  assert.doesNotMatch(liveComparison({...paired,expanded:{races:0,saved:1}}),/NaN|undefined|Infinity/);
});

test('V5 ordering is independent of V4 and puts scratches last', () => {
  const entries = [1,2,3].map(n=>({programNumber:n,horseId:n,absent:n===3}));
  const model = ps=>({status:'ready',runners:ps.map((probability,i)=>({probability,horse_id:String(i+1),number:String(i+1)}))});
  const prediction = {...model([.8,.2,0]),cat5:model([.1,.3,.6])};
  const order = sort=>orderEntries(entries,{sort,dir:'desc'},{},null,prediction).map(r=>r.programNumber);
  assert.deepEqual(order('cat5'),[2,1,3]);
  assert.deepEqual(order('prediction'),[1,2,3]);
});

test('archive comparison separates all fields from three-way comparisons with complete odds', () => {
  const stats = {n:10,hits:3,net_hits:5,matched:8,net_model_hits:3,model_hits:2,market_hits:4};
  const blocks = [{first:'2020',last:'2021',cutoff:'2019',scored:10}];
  const simulation = {...stats,blocks,net_blocks:blocks,warmup:500,last_block:stats,net_interval:[-.2,-.1],
    net_model_loss:13,model_loss:15,market_loss:12,groups:{interval:[-.3,-.2],year:{2020:stats}}};
  const html = study({simulation,versions:[{id:'one',train:{start:2019,end:2021,races:510,runners:2200}}]},
    'year',{},String);
  assert.match(html,/Neuroverkko.*37,5.*3 \/ 8/s);
  assert.match(html,/CatBoost.*25.*2 \/ 8/s);
  assert.match(html,/Voittajasuosikki.*50.*4 \/ 8/s);
  assert.match(html,/5 \/ 10/);
  assert.doesNotMatch(html,/NaN|undefined|Infinity|Ennen lähtöä tallennettu ennuste/);
  Object.assign(stats,{v5_hits:4,v5_model_hits:3});
  const expanded = study({simulation:{...simulation,...stats,v5_blocks:blocks,v5_interval:[-.3,.2],v5_model_loss:14},
    versions:[{id:'one',train:{start:2019,end:2021,races:510,runners:2200}}]},'year',{},String);
  assert.match(expanded,/CatBoost V5.*37,5.*3 \/ 8/s);
  assert.match(expanded,/CatBoost V5.*4 \/ 10/s);
  assert.doesNotMatch(expanded,/NaN|undefined|Infinity/);
});

test('podium badges identify actual top-three finishes, including ties, but never scratches or result codes', () => {
  for (const place of [1,2,3]) {
    assert.equal(podiumPlace({placing:place}),place);
    assert.equal(podiumPlace({placing:`${place}=`}),place);
    assert.equal(podiumPlace({placing:place,absent:true}),null);
    assert.equal(podiumPlace({placing:place,disqualifiedCode:'hyl'}),null);
  }
  for (const placing of [undefined,null,'',0,4,12,101,106,'hpl','2a','3?']) {
    assert.equal(podiumPlace({placing}),null);
  }
});

test('race distance stays visible for handicaps, differing fields and incomplete distance data', () => {
  const group = {start_form:'RYHMALAHTO',distance:'2140'};
  const uniform = [{distance:'2140'},{distance:2140}];
  assert.equal(showRaceDistance(group,uniform),false);
  assert.equal(showRaceDistance({...group,start_form:'TASOITUSAJO'},uniform),true);
  assert.equal(showRaceDistance(group,[...uniform,{distance:'2180'}]),true);
  assert.equal(showRaceDistance(group,[...uniform,{distance:'2120',absent:true}]),true);
  assert.equal(showRaceDistance(group,[{distance:'2160'},{distance:'2160'}]),true);
  for (const distance of [undefined,null,'',0,'unknown']) {
    assert.equal(showRaceDistance(group,[{distance}]),true);
    assert.equal(showRaceDistance({...group,distance},uniform),true);
  }
  assert.equal(showRaceDistance(group,[]),true);
});

test('source disqualifications and retirement display without inventing placings', () => {
  assert.equal(resultText({placing:'106',disqualifiedCode:'hlo'},'placing'),'hlo6');
  assert.equal(resultText({placing:'106'},'placing'),'[106]');
  assert.equal(resultText({placing:'0',disqualifiedCode:'hll'},'placing'),'hll');
  assert.equal(resultText({placing:'0',disqualifiedCode:'K'},'placing'),'k');
  assert.equal(resultText({placing:'0',disqualifiedCode:'new-code'},'placing'),'new-code');
  assert.equal(isWinner({placing:'1',disqualifiedCode:'hyl'}),false);
  assert.equal(hasResult({placing:'0',disqualifiedCode:'hll'}),true);
  assert.equal(hasResult({placing:'0',disqualifiedCode:null}),false);
  const rows=[{horseId:'1',placing:'106',disqualifiedCode:'hlo'},{horseId:'2',placing:'2'},{horseId:'3',placing:'0',disqualifiedCode:'k'}];
  assert.equal(orderEntries(rows,'result')[0].horseId,'2');
});

test('prediction results preserve filters and page when returning from a race or horse', () => {
  const results = route('predictions',{from:'2026-10-12',to:'2026-11-09',mode:'backtest',offset:'30'});
  assert.deepEqual(horseReturnRoute(results),parseRoute(results));
  const race = calendarRaceRoute({date:'2026-11-09',track:'L',number:'3',returnTo:results});
  assert.deepEqual(horseReturnRoute(parseRoute(race).params.returnTo),parseRoute(results));
  assert.equal(sameView(parseRoute(results),parseRoute(route('predictions',{mode:'forecast'}))),true);
});

test('track navigation preserves directory search and meeting history while changing venues resets the view', () => {
  const directory = route('tracks', {q:'Äimä',offset:'30'});
  const profile = route('track', {id:'hippos-O',period:'history',offset:'30',returnTo:directory});
  assert.deepEqual(horseReturnRoute(directory),parseRoute(directory));
  assert.deepEqual(horseReturnRoute(profile),parseRoute(profile));
  assert.equal(sameView(parseRoute(profile),parseRoute(route('track',{id:'hippos-O',period:'upcoming'}))),true);
  assert.equal(sameView(parseRoute(profile),parseRoute(route('track',{id:'hippos-H'}))),false);
  const race = calendarRaceRoute({date:'2026-10-25',track:'O',number:'1',returnTo:profile});
  assert.deepEqual(horseReturnRoute(parseRoute(race).params.returnTo),parseRoute(profile));
});

test('selection, filtering and paging preserve the view; opening another entity does not', () => {
  const same = (a,b) => sameView(parseRoute(a),parseRoute(b));
  assert.equal(same('#/calendar?day=2026-10-25&course=KU&number=1', '#/calendar?day=2026-10-24&course=P&number=21'),true);
  assert.equal(same('#/calendar', '#/calendar?from=2026-09-01&to=2026-09-30'),true);
  assert.equal(same('#/race?date=2026-10-25&track=KU&number=1', '#/race?date=2026-10-25&track=KU&number=21'),true);
  assert.equal(same('#/race?date=2026-10-25&track=KU', '#/race?date=2026-10-24&track=P'),false);
  assert.equal(same('#/people?role=driver', '#/people?role=trainer&q=Korpi&offset=30'),true);
  assert.equal(same('#/person?role=trainer&id=123', '#/person?role=trainer&id=123&period=history&offset=30'),true);
  assert.equal(same('#/person?role=trainer&id=123', '#/person?role=driver&id=123'),true);
  assert.equal(same('#/person?role=trainer&id=123', '#/person?role=trainer&id=124'),false);
  assert.equal(same('#/horse?id=123', '#/horse?id=456'),false);
  assert.equal(same('#/horse?id=123', '#/horse?id=123&offspring_offset=30'),true);
  assert.equal(same('#/party?role=owner&id=abc', '#/party?role=breeder&id=abc'),false);
  assert.equal(same('#/horses?q=Combo', '#/horses?q=Combo&offset=30'),true);
  assert.equal(sameView(undefined,parseRoute('#/calendar')),false);
  assert.equal(same('#/horses', '#/calendar'),false);
});

test('people use role and exact string ID, never a name-based match', () => {
  const entry = {driverId:'8422289643061284860',driverName:'Nimi',trainerName:'Nimi'};
  assert.deepEqual(personReference(entry, 'driver'), {role:'driver',id:entry.driverId});
  assert.equal(personReference(entry, 'trainer'), null);
  assert.equal(personReference({driverId:'0'}, 'driver'), null);
  assert.equal(personReference({ownerId:'123'}, 'owner'), null);
});

test('people, horse and race navigation retain search, role, period and page', () => {
  const list = route('people', {role:'trainer', q:'Ääni', offset:'30'});
  assert.deepEqual(personReturnRoute(list, 'trainer'), parseRoute(list));
  const profile = route('person', {role:'trainer',id:'123',period:'history',offset:'30',returnTo:list});
  assert.deepEqual(horseReturnRoute(profile), parseRoute(profile));
  assert.deepEqual(personReturnRoute(profile, 'driver'), parseRoute(profile));
  for (const invalid of ['https://example.com', 'javascript:alert(1)', '#/unknown', undefined]) {
    assert.deepEqual(personReturnRoute(invalid, 'driver'), {name:'people',params:{role:'driver'}});
  }
});

test('horse upcoming entries stay separate from past form and missing times stay missing', () => {
  const starts = [
    {date:'2026-10-24', data:{placing:'0',shortKilometerTime:'0'}},
    {date:'2026-10-22', data:{placing:'0'}},
    {date:'2026-10-22', data:{placing:'1=',shortKilometerTime:'16,4a'}},
    {date:'2026-10-21', data:{placing:'0',kilometerTime:'0'}},
  ];
  const groups = splitStarts(starts, '2026-10-22');
  assert.deepEqual(groups.upcoming, [starts[1], starts[0]]);
  assert.deepEqual(groups.history, [starts[2], starts[3]]);
  assert.deepEqual(historyStats(groups.history), {starts:2,results:1,wins:1});
  assert.equal(kilometerTime(starts[0].data), '—');
  assert.equal(kilometerTime(starts[2].data), '16,4a');
  assert.equal(kilometerTime({placing:'1',absent:true,kilometerTime:'17,2'}), '—');
});

test('calendar pages retain filters and sort, reset race selection, and survive reload', () => {
  const params = {range:'all', track:'H', order:'result', day:'2026-10-22', course:'H', number:'1'};
  const range = {from:'2025-01-01', to:'2026-10-29'};
  const next = calendarPage(params, range, 30);
  assert.deepEqual(next, {...range, track:'H', offset:'30', order:'result'});
  const restored = parseRoute(route('calendar', next)).params;
  assert.deepEqual(restored, next);
  assert.equal(calendarParams(restored, {date:'2025-03-01',track:'H'}, '2').offset, '30');
  assert.deepEqual(calendarPage(restored, range, 0), {...range,track:'H',offset:'0',order:'result'});
  assert.deepEqual(calendarPage({...params,sort:'name',dir:'desc'},range,30), {...next,sort:'name',dir:'desc'});
});

test('result-order URL preserves selected race and filters through a reload', () => {
  const params = { from: '2026-10-21', to: '2026-10-28', track: 'H', day: '2026-10-21', course: 'H', number: '3' };
  const restored = parseRoute(withRaceOrder(route('calendar', params), 'result'));
  assert.deepEqual(restored, { name: 'calendar', params: { ...params, order: 'result' } });
  const entries = [{programNumber:'1', placing:'9'}, {programNumber:'6', placing:'1'}];
  assert.equal(orderEntries(entries, raceOrder(restored.params))[0].programNumber, '6');
  assert.equal(raceOrder(parseRoute(withRaceOrder(route('race', {date:params.day,track:'H',number:'3'}), 'program')).params), 'program');
  assert.equal(raceOrder({order:'invalid'}), 'program');
});

test('horse return route restores Finnish search and page without allowing external destinations', () => {
  const origin = route('horses', { q:'Ääni & ääni', offset:'30' });
  const profile = parseRoute(route('horse', { id:'7616196635396808820', returnTo:origin }));
  assert.deepEqual(horseReturnRoute(profile.params.returnTo), { name:'horses', params:{q:'Ääni & ääni',offset:'30'} });
  const people = route('people',{q:'Korpi',role:'trainer',offset:'30',sort:'name',dir:'desc'});
  assert.deepEqual(horseReturnRoute(people),parseRoute(people));
  for (const invalid of [undefined, 'https://example.com', 'javascript:alert(1)', '//example.com', '#/unknown?id=1']) {
    assert.deepEqual(horseReturnRoute(invalid), {name:'horses',params:{}});
  }
});

test('pedigree and owner horse links preserve internal return context', () => {
  for (const origin of [route('horse',{id:'123',offspring_offset:'30'}), route('party',{role:'owner',id:'a'.repeat(64),offset:'30'})]) {
    assert.deepEqual(horseReturnRoute(origin), parseRoute(origin));
    assert.deepEqual(personReturnRoute(origin,'trainer'),parseRoute(origin));
  }
});

test('repeated family navigation bounds nested return URLs without losing the immediate page', () => {
  let previous = route('people',{role:'owner',q:'Ääni',offset:'30'});
  for (let n=0;n<50;n++) {
    const current = route('horse',{id:String(n),offspring_offset:'30',returnTo:returnContext(previous)});
    assert.equal(parseRoute(parseRoute(current).params.returnTo).name,parseRoute(previous).name);
    assert.ok(current.length<2000);
    previous=current;
  }
  const origin = route('party',{id:'a'.repeat(64),role:'owner',offset:'30'});
  assert.equal(returnContext(origin),origin);
});

test('calendar and race origins stay available from a horse profile', () => {
  for (const name of ['calendar', 'race']) {
    const origin = route(name, {date:'2026-10-22',track:'F',number:'1',order:'result'});
    assert.deepEqual(horseReturnRoute(origin), parseRoute(origin));
  }
});

test('upcoming zeros, missing placements and scratches are not results', () => {
  for (const entry of [{}, { placing: '0', price: '0' }, { placing: '' }, { placing: '1', absent: true }]) {
    assert.equal(hasResult(entry), false);
    assert.equal(isWinner(entry), false);
    assert.equal(resultText(entry, 'price'), '—');
  }
  assert.equal(hasResult({ placing: 'hll' }), true);
  assert.equal(resultText({ placing: '2', price: '0' }, 'price'), '0');
});

test('ties count as first places; source codes never become wins', () => {
  assert.equal(isWinner({ placing: '1=' }), true);
  assert.equal(isWinner({ placing: '1' }), true);
  for (const placing of ['10', '101', 'hll', '1a']) assert.equal(isWinner({ placing }), false);
  assert.deepEqual(historyStats([{ data: { placing: '1=' } }, { data: { placing: '0' } }, { data: { placing: '2' } }, { data: { placing: '1', absent: true } }]), { starts: 4, results: 2, wins: 1 });
});

test('result sorting keeps ties stable and puts unknown results and scratches last', () => {
  const entries = [{ programNumber: '10', placing: '0' }, { programNumber: '4', placing: '2' },
    { programNumber: '7', placing: '1=' }, { programNumber: '3', placing: '1=' },
    { programNumber: '8', placing: '1', absent: true }];
  assert.deepEqual(orderEntries(entries, 'result').map(e => e.programNumber), ['3', '7', '4', '8', '10']);
  assert.deepEqual(orderEntries(entries, 'program').map(e => e.programNumber), ['3', '4', '7', '8', '10']);
  assert.equal(entries[0].programNumber, '10');
});

test('horses that ran without a placing come before those that never started', () => {
  const entries = [{programNumber:'1',absent:true},{programNumber:'2',placing:'0',disqualifiedCode:'hpl'},{programNumber:'3',placing:'1'}];
  assert.deepEqual(orderEntries(entries,{sort:'placing',dir:'asc'}).map(e=>e.programNumber),['3','2','1']);
});

test('a race is over only when it has results, and one past its time waits for them', () => {
  const race = (plannedTime,has_results=false) => ({has_results,data:{plannedTime}});
  const state = (r,date='2026-12-26') => raceState(r,date,'2026-12-26','15:35');
  assert.equal(state(race('16:00',true)),'finished');
  assert.equal(state(race('15:29')),'waiting');
  assert.equal(state(race('15:51')),'upcoming');
  assert.equal(state(race(null)),'upcoming');
  assert.equal(state(race('13:00'),'2026-12-27'),'upcoming');
  assert.equal(state(race('13:00'),'2026-12-25'),'missing');
});

test('races stand in the order they are run, those without a time last', () => {
  const races = [['1','13:00'],['2',undefined],['31','12:00']].map(([number,plannedTime])=>({number,data:{plannedTime}}));
  assert.deepEqual(byStartTime(races).map(r=>r.number),['31','1','2']);
  assert.equal(races[0].number,'1');
});

test('Helsinki calendar dates stay correct around midnight and DST', () => {
  assert.equal(localDay(new Date('2026-10-24T21:30:00Z')), '2026-10-25');
  assert.equal(localDay(new Date('2026-10-25T21:30:00Z')), '2026-10-25');
  assert.equal(localDay(new Date('2026-10-25T22:30:00Z')), '2026-10-26');
  assert.equal(addDays('2026-10-25', 1), '2026-10-26');
  assert.deepEqual(dateRange({ range: 'all' }, { first_date: '2025-10-22', last_date: '2026-10-23' }, '2026-10-22'), { from: '2025-10-22', to: '2026-10-23' });
});

test('URL state preserves long horse IDs and Finnish search text', () => {
  assert.deepEqual(parseRoute(route('horse', { id: '7616196635396808820' })), { name: 'horse', params: { id: '7616196635396808820' } });
  assert.deepEqual(parseRoute(route('horses', { q: 'Ääni & ääni' })).params, { q: 'Ääni & ääni' });
});

test('source text is escaped before rendering as HTML or attributes', () => {
  assert.equal(escapeHtml('<img src=x onerror="alert(1)"> &'), '&lt;img src=x onerror=&quot;alert(1)&quot;&gt; &amp;');
  assert.equal(escapeHtml("'"), '&#39;');
});

test('calendar opens today automatically, then the nearest upcoming or latest past meeting', () => {
  const meetings = ['2026-10-21', '2026-10-22', '2026-10-25'].map(date => ({ date, track: 'H', races: [{ number: '1' }] }));
  assert.equal(calendarSelection(meetings, {}, '2026-10-22').meeting.date, '2026-10-22');
  assert.equal(calendarSelection(meetings, {}, '2026-10-23').meeting.date, '2026-10-25');
  assert.equal(calendarSelection(meetings, {}, '2026-10-30').meeting.date, '2026-10-25');
  assert.equal(calendarSelection([], {}, '2026-10-22'), null);
});

test('direct race selection stays inside the filtered meetings and handles missing fields', () => {
  const meetings = [{ date: '2026-10-22', track: 'H', races: [{ number: '1' }, { number: '10' }] },
    { date: '2026-10-22', track: 'LA', races: [] }];
  assert.equal(calendarSelection(meetings, { day: '2026-10-22', course: 'H', number: '10' }, '2026-10-22').number, '10');
  assert.equal(calendarSelection(meetings, { day: '2026-10-22', course: 'H', number: '99' }, '2026-10-22').number, '1');
  assert.equal(calendarSelection(meetings, { day: '2026-10-22', course: 'LA' }, '2026-10-22').number, undefined);
  assert.equal(calendarSelection(meetings.slice(1), { day: '2026-10-22', course: 'H', number: '10' }, '2026-10-22').meeting.track, 'LA');
});

test('switching meetings and races preserves the calendar filters and string numbers', () => {
  const filters = { range: 'all', track: 'H', from: '2026-10-01', to: '2026-10-31', number: '3' };
  const params = calendarParams(filters, { date: '2026-10-22', track: 'H' }, '10');
  assert.deepEqual(params, { ...filters, day: '2026-10-22', course: 'H', number: '10' });
  assert.equal(filters.number, '3');
  assert.equal('number' in calendarParams(params, { date: '2026-10-23', track: 'H' }), false);
});


test('saved horse IDs persist, deduplicate, reject corrupt data and preserve state on write failure', () => {
  let value = null;
  const storage = { getItem: () => value, setItem: (key, next) => { value = next; } };
  assert.deepEqual(loadSaved(storage), { ids: [], error: false });
  assert.deepEqual(toggleSaved(storage, '7616196635396808820'), ['7616196635396808820']);
  assert.deepEqual(loadSaved(storage).ids, ['7616196635396808820']);
  assert.deepEqual(toggleSaved(storage, '7616196635396808820'), []);
  value = '["123","123",12]';
  assert.equal(loadSaved(storage).error, true);
  value = '["123","123"]';
  assert.deepEqual(loadSaved(storage).ids, ['123']);
  storage.setItem = () => { throw Error('quota'); };
  assert.throws(() => toggleSaved(storage, '456'));
  assert.deepEqual(loadSaved(storage).ids, ['123']);
  value = JSON.stringify(Array.from({length:100}, (_, i) => String(i)));
  assert.throws(() => toggleSaved(storage, '101'), /limit/);
});

test('following a person covers both roles while name groups stay apart', () => {
  const records = new Map([['hippos.saved-horses.v1', '["42"]']]);
  const storage = {getItem: key => records.get(key), setItem: (key, value) => records.set(key, value)};
  const driver = {id:'42', role:'driver', name:'A. Test'};
  const trainer = {...driver, role:'trainer'};
  const owner = {id:'a'.repeat(64), role:'owner', name:'Test Stable'};
  const breeder = {...owner, role:'breeder'};
  for (const profile of [driver, owner, breeder]) togglePerson(storage, profile);
  assert.deepEqual(loadPeople(storage).items, [driver, owner, breeder]);
  togglePerson(storage, {...trainer, name:'Updated name'});
  assert.deepEqual(loadPeople(storage).items, [owner, breeder]);
  assert.deepEqual(loadSaved(storage).ids, ['42']);
  assert.throws(() => togglePerson(storage, {...driver, role:'unknown'}));
  assert.deepEqual(loadPeople(storage).items, [owner, breeder]);
});

test('a list saved before roles were joined still opens and can be cleared', () => {
  const both = ['driver','trainer'].map(role => ({role,id:'42',name:'A. Test'}));
  const other = {role:'trainer',id:'43',name:'A. Test'};
  const records = new Map([['hippos.saved-people.v1', JSON.stringify([...both, other])]]);
  const storage = {getItem: key => records.get(key), setItem: (key, value) => records.set(key, value)};
  const saved = loadPeople(storage).items;
  assert.equal(String(followedQuery('2026-10-23',['7'],saved)),'today=2026-10-23&horse=7&person=42&person=43');
  assert.equal(String(followedQuery('2026-10-23',[],[{role:'owner',id:'a',name:''}])),'today=2026-10-23&owner=a');
  assert.deepEqual(togglePerson(storage, both[1]), [other]);
});


test('archive distinguishes near-complete coverage from full coverage and paused collection from queued work', () => {
  const data = {days:10,span:10,meetings:1,lists:1,races:100000,fields:99998,results:0,
    profiles:0,horses:0,years:[],entries:0,roles:{},photos:0,tracks:1,eligible:0,
    gaps:[{first:'2026-12-08',last:'2026-12-15'}],
    pending:{calendar:7},refreshes:1,isolated:[],successes_day:40,new_days_week:100};
  const report = coverageReport(data,{},String);
  assert.match(report,/99,998/);
  assert.match(report,/Puuttuu 2/);
  assert.match(report,/<dt>Päiväkalenterit<\/dt><dd>7<\/dd>/);
  assert.match(report,/2026-12-08–2026-12-15/);
  assert.doesNotMatch(report,/keskeytetty/);
  assert.doesNotMatch(report,/NaN|Infinity|undefined/);
  const stopped = coverageReport({...data,paused:true},{},String);
  assert.match(stopped,/keskeytetty/);
});

test('missing odds leave the overall hit rate visible without inventing a comparison', () => {
  const report = predictionReport({model_id:'v1',inventory:{},excluded:{no_prediction:1},
    summary:{saved:2,eligible:3,unscored:1,hits:1,evaluated:2,ranks:[1,1,0,0],comparison:{races:0}}},String);
  assert.match(report,/50\s*%/);
  assert.match(report,/kaikkien startanneiden kertoimia/);
  assert.doesNotMatch(report,/prosenttiyksikköä|NaN|Infinity|undefined/);
});

test('coverage never calls an empty race list a collected field', () => {
  const day = { fetched_at: 100, meetings: 1, races: 0, fields: 0, missing_lists: 0 };
  assert.equal(coverageState({...day, fetched_at:null}), 'notCollected');
  assert.equal(coverageState({...day, meetings:0}), 'emptyCalendar');
  assert.equal(coverageState({...day, missing_lists:1}), 'partialCollection');
  assert.equal(coverageState(day), 'emptyRaceLists');
  assert.equal(coverageState({...day, races:2, fields:1}), 'partialCollection');
  assert.equal(coverageState({...day, races:2, fields:2}), 'completeCollection');
});

import { quotedOdds, runnerMarket, equipmentCodes } from '../hippos_analyst/web/model.mjs';

test('odds distinguish missing quotes, source units and matched identities', () => {
  for (const value of [null, undefined, '', '-', 0, '0', true, 'NaN', -1, Infinity]) assert.equal(quotedOdds(value),null);
  assert.equal(quotedOdds('2.98'),2.98);
  assert.equal(quotedOdds(1),1);
  const entry={horseId:'1234567890123456789',programNumber:'7',winOdds:'2.98',absent:false};
  const toto={match_status:'matched',runners:[{horse_id:entry.horseId,startNumber:'7',scratched:false}],observations:[
    {observed_at:100,phase:'before_scheduled_start',data:{updated:90,odds:[{number:'7',horse_id:entry.horseId,probable:1009}]}}
  ]};
  assert.equal(runnerMarket(entry,toto).value,10.09);
  assert.equal(runnerMarket(entry,toto).source,'Veikkaus');
  assert.equal(runnerMarket(entry,toto).history[0].observedAt,100);
  toto.observations[0].data.odds[0].probable=0;
  assert.equal(runnerMarket(entry,toto).value,null); // Never silently fall back to stale Hippos odds.
  toto.observations[0].data.odds[0].probable=null; // Normalized omitted quote for a scratched runner.
  toto.runners[0].scratched=true;
  assert.equal(runnerMarket(entry,toto).value,null);
  assert.equal(runnerMarket(entry,toto).source,'Veikkaus');
  toto.match_status='unmatched';
  assert.equal(runnerMarket(entry,toto).source,'Hippos');
  assert.equal(runnerMarket(entry,toto).value,2.98);
  assert.equal(runnerMarket({...entry,absent:true},null).value,null);
  toto.match_status='matched';toto.runners[0].horse_id='other';
  assert.equal(runnerMarket(entry,toto).source,'Hippos');
});

test('equipment preserves unknown codes instead of claiming no shoes or no sulky', () => {
  assert.deepEqual(equipmentCodes({shoesFront:'K',shoesBack:'E',americanSulkyKEX:'K'}),{front:true,rear:false,american:true});
  assert.deepEqual(equipmentCodes({shoesFront:'X',shoesBack:null,americanSulkyKEX:'new'}),{front:null,rear:null,american:null});
});
import { nextSort, numericValue, calendarRaceRoute } from '../hippos_analyst/web/model.mjs';

test('headers cycle ascending, descending, default and switching columns restarts ascending', () => {
  const asc=nextSort({},'name');
  assert.deepEqual(asc,{sort:'name',dir:'asc'});
  const desc=nextSort(asc,'name');
  assert.deepEqual(desc,{sort:'name',dir:'desc'});
  assert.deepEqual(nextSort(desc,'name'),{sort:'',dir:''});
  assert.deepEqual(nextSort(desc,'placing'),{sort:'placing',dir:'asc'});
  assert.deepEqual(nextSort({},'wins'),{sort:'wins',dir:'desc'});
  assert.deepEqual(nextSort({sort:'wins',dir:'desc'},'wins'),{sort:'wins',dir:'asc'});
  assert.deepEqual(nextSort({sort:'wins',dir:'asc'},'wins'),{sort:'',dir:''});
});

test('table sorting uses numbers, preserves ties and leaves missing values last in both directions', () => {
  const entries=[{horseId:'a',programNumber:'1',horseName:'Öinen',placing:'0',price:'0'},
    {horseId:'b',programNumber:'2',horseName:'Ääni',placing:'2',price:'100',shortKilometerTime:'14,5a'},
    {horseId:'c',programNumber:'3',horseName:'Aamu',placing:'1=',price:'20',shortKilometerTime:'9,9'},
    {horseId:'d',programNumber:'4',horseName:'Aamu',placing:'1',price:'20',shortKilometerTime:'hyl'}];
  const ids=(sort,dir='asc')=>orderEntries(entries,{sort,dir}).map(r=>r.horseId);
  assert.deepEqual(ids('prize'),['c','d','b','a']);
  assert.deepEqual(ids('prize','desc'),['b','c','d','a']);
  assert.deepEqual(ids('time'),['c','b','a','d']);
  assert.deepEqual(ids('name'),['c','d','b','a']);
  assert.equal(numericValue('14,5a'),14.5);
  assert.equal(numericValue('hyl'),null);
  assert.deepEqual(entries.map(r=>r.horseId),['a','b','c','d']);
});

test('race links open the calendar selection and retain the originating profile', () => {
  const target=parseRoute(calendarRaceRoute({date:'2026-10-25',track:'KU',number:'21',returnTo:'#/person?role=driver&id=123',sort:'placing',dir:'desc'}));
  assert.equal(target.name,'calendar');
  assert.equal(target.params.day,'2026-10-25');
  assert.equal(target.params.from,target.params.to);
  assert.equal(target.params.course,'KU');
  assert.equal(target.params.number,'21');
  assert.equal(target.params.returnTo,'#/person?role=driver&id=123');
  assert.equal(target.params.sort,'placing');
});


test('prediction identity, scratches, unavailable states and probability sorting', async () => {
  const { runnerPrediction } = await import('../hippos_analyst/web/model.mjs');
  const entries = [{horseId:'1',programNumber:'1'}, {horseId:'2',programNumber:'2'}, {horseId:'3',programNumber:'3',absent:true}];
  const prediction = {status:'ready',runners:[{horse_id:'1',number:'1',probability:.2},{horse_id:'2',number:'2',probability:.8}]};
  assert.equal(runnerPrediction(entries[0],prediction).probability,.2);
  assert.equal(runnerPrediction({...entries[0],horseId:'wrong'},prediction),null);
  assert.equal(runnerPrediction(entries[2],prediction),null);
  assert.equal(runnerPrediction(entries[0],{...prediction,status:'changed_field'}),null);
  assert.deepEqual(orderEntries(entries,{sort:'prediction',dir:'desc'},{},null,prediction).map(e=>e.horseId),['2','1','3']);
  prediction.neural = {status:'ready',runners:prediction.runners.map(r=>({...r,probability:1-r.probability}))};
  assert.deepEqual(orderEntries(entries,{sort:'neural',dir:'desc'},{},null,prediction).map(e=>e.horseId),['1','2','3']);
});

test('changed live forecasts keep original chances only for the same horse and number', async () => {
  const { runnerPrediction } = await import('../hippos_analyst/web/model.mjs');
  const first = {horseId:'11',programNumber:'1',absent:true};
  const second = {horseId:'22',programNumber:'2'};
  const saved = {status:'changed_field',mode:'neural',changes:[['withdrawn','1']],
    runners:[{horse_id:'11',number:'1',probability:.7},{horse_id:'22',number:'2',probability:.3}]};
  assert.equal(runnerPrediction(first,saved)?.probability,.7);
  assert.equal(runnerPrediction(second,saved)?.probability,.3);
  assert.equal(runnerPrediction({...second,horseId:'33'},saved),null);
  assert.equal(runnerPrediction({...second,programNumber:'3'},saved),null);
  assert.equal(runnerPrediction(second,{...saved,mode:'backtest'}),null);
  assert.deepEqual(orderEntries([second,first],{sort:'neural',dir:'desc'},{},null,{neural:saved}),[first,second]);
});

test('racecard identifies only affected models and explains shared changes once', () => {
  const normal = ['CatBoost V4',{status:'ready'}];
  const changed = {status:'changed_field',changes:[['driver','15']]};
  assert.equal(forecastChanges([normal]),'');
  const mixed = forecastChanges([normal,['Neuroverkko',changed]]);
  assert.match(mixed,/Neuroverkko:\n.*15.*ohjastaja/);
  assert.doesNotMatch(mixed,/CatBoost/);
  const shared = forecastChanges([['Neuroverkko',changed],['CatBoost V5',changed]]);
  assert.equal(shared.match(/ohjastaja/g).length,1);
  assert.doesNotMatch(shared,/Neuroverkko|CatBoost/);
  assert.match(forecastChanges([['Neuroverkko',{status:'changed_field',changes:[]}]]),/Muutoksia ennusteen jälkeen/);
});

test('live picks share a denominator and wait for complete markets', () => {
  const pending = liveComparison({races:0,saved:9});
  assert.match(pending,/9/);
  assert.doesNotMatch(pending,/NaN|undefined|%/);
  const bars = liveComparison({races:4,neural:3,cat:1,market:2,saved:9});
  assert.match(bars,/Neuroverkko.*75\s*%/s);
  assert.match(bars,/CatBoost.*25\s*%/s);
  assert.match(bars,/Voittajasuosikki.*50\s*%/s);
  assert.equal((bars.match(/ \/ 4/g)||[]).length,3);
});

test('calendar prefers a collected field still awaiting results today, respecting explicit choices', () => {
  const day = '2026-11-18';
  const races = [{number:'1',entry_count:9,has_results:true}, {number:'2',entry_count:0},
    {number:'3',entry_count:8,has_results:false}];
  const meetings = [{date:day,track:'H',races,canceled:true}, {date:day,track:'T',races}];
  assert.deepEqual(calendarSelection(meetings,{},day), {meeting:meetings[1],number:'3'});
  assert.equal(calendarSelection(meetings,{day,course:'H',number:'1'},day).number,'1');
  assert.equal(calendarSelection(meetings,{day,course:'T',number:'2'},day).number,'2');
});

globalThis.location ??= {hash:'#/horses'};

test('a name always comes with its picture and only links when the person is known', () => {
  const html = entity('driver','7','<Aino>');
  assert.match(html,/^<a [^>]*href="#\/person\?[^"]*id=7/);
  assert.match(html,/class="avatar[^>]*>.*&lt;Aino&gt;/s);
  assert.doesNotMatch(entity('driver','0','Tuntematon'),/<a /);
});

test('recent starts tell the place, the race and what a code means', () => {
  const start = {date:'2026-11-18',track:'H',race_number:'3',venue:'Vermo',data:{placing:'1'}};
  const html = formChips([start,{...start,data:{placing:'hpl'}},{...start,data:{absent:true}}]);
  assert.equal(html.match(/data-tip=/g).length,3);
  assert.match(html,/data-podium="1"/);
  assert.match(html,/Vermo/);
  assert.match(html,/>hpl</);
  assert.match(html,/>Pois</);
  assert.doesNotMatch(html,/undefined|NaN/);
});

test('driver profile return preserves a leaderboard page', () => {
  assert.deepEqual(personReturnRoute('#/analytics?role=driver&offset=30','driver'),
    {name:'analytics',params:{role:'driver',offset:'30'}});
});

test('watchlist order considers active starts, leaving missing times last on their day', () => {
  const race = {date:'2026-11-18', time:'17:00', data:{}};
  const cards = [
    {id:'out',upcoming:[{...race,data:{absent:true}}]},
    {id:'next',upcoming:[{...race,canceled:true},{...race,date:'2026-11-19'}]},
    {id:'unknown',upcoming:[{...race,time:null}]},
    {id:'late',upcoming:[{...race,time:'18:00'}]},
    {id:'early',upcoming:[race]},
  ];
  assert.deepEqual(cards.sort(compareFollowed).map(c=>c.id),['early','late','unknown','next','out']);
});
