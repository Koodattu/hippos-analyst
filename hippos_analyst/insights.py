"""Archive-wide distributions, the front page and per-profile journeys. Read-only."""

import json
import re
import time
from collections import Counter, defaultdict
from datetime import date, timedelta

from . import analytics, api, packing, tracks
from .browse import numeric

# Before 2012 the source lists only a fraction of the meetings at the main tracks.
COMPLETE_FROM = 2012
REFRESH_SECONDS = 900
TYPES = {'TOTO': 'toto', 'LOUNAS': 'toto', 'PAIKALLIS': 'local', 'PONI': 'pony'}
BREEDS = {'LAMMINVERISET': 'warm', 'KYLMAVERISET': 'cold', 'SUOMENHEVOSET': 'finnhorse',
          'A_PONIT': 'pony', 'B_PONIT': 'pony'}
DISTANCES = (1500, 1900, 2400, 2900)


def race_details(db):
    """Yield settled races with the two fields kept only in the source list."""
    if not packing.enabled(db):
        yield from db.execute("""SELECT r.date,r.track,r.number,r.breed,r.start_form,r.distance,
            json_extract(r.data,'$.startType'),json_extract(r.data,'$.monte')
            FROM report_fields f JOIN races r USING(date,track,number) WHERE f.has_results=1""")
        return
    # Decode each meeting's list once instead of once per race through the view.
    current, races = None, []
    for *key, list_id, data in db.execute("""SELECT r.date,r.track,r.number,r.breed,r.start_form,r.distance,
            r.list_id,r.data FROM report_fields f JOIN race_rows r USING(date,track,number)
            WHERE f.has_results=1 ORDER BY r.list_id"""):
        if list_id is None:
            race = json.loads(data)
        else:
            if list_id != current:
                body, blob = db.execute("""SELECT s.body,b.payload FROM snapshot_rows s
                    LEFT JOIN blocks b ON b.id=s.block_id WHERE s.id=?""", (list_id,)).fetchone()
                races = json.loads(body if blob is None else packing.decode_field(blob, int(body)))
                current = list_id
            race = races[int(data)]
        yield (*key, race.get('startType'), race.get('monte'))


def pace_seconds(value):
    match = re.fullmatch(r'(\d)\.(\d\d)\.(\d)\D*', str(value or '').strip())
    return int(match[1]) * 60 + int(match[2]) + int(match[3]) / 10 if match else None


def dq_column(db):
    return 'e.dq' if packing.enabled(db) else "json_extract(e.data,'$.disqualifiedCode')"


def facts(archive):
    """Settled races grouped by day. Rebuilt at most every quarter of an hour:
    a collector commit changes one field, not the shape of twenty years.
    With a pinned version, warm.py decides when they are too old."""
    cache = archive.browse_cache
    db = archive.db
    cached = cache.get('insights') if cache is not None else None
    if cached and (archive.pinned is not None or time.monotonic() - cached[0] < REFRESH_SECONDS):
        return cached[2]
    latest = archive.version()
    if cached and cached[1] == latest:
        cache['insights'] = time.monotonic(), latest, cached[2]
        return cached[2]
    shared, days, comparable = {}, defaultdict(list), {}
    for day, track, number, breed, form, distance, kind, monte in race_details(db):
        metres = numeric(distance)
        band = sum(metres >= limit for limit in DISTANCES) if metres else None
        race = (track, TYPES.get(kind, 'other'), BREEDS.get(breed, 'mixed'), form, band, bool(monte))
        days[day].append(shared.setdefault(race, race))
        # Same start method, similar distance and no riders, so years stay comparable.
        if kind == 'TOTO' and form == 'RYHMALAHTO' and band == 2 and not monte and breed in ('LAMMINVERISET','KYLMAVERISET'):
            comparable[day, track, number] = race[2]
    paces = defaultdict(lambda: defaultdict(list))
    for day, track, number, km in db.execute(f"""SELECT e.date,e.track,e.race_number,e.kilometer_time FROM entries e
            WHERE e.placing IN ('1','1=') AND result_win(e.absent,e.placing,{dq_column(db)})"""):
        breed, seconds = comparable.get((day, track, number)), pace_seconds(km)
        if breed and seconds:
            paces[day[:4]][breed].append(seconds)
    pace = [{'year': year, **{breed: {'seconds': round(sum(v) / len(v), 2), 'races': len(v)}
                              for breed, v in sorted(paces[year].items())}} for year in sorted(paces)]
    result = {'days': dict(sorted(days.items())), 'pace': pace, 'totals': {}}
    if cache is not None:
        cache['insights'] = time.monotonic(), latest, result
    return result


def horse_totals(db, start, end):
    row = db.execute("""SELECT coalesce(sum(starts),0),count(DISTINCT id),coalesce(sum(money),0)
        FROM leaderboard_days WHERE role='horse' AND date BETWEEN ? AND ?""", (start, end)).fetchone()
    return dict(zip(('starts', 'horses', 'money'), row))


def years(cache):
    """Years with prepared facts."""
    return sorted({day[:4] for day in cache['insights'][2]['days']}) if 'insights' in cache else []


def period_totals(db, data, days, start, end):
    chosen = [races for day, races in days.items() if start <= day <= end]
    if (start, end) not in data['totals']:
        data['totals'][start, end] = horse_totals(db, start, end)
    return {'races': sum(map(len, chosen)), 'meetings': sum(len({r[0] for r in races}) for races in chosen),
            **data['totals'][start, end]}


def venues(db):
    return {row['hippos_code']: tracks.profile(row) for row in db.execute('SELECT * FROM tracks')}


def venue(profile, code):
    if profile is None:
        return {'code': code, 'id': tracks.identity(code), 'name': code, 'city': None, 'coordinates': None}
    return {key: profile[key] for key in ('code', 'id', 'name', 'city', 'coordinates')}


def overview(archive, params):
    today, year = api.iso_date(params['today']), params.get('year', 'all')
    data = facts(archive)
    days = {day: races for day, races in data['days'].items() if day <= today}
    known = sorted({day[:4] for day in days})
    if year != 'all' and not re.fullmatch(r'\d{4}', year):
        raise ValueError('Invalid year')
    if year != 'all' and year not in known:
        raise LookupError('No races for this year')
    start, end = ('0001-01-01', today) if year == 'all' else (f'{year}-01-01', min(today, f'{year}-12-31'))
    years = {y: Counter() for y in known}
    months, weekdays = [0] * 12, [0] * 7
    places, meetings = Counter(), Counter()
    groups = {name: Counter() for name in ('types', 'breeds', 'forms', 'distances', 'disciplines')}
    for day, races in days.items():
        years[day[:4]].update(race[1] for race in races)
        if not start <= day <= end:
            continue
        months[int(day[5:7]) - 1] += len(races)
        weekdays[date.fromisoformat(day).weekday()] += len(races)
        meetings.update({race[0] for race in races})
        for track, kind, breed, form, band, monte in races:
            places[track] += 1
            groups['types'][kind] += 1
            groups['breeds'][breed] += 1
            groups['forms'][form if form in ('RYHMALAHTO', 'TASOITUSAJO') else 'other'] += 1
            groups['disciplines']['monte' if monte else 'sulky'] += 1
            if band is not None:
                groups['distances'][str(band)] += 1
    previous = None
    if year != 'all' and str(int(year) - 1) in years:
        # A running year is compared with the same part of the previous one.
        before = str(int(year) - 1)
        until = f'{before}{today[4:]}' if year == today[:4] else f'{before}-12-31'
        previous = {'to': until, **period_totals(archive.db, data, days, f'{before}-01-01', until)}
    profiles = venues(archive.db)
    return {'year': year, 'first': min(d for d in days if d >= start) if days else None,
            'last': max(d for d in days if d <= end) if days else None,
            'complete_from': COMPLETE_FROM, 'running_year': today[:4],
            'years': [{'year': y, 'races': sum(c.values()), 'types': dict(c)} for y, c in years.items()],
            'totals': period_totals(archive.db, data, days, start, end), 'previous': previous,
            'months': months, 'weekdays': weekdays, 'pace': data['pace'],
            'tracks': [{**venue(profiles.get(code), code), 'races': n, 'meetings': meetings[code]}
                       for code, n in places.most_common()],
            **{name: dict(counter) for name, counter in groups.items()}}


def journey(archive, params):
    """Where one horse, driver or trainer has raced, and how that changed by year."""
    today, role, identity = api.iso_date(params['today']), params.get('role', ''), params.get('id', '')
    if role not in analytics.ROLES or not re.fullmatch(r'\d{1,30}', identity):
        raise ValueError('Invalid journey')
    db = archive.db
    if packing.enabled(db):
        source = f"""FROM actors a JOIN runners e ON e.{role}=a.id JOIN fields f ON f.id=e.field
            JOIN report_fields p ON (p.date,p.track,p.number)=(f.date,f.track,f.race_number) WHERE a.identity=?"""
        columns = 'f.date,f.track,f.race_number,e.placing,e.dq,e.prize'
    else:
        source = f"""FROM entries e JOIN report_fields p ON (p.date,p.track,p.number)=(e.date,e.track,e.race_number)
            WHERE {packing.identity(db, role, 'e.')}=?"""
        columns = 'e.date,e.track,e.race_number,e.placing,' + dq_column(db) + ',e.prize'
    rows = db.execute(f"""SELECT {columns},result_place(e.absent,e.placing,{dq_column(db)}) {source}
        AND p.competitive=1 AND NOT coalesce(e.absent,0) AND p.date<=?
        ORDER BY 1,CAST(p.number AS INTEGER)""", (identity, today)).fetchall()
    places, years, route = {}, {}, []
    for day, track, number, placing, code, prize, place in rows:
        for group, key in ((places, track), (years, day[:4])):
            total = group.setdefault(key, {'starts': 0, 'wins': 0, 'podiums': 0, 'money': 0})
            total['starts'] += 1
            total['wins'] += place == 1
            total['podiums'] += place in (1, 2, 3)
            total['money'] += numeric(prize) or 0
        if role == 'horse':
            route.append({'date': day, 'track': track, 'number': number, 'placing': placing, 'disqualifiedCode': code})
    profiles = venues(db)
    return {'tracks': [{**venue(profiles.get(code), code), **total} for code, total in
                       sorted(places.items(), key=lambda item: (-item[1]['starts'], item[0]))],
            'years': [{'year': year, **total} for year, total in years.items()], 'route': route}


RACE_KEYS = ('plannedTime', 'monte', 'startType')


def race_winners(archive, day, track, names):
    winners = []
    for data, in archive.db.execute(f"""SELECT e.data FROM entries e JOIN report_fields p
            ON (p.date,p.track,p.number)=(e.date,e.track,e.race_number)
            WHERE e.date=? AND e.track=? AND p.competitive=1 AND e.placing IN ('1','1=')
            AND result_win(e.absent,e.placing,{dq_column(archive.db)})
            ORDER BY CAST(e.race_number AS INTEGER)""", (day, track)):
        entry = names.entry(json.loads(data))
        winners.append({k: entry.get(k) for k in ('startNumber', 'programNumber', 'horseId', 'horseName', 'driverId',
            'driverName', 'placing', 'kilometerTime', 'shortKilometerTime', 'winOdds')})
    return winners


def front_page(archive, params):
    """Next meetings with their races, the latest winners and this year's leaders."""
    today = api.iso_date(params['today'])
    end = (date.fromisoformat(today) + timedelta(days=14)).isoformat()
    names = archive.person_names(scoped=True)
    upcoming = []
    for row in archive.meeting_rows(today, end)[:12]:
        # Full race facts are shown for the first racing day only.
        first = not upcoming or upcoming[0]['date'] == row['date']
        record = archive.meeting_record(row, compact=not first)
        won = {w['startNumber']: w for w in race_winners(archive, row['date'], row['track'], names)} if first else {}
        races = [{'winner': won.get(r['number']), **{k: r.get(k) for k in ('number', 'breed', 'start_form', 'distance', 'entry_count', 'has_results')},
                  'data': {k: r['data'].get(k) for k in RACE_KEYS}} for r in record['races']] if first else []
        upcoming.append({**{k: record[k] for k in ('date', 'track', 'track_id', 'name', 'city', 'start_time', 'canceled', 'race_count')},
                         'venue': record['data'].get('formattedTrackName'), 'races': races})
    results = []
    latest = archive.db.execute("""SELECT DISTINCT date,track FROM report_fields
        WHERE competitive=1 AND has_results=1 AND date<=? ORDER BY date DESC,track LIMIT 3""", (today,)).fetchall()
    for row in (row for day, track in latest for row in archive.meeting_rows(day, day, track)):
        winners = race_winners(archive, row['date'], row['track'], names)
        if winners:
            data = json.loads(row['data'])
            results.append({'date': row['date'], 'track': row['track'], 'name': row['name'],
                            'venue': data.get('formattedTrackName') or row['city'], 'winners': winners})
    leaders = {}
    for role in analytics.ROLES:
        board = analytics.leaderboard(archive, {'today': today, 'role': role, 'metric': 'wins', 'period': 'year'})
        leaders[role] = [{k: r[k] for k in ('id', 'name', 'rank', 'wins', 'starts')} for r in board['rows'][:5]]
    return {'meetings': upcoming, 'results': results, 'leaders': leaders}
