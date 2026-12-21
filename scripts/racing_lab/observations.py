"""Compare archived forecasts with actual conditions. Only earlier days enter horse histories."""

import argparse
import gzip
import json
import math
from collections import defaultdict, deque
from datetime import datetime, timezone
from itertools import groupby
from pathlib import Path

import numpy as np

from hippos_analyst import experiments, prediction_features as f, race_results, rolling
from .blocks import Blocks
from .dataset import Dataset
from .sport import coordinate, trip, NA
from .stations import MAX_DISTANCE

LEVELS = ('temperature', 'wet', 'wind', 'similar')
STATS = ('n', 'performance', 'win', 'gallop', 'dq', 'vs_normal')
CONDITIONAL = [f'{level}_{stat}' for level in LEVELS for stat in STATS]
CURRENT = ['t', 'rain', 'wind', 'cold', 'wet', 'windy']
COLUMNS = dict(
    predicted=CURRENT,
    expected_history=CONDITIONAL,
    measured_history=CONDITIONAL,
    equal_history=CONDITIONAL,
    expected_matched=CONDITIONAL,
    track_history=[f'{s}_{k}' for s in ('temp', 'going', 'cold', 'heavy') for k in STATS],
    previous_rain=[
        f'{s}_{k}'
        for s in ('forecast_6h', 'gauge_6h', 'forecast_thaw', 'gauge_thaw', 'heavy_6h')
        for k in STATS
    ],
    nowcast=CURRENT + CONDITIONAL,
    surprise=[f'{s}_{k}' for s in ('rain_missed', 'unexpected_cold', 'unexpected_wind') for k in STATS],
)
AUDIT = (
    'forecast_t forecast_r forecast_w actual_t actual_r actual_w distance_km exact_slot '
    'use_actual_time track_t heavy winter measured_t measured_r measured_w measured_km '
    'lag_t lag_r lag_w temp_km rain_km wind_km forecast_6h actual_6h measured_6h '
    'forecast_thaw actual_thaw measured_thaw'
).split()


def utc_end(stamp):
    """UTC hour ending at or just after a start, for the preceding hour of precipitation."""
    return math.ceil(stamp / 3600) * 3600 if stamp else None


def slots(race):
    planned = f.scheduled_at(race)
    actual = f.scheduled_at(dict(race, plannedTime=race.get('actualTime') or 'invalid'))
    if actual and planned and abs(actual - planned) > 7200:
        actual = None
    if not planned and race.get('actualTime') in ('00:00', '00:00:00'):
        actual = None
    # The earlier station reading is diagnostic, as actual publication time is unavailable.
    lag = math.floor((planned - 7200) / 3600) * 3600 if planned else None
    return utc_end(planned), utc_end(actual or planned), bool(actual), lag


class Stations:
    def __init__(self, folder, month):
        self.by_hour = defaultdict(dict)
        self.sites = {}
        self.distance = {}
        files = sorted(folder.glob('hourly-' + month + '-*.json.gz'))
        if not files:
            raise ValueError(f'No cached FMI observations for {month}')
        for file in files:
            with gzip.open(file) as src:
                values = json.load(src)
            self.sites.update({int(k): ll for k, ll in values['stations'].items()})
            for code, stamp, t, p, w, _ in values['rows']:
                self.by_hour[stamp][code] = (
                    t if t is not None and -60 <= t <= 45 else NA,
                    max(0.0, p) if p is not None and -1 <= p <= 150 else NA,
                    3.6 * w if w is not None and 0 <= w <= 75 else NA,
                )

    def closest(self, xy, stamp):
        # A nearby rain gauge and an anemometer often belong to different stations.
        # Match each quantity independently, with its own maximum distance.
        distances = [NA] * 3
        result = [NA] * 3
        if not xy or stamp not in self.by_hour:
            return None, distances
        if xy not in self.distance:
            self.distance[xy] = sorted((trip(xy, ll), k) for k, ll in self.sites.items())
        observations = self.by_hour[stamp]
        for distance, code in self.distance[xy]:
            if distance > MAX_DISTANCE:
                break
            if code in observations:
                for i, v in enumerate(observations[code]):
                    if not math.isfinite(result[i]) and math.isfinite(v):
                        result[i], distances[i] = v, distance
            if all(map(math.isfinite, result)):
                break
        return (result if any(map(math.isfinite, result)) else None), distances


def values(row):
    return row or [NA] * 3


def current(weather):
    if not weather:
        return [NA] * len(CURRENT)
    t, r, w = weather
    return [t, r, w, int(t <= 0), int(r >= 0.2), int(w >= 20)]


def rate(form, events):
    # Compare against this horse's usual performance, smoothing sparse subsets toward it.
    if not form:
        return [0] + [NA] * 5
    strength = sum(row[0] for row in form) / len(form)
    n = len(events)
    estimate = (strength * 6 + sum(row[0] for row in events)) / (6 + n)
    return [
        n,
        estimate,
        (1 + sum(row[1] for row in events)) / (10 + n),
        (2 + sum(row[2] for row in events)) / (10 + n),
        (1 + sum(row[3] for row in events)) / (10 + n),
        estimate - strength,
    ]


def match(form, weather, selector, both=False):
    if not weather:
        return [NA] * len(CONDITIONAL)
    t, p, w = weather
    observed = [
        v for v in form if v[selector] and (not both or (v[4] and v[5] and all(map(math.isfinite, v[5]))))
    ]
    same_temp = [v for v in observed if abs(v[selector][0] - t) <= 5]
    same_rain = [
        v for v in observed if math.isfinite(v[selector][1]) and (v[selector][1] >= 0.2) == (p >= 0.2)
    ]
    same_wind = [v for v in observed if abs(v[selector][2] - w) < 6]
    same_all = [
        v
        for v in same_temp
        if math.isfinite(v[selector][1])
        and (v[selector][1] >= 0.2) == (p >= 0.2)
        and abs(v[selector][2] - w) < 8
    ]
    return [item for events in [same_temp, same_rain, same_wind, same_all] for item in rate(form, events)]


def historical(form, forecast, earlier):
    tracks = [v for v in form if v[7]]
    if forecast:
        temp = rate(form, [v for v in form if abs(v[6] - forecast[0]) <= 5])
        going = rate(
            form,
            [
                v
                for v in tracks
                if ('TALVI' in v[7]) == (forecast[0] <= 0) and ('RASKAS' in v[7]) == (forecast[1] >= 0.2)
            ],
        )
    else:
        temp = going = [NA] * len(STATS)
    paired = [v for v in form if v[4] and v[5] and all(map(math.isfinite, v[5]))]
    return dict(
        predicted=current(forecast),
        expected_history=match(form, forecast, 4),
        measured_history=match(form, forecast, 5),
        equal_history=match(form, forecast, 5, True),
        expected_matched=match(form, forecast, 4, True),
        track_history=temp
        + going
        + rate(form, [v for v in tracks if 'TALVI' in v[7]])
        + rate(form, [v for v in tracks if 'RASKAS' in v[7]]),
        nowcast=current(earlier) + match(form, earlier, 5),
        surprise=(
            rate(form, [v for v in paired if (v[4][1] >= 0.2) != (v[5][1] >= 0.2)])
            + rate(form, [v for v in paired if v[5][0] - v[4][0] <= -3])
            + rate(form, [v for v in paired if v[5][2] - v[4][2] >= 8])
        ),
    )


def track_conditions(race):
    """Meeting conditions are only available when reviewing earlier starts."""
    going = race.get('trackCondition')
    return (
        f.number(race.get('temperature'), NA),
        int('RASKAS' in going) if going else NA,
        int('TALVI' in going) if going else NA,
    )


def six_hours(hour, lookup):
    """Total precipitation and whether hourly temperatures crossed zero. Require a complete window."""
    if not hour:
        return NA, NA
    hours = [values(lookup(hour - i * 3600)) for i in range(6)]
    rainfall = sum(row[1] for row in hours)
    temps = [row[0] for row in hours]
    return rainfall, int(min(temps) <= 0 < max(temps)) if all(map(math.isfinite, temps)) else NA


def condition_history(form, rain, thaw):
    # Keep identical measurement availability for both arms. Never use the target's actual weather.
    paired = [v for v in form if all(map(math.isfinite, v[8:12]))]
    if not math.isfinite(rain) or not math.isfinite(thaw):
        return [NA] * len(COLUMNS['previous_rain'])
    match = [rate(form, [v for v in paired if (v[j] >= 1) == (rain >= 1)]) for j in (8, 9)]
    match.extend(rate(form, [v for v in paired if v[j] == thaw]) for j in (10, 11))
    match.append(rate(form, [v for v in form if v[7] and ('RASKAS' in v[7]) == (rain >= 1)]))
    return [x for level in match for x in level]


def build(data, source, station_dir, locations, observed_since=''):
    forecasts = {}
    for location in locations:
        forecasts.update(experiments.forecasts(location))
    sink = Blocks(data, COLUMNS)
    records = defaultdict(lambda: deque(maxlen=80))
    active = None
    diagnostics = []
    for day, batch in groupby(data.aligned(source), lambda g: g['key'][0]):
        month = day[:7]
        groups = list(batch)
        if active != month:
            stations = Stations(station_dir, month) if month >= observed_since else None
            active = month
            if month.endswith('-01'):
                print(month, flush=True)
        pending = []
        for g in groups:
            r = g['race']
            coords = coordinate(r)
            slot, happened, known, lag = slots(r)

            def forecast(stamp):
                if stamp:
                    key = datetime.fromtimestamp(stamp, timezone.utc).strftime('%Y-%m-%dT%H:00')
                    return forecasts.get((g['key'][1], key))

            def measured(stamp):
                return stations.closest(coords, stamp) if stations else (None, [NA] * 3)

            predicted = forecast(slot)
            at_plan, dist = measured(slot)
            actual, km = measured(happened)
            earlier, _ = measured(lag)
            rain, thaw = six_hours(slot, forecast)
            at_rain, at_thaw = six_hours(slot, lambda stamp: measured(stamp)[0])
            real_rain, real_thaw = six_hours(happened, lambda stamp: measured(stamp)[0])
            if earlier and not all(map(math.isfinite, earlier)):
                earlier = None
            t, heavy, winter = track_conditions(r)
            going = r.get('trackCondition')
            diagnostics.append(
                [
                    *values(predicted),
                    *values(at_plan),
                    max(dist) if all(map(math.isfinite, dist)) else NA,
                    int(known and slot == happened),
                    int(known),
                    t,
                    heavy,
                    winter,
                    *values(actual),
                    max(km) if all(map(math.isfinite, km)) else NA,
                    *values(earlier),
                    *dist,
                    rain,
                    at_rain,
                    real_rain,
                    thaw,
                    at_thaw,
                    real_thaw,
                ]
            )
            for e in g['starters']:
                log = records[rolling.division(r), e['horseId']]
                for name, row in historical(log, predicted, earlier).items():
                    sink.append(name, row)
                sink.append('previous_rain', condition_history(log, rain, thaw))
                if g.get('unlabelled'):
                    continue
                event = race_results.outcome(e)
                n = len(g['starters'])
                pending.append(
                    (
                        log,
                        (
                            (n - (event['place'] or n)) / (n - 1),
                            int(event['place'] == 1),
                            int(race_results.galloped(e)),
                            int(event['kind'] == 'disqualified'),
                            predicted,
                            actual,
                            t,
                            going,
                            rain,
                            real_rain,
                            thaw,
                            real_thaw,
                        ),
                    )
                )
        for history, record in pending:
            history.append(record)
    if len(diagnostics) != len(data.races):
        raise ValueError('Missing weather rows')
    # Separate from starter feature blocks. Never expose realized conditions to training inputs.
    with (data.folder.parent / 'weather-audit.npz').open('xb') as file:
        np.savez_compressed(
            file, data=np.asarray(diagnostics), columns=np.array(AUDIT), source=data.info['source']
        )
    sink.save()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('folder', type=Path)
    parser.add_argument('stations', type=Path)
    parser.add_argument('locations', nargs='+', type=Path)
    parser.add_argument(
        '--observed-since', default='', help='Optional month YYYY-MM for a short-history control'
    )
    parser.add_argument('--alternate', type=Path, help='Separate empty directory for a short-history control')
    args = parser.parse_args()
    dataset = Dataset(args.folder)
    if args.observed_since and not args.alternate:
        parser.error('Write a shortened history to a separate directory')
    if args.alternate:
        dataset.folder = args.alternate / 'blocks'
        dataset.folder.mkdir(parents=True)
    build(dataset, args.source, args.stations, args.locations, args.observed_since)
