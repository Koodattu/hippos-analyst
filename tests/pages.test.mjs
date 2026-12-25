import test from 'node:test';
import assert from 'node:assert/strict';
import { homePage, nextRace, dayName } from '../hippos_analyst/web/home.mjs';
import { insightsPage, journeySection, paceText } from '../hippos_analyst/web/insights.mjs';
import { avatar, coatTone, initials, rememberFaces } from '../hippos_analyst/web/photos.mjs';
import { searchResults } from '../hippos_analyst/web/search.mjs';

globalThis.location ??= {hash:'#/analytics'};
const race = (number,plannedTime,has_results=false) => ({number,has_results,entry_count:10,distance:'2100',data:{plannedTime,startType:'TOTO'}});
const meeting = {date:'2026-10-23',track:'H',name:'<b>Finaali</b>',venue:'Vermo',start_time:'18:00:00',
  races:[race('2','18:30'),race('1','18:00',true),race('10','20:00')]};
const track = {code:'H',id:'H',name:'Vermo Areena',city:'Espoo',coordinates:{latitude:60.21,longitude:24.84}};
const clean = html => { assert.doesNotMatch(html,/NaN|undefined|Infinity|\[object/); assert.doesNotMatch(html,/ style=/); return html; };

test('the next race waits for a result, follows the clock and exists only today', () => {
  assert.equal(nextRace(meeting,'2026-10-23','18:10'),'2');
  assert.equal(nextRace(meeting,'2026-10-23','17:00'),'2');
  assert.equal(nextRace(meeting,'2026-10-23','21:00'),null);
  assert.equal(nextRace(meeting,'2026-10-22','18:10'),null);
  assert.equal(dayName('2026-10-24','2026-10-23'),'Huomenna');
});

test('the front page escapes provider text and handles an empty archive', () => {
  const data = {meetings:[meeting],image:null,leaders:{horse:[],driver:[],trainer:[]},
    results:[{date:'2026-10-22',track:'H',venue:'<i>x</i>',winners:[{startNumber:'1',horseId:'1',horseName:'<script>',driverId:'0',driverName:'Aino',winOdds:null}]}]};
  const html = clean(homePage(data,{today:'2026-10-23',clock:'18:10',followed:null}));
  assert.ok(html.includes('&lt;b&gt;Finaali') && html.includes('&lt;script&gt;') && !html.includes('<script>'));
  assert.ok(html.indexOf('Lähtö 1<') < html.indexOf('Lähtö 2<'));
  assert.match(clean(homePage({...data,meetings:[],results:[]},{today:'2026-10-23',clock:'18:10',followed:[]})),/range=all/);
});

test('statistics mark incomplete years and never compare against them', () => {
  const data = {year:'2012',running_year:'2026',complete_from:2012,first:'2012-01-02',last:'2012-12-30',
    years:[{year:'2011',races:10,types:{toto:10}},{year:'2012',races:100,types:{toto:90,pony:10}}],
    totals:{races:100,meetings:9,horses:50,money:1000},previous:{to:'2011-12-31',races:10,meetings:1,horses:5,money:10},
    months:Array(12).fill(0),weekdays:Array(7).fill(0),pace:[],tracks:[{...track,races:100,meetings:9}],
    types:{toto:90,pony:10},breeds:{warm:100},forms:{RYHMALAHTO:100},distances:{2:100},disciplines:{sulky:100}};
  const html = clean(insightsPage(data));
  assert.match(html,/year-column partial/);
  assert.doesNotMatch(html,/Muutos vuodesta/);
  assert.match(clean(insightsPage({...data,years:[{year:'2012',races:80,types:{toto:80}},{year:'2013',races:100,types:{toto:100}}],year:'2013',previous:{...data.previous,races:80}})),/\+25\s%/);
  clean(insightsPage({...data,year:'all',first:null,last:null,years:[],tracks:[],types:{},breeds:{},forms:{},distances:{},disciplines:{},previous:null}));
});

test('kilometre times carry tenths into seconds and minutes', () => {
  assert.equal(paceText(75.04),'1.15,0');
  assert.equal(paceText(119.97),'2.00,0');
});

test('a journey offers playback only for a horse with several mapped starts', () => {
  const total = {starts:2,wins:1,podiums:1,money:0};
  const data = {tracks:[{...track,...total}],years:[{year:'2026',...total}],
    route:['2026-01-01','2026-02-01'].map(date=>({date,track:'H',number:'1',placing:'1'}))};
  assert.match(clean(journeySection(data,'horse')),/data-route-play/);
  assert.doesNotMatch(journeySection({...data,route:[]},'driver'),/data-route-play/);
  assert.equal(journeySection({tracks:[],years:[],route:[]},'horse'),'');
});

test('avatars fall back from photo to coat colour and initials', () => {
  assert.equal(initials('No Limit Royalty*'),'NR');
  assert.equal(initials('Äänekäs'),'Ä');
  assert.equal(initials(null),'');
  assert.deepEqual(['rautias','tummanrautias','mustanruunikko','ruunikko','musta','ruunikonkimo',''].map(coatTone),
    ['chestnut','liver','dark-bay','bay','black','grey','']);
  rememberFaces({horse:{1:{photo:`/media/${'a'.repeat(64)}.jpg`},2:{photo:'https://example.com/x.jpg',coat:'musta'}}});
  assert.match(avatar('horse','1','A'),/<img/);
  assert.doesNotMatch(avatar('horse','2','<A'),/<img|<A/);
  assert.match(avatar('horse','2','B'),/coat-black/);
  assert.doesNotMatch(avatar('driver','1','A'),/<img/);
});

test('search results escape names and show one person with both roles', () => {
  const html = clean(searchResults({horses:[{id:'1',name:'<img>',breed:'S'}],people:[{id:'2',role:'trainer',roles:['trainer','driver'],name:'Aino'}],tracks:[]},'#/home'));
  assert.ok(html.includes('&lt;img&gt;') && /role=trainer/.test(html) && html.includes('Valmentaja ja ohjastaja'));
});
