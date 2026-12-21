"""Additional event-time signals from related codes, prior fields and changes in form."""

import argparse
import math
from collections import defaultdict, deque
from datetime import date
from itertools import groupby
from pathlib import Path
from statistics import median

from hippos_analyst import prediction_features as f, predictions, race_results, rolling

from .blocks import Blocks
from .dataset import Dataset
from .sport import NA, avg, log_prize, med

COLD = {'SUOMENHEVOSET': 'KYLMAVERISET', 'KYLMAVERISET': 'SUOMENHEVOSET'}
DESCRIBE = ('count rest win top median km best_km gallop money purse handicap price skill').split()
COLUMNS = dict(
    bridge=DESCRIBE,
    transfer=DESCRIBE,
    ability=(
        'market merit clock next_score market_relative merit_relative clock_relative '
        'best_market best_merit best_clock change_class draw before_handicap '
        'last_market last_merit last_clock last_miss last_miss_mean '
        'market_peak merit_peak clock_peak ceiling_gap merit_drop '
        'move_market move_merit move_clock weak_field strong_field prior_known'
    ).split(),
    selection=[
        f'{party}_{key}'
        for party in ('driver', 'trainer', 'hd', 'dt', 'ht')
        for key in ('n', 'strength', 'book', 'lift', 'error', 'overlooked', 'unexpected', 'clock')
    ],
    context=(
        'month_cos month_sin hour weekday track_lat track_lon opening_class '
        'previous_best three_day_starts two_week_starts last_any last_any_type '
        'last_any_method same_driver same_trainer cross_rest'
    ).split(),
)


def adjustment(r, e):
    """Fixed start-cost proxy in logit units. Validate as features, never as win probabilities."""
    km = f.number(e.get('distance'))
    back = max(0, km - f.number(r.get('baseDistance')))
    lane = f.number(e.get('lane'))
    auto = r.get('startForm') == 'RYHMALAHTO'
    draw = min(0.6, max(0, lane - 4) * 0.075) if auto else 0.0
    return draw + 46 * back / max(km, 1000)


def anchor(r):
    # Only the published first prize, never the current amount actually paid.
    value = log_prize(r)
    return value - math.log(1000) if math.isfinite(value) else 0.0


class Ability:
    """Three separate moving estimates anchored to class, with shrinkage for short histories."""

    def __init__(self):
        self.n = 0
        self.last = deque(maxlen=10)
        self.ratings = [NA, NA, NA]
        self.wins = self.top = self.gallop = 0
        self.last_day = 0

    def observe(self, day, race, runner, points):
        result = race_results.outcome(runner)
        place = result['place']
        self.n += 1
        self.last_day = day
        self.wins += int(place == 1)
        self.top += int(place is not None and place <= 3)
        self.gallop += int(race_results.galloped(runner))
        self.last.append(
            (
                points,
                f.kilometre_seconds(runner.get('kilometerTime')) if place else None,
                max(0, f.number(runner.get('price'))),
                anchor(race),
                adjustment(race, runner),
            )
        )
        for i, current in enumerate(points):
            if math.isfinite(current):
                old = self.ratings[i]
                weight = (0.46, 0.30, 0.34)[i] if self.n > 4 else 0.6
                self.ratings[i] = old + weight * (current - old) if math.isfinite(old) else current

    def summarize(self, day):
        km = [v[1] for v in self.last if v[1]]
        books = [v[0][0] for v in self.last if math.isfinite(v[0][0])]
        return [
            self.n,
            day - self.last_day,
            (1 + self.wins) / (10 + self.n),
            (3 + self.top) / (10 + self.n),
            median(v[0][1] for v in self.last),
            med(km),
            min(km, default=NA),
            (2 + self.gallop) / (10 + self.n),
            avg([v[2] for v in self.last]),
            self.last[-1][3],
            self.last[-1][4],
            avg(books),
            self.ratings[1],
        ]


def strength_history(state, standard, field, cost, known):
    ratings = state.ratings
    last = state.last[-1]
    obs = [v[0] for v in state.last]
    differences = [m - b for b, m, _ in obs[-5:] if math.isfinite(b)]
    return [
        *ratings,
        avg([last[0][1], ratings[1]]) - cost,
        *(u - a - cost for u, a in zip(ratings, field[0], strict=True)),
        *(u - a - cost for u, a in zip(ratings, field[1], strict=True)),
        last[3] - standard,
        cost,
        last[4],
        *last[0],
        last[0][1] - last[0][0],
        avg(differences),
        *(max((row[i] for row in obs if math.isfinite(row[i])), default=NA) for i in range(3)),
        ratings[0] - standard,
        ratings[1] - standard,
        *(obs[-1][i] - obs[0][i] for i in range(3)),
        *field[2:],
        known,
    ]


def field_ratings(states):
    means, best = [], []
    for i in range(3):
        values = [s.ratings[i] for s in states if s and math.isfinite(s.ratings[i])]
        means.append(avg(values))
        best.append(max(values, default=NA))
    strength = [s.ratings[1] for s in states if s]
    return (means, best, min(strength, default=NA), max(strength, default=NA))


class Team:
    """Estimate a connection's history against both its horses' ability and the old market."""

    def __init__(self):
        self.n = self.merit = self.book = self.lift = self.error = self.clock = 0.0
        self.overlooked = self.unexpected = self.markets = 0

    def observe(self, points, prior, win, price):
        book, merit, clock = points
        self.n += 1
        self.merit += merit
        if math.isfinite(clock):
            self.clock += clock
        if price is not None:
            self.markets += 1
            self.book += book
            self.error += win - price
            self.overlooked += int(win and price < 0.05)
            self.unexpected += int(not win and price > 0.5)
            if math.isfinite(prior):
                self.lift += book - prior

    def summarize(self):
        return [
            self.n,
            self.merit / (10 + self.n),
            self.book / (10 + self.markets),
            self.lift / (10 + self.markets),
            self.error / (10 + self.markets),
            self.overlooked / (10 + self.markets),
            self.unexpected / (10 + self.markets),
            self.clock / (10 + self.n),
        ]


def parties(e):
    h, d, t = (e.get(k) for k in ('horseId', 'driverId', 'trainerId'))
    return [('driver', d), ('trainer', t), ('hd', h, d), ('dt', d, t), ('ht', h, t)]


class FormBook:
    def __init__(self):
        self.horses = {}
        self.connections = {}
        self.starts = defaultdict(lambda: deque(maxlen=20))

    def inputs(self, group, day, sink):
        r, es = group['race'], group['starters']
        div = breed, mounted = rolling.division(r)
        states = [self.horses.get((div, e['horseId'])) for e in es]
        field = field_ratings(states)
        known = sum(bool(s) for s in states)
        iso = group['key'][0]
        angle = 2 * math.pi * (int(iso[5:7]) - 1) / 12
        for e, state in zip(es, states, strict=True):
            h = e['horseId']
            other = self.horses.get(((COLD.get(breed), mounted), h))
            alt = self.horses.get(((breed, not mounted), h))
            for name, log in [('bridge', other), ('transfer', alt)]:
                sink.append(name, log.summarize(day) if log else [0] + [NA] * (len(DESCRIBE) - 1))
            row = (
                strength_history(state, anchor(r), field, adjustment(r, e), known)
                if state
                else [NA] * len(COLUMNS['ability'])
            )
            sink.append('ability', row)
            teams = [self.connections.get((div, k)) for k in parties(e)]
            sink.append('selection', [v for item in teams for v in (item.summarize() if item else [0] * 8)])
            starts = self.starts[h]
            later = starts[-1] if starts else None
            sink.append(
                'context',
                [
                    math.cos(angle),
                    math.sin(angle),
                    int((r.get('plannedTime') or '-1')[:2]),
                    (day - 1) % 7,
                    f.number(r.get('latitude'), NA),
                    f.number(r.get('longitude'), NA),
                    anchor(r),
                    max((v[5] for v in starts), default=NA),
                    sum(day - v[0] <= 3 for v in starts),
                    sum(day - v[0] <= 14 for v in starts),
                    day - later[0] if later else NA,
                    int(later[1] != div) if later else NA,
                    int(later[2] != r['startForm']) if later else NA,
                    int(later[3] == e.get('driverId')) if later and later[3] else NA,
                    int(later[4] == e.get('trainerId')) if later and later[4] else NA,
                    min((day - v[0] for v in starts if v[1] != div), default=NA),
                ],
            )

    def observe(self, group, day):
        r, es = group['race'], group['starters']
        div = rolling.division(r)
        n = len(es)
        prices = predictions.market_probs(group)
        mid = avg([math.log(p) for p in prices]) if prices else NA
        outcomes = [race_results.outcome(e)['place'] for e in es]
        times = [
            f.kilometre_seconds(e.get('kilometerTime')) if p else None
            for e, p in zip(es, outcomes, strict=True)
        ]
        common = med([s for s in times if s])
        past = [s.ratings[1] for e in es if (s := self.horses.get((div, e['horseId'])))]
        baseline = (sum(past) + 8 * anchor(r)) / (8 + len(past))
        for i, e in enumerate(es):
            cost = adjustment(r, e)
            place = outcomes[i] or n
            # A market or a clock may be absent. Missing ratings do not become zero performance.
            price = prices[i] if prices else None
            book = baseline + math.log(price) - mid + cost if price else NA
            merit = baseline + 3.6 * (0.5 - (place - 1) / (n - 1)) + cost
            clock = baseline + max(-3.0, min(3.0, (common - times[i]) * 0.8)) if times[i] else NA
            points = book, merit, clock
            h = e['horseId']
            key = div, h
            if key not in self.horses:
                self.horses[key] = Ability()
            state = self.horses[key]
            for k in parties(e):
                if not all(k[1:]):
                    continue
                if (div, k) not in self.connections:
                    self.connections[div, k] = Team()
                self.connections[div, k].observe(points, state.ratings[0], int(place == 1), price)
            state.observe(day, r, e, points)
            self.starts[h].append(
                (day, div, r['startForm'], e.get('driverId'), e.get('trainerId'), anchor(r))
            )


def build(data, source):
    sink = Blocks(data, COLUMNS)
    book = FormBook()
    for iso, batch in groupby(data.aligned(source), lambda g: g['key'][0]):
        day = date.fromisoformat(iso).toordinal()
        groups = list(batch)
        for g in groups:
            book.inputs(g, day, sink)
        for g in groups:
            if not g.get('unlabelled'):
                book.observe(g, day)
    sink.save()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('folder', type=Path)
    args = parser.parse_args()
    build(Dataset(args.folder), args.source)
