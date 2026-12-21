"""Stream a private, de-identified research input from a read-only Hippos archive.

Use only with permission. The gzip format is compatible with learning.read_private.
No names, source IDs, comments, wagering quotes from the private Toto feed, or URLs.
"""

import argparse
import gzip
import json
import re
import sqlite3
import sys
import unicodedata
from contextlib import closing
from pathlib import Path

from hippos_analyst import api, packing, prediction_features as f, race_results, rolling

RACE = (
    'date trackCode startNumber plannedTime startType eventType monte startForm '
    'baseDistance status firstPrice priceSum actualTime categoryNumber'
).split()
ENTRY = (
    'programNumber lane distance absent placing disqualifiedCode kilometerTime price '
    'gallop winOdds totalTime shoesFront shoesBack americanSulkyKEX '
    'hasEquipmentChanges testStartAccepted'
).split()
MEETING = ('latitude', 'longitude', 'temperature', 'trackCondition')
EQUIPMENT = ('shoesFront', 'shoesBack', 'americanSulkyKEX')
SEGMENT = re.compile(r'(?<!\S)(?:(\d)\.)?(\d{1,2})[,.](\d)(?=/|\s|$)')


def split_marks(value, runners):
    """Retain numeric marks and unambiguous exact references only. Never infer a leader."""
    if not value:
        return []

    def norm(s):
        return ' '.join(unicodedata.normalize('NFC', s).casefold().split())

    matches = list(SEGMENT.finditer(value))
    if not matches or matches[0].start() or len(matches) > 10:
        return []
    marks = []
    for i, match in enumerate(matches):
        minutes, seconds, tenths = match.groups()
        if int(seconds) >= 60:
            return []
        at = matches[i + 1].start() if i + 1 < len(matches) else len(value)
        label = value[match.end() : at].strip()
        if label and not label.startswith('/'):
            return []
        ids = [
            str(e['programNumber'])
            for e in runners
            if not e.get('absent') and label and norm(e['horseName']) == norm(label[1:])
        ]
        marks.append(
            [60 * int(minutes or 1) + int(seconds) + int(tenths) / 10, ids[0] if len(ids) == 1 else None]
        )
    return marks


def projection(keys, data):
    return {key: data.get(key) for key in keys}


def latest_before(db, path, cutoff):
    row = db.execute(
        """SELECT q.finished_at,s.body FROM requests q JOIN snapshots s ON s.id=q.snapshot_id
           WHERE q.path=? AND q.outcome='ok' AND q.finished_at<=? ORDER BY q.id DESC LIMIT 1""",
        (path, cutoff),
    ).fetchone()
    if row:
        return row[0], json.loads(row[1])
    return None, []


def timing(db, group, race, earliest):
    """Include actual as-of evidence when collection already existed on the race day."""
    stamp = f.scheduled_at(race)
    if not stamp or stamp < earliest:
        return
    day, track, number = group['key']
    path = api.runners_path(day, track, number)
    if race['status'] == '2':
        race['result_seen'] = db.execute(
            """SELECT min(finished_at) FROM requests
             WHERE path=? AND outcome='ok' AND snapshot_id=(SELECT snapshot_id FROM requests WHERE id=?)""",
            (path, group['request_id']),
        ).fetchone()[0]
    cutoff = stamp - 300
    when, original = latest_before(db, path, cutoff)
    if not original or when < cutoff - 86400 or any(race_results.has_result(e) for e in original):
        return
    at, card = latest_before(db, api.races_path(day, track), cutoff)
    listing = next((r for r in card if str(r['startNumber']) == number), None)
    if not listing or listing.get('status') != '0' or f.scheduled_at(listing) != stamp:
        return
    seen, meetings = latest_before(db, api.calendar_path(day), cutoff)
    meeting = next((m for m in meetings if m['trackCode'] == track and not m.get('canceled')), None)
    if not meeting:
        return
    matched = f.signature(listing, original) == group['signature']
    race['before'] = dict(
        field_at=when,
        card_at=at,
        meeting_at=seen,
        same=matched,
        prize=listing.get('firstPrice'),
        condition=meeting.get('trackCondition'),
        temperature=meeting.get('temperature'),
    )
    if matched:
        race['before']['gear'] = {str(e['programNumber']): [e.get(k) for k in EQUIPMENT] for e in original}
        race['before']['changes'] = [
            str(e['programNumber'])
            for e in original
            if e.get('originalDriverId') not in ('', None, '0', e.get('driverId'))
        ]
        race['before']['expectations'] = {
            str(e['programNumber']): e['placementExpectations']
            for e in original
            if e.get('placementExpectations') in ('VOITTO', 'TOP3', 'RAHASIJA', 'MUUT_SIJAT')
        }


def snapshot(db, out):
    ids = {}

    def anonymous(role, raw):
        if not rolling.valid_identity(raw):
            return None
        return ids.setdefault((role, str(raw)), len(ids) + 1)

    db.row_factory = sqlite3.Row
    db.execute('BEGIN')
    token, earliest = db.execute(
        "SELECT max(id),min(finished_at) FROM requests WHERE outcome='ok'"
    ).fetchone()
    if not token:
        raise ValueError('No saved observations')
    print(token, file=out)
    profiles = {}
    for raw, body in db.execute('SELECT horse_id,data FROM horse_profiles'):
        profile = json.loads(body)
        born = profile.get('birthDate')
        profiles[raw] = dict(
            born=int(born[:4]) if born and re.fullmatch(r'\d{4}-\d{2}-\d{2}', born) else None,
            female={'T': 1, 'O': 0, 'R': 0}.get(profile.get('gender')),
            sire=anonymous('horse', (profile.get('sire') or {}).get('id')),
            dam=anonymous('horse', (profile.get('dam') or {}).get('id')),
        )
    meetings = {
        (day, track): projection(MEETING, json.loads(data))
        for day, track, data in db.execute('SELECT date,track,data FROM meetings')
    }
    for group in f.iter_groups(db):
        source = group['race']
        race = projection(RACE, source)
        race.update(meetings[group['key'][:2]])
        race['marks'] = split_marks(source.get('intermediateTime'), group['entries'])
        race['timed'] = bool(source.get('intermediateTime'))
        race['video'] = bool(source.get('tototvLink'))
        limit = re.fullmatch(r'enintään\s+([0-9\s]+)\s*€', str(source.get('levellingHeader') or '').lower())
        race['ceiling'] = int(''.join(limit[1].split())) if limit and limit[1].strip() else None
        timing(db, group, race, earliest)
        entries = []
        for e in group['entries']:
            row = projection(ENTRY, e)
            for role in ('horse', 'driver', 'trainer'):
                row[role + 'Id'] = anonymous(role, e.get(role + 'Id'))
            row.update(profiles.get(e['horseId'], {}))
            entries.append(row)
        print(
            json.dumps([race, entries, group['signature']], separators=(',', ':'), allow_nan=False), file=out
        )


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('database', type=Path)
    args = parser.parse_args()
    if sys.stdout.isatty():
        parser.error('Pipe binary output directly to a private file')
    with (
        closing(packing.readonly(args.database)) as con,
        gzip.open(sys.stdout.buffer, 'wt', compresslevel=2, encoding='utf-8') as output,
    ):
        snapshot(con, output)
