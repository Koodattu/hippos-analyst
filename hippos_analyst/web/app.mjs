import { loadSaved, toggleSaved, loadPeople, togglePerson, samePerson, followedQuery } from './saved.mjs';
import { visits } from './visits.mjs';
import { trackMap } from './track-map.mjs';
import { coverageReport, predictionReport, study, liveComparison } from './reports.mjs';
import { photoFigure, handlePhotoError, avatar, rememberFaces, trackTitle } from './photos.mjs';
import { icon, link, dateText, badge, empty, entity, format, formChips, placeChip, raceEntity, raceMeta, raceNumber, roleText, forecastChanges } from './ui.mjs';
import { homePage } from './home.mjs';
import { analyticsTabs, applySizes, bindJourney, insightsPage, journeySection } from './insights.mjs';
import { searchDialog, bindSearch } from './search.mjs';
import { fi as t } from './locales/fi.mjs';
import { escapeHtml as e, localDay, addDays, route, parseRoute, dateRange, orderEntries, coverageState, kilometerTime, isWinner, hasResult, resultText, calendarSelection, calendarParams, calendarPage, raceOrder, horseReturnRoute, personReturnRoute, personReference, compareFollowed, returnContext, sameView, visibleForecast, runnerPrediction, runnerMarket, equipmentCodes, nextSort, calendarRaceRoute, showRaceDistance, podiumPlace, raceState, byStartTime } from './model.mjs';

const app = document.querySelector('#app');
let traffic;
app.addEventListener('error', handlePhotoError, true);
let overview, overviewRead, clockOffset, controller, generation = 0, currentRace, currentJourney, renderedRoute, searchTimer;
const todayInFinland = () => localDay(new Date(Date.now() + clockOffset));
const clockInFinland = () => new Intl.DateTimeFormat('en-GB',{hour:'2-digit',minute:'2-digit',timeZone:'Europe/Helsinki'}).format(new Date(Date.now()+clockOffset));
const previewCache = new Map();
const timeFormat = new Intl.DateTimeFormat('fi-FI', { dateStyle: 'short', timeStyle: 'short', timeZone: 'Europe/Helsinki' });
const timestamp = value => value ? timeFormat.format(new Date(value * 1000)) : t.noUpdate;
const trackName = m => m.data.formattedTrackName || m.city || m.track;
const source = () => `<a class="source-link" href="https://heppa.hippos.fi/heppa/app" target="_blank" rel="noreferrer">${e(t.openSource)} ${icon('external')}</a>`;

async function api(path, params = {}) {
  const query = new URLSearchParams(params);
  query.delete('returnTo');
  const response = await fetch(`/api/${path}${query.size ? '?' + query : ''}`, { signal: controller.signal });
  if (!response.ok) throw Object.assign(new Error('API request failed'), { status: response.status });
  const data = await response.json();
  for (const part of [data].flat()) rememberFaces(part.avatars);
  return data;
}

async function readOverview() {
  overview = await api('overview');
  overviewRead = Date.now();
  rememberFaces({track:Object.fromEntries(Object.entries(overview.tracks).map(([code,name])=>[code,{name,photo:overview.track_photos[code]}]))});
  clockOffset = Date.parse(overview.now) - overviewRead;
}

// One list drives the desktop bar, the phone's tab bar and its menu. The name of
// the site leads home, and the pages about the models and the data stay apart.
const pages = [
  ['calendar', t.calendarNav, 'calendar'], ['horses', t.horses, 'horseshoe'],
  ['people', t.people, 'people'], ['tracks', t.tracks, 'pin'], ['analytics', t.analytics, 'analytics'],
  ['saved', t.savedNav, 'bookmark'],
];
const extras = [['predictions', t.predictionNav, 'target'], ['coverage', t.coverageNav, 'archive']];
const tabBar = ['home','calendar','horses'];
const sections = {meeting:'calendar', race:'calendar', track:'tracks', horse:'horses', person:'people', party:'people'};

function shell() {
  const item = ([target, label, symbol]) => `<a href="${e(route(target))}" class="nav-link">${icon(symbol)}<span>${e(label)}</span></a>`;
  const themeIcons = icon('moon')+icon('sun');
  const [home, calendar, horses] = [['home', t.home, 'home'], ...pages].filter(([target])=>tabBar.includes(target)).map(item);
  app.innerHTML = `<header class="app-header"><a href="#/home" class="brand">${icon('trackMark')}<span translate="no">${e(t.brand)}</span></a>
    <nav class="main-nav" aria-label="${e(t.primaryNav)}">${pages.map(item).join('')}</nav>
    <div class="header-tools"><button type="button" class="search-button" data-open-search aria-label="${e(t.searchOpen)}" aria-keyshortcuts="Control+K">${icon('search')}<span>${e(t.searchAll)}</span></button>
      <nav class="extra-nav" aria-label="${e(t.extraNav)}">${extras.map(item).join('')}</nav>
      <button type="button" class="icon-button theme-toggle" data-theme-toggle aria-label="${e(t.themeDark)}">${themeIcons}</button></div>
    </header>
    <main id="main" tabindex="-1"><div class="loading" role="status">${e(t.loading)}</div></main>
    <nav class="tab-bar" aria-label="${e(t.primaryNav)}">${home}${calendar}
      <button type="button" class="nav-link tab-search" data-open-search><span>${icon('search')}</span><span>${e(t.searchOpen)}</span></button>${horses}
      <button type="button" class="nav-link" popovertarget="more-menu">${icon('more')}<span>${e(t.more)}</span></button></nav>
    <nav id="more-menu" class="more-menu" popover aria-label="${e(t.more)}">${pages.filter(([target])=>!tabBar.includes(target)).map(item).join('')}
      <div class="menu-extras">${extras.map(item).join('')}<button type="button" class="nav-link theme-toggle" data-theme-toggle>${themeIcons}<span>${e(t.themeDark)}</span></button></div></nav>
    ${searchDialog()}<div id="chart-tip" role="status" hidden></div>`;
  traffic = visitPreference();
  markTheme();
  bindSearch({today:todayInFinland, tracks:()=>overview?.tracks || {}});
}

function visitPreference() {
  const main = document.querySelector('#main');
  const prompt = document.createElement('aside');
  prompt.className = 'visit-prompt';
  prompt.innerHTML = `<div>${e(t.visitsQuestion)}<details><summary>${e(t.visits)}</summary>${e(t.visitsInfo)}</details></div>
    <div><button class="button" type="button" value="no">${e(t.visitsDecline)}</button>
    <button class="button" type="button" value="yes">${e(t.visitsAllow)}</button></div>`;
  const footer = document.createElement('footer');
  footer.className = 'visit-preference';
  footer.innerHTML = `<details><summary>${e(t.visits)}</summary><p>${e(t.visitsInfo)}</p>
    <label><input type="checkbox"> ${e(t.visitsEnabled)}</label></details><div role="status"></div>`;
  const checkbox = footer.querySelector('input');
  const tracker = visits(window, choice => {
    prompt.hidden = choice !== null;
    footer.hidden = choice === null || choice === 'blocked';
    checkbox.checked = choice === 'yes';
    checkbox.disabled = choice === 'failed';
    footer.querySelector('[role=status]').textContent = choice === 'failed' ? t.visitsFailed : '';
  });
  if (!tracker) return;
  main.before(prompt);
  main.after(footer);
  prompt.addEventListener('click', event => {
    if (!event.target.matches('button')) return;
    tracker.choose(event.target.value === 'yes');
    main.focus({preventScroll:true});
  });
  checkbox.addEventListener('change', () => tracker.choose(checkbox.checked));
  return tracker;
}

function markTheme() {
  for (const button of document.querySelectorAll('[data-theme-toggle]'))
    button.setAttribute('aria-pressed',String(document.documentElement.dataset.theme === 'dark'));
}

function markNavigation(name) {
  const section = sections[name] || name;
  for (const el of document.querySelectorAll('a.nav-link,.brand')) {
    const selected = parseRoute(el.hash).name === section;
    el.classList.toggle('active', selected);
    if (selected) el.setAttribute('aria-current','page');
    else el.removeAttribute('aria-current');
  }
  document.querySelector('.tab-bar button:last-child').classList.toggle('active', !tabBar.includes(section));
  document.querySelector('#more-menu').hidePopover?.();
}

async function homeView() {
  const today = todayInFinland();
  const horses = savedState(loadSaved), people = savedState(loadPeople);
  const params = followedQuery(today, horses.ids || [], people.items || []);
  const [data, followed] = await Promise.all([api('home',{today}), params.size > 1 ? api('followed',params) : null]);
  return homePage(data,{today,clock:clockInFinland(),followed});
}

function header(title, description = '', eyebrow = '', extra = '') {
  return `<div class="page-heading"><div>${eyebrow ? `<div class="eyebrow">${eyebrow}</div>` : ''}<h1 tabindex="-1">${e(title)}</h1>${description ? `<p>${e(description)}</p>` : ''}</div>${extra}</div>`;
}

// Where the numbers come from, once at the foot of a profile.
const pageSource = fetched => `<footer class="page-source">${freshness(fetched)}${source()}</footer>`;

function profileHead(picture, title, detail, career, actions = '', facts = '') {
  const known = career?.starts;
  const stats = known ? ['starts','wins','rate','podiums','money'].map(key=>[key,format(['rate','money'].includes(key)?key:'count',career[key])]) : [];
  return `<header class="profile-head"><div class="profile-main">${picture}<div class="profile-title"><h1 tabindex="-1">${e(title)}</h1><p>${detail}</p></div>
    ${stats.length ? careerStats(stats) : ''}</div><div class="profile-side">${facts}${actions ? `<div class="profile-actions">${actions}</div>` : ''}</div></header><div id="save-feedback" role="status"></div>`;
}

const careerStats = facts => `<dl class="career">${facts.map(([key,value])=>`<div data-tip="${e(t.columnTips[key] || '')}"><dt>${e(t.analyticsMetrics[key])}</dt><dd>${e(value)}</dd></div>`).join('')}</dl>`;

function freshness(value) {
  return `<span class="freshness">${icon('clock')}${e(value ? t.updated(timestamp(value)) : t.noUpdate)}</span>`;
}

async function calendarView(params) {
  const signal = controller.signal;
  const today = todayInFinland();
  const range = dateRange(params, overview, today);
  const {day,course,number:requested} = params;
  // A direct selection already identifies the field. Read it alongside the
  // calendar, but only display it if still listed on the returned page.
  const [data, direct] = await Promise.all([
    api('calendar', { ...range, track: params.track || '', offset: params.offset || '0', view:'compact' }),
    day && course && requested ? api('race',{date:day,track:course,number:requested}).catch(error=>({error})) : null,
  ]);
  signal.throwIfAborted();
  const pageLink = (offset, label) => link('calendar', calendarPage(params, range, offset), e(label), 'button calendar-page');
  const pages = data.total > data.limit ? `<nav class="pagination" aria-label="${e(t.meetingPages)}">${data.offset > 0 ? pageLink(Math.max(0, data.offset - data.limit), t.previous) : '<span></span>'}<span>${e(t.page(data.offset + 1, Math.min(data.offset + data.limit, data.total), data.total))}</span>${data.offset + data.limit < data.total ? pageLink(data.offset + data.limit, t.next) : '<span></span>'}</nav>` : '';
  const selection = calendarSelection(data.meetings, params, today);
  let detail = '';
  if (selection) {
    const { meeting: m, number } = selection;
    if (number) {
      const field = direct && m.date===day && m.track===course && number===requested
        ? direct : await api('race', { date: m.date, track: m.track, number });
      if (field.error) throw field.error;
      signal.throwIfAborted();
      currentRace = field;
      detail = raceDetail(currentRace, params);
    } else detail = `<section class="race-detail"><div class="selected-heading">${avatar('track',m.track,trackName(m),'medium')}<div><h2>${e(trackName(m))}</h2><p>${e(dateText(m.date,{weekday:'long'}))}</p></div>${m.canceled?badge(t.canceled,'warning'):''}</div>${empty(t.noRaces, t.noRacesHint)}</section>`;
  }
  const sorting = params.sort ? {sort:params.sort,dir:params.dir||'asc'} : {order:raceOrder(params)};
  const changeWeek = delta => ({ ...sorting, from: addDays(range.from, delta), to: addDays(range.to, delta), track: params.track || '' });
  return `${originBack(params.returnTo)}<h1 class="sr-only" tabindex="-1">${e(t.calendar)}</h1>
<div class="calendar-workspace"><section class="meeting-browser" aria-label="${e(t.selectMeeting)}"><div class="meeting-controls"><div class="meeting-browser-heading"><h2>${e(t.meetingHeading)}</h2><span class="meeting-range">${e(dateText(range.from,{year:undefined}))}–${e(dateText(range.to,{year:undefined}))}</span><div><button type="button" class="filter-toggle" aria-expanded="false" aria-controls="calendar-filter">${e(t.filters)}</button>${link('calendar', changeWeek(-7), icon('back') + `<span class="sr-only">${e(t.earlier)}</span>`, 'button week-arrow')}${link('calendar', changeWeek(7), icon('arrow') + `<span class="sr-only">${e(t.later)}</span>`, 'button week-arrow')}</div></div>

    <form id="calendar-filter" class="filters sidebar-filters"><div class="tabs">${link('calendar', { ...sorting, track: params.track || '' }, e(t.near), params.range !== 'all' && range.from === addDays(today,-1) && range.to === addDays(today,6) ? 'selected' : '')}${link('calendar', { ...sorting, from: addDays(today, -6), to: today, track: params.track || '' }, e(t.lastWeekShort), range.from === addDays(today,-6) && range.to === today ? 'selected' : '')}${link('calendar', { ...sorting, range: 'all', track: params.track || '' }, e(t.archiveShort), params.range === 'all' ? 'selected' : '')}</div>
    <label class="track-filter"><span class="sr-only">${e(t.track)}</span><select name="track"><option value="">${e(t.allTracks)}</option>${Object.entries(overview.tracks).map(([code, label]) => `<option value="${e(code)}" ${code === params.track ? 'selected' : ''}>${e(label)}</option>`).join('')}</select></label>
    <details class="custom-dates"><summary>${e(t.customDates)}</summary><div class="date-fields"><label>${e(t.from)}<input name="from" type="date" value="${e(range.from)}" required></label><label>${e(t.to)}<input name="to" type="date" value="${e(range.to)}" required></label><button type="submit" class="button primary">${e(t.apply)}</button></div></details></form></div>
    ${pages}<div class="meeting-list">${data.meetings.map(m => {
      const selected = selection.meeting.date === m.date && selection.meeting.track === m.track;
      return `<article class="meeting-card${selected ? ' selected' : ''}"><a class="meeting-select" href="${e(route('calendar', calendarParams(params,m,calendarSelection([m],{},today).number)))}" ${selected ? 'aria-current="true"' : ''}><div class="meeting-meta"><span class="meeting-date"><strong>${e(dateText(m.date, { weekday: 'short', year: undefined }))}</strong>${m.date === today ? badge(t.today, 'accent') : m.date === addDays(today, 1) ? badge(t.tomorrow, 'accent') : ''}</span><span>${e(m.start_time ? t.at(m.start_time.slice(0, 5)) : t.unknown)}</span></div><div class="meeting-place">${avatar('track',m.track,trackName(m),'small')}<h3>${e(trackName(m))}</h3></div>${m.name ? `<p class="meeting-name" data-tip="${e(m.name)}">${e(m.name)}</p>` : ''}${m.canceled ? badge(t.canceled, 'warning') : ''}</a>
      <div class="quick-races" aria-label="${e(t.raceHeading)}">${m.races.map(r => `<a href="${e(route('calendar', calendarParams(params, m, r.number)))}" ${selected && selection.number === r.number ? 'aria-current="true"' : ''}>${raceNumber(r.number, r.has_results || m.date < today)}</a>`).join('')}</div></article>`;
    }).join('')}</div></section><section class="selected-race" id="selected-race" aria-label="${e(t.selectedMeeting)}" tabindex="-1">${data.meetings.length ? detail : empty(t.empty, t.emptyHint, link('calendar', { ...sorting, range: 'all', track: params.track || '' }, e(t.archive), 'button'))}</section></div>`;
}

async function predictionResultsView(params) {
  const today = todayInFinland();
  const filters = {from:params.from || addDays(today,-30),to:params.to || today,mode:params.mode || (params.from || params.to ? 'backtest' : 'forecast')};
  const scope = params.from || params.to ? {} : {scope:'recorded'};
  if(params.version) filters.version=params.version;
  const data = await api('predictions/results',{...filters,...scope,offset:params.offset || '0'});
  const replay = data.simulation && params.study && !params.mode;
  const nav = data.simulation ? `<nav class="tabs" aria-label="${e(t.predictionMode)}">
    ${link('predictions',{mode:'forecast'},e(t.forecastMode),!replay&&filters.mode==='forecast'?'selected':'')}
    ${link('predictions',{study:'year'},e(t.studyNav),replay?'selected':'')}
    ${link('predictions',{mode:'backtest'},e(t.oldTest),!replay&&filters.mode==='backtest'?'selected':'')}
  </nav>` : '';
  if (replay) return `${header(t.predictionResults)}<div class="toolbar">${nav}</div>${study(data,params.study,overview.tracks,dateText)}`;
  filters.from = data.from;
  filters.to = data.to;
  const summary = data.summary;
  const probability = value => value == null ? t.unknown : percent(value);
  const decimal = oddsText;
  const horse = (runner, detail = '') => entity('horse',runner.id,runner.name,{detail});
  const versions = (data.versions || []).filter(v=>filters.mode==='forecast'||v.version!==4);
  return `${header(t.predictionResults)}<div class="toolbar">${nav}
      <form id="prediction-filter" class="filters"><input type="hidden" name="mode" value="${e(filters.mode)}"><label>${e(t.from)}<input name="from" type="date" value="${e(filters.from)}" required></label><label>${e(t.to)}<input name="to" type="date" value="${e(filters.to)}" required></label><button class="button">${e(t.apply)}</button></form></div>
    ${data.paired ? liveComparison(data.paired) : ''}
    ${versions.length ? `<div class="toolbar versions"><h2>${e(t.catDetails(versions.find(v=>v.id===data.model_id)?.version))}</h2><nav class="tabs" aria-label="${e(t.modelRecords)}">${versions.map(v=>
      link('predictions',{mode:filters.mode,version:v.id},e(`V${v.version}`),v.id===data.model_id?'selected':'',t.versionLabel(dateText(v.train.end),format('count',v.train.races)))).join('')}</nav></div>` : ''}
    ${predictionReport(data,dateText)}
    ${data.rows.length?`<h2 class="results-heading">${e(t.predictionRows)}</h2><div class="table-scroll" tabindex="0" role="region" aria-label="${e(t.predictionResults)}"><table class="prediction-results-table"><thead><tr>${['date','meeting','predictionPick','winProbability','modelOdds','predictionWinner','predictionOutcome','favorite'].map(key=>staticHeader(key)).join('')}</tr></thead><tbody>${data.rows.map(row=>`<tr><td>${e(dateText(row.date))}</td><td>${link('race',{date:row.date,track:row.track,number:row.number,sort:'prediction',dir:'desc',returnTo:returnContext(location.hash)},`${avatar('track',row.track,trackTitle(row.track),'small')}<span><b>${e(trackTitle(row.track))}</b><small>${e(t.race(row.number))}</small></span>`,'entity')}</td><td data-label="${e(t.predictionPick)}">${row.picks.map(pick=>horse(pick)).join('')}</td><td class="numeric">${e(probability(row.picks[0].probability))}</td><td class="numeric" data-label="${e(t.modelOdds)}">${e(decimal(row.picks[0].model_odds))}</td><td data-label="${e(t.predictionWinner)}">${horse(row.winner,e(`${probability(row.winner.probability)} · ${t.predictionRank(row.winner_rank)}`))}</td><td>${badge(row.hit_credit===1?t.predictionHit:row.hit_credit>0?t.predictionTie:t.predictionMiss,row.hit_credit>0?'success':'')}</td><td data-label="${e(t.favorite)}">${row.favorites.map(pick=>horse(pick)).join('') || e(t.unknown)}</td></tr>`).join('')}</tbody></table></div>${peoplePagination('predictions',filters,data,t.predictionResults)}`:empty(t.predictionNoResults,t.predictionNoResultsHint)}
    ${summary.log_loss == null ? '' : `<p class="prediction-note">${e(t.predictionMetricText(decimal(summary.log_loss),decimal(summary.brier),decimal(summary.market_log_loss),summary.market_races||0))}</p>`}`;
}

async function coverageView(params) {
  if (params.offset === undefined) {
    const data = await api('coverage',{view:'summary'});
    const period = data.years.length ? dateText(data.years.at(-1).first)+'–'+dateText(data.years[0].last) : t.noCoverage;
    return `${header(t.coverageTitle,period,'',`<div class="heading-tools">${freshness(data.updated)}${link('coverage',{offset:0},e(t.dayDetails),'button')}</div>`)}
      ${coverageReport(data,overview.tracks,dateText)}
      ${overview.toto?.targets ? `<section class="toto-coverage"><p>${e(t.totoTitle)} · ${e(t.earlyOdds(overview.toto.early_races))}</p>
        <p>${e(t.totoCount(overview.toto.matched, overview.toto.observations))} · ${e(t.queue(overview.toto.pending))}</p>
        ${overview.toto.unmatched ? `<p>${e(t.totoUnmatched)}: ${overview.toto.unmatched}</p>` : ''}${freshness(overview.toto.last_fetched_at)}</section>` : ''}`;
  }
  const data = await api('coverage', {offset:params.offset});
  return `${header(t.dayDetails,'','',link('coverage',{},e(t.toSummary),'button'))}
    ${data.days.length ? `<div class="table-scroll" tabindex="0" role="region" aria-label="${e(t.coverageTitle)}"><table class="coverage-table"><thead><tr>${['date','collectionState','meetingHeading','racecard','calendarUpdated'].map(staticHeader).join('')}</tr></thead><tbody>${data.days.map(day => `<tr><td>${link('calendar', {from:day.date,to:day.date}, e(dateText(day.date)))}</td><td>${e(t[coverageState(day)])}${day.status === 'failed' ? `<small>${e(t.failed)}</small>` : day.status === 'pending' && day.fetched_at !== null ? `<small>${e(t.refreshPending)}</small>` : ''}</td><td class="numeric">${day.fetched_at === null ? t.unknown : e(day.meetings)}</td><td>${day.fetched_at === null ? t.unknown : e(t.fields(day.fields, day.races))}${day.missing_lists ? `<small>${e(t.missingLists(day.missing_lists))}</small>` : ''}</td><td>${e(timestamp(day.fetched_at))}</td></tr>`).join('')}</tbody></table></div>` : empty(t.noCoverage, t.noCoverageHint)}
    <div class="pagination">${data.offset ? link('coverage', {offset:Math.max(0,data.offset-data.limit)}, e(t.previous), 'button') : '<span></span>'}<span>${e(t.page(data.total ? data.offset+1 : 0, Math.min(data.offset+data.limit,data.total),data.total))}</span>${data.offset+data.limit<data.total ? link('coverage',{offset:data.offset+data.limit},e(t.next),'button') : '<span></span>'}</div>`;
}

async function analyticsView(params) {
  // Older links and leaderboard state always name at least one of these.
  if (!['role','metric','period'].some(key=>params[key]))
    return insightsPage(await api('insights',{today:todayInFinland(),...(params.year ? {year:params.year} : {})}));
  const data = await api('analytics',{...params,today:todayInFinland()});
  const {role,metric,period,coverage} = data;
  const filters = {role,metric,period};
  const navigate = (change,label,cls='') => link('analytics',{...filters,...change},label,cls);
  const show = (key,value) => format(['rate','money'].includes(key) ? key : 'count',value);
  const roles = {horse:t.horses,trainer:t.trainers,driver:t.drivers};
  const columns = Object.entries(t.analyticsMetrics);
  // Keep the selected measure next to the name, including on narrow screens.
  columns.unshift(...columns.splice(columns.findIndex(([key])=>key===metric),1));
  const tips = {...t.columnTips, rate:t.analyticsMinStarts(data.rate_min_starts), ...(role==='horse' ? {} : {money:t.analyticsPersonMoney})};
  const returnTo = route('analytics',{...filters,offset:data.offset});
  const rows = data.rows.map(row=>{
    return `<tr><td class="numeric rank"><span class="place" data-podium="${row.rank<=3?row.rank:''}">${e(row.rank)}</span></td><th scope="row">${entity(role,row.id,row.name || row.id,{returnTo})}</th>${columns.map(([key])=>
      `<td class="numeric${key===metric?' ranked':''}">${e(show(key,row[key]))}</td>`).join('')}</tr>`;
  }).join('');
  const range = coverage.races ? t.analyticsCoverage(show('count',coverage.races),dateText(coverage.first),dateText(coverage.last)) : '';
  return `<section class="analytics-view">${header(t.analytics,range)}
    <div class="toolbar">${analyticsTabs(role,{metric,period})}<nav class="tabs" aria-label="${e(t.analyticsPeriod)}">${Object.entries(t.analyticsPeriods).map(([key,label])=>
      navigate({period:key},e(label),key===period?'selected':'')).join('')}</nav></div>
    <div class="table-scroll" tabindex="0" role="region" aria-label="${e(roles[role])}"><table class="leaderboard"><thead><tr>
    <th scope="col" class="numeric">${e(t.analyticsRank)}</th><th scope="col">${e(t[role])}</th>
    ${columns.map(([key,label])=>`<th scope="col" class="numeric"${key===metric?' aria-sort="descending"':''}>${link('analytics',{...filters,metric:key},e(label)+(key===metric?' ↓':''),'',tips[key])}</th>`).join('')}</tr></thead>
    <tbody>${rows || `<tr><td colspan="7">${e(t.analyticsEmpty)}</td></tr>`}</tbody></table></div>
    ${peoplePagination('analytics',filters,data,t.analyticsPages)}</section>`;
}

function meetingHeader(m) {
  return header(trackName(m), m.name || '', `${e(dateText(m.date, { weekday: 'long' }))} <span>·</span> ${e(m.start_time ? t.at(m.start_time.slice(0, 5)) : t.unknown)}`, venueLink(m));
}

function venueLink(meeting) {
  return link('track', {id: meeting.track_id, returnTo: returnContext(location.hash)}, `${icon('pin')}${e(t.trackProfile)}`, 'button');
}

const externalLink = (url, label) => `<a href="${e(url)}" target="_blank" rel="noreferrer">${e(label)} ${icon('external')}</a>`;

function trackPhoto(track) {
  const image = track.image;
  if (!image) return '';
  const credit = image.author ? [image.author,image.year].filter(Boolean).join(' · ') : t.trackImageSource(image.publisher);
  const license = image.license_url ? ` · ${externalLink(image.license_url,image.license)}` : '';
  const modification = image.rights_status === 'not-specified' ? '' : `<span>${e(t.imageResized)}</span>`;
  return `<figure class="track-photo"><img src="${e(image.path)}" width="${image.width}" height="${image.height}" alt="${e(t.trackPhotoAlt(track.name))}"><figcaption>${externalLink(image.source, credit)}${license}${modification}</figcaption></figure>`;
}

function trackCard(track, returnTo) {
  const photo = track.image ? `<img class="track-card-photo" src="${e(track.image.path)}" alt="" loading="lazy">`
    : `<span class="track-card-photo">${avatar('track',track.code,track.name,'medium')}</span>`;
  const place = [track.city !== track.name && track.city, t.trackCategories[track.category]].filter(Boolean).join(' · ');
  return link('track', {id:track.id, returnTo}, `${photo}<div class="track-card-body"><h2>${e(track.name)}</h2>
    ${place ? `<span>${e(place)}</span>` : ''}
    ${track.next_date ? `<small class="track-card-next">${icon('calendar')}${e(t.nextTrackMeeting(dateText(track.next_date,{weekday:'short',year:undefined})))}</small>` : ''}</div>`, 'track-card');
}

async function tracksView() {
  const {rows} = await api('tracks', {all:1, today: todayInFinland()});
  const venues = rows.filter(track => track.city !== 'Paikallisravit')
    .sort((a,b)=>(a.next_date||'9999').localeCompare(b.next_date||'9999'));
  const returnTo = route('tracks');
  return `<div class="tracks-workspace">${trackMap(venues, returnTo)}<section class="track-results" aria-label="${e(t.tracks)}">${venues.length ? `<div class="track-directory">${venues.map(track => trackCard(track, returnTo)).join('')}</div>` : empty(t.noMatches, t.noMatchesHint)}</section></div>`;
}

async function trackView(params) {
  const data = await api('track', {...params, today: todayInFinland(), view:'compact'});
  const track = data.track, coords = track.coordinates;
  const facts = [track.address || track.city, t.trackCategories[track.category]].filter(Boolean);
  const technical = track.technical;
  const tabs = ['upcoming', 'history'].map(period => link('track', {...params, period, offset: 0},
    `${e(period === 'upcoming' ? t.upcomingShort : t.historyShort)}<small>${e(format('count',data[`${period}_count`]))}</small>`, data.period === period ? 'selected' : '')).join('');
  return `${originBack(params.returnTo || route('tracks'))}${profileHead(avatar('track',track.code,track.name,'large'),track.name,e(facts.join(' · ')),null,
      `<span class="track-links">${track.website ? externalLink(track.website, t.trackWebsite) : ''}${coords ? externalLink(`https://www.openstreetmap.org/?mlat=${coords.latitude}&mlon=${coords.longitude}#map=15/${coords.latitude}/${coords.longitude}`, t.trackMap) : ''}</span>`)}
    <div class="track-profile"><aside>${trackPhoto(track)}${technical ? `<section class="track-facts"><h2>${e(t.trackTechnical)}</h2><dl>${Object.keys(t.trackDimensions).filter(key => technical[key] != null).map(key => `<dt>${e(t.trackDimensions[key])}</dt><dd>${e(technical[key])} m</dd>`).join('')}</dl></section>` : ''}</aside>
    <section class="track-meetings"><div class="toolbar"><h2>${e(t.meetingHeading)}</h2><nav class="tabs" aria-label="${e(t.trackMeetings)}">${tabs}</nav></div>
      ${data.rows.length ? `<div class="table-scroll" tabindex="0" role="region" aria-label="${e(t.trackMeetings)}"><table><thead><tr>${[t.date,t.meetingHeading,t.raceHeading].map(label => `<th scope="col">${e(label)}</th>`).join('')}</tr></thead><tbody>${data.rows.map(m => `<tr><td>${link('calendar', {from:m.date,to:m.date,track:m.track,day:m.date,course:m.track,returnTo:returnContext(location.hash)}, e(dateText(m.date,{weekday:'short'})), 'horse-name')}<small>${e((m.start_time || '').slice(0,5))}</small></td><td>${e(m.name || track.name)}${m.canceled ? badge(t.canceled,'warning') : ''}</td><td><div class="track-races">${m.races.map(r => link('race', {date:m.date,track:m.track,number:r.number,returnTo:returnContext(location.hash)}, raceNumber(r.number, r.has_results || data.period === 'history'))).join('') || `<span class="muted">${e(t.noRaces)}</span>`}</div></td></tr>`).join('')}</tbody></table></div>` : empty(t.noTrackMeetings, '')}
      ${peoplePagination('track', {...params,period:data.period}, data, t.meetingPages)}
    </section></div>
    <details class="track-sources"><summary>${e(t.trackSources)}</summary><ul>${track.sources.map(s => `<li>${externalLink(s.url, s.kind === 'technical' ? t.trackTechnical : t.trackDirectorySource)} · ${e(t.sourceChecked(dateText(s.checked)))}</li>`).join('')}${track.fetched_at ? `<li>${source()} · ${e(t.trackObserved(timestamp(track.fetched_at)))}${track.observed.date ? ` · ${e(t.trackObservationDay(dateText(track.observed.date)))}` : ''}</li>` : ''}</ul></details>`;
}

// Whether a race is ahead or over is said in the same words everywhere.
function stateBadge(race, meeting) {
  if (meeting.canceled) return badge(t.canceled,'warning');
  if (!race.field_fetched_at) return badge(t.incomplete);
  const state = raceState(race,meeting.date,todayInFinland(),clockInFinland());
  return badge(t.raceStates[state],{finished:'solid',upcoming:'accent'}[state]);
}

async function meetingView(params) {
  const { meeting: m, races } = await api('meeting', params);
  return `${link('calendar', {}, `${icon('back')}${e(t.backCalendar)}`, 'back-link')}${meetingHeader(m)}
    <div class="detail-toolbar"><div>${m.canceled ? badge(t.canceled, 'warning') : ''}${badge(t.fields(m.collected_races, m.race_count))}</div>${freshness(m.races_fetched_at)}</div>
    <div class="section-heading"><h2>${e(t.raceHeading)}</h2></div>
    <div class="race-grid">${races.map(r => link('race', { date: m.date, track: m.track, number: r.number }, `<div class="race-tile-top">${raceNumber(r.number, r.has_results)}${stateBadge(r, m)}</div><h3>${e(t.race(r.number))}</h3><p>${e(raceMeta(r))}</p><div class="race-tile-bottom"><span>${r.data.plannedTime ? `${e(t.at(r.data.plannedTime))} · ` : ''}${e(r.entry_count !== null ? t.entries(r.entry_count) : t.noUpdate)}</span>${icon('arrow')}</div>`, 'race-tile')).join('')}</div>
    ${!races.length ? empty(t.noRaces, t.noRacesHint) : ''}`;
}

function equipmentText(entry) {
  const codes = equipmentCodes(entry);
  const shoes = codes.front === null || codes.rear === null ? ''
    : codes.front && codes.rear ? t.allShoes : !codes.front && !codes.rear ? t.noShoes
    : codes.front ? t.frontShoesOnly : t.rearShoesOnly;
  const cart = codes.american === null ? '' : codes.american ? t.americanCart : t.regularCart;
  return [shoes,cart];
}
// A list row only mentions what differs from the usual shoes and cart.
const notableEquipment = entry => equipmentText(entry).filter(text => text && text !== t.allShoes && text !== t.regularCart).join(' · ');

const oddsText = value => format('odds',value);

function oddsCell(entry, toto) {
  const market = runnerMarket(entry,toto);
  const observed = market.history[0];
  const hint = observed ? `${market.source}\n${t.totoSourceTime(timestamp(observed.sourceAt))}` : market.source;
  return `<td class="numeric odds-cell" data-label="${e(t.oddsShort)}" ${market.value !== null || observed ? `data-tip="${e(hint)}"` : ''}><strong>${e(oddsText(market.value))}</strong>${market.runner?.scratched && !entry.absent ? `<small class="scratch-note">${e(t.totoMismatch)}</small>` : ''}</td>`;
}

function marketHistory(id) {
  const entry = currentRace?.entries.find(r => r.horseId === id);
  if (!entry) return '';
  const market = runnerMarket(entry,currentRace.toto);
  if (!market.history.length) return '';
  return `<section class="odds-history"><h3>${e(t.oddsHistory)} · ${e(t.totoTitle)}</h3><ul>${market.history.map(item => `<li><strong>${e(oddsText(item.value))}</strong> ${e(t.totoObserved(timestamp(item.observedAt)))}<small>${e(t.totoSourceTime(timestamp(item.sourceAt)))} · ${e(item.phase === 'before_scheduled_start' ? t.totoBefore : t.totoAfter)}</small></li>`).join('')}</ul></section>`;
}

const numericColumns = new Set(['starts','wins','rate','money','driver_wins','trainer_wins','age','entries','horses','number','distance','time','neural','cat5','prediction','odds','prize','winProbability','modelOdds','meetingHeading']);
function columnStyle(key) {
  return numericColumns.has(key) ? ' class="numeric"' : '';
}

function staticHeader(key) {
  const tip = t.columnTips[key];
  return `<th scope="col"${columnStyle(key)}>${tip ? `<span data-tip="${e(tip)}">${e(t[key])}</span>` : e(t[key])}</th>`;
}

function sortHeader(key, label, params = parseRoute(location.hash).params, hint = t.columnTips[key] || '') {
  const active = params.sort === key;
  const next = nextSort(params, key);
  return `<th scope="col"${columnStyle(key)} aria-sort="${active ? params.dir === 'desc' ? 'descending' : 'ascending' : 'none'}"><button type="button" id="sort-${e(key)}" data-sort="${e(key)}" aria-label="${e(t.sortColumn(label,next.dir))}" ${hint ? `data-tip="${e(hint)}"` : ''}>${e(label)}<span aria-hidden="true">${active ? params.dir === 'desc' ? '↓' : '↑' : '↕'}</span></button></th>`;
}

function disclosure(kind, id, name, before = '', roles = [kind]) {
  return `tabindex="0" data-kind="${e(kind)}" data-roles="${e(roles)}" data-id="${e(id)}" data-before="${e(before)}" aria-expanded="false" aria-label="${e(t.toggleRow(name))}"`;
}

const chevronHeader = '<th class="chevron-cell" aria-hidden="true"></th>';
const chevronCell = `<td class="chevron-cell"><span class="row-chevron">${icon('chevron')}</span></td>`;

// The neural network leads and the newest CatBoost follows, when their forecasts exist.
const forecasts = prediction => [['neural',t.neural,prediction?.neural],['cat5',t.cat5,prediction?.cat5],
  ['prediction',prediction?.mode==='backtest'?t.catLegacy:t.cat,prediction]].filter(([,,p])=>visibleForecast(p)).slice(0,2);

// They share one column, so any forecast order means the order of the leading one.
function raceSort(params = parseRoute(location.hash).params) {
  // A race that has been run opens in the order of finish.
  if (!params.sort) return {sort:currentRace?.race.has_results ? 'placing' : '', dir:'asc'};
  const [lead] = forecasts(currentRace?.prediction);
  return lead && ['neural','cat5','prediction'].includes(params.sort) ? {...params,sort:lead[0]} : params;
}

const formDate = day => dateText(day,{year:day.slice(0,4) === currentRace.meeting.date.slice(0,4) ? undefined : '2-digit'});
const prizeText = (entry, prize = entry.price) => hasResult(entry) && prize != null && prize !== '' ? format('money',Number(prize)) : t.unknown;
const raceRecord = entry => entry.shortRecord ? t.record(entry.shortRecord) : '';

// The driver and the trainer of a start, or one name when they are the same person.
function runnerPeople(entry, returnTo) {
  const person = (role, detail) => entity(role,entry[`${role}Id`],entry[`${role}Name`] || t.unknown,{returnTo,detail});
  const same = entry.driverId && entry.driverId !== '0' && entry.driverId === entry.trainerId;
  return same ? person('driver',e(t.alsoTrainer)) : person('driver')+person('trainer',e(t.trainer));
}

function raceTable({race, entries, form, toto, prediction, meeting}) {
  const sort = raceSort();
  const results = race.has_results;
  const showDistance = showRaceDistance(race,entries);
  const models = forecasts(prediction);
  const showOdds = entries.some(entry=>{const market=runnerMarket(entry,toto);return market.value!==null||market.runner?.scratched;});
  // Shared columns keep their order. A result leads with the placing and takes the
  // place of the recent form, whose medals would be mistaken for this race's.
  const columns = [...(results ? [['placing',t.placing]] : []),['number',t.number],['name',t.horse],['driver',t.driver],
    ...(showDistance ? [['distance',t.distance]] : []),
    ...(results ? [['time',t.kmTime],['prize',t.prize]] : [['form',t.recentForm]]),
    ...models.slice(0,1).map(([key])=>[key,t.forecast]),...(showOdds ? [['odds',t.oddsShort]] : [])];
  const returnTo = returnContext(location.hash);
  const followed = new Set(savedState(loadSaved).ids);
  const best = models.map(([,,p])=>p.status==='ready' ? Math.max(...entries.map(r=>runnerPrediction(r,p)?.probability ?? 0)) : null);
  const rows = orderEntries(entries,sort,form,toto,prediction).map(r => {
    const equipment = notableEquipment(r);
    const saved = followed.has(String(r.horseId));
    return `<tr class="expandable ${r.absent?'scratched':isWinner(r)?'winner':''}"
        ${disclosure('horse',r.horseId,r.horseName,meeting.date)} data-runner="${e(r.horseId)}">
      ${results ? `<td class="finish">${placeChip(r)}</td>` : ''}<td class="bib"><span class="cloth">${e(r.programNumber)}</span></td>
      <td class="runner-name"><div class="identity">${entity('horse',r.horseId,r.horseName,{returnTo,size:'',detail:e([raceRecord(r),equipment].filter(Boolean).join(' · '))})}
        ${r.absent&&!results ? badge(t.absent,'warning') : ''}</div></td>
      <td class="driver"><div class="runner-people">${runnerPeople(r,returnTo)}</div></td>
      ${showDistance ? `<td class="numeric distance" data-label="${e(t.distance)}">${e(r.distance ? r.distance+' m' : t.unknown)}</td>` : ''}
      ${results ? `<td class="numeric pace" data-label="${e(t.kmTime)}">${e(kilometerTime(r,t.unknown))}</td><td class="numeric prize" data-label="${e(t.prize)}">${e(prizeText(r))}</td>`
        : `<td class="form-cell">${formChips(form[r.horseId] || [],{dates:formDate})}</td>`}
      ${models.length ? forecastCell(r,models,best) : ''}${showOdds ? oddsCell(r,toto) : ''}
      <td class="follow-cell"><button type="button" class="bookmark" data-save="${e(r.horseId)}" aria-pressed="${saved}"
        aria-label="${e(t.follow+' · '+r.horseName)}">${icon('bookmark')}</button></td>
      ${chevronCell}</tr>`;
  }).join('');
  return `<div id="save-feedback" role="status"></div>
    <div class="table-scroll" tabindex="0" role="region" aria-label="${e(results ? t.placing : t.racecard)}">
      <table class="runner-table${results?' finished':''}${models.length?' modeled':''}"><thead><tr>${columns.map(([key,label])=>key===models[0]?.[0]
        ? sortHeader(key,label,sort,`${t.forecastTip}\n${models.map(([,name])=>name).join(', ')}`) : sortHeader(key,label,sort)).join('')}<th aria-hidden="true"></th>${chevronHeader}</tr></thead>
      <tbody>${rows}</tbody></table></div>`;
}

const percent = value => format('rate',value);
function forecastCell(entry, models, best) {
  const picks = models.map(([,name,p],i)=>({name,runner:runnerPrediction(entry,p),best:best[i]}));
  const known = picks.filter(({runner})=>runner);
  const tip = [...known.map(({name,runner})=>`${name} ${percent(runner.probability)}`), known.length && t.predictionHistory(known[0].runner.history_count)].filter(Boolean).join('\n');
  const value = ({runner,best}, tag, name = '') => `<${tag}${runner?.probability===best?' class="best"':''}${name}>${e(runner ? percent(runner.probability) : t.unknown)}</${tag}>`;
  return `<td class="numeric prediction-cell" data-label="${e(t.forecast)}" ${tip ? `data-tip="${e(tip)}"` : ''}>${value(picks[0],'strong')}${picks[1] ? value(picks[1],'small') : ''}</td>`;
}

function raceDetail(data, calendarContext = {}) {
  const {meeting:m,race:r,races,entries,prediction} = data;
  return `<section class="race-detail"><div class="selected-heading">${avatar('track',m.track,trackName(m),'medium')}<div><h2>${e(trackName(m))}</h2><p>${e(dateText(m.date,{weekday:'long'}))}${m.name?`<span class="event-name"> · ${e(m.name)}</span>`:''}</p></div>${venueLink(m)}</div>
    <nav class="race-tabs" aria-label="${e(t.raceHeading)}">${byStartTime(races).map(item=>link('calendar',calendarParams(calendarContext,m,item.number),
      `${raceNumber(item.number,item.has_results)}<small>${e(item.data.plannedTime || t.unknown)}</small>`,item.number===r.number?'selected':'')).join('')}</nav>
    <div class="race-heading"><div><h2>${e(t.race(r.number))} <span>${e(r.data.plannedTime?t.at(r.data.plannedTime):'')}</span>${stateBadge(r,m)}</h2><p>${e(raceMeta(r))} · ${e(r.entry_count===null?t.noUpdate:t.entries(entries.length))}</p></div><aside class="race-status">${forecastChanges(forecasts(prediction).map(([,name,p])=>[name,p]))}${freshness(r.field_fetched_at)}</aside></div>
    <div id="race-table">${r.field_fetched_at===null?empty(t.noField,''):!entries.length?empty(t.emptyField,''):raceTable(data)}</div>
    </section>`;
}

function originBack(returnTo) {
  if (!returnTo) return '';
  const back = horseReturnRoute(returnTo);
  const labels = {home:t.backHome,analytics:t.backAnalytics,predictions:t.predictionResults,people:t.backPeople,horses:t.backHorses,horse:t.backHorse,person:t.backPerson,party:t.backParty,saved:t.backSaved,calendar:t.backCalendar,race:t.backRace,tracks:t.backTracks,track:t.backTrack};
  return link(back.name,back.params,`${icon('back')}${e(labels[back.name])}`,'back-link');
}

function selectFilter(name, label, values, selected = '') {
  return `<label>${e(label)}<select name="${e(name)}">${values.map(([value,text])=>`<option value="${e(value)}" ${value===selected?'selected':''}>${e(text)}</option>`).join('')}</select></label>`;
}

function breedOptions(codes) {
  // Several codes share one breed name.
  const names = new Map();
  for (const code of codes) {
    const name = t.breeds[code] || code;
    names.set(name,[...names.get(name) || [],code]);
  }
  return [...names].map(([name,group])=>[group.join(','),name]);
}

function directoryToolbar(kind, params, breeds = []) {
  const horses = kind === 'horses';
  const age = (name,label) => `<input type="number" name="${name}" min="0" max="60" value="${e(params[name]||'')}" placeholder="${e(label)}" aria-label="${e(`${t.age}, ${label}`)}">`;
  const filtered = ['breed','gender','min_age','max_age','upcoming','activity'].some(key=>params[key]) || (params.role || 'all') !== 'all';
  return `<form class="directory-toolbar" id="directory-filter" data-route="${kind}"><input id="directory-query" type="search" name="q" value="${e(params.q||'')}" aria-label="${e(horses?t.search:t.searchPerson)}" placeholder="${e(horses?t.searchPlaceholder:t.searchAllPeople)}" maxlength="200">
    <button type="button" class="filter-toggle" aria-expanded="false" aria-controls="directory-extra">${e(t.filters)}</button>
    <div id="directory-extra" class="directory-extra">${horses?`${selectFilter('breed',t.breed,[['',t.allBreeds],...breedOptions(breeds)],params.breed)}${selectFilter('gender',t.gender,[['',t.allGenders],...Object.entries(t.genders)],params.gender)}<fieldset><legend>${e(t.age)}</legend>${age('min_age',t.ageFrom)}${age('max_age',t.ageTo)}</fieldset><label class="check-filter"><input type="checkbox" name="upcoming" value="1" ${params.upcoming==='1'?'checked':''}>${e(t.onlyUpcoming)}</label>`
    :`${selectFilter('role',t.role,[['all',t.allRoles],['driver',t.drivers],['trainer',t.trainers],['owner',t.owners],['breeder',t.breeders]],params.role||'all')}${selectFilter('activity',t.activity,[['',t.allActivity],['past',t.pastActivity],['upcoming',t.upcoming]],params.activity)}`}
    ${filtered?link(kind,params.q?{q:params.q}:{},e(t.clearFilters),'text-link'):''}</div><button class="sr-only" tabindex="-1">${e(t.searchButton)}</button></form>`;
}

const horseDetail = h => [t.breeds[h.breed] || h.breed, h.age != null && t.yearsOld(h.age), t.genders[h.gender]?.toLowerCase()].filter(Boolean).join(' · ');
const careerCells = (row, keys, prefix = '') => keys.map(key=>`<td class="numeric" data-label="${e(t.analyticsMetrics[key])}">${e(format(['rate','money'].includes(key)?key:'count',row[prefix+key]))}</td>`).join('');

function nextCell(next) {
  if (!next) return `<td class="next-start none">${e(t.unknown)}</td>`;
  const when = `${dateText(next.date,{weekday:'short',year:undefined})}${next.time ? ` ${t.at(next.time)}` : ''}`;
  return `<td class="next-start">${raceEntity(next,e(when),{name:next.venue})}</td>`;
}

function directoryTable(rows, kind, params) {
  const horses = kind==='horses', role = params.role || 'all';
  const party = ['owner','breeder'].includes(role);
  // Both roles show side by side until one of them is chosen.
  const combined = !horses && role==='all';
  const metrics = ['starts','wins','rate','money'];
  const inRole = (r,key) => `<td class="numeric role-wins" data-label="${e(t.careerWins[key])}">${r[key+'_starts'] ? `<strong>${e(format('count',r[key+'_wins']))}</strong><small>${e(`${format('rate',r[key+'_rate'])}, ${t.startCount(format('count',r[key+'_starts']))}`)}</small>` : e(t.unknown)}</td>`;
  const columns = [['name',horses?t.horse:t.name],...(party?[['horses',t.horses]]:[['next_date',t.nextStart],['form',t.recentForm],
    ...(combined?[['driver_wins',t.careerWins.driver],['trainer_wins',t.careerWins.trainer]]:metrics.map(key=>[key,t.analyticsMetrics[key]]))])];
  return `<div class="table-scroll" tabindex="0" role="region" aria-label="${e(horses?t.horses:t.people)}"><table class="directory-table ${kind}"><thead><tr>${columns.map(([k,l])=>k==='form'?`<th scope="col"><span data-tip="${e(t.columnTips.form)}">${e(l)}</span></th>`:sortHeader(k,l,params)).join('')}${chevronHeader}</tr></thead><tbody>${rows.map(r=>{
    const name = r.name||t.unnamedPerson(r.id), group = ['owner','breeder'].includes(r.role);
    const detail = horses ? horseDetail(r) : [roleText(r.roles || [r.role]), group && !party && t.horseCountShort(r.horses)].filter(Boolean).join(' · ');
    return `<tr class="expandable" ${disclosure(horses?'horse':r.role,r.id,name,'',r.roles)}><td>${entity(horses?'horse':r.role,r.id,name,{size:'',detail:e(detail)})}</td>${party
      ?`<td class="numeric" data-label="${e(t.horses)}">${e(format('count',r.horses))}</td>`
      :`${nextCell(r.next)}<td class="recent-form">${formChips(r.recent,{person:!horses})}</td>${combined?inRole(r,'driver')+inRole(r,'trainer'):careerCells(r,metrics)}`}${chevronCell}</tr>`;
  }).join('')}</tbody></table></div>`;
}

async function directoryView(kind, params) {
  const role = params.role || 'all', party = ['owner','breeder'].includes(role);
  // A sort chosen for one role list keeps its meaning in the next one.
  if (role!=='all' && params.sort) params = {...params, sort:params.sort.replace(/^(driver|trainer)_/,'')};
  // Open on what matters now: horses racing next, the busiest people, the closest known names.
  if (!params.sort) params = {...params, ...(kind==='horses' && !params.q ? {sort:'next_date',dir:'asc'} : {sort:party?'horses':'entries',dir:'desc'})};
  const data = await api(`directory/${kind}`,{...params,today:todayInFinland()});
  return `<div class="directory-heading">${header(t[kind])}<span role="status">${e((kind==='horses'?t.horseCountShort:t.nameCount)(format('count',data.total)))}</span>${directoryToolbar(kind,params,data.breeds)}</div>
    ${data.rows.length?directoryTable(data.rows,kind,params):empty(t.noMatches,t.noMatchesHint)}${peoplePagination(kind,params,data,t.peoplePages)}`;
}

async function horsesView(params) { return directoryView('horses',params); }

function peoplePagination(name, params, data, label) {
  if (data.total <= data.limit) return '';
  const page = offset => ({...params, offset});
  return `<nav class="pagination" aria-label="${e(label)}">${data.offset ? link(name, page(Math.max(0, data.offset-data.limit)), e(t.previous), 'button') : '<span></span>'}<span>${e(t.page(data.offset+1, Math.min(data.offset+data.limit,data.total),data.total))}</span>${data.offset+data.limit<data.total ? link(name,page(data.offset+data.limit),e(t.next),'button') : '<span></span>'}</nav>`;
}

async function peopleView(params) { return directoryView('people',params); }

// One row of sections for a profile: its starts by period, then the other views.
function profileNav(name, params, data, views, extra = '') {
  const {id,role,returnTo,track} = params;
  const kept = Object.fromEntries(Object.entries({id,role,returnTo}).filter(([,value])=>value));
  const current = views.some(([section])=>section===params.section) ? params.section : data.period;
  const {summary} = data;
  const periods = [['upcoming',t.upcomingShort,summary.upcoming],['history',t.historyShort,summary.entries-summary.upcoming],
    ...(name==='person'?[['horses',t.relatedHorses,summary.horses]]:[])];
  const tab = (change,label,key) => link(name,{...kept,...change},label,key===current?'selected':'');
  const byTrack = ['upcoming','history'].includes(current);
  return `<div class="toolbar"><nav class="tabs" aria-label="${e(t.profileSections)}">${periods.map(([period,label,count])=>
    tab({period,...(track && period!=='horses'?{track}:{})},`${e(label)}<small>${e(format('count',count))}</small>`,period)).join('')}${views.map(([section,label])=>tab({section},e(label),section)).join('')}</nav>
    ${byTrack||extra?`<div class="toolbar-tools">${extra}${byTrack?`<form id="activity-filter" class="activity-filter">${selectFilter('track',t.track,[['',t.allTracks],...Object.entries(overview.tracks)],track)}<button class="sr-only" tabindex="-1">${e(t.apply)}</button></form>`:''}</div>`:''}</div>`;
}

function activityTable(rows, params, {horse = false, preview = false, role = ''} = {}) {
  const upcoming = params.period==='upcoming';
  const person = (s,key) => entity(key,s.data[`${key}Id`],s.data[`${key}Name`] || t.unknown);
  const type = s => s.data.startType && s.data.startType!=='TOTO' ? ` · ${t.types[s.data.startType]||s.data.startType}` : '';
  // A preview keeps the columns that fit beside its summary.
  const columns = [
    ['date',t.date,'start-date',s=>`${e(dateText(s.date))}<small>${e(s.race_data?.plannedTime||'')}</small>`],
    !horse && ['name',t.horse,'start-horse',s=>entity('horse',s.horse_id,s.data.horseName)],
    ['track',t.meeting,'start-track',s=>raceEntity(s,e(t.race(s.race_number)+type(s)),{name:s.meeting_data.formattedTrackName||s.city||s.track})+(s.meeting_data.canceled?badge(t.canceled,'warning'):upcoming&&s.absent?badge(t.absent,'warning'):'')],
    !upcoming && ['placing',t.placing,'start-place',s=>placeChip({...s.data,absent:s.absent})],
    !upcoming && ['time',t.kmTime,'numeric start-pace',s=>e(kilometerTime(s.data,t.unknown))],
    role!=='driver' && ['driver',t.driver,'start-driver',s=>person(s,'driver')],
    role!=='trainer' && (!preview || role && upcoming) && ['trainer',t.trainer,'start-trainer',s=>person(s,'trainer')],
    (horse || !preview || upcoming) && ['distance',t.distance,'numeric start-distance',s=>e(s.data.distance?`${s.data.distance} m`:t.unknown)],
    (!preview || upcoming) && ['number',t.number,'numeric start-number',s=>`<span class="cloth">${e(s.program_number)}</span>`],
    !upcoming && ['prize',t.prize,'numeric start-prize',s=>e(prizeText(s.data,s.prize))],
  ].filter(Boolean);
  return `<div class="table-scroll" tabindex="0" role="region" aria-label="${e(upcoming?t.upcoming:t.history)}"><table class="activity-table"><thead><tr>${columns.map(([key,label])=>preview?`<th scope="col"${columnStyle(key)}>${e(label)}</th>`:sortHeader(key,label,params)).join('')}${preview?'':chevronHeader}</tr></thead>
    <tbody>${rows.map(s=>`<tr ${preview?'':`class="expandable" ${disclosure('horse',s.horse_id,s.data.horseName,s.date)} data-entry="${e(JSON.stringify(s.data))}"`}>${columns.map(([,label,cls,cell])=>`<td class="${cls}" data-label="${e(label)}">${cell(s)}</td>`).join('')}${preview?'':chevronCell}</tr>`).join('')}</tbody></table></div>`;
}

// Horses of one person: their starts and wins together, then the horse's own career.
function linkedHorseTable(rows, params) {
  const day = value => value ? e(dateText(value)) : e(t.unknown);
  const number = (kind,value,label) => `<td class="numeric" data-label="${e(label)}">${e(format(kind,value))}</td>`;
  const columns = [['name',t.horse],['entries',t.sharedStarts],['wins',t.sharedWins],['last_date',t.lastStart],['next_date',t.nextStart]];
  return `<div class="table-scroll" tabindex="0" role="region" aria-label="${e(t.relatedHorses)}"><table class="linked-table shared"><thead><tr>${columns.map(([k,l])=>sortHeader(k,l,params,'')).join('')}<th scope="col" class="numeric"><span data-tip="${e(t.columnTips.money)}">${e(t.analyticsMetrics.money)}</span></th>${chevronHeader}</tr></thead><tbody>${rows.map(h=>`<tr class="expandable" ${disclosure('horse',h.id,h.name)}><td>${entity('horse',h.id,h.name,{detail:e(horseDetail(h))})}</td>${number('count',h.entries,t.sharedStarts)}${number('count',h.wins,t.sharedWins)}<td>${day(h.last_date)}</td><td>${day(h.next_date)}</td>${number('money',h.money,t.analyticsMetrics.money)}${chevronCell}</tr>`).join('')}</tbody></table></div>`;
}

function activityContent(data, params, horse = false) {
  return `${data.rows.length?(data.period==='horses'?linkedHorseTable(data.rows,params):activityTable(data.rows,{...params,period:data.period},{horse,role:horse?'':params.role})):empty(data.period==='upcoming'?t.noUpcoming:t.noHistory,'')}${peoplePagination(parseRoute(location.hash).name,{...params,period:data.period},data,t.startPages)}`;
}

function roleSwitch(data, {id,role,section,returnTo}) {
  if (data.roles.length < 2) return '';
  const kept = Object.fromEntries(Object.entries({section,returnTo}).filter(([,value])=>value));
  return `<nav class="tabs" aria-label="${e(t.role)}">${['driver','trainer'].map(key=>
    link('person',{id,role:key,...kept},e(t.asRole[key]),key===role?'selected':'')).join('')}</nav>`;
}

async function personView(params) {
  const today = todayInFinland(), {id,role} = params, onMap = params.section==='tracks';
  const [data, journey] = await Promise.all([api('activity',{...params,today}), onMap ? api('journey',{role,id,today}) : null]);
  const p = data.person, name = p.name || t.unnamedPerson(p.id);
  currentJourney = journey;
  const own = data.own_starts ? `<span data-tip="${e(t.ownStarts(format('count',data.own_starts)))}">${e(roleText(data.roles.map(r=>r.role)))}</span>` : e(roleText(data.roles.map(r=>r.role)));
  return `${originBack(params.returnTo||route('people'))}${profileHead(portrait(data.photo,p.role,p.id,name),name,`${own} · ${e(t.horseCountShort(format('count',data.summary.horses)))}`,data.career,saveButton(String(p.id),{role:p.role,name}))}
    ${profileNav('person',params,data,[['tracks',t.tracksAndYears]],roleSwitch(data,params))}
    ${onMap ? journeySection(journey,role) || empty(t.noJourney,'') : activityContent(data,params)}${pageSource(p.fetched_at)}`;
}

function relatedHorseTable(horses, sortable = false) {
  const metrics = ['starts','wins','money'];
  return `<div class="table-scroll" tabindex="0" role="region" aria-label="${e(t.relatedHorses)}"><table class="linked-table"><thead><tr>${sortable?sortHeader('name',t.horse):`<th scope="col">${e(t.horse)}</th>`}${metrics.map(key=>`<th scope="col" class="numeric"><span data-tip="${e(t.columnTips[key])}">${e(t.analyticsMetrics[key])}</span></th>`).join('')}${chevronHeader}</tr></thead><tbody>${horses.map(h=>`<tr class="expandable" ${disclosure('horse',h.id,h.name)}><td>${entity('horse',h.id,h.name,{detail:e(horseDetail(h))})}</td>${careerCells(h,metrics)}${chevronCell}</tr>`).join('')}</tbody></table></div>`;
}

async function partyView(params) {
  const data = await api('party',{...params,today:todayInFinland()});
  const p = data.party;
  const back = personReturnRoute(params.returnTo,p.role);
  const labels = {home:t.backHome,analytics:t.backAnalytics,people:t.backPeople,horse:t.backHorse,party:t.backParty,person:t.backPerson,race:t.backRace,calendar:t.backCalendar,saved:t.backSaved};
  return `${link(back.name,back.params,`${icon('back')}${e(labels[back.name])}`,'back-link')}${profileHead(avatar(p.role,p.id,p.name,'large'),p.name,`<span data-tip="${e(t.partyScope)}">${e(t[p.role])}</span> · ${e(t.horseCountShort(data.total))}`,null,saveButton(String(p.id),{role:p.role,name:p.name}))}
    ${relatedHorseTable(data.horses,true)}${peoplePagination('party',params,data,t.peoplePages)}${pageSource(p.fetched_at)}`;
}

function pedigreeBranches(parents) {
  return `<ul class="pedigree-branches">${['sire','dam'].map(role => {
    const p = parents[role];
    const known = p?.name || p?.id;
    return `<li>${known ? entity('horse',p.id,known,{detail:e(p.cycle ? t.pedigreeCycle : t[role])}) : `<span class="entity unknown"><span>${e(t.unknown)}<small>${e(t[role])}</small></span></span>`}${p && !p.cycle && Object.keys(p.parents).length ? pedigreeBranches(p.parents) : ''}</li>`;
  }).join('')}</ul>`;
}

// What the horse list and the profile know about a horse, as label and ready-made HTML.
function horseFacts(data, entry) {
  const p = data.profile?.data;
  const party = role => {
    const r = data.parties.find(x=>x.role===role);
    return r ? entity(role,r.id,r.label) : '';
  };
  return [[t.born, p?.birthDate && `${e(dateText(p.birthDate))}${p.birthDateAccurate === false ? `<small>${e(t.birthApproximate)}</small>` : ''}`],
    [t.gender, p?.gender && e(t.genders[p.gender] || p.gender)+(p.dead ? ` · ${e(t.dead)}` : '')],
    [t.coat, p?.color?.length > 1 && e(p.color)], [t.equipment, entry && e(equipmentText(entry).filter(Boolean).join(' · '))],
    [t.owner, party('owner')], [t.breeder, party('breeder')]].filter(([,value])=>value);
}
const factList = facts => facts.length ? `<dl class="fact-list">${facts.map(([label,value])=>`<div><dt>${e(label)}</dt><dd>${value}</dd></div>`).join('')}</dl>` : '';

function familySection(data, params) {
  const offspring = offspringSection(data.offspring,params);
  return `<div class="family${offspring ? ' with-offspring' : ''}"><section class="section"><h2>${e(t.pedigree)}</h2>${pedigreeBranches(data.pedigree)}</section>${offspring}</div>`;
}

function offspringSection(data, params) {
  const page = offset => link('horse',{...params,offspring_offset:offset},e(offset<data.offset ? t.previous : t.next),'button');
  if (!data.total) return '';
  return `<section class="offspring-section"><div class="section-heading"><h2>${e(t.offspring)}</h2><span>${e(data.total)}</span></div>${relatedHorseTable(data.horses,true)}${data.total>data.limit ? `<nav class="pagination" aria-label="${e(t.offspringPages)}">${data.offset ? page(Math.max(0,data.offset-data.limit)) : '<span></span>'}<span>${e(t.page(data.offset+1,Math.min(data.offset+data.limit,data.total),data.total))}</span>${data.offset+data.limit<data.total ? page(data.offset+data.limit) : '<span></span>'}</nav>` : ''}</section>`;
}

function savedState(read) {
  try { return read(localStorage); }
  catch { return { error: true }; }
}

function saveButton(id, person, following) {
  if (following === undefined) {
    following = person
      ? savedState(loadPeople).items?.some(p => samePerson(p, {...person, id}))
      : savedState(loadSaved).ids?.includes(id);
  }
  const attributes = person ? ` data-role="${e(person.role)}" data-name="${e(person.name)}"` : '';
  return `<button type="button" class="button" data-save="${e(id)}"${attributes} aria-pressed="${!!following}">${e(following ? t.removeSaved : t.follow)}</button>`;
}

function followedStarts(rows, {role, id}, upcoming) {
  const title = upcoming ? t.upcoming : t.latestStarts;
  const heading = `<h3>${e(title)} <span>${rows.length}</span></h3>`;
  if (!rows.length) return heading + `<p class="watch-empty">${e(upcoming ? t.noUpcoming : t.noHistory)}</p>`;
  const horse = role === 'horse';
  const columns = [t.date, t.meeting, horse ? t.driver : t.horse, upcoming ? t.distance : t.placing];
  function table(starts) {
    return `<div class="table-scroll watch-table"><table aria-label="${e(title)}"><thead><tr>${columns.map(label => `<th scope="col">${e(label)}</th>`).join('')}</tr></thead><tbody>${starts.map(s => {
      const r = s.data;
      const saved = {returnTo:route('saved')}, driver = !horse && r.driverName && !(['person','driver'].includes(role) && String(r.driverId) === id);
      const race = raceEntity(s, e(`${t.race(s.race_number)} · ${t.number} ${s.program_number}`), {name:s.venue,...saved});
      const runner = horse ? entity('driver',r.driverId,r.driverName || t.unknown,saved) : entity('horse',s.horse_id,r.horseName || s.horse_id,{...saved,detail:driver ? e(r.driverName) : ''});
      const status = s.canceled ? t.canceled : r.absent ? t.absent : '';
      const value = status || (r.distance ? r.distance + ' m' : t.unknown);
      const details = upcoming || status || !hasResult(r) ? '' : [kilometerTime(r,''), r.price != null && r.price !== '' ? prizeText(r) : ''].filter(Boolean).join(' · ');
      return `<tr><td><time datetime="${e(s.date)}">${e(dateText(s.date))}</time><small>${e(s.time || '')}</small></td><td>${race}</td><td>${runner}</td><td>${upcoming || status ? e(value) : placeChip(r)}${details ? `<small>${e(details)}</small>` : ''}</td></tr>`;
    }).join('')}</tbody></table></div>`;
  }
  return heading + table(rows.slice(0,5)) + (rows.length > 5 ? `<details><summary>${e(t.moreStarts(rows.length-5))}</summary>${table(rows.slice(5))}</details>` : '');
}

async function savedView() {
  const horses = savedState(loadSaved), people = savedState(loadPeople);
  const intro = header(t.saved);
  if (horses.error || people.error) return intro + empty(t.savedError, t.savedErrorHint);
  if (!horses.ids.length && !people.items.length) {
    return intro + empty(t.noSaved, t.noSavedHint, `<div class="follow-actions">${link('horses', {}, e(t.horses), 'button')}${link('people', {}, e(t.people), 'button')}</div>`);
  }
  const profiles = await api('followed', followedQuery(todayInFinland(), horses.ids, people.items));
  profiles.sort(compareFollowed);
  for (const {role,id,avatar:face} of profiles) if (face) rememberFaces({[role]:{[id]:face}});
  const cards = profiles.map(profile => {
    const {role, id, upcoming, recent} = profile;
    const person = people.items.find(p => samePerson(p, profile));
    const roles = profile.roles?.length ? profile.roles : [person?.role || role];
    const name = profile.name || person?.name || id;
    const missing = role === 'horse' && !profile.name;
    return `<article class="watch-card section"><header><h2>${missing ? e(t.savedMissing(id)) : entity(role === 'person' ? roles[0] : role,id,name,{returnTo:route('saved'),size:'medium',detail:e(roleText(roles))})}</h2>${saveButton(id,person,true)}</header>
      ${missing ? '' : `<div class="watch-periods"><section>${followedStarts(upcoming,profile,true)}</section><section>${followedStarts(recent,profile,false)}</section></div>`}</article>`;
  });
  return intro + `<div id="save-feedback" role="status"></div><div class="watch-list">${cards.join('')}</div>`;
}

const portrait = (photo, kind, id, name) => photo ? photoFigure(photo,name) : avatar(kind,id,name,'large');

async function horseView(params) {
  const family = params.section==='family', onMap = params.section==='tracks', today = todayInFinland();
  const [data, activity, journey] = await Promise.all([
    api('horse',{...params,section:family?'family':'activity',today}),
    api('activity',{...(family || onMap ? {id:params.id} : params),role:'horse',today}),
    onMap ? api('journey',{role:'horse',id:params.id,today}) : null,
  ]);
  currentJourney = journey;
  const h = data.horse, p = data.profile?.data;
  const age = p?.birthDate && Number(today.slice(0,4))-Number(p.birthDate.slice(0,4));
  // Its gender and colour already follow the name.
  const facts = factList(horseFacts(data).filter(([label])=>![t.gender,t.coat].includes(label))) || `<p class="muted">${e(data.profile_status === 'pending' ? t.profilePending : t.profileNotCollected)}</p>`;
  return `${originBack(params.returnTo||route('horses'))}${profileHead(portrait(data.photo,'horse',h.id,h.name),h.name,e([horseDetail({breed:h.breed,gender:p?.gender,age:age ?? null}),p?.color?.length>1&&p.color,p?.dead&&t.dead.toLowerCase()].filter(Boolean).join(' · ')),activity.career,saveButton(h.id),facts)}
    ${profileNav('horse',params,activity,[['tracks',t.tracksAndYears],['family',t.family]])}
    ${onMap?journeySection(journey,'horse') || empty(t.noJourney,''):family?familySection(data,params):activityContent(activity,params,true)}
    ${pageSource(h.fetched_at)}`;
}

function submitFilters(form) {
  if (!form.reportValidity()) return;
  const {name,params} = parseRoute(location.hash);
  const values = Object.fromEntries(new FormData(form));
  const next = form.id==='directory-filter'?{...values,sort:params.sort||'',dir:params.dir||''}:{...params,...values,offset:'0'};
  for (const key of Object.keys(next)) if (next[key]==='') delete next[key];
  const destination = route(form.dataset.route||name,next);
  if (destination===location.hash) render(false);
  else location.hash=destination;
}

function bind() {
  const main = document.querySelector('#main');
  applySizes(main);
  if (currentJourney) bindJourney(main,currentJourney);
  document.querySelector('#insight-filter select')?.addEventListener('change',event=>{
    const year = event.target.value;
    location.hash = route('analytics',year === 'all' ? {} : {year});
  });
  const predictionFilter = document.querySelector('#prediction-filter');
  predictionFilter?.addEventListener('submit', event => {
    event.preventDefault();
    const values = Object.fromEntries(new FormData(predictionFilter));
    const {params} = parseRoute(location.hash);
    if(params.version) values.version=params.version;
    predictionFilter.elements.to.setCustomValidity(values.to < values.from ? t.invalidRange : '');
    if(predictionFilter.reportValidity()) location.hash = route('predictions',values);
  });
  predictionFilter?.addEventListener('input',()=>predictionFilter.elements.to.setCustomValidity(''));
  const toggle = document.querySelector('.filter-toggle');
  toggle?.addEventListener('click',()=>toggle.setAttribute('aria-expanded',String(toggle.getAttribute('aria-expanded')!=='true')));
  const calendar = document.querySelector('#calendar-filter');
  calendar?.addEventListener('submit',event=>{
    event.preventDefault();
    const prior = parseRoute(location.hash).params;
    const params = {...(prior.sort?{sort:prior.sort,dir:prior.dir||'asc'}:{order:raceOrder(prior)}),...Object.fromEntries(new FormData(calendar))};
    calendar.elements.to.setCustomValidity(params.to<params.from?t.invalidRange:'');
    if (calendar.reportValidity()) location.hash=route('calendar',params);
  });
  calendar?.addEventListener('input',()=>calendar.elements.to.setCustomValidity(''));
  calendar?.querySelector('select')?.addEventListener('change',()=>calendar.requestSubmit());
  for (const form of document.querySelectorAll('#directory-filter,#activity-filter')) {
    form.addEventListener('submit',event=>{event.preventDefault();clearTimeout(searchTimer);submitFilters(form);});
    form.addEventListener('change',event=>{if(event.target.matches('select,[type="checkbox"]')){clearTimeout(searchTimer);submitFilters(form);}});
    form.addEventListener('input',event=>{
      if (!event.target.matches('input:not([type="checkbox"])')||event.isComposing) return;
      clearTimeout(searchTimer);
      generation++; controller?.abort();
      searchTimer=setTimeout(()=>submitFilters(form),250);
    });
    form.addEventListener('compositionend',()=>{clearTimeout(searchTimer);searchTimer=setTimeout(()=>submitFilters(form),250);});
  }
  document.querySelector('#retry')?.addEventListener('click',()=>render(true));
}

async function readPreview(kind, id, before = '') {
  const key = [kind,id,before,todayInFinland(),overview.last_fetched_at].join(':');
  const cached = previewCache.get(key);
  if(cached&&Date.now()-cached.time<30000) return cached.data;
  const data = await api('preview',{kind,id,today:todayInFinland(),...(before?{before}:{})});
  if(previewCache.size>=80) previewCache.delete(previewCache.keys().next().value);
  previewCache.set(key,{time:Date.now(),data});
  return data;
}

const openPage = (name, params) => link(name,{...params,returnTo:returnContext(location.hash)},`${e(t.fullPerson)}${icon('arrow')}`,'button');

// An opened row: who this is on the left, the latest starts in the rest of the width.
function previewCard(kind, data, name, sections, action) {
  return `<aside class="preview-card">${photoFigure(data.photo,name,true)}${sections.join('')}${action}</aside>`;
}

const previewStats = (career, listed) => career?.starts ? careerStats((listed || ['starts','wins','rate','money']).map(key=>[key,format(['rate','money'].includes(key)?key:'count',career[key])])) : '';
const latest = (data, options) => data.rows.length ? activityTable(data.rows,{period:data.period},{preview:true,...options}) : `<p class="muted">${e(t.noHistory)}</p>`;

function horsePreview(data, entry, people, roles, market, listed) {
  const {id,name} = data.horse;
  return `<div class="preview-layout">${previewCard('horse',data,name,[previewStats(data.activity.career,listed),factList(horseFacts(data,entry))],openPage('horse',{id}))}
    <section class="preview-main section"><h4>${e(t.latestStarts)}</h4>${latest({...data.activity,period:'history'},{horse:true})}${market}</section>
    ${roles.length ? `<section class="preview-people">${roles.map((role,i)=>startPerson(people[i],role,entry)).join('')}</section>` : ''}</div>`;
}

function personPreview(parts, listed) {
  const p = parts[0].person;
  const titled = parts.length > 1;
  return `<div class="preview-layout">${previewCard(p.role,parts[0],p.name,parts.map(part=>(titled?`<h4>${e(t.asRole[part.person.role])}</h4>`:'')+previewStats(part.career,listed)),openPage('person',{id:p.id,role:p.role}))}
    <section class="preview-main split">${parts.map(part=>`<div class="section"><h4>${e([titled && t.asRole[part.person.role], part.period==='upcoming'?t.upcoming:t.latestStarts].filter(Boolean).join(' · '))}</h4>${latest(part,{role:part.person.role})}</div>`).join('')}</section></div>`;
}

function partyPreview(data, role, id) {
  return `<div class="preview-main section">${relatedHorseTable(data.horses)}<div>${openPage('party',{role,id})}</div></div>`;
}

// The driver or the trainer of the opened start, with their own latest horses.
function startPerson(data, role, entry) {
  const name = entity(role,entry[`${role}Id`],entry[`${role}Name`],{detail:e(t[role])});
  if (!data) return `<section class="preview-person section">${name}<p class="muted">${e(t.error)}</p></section>`;
  return `<section class="preview-person section">${name}${previewStats(data.career)}<ul>${data.rows.slice(0,3).map(s=>`<li><time datetime="${e(s.date)}">${e(dateText(s.date,{year:undefined}))}</time>${entity('horse',s.horse_id,s.data.horseName,{size:'tiny'})}${data.period==='upcoming'?`<span>${e(s.race_data?.plannedTime||t.unknown)}</span>`:placeChip({...s.data,absent:s.absent})}</li>`).join('')}</ul></section>`;
}

let previewSerial=0;
async function toggleDetails(row) {
  if(row.getAttribute('aria-expanded')==='true') {
    row.nextElementSibling?.remove();row.setAttribute('aria-expanded','false');row.removeAttribute('aria-controls');row.classList.remove('expanded');return;
  }
  row.setAttribute('aria-expanded','true');row.classList.add('expanded');
  const preview=document.createElement('tr');preview.className='horse-preview';preview.id=`preview-${++previewSerial}`;
  row.setAttribute('aria-controls',preview.id);
  const span=row.children.length;
  preview.innerHTML=`<td colspan="${span}"><div role="status">${e(t.loading)}</div></td>`;row.after(preview);
  preview.style.setProperty('--preview-width',`${Math.max(220,row.closest('.table-scroll').clientWidth-32)}px`);
  const {kind,id,before}=row.dataset, ownRoles=row.dataset.roles.split(',');
  const entry=row.dataset.runner ? currentRace.entries.find(r=>String(r.horseId)===id)
    : row.dataset.entry ? JSON.parse(row.dataset.entry) : null;
  // The list row already shows most of the totals.
  const list=row.closest('.directory-table');
  const listed=list && (list.querySelector('#sort-money') ? ['podiums'] : ['podiums','money']);
  const roles=entry?['driver','trainer'].filter(role=>personReference(entry,role)):[];
  try {
    const [data,...people]=await Promise.all([readPreview(kind,id,before),...roles.map(role=>readPreview(role,personReference(entry,role).id).catch(()=>null))]);
    if(!preview.isConnected) return;
    let content;
    if(kind==='horse') content=horsePreview(data,entry,people,roles,row.dataset.runner?marketHistory(id):'',listed);
    else if(['driver','trainer'].includes(kind)) {
      const others=await Promise.all(ownRoles.filter(role=>role!==kind).map(role=>readPreview(role,id)));
      if(!preview.isConnected) return;
      content=personPreview([data,...others],listed);
    }
    else content=partyPreview(data,kind,id);
    preview.innerHTML=`<td colspan="${span}"><div class="preview-content">${content}</div></td>`;
  } catch(error) {
    if(error.name!=='AbortError'&&preview.isConnected) preview.innerHTML=`<td colspan="${span}"><div role="alert">${e(t.error)} <button type="button" class="button retry-preview">${e(t.retry)}</button></div></td>`;
  }
}

function sortTable(button) {
  const {name,params}=parseRoute(location.hash);
  const next={...params,...nextSort(name==='calendar'?raceSort(params):params,button.dataset.sort)};
  delete next.order;
  if(name!=='calendar') next.offset='0';
  if(name==='horse'&&params.section==='family')next.offspring_offset='0';
  if(!next.sort){delete next.sort;delete next.dir;}
  if(name!=='calendar'){location.hash=route(name,next);return;}
  history.replaceState(null,'',route(name,next));
  const table=document.querySelector('#race-table table'),body=table.tBodies[0];
  const rows=new Map([...body.querySelectorAll(':scope > tr[data-runner]')].map(row=>[row.dataset.runner,{row,preview:row.nextElementSibling?.classList.contains('horse-preview')?row.nextElementSibling:null}]));
  const shown=raceSort(next);
  for(const entry of orderEntries(currentRace.entries,shown,currentRace.form,currentRace.toto,currentRace.prediction)) {
    const item=rows.get(entry.horseId);body.append(item.row);if(item.preview)body.append(item.preview);
  }
  for(const control of table.querySelectorAll('[data-sort]')) {
    const key=control.dataset.sort,active=shown.sort===key;
    control.closest('th').setAttribute('aria-sort',active?shown.dir==='desc'?'descending':'ascending':'none');
    control.querySelector('span').textContent=active?shown.dir==='desc'?'↓':'↑':'↕';
    control.setAttribute('aria-label',t.sortColumn(control.childNodes[0].textContent,nextSort(shown,key).dir));
  }
  document.querySelectorAll('.race-tabs a,.quick-races a,.meeting-select,.week-arrow,#calendar-filter .tabs a,.meeting-browser .pagination a').forEach(anchor=>{
    const target=parseRoute(anchor.hash);delete target.params.order;delete target.params.sort;delete target.params.dir;
    if(next.sort)Object.assign(target.params,{sort:next.sort,dir:next.dir});anchor.href=route(target.name,target.params);
  });
}

// One tooltip serves the whole page. It follows the pointer without delay, or
// stands beside the element that has the keyboard.
let tipTarget, tipSize;
function placeTip(x, y) {
  const {width,height} = tipSize, gap = 14;
  const left = x+gap+width > window.innerWidth-8 ? x-gap-width : x+gap;
  const top = y+gap+height > window.innerHeight-8 ? y-gap-height : y+gap;
  document.querySelector('#chart-tip').style.transform = `translate(${Math.max(8,left)}px,${Math.max(8,top)}px)`;
}
function showTip(target, x, y) {
  if (!target?.dataset.tip) { hideTip(); return; }
  if (target !== tipTarget) {
    const tip = document.querySelector('#chart-tip');
    const [first,...rest] = target.dataset.tip.split('\n');
    const title = document.createElement(rest.length ? 'b' : 'span');
    title.textContent = first;
    tip.replaceChildren(title,...rest.flatMap(line=>['\n',line]));
    tip.hidden = false;
    tipTarget = target;
    tipSize = {width:tip.offsetWidth,height:tip.offsetHeight};
  }
  placeTip(x,y);
}
function hideTip() {
  tipTarget = undefined;
  const tip = document.querySelector('#chart-tip');
  if (tip) tip.hidden = true;
}
const followPointer = event => showTip(event.target.closest?.('[data-tip]'),event.clientX,event.clientY);
app.addEventListener('pointerover',followPointer);
app.addEventListener('pointermove',followPointer,{passive:true});
document.documentElement.addEventListener('mouseleave',hideTip);
app.addEventListener('focusin',event=>{
  const target = event.target.closest('[data-tip]');
  if (!target || !event.target.matches(':focus-visible')) { hideTip(); return; }
  const box = target.getBoundingClientRect();
  showTip(target,box.left,box.bottom-6);
});
window.addEventListener('scroll',hideTip,{passive:true,capture:true});

function saveFeedback(text, visible=false) {
  const line = document.querySelector('#save-feedback');
  line.classList.toggle('sr-only', !visible);
  line.textContent = text;
}

app.addEventListener('click',event=>{
  if(event.target.closest('[data-theme-toggle]')){window.toggleTheme();markTheme();return;}
  const sort=event.target.closest('[data-sort]');if(sort){sortTable(sort);return;}
  const save=event.target.closest('[data-save]');
  if(save) {
    try {
      const {save:id, role, name} = save.dataset;
      const active = role
        ? togglePerson(localStorage, {id, role, name}).some(p => samePerson(p, {id, role}))
        : toggleSaved(localStorage, id).includes(id);
      if(parseRoute(location.hash).name==='saved')render(true);
      else {
        save.setAttribute('aria-pressed',String(active));
        if (!save.classList.contains('bookmark')) save.textContent=active?t.removeSaved:t.follow;
        // The button already shows it. A visible line would push the table down.
        saveFeedback(active?t.savedDone:t.savedRemoved);
      }
    } catch(error){saveFeedback(error.message==='limit'?t.savedLimit:t.savedErrorHint,true);}
    return;
  }
  const retry=event.target.closest('.retry-preview');
  if(retry){const row=retry.closest('tr.horse-preview').previousElementSibling;toggleDetails(row);toggleDetails(row);return;}
  if(event.target.closest('a,button,input,select,label,summary,details')||event.ctrlKey||event.metaKey||event.shiftKey||event.altKey||window.getSelection()?.toString())return;
  const row=event.target.closest('tr.expandable');
  if(row)toggleDetails(row);
});

app.addEventListener('keydown',event=>{
  if(event.key==='Escape') hideTip();
  const row=event.target;
  if(row.matches('tr.expandable')&&['Enter',' '].includes(event.key)) {
    event.preventDefault();toggleDetails(row);
  }
});

async function render(focus = false) {
  controller?.abort();
  controller = new AbortController();
  const turn = ++generation;
  clearTimeout(searchTimer);
  if(parseRoute(location.hash).name==='race') history.replaceState(null,'',calendarRaceRoute(parseRoute(location.hash).params));
  const { name, params } = parseRoute(location.hash);
  const nextRoute = { name, params };
  const inPlace = sameView(renderedRoute, nextRoute)
    && (name !== 'coverage' || ('offset' in params) === ('offset' in renderedRoute.params));
  if (!document.querySelector('#main')) shell();
  const started = traffic?.start();
  const main = document.querySelector('#main');
  const active = document.activeElement;
  const selection = active.matches('input[type=search]') ? [active.selectionStart,active.selectionEnd] : null;
  const focusKey = { id: active.id, href: active.getAttribute('href'), name: active.getAttribute('name'),
    label: active.textContent,
    region: active.closest('.race-tabs') ? '.race-tabs' : active.closest('.quick-races') ? '.quick-races'
      : active.closest('.pagination') ? '.pagination' : '' };
  const filtersOpen = document.querySelector('.filter-toggle')?.getAttribute('aria-expanded') === 'true';
  const datesOpen = document.querySelector('.custom-dates')?.open;
  const position = { x: window.scrollX, y: window.scrollY };
  const regions = ['.meeting-browser', '.meeting-list', '.race-tabs', '#race-table .table-scroll'];
  const scrolls = regions.map(selector => {
    const el = document.querySelector(selector);
    return { selector, x: el?.scrollLeft || 0, y: el?.scrollTop || 0 };
  });
  // Keep the old content while loading and enough room below the viewport to
  // preserve its position, without retaining a long directory's blank tail.
  if (inPlace) main.style.setProperty('--preserved-height', `${Math.max(0, position.y + window.innerHeight - main.offsetTop)}px`);
  document.querySelector('#main').setAttribute('aria-busy', 'true');
  try {
    // Keep Helsinki time anchored to the server. Only the archive page shows the
    // totals, so other pages refresh them alongside their own request.
    if (!overview || name === 'coverage') {
      await readOverview();
      if (turn !== generation) return;
    } else if (Date.now() - overviewRead > 60000) readOverview().catch(() => {});
    previewCache.clear();
    currentJourney = null;
    const views = { home: homeView, analytics: analyticsView, predictions: predictionResultsView, calendar: calendarView, meeting: meetingView, tracks: tracksView, track: trackView, horses: horsesView, horse: horseView, saved: savedView, coverage: coverageView, people: peopleView, person: personView, party: partyView };
    if (!views[name]) throw Object.assign(new Error('Unknown page'), { status: 404 });
    const content = await views[name](params);
    if (turn !== generation) return;
    renderedRoute = nextRoute;
    main.innerHTML = content;
    main.removeAttribute('aria-busy');
    if (!inPlace) main.style.removeProperty('--preserved-height');
    markNavigation(name);
    hideTip();
    document.title = `${document.querySelector('h1').textContent} · ${t.brand}`;
    bind();
    if (inPlace) {
      if (filtersOpen) document.querySelector('.filter-toggle')?.setAttribute('aria-expanded','true');
      const dates = document.querySelector('.custom-dates'); if(dates) dates.open=!!datesOpen;
      for (const {selector,x,y} of scrolls) {
        const el = document.querySelector(selector);
        if (el) { el.scrollLeft = x; el.scrollTop = y; }
      }
      const target = focusKey.id ? document.getElementById(focusKey.id)
        : focusKey.href ? [...main.querySelectorAll(focusKey.region ? `${focusKey.region} a` : 'a')].find(el => el.getAttribute('href') === focusKey.href
          || (focusKey.region === '.pagination' && el.textContent === focusKey.label))
        : focusKey.name ? [...main.querySelectorAll('[name]')].find(el => el.name === focusKey.name) : null;
      if (target) { target.focus({preventScroll:true}); if(selection&&target.type==='search')target.setSelectionRange(...selection); }
      else if (focus) main.focus({preventScroll:true});
      window.scrollTo(position.x, position.y);
    } else if (focus) {
      document.querySelector('h1').focus({preventScroll:true});
      window.scrollTo(0, 0);
    }
    for (const selector of ['.meeting-card.selected','.race-tabs .selected']) {
      const item = document.querySelector(selector);
      if (!item) continue;
      const list = item.parentElement;
      if (list.scrollWidth > list.clientWidth) {
        if (item.offsetLeft < list.scrollLeft || item.offsetLeft + item.offsetWidth > list.scrollLeft + list.clientWidth)
          list.scrollLeft = item.offsetLeft - 14;
      } else if (!inPlace && selector === '.meeting-card.selected') {
        list.closest('.meeting-browser').scrollTop = item.offsetTop;
      }
    }
  } catch (error) {
    if (turn !== generation || error.name === 'AbortError') return;
    traffic?.failed();
    document.querySelector('#main').removeAttribute('aria-busy');
    document.title = `${error.status === 404 ? t.notFound : t.error} · ${t.brand}`;
    document.querySelector('#main').innerHTML = `<div role="alert">${empty(error.status === 404 ? t.notFound : t.error, error.status === 404 ? t.notFoundHint : t.errorHint, `<button class="button primary" id="retry">${e(t.retry)}</button>${link('calendar', {}, e(t.backCalendar), 'button')}`)}</div>`;
    bind();
    return;
  }
  traffic?.commit(name, started, inPlace);
}
window.addEventListener('resize',()=>{for(const preview of document.querySelectorAll('tr.horse-preview'))preview.style.setProperty('--preview-width',`${Math.max(220,preview.closest('.table-scroll').clientWidth-32)}px`);});
window.addEventListener('hashchange', () => render(true));
document.querySelector('.skip').addEventListener('click', event => {
  event.preventDefault();
  document.querySelector('#main').focus();
});
render();
