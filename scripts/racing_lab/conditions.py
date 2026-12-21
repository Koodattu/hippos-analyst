"""Link archived 24-hour forecasts and conservatively timed earlier results at the same meeting."""

import argparse
import math
from collections import Counter, defaultdict, deque
from datetime import datetime, timezone
from itertools import groupby
from pathlib import Path

from hippos_analyst import experiments, prediction_features as f, race_results, rolling

from .blocks import Blocks
from .dataset import Dataset
from .sport import avg, med, NA, residual

COLUMNS = dict(
    forecast=(
        'temperature precipitation wind freezing rain snow windy temperature_n '
        'temperature_finish temperature_gallop surface_n surface_finish surface_gallop '
        'rain_n rain_finish rain_gallop wind_n wind_finish wind_gallop'
    ).split(),
    meeting=(
        'earlier same_division seconds_change earlier_gallops earlier_front '
        'known_surface heavy winter temperature'
    ).split(),
)


def forecast_values(race, weather):
    stamp = f.scheduled_at(race)
    if not stamp:
        return None
    hour = datetime.fromtimestamp(stamp, timezone.utc).strftime('%Y-%m-%dT%H:00')
    return weather.get((race['trackCode'], hour))


def describe(observations):
    return [
        len(observations),
        (2.5 + sum(row[0] for row in observations)) / (5 + len(observations)),
        (1 + sum(row[1] for row in observations)) / (5 + len(observations)),
    ]


def features(conditions, prior):
    if not conditions:
        return [NA] * len(COLUMNS['forecast'])
    t, p, w = conditions
    rain = p >= 0.2
    return [
        t,
        p,
        w,
        int(t <= 0),
        int(rain),
        int(rain and t <= 0),
        int(w >= 20),
        *describe([v for v in prior if abs(v[2] - t) <= 6]),
        *describe(
            [v for v in prior if v[3] and ('TALVI' in v[3]) == (t <= 0) and ('RASKAS' in v[3]) == rain]
        ),
        *describe([v for v in prior if v[4] and (v[4][1] >= 0.2) == rain]),
        *describe([v for v in prior if v[4] and abs(v[4][2] - w) < 6]),
    ]


def prior_results(group, others):
    r = group['race']
    if not r.get('before', {}).get('same'):
        return []
    cutoff = f.scheduled_at(r) - 300
    return [
        g
        for g in others
        if g['key'] != group['key']
        and g['key'][:2] == group['key'][:2]
        and g['race'].get('result_seen')
        and g['race']['result_seen'] <= cutoff
        and f.scheduled_at(g['race'])
        and f.scheduled_at(g['race']) < cutoff
    ]


def meeting_values(group, previous):
    from .dataset import first_leader

    r = group['race']
    prior = r.get('before', {})
    if not prior.get('same'):
        return [NA] * len(COLUMNS['meeting'])
    matching = [g for g in previous if rolling.division(g['race']) == rolling.division(r)]
    seconds = [residual(g) for g in previous]
    risk = [race_results.galloped(e) for g in previous for e in g['starters']]
    lead = []
    for g in previous:
        front = first_leader(g['race'], g['starters'])
        if front is not None:
            lead.append(race_results.winner(g['starters'][front]))
    surface = prior.get('condition')
    return [
        len(previous),
        len(matching),
        med([s for s in seconds if math.isfinite(s)]),
        avg(risk),
        avg(lead),
        int(bool(surface)),
        int('RASKAS' in surface) if surface else NA,
        int('TALVI' in surface) if surface else NA,
        f.number(prior.get('temperature'), NA),
    ]


def build(data, source, locations):
    weather = {}
    for location in locations:
        weather.update(experiments.forecasts(location))
    sink = Blocks(data, COLUMNS)
    stats = defaultdict(Counter)
    info = defaultdict(lambda: deque(maxlen=80))
    for iso, batch in groupby(data.aligned(source), lambda g: g['key'][0]):
        groups = list(batch)
        updates = []
        for g in groups:
            r = g['race']
            conditions = forecast_values(r, weather)
            previous = prior_results(g, groups)
            meeting = meeting_values(g, previous)
            stats[iso[:4]].update(
                races=1,
                weather=int(bool(conditions)),
                prior=int(bool(previous)),
                two=int(len(previous) > 1),
                prior_matching=int(bool(meeting[1] and previous)),
            )
            for e in g['starters']:
                key = rolling.division(r), e['horseId']
                sink.append('forecast', features(conditions, info[key]))
                sink.append('meeting', meeting)
                n = len(g['starters'])
                place = race_results.outcome(e)['place'] or n
                updates.append(
                    (
                        key,
                        (
                            (n - place) / (n - 1),
                            int(race_results.galloped(e)),
                            f.number(r.get('temperature'), NA),
                            r['trackCondition'],
                            conditions,
                        ),
                    )
                )
        for key, row in updates:
            info[key].append(row)
    sink.save()
    for year, result in sorted(stats.items()):
        if year >= '2024':
            print(year, dict(result))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('folder', type=Path)
    parser.add_argument('locations', nargs='+', type=Path)
    args = parser.parse_args()
    build(Dataset(args.folder), args.source, args.locations)
