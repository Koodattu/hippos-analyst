"""Read-only inventory of listed races, observed fields and collection gaps."""

import json
import time
from datetime import date

from . import packing, store


def inventory(db, cache=None, version=None):
    # Enqueuing work doesn't change observations. Always read the queue separately.
    token = packing.version(db) if version is None else version
    cached = cache.get('inventory') if cache is not None else None
    if cached and cached[0] == token:
        return cached[1]
    years = []
    for year, first, last, days in db.execute("""
            SELECT substr(day,1,4),min(day),max(day),count(*) FROM (
                SELECT json_extract(context,'$.date') AS day FROM jobs
                WHERE kind='calendar' AND last_success IS NOT NULL)
            GROUP BY 1 ORDER BY 1 DESC"""):
        bounds = (first, last)
        races = db.execute("""SELECT
            (SELECT count(*) FROM races WHERE date BETWEEN ? AND ?) -
            (SELECT count(*) FROM directory_hidden_races WHERE date BETWEEN ? AND ?)""",
            bounds + bounds).fetchone()[0]
        fields, entries, results, eligible = db.execute("""SELECT count(*),total(entry_count),
            total(has_results),total(exclusion IS NULL) FROM report_fields WHERE date BETWEEN ? AND ?""",
            bounds).fetchone()
        years.append(dict(year=year, first=first, last=last, days=days, races=races,
                          fields=fields, entries=int(entries), results=int(results), eligible=int(eligible)))

    meetings, tracks, lists = db.execute("""SELECT count(*),count(DISTINCT track),
        count(j.last_success) FROM calendar_tracks c LEFT JOIN jobs j
        ON j.path='/race/'||c.date||'/'||c.track||'/races'""").fetchone()
    horses, profiles, photos = db.execute("""SELECT (SELECT count(*) FROM horses),
        (SELECT count(*) FROM horse_profiles),(SELECT count(*) FROM profile_photos)""").fetchone()
    roles = dict(db.execute('SELECT role,count(*) FROM directory_activity GROUP BY role'))
    totals = {key: sum(y[key] for y in years) for key in ('days','races','fields','entries','results','eligible')}
    span = (date.fromisoformat(years[0]['last']) - date.fromisoformat(years[-1]['first'])).days + 1 if years else 0
    gaps = []
    if span > totals['days']:
        gaps = [dict(first=start, last=end) for start,end in db.execute("""
            WITH days AS (SELECT json_extract(context,'$.date') AS day FROM jobs
                          WHERE kind='calendar' AND last_success IS NOT NULL),
            intervals AS (SELECT day, lag(day) OVER (ORDER BY day) AS previous FROM days)
            SELECT date(previous,'+1 day'),date(day,'-1 day') FROM intervals
            WHERE julianday(day)-julianday(previous)>1 ORDER BY day DESC LIMIT 10""")]
    result = dict(**totals, years=years, span=span, gaps=gaps, meetings=meetings, tracks=tracks, lists=lists,
                  horses=horses, profiles=profiles, photos=photos, roles=roles,
                  updated=db.execute("SELECT max(finished_at) FROM requests WHERE outcome='ok'").fetchone()[0])
    if cache is not None:
        cache['inventory'] = token, result
    return result


def summary(db, cache=None, now=None, version=None):
    now = time.time() if now is None else now
    pending = dict(db.execute("""SELECT kind,count(*) FROM jobs WHERE status='pending' GROUP BY kind"""))
    refreshes = db.execute("""SELECT count(*) FROM jobs WHERE status='pending'
        AND last_success IS NOT NULL""").fetchone()[0]
    paused, until = db.execute("SELECT paused_reason,paused_until FROM control WHERE id=1").fetchone()
    isolated, blocking = [], 0
    for job in db.execute("SELECT status,kind,last_error,context FROM jobs WHERE status='failed'"):
        if store.isolated_runner(job):
            context = json.loads(job['context'])
            isolated.append(dict(date=context['date'], track=context['track'], number=context['number'],
                                 duplicate=job['last_error'] == store.ISOLATED_DUPLICATE_ERROR))
        else:
            blocking += 1
    # Count the first successful fetch only, even after a retry or later refresh.
    new_days = db.execute("""SELECT count(*) FROM requests r WHERE r.outcome='ok'
        AND r.path GLOB '/race/search/*' AND r.finished_at>=?
        AND r.id=(SELECT id FROM requests WHERE path=r.path AND outcome='ok' ORDER BY id LIMIT 1)""",
        (now - 7*86400,)).fetchone()[0]
    successes = db.execute("""SELECT count(*) FROM requests WHERE outcome='ok' AND finished_at>=?""",
                           (now - 86400,)).fetchone()[0]
    return dict(inventory(db, cache, version), pending=pending, refreshes=refreshes, isolated=isolated[:20],
                isolated_count=len(isolated), blocking=blocking, paused=bool(paused), cooling=until > now,
                new_days_week=new_days, successes_day=successes)
