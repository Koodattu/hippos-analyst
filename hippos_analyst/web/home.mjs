import { escapeHtml as e, addDays, kilometerTime, quotedOdds, route } from './model.mjs';
import { fi as t } from './locales/fi.mjs';
import { icon, link, dateText, badge, empty, raceMeta, format } from './ui.mjs';
import { avatar } from './photos.mjs';

const home = route('home');
const venue = m => m.venue || m.city || m.track;
const raceLink = (m, number, label, cls = '') => link('calendar', {day:m.date, course:m.track, ...(number ? {number} : {}), from:addDays(m.date,-1), to:addDays(m.date,6)}, label, cls);

// The first race still waiting for its result. Later days start from the top.
export function nextRace(meeting, today, clock) {
  if (meeting.date !== today) return null;
  return [...meeting.races].sort((a,b)=>(a.data.plannedTime || '99').localeCompare(b.data.plannedTime || '99'))
    .find(race => !race.has_results && (race.data.plannedTime || '') >= clock)?.number ?? null;
}

export function dayName(day, today) {
  return day === today ? t.today : day === addDays(today,1) ? t.tomorrow : dateText(day, {weekday:'long',year:undefined});
}

function photoCredit(image) {
  const author = [image.author, image.license].filter(Boolean).join(', ') || image.publisher;
  return `<a class="photo-credit" href="${e(image.source)}" target="_blank" rel="noreferrer">${e(t.photoCredit(author))}</a>`;
}

function nextMeeting(m, today, clock, image) {
  const next = nextRace(m, today, clock);
  const races = [...m.races].sort((a,b)=>(a.data.plannedTime || '99').localeCompare(b.data.plannedTime || '99'));
  return `<article class="next-meeting${image ? ' with-photo' : ''}">
    <header>${image ? `<img class="meeting-photo" src="${e(image.path)}" alt="" width="${Number(image.width)||960}" height="${Number(image.height)||640}">` : ''}
      <div class="meeting-title"><p>${e(dayName(m.date,today))}${m.start_time ? ` ${e(t.at(m.start_time.slice(0,5)))}` : ''}</p>
        <h2>${raceLink(m, next, e(venue(m)))}</h2>${m.name ? `<p class="event-name">${e(m.name)}</p>` : ''}${m.canceled ? badge(t.canceled,'warning') : ''}
      </div>${image ? photoCredit(image) : ''}</header>
    ${races.length ? `<ol class="race-list">${races.map(r => `<li>${raceLink(m, r.number, `<time>${e(r.data.plannedTime || t.unknown)}</time>
        <strong>${e(t.race(r.number))}</strong><span>${e(raceMeta(r))}</span>
        <small>${r.has_results ? badge(t.results,'success') : r.number === next ? badge(t.nextUp,'accent') : r.entry_count ? e(t.horseCountShort(r.entry_count)) : ''}</small>`,
        r.number === next ? 'next' : '')}</li>`).join('')}</ol>` : `<p class="muted">${e(t.noRaces)}</p>`}
  </article>`;
}

function comingUp(meetings) {
  return `<section class="coming-up"><h2>${e(t.comingUp)}</h2><ul class="meeting-rows">${meetings.map(m => `<li>${raceLink(m, '', `
    <time datetime="${e(m.date)}"><b>${e(dateText(m.date,{weekday:'short',year:undefined}))}</b>${m.start_time ? `<span>${e(m.start_time.slice(0,5))}</span>` : ''}</time>
    <span><strong>${e(venue(m))}</strong>${m.name ? `<small>${e(m.name)}</small>` : ''}</span>
    ${m.canceled ? badge(t.canceled,'warning') : `<small class="race-count">${m.race_count ? e(t.raceCount(m.race_count)) : ''}</small>`}`)}</li>`).join('')}</ul>
    ${link('calendar',{},e(t.calendar),'button')}</section>`;
}

function followedNext(profiles) {
  const starts = new Map();
  for (const profile of profiles) for (const s of profile.upcoming)
    if (!s.canceled && !s.data.absent) starts.set([s.date,s.track,s.race_number,s.program_number].join('/'), s);
  const next = [...starts.values()].sort((a,b)=>a.date.localeCompare(b.date) || (a.time || '99').localeCompare(b.time || '99')).slice(0,6);
  return `<section class="followed-next"><h2>${e(t.followedNext)}</h2>${next.length ? `<ul class="meeting-rows">${next.map(s => `<li>${raceLink(s, s.race_number, `
    <time datetime="${e(s.date)}"><b>${e(dateText(s.date,{weekday:'short',year:undefined}))}</b><span>${e(s.time || '')}</span></time>
    <span><strong>${e(s.data.horseName)}</strong><small>${e([s.venue, t.race(s.race_number), s.data.driverName].filter(Boolean).join(' · '))}</small></span>`)}</li>`).join('')}</ul>`
    : `<p class="muted">${e(t.noUpcoming)}</p>`}${link('saved',{},e(t.saved),'button')}</section>`;
}

function winners(meeting) {
  return `<article class="winner-card"><header><h3>${raceLink(meeting, meeting.winners[0].startNumber, e(venue(meeting)))}</h3><time datetime="${e(meeting.date)}">${e(dateText(meeting.date,{weekday:'short',year:undefined}))}</time></header>
    <ol>${meeting.winners.map(w => {
      const odds = quotedOdds(w.winOdds);
      return `<li>${raceLink(meeting, w.startNumber, `<b aria-label="${e(t.race(w.startNumber))}">${e(w.startNumber)}</b>`, 'race-chip')}
        ${avatar('horse',w.horseId,w.horseName)}
        <div>${link('horse',{id:w.horseId,returnTo:home},e(w.horseName),'horse-name')}<small>${w.driverId && w.driverId !== '0' ? link('person',{role:'driver',id:w.driverId,returnTo:home},e(w.driverName)) : e(w.driverName || t.unknown)}</small></div>
        <span class="winner-numbers"><strong>${e(kilometerTime(w))}</strong>${odds ? `<small>${e(t.oddsShort)} ${e(format('odds',odds))}</small>` : ''}</span></li>`;
    }).join('')}</ol></article>`;
}

function leaders(boards, year) {
  const titles = {horse:t.horses, driver:t.drivers, trainer:t.trainers};
  if (!Object.values(boards).some(rows => rows.length)) return '';
  return `<section class="home-leaders"><div class="section-heading"><h2>${e(t.yearLeaders(year))}</h2>${link('analytics',{role:'driver',metric:'wins',period:'year'},e(t.allLeaders),'text-link')}</div>
    <div class="leader-columns">${Object.entries(titles).map(([role,title]) => `<article class="leader-card"><h3>${link('analytics',{role,metric:'wins',period:'year'},e(title))}</h3><ol>${boards[role].map(r => `<li>
      ${avatar(role,r.id,r.name)}<div>${link(role === 'horse' ? 'horse' : 'person',{id:r.id,...(role === 'horse' ? {} : {role}),returnTo:home},e(r.name),'horse-name')}<small>${e(t.startCount(format('count',r.starts)))}</small></div>
      <strong>${e(t.winCount(format('count',r.wins)))}</strong></li>`).join('')}</ol></article>`).join('')}</div></section>`;
}

export function homePage(data, {today, clock, followed}) {
  const first = data.meetings.filter(m => m.date === data.meetings[0]?.date);
  const rest = data.meetings.slice(first.length);
  const heading = !first.length ? t.home : first[0].date === today ? t.todayRaces : t.nextRaces;
  return `<div class="home"><div class="page-heading"><h1 tabindex="-1">${e(heading)}</h1><p>${e(dateText(today,{weekday:'long'}))}</p></div>
    <div class="home-top"><div><div class="next-meetings">${first.length ? first.map((m,i)=>nextMeeting(m,today,clock,i ? null : data.image)).join('')
      : empty(t.noNextRaces,'',link('calendar',{range:'all'},e(t.archive),'button'))}</div>${followed ? followedNext(followed) : ''}</div>
      <aside>${rest.length ? comingUp(rest) : ''}</aside></div>
    ${data.results.length ? `<section><h2>${e(t.latestWinners)}</h2><div class="winner-grid">${data.results.map(winners).join('')}</div></section>` : ''}
    ${leaders(data.leaders,today.slice(0,4))}</div>`;
}
