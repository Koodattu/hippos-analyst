"""Rolling connections, gait risk and kinship, split by breed and discipline."""

import argparse
from collections import defaultdict, deque
from datetime import date
from itertools import groupby
from pathlib import Path
from statistics import median

from hippos_analyst import predictions, race_results, rolling
from .blocks import Blocks
from .dataset import Dataset, first_leader

NA = float('nan')
ROLES = ('driver', 'trainer')
PAIRS = ('hd', 'dt', 'ht')
WINDOWS = (30, 90, 365)
STAT = 'n wins podium strength surprise'.split()
RISK = 'n break dq'.split()
KIN = 'other_starts other_wins other_places other_breaks other_dq other_lead other_strength'.split()
COLUMNS = dict(
    people=[f'{role}_{window}_{s}' for role in ROLES for window in ('life', 'last12', *WINDOWS) for s in STAT]
    + [f'{role}_median' for role in ROLES],
    pairs=[f'{key}_{window}_{s}' for key in PAIRS for window in ('life', 'last10') for s in STAT]
    + [f'{key}_days' for key in PAIRS],
    risk=[
        f'{name}_{s}'
        for name in (
            'horse',
            'driver',
            'trainer',
            'hd',
            'dt',
            'ht',
            'horse_start',
            'driver_start',
            'trainer_start',
            'lane',
            'driver30',
            'trainer30',
            'driver90',
            'trainer90',
        )
        for s in RISK
    ],
    decisions=[
        'driver_change',
        'trainer_change',
        'driver_form_delta',
        'trainer_form_delta',
        'driver_other_rides',
        'driver_other_max',
        'rivals_with_driver',
        'trainer_other_entries',
        'past_driver_on_rival',
        'past_driver_max',
        'trainer_first_drives',
        'trainer_first_wins',
    ],
    age=['age', 'female', 'age_vs_others', 'young', 'age_band'],
    family=[
        f'{role}_{s}'
        for role in ('sire', 'dam')
        for s in KIN + ['own_n', 'own_win', 'own_dq', 'own_strength']
    ],
    profile_mask=['has_profile'],
)


class Stats:
    __slots__ = ('n', 'wins', 'places', 'strength', 'breaks', 'dq', 'lead', 'surprise', 'books', 'last')

    def __init__(self):
        self.n = self.wins = self.places = self.strength = self.breaks = self.dq = 0
        self.lead = self.surprise = self.books = self.last = 0

    def add(self, event, sign=1):
        day, w, p, strength, g, dq, lead, odds = event
        self.n += sign
        self.wins += sign * w
        self.places += sign * p
        self.strength += sign * strength
        self.breaks += sign * g
        self.dq += sign * dq
        self.lead += sign * lead
        if odds is not None:
            self.surprise += sign * (w - odds)
            self.books += sign
            # Once the last priced start expires, even a tiny cancellation
            # residue can act like a real threshold in a decision tree.
            if self.books == 0:
                self.surprise = 0.0
        if self.n == 0:
            self.strength = 0.0
        if sign > 0:
            self.last = day

    def rates(self):
        return [
            self.n,
            (1 + self.wins) / (10 + self.n),
            (3 + self.places) / (10 + self.n),
            (5 + self.strength) / (10 + self.n),
            self.surprise / (10 + self.books),
        ]

    def risk(self):
        return [self.n, (2 + self.breaks) / (10 + self.n), (1 + self.dq) / (10 + self.n)]

    def other_kin(self, own):
        # A frequent runner is not evidence that its siblings are strong.
        n = self.n - own.n
        if n < 0:
            raise ValueError('Inconsistent parent mapping')
        return [
            n,
            *[
                (prior + getattr(self, key) - getattr(own, key)) / (10 + n)
                for key, prior in zip(
                    ('wins', 'places', 'breaks', 'dq', 'lead', 'strength'), (1, 3, 2, 1, 1, 5)
                )
            ],
        ]


class Recent:
    __slots__ = ('limit', 'days', 'q', 'stats')

    def __init__(self, *, limit=0, days=0):
        self.limit, self.days = limit, days
        self.q, self.stats = deque(), Stats()

    def trim(self, day):
        if self.days:
            while self.q and self.q[0][0] < day - self.days:
                self.stats.add(self.q.popleft(), -1)
        return self.stats

    def add(self, event):
        if self.limit and len(self.q) >= self.limit:
            self.stats.add(self.q.popleft(), -1)
        self.q.append(event)
        self.stats.add(event)


class Person:
    def __init__(self):
        self.all = Stats()
        self.windows = [Recent(limit=12), *(Recent(days=d) for d in WINDOWS)]

    def query(self, day):
        return [self.all, *(w.trim(day) for w in self.windows)]

    def add(self, event):
        self.all.add(event)
        for window in self.windows:
            window.add(event)


EMPTY = Stats()


def keys(entry, form):
    h, d, t = (entry.get(k) for k in ('horseId', 'driverId', 'trainerId'))
    return [
        ('horse', h),
        ('driver', d),
        ('trainer', t),
        ('hd', h, d),
        ('dt', d, t),
        ('ht', h, t),
        ('horse_start', h, form),
        ('driver_start', d, form),
        ('trainer_start', t, form),
        ('lane', entry.get('lane'), form),
    ]


def valid(key):
    return all(rolling.valid_identity(v) for v in key[1:])


class Connections:
    def __init__(self):
        self.totals = defaultdict(Stats)
        self.pairs = {}
        self.person = defaultdict(Person)
        self.previous = {}
        self.first = defaultdict(Stats)
        self.relatives = defaultdict(Stats)

    def inputs(self, group, day, sink):
        entries = group['starters']
        form = group['race']['startForm']
        year = int(group['key'][0][:4])
        ages = [year - e['born'] for e in entries if e.get('born')]
        age_mean = sum(ages) / len(ages) if ages else 0
        for e in entries:
            ks = keys(e, form)
            totals = [self.totals.get(key, EMPTY) for key in ks]
            h = e['horseId']
            d, t = e.get('driverId'), e.get('trainerId')
            persons = [self.person.get(k) for k in ks[1:3]]
            times = [p.query(day) if p else [EMPTY] * 5 for p in persons]
            rates = [x for periods in times for period in periods for x in period.rates()]
            sink.append(
                'people', rates + [median(v[3] for v in p.windows[0].q) if p else NA for p in persons]
            )
            pair_rates = []
            for key, all_time in zip(ks[3:6], totals[3:6], strict=True):
                recent = self.pairs.get(key)
                pair_rates.extend(all_time.rates() + (recent.stats if recent else EMPTY).rates())
            sink.append('pairs', pair_rates + [day - s.last if s.n else NA for s in totals[3:6]])
            risks = totals + [p[w] for w in (2, 3) for p in times]
            sink.append('risk', [x for v in risks for x in v.risk()])
            prev = self.previous.get(h, (None, None))
            changes, deltas = [], []
            for role, new, old, stat in zip(ROLES, (d, t), prev, totals[1:3], strict=True):
                known = rolling.valid_identity(new) and rolling.valid_identity(old)
                changes.append(int(new != old) if known else NA)
                older = self.totals.get((role, old), EMPTY)
                deltas.append(stat.rates()[1] - older.rates()[1] if known else NA)
            rivals = [a for a in entries if a['horseId'] != h]
            rides = [self.totals.get(('hd', a['horseId'], d), EMPTY).n for a in rivals]
            other = [self.totals.get(('hd', h, a.get('driverId')), EMPTY).n for a in rivals]
            same_stable = sum(a.get('trainerId') == t for a in rivals) if t else NA
            switches = self.first.get(t, EMPTY)
            sink.append(
                'decisions',
                changes
                + deltas
                + [
                    sum(rides),
                    max(rides),
                    sum(v > 0 for v in rides),
                    same_stable,
                    int(any(a.get('driverId') == prev[0] for a in rivals)) if prev[0] else NA,
                    max(other),
                    switches.n,
                    switches.rates()[1],
                ],
            )
            age = year - e['born'] if e.get('born') else None
            sink.append(
                'age',
                [
                    age,
                    e['female'] if e.get('female') is not None else NA,
                    age - age_mean,
                    int(age <= 4),
                    min(age, 10),
                ]
                if age
                else [NA] * 5,
            )
            sink.append('profile_mask', [int(age is not None)])
            family = []
            for role in ('sire', 'dam'):
                parent = e.get(role)
                if parent is None:
                    family.extend([NA] * (len(KIN) + 4))
                    continue
                relatives = self.relatives.get((role, parent), EMPTY)
                family.extend(relatives.other_kin(totals[0]))
                perf = self.totals.get(('horse', parent), EMPTY)
                family.extend(
                    [perf.n, perf.rates()[1], perf.risk()[2], perf.rates()[3]] if perf.n else [0, NA, NA, NA]
                )
            sink.append('family', family)

    def observe(self, group, day):
        entries = group['starters']
        odds = predictions.market_probs(group)
        leader = first_leader(group['race'], entries)
        for i, e in enumerate(entries):
            result = race_results.outcome(e)
            place = result['place'] or len(entries) + 1
            event = (
                day,
                int(place == 1),
                int(result['place'] is not None and place <= 3),
                max(0, (len(entries) - place) / (len(entries) - 1)),
                int(race_results.galloped(e)),
                int(result['kind'] == 'disqualified'),
                int(leader == i),
                odds[i] if odds else None,
            )
            h, d, t = (e.get(k) for k in ('horseId', 'driverId', 'trainerId'))
            ks = keys(e, group['race']['startForm'])
            if valid(ks[5]) and ks[5] not in self.totals:
                self.first[t].add(event)
            for key in ks:
                if valid(key):
                    self.totals[key].add(event)
            for key in ks[1:3]:
                if valid(key):
                    self.person[key].add(event)
            for key in ks[3:6]:
                if valid(key):
                    if key not in self.pairs:
                        self.pairs[key] = Recent(limit=10)
                    self.pairs[key].add(event)
            self.previous[h] = (d, t)
            for role in ('sire', 'dam'):
                if e.get(role):
                    self.relatives[role, e[role]].add(event)


def build(data, source):
    histories = defaultdict(Connections)
    # Keep memory for relationship histories rather than a second full matrix.
    sink = Blocks(data, COLUMNS, bounded=True)
    for iso, batch in groupby(data.aligned(source), lambda g: g['key'][0]):
        day = date.fromisoformat(iso).toordinal()
        groups = list(batch)
        for g in groups:
            histories[rolling.division(g['race'])].inputs(g, day, sink)
        for g in groups:
            if not g.get('unlabelled'):
                histories[rolling.division(g['race'])].observe(g, day)
    sink.save()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('folder', type=Path)
    args = parser.parse_args()
    build(Dataset(args.folder), args.source)
