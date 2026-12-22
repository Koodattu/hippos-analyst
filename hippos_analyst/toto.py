"""Optional, read-only Veikkaus Toto enrichment; never wagering or login."""

import json
import re
import socket
import time
import unicodedata
from datetime import date, datetime, timedelta, timezone
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.request import HTTPCookieProcessor, Request, build_opener
from zoneinfo import ZoneInfo

from . import api

BASE_URL = 'https://www.veikkaus.fi/api/toto-info/v1'
PREFIX = 'toto:'
DAILY_BUDGET = 40
CHECKPOINT_BUDGET = 200
CHECKPOINTS = (60,30,15,5)
SETUP_LEAD = 120*60
MIN_DELAY = 60
_cookies = HTTPCookieProcessor()


def endpoint(key):
    """Queue suffixes identify scheduled observations, never query the provider."""
    if not isinstance(key, str) or not key.startswith(PREFIX):
        raise ValueError('Expected a Toto queue key')
    path = key[len(PREFIX):].split('@', 1)[0]
    if not re.fullmatch(r'/cards/date/\d{4}-\d{2}-\d{2}|/card/[0-9]+/races|'
                        r'/race/[0-9]+/(?:runners|pools)|/pool/[0-9]+/odds', path):
        raise ValueError('Unsupported read-only Toto endpoint')
    return path


def fetch(key):
    request = Request(BASE_URL + endpoint(key), headers={
        'Accept': 'application/json', 'X-ESA-API-Key': 'ROBOT',
        'User-Agent': 'hippos-analyst/0.1 (private educational research; single worker)',
    })
    try:
        with build_opener(api.NoRedirects(),_cookies).open(request, timeout=30) as response:
            body = response.read(api.MAX_RESPONSE_BYTES + 1)
            if len(body) > api.MAX_RESPONSE_BYTES:
                raise api.SchemaError('Toto response exceeds the 8 MiB limit')
            return api.Response(response.status, body, {k.lower(): v for k, v in response.headers.items()})
    except HTTPError as exc:
        with exc:
            return api.Response(exc.code, headers={k.lower(): v for k, v in exc.headers.items()})
    except (URLError, TimeoutError, socket.timeout, OSError, HTTPException):
        return api.Response(0)



def integer(value, label, maximum=10**16):
    if isinstance(value, bool) or not isinstance(value, (int, str)) or not re.fullmatch(r'[0-9]+', str(value)):
        raise api.SchemaError(f'Invalid Toto {label}')
    if not 1 <= int(value) <= maximum:
        raise api.SchemaError(f'Invalid Toto {label}')
    return str(int(value))


def text(value, label):
    if not isinstance(value, str) or not value.strip() or len(value) > 300:
        raise api.SchemaError(f'Invalid Toto {label}')
    return value.strip()


def boolean(value, label):
    if not isinstance(value, bool):
        raise api.SchemaError(f'Invalid Toto {label}')
    return value


def collection(payload):
    if not isinstance(payload, dict) or not isinstance(payload.get('collection'), list):
        raise api.SchemaError('Expected Toto collection')
    rows = payload['collection']
    if len(rows) > 500 or any(not isinstance(r, dict) for r in rows):
        raise api.SchemaError('Unexpected Toto collection size or item')
    return rows


def unique(records, key):
    if len({r[key] for r in records}) != len(records):
        raise api.SchemaError(f'Duplicate Toto {key}')
    return records


def normalize(kind, payload, context):
    if kind == 'toto_odds':
        return normalize_odds(payload, context)
    rows = collection(payload)
    if kind == 'toto_cards':
        result = []
        for r in rows:
            if r.get('country') != 'FI' or r.get('raceType') != 'TROT':
                continue
            if r.get('meetDate') != context['date']:
                raise api.SchemaError('Toto card date mismatch')
            result.append({'cardId': integer(r.get('cardId'), 'card ID'),
                           'trackAbbreviation': text(r.get('trackAbbreviation'), 'track'),
                           'trackName': text(r.get('trackName'), 'track name'),
                           'cancelled': boolean(r.get('cancelled'), 'cancellation')})
        return unique(result, 'cardId')
    if kind == 'toto_races':
        result = []
        for r in rows:
            if integer(r.get('cardId'), 'card ID') != context['card_id']:
                raise api.SchemaError('Toto race belongs to another card')
            stamp = int(integer(r.get('startTime'), 'start time')) / 1000
            midnight = datetime.fromisoformat(context['date']).replace(tzinfo=timezone.utc).timestamp()
            # The card's meetDate is authoritative. Check a plausible Finnish
            # day window without requiring an external IANA database on Windows.
            if not midnight - 3 * 3600 <= stamp < midnight + 86400:
                raise api.SchemaError('Toto race date mismatch')
            result.append({'raceId': integer(r.get('raceId'), 'race ID'),
                           'number': integer(r.get('number'), 'race number', 99),
                           'startTime': stamp, 'raceStatus': text(r.get('raceStatus'), 'race status'),
                           'distance': integer(r.get('distance'), 'distance', 100000)})
        unique(result, 'raceId')
        return unique(result, 'number')
    if kind == 'toto_runners':
        result = []
        for r in rows:
            if integer(r.get('raceId'), 'race ID') != context['race_id']:
                raise api.SchemaError('Toto runner belongs to another race')
            record = {'runnerId': integer(r.get('runnerId'), 'runner ID'),
                           'startNumber': integer(r.get('startNumber'), 'runner number', 99),
                           'horseName': text(r.get('horseName'), 'horse name'),
                           'distance': integer(r.get('distance'), 'runner distance', 100000),
                           'scratched': boolean(r.get('scratched'), 'scratch')}
            if not context.get('automatic'):
                for field in ('frontShoes', 'rearShoes', 'specialCart', 'driverStats'):
                    if r.get(field) is not None:
                        record[field] = text(r[field], field)
            result.append(record)
        unique(result, 'runnerId')
        return unique(result, 'startNumber')
    if kind == 'toto_pools':
        result = []
        for r in rows:
            if r.get('poolType') != 'VOI':
                continue
            races = r.get('races')
            if not isinstance(races, list) or len(races) != 1 or not isinstance(races[0], dict):
                raise api.SchemaError('Unexpected Toto win-pool races')
            if integer(races[0].get('raceId'), 'pool race ID') != context['race_id']:
                raise api.SchemaError('Toto pool belongs to another race')
            if integer(r.get('cardId'), 'card ID') != context['card_id']:
                raise api.SchemaError('Toto pool belongs to another card')
            result.append({'poolId': integer(r.get('poolId'), 'pool ID'),
                           'poolStatus': text(r.get('poolStatus'), 'pool status')})
        if len(result) > 1:
            raise api.SchemaError('Ambiguous Toto win pool')
        return result
    raise api.SchemaError('Unknown Toto job kind')


def normalized_name(value):
    # Preserve punctuation and country suffixes: uncertainty must remain unmatched.
    return ' '.join(unicodedata.normalize('NFC', value).casefold().split())


# UELN identifies the original issuing registry, which can differ from
# both country of birth and current registration. Unknown codes stay unmatched.
REGISTRIES = {'040':'at','056':'be','124':'ca','208':'dk','233':'ee','246':'fi',
              '250':'fr','276':'de','380':'it','528':'nl','578':'no','752':'se',
              '756':'ch','826':'gb','840':'us'}


def registry_name(db, horse_id, local, provider, *, allow_birth=False):
    if not provider.startswith(local+' ('):
        return False
    row = db.execute("SELECT data FROM horse_profiles WHERE horse_id=?", (horse_id,)).fetchone()
    profile = json.loads(row[0]) if row else {}
    ueln = profile.get('ueln')
    if not isinstance(ueln,str) or not re.fullmatch('[0-9]{6}[0-9A-Za-z]{9}',ueln):
        return False
    code = REGISTRIES.get(ueln[:3])
    if code and provider == f'{local} ({code})':
        return True
    # Toto can use country of birth even for a horse registered elsewhere.
    # Require the profile itself to corroborate both the name and Hippos ID.
    birth = str(profile.get('birthCountry')).lower()
    return bool(allow_birth and code and birth in REGISTRIES.values()
                and provider == f'{local} ({birth})' and str(profile.get('id')) == str(horse_id)
                and normalized_name(profile.get('name') or '') == local)


def matched_runners(db, context, records):
    local = {str(r['program_number']): (r['horse_id'],json.loads(r['data'])) for r in db.execute(
        'SELECT program_number,horse_id,data FROM entries WHERE date=? AND track=? AND race_number=?',
        (context['date'], context['track'], context['number']))}
    if not records or set(local) != {r['startNumber'] for r in records}:
        return None
    matched = []
    names = [normalized_name(data['horseName']) for _,data in local.values()]
    allow_birth = (context.get('checkpoints') and len(names)>1 and len(set(names))==len(names)
                   and len({key for key,_ in local.values()})==len(names))
    for r in records:
        horse_id,data = local[r['startNumber']]
        if context.get('automatic') and data.get('absent') != r['scratched']:
            return None
        if str(data.get('distance')) != r['distance']:
            return None
        name, provider = normalized_name(data['horseName']),normalized_name(r['horseName'])
        if name != provider and not (context.get('automatic') and registry_name(
                db,horse_id,name,provider,allow_birth=allow_birth)):
            return None
        matched.append({**r, 'horse_id': horse_id})
    return matched


def upcoming(db, first, last):
    """Only listed, fresh Finnish betting fields without results, in start order."""
    from .prediction_features import scheduled_at
    for day,track,number,data,fetched in db.execute("""
        SELECT r.date,r.track,r.number,r.data,f.fetched_at FROM report_fields f
        JOIN races r USING(date,track,number) JOIN meetings m USING(date,track)
        WHERE f.date BETWEEN ? AND ? AND f.has_results=0 AND m.canceled=0
        AND f.exclusion IS NOT 'canceled_meeting'
        ORDER BY r.date,json_extract(r.data,'$.plannedTime'),r.track,r.number""",(first,last)):
        race = json.loads(data)
        start = scheduled_at(race)
        if (start and race.get('status')=='0' and race.get('startType') in ('TOTO','LOUNAS')
                and race.get('finnishTrack') is not False and re.fullmatch('[1-9][0-9]?',number)):
            yield day,track,number,start,fetched


def plan(db, today, now, *, checkpoints=False):
    """Discover today's cards and prepare tomorrow's after the evening meetings."""
    from .store import enqueue as add
    tomorrow = (date.fromisoformat(today)+timedelta(days=1)).isoformat()
    end = tomorrow if datetime.fromtimestamp(now,ZoneInfo('Europe/Helsinki')).hour>=20 else today
    if checkpoints:
        # Adopt untouched pilot work, including meetings prepared the previous evening.
        # Never move a retry, reopen a finished job or relabel an earlier observation.
        db.execute("""UPDATE jobs SET context=json_set(context,'$.checkpoints',1),
                         next_attempt=CASE kind WHEN 'toto_runners' THEN json_extract(context,'$.start')-?
                                                ELSE next_attempt END
                      WHERE status='pending' AND attempts=0 AND path GLOB 'toto:*'
                      AND (kind IN ('toto_cards','toto_races') OR (kind='toto_runners' AND path GLOB '*@late'))
                      AND json_extract(context,'$.automatic')=1 AND json_extract(context,'$.checkpoints') IS NULL
                      AND json_extract(context,'$.date') BETWEEN ? AND ?""",(SETUP_LEAD,today,end))
    reconcile_fields(db,today,end,now)
    if checkpoints:
        check_withdrawals(db,today,end,now)
    meetings = {}
    for day,track,number,start,fetched in upcoming(db,today,end):
        if now+600 < start and now-86400 <= fetched <= now:
            meetings.setdefault((day,track),{})[number] = start
    count = 0
    for (day,track),starts in meetings.items():
        key = f'toto:/cards/date/{day}@{track}'
        existing = db.execute('SELECT context FROM jobs WHERE path=?',(key,)).fetchone()
        if existing:
            if checkpoints and json.loads(existing[0]).get('automatic'):
                add_late_fields(db,day,track,starts,now)
            continue
        numbers = list(starts)
        if not checkpoints:
            # Pilot reserves two discovery requests and three calls per selected race.
            share = DAILY_BUDGET//sum(d==day for d,t in meetings)
            numbers = numbers[:max(0,(share-2)//3)]
            if not numbers:
                continue
        for number in numbers:
            db.execute('INSERT OR IGNORE INTO toto_targets(date,track,number) VALUES(?,?,?)',(day,track,number))
        c = dict(date=day,track=track,numbers=numbers,automatic=True)
        if checkpoints:
            c['checkpoints'] = True
        else:
            c['early'] = 3*len(numbers)+5 <= share
        count += add(db,key,'toto_cards',c,80)
    return count


def add_late_fields(db, day, track, starts, now):
    """New Hippos fields can use the meeting's saved race list without a new GET."""
    from .report_index import head
    known = {n:note for n,note in db.execute(
        'SELECT number,note FROM toto_targets WHERE date=? AND track=?',(day,track))}
    missing = [n for n in starts if n not in known or known[n]=='distance']
    if not missing:
        return
    # Even a meeting with only rejected races has a completed discovery job.
    saved = db.execute("""SELECT json_extract(context,'$.card_id') FROM jobs
        WHERE path GLOB 'toto:/card/*/races' AND status='done' AND json_extract(context,'$.automatic')=1
        AND json_extract(context,'$.date')=? AND json_extract(context,'$.track')=?""",(day,track)).fetchone()
    card = saved[0] if saved else None
    if not card:
        return
    races,_ = head(db,f'toto:/card/{card}/races')
    if not races:
        return
    db.executemany('INSERT OR IGNORE INTO toto_targets(date,track,number) VALUES(?,?,?)',
                   ((day,track,n) for n in missing))
    link_races(db,dict(date=day,track=track,numbers=missing,automatic=True,checkpoints=True,card_id=card),
               races,now)


def check_withdrawals(db, first, last, now):
    """Reconfirm a changed scratch list once, leaving the original observations intact."""
    for raw,context in db.execute("""SELECT t.runners,j.context FROM toto_targets t
            JOIN jobs j ON j.path='toto:/race/'||t.race_id||'/runners@late'
            WHERE t.date BETWEEN ? AND ? AND t.match_status='matched'
            AND json_extract(j.context,'$.checkpoints')=1 AND j.status='done'
            AND json_extract(j.context,'$.start')>? AND t.pool_id IS NOT NULL
            AND NOT EXISTS (SELECT 1 FROM jobs q WHERE q.path='toto:/race/'||t.race_id||'/runners@scratch')""",
            (first,last,now+300+MIN_DELAY)).fetchall():
        c = json.loads(context)
        previous = json.loads(raw)
        scratches = {r['startNumber'] for r in previous if r['scratched']}
        absent = {n for n, in db.execute("""SELECT program_number FROM entries
            WHERE date=:date AND track=:track AND race_number=:number AND absent=1""",c)}
        if scratches < absent and len(absent)<len(previous):
            enqueue(db,f"/race/{c['race_id']}/runners@scratch",'toto_runners',dict(c,refresh_scratch=True))


def reconcile_fields(db, first, last, now):
    """A later Hippos profile may confirm an earlier field. Never repeat the provider lookup."""
    for row in db.execute("""SELECT j.context,t.runners,t.runners_at FROM toto_targets t
            JOIN jobs j ON j.path IN ('toto:/race/'||t.race_id||'/runners@early',
                                      'toto:/race/'||t.race_id||'/runners@late')
            WHERE t.date BETWEEN ? AND ? AND t.note='runners' AND t.match_status='unmatched'
            AND j.status='done' AND j.last_success=t.runners_at AND json_extract(j.context,'$.automatic')=1
            AND t.runners_at BETWEEN ? AND ?""",(first,last,now-3600,now)).fetchall():
        c = json.loads(row['context'])
        if in_window(db,c,now):
            records = json.loads(row['runners'])
            matched = matched_runners(db,c,records)
            if matched:
                save_runners(db,c,records,matched,row['runners_at'])


def current_starts(db, c, now):
    return {n:start for _,track,n,start,fetched in upcoming(db,c['date'],c['date'])
            if track==c['track'] and now-86400 <= fetched <= now}


def in_window(db, c, now):
    starts = current_starts(db,c,now)
    if 'number' not in c:
        return any(starts.get(n,0)>now+300 for n in c['numbers'])
    start = starts.get(c['number'])
    if not start or min(start,c['start']) <= now+60*c.get('minutes',5):
        return False
    if c['window']=='early' and min(start,c['start']) <= now+3600:
        return False
    if 'pool_id' in c:
        row = target(db,c)
        if row['match_status']!='matched' or row['pool_id']!=c['pool_id']:
            return False
        runners = json.loads(row['runners'])
        if matched_runners(db,c,runners) != runners:
            return False
    return True


def due(db, now, limit=DAILY_BUDGET):
    """Choose one private job without making the Hippos queue wait for Toto."""
    jobs = db.execute("""SELECT * FROM jobs WHERE status='pending' AND next_attempt<=?
        AND path GLOB 'toto:*' AND json_extract(context,'$.automatic')=1
        ORDER BY CASE kind WHEN 'toto_odds' THEN 0 WHEN 'toto_pools' THEN 1 ELSE 2 END,
                 next_attempt,path""",(now,)).fetchall()
    if not jobs:
        return None
    for job in jobs:
        if not in_window(db,json.loads(job['context']),now):
            expire(db,job)
            continue
        midnight = now - now%86400
        used,last = db.execute("""SELECT count(*) FILTER(WHERE started_at>=?),max(started_at)
            FROM requests WHERE started_at>=? AND path GLOB 'toto*'""",(midnight,min(midnight,now-MIN_DELAY))).fetchone()
        if used >= limit or (last is not None and now-last < MIN_DELAY):
            return None
        # Leave space for an imminent price check instead of starting discovery.
        if job['kind']!='toto_odds' and db.execute("""SELECT 1 FROM jobs WHERE status='pending'
                AND next_attempt BETWEEN ? AND ? AND kind='toto_odds'
                AND json_extract(context,'$.minutes') IS NOT NULL LIMIT 1""",(now,now+MIN_DELAY)).fetchone():
            return None
        return job
    return None


def expire(db, job):
    db.execute("""UPDATE jobs SET status='done',last_error='Missed or withdrawn pre-race window'
        WHERE path=? AND status='pending'""",(job['path'],))


def private_runners(db, c, race, now):
    start = min(race['startTime'],current_starts(db,c,now).get(c['number'],0))
    if start <= now+300 or race['raceStatus'] != 'OPEN':
        db.execute("UPDATE toto_targets SET note='not_open' WHERE race_id=?",(c['race_id'],))
        return
    path = f"/race/{c['race_id']}/runners"
    if c.get('early') and not c.get('checkpoints') and c['number']==c['numbers'][0] and start > now+3600:
        enqueue(db,path+'@early','toto_runners',dict(c,window='early',start=start),now)
    lead = SETUP_LEAD if c.get('checkpoints') else 1800
    enqueue(db,path+'@late','toto_runners',dict(c,window='late',start=start),start-lead)


def seed(db, day, track, numbers, samples=3, interval=1800):
    from . import store
    api.iso_date(day)
    track = api.identifier(track)
    numbers = list(dict.fromkeys(integer(n, 'race number', 99) for n in numbers))
    if not 1 <= len(numbers) <= 3 or not 1 <= samples <= 3 or not 900 <= interval <= 86400:
        raise ValueError('Select 1–3 known races, 1–3 samples and a 900–86400 second sample interval')
    state = db.execute('SELECT * FROM control').fetchone()
    if state['paused_reason'] or state['paused_until'] > time.time():
        raise ValueError('Collection is stopped or cooling down; no Toto seeds added')
    if store.has_blocking_failure(db):
        raise ValueError('Investigate failed collection jobs before adding Toto work')
    for number in numbers:
        if not db.execute('SELECT 1 FROM entries WHERE date=? AND track=? AND race_number=? LIMIT 1', (day,track,number)).fetchone():
            raise ValueError('Toto enrichment requires an already collected Hippos field')
    # One explicitly selected meeting per seed; repeated seeds never refresh done jobs.
    key = f'toto:/cards/date/{day}@{track}'
    if db.execute('SELECT 1 FROM jobs WHERE path=?', (key,)).fetchone():
        return 0
    for number in numbers:
        db.execute('INSERT OR IGNORE INTO toto_targets(date,track,number) VALUES(?,?,?)', (day,track,number))
    return store.enqueue(db, key, 'toto_cards', {'date':day,'track':track,'numbers':numbers,'samples':samples,'interval':interval}, 80)


def enqueue(db, path, kind, context, due=0):
    from . import store
    key = PREFIX + path
    store.enqueue(db, key, kind, context, 80)
    if due:
        db.execute("UPDATE jobs SET next_attempt=? WHERE path=? AND attempts=0", (due,key))


def target(db, c):
    return db.execute('SELECT * FROM toto_targets WHERE date=? AND track=? AND number=?',
                      (c['date'],c['track'],c['number'])).fetchone()


def save_runners(db, c, records, matched, now):
    from .store import encode
    if c.get('refresh_scratch'):
        previous = json.loads(target(db,c)['runners'])
        def identities(rows):
            return {(r['startNumber'],r['runnerId'],r['horse_id']) for r in rows}
        if matched and identities(previous)==identities(matched):
            db.execute("UPDATE toto_targets SET runners=?,runners_at=? WHERE race_id=?",
                       (encode(matched),now,c['race_id']))
        else:
            db.execute("UPDATE toto_targets SET match_status='unmatched',note='field_changed' WHERE race_id=?",
                       (c['race_id'],))
        return
    if c.get('automatic') and matched:
        previous = json.loads(target(db,c)['runners'] or '[]')
        known = {r['startNumber']:r['horse_id'] for r in previous if 'horse_id' in r}
        if known and known != {r['startNumber']:r['horse_id'] for r in matched}:
            db.execute("UPDATE toto_targets SET match_status='unmatched',note='field_changed' WHERE race_id=?",
                       (c['race_id'],))
            return
    db.execute('UPDATE toto_targets SET runners=?,runners_at=?,match_status=?,note=? WHERE race_id=?',
               (encode(matched or records),now,'matched' if matched else 'unmatched',None if matched else 'runners',c['race_id']))
    if matched:
        suffix = '@'+c['window'] if c.get('automatic') else ''
        due_at = c['start']-1200 if c.get('window')=='late' and not c.get('checkpoints') else 0
        enqueue(db, f"/race/{c['race_id']}/pools"+suffix, 'toto_pools', c, due_at)


def schedule_quotes(db, c, pool, now):
    """Work backwards across meetings so simultaneous cutoffs share one worker."""
    for minutes in CHECKPOINTS:
        cutoff = c['start']-60*minutes
        if cutoff > now:
            window = f'm{minutes}'
            enqueue(db,f"/pool/{pool['poolId']}/odds@{window}",'toto_odds',
                    dict(c,pool_id=pool['poolId'],pool_status=pool['poolStatus'],
                         window=window,minutes=minutes,cutoff=cutoff),cutoff-45)
    # Allow for the response and shared 8.64s slots. Move only unattempted
    # quotes, by at most four extra minutes. Receipt still has a hard cutoff.
    following = float('inf')
    for path,cutoff,due_at in db.execute("""SELECT path,json_extract(context,'$.cutoff') AS cutoff,next_attempt
            FROM jobs WHERE status='pending' AND kind='toto_odds' AND attempts=0
            AND json_extract(context,'$.cutoff')>? ORDER BY cutoff DESC,path DESC""",(now,)).fetchall():
        slot = max(cutoff-285,min(cutoff-45,following-75))
        if slot < due_at:
            db.execute("UPDATE jobs SET next_attempt=? WHERE path=?",(slot,path))
        following = min(slot,due_at)


def matching_distance(db, c, number, distance):
    key = (c['date'],c['track'],number)
    base,form = db.execute('SELECT distance,start_form FROM races WHERE date=? AND track=? AND number=?',key).fetchone()
    if str(base)==distance:
        return True
    if not c.get('checkpoints') or form!='TASOITUSAJO':
        return False
    # Hippos can name a different starting band as the base. Only discover
    # runners here. Every individual distance must still agree before linking.
    bands = {str(d) for d, in db.execute("""SELECT json_extract(data,'$.distance') FROM entries
        WHERE date=? AND track=? AND race_number=?""",key)}
    return (distance in bands and str(base) in bands and
            all(re.fullmatch('[0-9]{1,6}',d) and int(d)>=int(distance)
                and (int(d)-int(distance))%20==0 for d in bands))


def link_races(db, c, records, now):
    for number in c['numbers']:
        race = next((r for r in records if r['number'] == number), None)
        if race is None:
            db.execute("UPDATE toto_targets SET match_status='unmatched',note='race' WHERE date=? AND track=? AND number=?", (c['date'],c['track'],number))
            continue
        if not matching_distance(db,c,number,race['distance']):
            db.execute("UPDATE toto_targets SET match_status='unmatched',note='distance' WHERE date=? AND track=? AND number=?", (c['date'],c['track'],number))
            continue
        db.execute("""UPDATE toto_targets SET card_id=?,race_id=?,scheduled_start=?,race_status=?,
                   match_status='pending',note=NULL WHERE date=? AND track=? AND number=?""",
                   (c['card_id'],race['raceId'],race['startTime'],race['raceStatus'],c['date'],c['track'],number))
        rc = {**c,'number':number,'race_id':race['raceId']}
        if c.get('automatic'):
            private_runners(db,rc,race,now)
        else:
            enqueue(db, f"/race/{race['raceId']}/runners", 'toto_runners', rc)


def save_response(db, job, records, request_id, now):
    c = json.loads(job['context'])
    kind = job['kind']
    if kind == 'toto_cards':
        candidates = [r for r in records if r['trackAbbreviation'].upper() == c['track'].upper() and not r['cancelled']]
        if len(candidates) != 1:
            db.execute("UPDATE toto_targets SET match_status='unmatched',note='card' WHERE date=? AND track=?", (c['date'],c['track']))
            return
        c['card_id'] = candidates[0]['cardId']
        enqueue(db, f"/card/{c['card_id']}/races", 'toto_races', c)
    elif kind == 'toto_races':
        link_races(db,c,records,now)
    elif kind == 'toto_runners':
        save_runners(db,c,records,matched_runners(db,c,records),now)
    elif kind == 'toto_pools':
        if not records:
            db.execute("UPDATE toto_targets SET note='no_win_pool' WHERE race_id=?", (c['race_id'],))
            return
        pool = records[0]
        if c.get('automatic') and pool['poolStatus'] not in ('OPEN','CONNECTED'):
            db.execute("UPDATE toto_targets SET note='pool_not_open' WHERE race_id=?",(c['race_id'],))
            return
        db.execute('UPDATE toto_targets SET pool_id=? WHERE race_id=?', (pool['poolId'],c['race_id']))
        if c.get('checkpoints'):
            schedule_quotes(db,c,pool,now)
            return
        suffix = c.get('window','1')
        due_at = c['start']-900 if suffix=='late' else 0
        enqueue(db, f"/pool/{pool['poolId']}/odds@{suffix}", 'toto_odds',
                dict(c,pool_id=pool['poolId'],pool_status=pool['poolStatus'],sample=1),due_at)
    elif kind == 'toto_odds':
        save_odds(db, c, records, request_id, now)


def nonnegative(value, label):
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 10**15:
        raise api.SchemaError(f'Invalid Toto {label}')
    return value


def normalize_odds(payload, context):
    if not isinstance(payload, dict) or payload.get('poolType') != 'VOI':
        raise api.SchemaError('Expected a Toto win-odds response')
    if integer(payload.get('poolId'), 'pool ID') != context['pool_id']:
        raise api.SchemaError('Toto odds belong to another pool')
    updated = int(integer(payload.get('updated'), 'odds timestamp')) / 1000
    if not 946684800 <= updated <= 4102444800:
        raise api.SchemaError('Unexpected Toto timestamp unit')
    rows = payload.get('odds')
    if not isinstance(rows, list) or len(rows) > 99:
        raise api.SchemaError('Unexpected Toto odds list')
    result = []
    for row in rows:
        if not isinstance(row, dict):
            raise api.SchemaError('Invalid Toto odds item')
        # Observed probable=1009 represents 10.09: netPool=16146 / amount=1600.
        # Scratched runner 6 in the verified historical pool omitted probable.
        # Retain absence separately from zero; neither is a quoted return.
        result.append({'number':integer(row.get('runnerNumber'),'odds runner number',99),
                       'probable':nonnegative(row['probable'],'probable odds') if 'probable' in row else None})
    unique(result,'number')
    return [{'updated':updated,'odds':result}]


def save_odds(db, c, records, request_id, now):
    from .store import encode
    row = target(db,c)
    runners = json.loads(row['runners'] or '[]')
    matched = matched_runners(db,c,runners)
    if row['match_status'] != 'matched' or not matched or any(a['horse_id'] != b['horse_id'] for a,b in zip(runners,matched)):
        db.execute("UPDATE toto_targets SET match_status='unmatched',note='field_changed' WHERE race_id=?",(c['race_id'],))
        return
    by_number = {r['startNumber']:r for r in runners}
    observation = records[0]
    if observation['updated'] > now + 300:
        raise api.SchemaError('Toto odds timestamp is in the future')
    if any(r['number'] not in by_number for r in observation['odds']):
        raise api.SchemaError('Toto odds refer to an unverified participant')
    odds = [{**r,'horse_id':by_number[r['number']]['horse_id']} for r in observation['odds']]
    if c.get('automatic'):
        start = min(c['start'],current_starts(db,c,now).get(c['number'],0))
        if observation['updated']>now or not in_window(db,c,now):
            db.execute("UPDATE toto_targets SET note='missed_window' WHERE race_id=?",(c['race_id'],))
            return
        # Preserve the exact identity and scratch state used for this observation.
        body = encode(dict(updated=observation['updated'],odds=odds,window=c['window'],
                           field_at=row['runners_at'],scheduled_by_provider=row['scheduled_start'],
                           scratched=[r['startNumber'] for r in runners if r['scratched']],
                           pool_status=c['pool_status']))
        db.execute('INSERT INTO toto_observations VALUES(?,?,?,?,?,?,?)',
                   (request_id,c['race_id'],c['pool_id'],now,start,'before_scheduled_start',body))
        return
    phase = 'before_scheduled_start' if now < row['scheduled_start'] and observation['updated'] < row['scheduled_start'] else 'after_scheduled_start'
    db.execute('INSERT INTO toto_observations VALUES(?,?,?,?,?,?,?)',
               (request_id,c['race_id'],c['pool_id'],now,row['scheduled_start'],phase,encode({'updated':observation['updated'],'odds':odds})))
    sample = c['sample'] + 1
    due = now + c['interval']
    # CONNECTED is the status observed on both current Finnish win pools.
    if sample <= c['samples'] and due < row['scheduled_start'] and c['pool_status'] in ('OPEN', 'CONNECTED'):
        enqueue(db,f"/pool/{c['pool_id']}/odds@{sample}",'toto_odds',{**c,'sample':sample},due)


def read_race(db, day, track, number):
    row = db.execute('SELECT * FROM toto_targets WHERE date=? AND track=? AND number=?',(day,track,number)).fetchone()
    if row is None:
        return None
    # Private research permission does not include public republication.
    if db.execute("""SELECT 1 FROM jobs WHERE path=? AND json_extract(context,'$.automatic')=1""",
                  (f'toto:/cards/date/{day}@{track}',)).fetchone():
        return None
    result = dict(row)
    result['collection_failed'] = bool(db.execute(
        "SELECT 1 FROM jobs WHERE kind LIKE 'toto_%' AND status='failed' "
        "AND json_extract(context,'$.date')=? AND json_extract(context,'$.track')=? "
        "AND (json_extract(context,'$.number')=? OR json_extract(context,'$.number') IS NULL) LIMIT 1",
        (day,track,str(number))).fetchone())
    result['runners'] = json.loads(row['runners'] or '[]')
    c = {'date':day,'track':track,'number':number}
    matched = matched_runners(db,c,result['runners']) if row['match_status']=='matched' else None
    if row['match_status']=='matched' and (not matched or any(a.get('horse_id') != b['horse_id'] for a,b in zip(result['runners'],matched))):
        result['match_status'] = 'unmatched'
        result['note'] = 'field_changed'
    result['observations'] = []
    if result['match_status'] == 'matched':
        for observation in db.execute('SELECT * FROM toto_observations WHERE race_id=? ORDER BY observed_at DESC,request_id DESC LIMIT 3',(row['race_id'],)):
            item = dict(observation)
            item['data'] = json.loads(item.pop('body'))
            if 'window' in item['data']:
                continue
            result['observations'].append(item)
    return result


def coverage(db):
    return {'targets':db.execute('SELECT count(*) FROM toto_targets').fetchone()[0],
            'matched':db.execute("SELECT count(*) FROM toto_targets WHERE match_status='matched'").fetchone()[0],
            'unmatched':db.execute("SELECT count(*) FROM toto_targets WHERE match_status='unmatched'").fetchone()[0],
            'observations':db.execute('SELECT count(*) FROM toto_observations').fetchone()[0],
            'early_races':db.execute("""SELECT count(DISTINCT race_id) FROM toto_observations
                WHERE phase='before_scheduled_start' AND observed_at<scheduled_start-300
                AND json_extract(body,'$.updated')<scheduled_start-300
                AND EXISTS (SELECT 1 FROM json_each(body,'$.odds') WHERE json_extract(value,'$.probable')>0)
                """).fetchone()[0],
            'pending':db.execute("SELECT count(*) FROM jobs WHERE path GLOB 'toto:*' AND status='pending'").fetchone()[0],
            'failed':db.execute("SELECT count(*) FROM jobs WHERE path GLOB 'toto:*' AND status='failed'").fetchone()[0],
            'last_fetched_at':db.execute('SELECT max(observed_at) FROM toto_observations').fetchone()[0]}
