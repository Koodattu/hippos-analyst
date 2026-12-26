"""Local leaderboards over the latest published competitive race fields."""

from datetime import date

from . import api, browse, packing


ROLES = ('horse', 'trainer', 'driver')
METRICS = ('starts', 'wins', 'podiums', 'money', 'rate')
RATE_MIN_STARTS = 10


def records(archive, today, period, role):
    end = date.fromisoformat(today)
    start = {'all': date.min, 'year': end.replace(month=1, day=1),
             'month': date.fromordinal(max(1,end.toordinal()-29))}[period].isoformat()
    cache = archive.browse_cache
    if cache is not None:
        token = archive.version(), archive.db.total_changes, start, today
        cached = cache.get(('leaders', role, period))
        if cached and cached[0] == token:
            return cached[1]
    if packing.enabled(archive.db):
        # Aggregate compact integer keys before resolving names, keeping dates in order.
        rows = archive.db.execute("""WITH totals AS (
            SELECT subject,label,max(CASE WHEN label IS NOT NULL THEN day END),
                   sum(starts) AS starts,sum(wins) AS wins,sum(podiums) AS podiums,sum(money) AS money
            FROM scores WHERE role=? AND day BETWEEN ? AND ? GROUP BY subject)
            SELECT a.identity AS id,coalesce(h.name,l.identity,'') AS name,starts,wins,podiums,money,
                   cast(wins AS REAL)/starts AS rate FROM totals t
            JOIN actors a ON a.id=t.subject LEFT JOIN actors l ON l.id=t.label
            LEFT JOIN horses h ON ?='horse' AND h.id=a.identity""",
            (packing.ROLES.index(role), int(start.replace('-', '')), int(today.replace('-', '')), role))
    else:
        rows = legacy_totals(archive.db, role, start, today)
    coverage = archive.db.execute("""SELECT count(*) AS races,min(date) AS first,max(date) AS last
        FROM report_fields WHERE competitive=1 AND date BETWEEN ? AND ?""", (start,today)).fetchone()
    result = [dict(row) for row in rows], dict(coverage)
    if cache is not None:
        cache['leaders', role, period] = token, result
    return result


def totals(archive, today, role):
    """All competitive starts, wins and prize money, by horse or person. Ponies have races of their own."""
    result = {row['id']: row for row in records(archive, today, 'all', role)[0]}
    return {**pony_totals(archive, today), **result} if role == 'horse' else result


def pony_totals(archive, today):
    # Insights imports this module for its leaderboards.
    from .insights import dq_column
    cache, token = archive.browse_cache, (archive.version(), archive.db.total_changes, today)
    cached = cache.get('ponies') if cache is not None else None
    if cached and cached[0] == token:
        return cached[1]
    archive.db.create_function('number', 1, browse.numeric, deterministic=True)
    place = f'result_place(e.absent,e.placing,{dq_column(archive.db)})'
    rows = archive.db.execute(f"""SELECT id,count(*) AS starts,sum(place IS 1) AS wins,
            sum(coalesce(place,0) BETWEEN 1 AND 3) AS podiums,sum(prize) AS money FROM (
            SELECT e.horse_id AS id,{place} AS place,number(e.prize) AS prize
            FROM report_fields p JOIN races r USING(date,track,number)
            JOIN entries e ON (e.date,e.track,e.race_number)=(p.date,p.track,p.number)
            WHERE p.has_results=1 AND p.date<=? AND r.breed IN ('A_PONIT','B_PONIT') AND NOT coalesce(e.absent,0))
        GROUP BY id""", (today,)).fetchall()
    result = {row['id']: {**dict(row), 'rate': row['wins'] / row['starts']} for row in rows}
    if cache is not None:
        cache['ponies'] = token, result
    return result


def legacy_totals(db, role, start, today):
    # SQLite selects the bare name from the unique latest day with a name.
    return db.execute("""WITH totals AS (
        SELECT id,name,max(CASE WHEN name IS NOT NULL THEN date END) AS named_date,
               sum(starts) AS starts,sum(wins) AS wins,sum(podiums) AS podiums,sum(money) AS money
        FROM leaderboard_days WHERE role=:role AND date BETWEEN :start AND :end GROUP BY id)
        SELECT t.id,coalesce(h.name,t.name,'') AS name,starts,wins,podiums,money,
               cast(wins AS REAL)/starts AS rate FROM totals t
        LEFT JOIN horses h ON :role='horse' AND h.id=t.id""", {'role':role,'start':start,'end':today})


def leaderboard(archive, params):
    today = api.iso_date(params['today'])
    role, metric = params.get('role','horse'), params.get('metric','wins')
    period, offset = params.get('period','all'), int(params.get('offset',0))
    if role not in ROLES or metric not in METRICS or period not in ('all','year','month') or offset < 0:
        raise ValueError('Invalid leaderboard filter')
    group, coverage = records(archive,today,period,role)
    # Keep one ordering per role and period. records() replaces the group on
    # every date or observation change, including corrections.
    cache = archive.browse_cache
    cached = cache.get(('ranking', role, period)) if cache is not None else None
    if cached and cached[0] is group and cached[1] == metric:
        _, _, eligible, leaders = cached
    else:
        eligible, leaders = ranking(group, metric)
        if cache is not None:
            cache['ranking', role, period] = group, metric, eligible, leaders
    limit = 30
    offset = min(offset, max(0,(len(eligible)-1)//limit*limit))
    page = eligible[offset:offset+limit]
    names = None
    if group and role != 'horse':
        identities = {row['id'] for _,row in page} | {row['id'] for row in leaders.values()}
        names = archive.person_names(scoped=True, identities=identities)

    def display(row):
        return {**row,'name':names.resolve(row['id'],row['name']) if names else row['name']}

    rows = [{**display(row), 'rank':rank} for rank,row in page]
    return dict(rows=rows, total=len(eligible),
                limit=limit, offset=offset, leaders={key:display(row) for key,row in leaders.items()},
                coverage=coverage, role=role, metric=metric, period=period, rate_min_starts=RATE_MIN_STARTS)


def ranking(group, metric):
    leaders = {}
    for column in ('starts','wins','money'):
        known = [row for row in group if row[column] is not None]
        if known:
            best = max(row[column] for row in known)
            tied = [row for row in known if row[column] == best]
            leaders[column] = {**min(tied,key=lambda r:(browse.name_key(r['name']),r['id'])),
                               'ties':len(tied)}
    eligible = [row for row in group if row[metric] is not None
                and (metric != 'rate' or row['starts'] >= RATE_MIN_STARTS)]
    eligible.sort(key=lambda r:(-r[metric],browse.name_key(r['name']),r['id']))
    ranked = []
    for index,row in enumerate(eligible):
        if index == 0 or row[metric] != eligible[index-1][metric]:
            rank = index+1
        ranked.append((rank,row))
    return ranked, leaders
