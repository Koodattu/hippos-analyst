"""Bounded scheduled refreshes, profile discovery and contiguous history growth."""

import calendar
import json
import time
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from . import api, collector, directory_index, store, toto
from .prediction_features import scheduled_at

PROFILE_ROOTS_PER_DAY = 100
PROFILE_SEED_BATCH = 10
HISTORY_ANCHOR = date(2026, 10, 1)


def refresh_interval(offset):
    if offset in (0,1):
        return 3600
    return 6*3600 if offset < 0 else 86400


def seed_history(db):
    """Advance from October 2026, never from an isolated older sample."""
    if db.execute("SELECT 1 FROM jobs WHERE status='pending' AND kind IN ('calendar','races','runners') "
                  "AND json_extract(context,'$.refresh_after') IS NULL LIMIT 1").fetchone():
        return {'queued': 0, 'reason': 'history_pending'}
    month = HISTORY_ANCHOR
    empty = 0
    while True:
        days = [month + timedelta(days=n) for n in range(calendar.monthrange(month.year,month.month)[1])]
        jobs = db.execute("SELECT * FROM jobs WHERE kind IN ('calendar','races','runners') "
                          "AND json_extract(context,'$.date') BETWEEN ? AND ?", (days[0].isoformat(),days[-1].isoformat())).fetchall()
        # A queued refresh does not erase an earlier successful observation.
        # Isolated runner failures remain coverage gaps but do not prevent older work.
        if any((j['last_success'] is None or j['status']=='failed') and not store.isolated_runner(j) for j in jobs):
            return {'queued': 0, 'month': month.strftime('%Y-%m'), 'reason': 'month_pending'}
        known = {json.loads(j['context'])['date'] for j in jobs if j['kind']=='calendar'}
        missing = [day.isoformat() for day in days if day.isoformat() not in known]
        if missing:
            count = sum(store.enqueue(db,api.calendar_path(day),'calendar',{'date':day},100) for day in missing)
            return {'queued': count, 'month': month.strftime('%Y-%m'), 'reason': 'seeded'}
        meetings = db.execute('SELECT count(*) FROM meetings WHERE date BETWEEN ? AND ?',
                              (days[0].isoformat(),days[-1].isoformat())).fetchone()[0]
        empty = 0 if meetings else empty + 1
        if empty >= 12:
            return {'queued': 0, 'month': month.strftime('%Y-%m'), 'reason': 'twelve_empty_months'}
        month = (month-timedelta(days=1)).replace(day=1)


def recover_calendars(db, today):
    """Close gaps between backwards history and the rolling refresh window after downtime."""
    first = HISTORY_ANCHOR + timedelta(days=calendar.monthrange(HISTORY_ANCHOR.year, HISTORY_ANCHOR.month)[1])
    last = today - timedelta(days=4)
    if first > last:
        return 0
    known = {day: (status, success) for day, status, success in db.execute("""
        SELECT json_extract(context,'$.date'),status,last_success FROM jobs WHERE kind='calendar'
        AND json_extract(context,'$.date') BETWEEN ? AND ?""", (first.isoformat(), last.isoformat()))}
    # Allow at most one month of outstanding calendars in this interval. Use the
    # history share, so current race-day refreshes retain their normal capacity.
    remaining = 31 - sum(status == 'pending' for status, _ in known.values())
    helsinki = ZoneInfo('Europe/Helsinki')
    queued = 0
    day = last
    while day >= first and queued < remaining:
        key = day.isoformat()
        status, success = known.get(key, (None, None))
        if status is None or (status == 'done' and success is not None
                              and datetime.fromtimestamp(success, helsinki).date() <= day):
            # A pre-race observation is not a result. Normal discovery refreshes
            # its descendants once and leaves failed jobs and cooldowns alone.
            queued += store.enqueue(db, api.calendar_path(key), 'calendar', {'date':key}, 95, refresh=True)
        day -= timedelta(days=1)
    return queued


def race_day_refresh(db, today, now, daily_budget):
    fields = db.execute("""SELECT json_extract(data,'$.plannedTime') FROM races
        JOIN calendar_tracks USING(date,track) WHERE date=?""", (today,))
    times = (scheduled_at({'date':today,'plannedTime':planned}) for (planned,) in fields)
    starts = [stamp for stamp in times if stamp is not None]
    if starts and min(starts)-1800 <= now <= max(starts)+5400:
        # Keep room for tomorrow, recent results and historical work even on busy days.
        return min(3600, max(600, (len(starts)+2)*2*86400 / daily_budget))
    return 3600


def prepare(db, today, now, *, paced_budget=None):
    """Offline planning, called inside the shared worker lock and transaction."""
    today = date.fromisoformat(api.iso_date(today))
    state = db.execute('SELECT * FROM control').fetchone()
    if state['paused_reason'] or state['paused_until'] > now:
        raise ValueError('Collection is paused or cooling down')
    if store.has_blocking_failure(db):
        raise ValueError('Investigate failed jobs before scheduling more work')
    # Check the historical frontier before adding this wake-up's refresh work.
    history = seed_history(db)
    if history.get('reason') == 'twelve_empty_months':
        return {'refresh': 0, 'profiles': 0, 'history': history}
    history['recovered_calendars'] = recover_calendars(db, today)
    refresh = 0
    for offset in range(-3, 8):
        day = (today+timedelta(days=offset)).isoformat()
        priority = 10+abs(offset)
        interval = refresh_interval(offset)
        if offset == 0 and paced_budget:
            interval = race_day_refresh(db,day,now,paced_budget)
        refresh += store.enqueue_refresh(db,api.calendar_path(day),'calendar',{'date':day},priority,now,interval)
        children = db.execute("SELECT path,kind,context FROM jobs WHERE kind IN ('races','runners') "
                              "AND json_extract(context,'$.date')=?", (day,)).fetchall()
        for child in children:
            refresh += store.enqueue_refresh(db,child['path'],child['kind'],json.loads(child['context']),priority,now,interval)
    profiles = 0
    seeded = db.execute("SELECT value FROM maintenance_state WHERE name='profile_seed_day'").fetchone()
    count = db.execute("SELECT value FROM maintenance_state WHERE name='profile_seed_count'").fetchone()
    # An old same-day marker represents the previous policy's five roots, not zero.
    used = (int(count[0]) if count else 5) if seeded and seeded[0] == today.isoformat() else 0
    pending = db.execute("SELECT 1 FROM jobs WHERE kind IN ('profile','horse_photo') AND status='pending' LIMIT 1").fetchone()
    if not pending and used < PROFILE_ROOTS_PER_DAY:
        profiles = store.seed_profiles(db,limit=min(PROFILE_SEED_BATCH,PROFILE_ROOTS_PER_DAY-used),generations=2,priority=90)
        db.execute("INSERT INTO maintenance_state VALUES('profile_seed_day',?) "
                   "ON CONFLICT(name) DO UPDATE SET value=excluded.value", (today.isoformat(),))
        db.execute("INSERT INTO maintenance_state VALUES('profile_seed_count',?) "
                   "ON CONFLICT(name) DO UPDATE SET value=excluded.value", (str(used+profiles),))
    return {'refresh':refresh,'profiles':profiles,'history':history}


def run(db, today, *, max_requests=40, delay=30, daily_budget=200, pace_budget=False,
        clock=time.time, sleep=time.sleep, fetch=None, emit=print, auto_toto=False):
    """Caller holds worker_lock throughout all phases. No background child worker."""
    if not 4 <= max_requests <= 40:
        raise ValueError('Maintenance permits 4–40 requests per wake-up')
    if not collector.MIN_HIPPOS_DELAY <= delay <= 3600 or not 1 <= daily_budget <= 10000:
        raise ValueError(f'Maintenance requires {collector.MIN_HIPPOS_DELAY}–3600 second spacing and a 1–10000 daily budget')
    state = db.execute('SELECT * FROM control').fetchone()
    if state['paused_reason']:
        emit('Collection remains paused; no work scheduled.')
        return 'paused'
    if state['paused_until'] > clock():
        return 'retry'
    if store.has_blocking_failure(db):
        return 'failed'
    now = clock()
    if db.execute('SELECT count(*) FROM requests WHERE started_at>=?',(now-now%86400,)).fetchone()[0] >= daily_budget:
        emit('Combined daily budget reached; no work scheduled.')
        return 'budget'
    with db:
        collector.isolate_runner_failures(db, emit)
        plan = prepare(db,today,now,paced_budget=daily_budget if pace_budget else None)
        if auto_toto and plan['history'].get('reason') != 'twelve_empty_months':
            plan['toto_cards'] = toto.plan(db,today,now,checkpoints=auto_toto=='checkpoints')
    with db:
        directory_index.backfill_activity(db)
    emit(json.dumps(plan))
    if plan['history'].get('reason') == 'twelve_empty_months':
        with db:
            db.execute("UPDATE control SET paused_reason=? WHERE id=1",
                       ('Twelve empty historical months; investigate depth before resuming',))
        return 'paused'
    # Dedicated shares prevent a full refresh queue from starving profiles/history.
    refresh = max_requests//2
    profiles = max_requests//4
    for queue, limit in [('refresh',refresh),('profiles',profiles),('history',max_requests-refresh-profiles)]:
        if queue == 'history' and store.history_deferred_until(db) > clock():
            continue
        emit(f'Processing {queue}: at most {limit} requests')
        result = collector.run(db,queue=queue,max_requests=limit,delay=delay,daily_budget=daily_budget,
                               clock=clock,sleep=sleep,fetch=fetch,emit=emit,pace_budget=pace_budget,
                               auto_toto=auto_toto,scheduled=True)
        if result not in ('idle','limit'):
            return result
    return 'limit'
