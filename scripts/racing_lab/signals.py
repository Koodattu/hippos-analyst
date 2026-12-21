"""Paired experiments on sparse subsets. Keep retrospective coverage out of the main model."""

import argparse
import json
from pathlib import Path

import numpy as np
from scipy.optimize import minimize
from scipy.special import expit

from . import comparisons as compare, feedback
from .dataset import Dataset
from .models import softmax
from .probes import standardize
from .scoring import Period, paired_interval, race_metrics, rank_fit, summarize


def binary_fit(y, x, penalty=0.001, offset=0.0):
    """Calibrate or correct incident logits on earlier dates."""

    def value(weights):
        z = offset + x @ weights
        loss = np.mean(np.logaddexp(0.0, z) - y * z)
        return loss + penalty * (weights @ weights) / 2, x.T @ (expit(z) - y) / len(y) + penalty * weights

    fit = minimize(value, np.zeros(x.shape[1]), method='L-BFGS-B', jac=True)
    if not fit.success:
        raise RuntimeError(fit.message)
    return fit.x


class Evidence:
    """Every correction is fit against forward predictions, never training residuals."""

    def __init__(self, data):
        self.data = data
        start = feedback.warmup(data)
        self.p = Period(data, start, data.info['before'])

        def read(name=None):
            return feedback.fold_series(
                data, data.folder.parent / 'walk', 'teacher', name, through=data.info['before']
            )

        self.raw = read()
        self.gait = read('gallop')
        self.dq = read('dq')
        self.lead = softmax(read('lead'), self.p.sizes)

    def load(self, name):
        return self.data.load(name)[self.p.rows]

    def interaction(self, context):
        # A field-wide temperature or surface alone cannot change the within-field order.
        z = self.raw - np.repeat(np.add.reduceat(self.raw, self.p.starts) / self.p.sizes, self.p.sizes)
        return np.column_stack([context * v[:, None] for v in (z, expit(self.gait), self.lead)])

    def test(self, train, test, blocks, runners=None, penalty=0.08, risks=False):
        """For the pedigree sensitivity only, allow a competition among known profiles."""
        p = self.p
        if not train.any() or not test.any() or max(p.days[train].tolist()) >= min(p.days[test].tolist()):
            raise ValueError('Expected disjoint dates')
        kept = np.ones(len(p.winner), bool) if runners is None else runners
        counts = np.add.reduceat(kept, p.starts)
        valid = kept[p.winner] & (counts >= 2)
        a, b = train & valid, test & valid
        i, j = kept & a[p.ids], kept & b[p.ids]
        if not a.any() or not b.any():
            raise ValueError('Empty eligible cohort')
        days = p.days[b]
        target = p.winner
        temper = rank_fit(self.raw[i], target[i], counts[a])[0]
        z0, z1 = temper * self.raw[i], temper * self.raw[j]

        def metrics(z):
            return race_metrics(softmax(z, counts[b]), counts[b], target[j])

        def summarize_change(m, ref):
            return dict(
                **summarize(m),
                wins=float(m['hit'].sum()),
                delta={k: paired_interval(days, m[k] - ref[k], n=2000) for k in ('hit', 'loss')},
            )

        ref = metrics(z1)
        result = dict(
            training=int(a.sum()),
            n=int(b.sum()),
            runners=int(j.sum()),
            days=len(np.unique(days)),
            baseline=summarize(ref),
            tests={},
        )
        outcomes = {}
        if risks:
            for name, logits in [('gallop', self.gait), ('dq', self.dq)]:
                x = np.column_stack((logits, np.ones(len(logits))))
                y = p.label(name)
                param = binary_fit(y[i], x[i], penalty=0.0001)
                before, after = x[i] @ param, x[j] @ param
                outcomes[name] = y, before, after
                result[name] = compare.binary(y[j], expit(after))
        n = int(i.sum())
        results = {}
        for name, values in blocks.items():
            design = standardize(np.vstack((values[i], values[j])), n)
            if not design.shape[1]:
                result['tests'][name] = None
                continue
            coef = rank_fit(design[:n], target[i], counts[a], offset=z0, penalty=penalty, signed=True)
            results[name] = metrics(z1 + design[n:] @ coef)
            out = summarize_change(results[name], ref)
            for label, (y, before, after) in outcomes.items():
                w = binary_fit(y[i], design[:n], penalty=penalty * 0.2, offset=before)
                out[label] = compare.binary(y[j], expit(after + design[n:] @ w))
            result['tests'][name] = out
        result['head_to_head'] = {}
        for left, right in [
            ('equal_history', 'expected_matched'),
            ('rain_measured', 'rain_forecast'),
            ('actual', 'expected'),
            ('time_past_station', 'time_past_forecast'),
            *[(key, 'time_raw') for key in results if key.startswith('time_') and key != 'time_raw'],
        ]:
            if left in results and right in results:
                result['head_to_head'][left + '_' + right] = summarize_change(results[left], results[right])[
                    'delta'
                ]
        return result

    def relatives(self):
        p = self.p
        available = self.load('profile_mask')[:, 0] == 1
        all_known = np.add.reduceat(available, p.starts) == p.sizes
        age = self.load('age')
        start = p.days >= '2013'
        train, test = start & (p.days < '2025'), p.days >= '2025'
        family = self.load('family')
        kin = self.load('offspring')
        career = self.load('development')
        direct = family[:, [7, 8, 9, 10, 18, 19, 20, 21]]
        novice = self.load('base')[:, 8] < 3
        variants = dict(
            age=age[:, [0, 2, 3, 4]],
            sex=age[:, 1:2],
            development=np.column_stack((age, career)),
            parents=direct,
            sire=family[:, :7],
            dam=family[:, 11:18],
            offspring=kin,
            siblings_debut=np.column_stack((kin[:, 6:12], kin[:, 36:42])),
            potential=np.column_stack((age, career, family, kin)),
            novice=np.column_stack((family, kin)) * novice[:, None],
        )
        return dict(
            selection=self.test(train, test, dict(has_profile=available[:, None].astype(float))),
            complete=self.test(train, test & all_known, variants, available, risks=True),
            conditional=self.test(train, test, variants, available, risks=True),
            novices=self.test(train, test, variants, available & novice),
        )

    def declarations(self):
        p = self.p
        same = np.array([r['same'] for r in p.races])
        declared = self.load('declared')
        earlier = self.load('gear')[:, ::8]
        change = declared[:, :3] - earlier
        meeting = self.load('meeting')
        stats = dict(
            front=declared[:, :1],
            rear=declared[:, 1:2],
            sulky=declared[:, 2:3],
            switches=declared[:, 3:4],
            expectations=declared[:, 4:],
            changes=change,
            gear=np.column_stack((declared[:, :3], change)),
            earlier=self.interaction(meeting[:, :5]),
            surface=self.interaction(meeting[:, 5:]),
        )
        dates = np.unique(p.days[same])
        cut = dates[len(dates) // 2]
        train, test = same & (p.days < cut), same & (p.days >= cut)
        out = self.test(train, test, stats, penalty=0.5, risks=True)
        out.update(
            split=str(cut),
            dates=len(dates),
            earlier=int((same & (meeting[p.starts, 0] > 0)).sum()),
            observed={k: int(np.isfinite(v[same[p.ids]]).any(axis=1).sum()) for k, v in stats.items()},
        )
        return out

    def weather(self):
        p = self.p
        current = self.load('predicted')
        has = np.isfinite(current[p.starts]).all(axis=1)
        train, test = has & (p.days < '2025'), has & (p.days >= '2025')
        signals = {
            k: self.load(k)
            for k in (
                'expected_history',
                'measured_history',
                'expected_matched',
                'equal_history',
                'track_history',
                'surprise',
            )
        }
        signals.update(forecast=self.interaction(current), lagged=self.load('nowcast'))
        rain = self.load('previous_rain')
        signals.update(
            rain_forecast=rain[:, np.r_[0:6, 12:18]],
            rain_measured=rain[:, np.r_[6:12, 18:24]],
            rain_going=rain[:, 24:],
        )
        signals['combined'] = np.column_stack(
            [signals[k] for k in ('forecast', 'measured_history', 'track_history', 'surprise')]
        )
        matched = self.test(train, test, signals, risks=True)
        # Compare the same set of historical starts and current forecasts in both arms.
        for key in ('expected_matched', 'equal_history', 'measured_history', 'expected_history'):
            matched[key + '_coverage'] = [
                int((np.nan_to_num(signals[key][test[p.ids], i]) >= 3).sum()) for i in (0, 6, 12, 18)
            ]
        return matched

    def pace(self, original):
        periods = self.p.days
        test = periods >= '2025'
        train = (periods >= '2015') & ~test
        blocks = {'time_' + k: original.load('time_' + k)[self.p.rows] for k in ('raw', 'going', 'meeting')}
        blocks.update({'time_' + k: self.load('time_' + k) for k in ('station', 'combined')})
        full = self.test(train, test, blocks)
        has = np.isfinite(self.load('predicted')[self.p.starts]).all(axis=1)
        lag = {k: self.load(k) for k in ('time_past_station', 'time_past_forecast')}
        lag['time_raw'] = blocks['time_raw']
        return dict(full=full, paired=self.test(train & has, test & has, lag))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('experiment', choices=['weather', 'relatives', 'declarations', 'pace'])
    parser.add_argument('--alternate', type=Path)
    args = parser.parse_args()
    evidence = Evidence(Dataset(args.folder))
    if args.alternate:
        if args.experiment not in ('pace', 'weather'):
            parser.error('Alternate directory is for weather features only')
        evidence.data.folder = args.alternate / 'blocks'
    report = (
        evidence.pace(Dataset(args.folder))
        if args.experiment == 'pace'
        else getattr(evidence, args.experiment)()
    )
    with args.output.open('x') as out:
        json.dump(report, out, allow_nan=False, indent=2)
    for k, item in report.items() if args.experiment in ('relatives', 'pace') else [('all', report)]:
        base = item['baseline']
        print(k, item['training'], item['n'], round(base['hit'], 4), round(base['loss'], 4))
        for name, row in item['tests'].items():
            if row:
                print(
                    name,
                    round((row['hit'] - base['hit']) * item['n'], 2),
                    round(row['loss'] - base['loss'], 5),
                )
