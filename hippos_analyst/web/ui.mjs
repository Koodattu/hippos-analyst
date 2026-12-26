import { escapeHtml as e, route, calendarRaceRoute, hasResult, kilometerTime, podiumPlace, resultText, returnContext } from './model.mjs';
import { fi as t } from './locales/fi.mjs';
import { avatar, trackTitle } from './photos.mjs';

// What has changed on the racecard since the shown forecasts were made.
export function forecastChanges(models) {
  const changed = models.filter(([,forecast])=>forecast.status === 'changed_field');
  if (!changed.length) return '';
  const groups = new Map();
  for (const [name, forecast] of changed) {
    const text = (forecast.changes || []).map(([kind,n])=>t.fieldChanges[kind]?.(n)).filter(Boolean).join('\n');
    groups.set(text, [...groups.get(text) || [], name]);
  }
  const lines = [...groups].flatMap(([text,names])=>[names.length === models.length ? '' : `${names.join(', ')}:`, text]).filter(Boolean);
  return `<span class="badge warning" tabindex="0" data-tip="${e([t.changedSinceForecast,...lines].join('\n'))}">${e(t.changedSinceForecast)}</span>`;
}

const paths = {
  home: '<path d="m3.5 11 8.5-7 8.5 7M6 9.5V20h12V9.5M10 20v-5.5h4V20"/>',
  calendar: '<rect x="3" y="5" width="18" height="16" rx="2"/><path d="M16 3v4M8 3v4M3 11h18m-13 4h2m4 0h2"/>',
  trackMark: '<g transform="rotate(-28 12 12)"><rect x="1.5" y="5" width="21" height="14" rx="7"/><rect x="5" y="8.5" width="14" height="7" rx="3.5"/><path d="M14 5v3.5"/></g>',
  horseshoe: '<path d="m5 3 4 1.5C7.5 7.6 6.5 10 6.5 12.7a5.5 5.5 0 0 0 11 0c0-2.7-1-5.1-2.5-8.2L19 3c1.7 3.6 2.5 6.8 2.5 9.7a9.5 9.5 0 0 1-19 0C2.5 9.8 3.3 6.6 5 3Z"/><path d="M4.6 11.5v.7m14.8-.7v.7M8 18.7l.6.3m7.4-.3-.6.3"/>',
  people: '<circle cx="9" cy="8" r="3.4"/><path d="M2.5 20v-1.5a6.5 6.5 0 0 1 13 0V20M15.5 4.9a3.4 3.4 0 0 1 0 6.4M18 14a5.4 5.4 0 0 1 3.5 5.1V20"/>',
  bookmark: '<path d="M6 4.5A1.5 1.5 0 0 1 7.5 3h9A1.5 1.5 0 0 1 18 4.5V21l-6-4-6 4Z"/>',
  analytics: '<path d="M4 4v16h17M8 16v-4m5 4V6m5 10V9"/>',
  target: '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="5"/><circle cx="12" cy="12" r="1"/>',
  archive: '<rect x="3" y="4" width="18" height="5" rx="1"/><path d="M5 9v11h14V9M10 13h4"/>',
  more: '<path d="M4 7h16M4 12h16M4 17h16"/>',
  arrow: '<path d="M5 12h14m-5-5 5 5-5 5"/>', back: '<path d="M19 12H5m5-5-5 5 5 5"/>',
  chevron: '<path d="m6 9 6 6 6-6"/>',
  search: '<circle cx="10.5" cy="10.5" r="6.5"/><path d="m16 16 5 5"/>',
  close: '<path d="M6 6l12 12M18 6 6 18"/>',
  pin: '<path d="M19 10c0 5-7 11-7 11S5 15 5 10a7 7 0 0 1 14 0Z"/><circle cx="12" cy="10" r="2"/>',
  clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  external: '<path d="M14 3h7v7m0-7L10 14M10 3H4v17h17v-6"/>',
  sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2.5v2M12 19.5v2M2.5 12h2M19.5 12h2M5.3 5.3l1.4 1.4M17.3 17.3l1.4 1.4M18.7 5.3l-1.4 1.4M6.7 17.3l-1.4 1.4"/>',
  moon: '<path d="M20 14.5A8.5 8.5 0 0 1 9.5 4a8.5 8.5 0 1 0 10.5 10.5Z"/>',
  play: '<path d="M8 5v14l11-7Z"/>', pause: '<path d="M8 5v14M16 5v14"/>',
};

export const icon = name => `<svg class="icon" aria-hidden="true" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">${paths[name]}</svg>`;

export const link = (name, params, label, cls = '', tip = '') => `<a class="${cls}" ${tip ? `data-tip="${e(tip)}"` : ''} ${cls.split(' ').includes('selected')?'aria-current="page"':''} href="${e(name === 'race' ? calendarRaceRoute(params) : route(name, params))}">${label}</a>`;

const dates = new Map();
export function dateText(day, options = {}) {
  const key = [options.weekday, 'year' in options ? options.year : 'numeric'].join('/');
  if (!dates.has(key)) dates.set(key, new Intl.DateTimeFormat('fi-FI',
    { day: 'numeric', month: 'numeric', year: 'numeric', ...options, timeZone: 'Europe/Helsinki' }));
  return dates.get(key).format(new Date(`${day}T12:00:00Z`));
}

// Busiest role first: "Valmentaja ja ohjastaja".
export const roleText = roles => new Intl.ListFormat('fi').format(roles.map((role,i) => i ? t[role].toLowerCase() : t[role]));

// A race number is a filled tile: blue while the race is ahead, grey once it is over.
export const raceNumber = (number, over, hint = t.race(number)) =>
  `<span class="race-number${over ? ' over' : ''}" aria-hidden="true">${e(number)}</span><span class="sr-only">${e(hint)}${over ? `, ${e(t.raceStates.finished.toLowerCase())}` : ''}</span>`;

export const badge = (label, cls = '') => `<span class="badge ${cls}">${e(label)}</span>`;
export const empty = (title, hint, action = '') => `<div class="empty">${icon('search')}<h2>${e(title)}</h2>${hint ? `<p>${e(hint)}</p>` : ''}${action}</div>`;

export function raceMeta(r) {
  return [r.distance ? `${r.distance} m` : '', t.forms[r.start_form] || r.start_form, t.breeds[r.breed] || r.breed, r.data.monte ? t.monte : '', r.data.startType !== 'TOTO' ? t.types[r.data.startType] || r.data.startType : ''].filter(Boolean).join(' · ');
}

const numbers = {
  count: new Intl.NumberFormat('fi-FI'),
  rate: new Intl.NumberFormat('fi-FI',{style:'percent',maximumFractionDigits:1}),
  money: new Intl.NumberFormat('fi-FI',{style:'currency',currency:'EUR',maximumFractionDigits:0}),
  odds: new Intl.NumberFormat('fi-FI',{minimumFractionDigits:2,maximumFractionDigits:2}),
  change: new Intl.NumberFormat('fi-FI',{style:'percent',maximumFractionDigits:1,signDisplay:'exceptZero'}),
  short: new Intl.NumberFormat('fi-FI',{notation:'compact',maximumFractionDigits:1}),
};
export const format = (kind, value) => value == null ? t.unknown : numbers[kind].format(value);

const named = (picture, name, detail) => `${picture}<span><b>${e(name)}</b>${detail ? `<small>${detail}</small>` : ''}</span>`;
const here = () => returnContext(location.hash);

// Every horse, person and track looks the same everywhere: picture, name and one link.
// The detail is ready-made HTML.
export function entity(kind, id, name, {returnTo, detail = '', size = 'small'} = {}) {
  const content = named(avatar(kind,id,name,size),name,detail);
  if (!id || String(id) === '0') return `<span class="entity">${content}</span>`;
  const [page, params] = kind === 'horse' ? ['horse',{id}] : kind === 'track' ? ['track',{id:`hippos-${id}`}]
    : [['owner','breeder'].includes(kind) ? 'party' : 'person',{role:kind,id}];
  return link(page,{...params,returnTo:returnTo ?? here()},content,'entity');
}

// A race is known by its track, so it carries the track's picture.
export const raceEntity = ({date, track, race_number}, detail, {name = trackTitle(track), returnTo} = {}) =>
  link('race',{date,track,number:race_number,returnTo:returnTo ?? here()},named(avatar('track',track,name,'small'),name,detail),'entity');

function resultTip(data) {
  if (data.absent) return t.absentTip;
  const code = String(data.disqualifiedCode ?? '').trim().toLowerCase();
  return code ? t.resultCodes[code] || (code.startsWith('h') ? t.disqualified : '') : '';
}

export function placeChip(data, tip = resultTip(data)) {
  return `<span class="place" data-podium="${podiumPlace(data) ?? ''}" ${tip ? `data-tip="${e(tip)}"` : ''}>${e(data.absent ? t.absent : resultText(data,'placing',t.unknown))}</span>`;
}

// Latest results as chips, newest first. The tooltip tells the whole start.
export function formChips(starts, {person = false, dates = null} = {}) {
  if (!starts.length) return `<span class="muted">${e(t.unknown)}</span>`;
  return `<ol class="form-chips" aria-label="${e(t.recentFirst)}">${starts.map(s => {
    const r = s.data, place = podiumPlace(r) || (hasResult(r) && /^\d+$/.test(resultText(r,'placing')) ? resultText(r,'placing') : '');
    const facts = [place && t.placed(place), resultTip(r), hasResult(r) && kilometerTime(r,''), r.distance && `${r.distance} m`, !person && r.driverName].filter(Boolean);
    const type = r.startType && !['TOTO','PAIKALLIS'].includes(r.startType) ? t.types[r.startType] || r.startType : '';
    const tip = [`${dateText(s.date)} ${s.venue || trackTitle(s.track)}`, ...(person ? [r.horseName] : []), facts.join(' · '), type].filter(Boolean).join('\n');
    return `<li>${placeChip(r,tip)}${dates ? `<small>${e(dates(s.date))}</small>` : ''}</li>`;
  }).join('')}</ol>`;
}
