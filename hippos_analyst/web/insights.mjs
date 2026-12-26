import { escapeHtml as e, resultText, returnContext, route } from './model.mjs';
import { fi as t } from './locales/fi.mjs';
import { icon, link, dateText, format } from './ui.mjs';
import { avatar } from './photos.mjs';
import { bubbleMap, projectTrack } from './track-map.mjs';

// Series keep one colour in every chart, whatever their rank.
const TYPES = ['toto','local','pony','other'];
const BREEDS = ['warm','cold','finnhorse','pony','mixed'];
const count = value => format('count',value);
const share = (value,total) => format('rate',total ? value/total : null);
// Sizes are set from script after rendering: the page's policy forbids style attributes.
const size = value => `data-size="${Number(value.toFixed(4))}"`;

export function applySizes(root) {
  for (const el of root.querySelectorAll('[data-size]')) el.style.setProperty('--size',el.dataset.size);
}

export function analyticsTabs(role, filters = {}) {
  const tabs = [['', t.overviewTab], ['horse',t.horses], ['driver',t.drivers], ['trainer',t.trainers]];
  return `<nav class="profile-tabs" aria-label="${e(t.analytics)}">${tabs.map(([key,label]) =>
    link('analytics', key ? {...filters,role:key} : {}, e(label), key === role ? 'selected' : '')).join('')}</nav>`;
}

function tile(label, kind, value, before, data) {
  const change = before ? (value-before)/before : null;
  const hint = data.year === data.running_year && data.previous ? t.sameTimeLastYear(dateText(data.previous.to)) : t.comparedToYear(Number(data.year)-1);
  return `<div class="tile"><dt>${e(label)}</dt><dd>${e(format(kind,value))}</dd>${change == null ? '' : `<small data-tip="${e(hint)}" tabindex="0">${e(format('change',change))}<span class="sr-only"> ${e(hint)}</span></small>`}</div>`;
}

function tiles(data) {
  const now = data.totals, before = data.previous || {};
  const complete = Number(data.year)-1 >= data.complete_from;
  const items = [['races',t.runRaces],['meetings',t.meetingHeading],['horses',t.runners],['money',t.prizeMoney]];
  return `<dl class="tiles">${items.map(([key,label]) =>
    tile(label, key === 'money' ? 'money' : 'count', now[key], complete ? before[key] : 0, data)).join('')}</dl>`;
}

function legend(keys, labels) {
  return `<ul class="legend">${keys.map(key => `<li><i class="swatch series-${key}"></i>${e(labels[key])}</li>`).join('')}</ul>`;
}

function yearChart(data) {
  const max = Math.max(1,...data.years.map(y=>y.races));
  const partial = y => Number(y.year) < data.complete_from || y.year === data.running_year;
  const notes = [data.years.some(y => Number(y.year) < data.complete_from) && t.partialYears(data.years[0].year,data.complete_from-1),
    data.years.some(y => y.year === data.running_year) && t.runningYear(data.running_year)].filter(Boolean);
  const used = TYPES.filter(key => data.years.some(y => y.types[key]));
  return `<section class="panel chart-panel year-panel"><h2>${e(t.annualRaces)}</h2>${legend(used,t.raceTypes)}
    <div class="year-columns" role="group" aria-label="${e(t.annualRaces)}">${data.years.map(y => {
      const tip = [`${y.year}: ${t.raceCount(count(y.races))}`, ...used.filter(key=>y.types[key]).map(key=>`${t.raceTypes[key]} ${count(y.types[key])}`)].join('\n');
      const chosen = y.year === data.year;
      return `<a class="year-column${partial(y) ? ' partial' : ''}${data.year !== 'all' && !chosen ? ' dimmed' : ''}" href="${e(route('analytics',chosen ? {} : {year:y.year}))}" ${chosen ? 'aria-current="true"' : ''} aria-label="${e(tip.replaceAll('\n',', '))}" data-tip="${e(tip)}">
        <span class="stack" ${size(y.races/max)}>${used.filter(key=>y.types[key]).map(key=>`<i class="series-${key}" ${size(y.types[key]/y.races)}></i>`).join('')}</span><b>${e(y.year)}</b></a>`;
    }).join('')}</div>
    ${notes.length ? `<p>${e(notes.join(' '))}</p>` : ''}
    <details><summary>${e(t.asTable)}</summary><div class="table-scroll" tabindex="0" role="region" aria-label="${e(t.annualRaces)}"><table class="plain-table"><thead><tr><th scope="col">${e(t.statsYear)}</th><th scope="col" class="numeric">${e(t.raceHeading)}</th>${used.map(key=>`<th scope="col" class="numeric">${e(t.raceTypes[key])}</th>`).join('')}</tr></thead>
      <tbody>${[...data.years].reverse().map(y=>`<tr><th scope="row">${e(y.year)}</th><td class="numeric">${e(count(y.races))}</td>${used.map(key=>`<td class="numeric">${e(count(y.types[key] || 0))}</td>`).join('')}</tr>`).join('')}</tbody></table></div></details></section>`;
}

function donut(title, groups, order, labels) {
  const parts = order.filter(key => groups[key]).map(key => [key,groups[key]]);
  const total = parts.reduce((sum,[,n])=>sum+n,0);
  const circle = 2*Math.PI*40;
  let offset = 0;
  const slices = parts.map(([key,n]) => {
    const length = circle*n/total, gap = parts.length > 1 ? Math.min(1.6,length/2) : 0;
    const tip = `${labels[key]}: ${count(n)} (${share(n,total)})`;
    const slice = `<circle class="series-${key}" data-tip="${e(tip)}" cx="50" cy="50" r="40" stroke-dasharray="${(length-gap).toFixed(2)} ${(circle-length+gap).toFixed(2)}" stroke-dashoffset="${(-offset).toFixed(2)}"/>`;
    offset += length;
    return slice;
  }).join('');
  return `<section class="panel chart-panel donut-panel"><h2>${e(title)}</h2><div class="donut-row">
    <svg class="donut" viewBox="0 0 100 100" aria-hidden="true"><g transform="rotate(-90 50 50)">${slices}</g></svg>
    <ul class="legend values">${parts.map(([key,n])=>`<li><i class="swatch series-${key}"></i><span>${e(labels[key])}</span><b>${e(share(n,total))}</b><small>${e(count(n))}</small></li>`).join('')}</ul></div></section>`;
}

function bars(title, rows, total, note = '') {
  const max = Math.max(1,...rows.map(([,n])=>n));
  return `<section class="panel chart-panel"><h2>${e(title)}</h2><ul class="bar-list">${rows.map(([label,n])=>`<li><span>${e(label)}</span><i class="bar" ${size(n/max)}></i><b>${e(share(n,total))}</b></li>`).join('')}</ul>${note ? `<p>${e(note)}</p>` : ''}</section>`;
}

function monthColumns(data) {
  const max = Math.max(1,...data.months);
  const name = (index,width) => new Intl.DateTimeFormat('fi-FI',{month:width,timeZone:'UTC'}).format(Date.UTC(2024,index,1));
  const total = data.months.reduce((a,b)=>a+b,0);
  return `<section class="panel chart-panel"><h2>${e(t.byMonth)}</h2><ol class="month-columns">${data.months.map((n,i)=>`<li tabindex="0" aria-label="${e(`${name(i,'long')}: ${count(n)}`)}" data-tip="${e(`${name(i,'long')}: ${t.raceCount(count(n))} (${share(n,total)})`)}"><i class="column" ${size(n/max)}></i><span aria-hidden="true">${e(name(i,'narrow'))}</span></li>`).join('')}</ol></section>`;
}

export function paceText(seconds) {
  const tenths = Math.round(seconds*10);
  return `${Math.floor(tenths/600)}.${String(Math.floor(tenths/10)%60).padStart(2,'0')},${tenths%10}`;
}

function paceLine(rows, breed) {
  const points = rows.filter(row=>row[breed]?.races >= 30);
  if (points.length < 2) return '';
  const values = points.map(p=>p[breed].seconds), low = Math.min(...values), high = Math.max(...values), span = Math.max(1,high-low);
  const x = i => 26 + i*308/(points.length-1), y = v => 26 + (v-low)/span*64;
  const place = points.map((p,i)=>[x(i),y(p[breed].seconds)]);
  const width = 308/(points.length-1);
  const first = points[0], last = points.at(-1);
  return `<figure class="pace-chart"><figcaption>${e(t.breedGroups[breed])}</figcaption><svg viewBox="0 0 360 124" role="img" aria-label="${e(t.paceSummary(first.year,paceText(first[breed].seconds),last.year,paceText(last[breed].seconds)))}">
    <line class="axis" x1="16" y1="104" x2="344" y2="104"/><path class="pace-line" d="${place.map(([a,b],i)=>`${i?'L':'M'}${a.toFixed(1)},${b.toFixed(1)}`).join(' ')}"/>
    ${place.map(([a,b],i)=>`<g class="pace-point" data-tip="${e(`${points[i].year}: ${paceText(points[i][breed].seconds)}\n${t.raceCount(count(points[i][breed].races))}`)}"><rect x="${(a-width/2).toFixed(1)}" y="0" width="${width.toFixed(1)}" height="104"/><circle cx="${a.toFixed(1)}" cy="${b.toFixed(1)}" r="4"/></g>`).join('')}
    ${[[place[0],first],[place.at(-1),last]].map(([[a,b],p],i)=>`<text class="value" x="${a.toFixed(1)}" y="${(b-10).toFixed(1)}" text-anchor="middle">${e(paceText(p[breed].seconds))}</text><text x="${a.toFixed(1)}" y="119" text-anchor="middle">${e(p.year)}</text>`).join('')}</svg></figure>`;
}

function pace(data) {
  const complete = data.pace.filter(row=>Number(row.year)>=data.complete_from);
  const charts = ['warm','cold'].map(breed=>paceLine(complete,breed)).join('');
  return charts ? `<section class="panel chart-panel"><h2>${e(t.paceTitle)}</h2><p>${e(t.paceHint)}</p><div class="pace-charts">${charts}</div></section>` : '';
}

function trackRanking(tracks, value, detail, limit = 10) {
  const max = Math.max(1,...tracks.map(value));
  const row = track => `<li>${link('track',{id:track.id,returnTo:returnContext(location.hash)},`${avatar('track',track.code,track.name,'small')}<span>${e(track.city || track.name)}${track.city && track.name !== track.city ? `<small>${e(track.name)}</small>` : ''}</span><i class="bar" ${size(value(track)/max)}></i><b>${e(count(value(track)))}</b><small>${e(detail(track))}</small>`)}</li>`;
  return `<ol class="track-ranking">${tracks.slice(0,limit).map(row).join('')}</ol>${tracks.length > limit
    ? `<details><summary>${e(t.showAllTracks(tracks.length))}</summary><ol class="track-ranking">${tracks.slice(limit).map(row).join('')}</ol></details>` : ''}`;
}

const trackHref = track => route('track',{id:track.id,returnTo:returnContext(location.hash)});

export function insightsPage(data) {
  const sum = data.totals.races;
  const weekday = index => new Intl.DateTimeFormat('fi-FI',{weekday:'long',timeZone:'UTC'}).format(Date.UTC(2024,0,1+index));
  // Several regional pony and local series share one listing without a real location.
  const tracks = data.tracks.filter(track=>track.city!=='Paikallisravit');
  const elsewhere = data.tracks.filter(track=>track.city==='Paikallisravit').reduce((n,track)=>n+track.races,0);
  return `<section class="insights"><div class="page-heading"><div><h1 tabindex="-1">${e(t.analytics)}</h1>${data.first ? `<p>${e(dateText(data.first))}–${e(dateText(data.last))}</p>` : ''}</div>
      <form id="insight-filter"><label>${e(t.statsYear)}<select name="year"><option value="all">${e(t.allYears)}</option>${[...data.years].reverse().map(y=>`<option ${y.year===data.year?'selected':''}>${e(y.year)}</option>`).join('')}</select></label></form></div>
    ${analyticsTabs('')}
    ${tiles(data)}
    ${yearChart(data)}
    <section class="panel map-panel"><div>${bubbleMap(tracks,{value:track=>track.races,label:t.whereRaced,href:trackHref,
      tip:track=>`${track.city || track.name}: ${t.raceCount(count(track.races))}, ${t.dayCount(count(track.meetings))}`})}</div>
      <div><h2>${e(t.whereRaced)}</h2>${trackRanking(tracks,track=>track.races,track=>t.dayCount(count(track.meetings)))}
      ${elsewhere ? `<p>${e(t.localElsewhere(count(elsewhere)))}</p>` : ''}</div></section>
    <div class="chart-grid">
      ${donut(t.raceTypesTitle,data.types,TYPES,t.raceTypes)}
      ${donut(t.breedsTitle,data.breeds,BREEDS,t.breedGroups)}
      ${monthColumns(data)}
      ${bars(t.byWeekday,data.weekdays.map((n,i)=>[weekday(i),n]),sum)}
      ${bars(t.byDistance,t.distanceBands.map((label,i)=>[label,data.distances[i] || 0]),sum)}
      ${bars(t.byStart,Object.entries({...t.forms,other:t.otherStart}).map(([key,label])=>[label,data.forms[key] || 0]).filter(([,n])=>n),sum,
        data.disciplines.monte ? `${t.monte} ${share(data.disciplines.monte,sum)}` : '')}
    </div>
    ${pace(data)}</section>`;
}

const plotted = track => track && projectTrack(track.coordinates);

function routeOverlay() {
  return '<g class="route" aria-hidden="true"><path class="route-line"/><path class="route-step"/><circle class="route-position" r="7"/></g>';
}

function player(starts) {
  return `<div class="route-player"><button type="button" class="icon-button" data-route-play aria-pressed="false" aria-label="${e(t.playRoute)}">${icon('play')}</button>
    <input type="range" min="0" max="${starts.length-1}" value="${starts.length-1}" aria-label="${e(t.routePosition)}"><p aria-live="polite"></p></div>`;
}

export function journeySection(data, role) {
  if (!data.tracks.length) return '';
  const starts = data.route.filter(start => plotted(data.tracks.find(track=>track.code===start.track)));
  const max = Math.max(...data.years.map(y=>y.starts));
  const tip = track => `${track.city || track.name}: ${t.startCount(count(track.starts))}, ${t.winCount(count(track.wins))}`;
  return `<section class="journey"><div class="panel map-panel"><div>${role === 'horse' && starts.length > 1 ? player(starts) : ''}
      ${bubbleMap(data.tracks,{value:track=>track.starts,label:t.racedAt,href:trackHref,tip,named:12,overlay:role === 'horse' ? routeOverlay() : ''})}</div>
      <div><h2>${e(t.racedAt)}</h2>${trackRanking(data.tracks,track=>track.starts,track=>t.winCount(count(track.wins)),12)}</div></div>
    <section class="panel"><h2>${e(t.yearByYear)}</h2><div class="table-scroll" tabindex="0" role="region" aria-label="${e(t.yearByYear)}"><table class="plain-table years-table"><thead><tr>${[t.statsYear,t.analyticsMetrics.starts,t.analyticsMetrics.wins,t.analyticsMetrics.rate,t.analyticsMetrics.podiums,t.analyticsMetrics.money].map((label,i)=>`<th scope="col"${i?' class="numeric"':''}>${e(label)}</th>`).join('')}</tr></thead>
      <tbody>${[...data.years].reverse().map(y=>`<tr><th scope="row">${e(y.year)}</th><td class="numeric with-bar"><i class="bar" ${size(y.starts/max)}></i>${e(count(y.starts))}</td><td class="numeric">${e(count(y.wins))}</td><td class="numeric">${e(share(y.wins,y.starts))}</td><td class="numeric">${e(count(y.podiums))}</td><td class="numeric">${e(format('money',y.money))}</td></tr>`).join('')}</tbody></table></div>
      <p>${e(t.journeyScope)}</p></section></section>`;
}

/** Step a horse through its tracks in order. Reduced motion only removes the easing, not the control. */
export function bindJourney(root, data) {
  const box = root.querySelector('.route-player');
  if (!box) return;
  const byCode = new Map(data.tracks.map(track=>[track.code,track]));
  const starts = data.route.filter(start=>plotted(byCode.get(start.track)));
  const points = starts.map(start=>projectTrack(byCode.get(start.track).coordinates));
  const range = box.querySelector('input'), button = box.querySelector('button'), text = box.querySelector('p');
  const [line, step, position] = ['.route-line','.route-step','.route-position'].map(selector=>root.querySelector(selector));
  let timer;
  const path = list => list.map((p,i)=>`${i?'L':'M'}${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(' ');
  function show(index) {
    const start = starts[index], track = byCode.get(start.track);
    line.setAttribute('d',path(points.slice(0,index+1)));
    step.setAttribute('d',index ? path(points.slice(index-1,index+1)) : '');
    position.setAttribute('cx',points[index].x);
    position.setAttribute('cy',points[index].y);
    range.setAttribute('aria-valuetext',`${dateText(start.date)}, ${track.city || track.name}`);
    text.innerHTML = `<b>${index+1}/${starts.length}</b> ${link('race',{date:start.date,track:start.track,number:start.number,returnTo:returnContext(location.hash)},e(`${dateText(start.date)} · ${track.city || track.name}`))} <span>${e(t.placing)} ${e(resultText(start,'placing',t.unknown))}</span>`;
  }
  function stop() {
    clearInterval(timer); timer = undefined;
    button.setAttribute('aria-pressed','false'); button.setAttribute('aria-label',t.playRoute); button.innerHTML = icon('play');
  }
  button.addEventListener('click',()=>{
    if (timer) { stop(); return; }
    if (Number(range.value) >= starts.length-1) range.value = 0;
    show(Number(range.value));
    button.setAttribute('aria-pressed','true'); button.setAttribute('aria-label',t.pauseRoute); button.innerHTML = icon('pause');
    timer = setInterval(()=>{
      if (!box.isConnected || Number(range.value) >= starts.length-1) { stop(); return; }
      range.value = Number(range.value)+1;
      show(Number(range.value));
    },Math.max(180,Math.min(700,14000/starts.length)));
  });
  range.addEventListener('input',()=>{ stop(); show(Number(range.value)); });
  show(starts.length-1);
}
