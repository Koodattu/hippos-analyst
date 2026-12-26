import { escapeHtml as e, addDays, byStartTime, kilometerTime, quotedOdds, raceState, route } from './model.mjs';
import { fi as t } from './locales/fi.mjs';
import { link, dateText, badge, empty, entity, raceMeta, raceNumber, format } from './ui.mjs';
import { avatar } from './photos.mjs';

const home = route('home');
const venue = m => m.venue || m.city || m.track;
const raceLink = (m, number, label, cls = '', tip = '') => link('calendar', {day:m.date, course:m.track, ...(number ? {number} : {}), from:addDays(m.date,-1), to:addDays(m.date,6)}, label, cls, tip);

// The first race still waiting for its result. Later days start from the top.
export function nextRace(meeting, today, clock) {
  if (meeting.date !== today) return null;
  return byStartTime(meeting.races).find(race => !race.has_results && (race.data.plannedTime || '') >= clock)?.number ?? null;
}

export function dayName(day, today) {
  return day === today ? t.today : day === addDays(today,1) ? t.tomorrow : dateText(day, {weekday:'long',year:undefined});
}

// Every list on the page has the same row: a mark, a name, a detail and a value on the
// right. Rows are one height, so neighbouring cards keep their lines level.
const row = (mark, name, detail, value = '') => `${mark}<span class="row-name">${name}</span><span class="row-detail">${detail}</span>${value && `<span class="row-value">${value}</span>`}`;
const strip = (title, side = '') => `<header><h3>${title}</h3>${side}</header>`;
const dayAndTime = (day, time) => `<time datetime="${e(day)}"><b>${e(dateText(day,{weekday:'short',year:undefined}))}</b>${time ? ` ${e(time)}` : ''}</time>`;

function raceRow(m, r, next, today, clock) {
  const w = r.winner, state = raceState(r, m.date, today, clock);
  const tip = [raceMeta(r), w ? [w.driverName, kilometerTime(w,''), winOdds(w)].filter(Boolean).join(' · ') : ''].filter(Boolean).join('\n');
  const name = w ? `${avatar('horse',w.horseId,w.horseName,'small')}<b>${e(w.horseName)}</b>`
    : `<span>${e([r.distance && `${r.distance} m`, r.entry_count && t.runnerCount(r.entry_count)].filter(Boolean).join(' · '))}</span>`;
  const detail = w ? `${avatar('driver',w.driverId,w.driverName || t.unknown,'tiny')}<span>${e(w.driverName || t.unknown)}</span>`
    : next ? `<em>${e(t.nextUp)}</em>` : state === 'upcoming' ? '' : `<span>${e(t.raceStates[state])}</span>`;
  return `<li>${raceLink(m, r.number, row(raceNumber(r.number, state !== 'upcoming'), name, detail, `<time>${e(r.data.plannedTime || t.unknown)}</time>`), next ? 'next' : '', tip)}</li>`;
}

function meetingCard(m, today, clock) {
  const next = nextRace(m, today, clock);
  const about = [m.date !== today && dayName(m.date,today), m.start_time && t.at(m.start_time.slice(0,5)), m.name].filter(Boolean).join(' · ');
  return `<article class="list-card meeting-panel">${strip(raceLink(m, next, `${avatar('track',m.track,venue(m),'small')}<span><b>${e(venue(m))}</b></span>`, 'entity'),
      `<p>${e(about)}</p>${m.canceled ? badge(t.canceled,'warning') : raceLink(m, next, e(t.openRaces), 'text-link')}`)}
    ${m.races.length ? `<ol class="race-rows">${byStartTime(m.races).map(r => raceRow(m,r,r.number === next,today,clock)).join('')}</ol>` : `<p class="list-empty">${e(t.noRaces)}</p>`}
  </article>`;
}

function followedStarts(profiles) {
  const starts = new Map();
  for (const profile of profiles) for (const s of profile.upcoming)
    if (!s.canceled && !s.data.absent) starts.set([s.date,s.track,s.race_number,s.program_number].join('/'), s);
  return [...starts.values()].sort((a,b)=>a.date.localeCompare(b.date) || (a.time || '99').localeCompare(b.time || '99')).slice(0,4);
}

function comingUp(meetings, starts) {
  const days = `<ol>${meetings.map(m => `<li>${raceLink(m, '', row(avatar('track',m.track,venue(m),'small'), `<b>${e(venue(m))}</b>`,
    m.canceled ? badge(t.canceled,'warning') : `<span>${e(m.name)}</span>`, dayAndTime(m.date,m.start_time?.slice(0,5))), '', [m.name, m.race_count && t.raceCount(m.race_count)].filter(Boolean).join('\n'))}</li>`).join('')}</ol>`;
  const followed = starts.length ? `${strip(e(t.followedNext),link('saved',{},e(t.saved),'text-link'))}<ol>${starts.map(s => `<li>${raceLink(s, s.race_number,
    row(avatar('horse',s.horse_id,s.data.horseName,'small'), `<b>${e(s.data.horseName)}</b>`, `<span>${e(`${s.venue}, ${t.race(s.race_number).toLowerCase()}`)}</span>`, dayAndTime(s.date,s.time)), '', s.data.driverName)}</li>`).join('')}</ol>` : '';
  if (!meetings.length && !followed) return '';
  return `<section class="home-next"><div class="section-heading"><h2>${e(t.comingUp)}</h2>${link('calendar',{},e(t.calendar),'text-link')}</div>
    <div class="list-card">${followed}${followed && meetings.length ? strip(e(t.meetingHeading)) : ''}${meetings.length ? days : ''}</div></section>`;
}

function winOdds(w) {
  const odds = quotedOdds(w.winOdds);
  return odds ? `${t.oddsShort} ${format('odds',odds)}` : '';
}

function winners(meeting) {
  return `<article class="list-card">${strip(raceLink(meeting, meeting.winners[0].startNumber, `${avatar('track',meeting.track,venue(meeting),'small')}<span><b>${e(venue(meeting))}</b></span>`, 'entity'),
      `<time datetime="${e(meeting.date)}">${e(dateText(meeting.date,{weekday:'short',year:undefined}))}</time>`)}
    <ol>${meeting.winners.map(w => `<li>${row(raceLink(meeting, w.startNumber, raceNumber(w.startNumber, true), '', [t.race(w.startNumber), kilometerTime(w,''), winOdds(w)].filter(Boolean).join(' · ')),
        entity('horse',w.horseId,w.horseName,{returnTo:home}), entity('driver',w.driverId,w.driverName || t.unknown,{returnTo:home,size:'tiny'}))}</li>`).join('')}</ol></article>`;
}

function leaders(boards, year) {
  const titles = {horse:t.horses, driver:t.drivers, trainer:t.trainers};
  if (!Object.values(boards).some(rows => rows.length)) return '';
  return `<section class="home-leaders"><div class="section-heading"><h2>${e(t.yearLeaders(year))}</h2></div>
    <div class="list-card">${Object.entries(titles).map(([role,title]) => `${strip(e(title),link('analytics',{role,metric:'wins',period:'year'},e(t.allLeaders),'text-link'))}<ol>${boards[role].slice(0,3).map(r => `<li>
      ${entity(role,r.id,r.name,{returnTo:home})}<strong class="row-value" data-tip="${e(`${t.winCount(format('count',r.wins))}, ${t.startCount(format('count',r.starts))}`)}">${e(format('count',r.wins))}</strong></li>`).join('')}</ol>`).join('')}</div></section>`;
}

export function homePage(data, {today, clock, followed}) {
  const first = data.meetings.filter(m => m.date === data.meetings[0]?.date);
  const rest = data.meetings.slice(first.length);
  const heading = !first.length ? t.home : first[0].date === today ? t.todayRaces : t.nextRaces;
  // Today's winners already stand on their races.
  const results = data.results.filter(r => !first.some(m => m.date === r.date && m.track === r.track)).slice(0,2);
  return `<div class="home"><section class="home-today"><div class="section-heading"><h1 tabindex="-1">${e(heading)}</h1><span>${e(dateText(today,{weekday:'long'}))}</span></div>
      ${first.length ? first.map(m=>meetingCard(m,today,clock)).join('')
        : empty(t.noNextRaces,'',link('calendar',{range:'all'},e(t.archive),'button'))}</section>
    ${comingUp(rest,followed ? followedStarts(followed) : [])}
    ${results.length ? `<section class="home-winners"><div class="section-heading"><h2>${e(t.latestWinners)}</h2></div><div>${results.map(winners).join('')}</div></section>` : ''}
    ${leaders(data.leaders,today.slice(0,4))}</div>`;
}
