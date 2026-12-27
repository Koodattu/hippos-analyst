"""Read-only archive browser with an optional website statistics endpoint."""

import hashlib
import json
import logging
import os
import re
from contextlib import closing
from http import HTTPStatus
import sqlite3
from datetime import datetime, timezone
from socketserver import ThreadingMixIn
from wsgiref.simple_server import WSGIServer, make_server as make_wsgi_server
from pathlib import Path
from urllib.parse import parse_qs

from . import analytics, api, toto, browse, tracks, photos, prediction_store, prediction_results, race_results, visits
from .person_names import PersonNames, ScopedNames
from . import coverage, directory_index, insights, packing, warm

WEB = Path(__file__).with_name("web")
ASSETS = {"/": ("index.html", "text/html"), "/app.mjs": ("app.mjs", "text/javascript"),
          "/favicon.ico": ("favicon.ico", "image/x-icon"),
          "/icon.svg": ("icon.svg", "image/svg+xml"),
          "/apple-icon.png": ("apple-icon.png", "image/png"),
          "/model.mjs": ("model.mjs", "text/javascript"), "/styles.css": ("styles.css", "text/css"),
          "/reports.mjs": ("reports.mjs", "text/javascript"),
          "/visits.mjs": ("visits.mjs", "text/javascript"),
          "/saved.mjs": ("saved.mjs", "text/javascript"),
          "/photos.mjs": ("photos.mjs", "text/javascript"),
          "/ui.mjs": ("ui.mjs", "text/javascript"),
          "/theme.js": ("theme.js", "text/javascript"),
          "/home.mjs": ("home.mjs", "text/javascript"),
          "/insights.mjs": ("insights.mjs", "text/javascript"),
          "/search.mjs": ("search.mjs", "text/javascript"),
          "/track-map.mjs": ("track-map.mjs", "text/javascript"),
          "/locales/fi.mjs": ("locales/fi.mjs", "text/javascript")}
for _photo in ('vermo', 'teivo', 'track-f', 'track-j', 'track-jo', 'track-k', 'track-kt',
               'track-ku', 'track-l', 'track-la', 'track-m', 'track-o', 'track-p',
               'track-s', 'track-tk', 'track-to', 'track-y'):
    ASSETS[f'/images/{_photo}.jpg'] = (f'images/{_photo}.jpg', 'image/jpeg')
for _photo in tracks.THUMBS.values():
    ASSETS[_photo] = (_photo.lstrip('/'), 'image/jpeg')

# Read from the shared values, which are minutes old anyway. Everything else is live.
SHARED = {'/api/analytics', '/api/coverage', '/api/directory/horses', '/api/directory/people',
          '/api/insights', '/api/predictions/results'}


class Archive:
    def __init__(self, db, browse_cache=None, pinned=None):
        self.db = db
        self.pinned = pinned
        race_results.register_sql(db)
        self.browse_cache = browse_cache
        self.heads = {}
        self._person_names = None
        self._scoped_names = None
        self._entry_filter = None

    def version(self):
        """Identifies the archive state behind shared values. A pinned version keeps them in use."""
        return packing.version(self.db) if self.pinned is None else self.pinned

    def entry_filter(self):
        """Exclude retained races removed from the latest source lists during index scans."""
        if self._entry_filter is None:
            self._entry_filter = directory_index.entry_filter(self.db)
        return self._entry_filter

    def photo(self, kind, entity_id):
        return photos.get(self.db, kind, entity_id)

    def person_names(self, *, scoped=False, identities=()):
        if scoped and self._person_names is None:
            if self._scoped_names is None:
                self._scoped_names = ScopedNames(self.db, self.entry_filter())
            if identities:
                self._scoped_names.preload(identities)
            return self._scoped_names
        if self._person_names is None:
            token = self.version(), self.db.total_changes
            cached = self.browse_cache.get('person_names') if self.browse_cache is not None else None
            if cached and cached[0] == token:
                self._person_names = cached[1]
            else:
                self._person_names = PersonNames.from_archive(self.db, self.entry_filter())
                if self.browse_cache is not None:
                    self.browse_cache['person_names'] = (token, self._person_names)
        return self._person_names

    def head(self, path):
        if path not in self.heads:
            row = self.db.execute("""SELECT s.body, r.finished_at FROM requests r
                JOIN snapshots s ON s.id=r.snapshot_id WHERE r.path=? AND r.outcome='ok'
                ORDER BY r.id DESC LIMIT 1""", (path,)).fetchone()
            self.heads[path] = None if row is None else (json.loads(row[0]), row[1])
        return self.heads[path]

    def visible_meeting(self, day, track):
        head = self.head(api.calendar_path(day))
        return head is not None and any(str(r["trackCode"]) == track for r in head[0])

    def visible_race(self, day, track, number):
        head = self.head(api.races_path(day, track))
        return self.visible_meeting(day, track) and head is not None and any(
            str(r["startNumber"]) == number for r in head[0])

    def meeting_record(self, row, compact=False):
        result = dict(row)
        result['track_id'] = tracks.identity(row['track'])
        result["data"] = json.loads(result["data"])
        races = self.race_list(row["date"], row["track"], compact)
        result["races"] = races
        result["race_count"] = len(races)
        result["collected_races"] = sum(r["field_fetched_at"] is not None for r in races)
        observed = self.db.execute("""SELECT finished_at FROM requests WHERE path=? AND outcome='ok'
            ORDER BY id DESC LIMIT 1""", (api.races_path(row["date"], row["track"]),)).fetchone()
        result["races_fetched_at"] = observed[0] if observed else None
        return result

    def race_list(self, day, track, compact=False):
        columns = 'r.number' if compact else 'r.*'
        result = []
        for row in self.db.execute(f"""SELECT {columns},f.fetched_at AS field_fetched_at,f.entry_count,f.has_results
                FROM races r LEFT JOIN report_fields f USING(date,track,number)
                WHERE r.date=? AND r.track=? AND NOT EXISTS (SELECT 1 FROM directory_hidden_races h
                    WHERE (h.date,h.track,h.number)=(r.date,r.track,r.number))
                ORDER BY CAST(r.number AS INTEGER),r.number""", (day,track)):
            race = dict(row)
            if not compact:
                race["data"] = json.loads(race["data"])
            race["has_results"] = bool(race["has_results"])
            result.append(race)
        return result

    def meeting_rows(self, start='0001-01-01', end='9999-12-31', track=''):
        query = 'SELECT m.* FROM calendar_tracks c JOIN meetings m USING(date,track) WHERE c.date BETWEEN ? AND ?'
        params = [start, end]
        if track:
            query += ' AND track=?'
            params.append(track)
        query += ' ORDER BY c.date,c.start_time,c.track'
        return list(self.db.execute(query, params))

    def overview(self):
        span = self.db.execute("""SELECT
            (SELECT min(json_extract(context,'$.date')) FROM jobs WHERE kind='calendar' AND last_success IS NOT NULL),
            (SELECT max(json_extract(context,'$.date')) FROM jobs WHERE kind='calendar' AND last_success IS NOT NULL)
            """).fetchone()
        meetings = self.db.execute('SELECT track,label FROM calendar_tracks ORDER BY date,start_time,track')
        track_names = {}
        meeting_count = 0
        for track, name in meetings:
            track_names[track] = name
            meeting_count += 1
        race_count = self.db.execute("SELECT (SELECT count(*) FROM races)-(SELECT count(*) FROM directory_hidden_races)").fetchone()[0]
        return {"meeting_count": meeting_count, "race_count": race_count,
                "horse_count": self.db.execute("SELECT count(*) FROM horses").fetchone()[0],
                "first_date": span[0], "last_date": span[1], "tracks": track_names,
                "track_photos": tracks.THUMBS,
                "last_fetched_at": self.db.execute("SELECT max(finished_at) FROM requests WHERE outcome='ok'").fetchone()[0],
                "pending": self.db.execute("SELECT count(*) FROM jobs WHERE status='pending'").fetchone()[0],
                "failed": self.db.execute("SELECT count(*) FROM jobs WHERE status='failed'").fetchone()[0],
                "paused": bool(self.db.execute("SELECT paused_reason FROM control WHERE id=1").fetchone()[0]),
                "toto": toto.coverage(self.db),
                "now": datetime.now(timezone.utc).isoformat()}

    def calendar(self, start, end, track="", offset=0, compact=False):
        if start > end or not 0 <= offset <= 10_000_000:
            raise ValueError("Invalid date range")
        days = [dict(row) for row in self.db.execute("""SELECT json_extract(context,'$.date') AS date,
            last_success AS fetched_at,status FROM jobs WHERE kind='calendar'
            AND json_extract(context,'$.date') BETWEEN ? AND ? ORDER BY date""", (start, end))]
        rows = self.meeting_rows(start, end, track)
        limit = 30
        # Reconcile removed meetings before paging; expand fields only for this page.
        offset = min(offset, max(0, (len(rows) - 1) // limit * limit))
        return {"meetings": [self.meeting_record(row,compact) for row in rows[offset:offset + limit]],
                "days": days, "total": len(rows), "offset": offset, "limit": limit}

    def coverage(self, offset=0):
        if not 0 <= offset <= 10_000_000:
            raise ValueError("Invalid page")
        total = self.db.execute("SELECT count(*) FROM jobs WHERE kind='calendar'").fetchone()[0]
        limit = 30
        offset = min(offset, max(0, (total - 1) // limit * limit))
        rows = self.db.execute("""SELECT json_extract(context,'$.date') AS date,
            last_success AS fetched_at,status FROM jobs WHERE kind='calendar'
            ORDER BY date DESC LIMIT ? OFFSET ?""", (limit, offset)).fetchall()
        days = []
        for row in rows:
            day = dict(row)
            date = day['date']
            tracks_today = self.db.execute("SELECT track FROM calendar_tracks WHERE date=?", (date,))
            paths = [api.races_path(date, track) for track, in tracks_today]
            day['meetings'] = len(paths)
            day['missing_lists'] = sum(self.db.execute(
                "SELECT 1 FROM requests WHERE path=? AND outcome='ok' LIMIT 1", (path,)).fetchone() is None
                for path in paths)
            day['races'] = self.db.execute("""SELECT count(*) FROM races r WHERE date=?
                AND NOT EXISTS (SELECT 1 FROM directory_hidden_races h
                WHERE (h.date,h.track,h.number)=(r.date,r.track,r.number))""", (date,)).fetchone()[0]
            day['fields'] = self.db.execute('SELECT count(*) FROM report_fields WHERE date=?', (date,)).fetchone()[0]
            days.append(day)
        return {'days': days, 'total': total, 'offset': offset, 'limit': limit}

    def meeting(self, day, track):
        rows = self.meeting_rows(day, day, track)
        if not rows:
            raise LookupError("Meeting not found")
        meeting = self.meeting_record(rows[0])
        return {"meeting": meeting, "races": meeting["races"]}

    def race(self, day, track, number):
        meeting = self.meeting(day, track)
        race = next((r for r in meeting["races"] if r["number"] == number), None)
        if race is None:
            raise LookupError("Race not found")
        entries = [json.loads(row[0]) for row in self.db.execute("""SELECT data FROM entries
            WHERE date=? AND track=? AND race_number=?
            ORDER BY CAST(program_number AS INTEGER),program_number""", (day, track, number))]
        entries = self.person_names(scoped=True).entries(entries)
        form = {entry['horseId']: self.horse_starts(entry['horseId'], before=day, limit=5)
                for entry in entries}
        return {**meeting, "race": race, "entries": entries, "form": form,
                "toto": toto.read_race(self.db, day, track, number),
                "prediction": prediction_store.read_race(self.db, race['data'], entries)}

    def horses(self, query, offset):
        # Python casefold handles Finnish letters; SQLite's built-in LIKE does not.
        self.db.create_function("casefold", 1, lambda s: s.casefold() if s else "", deterministic=True)
        where = "WHERE instr(casefold(name),?) > 0"
        term = query.strip().casefold()
        count = self.db.execute(f"SELECT count(*) FROM horses {where}", (term,)).fetchone()[0]
        rows = self.db.execute(f"SELECT * FROM horses {where} ORDER BY casefold(name),id LIMIT 30 OFFSET ?", (term, offset))
        return {"horses": [dict(row) for row in rows], "total": count, "offset": offset, "limit": 30}

    def horse(self, horse_id, offspring_offset=0, include_starts=True, include_family=True, family_order='h.name,h.id'):
        row = self.db.execute("SELECT * FROM horses WHERE id=?", (horse_id,)).fetchone()
        if row is None:
            raise LookupError("Horse not found")
        if not 0 <= offspring_offset <= 10_000_000:
            raise ValueError('Invalid page')
        profile = self.db.execute('SELECT data,fetched_at FROM horse_profiles WHERE horse_id=?', (horse_id,)).fetchone()
        job = self.db.execute('SELECT status FROM jobs WHERE path=?', (api.profile_path(horse_id),)).fetchone()
        parties = [dict(p) for p in self.db.execute('SELECT role,label,party_key AS id FROM horse_parties WHERE horse_id=? ORDER BY role', (horse_id,))]
        result = {"horse": dict(row), "starts": self.horse_starts(horse_id) if include_starts else [],
                  'photo': self.photo('horse', horse_id),
                  'profile': {'data': self.person_names().entry(json.loads(profile['data'])), 'fetched_at': profile['fetched_at']} if profile else None,
                  'profile_status': job['status'] if job else 'not_queued', 'parties': parties,
                  'pedigree': {}, 'offspring': {'horses': [], 'total': 0, 'offset': 0, 'limit': 30}}
        if not include_family:
            return result
        children = ' FROM horses h JOIN horse_profiles p ON p.horse_id=h.id WHERE EXISTS (SELECT 1 FROM horse_parents r WHERE r.horse_id=h.id AND r.parent_id=?)'
        total = self.db.execute('SELECT count(*)' + children, (horse_id,)).fetchone()[0]
        offspring_offset = min(offspring_offset, max(0, (total-1)//30*30))
        offspring = [dict(h) for h in self.db.execute('SELECT h.*,p.fetched_at AS relationship_fetched_at' + children + f' ORDER BY {family_order} LIMIT 30 OFFSET ?', (horse_id, offspring_offset))]
        return {**result,
                'pedigree': self.pedigree(horse_id),
                'offspring': {'horses':offspring,'total':total,'offset':offspring_offset,'limit':30}}

    def pedigree(self, value, depth=3, seen=None):
        if depth <= 0:
            return {}
        seen = (seen or set()) | {value}
        result = {}
        for r in self.db.execute('SELECT r.*,p.fetched_at FROM horse_parents r LEFT JOIN horse_profiles p ON p.horse_id=r.parent_id WHERE r.horse_id=?', (value,)).fetchall():
            cycle = r['parent_id'] in seen
            result[r['role']] = {'id':r['parent_id'], 'name':r['name'], 'fetched_at':r['fetched_at'],
                'cycle':cycle, 'parents':self.pedigree(r['parent_id'], depth-1, seen) if r['parent_id'] and not cycle else {}}
        return result

    def parties(self, role, query='', offset=0):
        if role not in ('owner','breeder') or len(query)>200 or not 0 <= offset <= 10_000_000:
            raise ValueError('Invalid relationship search')
        self.db.create_function('casefold', 1, lambda s:s.casefold() if s else '', deterministic=True)
        source = """ FROM horse_parties r JOIN horse_profiles p ON p.horse_id=r.horse_id
            WHERE r.role=? AND instr(casefold(r.label),?)>0"""
        args = (role, query.strip().casefold())
        total = self.db.execute('SELECT count(DISTINCT party_key)' + source, args).fetchone()[0]
        offset = min(offset, max(0,(total-1)//30*30))
        rows = self.db.execute('SELECT r.party_key AS id,r.label AS name,count(*) AS horses,max(p.fetched_at) AS fetched_at' + source + ' GROUP BY r.party_key,r.label ORDER BY casefold(r.label),r.party_key LIMIT 30 OFFSET ?', (*args,offset))
        return {'parties':[dict(r) for r in rows], 'role':role,'total':total,'offset':offset,'limit':30}

    def party(self, role, key, offset=0, ordering='h.name,h.id'):
        if role not in ('owner','breeder') or len(key)!=64 or any(c not in '0123456789abcdef' for c in key) or not 0 <= offset <= 10_000_000:
            raise ValueError('Invalid relationship')
        source = ' FROM horse_parties r JOIN horse_profiles p ON p.horse_id=r.horse_id JOIN horses h ON h.id=r.horse_id WHERE r.role=? AND r.party_key=?'
        args = (role,key)
        row = self.db.execute('SELECT r.label AS name,count(*) AS horses,max(p.fetched_at) AS fetched_at' + source, args).fetchone()
        if not row['horses']:
            raise LookupError('Relationship not found')
        total = row['horses']
        offset = min(offset,max(0,(total-1)//30*30))
        horses = [dict(h) for h in self.db.execute('SELECT h.*,p.fetched_at AS relationship_fetched_at' + source + f' ORDER BY {ordering} LIMIT 30 OFFSET ?', (*args,offset))]
        return {'party':{**dict(row),'id':key,'role':role},'horses':horses,'total':total,'offset':offset,'limit':30}

    def prepare_people(self, role):
        if role not in ('driver', 'trainer'):
            raise ValueError('Invalid role')
        self.db.create_function('person_name', 2, self.person_names().resolve, deterministic=True)

    def people(self, role, query='', offset=0):
        if not 0 <= offset <= 10_000_000 or len(query) > 200:
            raise ValueError('Invalid search')
        self.prepare_people(role)
        self.db.create_function('casefold', 1, lambda s: s.casefold() if s else '', deterministic=True)
        grouped = """WITH people AS (SELECT id,person_name(id,name) AS name,name AS source_name,
            entries,horses,last_entry AS last_date,fetched_at FROM directory_activity WHERE role=?) """
        where = ' FROM people WHERE (instr(casefold(name),?)>0 OR instr(casefold(source_name),?)>0)'
        args = (role, query.strip().casefold(), query.strip().casefold())
        total = self.db.execute(grouped + 'SELECT count(*)' + where, args).fetchone()[0]
        offset = min(offset, max(0, (total - 1) // 30 * 30))
        rows = self.db.execute(grouped + 'SELECT *' + where + ' ORDER BY casefold(name),id LIMIT 30 OFFSET ?', (*args, offset))
        return {'people': [dict(r) for r in rows], 'total': total, 'offset': offset, 'limit': 30, 'role': role}

    def person(self, role, person_id, today, period='', offset=0):
        if period not in ('', 'upcoming', 'history') or not 0 <= offset <= 10_000_000:
            raise ValueError('Invalid page')
        if role not in ('driver','trainer'):
            raise ValueError('Invalid role')
        if person_id in ('','0'):
            raise LookupError('Person not found')
        names = self.person_names(scoped=True)
        self.db.create_function('person_name', 2, names.resolve, deterministic=True)
        summary, person = browse.activity_summary(self, role, person_id, today, names)
        # The legacy route trims the source label before resolving the display name.
        person['source_name'] = (person['source_name'] or '').strip(' ')
        person['name'] = names.resolve(person_id,person['source_name'])
        identity = packing.identity(self.db, role, 'e.')
        source = f"""WITH source AS (
            SELECT e.*, result_known(e.absent,e.placing,json_extract(e.data,'$.disqualifiedCode')) AS result_known,
                result_win(e.absent,e.placing,json_extract(e.data,'$.disqualifiedCode')) AS result_win,
                {identity} AS person_id,
                trim(coalesce(json_extract(e.data,'$.{role}Name'),'')) AS source_name,
                person_name({identity},
                    trim(coalesce(json_extract(e.data,'$.{role}Name'),''))) AS person_name
            FROM entries e WHERE {self.entry_filter()} AND person_id NOT IN ('','0')),
            person_entries AS (SELECT *,
            result_known AS has_result,
            (date>=? AND NOT result_known) AS upcoming
            FROM source WHERE person_id=?) """
        args = (today, person_id)
        period = period or ('upcoming' if summary['upcoming'] else 'history')
        total = summary['upcoming'] if period == 'upcoming' else summary['entries'] - summary['upcoming']
        offset = min(offset, max(0, (total - 1) // 30 * 30))
        order = 'ASC' if period == 'upcoming' else 'DESC'
        rows = self.db.execute(source + f"""SELECT p.*,m.city,m.data AS meeting_data FROM person_entries p
            JOIN meetings m ON m.date=p.date AND m.track=p.track WHERE upcoming=? AND p.date>=?
            ORDER BY p.date {order},p.track,CAST(p.race_number AS INTEGER),p.race_number,
                CAST(p.program_number AS INTEGER),p.program_number LIMIT 30 OFFSET ?""",
            (*args, int(period == 'upcoming'), today if period == 'upcoming' else '', offset))
        starts = []
        for row in rows:
            item = packing.public_entry(dict(row))
            item['data'] = names.entry(json.loads(item['data']))
            item['meeting_data'] = json.loads(item['meeting_data'])
            starts.append(item)
        return {'person': person, 'summary': summary, 'starts': starts,
                'photo': self.photo(role, person_id),
                'period': period, 'total': total, 'offset': offset, 'limit': 30}

    def saved(self, ids, start):
        if len(ids) > 100 or any(not value.isascii() or not value.isdigit() or len(value) > 30 for value in ids):
            raise ValueError("Invalid saved horses")
        horses, missing = [], []
        for horse_id in dict.fromkeys(ids):
            row = self.db.execute("SELECT * FROM horses WHERE id=?", (horse_id,)).fetchone()
            if row is None:
                missing.append(horse_id)
            else:
                horses.append({"horse": dict(row), "starts": self.horse_starts(horse_id, after=start)})
        return {"horses": horses, "missing": missing}

    def horse_starts(self, horse_id, before=None, limit=None, after=None):
        starts = []
        query = "SELECT e.*,m.city,m.data AS meeting_data FROM entries e JOIN meetings m ON m.date=e.date AND m.track=e.track WHERE horse_id=?"
        params = [horse_id]
        if before:
            query += ' AND e.date<?'
            params.append(before)
        if after:
            query += ' AND e.date>=?'
            params.append(after)
        indexed = packing.enabled(self.db)
        if indexed:
            # The hidden-race index is refreshed in the observation transaction.
            query += ' AND ' + self.entry_filter()
        query += ' ORDER BY e.date DESC,CAST(e.race_number AS INTEGER) DESC,e.track'
        if indexed and limit:
            query += ' LIMIT ?'
            params.append(limit)
        for entry in self.db.execute(query, params):
            if not indexed and not self.visible_race(entry["date"], entry["track"], entry["race_number"]):
                continue
            item = packing.public_entry(dict(entry))
            item["data"] = self.person_names(scoped=True).entry(json.loads(item["data"]))
            item["meeting_data"] = json.loads(item["meeting_data"])
            starts.append(item)
            if limit is not None and len(starts) >= limit:
                break
        return starts


def required(params, key):
    value = params.get(key, [""])[0]
    if not value or len(value) > 200:
        raise ValueError(f"Missing or invalid {key}")
    return value


def picture_role(profile):
    # Either role finds the same portrait.
    return 'driver' if profile['role'] == 'person' else profile['role']


def ancestors(parents):
    for parent in (parents or {}).values():
        if parent and parent.get('id'):
            yield parent['id']
            yield from ancestors(parent.get('parents'))


def pictured(path, result):
    """Horses and people a list names, by role, so their portraits can travel with it."""
    if path == '/api/race':
        entries = result['entries']
        return {role: [e.get(role + 'Id') for e in entries] for role in photos.KINDS}
    if path == '/api/activity' or path == '/api/preview' and 'period' in result:
        rows = result['rows']
        if result['period'] == 'horses':
            return {'horse': [r['id'] for r in rows]}
        return {'horse': [r['horse_id'] for r in rows],
                **{role: [r['data'].get(role + 'Id') for r in rows] for role in ('driver', 'trainer')}}
    if path == '/api/preview':
        if 'activity' not in result:
            return {'horse': [h['id'] for h in result['horses']]}
        rows = result['activity']['rows']
        return {'horse': [result['horse']['id']],
                **{role: [r['data'].get(role + 'Id') for r in rows] for role in ('driver', 'trainer')}}
    if path == '/api/predictions/results' and result['rows']:
        return {'horse': [h['id'] for r in result['rows'] for h in (*r['picks'], r['winner'], *r['favorites'])]}
    if path == '/api/analytics':
        return {result['role']: [r['id'] for r in result['rows']]}
    if path == '/api/directory/horses':
        return {'horse': [r['id'] for r in result['rows']]}
    if path == '/api/directory/people':
        return {role: [r['id'] for r in result['rows'] if r['role'] == role] for role in ('driver', 'trainer')}
    if path == '/api/party':
        return {'horse': [h['id'] for h in result['horses']]}
    if path == '/api/horse':
        return {'horse': [result['horse']['id'], *(h['id'] for h in result['offspring']['horses']),
                          *ancestors(result.get('pedigree'))]}
    if path == '/api/home':
        winners = [w for meeting in result['results'] for w in meeting['winners']]
        winners += [r['winner'] for meeting in result['meetings'] for r in meeting['races'] if r['winner']]
        subjects = {role: [r['id'] for r in rows] for role, rows in result['leaders'].items()}
        for role in ('horse', 'driver'):
            subjects[role] += [w[role + 'Id'] for w in winners]
        return subjects
    if path == '/api/followed' and result:
        subjects = {role: [] for role in photos.KINDS}
        for profile in result:
            starts = (*profile['upcoming'], *profile['recent'])
            # Owners and breeders have no pictures.
            subjects.get(picture_role(profile), []).append(profile['id'])
            subjects['horse'] += [s['horse_id'] for s in starts]
            subjects['driver'] += [s['data'].get('driverId') for s in starts]
        return subjects
    return None


def endpoint(archive, path, params):
    result = read(archive, path, params)
    subjects = pictured(path, result)
    if not subjects:
        return result
    faces = photos.avatars(archive.db, subjects)
    if path == '/api/followed':
        # A list has no place for shared pictures, so the first profile carries them.
        result[0]['avatars'] = faces
    else:
        result['avatars'] = faces
    return result


def read(archive, path, params):
    flat = {key: value[0] for key, value in params.items()}
    if path in ('/api/home', '/api/insights', '/api/journey'):
        required(params, 'today')
        view = {'/api/home': insights.front_page, '/api/insights': insights.overview, '/api/journey': insights.journey}
        return view[path](archive, flat)
    if path == '/api/analytics':
        required(params, 'today')
        return analytics.leaderboard(archive, flat)
    if path == '/api/predictions/results':
        return prediction_results.evaluate(archive.db, api.iso_date(required(params,'from')),
            api.iso_date(required(params,'to')), flat.get('mode','backtest'),int(flat.get('offset','0')),
            cache=getattr(archive, 'browse_cache', None), recorded=flat.get('scope')=='recorded',
            version=flat.get('version'), pinned=getattr(archive, 'pinned', None))
    if path in ('/api/tracks', '/api/track'):
        required(params, 'today')
        if path == '/api/track':
            required(params, 'id')
            return tracks.detail(archive, flat)
        return tracks.directory(archive, flat)
    if path in ('/api/directory/horses', '/api/directory/people', '/api/activity', '/api/preview'):
        required(params, 'today')
        if path == '/api/activity':
            result = browse.activity(archive, flat)
            return result | browse.person_roles(archive, flat['id']) if result['person'] else result
        if path == '/api/preview':
            return browse.preview(archive, flat)
        return browse.directory(archive, path.rsplit('/', 1)[-1], flat)
    if path == "/api/overview":
        return archive.overview()
    if path == "/api/coverage":
        if flat.get('view') == 'summary':
            return coverage.summary(archive.db, archive.browse_cache, version=archive.version())
        return archive.coverage(int(params.get('offset', ['0'])[0]))
    if path == "/api/calendar":
        return archive.calendar(api.iso_date(required(params, "from")), api.iso_date(required(params, "to")),
                                params.get("track", [""])[0], int(params.get("offset", ["0"])[0]), flat.get('view')=='compact')
    if path in ("/api/meeting", "/api/race"):
        day, track = api.iso_date(required(params, "date")), required(params, "track")
        if path == "/api/meeting":
            return archive.meeting(day, track)
        return archive.race(day, track, required(params, "number"))
    if path == "/api/horses":
        offset = int(params.get("offset", ["0"])[0])
        query = params.get("q", [""])[0]
        if not 0 <= offset <= 10_000_000 or len(query) > 200:
            raise ValueError("Invalid search")
        return archive.horses(query, offset)
    if path == "/api/horse":
        section = params.get('section', ['full'])[0]
        if section not in ('full', 'activity', 'family'):
            raise ValueError('Invalid horse section')
        browse.prepare(archive)
        ordering = browse.order_by(flat if section == 'family' else {},
                                   {'name':'fold(h.name) COLLATE FINNISH','observed':'p.fetched_at'},'h.name,h.id')
        result = archive.horse(required(params, "id"), int(params.get('offspring_offset',['0'])[0]),
                               include_starts=section == 'full', include_family=section != 'activity', family_order=ordering)
        if section == 'family' and 'today' in flat:
            result['offspring']['horses'] = browse.described(archive, result['offspring']['horses'], api.iso_date(flat['today']))
        return result
    if path == '/api/parties':
        return archive.parties(required(params,'role'),params.get('q',[''])[0],int(params.get('offset',['0'])[0]))
    if path == '/api/party':
        browse.prepare(archive)
        ordering = browse.order_by(flat,{'name':'fold(h.name) COLLATE FINNISH','observed':'p.fetched_at'},'h.name,h.id')
        result = archive.party(required(params,'role'),required(params,'id'),int(params.get('offset',['0'])[0]),ordering)
        if 'today' in flat:
            result['horses'] = browse.described(archive, result['horses'], api.iso_date(flat['today']))
        return result
    if path == '/api/people':
        return archive.people(required(params, 'role'), params.get('q', [''])[0], int(params.get('offset', ['0'])[0]))
    if path == '/api/person':
        return archive.person(required(params, 'role'), required(params, 'id'), api.iso_date(required(params, 'from')),
                              params.get('period', [''])[0], int(params.get('offset', ['0'])[0]))
    if path == "/api/saved":
        ids = params.get("ids", [""])[0]
        return archive.saved(ids.split(',') if ids else [], api.iso_date(required(params, "from")))
    if path == '/api/followed':
        return browse.followed_activity(archive, params, api.iso_date(required(params, 'today')))
    raise LookupError("Not found")


def asset(filename):
    """An asset's bytes. The page names its scripts and styles by content, so browsers keep them."""
    body = (WEB / filename).read_bytes()
    if filename != 'index.html':
        return body
    return re.sub(rb'(href|src)="/([\w./-]+\.(?:m?js|css))"', rb'\1="/assets/' + bundle().encode() + rb'/\2"', body)


def bundle():
    """Names the current scripts and styles. Modules import each other relatively, so one name covers all."""
    digest = hashlib.sha256()
    for filename, mime in ASSETS.values():
        if mime in ('text/javascript', 'text/css'):
            digest.update((WEB / filename).read_bytes())
    return digest.hexdigest()[:16]


def application(db_path, trusted_hosts=(), prepare=False):
    db_path = Path(db_path).resolve()
    hosts = {"localhost", "127.0.0.1", *(h.strip().lower() for h in trusted_hosts if h.strip())}

    def open_archive():
        db = packing.readonly(db_path)
        db.row_factory = sqlite3.Row
        # One archive-wide sort nearly fills the container's small /tmp, so two at once would fail.
        db.execute('PRAGMA temp_store=MEMORY')
        return db

    shared = warm.Warm(open_archive, lambda db, values, version, path, params:
                       endpoint(Archive(db, values, version), path, params))

    def dispatch(path, query):
        if path in ASSETS:
            filename, content_type = ASSETS[path]
            return 200, asset(filename), content_type
        if path != '/healthz' and not path.startswith(('/media/', '/api/')):
            return 404, b'Not found', 'text/plain'
        media = path.startswith('/media/')
        try:
            with closing(open_archive()) as db:
                if path == '/healthz':
                    if db.execute('SELECT 1 FROM control WHERE id=1').fetchone():
                        return 200, b'ok', 'text/plain'
                    return 503, b'Archive unavailable', 'text/plain'
                if media:
                    return 200, photos.image(db, path), 'image/jpeg'
                db.execute('BEGIN')
                version, values = shared.current
                result = endpoint(Archive(db, values, version), path, parse_qs(query))
            body = json.dumps(result, ensure_ascii=False, separators=(',', ':')).encode()
            return 200, body, 'application/json'
        except ValueError:
            return 400, b'{"error":"invalid_request"}', 'application/json'
        except LookupError:
            if media:
                return 404, b'Not found', 'text/plain'
            return 404, b'{"error":"not_found"}', 'application/json'
        except sqlite3.Error as exc:
            logging.getLogger(__name__).warning("Archive read failed (%s)", getattr(exc, 'sqlite_errorname', type(exc).__name__))
            return 503, b'{"error":"database_unavailable"}', 'application/json'

    def app(environ, start_response):
        host, separator, port = environ.get('HTTP_HOST', '').lower().partition(':')
        method = environ['REQUEST_METHOD']
        path = environ['PATH_INFO']
        headers = [('X-Content-Type-Options', 'nosniff'), ('Content-Security-Policy',
            "default-src 'self'; connect-src 'self'; style-src 'self'; img-src 'self' data:; object-src 'none'; frame-ancestors 'none'; base-uri 'none'")]
        cache = 'no-store'
        if prepare:
            shared.start()
        named = re.fullmatch(r'/assets/([0-9a-f]{16})(/.+)', path)
        if named and named[2] in ASSETS:
            path = named[2]
        if host not in hosts or (separator and not port.isdecimal()):
            status, body, mime = 403, b'{"error":"forbidden"}', 'application/json'
        elif path == '/visit':
            if method == 'POST':
                status = visits.collect(environ)
            else:
                status = 405
                headers.append(('Allow', 'POST'))
            body, mime = b'', 'text/plain'
        elif method not in ('GET', 'HEAD'):
            status, body, mime = 405, b'Method not allowed', 'text/plain'
            headers.append(('Allow', 'GET, HEAD'))
        else:
            status, body, mime = dispatch(path, environ.get('QUERY_STRING', ''))
            if status == 200 and path.startswith('/media/'):
                # The address is the content hash, so the bytes can never change.
                cache = 'private, max-age=31536000, immutable'
            if status == 200 and path in SHARED:
                cache = 'private, max-age=60, stale-while-revalidate=300'
            elif status == 200 and path.startswith('/api/') and path != '/api/overview':
                # Long enough to go back and forth between pages. The overview carries the server's clock.
                cache = 'private, max-age=15'
            if status == 200 and path in ASSETS:
                tag = '"' + hashlib.sha256(body).hexdigest() + '"'
                headers.append(('ETag', tag))
                cache = 'private, no-cache'
                if mime.startswith('image/'):
                    cache = 'private, max-age=86400'
                elif named and named[1] == bundle():
                    cache = 'private, max-age=31536000, immutable'
                if tag in (v.strip() for v in environ.get('HTTP_IF_NONE_MATCH', '').split(',')):
                    status = 304
        headers.append(('Cache-Control', cache))
        if status not in (204, 304):
            headers.extend([('Content-Type', mime if mime.startswith('image/') else mime + '; charset=utf-8'),
                            ('Content-Length', str(len(body)))])
        start_response(f'{status} {HTTPStatus(status).phrase}', headers)
        return [] if method == 'HEAD' or status == 304 else [body]

    return app


def deployment_app():
    from . import store
    path = os.environ.get('HIPPOS_DB', '/data/hippos.sqlite3')
    # Gunicorn preload initializes or upgrades the archive before accepting traffic.
    if os.environ.get('HIPPOS_REQUIRE_ARCHIVE') == '1':
        if not Path(path).is_file() or not prediction_store.path_for(path).is_file():
            raise ValueError('Selected volume is missing the archive or predictions')
    prediction_store.check_pair(path)
    store.connect(path).close()
    return application(path, os.environ.get('HIPPOS_TRUSTED_HOSTS', '').split(','), prepare=True)


class LocalServer(ThreadingMixIn, WSGIServer):
    daemon_threads = True
    # A page asks for dozens of small pictures at once.
    request_queue_size = 128


def make_server(db_path, port=8765, prepare=False):
    return make_wsgi_server('127.0.0.1', port, application(db_path, prepare=prepare), server_class=LocalServer)


def serve(db_path, port):
    with make_server(db_path, port, prepare=True) as server:
        print(f"Local UI: http://127.0.0.1:{server.server_port} (Ctrl+C to stop)", flush=True)
        server.serve_forever()
