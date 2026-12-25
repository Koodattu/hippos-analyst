import { loadSaved, toggleSaved, loadPeople, togglePerson, samePerson, followedQuery } from './saved.mjs';
import { trackMap } from './track-map.mjs';
import { coverageReport, predictionReport, study, liveComparison } from './reports.mjs';
import { photoFigure, handlePhotoError, avatar, rememberFaces } from './photos.mjs';
import { icon, link, dateText, badge, empty, format, raceMeta, roleText } from './ui.mjs';
import { homePage } from './home.mjs';
import { analyticsTabs, applySizes, bindJourney, insightsPage, journeySection } from './insights.mjs';
import { searchDialog, bindSearch } from './search.mjs';
import { fi as t } from './locales/fi.mjs';
import { escapeHtml as e, localDay, addDays, route, parseRoute, dateRange, orderEntries, coverageState, kilometerTime, isWinner, hasResult, resultText, calendarSelection, calendarParams, calendarPage, raceOrder, horseReturnRoute, personReturnRoute, personReference, compareFollowed, returnContext, sameView, runnerPrediction, runnerMarket, equipmentCodes, nextSort, calendarRaceRoute, showRaceDistance, podiumPlace } from './model.mjs';

const app = document.querySelector('#app');
app.addEventListener('error', handlePhotoError, true);
let overview, clockOffset, controller, generation = 0, currentRace, currentJourney, renderedRoute, searchTimer;
const todayInFinland = () => localDay(new Date(Date.now() + clockOffset));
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
  rememberFaces(data.avatars);
  return data;
}

// One list drives the desktop bar, the phone's tab bar and its menu.
const pages = [
  ['home', t.home, 'home'], ['calendar', t.calendarNav, 'calendar'], ['horses', t.horses, 'horseshoe'],
  ['people', t.people, 'people'], ['tracks', t.tracks, 'pin'], ['analytics', t.analytics, 'analytics'],
  ['saved', t.savedNav, 'bookmark'], ['predictions', t.predictionNav, 'target'], ['coverage', t.coverageNav, 'archive'],
];
const tabBar = ['home','calendar','horses','analytics'];
const sections = {meeting:'calendar', race:'calendar', track:'tracks', horse:'horses', person:'people', party:'people'};

function shell() {
  const item = ([target, label, symbol]) => `<a href="${e(route(target))}" class="nav-link">${icon(symbol)}<span>${e(label)}</span></a>`;
  const themeButton = `<button type="button" class="icon-button theme-toggle" data-theme-toggle aria-label="${e(t.themeDark)}">${icon('moon')}${icon('sun')}</button>`;
  app.innerHTML = `<header class="app-header"><a href="#/home" class="brand">${icon('trackMark')}<span translate="no">${e(t.brand)}</span></a>
    <nav class="main-nav" aria-label="${e(t.primaryNav)}">${pages.map(item).join('')}</nav>
    <div class="header-tools"><button type="button" class="search-button" data-open-search aria-label="${e(t.searchOpen)}" aria-keyshortcuts="Control+K">${icon('search')}<span>${e(t.searchOpen)}</span></button>${themeButton}</div>
    </header>
    <main id="main" tabindex="-1"><div class="loading" role="status">${e(t.loading)}</div></main>
    <nav class="tab-bar" aria-label="${e(t.primaryNav)}">${pages.filter(([target])=>tabBar.includes(target)).map(item).join('')}
      <button type="button" class="nav-link" popovertarget="more-menu">${icon('more')}<span>${e(t.more)}</span></button></nav>
    <nav id="more-menu" class="more-menu" popover aria-label="${e(t.more)}">${pages.filter(([target])=>!tabBar.includes(target)).map(item).join('')}</nav>
    ${searchDialog()}<div id="chart-tip" role="status" hidden></div>`;
  markTheme();
  bindSearch({today:todayInFinland, tracks:()=>overview?.tracks || {}});
}

function markTheme() {
  document.querySelector('[data-theme-toggle]').setAttribute('aria-pressed',String(document.documentElement.dataset.theme === 'dark'));
}

function markNavigation(name) {
  const section = sections[name] || name;
  for (const el of document.querySelectorAll('a.nav-link')) {
    const selected = parseRoute(el.hash).name === section;
    el.classList.toggle('active', selected);
    if (selected) el.setAttribute('aria-current','page');
    else el.removeAttribute('aria-current');
  }
  document.querySelector('.tab-bar button').classList.toggle('active', !tabBar.includes(section));
  document.querySelector('#more-menu').hidePopover?.();
}

async function homeView() {
  const today = todayInFinland();
  const horses = savedState(loadSaved), people = savedState(loadPeople);
  const params = followedQuery(today, horses.ids || [], people.items || []);
  const [data, followed] = await Promise.all([api('home',{today}), params.size > 1 ? api('followed',params) : null]);
  const clock = new Intl.DateTimeFormat('en-GB',{hour:'2-digit',minute:'2-digit',timeZone:'Europe/Helsinki'}).format(new Date(Date.now()+clockOffset));
  return homePage(data,{today,clock,followed});
}

function header(title, description = '', eyebrow = '', extra = '') {
  return `<div class="page-heading"><div>${eyebrow ? `<div class="eyebrow">${eyebrow}</div>` : ''}<h1 tabindex="-1">${e(title)}</h1>${description ? `<p>${e(description)}</p>` : ''}</div>${extra}</div>`;
}

function note(text) {
  return `<details class="data-note"><summary>${e(t.aboutData)}</summary><p>${e(text)}</p></details>`;
}

function stats(items) {
  return `<div class="stats">${items.map(([value, label]) => `<div class="stat"><strong>${e(value)}</strong><span>${e(label)}</span></div>`).join('')}</div>`;
}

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
    } else detail = `<div class="selected-heading"><h2>${e(trackName(m))}</h2><p>${e(dateText(m.date))}</p></div>${empty(t.noRaces, t.noRacesHint)}`;
  }
  const sorting = params.sort ? {sort:params.sort,dir:params.dir||'asc'} : {order:raceOrder(params)};
  const changeWeek = delta => ({ ...sorting, from: addDays(range.from, delta), to: addDays(range.to, delta), track: params.track || '' });
  return `${originBack(params.returnTo)}<h1 class="sr-only" tabindex="-1">${e(t.calendar)}</h1>
<div class="calendar-workspace"><section class="meeting-browser" aria-label="${e(t.selectMeeting)}"><div class="meeting-controls"><div class="meeting-browser-heading"><h2>${e(t.meetingHeading)}</h2><span class="meeting-range" title="${e(dateText(range.from))}–${e(dateText(range.to))}">${e(dateText(range.from,{year:undefined}))}–${e(dateText(range.to,{year:undefined}))}</span><div><button type="button" class="filter-toggle" aria-expanded="false" aria-controls="calendar-filter">${e(t.filters)}</button>${link('calendar', changeWeek(-7), icon('back') + `<span class="sr-only">${e(t.earlier)}</span>`, 'week-arrow')}${link('calendar', changeWeek(7), icon('arrow') + `<span class="sr-only">${e(t.later)}</span>`, 'week-arrow')}</div></div>

    <form id="calendar-filter" class="filters sidebar-filters"><div class="segmented">${link('calendar', { ...sorting, track: params.track || '' }, e(t.near), params.range !== 'all' && !params.from ? 'selected' : '')}${link('calendar', { ...sorting, from: addDays(today, -6), to: today, track: params.track || '' }, e(t.lastWeekShort))}${link('calendar', { ...sorting, range: 'all', track: params.track || '' }, e(t.archiveShort), params.range === 'all' ? 'selected' : '')}</div>
    <label class="track-filter"><span class="sr-only">${e(t.track)}</span><select name="track"><option value="">${e(t.allTracks)}</option>${Object.entries(overview.tracks).map(([code, label]) => `<option value="${e(code)}" ${code === params.track ? 'selected' : ''}>${e(label)}</option>`).join('')}</select></label>
    <details class="custom-dates"><summary>${e(t.customDates)}</summary><div class="date-fields"><label>${e(t.from)}<input name="from" type="date" value="${e(range.from)}" required></label><label>${e(t.to)}<input name="to" type="date" value="${e(range.to)}" required></label><button type="submit" class="button primary">${e(t.apply)}</button></div></details></form></div>
    ${pages}<div class="meeting-list">${data.meetings.map(m => {
      const selected = selection.meeting.date === m.date && selection.meeting.track === m.track;
      return `<article class="meeting-card${selected ? ' selected' : ''}"><a class="meeting-select" href="${e(route('calendar', calendarParams(params,m,calendarSelection([m],{},today).number)))}" ${selected ? 'aria-current="true"' : ''}><div class="meeting-meta"><span class="meeting-date"><strong>${e(dateText(m.date, { weekday: 'short', year: undefined }))}</strong>${m.date === today ? badge(t.today, 'accent') : m.date === addDays(today, 1) ? badge(t.tomorrow, 'accent') : ''}</span><span>${e(m.start_time ? t.at(m.start_time.slice(0, 5)) : t.unknown)}</span></div><h3>${e(trackName(m))}</h3>${m.name ? `<p class="meeting-name">${e(m.name)}</p>` : ''}${m.canceled ? badge(t.canceled, 'warning') : ''}</a>
      <div class="quick-races" aria-label="${e(t.raceHeading)}">${m.races.map(r => `<a href="${e(route('calendar', calendarParams(params, m, r.number)))}" aria-label="${e(t.directRace(r.number))}" ${selected && selection.number === r.number ? 'aria-current="true"' : ''}>${e(r.number)}</a>`).join('')}</div></article>`;
    }).join('')}</div></section><section class="selected-race" id="selected-race" aria-label="${e(t.selectedMeeting)}" tabindex="-1">${data.meetings.length ? detail : empty(t.empty, t.emptyHint, link('calendar', { ...sorting, range: 'all', track: params.track || '' }, e(t.archive), 'button'))}</section></div>`;
}

async function predictionResultsView(params) {
  const today = todayInFinland();
  const filters = {from:params.from || addDays(today,-30),to:params.to || today,mode:params.mode || (params.from || params.to ? 'backtest' : 'forecast')};
  const scope = params.from || params.to ? {} : {scope:'recorded'};
  if(params.version) filters.version=params.version;
  const data = await api('predictions/results',{...filters,...scope,offset:params.offset || '0'});
  const replay = data.simulation && params.study && !params.mode;
  const intro = header(t.predictionResults) + (data.simulation ? `<nav class="study-nav report-tabs" aria-label="${e(t.predictionMode)}">
    ${link('predictions',{mode:'forecast'},e(t.forecastMode),!replay&&filters.mode==='forecast'?'selected':'')}
    ${link('predictions',{study:'year'},e(t.studyNav),replay?'selected':'')}
    ${link('predictions',{mode:'backtest'},e(t.oldTest),!replay&&filters.mode==='backtest'?'selected':'')}
  </nav>` : '');
  if (replay) return intro+study(data,params.study,overview.tracks,dateText);
  filters.from = data.from;
  filters.to = data.to;
  const summary = data.summary;
  const probability = value => value == null ? t.unknown : percent(value);
  const decimal = oddsText;
  const horse = runner => link('horse',{id:runner.id,returnTo:returnContext(location.hash)},e(runner.name));
  return `${intro}
    ${data.versions?.length ? `<nav class="study-nav versions" aria-label="${e(t.modelRecords)}">${data.versions.filter(v=>filters.mode==='forecast'||v.version!==4).map(v=>
      link('predictions',{mode:filters.mode,version:v.id},e(t.versionLabel(v.version,dateText(v.train.end),format('count',v.train.races))),v.id===data.model_id?'selected':'')).join('')}</nav>` : ''}
    <form id="prediction-filter" class="filters"><label>${e(t.from)}<input name="from" type="date" value="${e(filters.from)}" required></label><label>${e(t.to)}<input name="to" type="date" value="${e(filters.to)}" required></label><label>${e(t.predictionMode)}<select name="mode"><option value="backtest" ${filters.mode==='backtest'?'selected':''}>${e(t.predictionBacktest)}</option><option value="forecast" ${filters.mode==='forecast'?'selected':''}>${e(t.forecastMode)}</option></select></label><button class="button primary">${e(t.apply)}</button></form>
    ${data.paired ? liveComparison(data.paired)+'<h2 class="results-heading">'+e(t.catDetails(data.versions?.find(v=>v.id===data.model_id)?.version))+'</h2>' : ''}
    <p class="prediction-note">${e(filters.mode==='backtest'?t.predictionRetrospective:t.predictionProspective)} ${data.fit_cutoff?e(t.predictionCutoff(dateText(data.fit_cutoff))):''}</p>
    ${predictionReport(data,dateText)}
    ${data.rows.length?`<h2 class="results-heading">${e(t.predictionRows)}</h2><div class="table-scroll" tabindex="0" role="region" aria-label="${e(t.predictionResults)}"><table class="prediction-results-table"><thead><tr>${['date','meeting','predictionPick','winProbability','modelOdds','predictionWinner','predictionOutcome','favorite'].map(staticHeader).join('')}</tr></thead><tbody>${data.rows.map(row=>`<tr><td>${e(dateText(row.date))}</td><td>${link('race',{date:row.date,track:row.track,number:row.number,sort:'prediction',dir:'desc',returnTo:returnContext(location.hash)},`${e(overview.tracks[row.track]||row.track)}<small>${e(t.race(row.number))}</small>`)}</td><td data-label="${e(t.predictionPick)}">${row.picks.map(horse).join('<br>')}</td><td class="numeric">${e(probability(row.picks[0].probability))}</td><td class="numeric" data-label="${e(t.modelOdds)}">${e(decimal(row.picks[0].model_odds))}</td><td data-label="${e(t.predictionWinner)}">${horse(row.winner)}<small>${e(probability(row.winner.probability))} · ${e(t.predictionRank(row.winner_rank))}</small></td><td>${badge(row.hit_credit===1?t.predictionHit:row.hit_credit>0?t.predictionTie:t.predictionMiss,row.hit_credit>0?'success':'')}</td><td data-label="${e(t.favorite)}">${row.favorites.map(horse).join('<br>') || e(t.unknown)}</td></tr>`).join('')}</tbody></table></div>${peoplePagination('predictions',filters,data,t.predictionResults)}`:empty(t.predictionNoResults,t.predictionNoResultsHint)}
    <details class="prediction-note"><summary>${e(t.predictionMetrics)}</summary><p>${e(t.predictionMetricText(decimal(summary.log_loss),decimal(summary.brier),decimal(summary.market_log_loss),summary.market_races||0))}</p><p>${e(t.predictionOddsMeaning)}</p></details>`;
}

async function coverageView(params) {
  if (params.offset === undefined) {
    const data = await api('coverage',{view:'summary'});
    const period = data.years.length ? dateText(data.years.at(-1).first)+'–'+dateText(data.years[0].last) : t.noCoverage;
    return `${header(t.coverageTitle,period,'',freshness(data.updated))}
      ${coverageReport(data,overview.tracks,dateText)}
      ${overview.toto?.targets ? `<details class="toto-coverage"><summary>${e(t.totoTitle)} · ${e(t.earlyOdds(overview.toto.early_races))}</summary>
        <p>${e(t.totoCount(overview.toto.matched, overview.toto.observations))} · ${e(t.queue(overview.toto.pending))}</p>
        <p>${e(t.earlyOddsHint)}</p>
        ${overview.toto.unmatched ? `<p>${e(t.totoUnmatched)}: ${overview.toto.unmatched}</p>` : ''}${freshness(overview.toto.last_fetched_at)}</details>` : ''}`;
  }
  const data = await api('coverage', {offset:params.offset});
  return `${header(t.dayDetails,'','',link('coverage',{},e(t.toSummary),'button'))}
    ${note(t.coverageMeaning + " " + t.sourceTime + " " + t.localHint)}
    ${data.days.length ? `<div class="table-scroll" tabindex="0" role="region" aria-label="${e(t.coverageTitle)}"><table class="coverage-table"><thead><tr>${['date','collectionState','meetingHeading','racecard','calendarUpdated'].map(staticHeader).join('')}</tr></thead><tbody>${data.days.map(day => `<tr><td>${link('calendar', {from:day.date,to:day.date}, e(dateText(day.date)))}</td><td>${e(t[coverageState(day)])}${day.status === 'failed' ? `<small>${e(t.failed)}</small>` : day.status === 'pending' && day.fetched_at !== null ? `<small>${e(t.refreshPending)}</small>` : ''}</td><td class="numeric">${day.fetched_at === null ? t.unknown : e(day.meetings)}</td><td>${day.fetched_at === null ? t.unknown : e(t.fields(day.fields, day.races))}${day.missing_lists ? `<small>${e(t.missingLists(day.missing_lists))}</small>` : ''}</td><td>${e(timestamp(day.fetched_at))}</td></tr>`).join('')}</tbody></table></div>` : empty(t.noCoverage, t.noCoverageHint)}
    <div class="pagination">${data.offset ? link('coverage', {offset:Math.max(0,data.offset-data.limit)}, e(t.previous), 'button') : '<span></span>'}<span>${e(t.page(data.total ? data.offset+1 : 0, Math.min(data.offset+data.limit,data.total),data.total))}</span>${data.offset+data.limit<data.total ? link('coverage',{offset:data.offset+data.limit},e(t.next),'button') : '<span></span>'}</div>`;
}

async function analyticsView(params) {
  // Older links and leaderboard state always name at least one of these.
  if (!['role','metric','period'].some(key=>params[key]))
    return insightsPage(await api('insights',{today:todayInFinland(),...(params.year ? {year:params.year} : {})}));
  const data = await api('analytics',{...params,today:todayInFinland()});
  const {role,metric,period,leaders,coverage} = data;
  const filters = {role,metric,period};
  const navigate = (change,label,cls='') => link('analytics',{...filters,...change},label,cls);
  const show = (key,value) => format(['rate','money'].includes(key) ? key : 'count',value);
  const roles = {horse:t.horses,trainer:t.trainers,driver:t.drivers};
  const columns = Object.entries(t.analyticsMetrics);
  // Keep the selected measure next to the name, including on narrow screens.
  columns.unshift(...columns.splice(columns.findIndex(([key])=>key===metric),1));
  const tiles = Object.entries(t.analyticsLeaders).filter(([key])=>leaders[key]).map(([key,label])=>{
    const row = leaders[key];
    return navigate({metric:key},`<span>${e(label)}</span><strong>${e(show(key,row[key]))}</strong>
      <span>${e(row.name || row.id)}${row.ties>1 ? ` ${e(t.analyticsTies(row.ties-1))}` : ''}</span>`,'analytics-leader');
  }).join('');
  const returnTo = route('analytics',{...filters,offset:data.offset});
  const rows = data.rows.map(row=>{
    const profile = role === 'horse' ? link('horse',{id:row.id,returnTo},e(row.name || row.id),'horse-name')
      : link('person',{id:row.id,role,returnTo},e(row.name || row.id),'horse-name');
    return `<tr><td class="numeric rank"><span class="place" data-podium="${row.rank<=3?row.rank:''}">${e(row.rank)}</span></td><th scope="row"><div class="identity">${avatar(role,row.id,row.name)}${profile}</div></th>${columns.map(([key])=>
      `<td class="numeric${key===metric?' ranked':''}">${e(show(key,row[key]))}</td>`).join('')}</tr>`;
  }).join('');
  const range = coverage.races ? t.analyticsCoverage(show('count',coverage.races),dateText(coverage.first),dateText(coverage.last)) : '';
  return `<section class="analytics-view">${header(t.analytics,range)}
    ${analyticsTabs(role,{metric,period})}
    <div class="analytics-filters"><nav class="segmented" aria-label="${e(t.analyticsPeriod)}">${Object.entries(t.analyticsPeriods).map(([key,label])=>
      navigate({period:key},e(label),key===period?'selected':'')).join('')}</nav></div>
    ${tiles ? `<details class="leader-summary"><summary>${e(t.analyticsSummary)}</summary><div class="analytics-leaders">${tiles}</div></details>` : ''}
    ${role!=='horse' ? `<p class="analytics-caption">${e(t.analyticsPersonMoney)}</p>` : ''}
    ${metric==='rate' ? `<p class="analytics-caption">${e(t.analyticsMinStarts(data.rate_min_starts))}</p>` : ''}
    <div class="table-scroll" tabindex="0" role="region" aria-label="${e(roles[role])}"><table class="leaderboard"><thead><tr>
    <th scope="col" class="numeric">${e(t.analyticsRank)}</th><th scope="col">${e(t[role])}</th>
    ${columns.map(([key,label])=>`<th scope="col" class="numeric"${key===metric?' aria-sort="descending"':''}>${navigate({metric:key},e(label)+(key===metric?' ↓':''))}</th>`).join('')}</tr></thead>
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
  if (!image) return `<div class="track-no-photo">${icon('pin')}<p>${e(t.noTrackPhoto)}</p></div>`;
  const credit = image.author ? [image.author,image.year].filter(Boolean).join(' · ') : t.trackImageSource(image.publisher);
  const license = image.license_url ? ` · ${externalLink(image.license_url,image.license)}` : '';
  const modification = image.rights_status === 'not-specified' ? t.trackImageUnchanged : t.imageResized;
  return `<figure class="track-photo"><img src="${e(image.path)}" width="${image.width}" height="${image.height}" alt="${e(t.trackPhotoAlt(track.name))}"><figcaption>${externalLink(image.source, credit)}${license}<span>${e(modification)}</span></figcaption></figure>`;
}

function trackCard(track, returnTo) {
  const city = track.city && track.city !== track.name ? `<span>${e(track.city)}</span>` : '';
  const photo = track.image ? `<img class="track-card-photo" src="${e(track.image.path)}" alt="" loading="lazy">` : '';
  return link('track', {id:track.id, returnTo}, `${photo}<div class="track-card-body">
    <div class="track-card-heading"><h2>${e(track.name)}</h2><b>${e(track.code)}</b></div>
    ${city}${track.address ? `<small>${e(track.address)}</small>` : ''}
    ${track.next_date ? `<small class="track-card-next">${icon('calendar')}${e(t.nextTrackMeeting(dateText(track.next_date)))}</small>` : ''}</div>`, 'track-card');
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
  const facts = [[t.trackLocation, track.city], [t.trackAddress, track.address], [t.trackCode, track.code],
    [t.trackCategory, t.trackCategories[track.category] || track.category]];
  if (track.racing_city && track.racing_city !== track.city) facts.push([t.racingCity, track.racing_city]);
  const technical = track.technical;
  const tabs = ['upcoming', 'history'].map(period => link('track', {...params, period, offset: 0},
    e(`${period === 'upcoming' ? t.upcomingShort : t.historyShort} (${data[`${period}_count`]})`), data.period === period ? 'selected' : '')).join('');
  return `${originBack(params.returnTo || route('tracks'))}${header(track.name, track.description || '', `${e(track.city || '')} · ${e(track.code)}`)}
    <div class="track-profile"><section class="track-facts"><h2>${e(t.trackFacts)}</h2><dl>${facts.map(([label,value]) => `<dt>${e(label)}</dt><dd>${e(value || t.unknown)}</dd>`).join('')}</dl>
      <div class="track-links">${track.website ? externalLink(track.website, t.trackWebsite) : ''}${coords ? externalLink(`https://www.openstreetmap.org/?mlat=${coords.latitude}&mlon=${coords.longitude}#map=15/${coords.latitude}/${coords.longitude}`, t.trackMap) : ''}</div>
      ${technical ? `<h3>${e(t.trackTechnical)}</h3><dl>${Object.keys(t.trackDimensions).filter(key => technical[key] != null).map(key => `<dt>${e(t.trackDimensions[key])}</dt><dd>${e(technical[key])} m</dd>`).join('')}</dl>` : `<p class="muted">${e(t.noTrackTechnical)}</p>`}
    </section>${trackPhoto(track)}</div>
    <section class="track-meetings"><div class="section-heading"><h2>${e(t.trackMeetings)}</h2><span>${e(t.trackMeetingCount(data.meeting_count))}</span></div>
      <nav class="profile-tabs" aria-label="${e(t.trackMeetings)}">${tabs}</nav>
      ${data.rows.length ? `<div class="table-scroll" tabindex="0" role="region" aria-label="${e(t.trackMeetings)}"><table><thead><tr>${[t.date,t.meetingHeading,t.raceHeading,t.collectionState].map(label => `<th scope="col">${e(label)}</th>`).join('')}</tr></thead><tbody>${data.rows.map(m => `<tr><td>${link('calendar', {from:m.date,to:m.date,track:m.track,day:m.date,course:m.track,returnTo:returnContext(location.hash)}, e(dateText(m.date)), 'horse-name')}<small>${e((m.start_time || '').slice(0,5))}</small></td><td>${e(m.name || track.name)}${m.canceled ? badge(t.canceled,'warning') : ''}</td><td><div class="track-races">${m.races.map(r => link('race', {date:m.date,track:m.track,number:r.number,returnTo:returnContext(location.hash)}, e(t.race(r.number)), 'text-link')).join('')}</div></td><td>${e(t.fields(m.collected_races,m.race_count))}${!m.races_fetched_at ? `<small>${e(t.noRacesHint)}</small>` : ''}</td></tr>`).join('')}</tbody></table></div>` : empty(t.noTrackMeetings, t.trackScope)}
      ${peoplePagination('track', {...params,period:data.period}, data, t.meetingPages)}
    </section>
    <section class="track-sources"><h2>${e(t.trackSources)}</h2><ul>${track.sources.map(s => `<li>${externalLink(s.url, s.kind === 'technical' ? t.trackTechnical : t.trackDirectorySource)} · ${e(t.sourceChecked(dateText(s.checked)))}</li>`).join('')}${track.fetched_at ? `<li>${source()} · ${e(t.trackObserved(timestamp(track.fetched_at)))}${track.observed.date ? ` · ${e(t.trackObservationDay(dateText(track.observed.date)))}` : ''}</li>` : ''}</ul>${note(t.trackScope)}</section>`;
}

async function meetingView(params) {
  const { meeting: m, races } = await api('meeting', params);
  return `${link('calendar', {}, `${icon('back')}${e(t.backCalendar)}`, 'back-link')}${meetingHeader(m)}
    <div class="detail-toolbar"><div>${m.canceled ? badge(t.canceled, 'warning') : ''}${badge(t.fields(m.collected_races, m.race_count))}</div>${freshness(m.races_fetched_at)}</div>
    <div class="section-heading"><h2>${e(t.raceHeading)}</h2></div>
    <div class="race-grid">${races.map(r => link('race', { date: m.date, track: m.track, number: r.number }, `<div class="race-tile-top"><span class="race-number">${e(r.number)}</span>${badge(r.has_results ? t.results : r.field_fetched_at ? t.racecard : t.incomplete, r.has_results ? 'success' : '')}</div><h3>${e(t.race(r.number))}</h3><p>${e(raceMeta(r))}</p><div class="race-tile-bottom"><span>${r.data.plannedTime ? `${e(t.at(r.data.plannedTime))} · ` : ''}${e(r.entry_count !== null ? t.entries(r.entry_count) : t.noUpdate)}</span>${icon('arrow')}</div>`, 'race-tile')).join('')}</div>
    ${!races.length ? empty(t.noRaces, t.noRacesHint) : ''}`;
}

function recentForm(starts = []) {
  if (!starts.length) return `<span class="muted">${e(t.noPriorForm)}</span>`;
  return `<ol class="runner-form">${starts.map(s => `<li><strong class="${isWinner(s.data) ? 'form-win' : ''}">${e(s.absent ? t.absent : resultText(s.data, 'placing', t.unknown))}</strong><span title="${e(dateText(s.date))}">${e(dateText(s.date, {year: s.date.slice(0,4) === currentRace.meeting.date.slice(0,4) ? undefined : '2-digit'}))}</span>${s.data.startType && !['TOTO','PAIKALLIS'].includes(s.data.startType) ? `<small>${e(t.types[s.data.startType] || s.data.startType)}</small>` : ''}</li>`).join('')}</ol>`;
}

function equipmentText(entry) {
  const codes = equipmentCodes(entry);
  const shoes = codes.front === null || codes.rear === null ? ''
    : codes.front && codes.rear ? t.allShoes : !codes.front && !codes.rear ? t.noShoes
    : codes.front ? t.frontShoesOnly : t.rearShoesOnly;
  const cart = codes.american === null ? '' : codes.american ? t.americanCart : t.regularCart;
  return [shoes,cart].filter(Boolean).join(' · ');
}

const oddsText = value => format('odds',value);

function oddsCell(entry, toto) {
  const market = runnerMarket(entry,toto);
  const observed = market.history[0];
  const hint = observed ? `${t.totoObserved(timestamp(observed.observedAt))} · ${t.totoSourceTime(timestamp(observed.sourceAt))}` : t.oddsHint;
  return `<td class="numeric odds-cell" data-label="${e(t.oddsShort)}" title="${e(hint)}"><strong>${e(oddsText(market.value))}</strong>${market.value !== null || observed ? `<small>${e(market.source)}</small>` : ''}${market.runner?.scratched && !entry.absent ? `<small class="scratch-note">${e(t.totoMismatch)}</small>` : ''}</td>`;
}

function marketHistory(id) {
  const entry = currentRace?.entries.find(r => r.horseId === id);
  if (!entry) return '';
  const market = runnerMarket(entry,currentRace.toto);
  if (!market.history.length) return '';
  return `<section class="odds-history"><h3>${e(t.oddsHistory)} · ${e(t.totoTitle)}</h3><ul>${market.history.map(item => `<li><strong>${e(oddsText(item.value))}</strong> ${e(t.totoObserved(timestamp(item.observedAt)))}<small>${e(t.totoSourceTime(timestamp(item.sourceAt)))} · ${e(item.phase === 'before_scheduled_start' ? t.totoBefore : t.totoAfter)}</small></li>`).join('')}</ul></section>`;
}

const numericColumns = new Set(['age','entries','horses','number','distance','time','neural','cat5','prediction','odds','prize','winProbability','modelOdds','meetingHeading']);
function columnStyle(key) {
  return numericColumns.has(key) ? ' class="numeric"' : '';
}

function staticHeader(key) {
  return `<th scope="col"${columnStyle(key)}>${e(t[key])}</th>`;
}

function sortHeader(key, label, params = parseRoute(location.hash).params, hint = '') {
  const active = params.sort === key;
  const next = nextSort(params, key);
  return `<th scope="col"${columnStyle(key)} aria-sort="${active ? params.dir === 'desc' ? 'descending' : 'ascending' : 'none'}"><button type="button" id="sort-${e(key)}" data-sort="${e(key)}" aria-label="${e(t.sortColumn(label,next.dir))}" ${hint ? `title="${e(hint)}"` : ''}>${e(label)}<span aria-hidden="true">${active ? params.dir === 'desc' ? '↓' : '↑' : '↕'}</span></button></th>`;
}

function disclosure(kind, id, name, before = '', roles = [kind]) {
  return `tabindex="0" data-kind="${e(kind)}" data-roles="${e(roles)}" data-id="${e(id)}" data-before="${e(before)}" aria-expanded="false" aria-label="${e(t.toggleRow(name))}"`;
}

const chevronHeader = '<th class="chevron-cell" aria-hidden="true"></th>';
const chevronCell = `<td class="chevron-cell"><span class="row-chevron">${icon('chevron')}</span></td>`;

function raceSort(params = parseRoute(location.hash).params) {
  return params.sort ? params : {sort: raceOrder(params) === 'result' ? 'placing' : '', dir:'asc'};
}

function raceContext({prediction, race, meeting}) {
  const companions = [[t.neural,prediction?.neural],[t.cat5,prediction?.cat5]].filter(([,p])=>p);
  const companion = companions.find(([,p])=>p.status==='ready')?.[1];
  const ready = prediction?.status === 'ready';
  const unavailable = {unsupported:t.predictionUnsupported, unknown_result:t.predictionUnknownResult,
    stale:t.predictionStale, changed_field:t.predictionChanged};
  const label = ready ? (prediction.mode === 'forecast' ? t.predictionForecast : t.predictionBacktest)
    : unavailable[prediction?.status] || t.noPrediction;
  const summary = companion ? (companion.mode.endsWith('_replay') ? t.predictionBacktest : t.predictionForecast) : label;
  return `<details class="race-context"><summary>${e(summary)}${ready && prediction.mode==='forecast' ? ' · '+e(timestamp(prediction.created_at)) : ''}</summary>
    ${meeting.name ? `<p class="event-mobile">${e(meeting.name)}</p>` : ''}
    ${summary===t.predictionBacktest ? `<p>${e(t.predictionTestNote)}</p>` : ''}
    ${companions.map(([name,p])=>`<p>${e(name)} · ${p.status==='ready'
      ? e((p.mode.endsWith('_replay')?'':timestamp(p.created_at)+' · ')+t.learnedThrough(dateText(p.training_end)))
      : e(unavailable[p.status] || t.noPrediction)}</p>`).join('')}
    ${ready ? `<p>${e(prediction.mode==='backtest'?t.catLegacy:t.predictionModel)} · ${prediction.mode==='forecast'?e(timestamp(prediction.created_at))+'.':''}
      ${prediction.training_end ? e(t.learnedThrough(dateText(prediction.training_end))) : ''}</p>` : ''}
    <p>${e(t.sourceTime)} ${e(t.formHint)} ${e(race.has_results?t.resultHint:t.noResultHint)}</p></details>`;
}

function raceTable({race, entries, form, toto, prediction, meeting}) {
  const sort = raceSort();
  const results = race.has_results;
  const showDistance = showRaceDistance(race,entries);
  const models = [['neural',t.neural,prediction?.neural,'net'],['cat5',t.cat5,prediction?.cat5,'v5'],
    ['prediction',prediction?.mode==='backtest'?t.catLegacy:t.cat,prediction,'']].filter(([,,p])=>p?.status==='ready');
  const columns = [['number',t.number],['name',t.horse],
    ...(results ? [['placing',t.placing],['time',t.kmTime]] : []),
    ['form',t.priorForm],['driver',t.driver],...(showDistance ? [['distance',t.distance]] : []),
    ...models,
    ['odds',models.length===3?t.oddsShort:t.winOdds],...(results ? [['prize',t.prize]] : [])];
  const returnTo = returnContext(location.hash);
  const followed = new Set(savedState(loadSaved).ids);
  const best = models.map(([,,p])=>Math.max(...entries.map(r=>runnerPrediction(r,p)?.probability ?? 0)));
  const rows = orderEntries(entries,sort,form,toto,prediction).map(r => {
    const equipment = equipmentText(r);
    const saved = followed.has(String(r.horseId));
    const placing = r.absent ? t.absent : resultText(r,'placing',t.unknown);
    return `<tr class="expandable ${r.absent?'scratched':isWinner(r)?'winner':''}"
        ${disclosure('horse',r.horseId,r.horseName,meeting.date)} data-runner="${e(r.horseId)}">
      <td class="bib"><span class="program-number">${e(r.programNumber)}</span></td>
      <td class="runner-name"><div class="identity">${avatar('horse',r.horseId,r.horseName)}<div>${link('horse',{id:r.horseId,returnTo},e(r.horseName),'horse-name')}
        ${r.absent&&!results ? badge(t.absent,'warning') : ''}
        <small>${e(t.trainer)}: ${personLink(r,'trainer')}</small>
        ${equipment ? `<small class="equipment">${e(equipment)}</small>` : ''}</div>
        <button type="button" class="bookmark" data-save="${e(r.horseId)}" aria-pressed="${saved}"
          aria-label="${e(t.follow+' · '+r.horseName)}">${icon('bookmark')}</button></div></td>
      ${results ? `<td class="finish"><span class="place" data-podium="${podiumPlace(r) ?? ''}">${e(placing)}</span></td>
        <td class="numeric pace" data-label="${e(t.kmTime)}">${e(kilometerTime(r,t.unknown))}</td>` : ''}
      <td class="form-cell" aria-label="${e(t.recentFirst)}">${recentForm(form[r.horseId])}</td>
      <td class="driver" data-label="${e(t.driver)}"><div class="identity">${avatar('driver',r.driverId,r.driverName,'small')}${personLink(r,'driver')}</div></td>
      ${showDistance ? `<td class="numeric distance">${e(r.distance ? r.distance+' m' : t.unknown)}</td>` : ''}
      ${models.map(([,label,p,cls],i)=>predictionCell(r,p,label,cls,i,best[i])).join('')}${oddsCell(r,toto)}
      ${results ? `<td class="numeric prize">${hasResult(r)&&r.price!=null&&r.price!==''?`${e(r.price)} €`:t.unknown}</td>` : ''}
      ${chevronCell}</tr>`;
  }).join('');
  return `<div id="save-feedback" role="status"></div>
    <div class="table-scroll" tabindex="0" role="region" aria-label="${e(t.racecard)}">
      <table class="runner-table${['',' modeled',' modeled dual',' modeled triple'][models.length]}"><thead><tr>${columns.map(([key,label])=>sortHeader(key,label,sort,key==='form'?t.formSort:'')).join('')}${chevronHeader}</tr></thead>
      <tbody>${rows}</tbody></table></div>`;
}

const percent = value => format('rate',value);
function predictionCell(entry, prediction, label, cls, index, best) {
  const runner = runnerPrediction(entry,prediction);
  return `<td class="numeric prediction-cell ${cls}${index===0?' first':''}${runner && runner.probability===best?' best':''}" data-label="${e(label)}" ${runner ? `title="${e(t.predictionHistory(runner.history_count))}"` : ''}><strong>${runner ? e(percent(runner.probability)) : e(t.unknown)}</strong></td>`;
}
function raceDetail(data, calendarContext = {}) {
  const {meeting:m,race:r,races,entries} = data;
  return `<div class="selected-heading"><div><h2>${e(trackName(m))}</h2><p>${e(dateText(m.date,{weekday:'long'}))}${m.name?`<span class="event-name"> · ${e(m.name)}</span>`:''}</p></div>${venueLink(m)}</div>
    ${m.canceled?badge(t.canceled,'warning'):''}<nav class="race-tabs" aria-label="${e(t.raceHeading)}">${races.map(item=>link('calendar',calendarParams(calendarContext,m,item.number),
      `<strong>${e(t.race(item.number))}</strong><small>${e(item.data.plannedTime || t.unknown)}</small>`,item.number===r.number?'selected':'')).join('')}</nav>
    <section class="race-detail"><div class="race-heading"><div><h2>${e(t.race(r.number))} <span title="${e(t.scheduled)}">${e(r.data.plannedTime?t.at(r.data.plannedTime):'')}</span></h2><p>${e(raceMeta(r))} · ${e(r.entry_count===null?t.noUpdate:t.entries(entries.length))}</p></div><aside class="race-status">${badge(r.has_results?t.results:r.field_fetched_at?t.racecard:t.incomplete,r.has_results?'success':'')}${freshness(r.field_fetched_at)}</aside></div>
    ${entries.length ? raceContext(data) : ''}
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

function directoryToolbar(kind, params, breeds = []) {
  const horses = kind === 'horses';
  return `<form class="directory-toolbar" id="directory-filter" data-route="${kind}"><label class="compact-search">${e(horses?t.search:t.searchPerson)}<input id="directory-query" type="search" name="q" value="${e(params.q||'')}" placeholder="${e(horses?t.searchPlaceholder:t.searchAllPeople)}" maxlength="200"></label>
    ${horses?`${selectFilter('breed',t.breed,[['',t.allBreeds],...breeds.map(b=>[b,t.breeds[b]||b])],params.breed)}${selectFilter('gender',t.gender,[['',t.allGenders],...Object.entries(t.genders)],params.gender)}<label>${e(t.minAge)}<input type="number" name="min_age" min="0" max="60" value="${e(params.min_age||'')}"></label><label>${e(t.maxAge)}<input type="number" name="max_age" min="0" max="60" value="${e(params.max_age||'')}"></label><label class="check-filter"><input type="checkbox" name="upcoming" value="1" ${params.upcoming==='1'?'checked':''}>${e(t.onlyUpcoming)}</label>`
    :`${selectFilter('role',t.role,[['all',t.allRoles],['driver',t.driver],['trainer',t.trainer],['owner',t.owners],['breeder',t.breeders]],params.role||'all')}${selectFilter('activity',t.activity,[['',t.allActivity],['past',t.pastActivity],['upcoming',t.upcoming]],params.activity)}`}
    <button class="button primary">${e(t.searchButton)}</button>${link(kind,{},e(t.clearFilters),'text-link')}</form>`;
}

function directoryTable(rows, kind, params) {
  const horses = kind==='horses';
  // Both roles show side by side until one of them is chosen.
  const combined = !horses && (params.role || 'all')==='all';
  const count = n => e(format('count',n));
  const inRole = (r,role) => `<td class="numeric" data-label="${e(t.asRole[role])}">${r[role+'_entries']?e(t.entryCount(format('count',r[role+'_entries']))):'—'}${r[role+'_horses']?`<small>${e(t.horseCountShort(r[role+'_horses']))}</small>`:''}</td>`;
  const columns = horses?[['name',t.horse],['breed',t.breed],['age',t.age],['gender',t.gender],['entries',t.entriesShort],['last_date',t.lastStart],['next_date',t.nextStart]]:[['name',t.name],['role',t.role],...(combined?[['driver_entries',t.asRole.driver],['trainer_entries',t.asRole.trainer]]:[['horses',t.horses],['entries',t.entriesShort]]),['last_date',t.lastStart],['next_date',t.nextStart]];
  return `<div class="table-scroll" tabindex="0" role="region" aria-label="${e(horses?t.horses:t.people)}"><table class="directory-table ${kind}"><thead><tr>${columns.map(([k,l])=>sortHeader(k,l,params)).join('')}${chevronHeader}</tr></thead><tbody>${rows.map(r=>{
    const target = horses?'horse':['owner','breeder'].includes(r.role)?'party':'person';
    const name = r.name||t.unnamedPerson(r.id);
    return `<tr class="expandable" ${disclosure(horses?'horse':r.role,r.id,name,'',r.roles)}><td><div class="identity">${avatar(horses?'horse':r.role,r.id,name)}${link(target,{id:r.id,...(!horses?{role:r.role}:{}),returnTo:returnContext(location.hash)},e(name),'horse-name')}</div></td>${horses?`<td>${e(t.breeds[r.breed]||r.breed||t.unknown)}</td><td class="numeric" data-label="${e(t.age)}">${e(r.age??t.unknown)}</td><td>${e(t.genders[r.gender]||r.gender||t.unknown)}</td>`:combined?`<td>${e(roleText(r.roles))}${target==='party'?`<small>${e(t.horseCountShort(r.horses))}</small>`:''}</td>${inRole(r,'driver')}${inRole(r,'trainer')}`:`<td>${e(t[r.role])}</td><td class="numeric" data-label="${e(t.horses)}">${count(r.horses)}</td>`}${combined?'':`<td class="numeric" data-label="${e(t.entriesShort)}">${count(r.entries??(horses?0:null))}</td>`}<td data-label="${e(t.lastStart)}">${r.last_date?e(dateText(r.last_date)):t.unknown}</td><td data-label="${e(t.nextStart)}">${r.next_date?e(dateText(r.next_date)):t.unknown}</td>${chevronCell}</tr>`;
  }).join('')}</tbody></table></div>`;
}

async function directoryView(kind, params) {
  // Open on what matters now: horses racing next, the busiest people, the closest known names.
  if (params.role && params.role!=='all' && /^(driver|trainer)_entries$/.test(params.sort)) params = {...params, sort:'entries'};
  if (!params.sort) params = {...params, ...(kind==='horses' && !params.q ? {sort:'next_date',dir:'asc'} : {sort:'entries',dir:'desc'})};
  const data = await api(`directory/${kind}`,{...params,today:todayInFinland()});
  return `<div class="directory-heading">${header(t[kind])}<span role="status">${e(t.directoryCount(format('count',data.total)))}</span></div>${directoryToolbar(kind,params,data.breeds)}
    ${data.rows.length?directoryTable(data.rows,kind,params):empty(t.noMatches,t.noMatchesHint)}${peoplePagination(kind,params,data,t.peoplePages)}
    ${note(kind==='people'?t.directoryScope:t.historyHint)}`;
}

async function horsesView(params) { return directoryView('horses',params); }

function personLink(entry, role) {
  const ref = personReference(entry, role);
  const label = entry[`${role}Name`] || (ref ? t.unnamedPerson(ref.id) : t.unknown);
  return ref ? link('person', { ...ref, returnTo: returnContext(location.hash) }, e(label), 'person-link') : e(label);
}

function peoplePagination(name, params, data, label) {
  if (data.total <= data.limit) return '';
  const page = offset => ({...params, offset});
  return `<nav class="pagination" aria-label="${e(label)}">${data.offset ? link(name, page(Math.max(0, data.offset-data.limit)), e(t.previous), 'button') : '<span></span>'}<span>${e(t.page(data.offset+1, Math.min(data.offset+data.limit,data.total),data.total))}</span>${data.offset+data.limit<data.total ? link(name,page(data.offset+data.limit),e(t.next),'button') : '<span></span>'}</nav>`;
}

async function peopleView(params) { return directoryView('people',params); }

function activityToolbar(params, data, includeHorses = false) {
  const {name} = parseRoute(location.hash);
  return `<div class="activity-controls"><nav class="segmented" aria-label="${e(t.activity)}">${['upcoming','history',...(includeHorses?['horses']:[])].map(period=>link(name,{...params,period,offset:0,sort:'',dir:''},`${e(period==='horses'?t.relatedHorses:period==='upcoming'?t.upcomingShort:t.historyShort)} (${e(period==='horses'?data.summary.horses:period==='upcoming'?data.summary.upcoming:data.summary.entries-data.summary.upcoming)})`,period===data.period?'selected':'')).join('')}</nav>
    ${data.period!=='horses'?`<form id="activity-filter" class="activity-filter">${selectFilter('track',t.track,[['',t.allTracks],...Object.entries(overview.tracks)],params.track)}<button class="button">${e(t.apply)}</button></form>`:''}</div>`;
}

function activityTable(rows, params, {horse = false, preview = false, role = ''} = {}) {
  const upcoming = params.period==='upcoming';
  const columns = [['date',t.date],...(!horse?[['name',t.horse]]:[]),['track',t.meeting],['number',t.number],['distance',t.distance],...(role==='driver'?[]:[['driver',t.driver]]),...(role==='trainer'?[]:[['trainer',t.trainer]]),...(upcoming?[['status',t.entryStatus]]:[['placing',t.placing],['time',t.kmTime],['prize',t.prize]])];
  return `<div class="table-scroll" tabindex="0" role="region" aria-label="${e(upcoming?t.upcoming:t.history)}"><table class="activity-table"><thead><tr>${columns.map(([key,label])=>preview?`<th scope="col"${columnStyle(key)}>${e(label)}</th>`:sortHeader(key,label,params)).join('')}${preview?'':chevronHeader}</tr></thead><tbody>${rows.map(s=>`<tr ${preview?'':`class="expandable" ${disclosure('horse',s.horse_id,s.data.horseName,s.date)}`} ${preview?'':`data-entry="${e(JSON.stringify(s.data))}"`}><td class="start-date">${e(dateText(s.date))}<small>${e(s.race_data?.plannedTime||'')}</small></td>${horse?'':`<td class="start-horse"><div class="identity">${preview?'':avatar('horse',s.horse_id,s.data.horseName)}${link('horse',{id:s.horse_id,returnTo:returnContext(location.hash)},e(s.data.horseName),'horse-name')}</div></td>`}<td class="start-track">${link('race',{date:s.date,track:s.track,number:s.race_number,returnTo:returnContext(location.hash)},`${e(s.meeting_data.formattedTrackName||s.city||s.track)}<small>${e(t.race(s.race_number))}${s.data.startType&&s.data.startType!=='TOTO'?` · ${e(t.types[s.data.startType]||s.data.startType)}`:''}</small>`,'horse-name')}${s.meeting_data.canceled?badge(t.canceled,'warning'):''}</td><td class="numeric start-number" data-label="${e(t.number)}">${e(s.program_number)}</td><td class="numeric start-distance">${e(s.data.distance?s.data.distance+' m':t.unknown)}</td>${role==='driver'?'':`<td class="start-driver" data-label="${e(t.driver)}">${personLink(s.data,'driver')}</td>`}${role==='trainer'?'':`<td class="start-trainer" data-label="${e(t.trainer)}">${personLink(s.data,'trainer')}</td>`}<td class="start-place"><span class="place" data-podium="${podiumPlace(s.data)??''}">${e(s.absent?t.absent:upcoming?t.entered:resultText(s.data,'placing',t.unknown))}</span></td>${upcoming?'':`<td class="numeric start-pace" data-label="${e(t.kmTime)}">${e(kilometerTime(s.data,t.unknown))}</td><td class="numeric start-prize">${hasResult(s.data)&&s.prize!=null&&s.prize!==''?`${e(s.prize)} €`:t.unknown}</td>`}${preview?'':chevronCell}</tr>`).join('')}</tbody></table></div>`;
}

function linkedHorseTable(rows, params, sortable = false) {
  return `<div class="table-scroll" tabindex="0" role="region" aria-label="${e(t.relatedHorses)}"><table><thead><tr>${[['name',t.horse],['entries',t.entriesShort],['last_date',t.lastStart],['next_date',t.nextStart]].map(([k,l])=>sortable?sortHeader(k,l,params):`<th scope="col"${columnStyle(k)}>${e(l)}</th>`).join('')}${chevronHeader}</tr></thead><tbody>${rows.map(h=>`<tr class="expandable" ${disclosure('horse',h.id,h.name)}><td><div class="identity">${avatar('horse',h.id,h.name)}${link('horse',{id:h.id,returnTo:returnContext(location.hash)},e(h.name),'horse-name')}</div></td><td class="numeric">${e(h.entries??t.unknown)}</td><td>${h.last_date?e(dateText(h.last_date)):t.unknown}</td><td>${h.next_date?e(dateText(h.next_date)):t.unknown}</td>${chevronCell}</tr>`).join('')}</tbody></table></div>`;
}

function activityContent(data, params, horse = false) {
  return `${activityToolbar(params,data,!horse)}${data.rows.length?(data.period==='horses'?linkedHorseTable(data.rows,params,true):activityTable(data.rows,{...params,period:data.period},{horse,role:horse?'':params.role})):empty(data.period==='upcoming'?t.noUpcoming:t.noHistory,'')}${peoplePagination(parseRoute(location.hash).name,{...params,period:data.period},data,t.startPages)}`;
}

function roleSwitch(data, {id,role,section,returnTo}) {
  const kept = Object.fromEntries(Object.entries({section,returnTo}).filter(([,value])=>value));
  return `<div class="role-switch"><nav class="segmented" aria-label="${e(t.role)}">${['driver','trainer'].map(key=>
    link('person',{id,role:key,...kept},e(t.asRole[key]),key===role?'selected':'')).join('')}</nav>${data.own_starts?`<p>${e(t.ownStarts(format('count',data.own_starts)))}</p>`:''}</div>`;
}

async function personView(params) {
  const today = todayInFinland(), {id,role} = params, onMap = params.section==='tracks';
  const [data, journey] = await Promise.all([api('activity',{...params,today}), onMap ? api('journey',{role,id,today}) : null]);
  const p = data.person, s = data.summary;
  currentJourney = journey;
  return `${originBack(params.returnTo||route('people'))}<div class="profile-identity">${portrait(data.photo,p.role,p.id,p.name)}${header(p.name||t.unnamedPerson(p.id),'',e(roleText(data.roles.map(r=>r.role))),profileFollow(p))}</div><div id="save-feedback" role="status"></div>
    ${data.roles.length>1 ? roleSwitch(data,params) : ''}
    <div class="summary-strip"><span>${e(t.inArchive)}</span>${stats([[s.horses,t.horsesLabel],[s.entries,t.startsLabel],[s.results,t.resultsLabel],[s.wins,t.winsLabel]])}</div>
    ${profileTabs('person',params,[['',t.activity],['tracks',t.tracksAndYears]])}
    ${onMap ? journeySection(journey,role) || empty(t.noJourney,'') : activityContent(data,params)}${note(t.personScope+' '+t.relationshipScope)}<div class="detail-toolbar">${source()}</div>`;
}

function relatedHorseTable(horses, returnTo, sortable = false) {
  const headers = [['name',t.horse],['observed',t.observedRelationship]].map(([key,label])=>sortable?sortHeader(key,label):`<th scope="col">${e(label)}</th>`).join('');
  return `<div class="table-scroll" tabindex="0" role="region" aria-label="${e(t.relatedHorses)}"><table><thead><tr>${headers}${chevronHeader}</tr></thead><tbody>${horses.map(h=>`<tr class="expandable" ${disclosure('horse',h.id,h.name)}><td><div class="identity">${avatar('horse',h.id,h.name)}${link('horse',{id:h.id,returnTo:returnContext(returnTo)},e(h.name),'horse-name')}</div></td><td>${e(timestamp(h.relationship_fetched_at))}</td>${chevronCell}</tr>`).join('')}</tbody></table></div>`;
}

async function partyView(params) {
  const data = await api('party',params);
  const p = data.party;
  const back = personReturnRoute(params.returnTo,p.role);
  const labels = {home:t.backHome,analytics:t.backAnalytics,people:t.backPeople,horse:t.backHorse,party:t.backParty,person:t.backPerson,race:t.backRace,calendar:t.backCalendar,saved:t.backSaved};
  return `${link(back.name,back.params,`${icon('back')}${e(labels[back.name])}`,'back-link')}${header(p.name,'',e(t[p.role]),profileFollow(p))}<div id="save-feedback" role="status"></div>${note(t.partyScope + ' ' + t.profileScope)}
    <div class="section-heading"><h2>${e(t.partyHorses)} · ${e(data.total)}</h2></div>
    ${relatedHorseTable(data.horses,route('party',{...params,offset:data.offset}),true)}${peoplePagination('party',params,data,t.peoplePages)}`;
}

function pedigreeBranches(parents) {
  return `<ul class="pedigree-branches">${['sire','dam'].map(role => {
    const p = parents[role];
    return `<li><span class="pedigree-role">${e(t[role])}</span>${p?.id ? link('horse',{id:p.id,returnTo:returnContext(location.hash)},e(p.name || p.id),'horse-name') : `<span>${e(p?.name || t.unknownParent)}</span>`}${p?.id && !p.fetched_at ? `<small>${e(t.ancestorPending)}</small>` : ''}${p?.cycle ? `<small>${e(t.pedigreeCycle)}</small>` : p && Object.keys(p.parents).length ? pedigreeBranches(p.parents) : ''}</li>`;
  }).join('')}</ul>`;
}

function horseBackground(data) {
  const profile = data.profile;
  const state = data.profile_status;
  const status = state === 'failed' ? t.profileFailed : state === 'pending' ? t.profilePending : t.profileNotCollected;
  if (!profile) return `<section class="horse-background"><div><h2>${e(t.profileTitle)}</h2><p>${e(status)}</p></div></section>`;
  const p = profile.data;
  const party = role => {
    const r = data.parties.find(x=>x.role===role);
    return r ? link('party',{role,id:r.id,returnTo:returnContext(location.hash)},e(r.label),'person-link') : e(t.unknown);
  };
  return `<section class="horse-background"><div class="profile-facts"><h2>${e(t.profileTitle)}</h2><dl><dt>${e(t.owner)}</dt><dd>${party('owner')}</dd><dt>${e(t.breeder)}</dt><dd>${party('breeder')}</dd><dt>${e(t.born)}</dt><dd>${p.birthDate ? e(dateText(p.birthDate)) : e(t.unknown)}${p.birthDate && p.birthDateAccurate === false ? `<small>${e(t.birthApproximate)}</small>` : ''}</dd><dt>${e(t.gender)}</dt><dd>${e(t.genders[p.gender] || p.gender || t.unknown)}${p.dead ? ` · ${e(t.dead)}` : ''}</dd></dl>${freshness(profile.fetched_at)}${['failed','pending'].includes(state) ? `<p>${e(status)}</p>` : ''}</div>
    <div class="pedigree-section"><h2>${e(t.pedigree)}</h2>${pedigreeBranches(data.pedigree)}</div></section>`;
}

function offspringSection(data, params) {
  const page = offset => link('horse',{...params,offspring_offset:offset},e(offset<data.offset ? t.previous : t.next),'button');
  return `<section class="offspring-section"><div class="section-heading"><h2>${e(t.offspring)} · ${e(data.total)}</h2></div>${data.horses.length ? relatedHorseTable(data.horses,route('horse',{...params,offspring_offset:data.offset}),true) : `<p>${e(t.noOffspring)}</p>`}${data.total>data.limit ? `<nav class="pagination" aria-label="${e(t.offspringPages)}">${data.offset ? page(Math.max(0,data.offset-data.limit)) : '<span></span>'}<span>${e(t.page(data.offset+1,Math.min(data.offset+data.limit,data.total),data.total))}</span>${data.offset+data.limit<data.total ? page(data.offset+data.limit) : '<span></span>'}</nav>` : ''}</section>`;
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

function profileFollow(p) {
  return `<div class="profile-follow">${freshness(p.fetched_at)}${saveButton(String(p.id), {role:p.role, name:p.name || t.unnamedPerson(p.id)})}</div>`;
}

function followedStarts(rows, {role, id}, upcoming) {
  const title = upcoming ? t.upcoming : t.latestStarts;
  const heading = `<h3>${e(title)} <span>${rows.length}</span></h3>`;
  if (!rows.length) return heading + `<p class="watch-empty">${e(upcoming ? t.noUpcoming : t.noHistory)}</p>`;
  const horse = role === 'horse';
  const columns = [t.date, t.meeting, horse ? t.driver : t.horse, upcoming ? t.distance : t.placing];
  function table(starts) {
    return `<div class="watch-table"><table aria-label="${e(title)}"><thead><tr>${columns.map(label => `<th scope="col">${e(label)}</th>`).join('')}</tr></thead><tbody>${starts.map(s => {
      const r = s.data;
      const race = link('race', {date:s.date,track:s.track,number:s.race_number,returnTo:route('saved')}, e(s.venue), 'horse-name');
      const runner = horse ? e(r.driverName || t.unknown) : link('horse', {id:s.horse_id,returnTo:route('saved')}, e(r.horseName || s.horse_id), 'horse-name');
      const status = s.canceled ? t.canceled : r.absent ? t.absent : '';
      const value = status || (upcoming ? (r.distance ? r.distance + ' m' : t.unknown) : resultText(r,'placing',t.unknown));
      const details = upcoming || status || !hasResult(r) ? '' : [kilometerTime(r,''), r.price != null && r.price !== '' ? r.price + '\u00a0€' : ''].filter(Boolean).join(' · ');
      return `<tr><td><time datetime="${e(s.date)}">${e(dateText(s.date))}</time><small>${e(s.time || '')}</small></td><td>${race}<small>${e(t.race(s.race_number))} · ${e(t.number)} ${e(s.program_number)}</small></td><td>${runner}${!horse && r.driverName && !(['person','driver'].includes(role) && String(r.driverId) === id) ? `<small>${e(r.driverName)}</small>` : ''}</td><td><span class="${upcoming ? '' : 'place'}" data-podium="${upcoming || status ? '' : podiumPlace(r) ?? ''}">${e(value)}</span>${details ? `<small>${e(details)}</small>` : ''}</td></tr>`;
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
    const target = ['horse','person'].includes(role) ? role : 'party';
    const roles = profile.roles?.length ? profile.roles : [person?.role || role];
    const name = profile.name || person?.name || id;
    const profileLink = link(target,{id,...(person ? {role:roles[0]} : {}),returnTo:route('saved')},e(name));
    const missing = role === 'horse' && !profile.name;
    return `<article class="watch-card"><header>${avatar(role,id,name)}<div><span>${e(roleText(roles))}</span><h2>${missing ? e(t.savedMissing(id)) : profileLink}</h2></div>${saveButton(id,person,true)}</header>
      ${missing ? '' : `<div class="watch-periods"><section>${followedStarts(upcoming,profile,true)}</section><section>${followedStarts(recent,profile,false)}</section></div>`}</article>`;
  });
  return intro + `<div id="save-feedback" role="status"></div><div class="watch-list">${cards.join('')}</div>`;
}

function profileTabs(name, params, tabs) {
  const current = tabs.some(([section])=>section===params.section) ? params.section : '';
  const {id,role,returnTo} = params;
  const kept = Object.fromEntries(Object.entries({id,role,returnTo}).filter(([,value])=>value));
  return `<nav class="profile-tabs" aria-label="${e(t.profileSections)}">${tabs.map(([section,label])=>
    link(name,{...kept,...(section?{section}:{})},e(label),section===current?'selected':'')).join('')}</nav>`;
}

const portrait = (photo, kind, id, name) => photo ? photoFigure(photo,name) : avatar(kind,id,name,'large');

async function horseView(params) {
  const family = params.section==='family', onMap = params.section==='tracks';
  const [data, activity, journey] = await Promise.all([
    api('horse',{...params,section:family?'family':'activity'}),
    family || onMap ? null : api('activity',{...params,role:'horse',today:todayInFinland()}),
    onMap ? api('journey',{role:'horse',id:params.id,today:todayInFinland()}) : null,
  ]);
  currentJourney = journey;
  const h = data.horse;
  const breed = data.profile?.data.breedFinName||t.breeds[h.breed]||h.breed||t.unknown;
  return `${originBack(params.returnTo||route('horses'))}<div class="profile-identity">${portrait(data.photo,'horse',h.id,h.name)}${header(h.name,'',`${e(breed)} · ${e(h.country||t.unknown)}`,saveButton(h.id))}</div><div id="save-feedback" role="status"></div>
    ${profileTabs('horse',params,[['',t.activity],['tracks',t.tracksAndYears],['family',t.family]])}
    ${onMap?journeySection(journey,'horse') || empty(t.noJourney,''):family?`${horseBackground(data)}${offspringSection(data.offspring,params)}`:`<div class="summary-strip"><span>${e(t.inArchive)}</span>${stats([[activity.summary.entries,t.startsLabel],[activity.summary.results,t.resultsLabel],[activity.summary.wins,t.winsLabel]])}</div><div class="horse-activity-layout"><section>${activityContent(activity,params,true)}</section><aside class="horse-facts">${profileFacts(data)}</aside></div>`}
    ${note([t.profileScope,t.historyHint,t.pedigreeHint,t.offspringHint].join(' '))}<div class="detail-toolbar">${freshness(h.fetched_at)}${source()}</div>`;
}

function profileFacts(data) {
  const p = data.profile?.data;
  if (!p) return `<h3>${e(t.profileTitle)}</h3><p>${e(t.profileNotCollected)}</p>`;
  return `<h3>${e(t.profileTitle)}</h3><dl><dt>${e(t.born)}</dt><dd>${p.birthDate?e(dateText(p.birthDate)):t.unknown}${p.birthDateAccurate===false?`<small>${e(t.birthApproximate)}</small>`:''}</dd><dt>${e(t.gender)}</dt><dd>${e(t.genders[p.gender]||p.gender||t.unknown)}${p.dead?` · ${e(t.dead)}`:''}</dd>${p.color?.length>1?`<dt>${e(t.coat)}</dt><dd>${e(p.color)}</dd>`:''}${['owner','breeder'].map(role=>{const ref=data.parties.find(x=>x.role===role);return `<dt>${e(t[role])}</dt><dd>${ref?link('party',{role,id:ref.id,returnTo:returnContext(location.hash)},e(ref.label),'person-link'):t.unknown}</dd>`}).join('')}</dl>${freshness(data.profile.fetched_at)}`;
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
    if(params.version && params.mode===values.mode) values.version=params.version;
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

function previewHistory(starts) {
  return starts.length?activityTable(starts,{}, {horse:true,preview:true}):`<p>${e(t.noHistory)}</p>`;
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

function personPreviewContent(data, index, all) {
  const p=data.person,s=data.summary;
  return `<section>${index ? '' : photoFigure(data.photo,p.name,true)}${all.length>1 ? `<h3>${e(t.asRole[p.role])}</h3>` : ''}<div class="preview-summary">${e(t.inArchive)} · ${e(s.horses)} ${e(t.horsesLabel.toLowerCase())} · ${e(s.entries)} ${e(t.startsLabel.toLowerCase())}</div><h4>${e(data.period==='upcoming'?t.upcoming:t.history)}</h4>${data.rows.length?activityTable(data.rows,{period:data.period}, {preview:true,role:p.role}):`<p>${e(t.noHistory)}</p>`}${link('person',{id:p.id,role:p.role,returnTo:returnContext(location.hash)},e(t.fullPerson),'text-link')}</section>`;
}

function compactPerson(data, role, entry) {
  const heading = `<h4>${e(t[role])} · ${personLink(entry,role)}</h4>`;
  if (!data) return `<section class="compact-person">${heading}<p>${e(t.error)}</p></section>`;
  const summary=data.summary;
  return `<section class="compact-person">${heading}${role==='trainer' && entry.driverId===entry.trainerId ? '' : photoFigure(data.photo,data.person.name,true)}<p class="preview-metrics">${e(t.sampleSummary(summary.entries,summary.results,summary.wins))}</p><h5>${e(data.period==='upcoming'?t.upcoming:t.latestStarts)}</h5><ul class="compact-starts">${data.rows.slice(0,3).map(s=>`<li><span>${e(dateText(s.date,{day:'numeric',month:'numeric'}))}</span>${link('horse',{id:s.horse_id,returnTo:returnContext(location.hash)},e(s.data.horseName))}<span>${e(s.city||s.track)} · ${e(t.race(s.race_number))}</span><strong>${e(s.absent?t.absent:data.period==='upcoming'?(s.race_data?.plannedTime||t.unknown):resultText(s.data,'placing',t.unknown))}</strong></li>`).join('')}</ul></section>`;
}

function compactHorse(data, entry) {
  const p=data.profile?.data;
  const facts=[p?.birthDate?`${e(t.born)} ${e(dateText(p.birthDate))}`:'',p?.gender?e(t.genders[p.gender]||p.gender):'',entry?e(equipmentText(entry)):''].filter(Boolean);
  const parties=data.parties.map(ref=>`${e(t[ref.role])}: ${link('party',{role:ref.role,id:ref.id,returnTo:returnContext(location.hash)},e(ref.label))}`);
  return `<div class="compact-horse">${photoFigure(data.photo,data.horse.name,true)}<strong>${link('horse',{id:data.horse.id,returnTo:returnContext(location.hash)},e(data.horse.name))}</strong>${facts.map(f=>`<span>${f}</span>`).join('')}${parties.map(f=>`<span>${f}</span>`).join('')}</div>`;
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
  preview.style.setProperty('--preview-width',`${Math.max(220,row.closest('.table-scroll').clientWidth-34)}px`);
  const {kind,id,before}=row.dataset, ownRoles=row.dataset.roles.split(',');
  const entry=row.dataset.runner ? currentRace.entries.find(r=>String(r.horseId)===id)
    : row.dataset.entry ? JSON.parse(row.dataset.entry) : null;
  const roles=entry?['driver','trainer'].filter(role=>personReference(entry,role)):[];
  try {
    const [data,...people]=await Promise.all([readPreview(kind,id,before),...roles.map(role=>readPreview(role,personReference(entry,role).id).catch(()=>null))]);
    if(!preview.isConnected) return;
    let content;
    if(kind==='horse') {
      const starts=data.activity.rows;
      content=`${compactHorse(data,entry)}<div class="runner-preview-layout ${starts.length?'':'without-history'}"><section class="horse-recent"><h4>${e(t.previewHistory)}</h4>${previewHistory(starts)}${row.dataset.runner?marketHistory(id):''}</section>${roles.map((role,i)=>compactPerson(people[i],role,entry)).join('')}</div>`;
    } else if(['driver','trainer'].includes(kind)) {
      const others=await Promise.all(ownRoles.filter(role=>role!==kind).map(role=>readPreview(role,id)));
      if(!preview.isConnected) return;
      content=`<div class="role-previews">${[data,...others].map(personPreviewContent).join('')}</div>`;
    }
    else content=`<p>${e(t.partyScope)}</p>${relatedHorseTable(data.horses,location.hash)}${link('party',{role:kind,id,returnTo:returnContext(location.hash)},e(t.fullPerson),'text-link')}`;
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
  for(const entry of orderEntries(currentRace.entries,raceSort(next),currentRace.form,currentRace.toto,currentRace.prediction)) {
    const item=rows.get(entry.horseId);body.append(item.row);if(item.preview)body.append(item.preview);
  }
  for(const control of table.querySelectorAll('[data-sort]')) {
    const key=control.dataset.sort,active=next.sort===key;
    control.closest('th').setAttribute('aria-sort',active?next.dir==='desc'?'descending':'ascending':'none');
    control.querySelector('span').textContent=active?next.dir==='desc'?'↓':'↑':'↕';
    control.setAttribute('aria-label',t.sortColumn(control.childNodes[0].textContent,nextSort(next,key).dir));
  }
  document.querySelectorAll('.race-tabs a,.quick-races a,.meeting-select,.week-arrow,#calendar-filter .segmented a,.meeting-browser .pagination a').forEach(anchor=>{
    const target=parseRoute(anchor.hash);delete target.params.order;delete target.params.sort;delete target.params.dir;
    if(next.sort)Object.assign(target.params,{sort:next.sort,dir:next.dir});anchor.href=route(target.name,target.params);
  });
}

// One tooltip serves every chart and map, by pointer or keyboard.
function showTip(event) {
  const target = event.target.closest?.('[data-tip]'), tip = document.querySelector('#chart-tip');
  if (!target) { hideTip(); return; }
  tip.textContent = target.dataset.tip;
  tip.hidden = false;
  const box = target.getBoundingClientRect(), width = tip.offsetWidth, height = tip.offsetHeight;
  tip.style.left = `${Math.max(8,Math.min(window.innerWidth-width-8,box.left+box.width/2-width/2))}px`;
  tip.style.top = `${box.top-height-8 > 0 ? box.top-height-8 : box.bottom+8}px`;
}
function hideTip() {
  const tip = document.querySelector('#chart-tip');
  if (tip) tip.hidden = true;
}
app.addEventListener('pointerover',showTip);
app.addEventListener('focusin',showTip);
window.addEventListener('scroll',hideTip,{passive:true});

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
        document.querySelector('#save-feedback').textContent=active?t.savedDone:t.savedRemoved;
      }
    } catch(error){document.querySelector('#save-feedback').textContent=error.message==='limit'?t.savedLimit:t.savedErrorHint;}
    return;
  }
  const retry=event.target.closest('.retry-preview');
  if(retry){const row=retry.closest('tr.horse-preview').previousElementSibling;toggleDetails(row);toggleDetails(row);return;}
  if(event.target.closest('a,button,input,select,label,summary,details')||event.ctrlKey||event.metaKey||event.shiftKey||event.altKey||window.getSelection()?.toString())return;
  const row=event.target.closest('tr.expandable');
  if(row)toggleDetails(row);
});

app.addEventListener('keydown',event=>{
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
  const regions = ['.meeting-browser', '.selected-race', '.meeting-list', '.race-tabs', '#race-table .table-scroll'];
  const scrolls = regions.map(selector => {
    const el = document.querySelector(selector);
    return { selector, x: el?.scrollLeft || 0, y: el?.scrollTop || 0 };
  });
  // Keep the old content while loading and enough room below the viewport to
  // preserve its position, without retaining a long directory's blank tail.
  if (inPlace) main.style.setProperty('--preserved-height', `${Math.max(0, position.y + window.innerHeight - main.offsetTop)}px`);
  document.querySelector('#main').setAttribute('aria-busy', 'true');
  try {
    // Keep Helsinki time anchored to the server. Refresh lists and coverage
    // when used, without blocking every search or page change on archive totals.
    const switchingRace = inPlace && name==='calendar' && params.day && params.course && params.number
      && ['range','from','to','track','offset'].every(key=>params[key]===renderedRoute.params[key]);
    if (!overview || (!switchingRace && ['calendar','coverage','predictions','horse','person'].includes(name))) {
      const freshOverview = await api('overview');
      if (turn !== generation) return;
      overview = freshOverview;
      clockOffset = Date.parse(overview.now) - Date.now();
    }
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
          list.scrollLeft = item.offsetLeft;
      } else if (!inPlace && selector === '.meeting-card.selected') {
        list.closest('.meeting-browser').scrollTop = item.offsetTop;
      }
    }
  } catch (error) {
    if (turn !== generation || error.name === 'AbortError') return;
    document.querySelector('#main').removeAttribute('aria-busy');
    document.title = `${error.status === 404 ? t.notFound : t.error} · ${t.brand}`;
    document.querySelector('#main').innerHTML = `<div role="alert">${empty(error.status === 404 ? t.notFound : t.error, error.status === 404 ? t.notFoundHint : t.errorHint, `<button class="button primary" id="retry">${e(t.retry)}</button>${link('calendar', {}, e(t.backCalendar), 'button')}`)}</div>`;
    bind();
  }
}
window.addEventListener('resize',()=>{for(const preview of document.querySelectorAll('tr.horse-preview'))preview.style.setProperty('--preview-width',`${Math.max(220,preview.closest('.table-scroll').clientWidth-34)}px`);});
window.addEventListener('hashchange', () => render(true));
document.querySelector('.skip').addEventListener('click', event => {
  event.preventDefault();
  document.querySelector('#main').focus();
});
render();
