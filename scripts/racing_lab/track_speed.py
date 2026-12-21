"""Can we recover a horse's normal pace by adjusting its PAST starts for track conditions?"""

import argparse
import json
from pathlib import Path

import numpy as np

from .blocks import Blocks
from .dataset import Dataset
from .weather_analysis import read_audit

TIMES = (
    'count last best mean mean_three expected fastest gap_mean gap_best '
    'field_advantage vs_fastest prior_correction typical_correction'
).split()


def adjusted(months, x, sums, counts, eligible, regularization=40):
    """Learn a track-speed index on preceding months. Never estimate from a future period."""
    n = len(x)
    predictors = np.column_stack((x, np.ones(n)))
    adjustment = np.zeros(n)
    edges = np.r_[0, np.flatnonzero(months[:-1] != months[1:]) + 1, n]
    for group in np.unique(eligible):
        if group < 0:
            continue
        eye = np.eye(predictors.shape[1])
        gram = regularization * eye
        target = np.zeros(len(gram))
        for a, b in zip(edges, edges[1:]):
            rows = np.flatnonzero(eligible[a:b] == group) + a
            if len(rows):
                beta = np.linalg.solve(gram, target)
                # Center at the reference conditions, leave out the group's intercept.
                adjustment[rows] = (x[rows] @ beta[:-1]).clip(-4, 6)
                design = predictors[rows]
                gram += design.T @ (design * counts[rows, None])
                target += design.T @ sums[rows]
    return adjustment


def factors(w, prefix, paired=None):
    cold = np.nan_to_num((12 - w[prefix + '_t']) / 10).clip(-2.0, 4.0)
    rain = np.nan_to_num(w[prefix + '_r']).clip(0, 3)
    wind = np.nan_to_num((w[prefix + '_w'] - 10) / 10).clip(-1.0, 3.0)
    soak = np.nan_to_num(w[prefix + '_6h']).clip(0, 6) / 2
    thaw = np.nan_to_num(w[prefix + '_thaw'])
    all_x = np.column_stack((cold, cold.clip(0) ** 2, rain, rain > 0.1, wind, soak, thaw))
    if paired is not None:
        all_x[~paired] = 0.0
    return all_x


def historical_times(data, km, shift):
    """Access historical speed and measured weather only via checks on the previous-start indices."""
    starts, ids = data.starts[:-1], data.ids
    previous = data.load('history')[:, -8:]
    day = data.load('sequence')[:, 0]
    distance = data.base[:, 1]
    ratio = distance / (distance - data.base[:, 2]).clip(500)
    corrected = km - shift[ids]
    table = np.empty((len(km), len(TIMES)), dtype='f')
    for offset in range(0, len(ids), 50000):
        section = slice(offset, offset + 50000)
        ix = previous[section]
        valid = (ix >= 0) & np.isfinite(km[ix])
        if (valid & (day[ix] >= day[section, None])).any():
            raise ValueError('Current-day exposure in horse history')
        count = valid.sum(axis=1)
        recent = valid & (np.cumsum(valid[:, ::-1], axis=1)[:, ::-1] <= 3)
        latest = np.maximum.reduce(np.where(valid, ix, -1), axis=1)
        avg = np.where(valid, corrected[ix], 0.0).sum(axis=1) / count.clip(1)
        mean3 = np.where(recent, corrected[ix], 0.0).sum(axis=1) / count.clip(1, 3)
        best = np.where(valid, corrected[ix], np.inf).min(axis=1)
        runner = ratio[section]
        delta = np.where(valid, shift[ids[ix]], 0.0).sum(axis=1) / count.clip(1)
        rows = np.column_stack(
            (
                count,
                corrected[latest],
                best,
                avg,
                mean3,
                mean3 * runner,
                best * runner,
                mean3 - avg,
                best - mean3,
                np.zeros(len(count)),
                np.zeros(len(count)),
                shift[ids[latest]],
                delta,
            )
        )
        rows[count == 0, 1:] = np.nan
        table[section] = rows
    pace = table[:, 5]
    known = np.isfinite(pace)
    field = np.add.reduceat(np.nan_to_num(pace), starts) / np.add.reduceat(known, starts).clip(1)
    table[:, 9] = pace - field[ids]
    table[:, 10] = pace - np.fmin.reduceat(pace, starts)[ids]
    return table


def estimate(data, w, *, meeting_only=False):
    """Faster and slower days measured relative to each runner's own comparable pace."""
    months = np.asarray(data.days, dtype='U7')
    starts, ids = data.starts[:-1], data.ids
    x = data.base
    division = np.where((x[starts, 5] == 0) & (x[starts, 6] < 3), x[starts, 6], -1)
    km = data.load('sequence')[:, 7].astype('d')
    clean = np.isfinite(km) & (data.label('gallop') == 0) & (division[ids] >= 0)
    ok = clean & (x[:, 16] > 0) & (x[:, 17] >= 2)
    gap = (km - x[:, 16]).clip(-5.0, 6.0)
    sums, weights = np.add.reduceat(np.where(ok, gap, 0), starts), np.add.reduceat(ok, starts)
    # This day's other races are used only when reviewing the day later.
    sites = np.unique([str(r['key'][:2]) for r in data.races], return_inverse=True)[1]
    others = (np.bincount(sites, weights=sums)[sites] - sums) / (
        np.bincount(sites, weights=weights)[sites] - weights + 8
    )
    heavy, winter = np.nan_to_num(w['heavy']), np.nan_to_num(w['winter'])
    t = np.nan_to_num((12 - w['track_t']) / 10).clip(-2, 4)
    track = np.column_stack((heavy, winter, t, t.clip(0) ** 2, heavy * winter))
    meeting = np.column_stack((track, others))
    if meeting_only:
        shift = adjusted(months, meeting, sums, weights, division)
        return np.where(clean, km, np.nan), [('meeting', shift)]
    gauge = factors(w, 'measured')
    paired = np.isfinite(w['forecast_t']) & np.isfinite(w['measured_km'])
    options = dict(
        going=track,
        meeting=meeting,
        station=gauge,
        combined=np.column_stack((track, others, gauge)),
        past_forecast=factors(w, 'forecast', paired),
        past_station=factors(w, 'measured', paired),
    )

    def shifts():
        yield 'raw', np.zeros(len(starts))
        for name, features in options.items():
            yield name, adjusted(months, features, sums, weights, division)

    return np.where(clean, km, np.nan), shifts()


def meeting_weather(data, source):
    """Rebuild the selected time adjustment from Hippos alone. Hide open cards."""
    from .observations import track_conditions

    records = [
        track_conditions(group['race']) if not group.get('unlabelled') else (np.nan,) * 3
        for group in data.aligned(source)
    ]
    return dict(zip(('track_t', 'heavy', 'winter'), np.asarray(records).T, strict=True))


def run(data, w, output, *, meeting_only=False):
    preview = len(data.races) - len(w['heavy'])
    if preview:
        if not data.info.get('captured') or data.cut(data.info['before']) != len(w['heavy']):
            raise ValueError('Speed and weather data are not aligned')
        w = {k: np.pad(v, (0, preview), constant_values=np.nan) for k, v in w.items()}
    km, estimates = estimate(data, w, meeting_only=meeting_only)
    recent = np.asarray(data.days) >= '2025'
    groups = {}
    for name, shift in estimates:
        table = historical_times(data, km, shift)
        target = data if name in ('raw', 'going', 'meeting') else output
        key = 'time_' + name
        if not (target.folder / (key + '.npy')).exists():
            sink = Blocks(target, {key: TIMES})
            sink.values[key].frombytes(table.tobytes())
            sink.save()
        elif not np.array_equal(target.load(key), table, equal_nan=True):
            raise ValueError(f'Stale {key} features. Keep the prior run and choose a new output directory.')
        # Descriptive only. Historical replay family ranking is evaluated separately.
        good = np.isfinite(km) & (table[:, 0] >= 3) & recent[data.ids]
        groups[name] = {}
        for label, mask in [
            ('all', good),
            ('heavy', good & (w['heavy'][data.ids] == 1)),
            ('recovery', good & (w['heavy'][data.ids] == 0) & (table[:, 11] > 0.8)),
        ]:
            if mask.any():
                delta = (km - table[:, 4])[mask]
                groups[name][label] = dict(
                    n=int(mask.sum()), mae=float(np.abs(delta).mean()), mean=float(delta.mean())
                )
    return groups


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--alternate', type=Path)
    parser.add_argument('--preview', type=Path)
    parser.add_argument(
        '--meeting-only',
        type=Path,
        metavar='SOURCE',
        help='Rebuild only time_meeting from the local racing archive',
    )
    parser.add_argument(
        '--weather-output',
        type=Path,
        help='Keep results using an alternative observation history in a fresh directory',
    )
    args = parser.parse_args()
    data = Dataset(args.preview or args.folder)
    output = Dataset(args.folder)
    if args.alternate:
        output.folder = args.alternate / 'blocks'
    if args.meeting_only and (args.alternate or args.preview or args.weather_output):
        parser.error('Meeting-only mode uses just the aligned raw archive and the specified matrix')
    weather = meeting_weather(data, args.meeting_only) if args.meeting_only else read_audit(output)
    target = data if args.preview else output
    if args.weather_output:
        from copy import copy

        target = copy(target)
        target.folder = args.weather_output
        target.folder.mkdir(parents=True)
    results = run(data, weather, target, meeting_only=bool(args.meeting_only))
    with args.output.open('x') as out:
        json.dump(results, out, indent=2, allow_nan=False)
    print({k: v.get('all') for k, v in results.items()})
