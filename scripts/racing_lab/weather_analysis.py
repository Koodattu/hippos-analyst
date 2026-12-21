"""Aggregate forecast errors and compare the same horses across recorded conditions."""

import json
from pathlib import Path

import numpy as np


def read_audit(data):
    with np.load(data.folder.parent / 'weather-audit.npz', allow_pickle=False) as archive:
        if archive['source'] != data.info['source'] or len(archive['data']) != len(data.races):
            raise ValueError('Observation file does not match the cohort')
        return dict(zip(archive['columns'].tolist(), archive['data'].T, strict=True))


def accuracy(w, dates):
    """Match the same scheduled UTC hour for both products. Missing stations never count as dry."""
    result = {}
    for key in ('t', 'r', 'w'):
        prediction, observed = w['forecast_' + key], w['actual_' + key]
        distance = w[{'t': 'temp_km', 'r': 'rain_km', 'w': 'wind_km'}[key]]
        valid = np.isfinite(prediction) & np.isfinite(observed) & dates
        for subgroup, subset in [
            ('all', valid),
            ('near', valid & (distance <= 15)),
            ('confirmed', valid & (w['exact_slot'] == 1)),
        ]:
            if not subset.any():
                continue
            delta = prediction[subset] - observed[subset]
            row = dict(
                n=int(subset.sum()),
                km=float(np.median(distance[subset])),
                mae=float(np.abs(delta).mean()),
                bias=float(delta.mean()),
                p90=float(np.quantile(np.abs(delta), 0.90)),
            )
            if key == 'r':
                for label, a, b in [
                    ('dry', False, False),
                    ('miss', False, True),
                    ('false_alarm', True, False),
                    ('wet', True, True),
                ]:
                    row[label] = int((subset & ((prediction >= 0.2) == a) & ((observed >= 0.2) == b)).sum())
            result[key + '_' + subgroup] = row
    return result


def surface(w, days):
    """Association between track reports and independent rain readings or forecasts."""
    known = np.isfinite(w['heavy']) & days
    result = {}
    for key, level in (
        ('forecast_r', 0.2),
        ('actual_r', 0.2),
        ('measured_r', 0.2),
        ('forecast_6h', 1.0),
        ('actual_6h', 1.0),
        ('measured_6h', 1.0),
        ('forecast_thaw', 0.5),
        ('measured_thaw', 0.5),
    ):
        values = w[key]
        available = known & np.isfinite(values)
        row = {}
        for flag, mask in [('yes', available & (values >= level)), ('no', available & (values < level))]:
            if mask.any():
                row[flag] = dict(n=int(mask.sum()), heavy=float(w['heavy'][mask].mean()))
        result[key] = row
    return result


def same_horses(data, w):
    """Weight each horse and discipline equally after requiring three starts on both sides."""
    identities = data.load('entities')[:, 2]
    base = data.base
    km = data.load('sequence')[:, 7]
    comparable = base[:, 16]
    eligible = (base[:, 5] == 0) & (base[:, 6] < 3)
    result = {}
    for key, actual, left, right in [
        ('wet', w['measured_r'], lambda x: x >= 0.2, lambda x: x < 0.2),
        ('soaked', w['measured_6h'], lambda x: x >= 1.0, lambda x: x < 1.0),
        ('thaw', w['measured_thaw'], lambda x: x == 1, lambda x: x == 0),
        ('cold', w['measured_t'], lambda x: x <= 0, lambda x: x >= 10),
        ('wind', w['measured_w'], lambda x: x >= 20, lambda x: x < 10),
        ('heavy', w['heavy'], lambda x: x == 1, lambda x: x == 0),
        ('winter', w['winter'], lambda x: x == 1, lambda x: x == 0),
    ]:
        row = {}
        for label, target, extra in [
            ('time', km - comparable, (comparable > 0) & np.isfinite(km) & (data.label('gallop') == 0)),
            ('gallop', data.label('gallop'), True),
            ('dq', data.label('dq'), True),
            ('hit', data.label('win'), True),
        ]:
            measures = []
            for side in [left, right]:
                mask = eligible & extra & side(actual)[data.ids]
                counts = np.bincount(identities[mask], minlength=int(identities.max()) + 1)
                total = np.bincount(identities[mask], target[mask], minlength=len(counts))
                measures.append((counts, total / counts.clip(1)))
            (a, x), (b, y) = measures
            keep = (a >= 3) & (b >= 3)
            keep[0] = False
            if keep.any():
                row[label] = dict(
                    n=int(keep.sum()),
                    starts=int(a[keep].sum() + b[keep].sum()),
                    exposed=float(x[keep].mean()),
                    other=float(y[keep].mean()),
                    delta=float((x - y)[keep].mean()),
                )
        result[key] = row
    return result


def diagnostics(data, w=None):
    if w is None:
        w = read_audit(data)
    valid = np.array(data.days) >= '2025'
    result = dict(recent=accuracy(w, valid), surface=surface(w, valid), years={}, horses=same_horses(data, w))
    for year in sorted(set(day[:4] for day in data.days)):
        select = np.array(data.days, dtype='U4') == year
        result['years'][year] = dict(
            n=int(select.sum()),
            reported=int((select & np.isfinite(w['track_t'])).sum()),
            recorded=int((select & (w['use_actual_time'] == 1)).sum()),
            actual=int((select & np.isfinite(w['measured_km'])).sum()),
            temp=int((select & np.isfinite(w['measured_t'])).sum()),
            precip=int((select & np.isfinite(w['measured_r'])).sum()),
            wind=int((select & np.isfinite(w['measured_w'])).sum()),
            forecast=int((select & np.isfinite(w['forecast_t'])).sum()),
            both=int((select & np.isfinite(w['distance_km']) & np.isfinite(w['forecast_t'])).sum()),
        )
    mask = np.isfinite(w['track_t']) & np.isfinite(w['measured_t'])
    result['temperature'] = dict(
        n=int(mask.sum()), mae=float(np.abs(w['track_t'][mask] - w['measured_t'][mask]).mean())
    )
    return result


def surprises(period, scores, w):
    r = w['actual_r'][period.first : period.last]
    p = w['forecast_r'][period.first : period.last]
    heavy = w['heavy'][period.first : period.last]
    models = {k: period.evaluate(v) for k, v in scores.items()}
    result = {}
    for label, a, b in [
        ('dry', False, False),
        ('miss', False, True),
        ('false_alarm', True, False),
        ('wet', True, True),
    ]:
        subset = np.isfinite(p) & np.isfinite(r) & ((p >= 0.2) == a) & ((r >= 0.2) == b)
        if not subset.any():
            continue
        direct = subset & np.isfinite(heavy)
        row = dict(
            n=int(subset.sum()),
            gallop=float(period.label('gallop')[subset[period.ids]].mean()),
            heavy=float(heavy[direct].mean()) if direct.any() else None,
        )
        for key, m in models.items():
            row[key] = dict(
                hit=float(m['hit'][subset].mean()),
                loss=float(m['loss'][subset].mean()),
                estimated=float(m['confidence'][subset].mean()),
            )
        result[label] = row
    return result


if __name__ == '__main__':
    import argparse
    from .dataset import Dataset

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--alternate', type=Path)
    args = parser.parse_args()
    data = Dataset(args.folder)
    if args.alternate:
        folder = data.folder
        data.folder = args.alternate / 'blocks'
        weather = read_audit(data)
        data.folder = folder
    else:
        weather = read_audit(data)
    report = diagnostics(data, weather)
    with args.output.open('x') as out:
        json.dump(report, out, allow_nan=False, indent=2)
    print(report['recent'])
    print({k: v.get('time') for k, v in report['horses'].items()})
