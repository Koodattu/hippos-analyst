"""Bounded, read-only tables and previews for the racing workspace."""

import json
import re

from . import api, directory_index, packing


# One Hippos person ID covers both roles.
PERSON_ROLES = ('driver', 'trainer')
SCORES = ('starts', 'wins', 'rate', 'money')


def numeric(value):
    match = re.fullmatch(r'(\d+(?:[.,]\d+)?)(?:[a-zA-Z]|=)*', str(value or '').strip())
    return float(match[1].replace(',', '.')) if match else None


def prepare(archive):
    archive.db.create_function('fold', 1, lambda s: (s or '').casefold(), deterministic=True)
    archive.db.create_function('number', 1, numeric, deterministic=True)
    archive.db.create_collation('FINNISH', lambda a,b: (name_key(a)>name_key(b))-(name_key(a)<name_key(b)))


def visible(archive, *, rowids=False):
    dq = "e.dq" if packing.enabled(archive.db) else "json_extract(e.data,'$.disqualifiedCode')"
    return f"""WITH visible AS (
        SELECT e.*, {'e.rowid AS entry_id,' if rowids else ''} result_known(e.absent,e.placing,{dq}) AS result_known,
            result_win(e.absent,e.placing,{dq}) AS result_win,
            result_place(e.absent,e.placing,{dq}) AS result_place
        FROM entries e WHERE {archive.entry_filter()}) """


def options(params):
    offset = int(params.get('offset', '0'))
    query = params.get('q', '').strip()
    if not 0 <= offset <= 10_000_000 or len(query) > 200:
        raise ValueError('Invalid table query')
    today = api.iso_date(params['today'])
    return offset, query, today


def compact_recent_ids(db, role, identities, today, membership):
    """The latest five entries of each subject."""
    # Busy subjects have thousands of entries but usually five within a few days.
    # Read those days once for all of them, then use the actor index for the rest.
    order = """ORDER BY f.date DESC,r.planned_time DESC,f.track DESC,
               CAST(f.race_number AS INTEGER) DESC,CAST(u.program AS INTEGER) DESC"""
    races = "CROSS JOIN race_rows r ON (r.date,r.track,r.number)=(f.date,f.track,f.race_number)"
    found = {identity: [] for identity in identities}
    busy = role != 'horse' and [row[0] for row in db.execute("""SELECT id FROM directory_activity
        WHERE role=? AND entries>500 AND id IN (SELECT value FROM json_each(?))""", (role,json.dumps(list(identities))))]
    if busy:
        owners = dict(db.execute('SELECT id,identity FROM actors WHERE identity IN (SELECT value FROM json_each(?))',
                                 (json.dumps(busy),)))
        for actor, entry in db.execute(f"""SELECT u.{role},u.id FROM fields f CROSS JOIN runners u {races}
                WHERE f.date>=date(?,'-14 days') AND f.date<? AND u.field=f.id AND {membership}
                AND u.{role} IN (SELECT value FROM json_each(?)) {order}""", (today,today,json.dumps(list(owners)))):
            if len(found[owners[actor]]) < 5:
                found[owners[actor]].append(entry)
    for identity, ids in found.items():
        yield from ids if len(ids) == 5 else (row[0] for row in db.execute(f"""SELECT u.id FROM actors a
            JOIN runners u ON u.{role}=a.id JOIN fields f ON f.id=u.field {races}
            WHERE a.identity=? AND f.date<? AND {membership} {order} LIMIT 5""", (identity,today)))


def followed_rows(db, cursor, names, compact):
    # Fetch each compressed block once per batch. Only the selected positions
    # cross into name resolution, without re-encoding entire runners in SQLite.
    while rows := cursor.fetchmany(256):
        if compact:
            ids = {row['block_id'] for row in rows if row['block_id'] is not None}
            blocks = dict(db.execute('SELECT id,payload FROM blocks WHERE id IN (SELECT value FROM json_each(?))',
                                     (json.dumps(list(ids)),))) if ids else {}
            entries = []
            for row in rows:
                blob = blocks[row['block_id']] if row['block_id'] is not None else None
                body = row['body']
                field = body if blob is None else packing.decode_field(blob, int(body))
                if isinstance(field, str):
                    field = json.loads(field)
                entries.append(field[row['pos']].copy())
        else:
            entries = [json.loads(row['data']) for row in rows]
        yield from zip(rows, names.entries(entries))


def followed_activity(archive, params, today):
    """One snapshot for all followed profiles, including horses linked by current party records."""
    groups = {}
    for role in ('horse', 'person', 'driver', 'trainer', 'owner', 'breeder'):
        for identity in params.get(role, []):
            if not identity or len(identity) > 200:
                raise ValueError('Invalid followed profile')
            groups[role, identity] = dict(role=role, id=identity, upcoming=[], recent=[])
    horses = {identity for role, identity in groups if role == 'horse'}
    if len(horses) > 100 or len(groups) - len(horses) > 100:
        raise ValueError('Too many followed profiles')
    if not groups:
        return []
    names = archive.person_names(scoped=True)
    db = archive.db
    for horse in db.execute('SELECT id,name FROM horses WHERE id IN (SELECT value FROM json_each(?))',
                            (json.dumps(list(horses)),)):
        groups['horse', horse['id']]['name'] = horse['name']
    parties = {}
    for role in ('owner', 'breeder'):
        keys = [identity for kind, identity in groups if kind == role]
        if not keys:
            continue
        for row in db.execute('SELECT horse_id,party_key,label FROM horse_parties WHERE role=? '
                              'AND party_key IN (SELECT value FROM json_each(?))', (role,json.dumps(keys))):
            key = (role, row['party_key'])
            groups[key]['name'] = row['label']
            parties.setdefault(row['horse_id'], []).append(key)

    args, filters = [], []
    # Keep only the latest five past starts for each followed subject. All future
    # fields are still classified individually (including already settled races).
    compact = packing.enabled(db)
    races, planned = ('race_rows', 'r.planned_time') if compact else ('races', "json_extract(r.data,'$.plannedTime')")
    recent = set()
    if compact:
        membership = directory_index.entry_filter(db, 'u.id')
        source = f"""WITH visible AS (
            SELECT f.date,f.track,f.race_number,u.program AS program_number,h.identity AS horse_id,
                u.id AS entry_id,u.pos,s.body,s.block_id,result_known(u.absent,u.placing,u.dq) AS result_known
            FROM runners u JOIN fields f ON f.id=u.field JOIN snapshot_rows s ON s.id=f.id
            JOIN actors h ON h.id=u.horse WHERE {membership}) """
    else:
        source = visible(archive,rowids=True)
    subjects = {'horse': horses.union(parties)}
    for role in PERSON_ROLES:
        subjects[role] = {identity for kind,identity in groups if kind in (role, 'person')}
    for role, identities in subjects.items():
        if not identities:
            continue
        args.append(json.dumps(list(identities)))
        if compact:
            filters.append(f"u.{role} IN (SELECT id FROM actors WHERE identity IN (SELECT value FROM json_each(?)))")
            recent.update(compact_recent_ids(db, role, identities, today, membership))
            continue
        filters.append(f"{packing.identity(db, role, 'v.')} IN (SELECT value FROM json_each(?))")
        column = packing.identity(db, role, 'e.')
        for identity in identities:
            recent.update(row[0] for row in db.execute(source + f"""SELECT e.entry_id FROM visible e
                JOIN {races} r ON (r.date,r.track,r.number)=(e.date,e.track,e.race_number)
                WHERE {column}=? AND e.date<?
                ORDER BY e.date DESC,{planned} DESC,e.track DESC,
                         CAST(e.race_number AS INTEGER) DESC,CAST(e.program_number AS INTEGER) DESC LIMIT 5""",
                (identity,today)))
    if not filters:
        return list(groups.values())
    if compact:
        # Drive from the date index even for mixed horse/person lists. Starting
        # at the entries view makes SQLite scan the entire runner history.
        membership = ("v.entry_id IN (SELECT u.id FROM fields f CROSS JOIN runners u "
                      "WHERE u.field=f.id AND f.date>=? AND (" +
                      ' OR '.join(filters) + ") UNION ALL SELECT value FROM json_each(?))")
    else:
        membership = ("(v.date>=? AND (" + ' OR '.join(filters) +
                      ")) OR v.entry_id IN (SELECT value FROM json_each(?))")
    query = source + f"""SELECT v.*, m.city, json_extract(m.data,'$.formattedTrackName') AS venue,
        json_extract(m.data,'$.canceled') AS canceled, {planned} AS time
        FROM visible v JOIN meetings m USING(date,track)
        JOIN {races} r ON r.date=v.date AND r.track=v.track AND r.number=v.race_number
        WHERE """ + membership + """
        ORDER BY v.date DESC,time DESC,v.track DESC,CAST(v.race_number AS INTEGER) DESC,
                 CAST(v.program_number AS INTEGER) DESC"""
    settled_today = {tuple(row) for row in db.execute(
        'SELECT track,number FROM report_fields WHERE date=? AND has_results=1', (today,))}
    cursor = db.execute(query, [today,*args,json.dumps(sorted(recent))])
    for row, entry in followed_rows(db, cursor, names, compact):
        driver, trainer = str(entry.get('driverId')), str(entry.get('trainerId'))
        # A trainer driving their own horse is still one start.
        keys = dict.fromkeys([('horse', row['horse_id']), ('driver', driver), ('trainer', trainer),
                              ('person', driver), ('person', trainer), *parties.get(row['horse_id'], [])])
        upcoming = (row['date'] >= today and not row['result_known'] and
                    (row['date'] != today or (row['track'], row['race_number']) not in settled_today))
        buckets = [groups[key]['upcoming' if upcoming else 'recent'] for key in keys if key in groups
                   and (upcoming or len(groups[key]['recent']) < 5)]
        if not buckets:
            continue
        start = {k: row[k] for k in ('date','track','race_number','time','horse_id','program_number','canceled')}
        start['venue'] = row['venue'] or row['city'] or row['track']
        start['data'] = {k: entry[k] for k in ('horseName','driverId','driverName','trainerName','distance','placing',
            'absent','disqualifiedCode','shortKilometerTime','kilometerTime','price') if k in entry}
        for bucket in buckets:
            bucket.append(start)
    for group in groups.values():
        group['upcoming'].reverse()
        if group['role'] == 'person':
            group['roles'] = [part['role'] for part in db.execute("""SELECT role FROM directory_activity
                WHERE id=? AND role IN ('driver','trainer') ORDER BY entries DESC,role""", (group['id'],))]
        if group['role'] in ('person', *PERSON_ROLES):
            full_name = names.resolve(group['id'], None)
            if full_name:
                group['name'] = full_name
    return list(groups.values())


def order_by(params, columns, default):
    key = params.get('sort', '')
    direction = params.get('dir') or 'asc'
    if direction not in ('asc', 'desc') or key and key not in columns:
        raise ValueError('Invalid sort')
    if not key:
        return default
    expression = columns[key]
    return f'({expression}) IS NULL, {expression} {direction}, {default}'


def page(db, source, args, ordering, offset, limit=30, total=None, *, by_id=False, recent=None):
    if total is None:
        total = db.execute(source + ' SELECT count(*) FROM filtered', args).fetchone()[0]
    offset = min(offset, max(0, (total - 1) // limit * limit))
    if by_id:
        # Select the page before decoding runner and race bodies for display.
        sql, params = recent or (source + f' SELECT entry_id FROM filtered ORDER BY {ordering}', args)
        ids = [r[0] for r in db.execute(sql + ' LIMIT ? OFFSET ?', (*params, limit, offset))]
        rows = db.execute(source + f' SELECT * FROM filtered WHERE entry_id IN (SELECT value FROM json_each(?)) ORDER BY {ordering}',
                          (*args, json.dumps(ids)))
    else:
        rows = db.execute(source + f' SELECT * FROM filtered ORDER BY {ordering} LIMIT ? OFFSET ?',
                          (*args, limit, offset))
    return {'rows': [dict(row) for row in rows], 'total': total, 'offset': offset, 'limit': limit}


def recent_activity(db, role, identity, today, upcoming):
    # For busy profiles walk the date index only to the end of the requested
    # page. The ordering and the two result predicates mirror activity().
    known = 'result_known(u.absent,u.placing,u.dq)'
    period = f'f.date>=? AND NOT {known}' if upcoming else f'(f.date<? OR {known})'
    membership = directory_index.entry_filter(db, 'u.id')
    return (f"""SELECT u.id FROM fields f CROSS JOIN runners u
        WHERE u.field=f.id AND u.{role} IN (SELECT id FROM actors WHERE identity=?)
        AND {period} AND {membership} ORDER BY f.date {'ASC' if upcoming else 'DESC'},
        f.track,number(f.race_number),f.race_number,number(u.program),u.program""", (identity,today))


FINNISH_ORDER = str.maketrans({'å':'{a','ä':'{b','ö':'{c'})


def name_key(value):
    return (value or '').casefold().translate(FINNISH_ORDER)


def scored(archive, today, role):
    # The leaderboards import this module for its name order.
    from . import analytics
    return analytics.totals(archive, today, role)


def directory_records(archive, kind, today):
    # Each server has its own cache. A successful observation commits with its request ID;
    # the token is read inside the same transaction as the records it identifies.
    token = archive.version(), archive.db.total_changes, today
    cached = archive.browse_cache.get(kind) if archive.browse_cache is not None else None
    if cached and cached[0] == token:
        return cached[1]
    # Most archived subjects have only past starts. Inspect unsettled dates only
    # for subjects whose field extends to or beyond the requested day.
    dates = """CASE WHEN a.last_entry < :today THEN a.last_entry ELSE
        nullif(max(coalesce(a.last_result,''),coalesce((SELECT max(value) FROM json_each(a.open_dates)
            WHERE value < :today),'')),'') END AS last_date,
        CASE WHEN a.last_entry >= :today THEN (SELECT min(value) FROM json_each(a.open_dates)
            WHERE value >= :today) END AS next_date"""
    if kind == 'horses':
        rows = archive.db.execute(f"""SELECT h.*,coalesce(a.entries,0) AS entries,{dates},
                json_extract(p.data,'$.gender') AS gender,json_extract(p.data,'$.birthDate') AS birth_date,
                CAST(substr(:today,1,4) AS INTEGER)-CAST(substr(json_extract(p.data,'$.birthDate'),1,4) AS INTEGER) AS age
            FROM horses h LEFT JOIN directory_activity a ON a.role='horse' AND a.id=h.id
            LEFT JOIN horse_profiles p ON p.horse_id=h.id""", {'today':today})
        records = [dict(row) for row in rows]
        totals = scored(archive, today, 'horse')
        for row in records:
            row.update({key: totals.get(row['id'], {}).get(key) for key in SCORES})
    else:
        rows = archive.db.execute(f"""SELECT a.id,a.role,a.name,a.horses,a.entries,{dates},a.fetched_at
            FROM directory_activity a WHERE a.role IN ('driver','trainer')""", {'today':today})
        records = [dict(row) for row in rows]
        totals = {role: scored(archive, today, role) for role in PERSON_ROLES}
        for row in records:
            row.update({key: totals[row['role']].get(row['id'], {}).get(key) for key in SCORES})
        records.extend(dict(row) for row in archive.db.execute("""SELECT party_key AS id,role,label AS name,
            count(*) AS horses,NULL AS entries,NULL AS starts,NULL AS wins,NULL AS rate,NULL AS money,NULL AS last_date,NULL AS next_date,max(p.fetched_at) AS fetched_at
            FROM horse_parties r JOIN horse_profiles p ON p.horse_id=r.horse_id GROUP BY role,party_key,label"""))
    if kind == 'people':
        names = archive.person_names()
        for row in records:
            if row['role'] in ('driver', 'trainer'):
                row['source_name'] = row['name']
                row['name'] = names.resolve(row['id'], row['name'])
    records.sort(key=lambda row:(name_key(row['name']),row.get('role',''),row['id']))
    search = [((row['name'] or '').casefold(), (row.get('source_name') or '').casefold()) for row in records]
    breeds = sorted({row['breed'] for row in records if row.get('breed')})
    result = records, search, breeds
    if archive.browse_cache is not None:
        archive.browse_cache[kind] = (token,result)
    return result


def person_records(archive, today):
    """One row per person: Hippos uses the same ID for someone's driving and training."""
    source = directory_records(archive, 'people', today)
    cached = archive.browse_cache.get('persons') if archive.browse_cache is not None else None
    if cached and cached[0] is source:
        return cached[1]
    people = {}
    for row, terms in zip(*source[:2]):
        # Owners and breeders are name groups, so they never join a person.
        key = row['id'] if row['role'] in PERSON_ROLES else (row['role'], row['id'], row['name'])
        people.setdefault(key, []).append((row, terms))
    merged = []
    for parts in people.values():
        parts.sort(key=lambda part: -(part[0]['entries'] or 0))
        rows = [row for row, _ in parts]
        entries = {row['role']: row for row in rows if row['role'] in PERSON_ROLES}
        # Totals stay per role, since a trainer driving their own horse is one start in both.
        record = {**rows[0], 'roles': [row['role'] for row in rows],
                  'last_date': max((row['last_date'] for row in rows if row['last_date']), default=None),
                  'next_date': min((row['next_date'] for row in rows if row['next_date']), default=None)}
        for role in PERSON_ROLES:
            for total in ('entries', 'horses', *SCORES):
                record[f'{role}_{total}'] = entries[role][total] if role in entries else None
        merged.append((record, tuple('\n'.join(names) for names in zip(*(terms for _, terms in parts)))))
    merged.sort(key=lambda item: (name_key(item[0]['name']), item[0]['role'], item[0]['id']))
    result = [record for record, _ in merged], [terms for _, terms in merged], []
    if archive.browse_cache is not None:
        archive.browse_cache['persons'] = source, result
    return result


def person_roles(archive, identity):
    """Roles a person has in the archive, busiest first, and how often both were the same start."""
    db = archive.db
    roles = [dict(row) for row in db.execute("""SELECT role,entries FROM directory_activity
        WHERE id=? AND role IN ('driver','trainer') ORDER BY entries DESC,role""", (identity,))]
    own = 0
    if len(roles) == 2:
        if packing.enabled(db):
            own = db.execute(f"""SELECT count(*) FROM actors d JOIN runners u ON u.driver=d.id
                JOIN actors t ON t.id=u.trainer WHERE d.identity=? AND t.identity=d.identity
                AND result_known(u.absent,u.placing,u.dq) AND {directory_index.entry_filter(db, 'u.id')}""",
                (identity,)).fetchone()[0]
        else:
            own = db.execute(visible(archive) + f"""SELECT count(*) FROM visible v WHERE result_known
                AND {activity_condition(db, 'driver')} AND {activity_condition(db, 'trainer')}""",
                (identity, identity)).fetchone()[0]
    return {'roles': roles, 'own_starts': own}


def directory(archive, kind, params):
    prepare(archive)
    offset,query,today = options(params)
    role = params.get('role','all')
    activity_filter = params.get('activity','')
    if role not in ('all','driver','trainer','owner','breeder') or activity_filter not in ('','all','past','upcoming'):
        raise ValueError('Invalid directory filter')
    ages = {}
    for key in ('min_age','max_age'):
        if params.get(key):
            ages[key] = int(params[key])
            if not 0 <= ages[key] <= 60:
                raise ValueError('Invalid age')
    columns = ('name','breed','age','gender','entries',*SCORES,'last_date','next_date') if kind=='horses' else ('name','role','horses','entries',*SCORES,'last_date','next_date')
    combined = kind == 'people' and role == 'all'
    if combined:
        columns += tuple(f'{role}_{total}' for role in PERSON_ROLES for total in ('entries',*SCORES))
    sort = params.get('sort','')
    direction = params.get('dir') or 'asc'
    if sort and sort not in columns or direction not in ('asc','desc'):
        raise ValueError('Invalid sort')
    records, search, breeds = person_records(archive,today) if combined else directory_records(archive,kind,today)
    term = query.casefold()
    rows = [row for row, (name, source) in zip(records,search)
            if term in name or term in source] if term else records

    def matches(row):
        if kind=='horses':
            # One breed can have several codes, by the country it comes from.
            if any(params.get(key) and row[key] not in params[key].split(',') for key in ('breed','gender')):
                return False
            if ages and row['age'] is None:
                return False
            if ages and row['age'] is not None and (row['age']<ages.get('min_age',0) or row['age']>ages.get('max_age',60)):
                return False
            return params.get('upcoming')!='1' or row['next_date'] is not None
        return (role=='all' or row['role']==role) and (activity_filter not in ('past','upcoming') or row['last_date' if activity_filter=='past' else 'next_date'] is not None)
    if (ages or params.get('breed') or params.get('gender') or params.get('upcoming') == '1'
            or role != 'all' or activity_filter in ('past','upcoming')):
        rows = [row for row in rows if matches(row)]
    if sort:
        present = [row for row in rows if row[sort] is not None]
        missing = [row for row in rows if row[sort] is None]
        if sort == 'next_date':
            # Many run on the same day. Start with those that have earned the most.
            present.sort(key=lambda row:-(row['money'] or 0))
        present.sort(key=lambda row:name_key(row[sort]) if isinstance(row[sort],str) else row[sort], reverse=direction=='desc')
        rows = present+missing
    total = len(rows)
    offset = min(offset,max(0,(total-1)//30*30))
    result = {'rows':with_starts(archive,kind,rows[offset:offset+30],combined,today),'total':total,'offset':offset,'limit':30}
    if kind=='horses':
        result['breeds'] = breeds
    return result


def described(archive, horses, today):
    """Add what the horse list knows to related horses."""
    wanted = {horse['id'] for horse in horses}
    known = {row['id']: row for row in directory_records(archive, 'horses', today)[0] if row['id'] in wanted}
    return [{**known.get(horse['id'], {}), **horse} for horse in horses]


def with_starts(archive, kind, rows, combined, today):
    """Add the latest five results and the next start to one page of the cached records."""
    def subject(row):
        if kind == 'horses':
            return 'horse', row['id']
        if row['role'] in PERSON_ROLES:
            return 'person' if combined else row['role'], row['id']
        return None

    token = archive.version(), archive.db.total_changes, today
    cached = archive.browse_cache.get('starts') if archive.browse_cache is not None else None
    starts = cached[1] if cached and cached[0] == token else {}
    wanted = {}
    for key in filter(None, map(subject, rows)):
        if key not in starts:
            wanted.setdefault(key[0], []).append(key[1])
    for profile in followed_activity(archive, wanted, today):
        following = next((s for s in profile['upcoming'] if not s['canceled'] and not s['data'].get('absent')), None)
        starts[profile['role'], profile['id']] = {'next': brief(following) if following else None,
                                                  'recent': [brief(s) for s in profile['recent']]}
    if archive.browse_cache is not None:
        archive.browse_cache['starts'] = token, starts
    return [{**row, **starts.get(subject(row), {'next': None, 'recent': []})} for row in rows]


def brief(start):
    return {**{key: start[key] for key in ('date','track','race_number','time','venue')},
            'data': {key: start['data'][key] for key in ('horseName','driverName','distance',
        'placing','absent','disqualifiedCode','shortKilometerTime','kilometerTime') if key in start['data']}}


def activity_condition(db, role):
    return packing.identity(db, role, 'v.') + '=?'


def activity_summary(archive, role, identity, today, names):
    source = visible(archive)
    condition = activity_condition(archive.db, role)
    totals = archive.db.execute("""SELECT entries,horses,results,wins,source_name,fetched_at
        FROM directory_activity WHERE role=? AND id=? AND stats_at=fetched_at""", (role,identity)).fetchone()
    if totals:
        summary = {key:totals[key] for key in ('entries','horses','results','wins')}
        if role == 'horse':
            summary['horses'] = 1
        if packing.enabled(archive.db) and totals['entries'] > 100:
            membership = directory_index.entry_filter(archive.db, 'u.id')
            summary['upcoming'] = archive.db.execute(f"""SELECT count(*)
                FROM fields f CROSS JOIN runners u WHERE f.date>=? AND u.field=f.id
                AND u.{role} IN (SELECT id FROM actors WHERE identity=?) AND {membership}
                AND NOT result_known(u.absent,u.placing,u.dq)""", (today,identity)).fetchone()[0]
        else:
            summary['upcoming'] = archive.db.execute(source + f"""SELECT count(*) FROM visible v
                WHERE {condition} AND date>=? AND NOT result_known""", (identity,today)).fetchone()[0]
    else:
        summary = dict(archive.db.execute(source + f"""SELECT count(*) AS entries,count(DISTINCT horse_id) AS horses,
            coalesce(sum(result_known),0) AS results,coalesce(sum(result_win),0) AS wins,
            coalesce(sum(date>=? AND NOT result_known),0) AS upcoming FROM visible v WHERE {condition}""",
            (today,identity)).fetchone())
    person = None
    if role != 'horse':
        if not summary['entries']:
            raise LookupError('Person not found')
        if totals:
            source_name, fetched_at = totals['source_name'], totals['fetched_at']
        else:
            source_name, fetched_at = archive.db.execute(source + f"""SELECT json_extract(data,'$.{role}Name'),fetched_at
                FROM visible v WHERE {condition} ORDER BY fetched_at DESC,date DESC,track,race_number,program_number
                LIMIT 1""", (identity,)).fetchone()
        person = dict(id=identity,role=role,name=names.resolve(identity,source_name),
                      source_name=source_name,fetched_at=fetched_at)
    return summary, person


def related_horses(archive, params, role, identity, today, offset, query, limit, total):
    """Horses one person has driven or trained, with their starts together.

    Busy people have over ten thousand starts, so this never reads the stored runner records."""
    source = visible(archive) + f""", filtered AS (SELECT v.horse_id AS id,h.name,count(*) AS entries,
        coalesce(sum(result_win),0) AS wins,
        max(CASE WHEN v.date<? OR result_known THEN v.date END) AS last_date,
        min(CASE WHEN v.date>=? AND NOT result_known THEN v.date END) AS next_date
        FROM visible v JOIN horses h ON h.id=v.horse_id
        WHERE {activity_condition(archive.db, role)} AND instr(fold(h.name),?)>0 GROUP BY v.horse_id)"""
    columns = {'name': 'fold(name) COLLATE FINNISH', 'entries': 'entries', 'wins': 'wins',
               'last_date': 'last_date', 'next_date': 'next_date'}
    result = page(archive.db, source, [today, today, identity, query.casefold()],
                  order_by(params, columns, 'fold(name) COLLATE FINNISH,id'), offset, limit, total)
    result['rows'] = described(archive, result['rows'], today)
    return result


def activity(archive, params, limit=30):
    prepare(archive)
    offset, query, today = options(params)
    role, identity = params.get('role', 'horse'), params.get('id', '')
    if not identity or role not in ('horse', 'driver', 'trainer'):
        raise ValueError('Invalid activity identity')
    if role == 'horse' and archive.db.execute('SELECT 1 FROM horses WHERE id=?', (identity,)).fetchone() is None:
        raise LookupError('Horse not found')
    names = archive.person_names(scoped=params.get('sort') not in ('driver','trainer'))
    archive.db.create_function('person_name', 2, names.resolve, deterministic=True)
    summary, person = activity_summary(archive, role, identity, today, names)
    compact = packing.enabled(archive.db)
    source, args = visible(archive, rowids=compact), []
    # Packed storage has the labels at hand. Reading them from every record takes seconds for busy people.
    driver, trainer = (('v.driver_id', 'v.driver_label'), ('v.trainer_id', 'v.trainer_label')) if compact else (
        (packing.identity(archive.db, name, 'v.'), f"json_extract(v.data,'$.{name}Name')") for name in PERSON_ROLES)
    condition = activity_condition(archive.db, role)
    source += f""", scoped AS (SELECT v.*,m.city,m.data AS meeting_data,
        r.data AS race_data,(SELECT name FROM horses WHERE id=v.horse_id) AS horse_name,
        person_name({','.join(driver)}) AS driver_name,person_name({','.join(trainer)}) AS trainer_name,
        json_extract(v.data,'$.distance') AS distance,
        result_known AS has_result,
        (v.date>=? AND NOT result_known) AS upcoming
        FROM visible v JOIN meetings m ON m.date=v.date AND m.track=v.track
        JOIN races r ON r.date=v.date AND r.track=v.track AND r.number=v.race_number WHERE {condition}) """
    args += [today, identity]
    period = params.get('period') or ('upcoming' if summary['upcoming'] else 'history')
    if period not in ('upcoming', 'history', 'horses'):
        raise ValueError('Invalid period')
    total = None if query or params.get('track') or params.get('before') else (
        summary['upcoming'] if period == 'upcoming' else summary['entries']-summary['upcoming'])
    if period == 'horses':
        result = related_horses(archive, params, role, identity, today, offset, query, limit,
                                None if query else summary['horses'])
    else:
        source += ', filtered AS (SELECT * FROM scoped WHERE upcoming=?'
        args.append(int(period == 'upcoming'))
        if query:
            source += ' AND instr(fold(horse_name),?)>0'
            args.append(query.casefold())
        if period == 'upcoming':
            source += ' AND date>=?'
            args.append(today)
        if params.get('before'):
            source += ' AND date<?'
            args.append(api.iso_date(params['before']))
        if params.get('track'):
            source += ' AND track=?'
            args.append(params['track'])
        source += ')'
        columns = {'date': 'date', 'name': 'fold(horse_name) COLLATE FINNISH', 'track': 'fold(city) COLLATE FINNISH',
                   'number': 'number(program_number)', 'distance': 'number(distance)',
                   'driver': "nullif(fold(driver_name),'') COLLATE FINNISH", 'trainer': "nullif(fold(trainer_name),'') COLLATE FINNISH",
                   'placing': 'result_place',
                   'time': 'CASE WHEN has_result THEN number(kilometer_time) END',
                   'prize': 'CASE WHEN has_result THEN number(prize) END'}
        columns['status'] = 'absent'
        default = f"date {'ASC' if period == 'upcoming' else 'DESC'},track,number(race_number),race_number,number(program_number),program_number"
        recent = None
        if compact and total is not None and not params.get('sort') and summary['entries'] > 1000:
            recent = recent_activity(archive.db, role, identity, today, period == 'upcoming')
        result = page(archive.db, source, args, order_by(params, columns, default), offset, limit, total,
                      by_id=compact, recent=recent)
        for row in result['rows']:
            row.pop('entry_id', None)
            packing.public_entry(row)
            for key in ('data', 'meeting_data', 'race_data'):
                row[key] = json.loads(row[key])
            row['data'] = names.entry(row['data'])
    career = scored(archive, today, role).get(identity, {})
    return {**result, 'period': period, 'summary': summary, 'person': person,
            'career': {key: career.get(key) for key in (*SCORES, 'podiums')},
            'photo': archive.photo(role, identity)}


def preview(archive, params):
    identity = params.get('id', '')
    kind = params.get('kind', 'horse')
    if kind in ('owner', 'breeder'):
        result = archive.party(kind, identity)
        result['horses'] = described(archive, result['horses'][:5], options(params)[2])
        return result
    if kind in ('driver', 'trainer'):
        return activity(archive, {**params, 'role': kind}, limit=5)
    if kind != 'horse':
        raise ValueError('Invalid preview')
    result = archive.horse(identity, include_starts=False, include_family=False)
    # Race previews use the already loaded form, and never download whole histories.
    result['activity'] = activity(archive, {**params, 'role': 'horse', 'period': 'history'}, limit=5)
    return result
