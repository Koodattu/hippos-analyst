import { escapeHtml as e, addDays, kilometerTime, quotedOdds, route } from './model.mjs';
import { fi as t } from './locales/fi.mjs';
import { link, dateText, badge, empty, entity, raceMeta, format } from './ui.mjs';
import { avatar } from './photos.mjs';

const home = route('home');
const venue = m => m.venue || m.city || m.track;
const raceLink = (m, number, label, cls = '', tip = '') => link('calendar', {day:m.date, course:m.track, ...(number ? {number} : {}), from:addDays(m.date,-1), to:addDays(m.date,6)}, label, cls, tip);

// The first race still waiting for its result. Later days start from the top.
export function nextRace(meeting, today, clock) {
  if (meeting.date !== today) return null;
  return [...meeting.races].sort((a,b)=>(a.data.plannedTime || '99').localeCompare(b.data.plannedTime || '99'))
    .find(race => !race.has_results && (race.data.plannedTime || '') >= clock)?.number ?? null;
}

export function dayName(day, today) {
  return day === today ? t.today : day === addDays(today,1) ? t.tomorrow : dateText(day, {weekday:'long',year:undefined});
}

const cloth = number => `<span class="cloth" aria-hidden="true">${e(number)}</span><span class="sr-only">${e(t.race(number))}</span>`;

function raceCell(m, r, next) {
  const w = r.winner;
  const state = w ? `<span class="cell-winner">${avatar('horse',w.horseId,w.horseName,'tiny')}<b>${e(w.horseName)}</b></span>`
    : `<small>${e([r.distance ? `${r.distance} m` : '', r.has_results ? t.results : r.entry_count ? t.runnerCount(r.entry_count) : ''].filter(Boolean).join(' · '))}</small>`;
  const tip = [raceMeta(r), w ? [w.driverName, kilometerTime(w,''), winOdds(w)].filter(Boolean).join(' · ') : ''].filter(Boolean).join('\n');
  return `<li>${raceLink(m, r.number, `${cloth(r.number)}<span><time>${e(r.data.plannedTime || t.unknown)}</time>${state}</span>${next ? badge(t.nextUp,'accent') : ''}`, next ? 'next' : '', tip)}</li>`;
}

function meetingPanel(m, today, clock) {
  const next = nextRace(m, today, clock);
  const races = [...m.races].sort((a,b)=>(a.data.plannedTime || '99').localeCompare(b.data.plannedTime || '99'));
  return `<article class="panel meeting-panel"><header>${avatar('track',m.track,venue(m),'medium')}
      <div><h2>${raceLink(m, next, e(venue(m)))}</h2><p>${e([dayName(m.date,today), m.start_time && t.at(m.start_time.slice(0,5)), m.name].filter(Boolean).join(' · '))}</p></div>
      ${m.canceled ? badge(t.canceled,'warning') : raceLink(m, next, e(t.openRaces), 'button')}</header>
    ${races.length ? `<ol class="race-strip">${races.map(r => raceCell(m,r,r.number === next)).join('')}</ol>` : `<p class="muted">${e(t.noRaces)}</p>`}
  </article>`;
}

const dayAndTime = (day, time) => `<time datetime="${e(day)}"><b>${e(dateText(day,{weekday:'short',year:undefined}))}</b>${time ? `<span>${e(time)}</span>` : ''}</time>`;

function comingUp(meetings) {
  return `<section class="panel"><div class="section-heading"><h2>${e(t.comingUp)}</h2>${link('calendar',{},e(t.calendar),'text-link')}</div><ul class="row-list">${meetings.map(m => `<li>${raceLink(m, '', `
    ${dayAndTime(m.date,m.start_time?.slice(0,5))}${avatar('track',m.track,venue(m),'small')}
    <span><b>${e(venue(m))}</b>${m.name ? `<small>${e(m.name)}</small>` : ''}</span>
    ${m.canceled ? badge(t.canceled,'warning') : m.race_count ? `<small>${e(t.raceCount(m.race_count))}</small>` : ''}`, '', m.name)}</li>`).join('')}</ul></section>`;
}

function followedNext(profiles) {
  const starts = new Map();
  for (const profile of profiles) for (const s of profile.upcoming)
    if (!s.canceled && !s.data.absent) starts.set([s.date,s.track,s.race_number,s.program_number].join('/'), s);
  const next = [...starts.values()].sort((a,b)=>a.date.localeCompare(b.date) || (a.time || '99').localeCompare(b.time || '99')).slice(0,6);
  return `<section class="panel"><div class="section-heading"><h2>${e(t.followedNext)}</h2>${link('saved',{},e(t.saved),'text-link')}</div>${next.length ? `<ul class="row-list">${next.map(s => `<li>${raceLink(s, s.race_number, `
    ${dayAndTime(s.date,s.time)}${avatar('horse',s.horse_id,s.data.horseName,'small')}
    <span><b>${e(s.data.horseName)}</b><small>${e([s.venue, t.race(s.race_number), s.data.driverName].filter(Boolean).join(' · '))}</small></span>`)}</li>`).join('')}</ul>`
    : `<p class="muted">${e(t.noUpcoming)}</p>`}</section>`;
}

function winOdds(w) {
  const odds = quotedOdds(w.winOdds);
  return odds ? `${t.oddsShort} ${format('odds',odds)}` : '';
}

function winners(meeting) {
  return `<article class="panel"><div class="section-heading"><h3>${raceLink(meeting, meeting.winners[0].startNumber, `${avatar('track',meeting.track,venue(meeting),'small')}<span><b>${e(venue(meeting))}</b></span>`, 'entity')}</h3>
      <time datetime="${e(meeting.date)}">${e(dateText(meeting.date,{weekday:'short',year:undefined}))}</time></div>
    <ol class="winner-strip">${meeting.winners.map(w => `<li>${raceLink(meeting, w.startNumber, cloth(w.startNumber), '', [t.race(w.startNumber), kilometerTime(w,''), winOdds(w)].filter(Boolean).join(' · '))}
        <div>${entity('horse',w.horseId,w.horseName,{returnTo:home})}${entity('driver',w.driverId,w.driverName || t.unknown,{returnTo:home,size:'tiny'})}</div></li>`).join('')}</ol></article>`;
}

function leaders(boards, year) {
  const titles = {horse:t.horses, driver:t.drivers, trainer:t.trainers};
  if (!Object.values(boards).some(rows => rows.length)) return '';
  return `<section class="panel home-leaders"><h2>${e(t.yearLeaders(year))}</h2>
    <div class="leader-columns">${Object.entries(titles).map(([role,title]) => `<div><div class="section-heading"><h3>${e(title)}</h3>${link('analytics',{role,metric:'wins',period:'year'},e(t.allLeaders),'text-link')}</div><ol>${boards[role].map(r => `<li>
      ${entity(role,r.id,r.name,{returnTo:home})}<strong data-tip="${e(`${t.winCount(format('count',r.wins))}, ${t.startCount(format('count',r.starts))}`)}">${e(format('count',r.wins))}</strong></li>`).join('')}</ol></div>`).join('')}</div></section>`;
}

export function homePage(data, {today, clock, followed}) {
  const first = data.meetings.filter(m => m.date === data.meetings[0]?.date);
  const rest = data.meetings.slice(first.length);
  const heading = !first.length ? t.home : first[0].date === today ? t.todayRaces : t.nextRaces;
  // Today's winners already stand on their races.
  const results = data.results.filter(r => !first.some(m => m.date === r.date && m.track === r.track)).slice(0,3);
  return `<div class="home"><section class="home-today"><div class="page-heading"><h1 tabindex="-1">${e(heading)}</h1><p>${e(dateText(today,{weekday:'long'}))}</p></div>
      ${first.length ? first.map(m=>meetingPanel(m,today,clock)).join('')
        : empty(t.noNextRaces,'',link('calendar',{range:'all'},e(t.archive),'button'))}</section>
    <div class="home-next">${followed ? followedNext(followed) : ''}${rest.length ? comingUp(rest) : ''}</div>
    ${results.length ? `<section class="home-winners"><h2>${e(t.latestWinners)}</h2><div>${results.map(winners).join('')}</div></section>` : ''}
    ${leaders(data.leaders,today.slice(0,4))}</div>`;
}
