export function escapeHtml(value) {
  return String(value ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

export function localDay(now = new Date()) {
  const parts = new Intl.DateTimeFormat('en-CA', { timeZone: 'Europe/Helsinki', year: 'numeric', month: '2-digit', day: '2-digit' }).formatToParts(now);
  return ['year', 'month', 'day'].map(type => parts.find(p => p.type === type).value).join('-');
}

export function addDays(day, count) {
  const date = new Date(`${day}T12:00:00Z`);
  date.setUTCDate(date.getUTCDate() + count);
  return date.toISOString().slice(0, 10);
}

export function route(name, params = {}) {
  return `#/${name}${Object.keys(params).length ? '?' + new URLSearchParams(params) : ''}`;
}

export function parseRoute(hash) {
  const [name, query = ''] = hash.replace(/^#\/?/, '').split('?');
  return { name: name || 'home', params: Object.fromEntries(new URLSearchParams(query)) };
}

// Filtering, paging and race selection update the current view in place.
// Opening another entity is a new page, even when it shares a route name.
export function sameView(previous, next) {
  if (!previous || previous.name !== next.name) return false;
  const keys = {horse:['id'], track:['id'], person:['id'], party:['id','role'],
    race:['date','track'], meeting:['date','track']}[next.name] || [];
  return keys.every(key => previous.params[key] === next.params[key]);
}

export function returnContext(hash, depth = 3) {
  const {name,params} = parseRoute(hash);
  if (params.returnTo) {
    if (depth > 1) params.returnTo = returnContext(params.returnTo, depth - 1);
    else delete params.returnTo;
  }
  return route(name,params);
}

export function raceOrder(params) {
  return params.order === 'result' ? 'result' : 'program';
}

export function withRaceOrder(hash, order) {
  const { name, params } = parseRoute(hash);
  return route(name, { ...params, order: raceOrder({ order }) });
}

export function horseReturnRoute(returnTo) {
  if (typeof returnTo === 'string' && returnTo.startsWith('#/')) {
    const target = parseRoute(returnTo);
    if (['home', 'horses', 'horse', 'calendar', 'race', 'saved', 'people', 'person', 'party', 'tracks', 'track', 'predictions', 'analytics'].includes(target.name)) return target;
  }
  return { name: 'horses', params: {} };
}

export function personReturnRoute(returnTo, role) {
  if (typeof returnTo === 'string' && returnTo.startsWith('#/')) {
    const target = parseRoute(returnTo);
    if (['home', 'people', 'person', 'party', 'horse', 'race', 'calendar', 'saved', 'analytics'].includes(target.name)) return target;
  }
  return { name: 'people', params: { role } };
}

export function personReference(entry, role) {
  const id = String(entry[`${role}Id`] ?? '').trim();
  return ['driver', 'trainer'].includes(role) && id && id !== '0' ? { role, id } : null;
}

export function dateRange(params, overview, today) {
  if (params.from && params.to) return { from: params.from, to: params.to };
  if (params.range === 'all' && overview.first_date) return { from: overview.first_date, to: overview.last_date };
  return { from: addDays(today, -1), to: addDays(today, 6) };
}

// Results come first: a race with them has been run, whatever the clock says.
export function raceState(race, date, today, clock) {
  if (race.has_results) return 'finished';
  if (date < today) return 'missing';
  return date === today && race.data?.plannedTime && race.data.plannedTime < clock ? 'waiting' : 'upcoming';
}

export function byStartTime(races) {
  return [...races].sort((a,b) => (a.data.plannedTime || '99').localeCompare(b.data.plannedTime || '99'));
}

export function calendarSelection(meetings, params, today) {
  const waiting = race => race.entry_count > 0 && !race.has_results;
  const meeting = meetings.find(m => m.date === params.day && m.track === params.course)
    || meetings.find(m => m.date === today && !m.canceled && m.races.some(waiting))
    || meetings.find(m => m.date >= today && !m.canceled)
    || meetings.find(m => m.date >= today)
    || meetings.at(-1);
  if (!meeting) return null;
  const race = meeting.races.find(r => r.number === params.number)
    || (meeting.date === today && !params.number && meeting.races.find(waiting))
    || meeting.races[0];
  return { meeting, number: race?.number };
}

export function calendarParams(params, meeting, number) {
  const result = { ...params, day: meeting.date, course: meeting.track };
  if (number) result.number = number;
  else delete result.number;
  return result;
}

export function calendarPage(params, range, offset) {
  // Pin the range so newly collected dates cannot move the page on refresh.
  return { from: range.from, to: range.to, track: params.track || '',
    offset: String(offset), order: raceOrder(params),
    ...(params.sort ? {sort:params.sort,dir:params.dir || 'asc'} : {}) };
}

export function hasResult(entry) {
  return !entry.absent && (Boolean(String(entry.disqualifiedCode ?? '').trim()) || !['', '0'].includes(String(entry.placing ?? '').trim()));
}

export function resultText(entry, field, missing = '—') {
  if (!hasResult(entry)) return missing;
  if (field === 'placing') {
    const code = String(entry.disqualifiedCode ?? '').trim().toLowerCase();
    const placing = String(entry.placing ?? '').trim();
    if (code) return code === 'hlo' && /^1\d{2}$/.test(placing) && Number(placing)>100 ? `${code}${Number(placing)-100}` : code;
    // Preserve unresolved numeric codes explicitly; never invent a finishing place.
    if (/^\d+$/.test(placing) && Number(placing)>=100) return `[${placing}]`;
  }
  const value = entry[field];
  return value === null || value === undefined || value === '' ? missing : String(value);
}

export function isWinner(entry) {
  // Accept an explicit first place or Hippos's equality suffix, never codes or scratches.
  return hasResult(entry) && !String(entry.disqualifiedCode ?? '').trim() && /^1=?$/.test(String(entry.placing).trim());
}

export function podiumPlace(entry) {
  if (!hasResult(entry) || String(entry.disqualifiedCode ?? '').trim()) return null;
  const match = String(entry.placing ?? '').trim().match(/^([123])=?$/);
  return match ? Number(match[1]) : null;
}

// Nobody looks for the fewest wins first.
const biggestFirst = new Set(['starts','wins','rate','money','driver_wins','trainer_wins','horses','entries','prize']);

export function nextSort(params, key) {
  const [first, second] = biggestFirst.has(key) ? ['desc','asc'] : ['asc','desc'];
  if (params.sort !== key) return { sort: key, dir: first };
  return params.dir === second ? { sort: '', dir: '' } : { sort: key, dir: second };
}

export function numericValue(value) {
  const match = String(value ?? '').trim().match(/^(\d+(?:[.,]\d+)?)(?:[a-zA-Z]|=)*$/);
  return match ? Number(match[1].replace(',', '.')) : null;
}

export function showRaceDistance(race, entries) {
  const base = Number(race.distance);
  return race.start_form === 'TASOITUSAJO' || !Number.isInteger(base) || base <= 0
    || !entries.length || entries.some(entry => Number(entry.distance) !== base);
}

export function visibleForecast(prediction) {
  return prediction?.status === 'ready' || (prediction?.status === 'changed_field'
    && ['forecast','neural','cat5'].includes(prediction.mode) && Array.isArray(prediction.runners));
}

export function runnerPrediction(entry, prediction) {
  if (!visibleForecast(prediction) || (entry.absent && prediction.status === 'ready')) return null;
  const runner = prediction.runners.find(r => r.horse_id === String(entry.horseId) && r.number === String(entry.programNumber));
  return runner && Number.isFinite(runner.probability) && runner.probability >= 0 && runner.probability <= 1 ? runner : null;
}

const collator = new Intl.Collator('fi', { numeric: true, sensitivity: 'base' });

export function orderEntries(entries, order, form = {}, toto = null, prediction = null) {
  const params = typeof order === 'object' ? order : { sort: order === 'result' ? 'placing' : 'number', dir: 'asc' };
  const resultNumber = (entry, key) => hasResult(entry) ? numericValue(entry[key]) : null;
  const placingNumber = entry => !String(entry.disqualifiedCode ?? '').trim() && /^[1-9]\d?=?$/.test(String(entry.placing ?? '').trim()) ? resultNumber(entry,'placing') : null;
  const fields = {
    number: entry => numericValue(entry.programNumber), name: entry => entry.horseName,
    driver: entry => entry.driverName || null, trainer: entry => entry.trainerName || null,
    distance: entry => numericValue(entry.distance), odds: entry => numericValue(runnerMarket(entry, toto).value),
    placing: placingNumber,
    prediction: entry => runnerPrediction(entry,prediction)?.probability ?? null,
    cat5: entry => runnerPrediction(entry,prediction?.cat5)?.probability ?? null,
    neural: entry => runnerPrediction(entry,prediction?.neural)?.probability ?? null,
    time: entry => resultNumber(entry, entry.shortKilometerTime ? 'shortKilometerTime' : 'kilometerTime'),
    prize: entry => resultNumber(entry, 'price'),
    form: entry => { const r = form[entry.horseId]?.[0]?.data; return r ? placingNumber(r) : null; },
  };
  const value = fields[params.sort] || fields.number;
  return [...entries].sort((a, b) => {
    const x = value(a), y = value(b);
    const compared = x == null || y == null ? Number(x == null) - Number(y == null)
      : (typeof x === 'number' ? x - y : collator.compare(x, y)) * (params.dir === 'desc' ? -1 : 1);
    // Horses that ran come before those that never started.
    const started = params.sort === 'placing' ? Number(hasResult(b)) - Number(hasResult(a)) : 0;
    return compared || started || Number(a.programNumber) - Number(b.programNumber) || String(a.horseId).localeCompare(String(b.horseId));
  });
}

export function calendarRaceRoute(params) {
  return route('calendar', { from: params.date, to: params.date, day: params.date,
    course: params.track, number: params.number,
    ...(params.order ? {order:params.order} : {}),
    ...(params.sort ? {sort:params.sort,dir:params.dir || 'asc'} : {}),
    ...(params.returnTo ? {returnTo:returnContext(params.returnTo)} : {}) });
}

export function historyStats(starts) {
  const entries = starts.map(s => s.data);
  return { starts: entries.length, results: entries.filter(hasResult).length, wins: entries.filter(isWinner).length };
}

export function kilometerTime(entry, missing = '—') {
  return resultText(entry, entry.shortKilometerTime ? 'shortKilometerTime' : 'kilometerTime', missing);
}

export function splitStarts(starts, today) {
  const upcoming = [], history = [];
  for (const start of starts) {
    (start.date >= today && !hasResult(start.data) ? upcoming : history).push(start);
  }
  upcoming.sort((a, b) => a.date.localeCompare(b.date) || Number(a.race_number) - Number(b.race_number));
  return { upcoming, history };
}

export function coverageState(day) {
  if (day.fetched_at === null) return 'notCollected';
  if (!day.meetings) return 'emptyCalendar';
  if (day.missing_lists || day.fields < day.races) return 'partialCollection';
  return day.races ? 'completeCollection' : 'emptyRaceLists';
}

// Provider observations stay separate; a missing new quote never revives an old one.
export function quotedOdds(value) {
  if (typeof value !== 'number' && typeof value !== 'string') return null;
  if (typeof value === 'string' && !/^\d+(?:\.\d+)?$/.test(value)) return null;
  const number = Number(value);
  return Number.isFinite(number) && number >= 1 ? number : null;
}

export function runnerMarket(entry, toto) {
  const runner = toto?.match_status === 'matched'
    ? toto.runners.find(r => r.horse_id === entry.horseId && r.startNumber === String(entry.programNumber)) : null;
  if (runner && toto.observations.length) {
    const history = toto.observations.map(observation => {
      const quote = observation.data.odds.find(r => r.horse_id === entry.horseId && r.number === String(entry.programNumber));
      return { value: quote && !runner.scratched ? quotedOdds(quote.probable / 100) : null,
        observedAt: observation.observed_at, sourceAt: observation.data.updated, phase: observation.phase };
    });
    return { source:'Veikkaus', value:history[0].value, history, runner };
  }
  return { source:'Hippos', value:entry.absent ? null : quotedOdds(entry.winOdds), history:[], runner };
}

export function equipmentCodes(entry) {
  const yesNo = value => value === 'K' ? true : value === 'E' ? false : null;
  return { front:yesNo(entry.shoesFront), rear:yesNo(entry.shoesBack), american:yesNo(entry.americanSulkyKEX) };
}

// Upcoming lists arrive in time order. A scratched or cancelled entry
// does not move a profile ahead of an active start.
function firstActive(profile) {
  return profile.upcoming.find(row => !row.canceled && !row.data.absent);
}

export function compareFollowed(a,b) {
  const x = firstActive(a), y = firstActive(b);
  if (!x || !y) return Number(!x) - Number(!y);
  return x.date.localeCompare(y.date) || (x.time || '99').localeCompare(y.time || '99');
}
