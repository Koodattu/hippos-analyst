"""Earlier withdrawals, race locations and local draw effects. No stable addresses or trips inferred."""

import argparse
from collections import defaultdict, deque
from datetime import date
from itertools import groupby
from pathlib import Path

from hippos_analyst import rolling, race_results

from .blocks import Blocks
from .dataset import Dataset, first_leader
from .sport import coordinate, trip, avg, NA

ROLES = ('horseId', 'driverId', 'trainerId')
COLUMNS = dict(
    absences=(
        'earlier days_ago since_raced absences_30 absences_90 since_last_race '
        'multiple_after_start days_rest_difference driver_change trainer_change'
    ).split(),
    circuit=[
        f'{role}_{feature}'
        for role in ROLES
        for feature in (
            'n',
            'previous',
            'mean',
            'recent',
            'remote',
            'same',
            'days',
            'busy',
            'variety',
            'away',
        )
    ],
    draw_bias=[
        f'{slot}_{measure}'
        for slot in ('gate', 'track', 'start', 'trip')
        for measure in ('count', 'order', 'lead', 'gallop', 'dq', 'win', 'past_expected', 'wire')
    ],
)


def absences(day, rest, missing, e):
    if not missing:
        return [0, NA, 0, 0, 0, 0, 0, NA, NA, NA]
    when, d, t = missing[-1]
    gap = day - when
    if gap <= 0:
        raise ValueError('Withdrawals must predate the current card')
    later = [m for m in missing if rest >= 0 and day - m[0] < rest]
    return [
        len(missing),
        gap,
        int(bool(later)),
        sum(day - m[0] <= 30 for m in missing),
        sum(day - m[0] <= 90 for m in missing),
        len(later),
        int(len(later) > 1),
        rest - gap if later else NA,
        int(e.get('driverId') != d) if d and e.get('driverId') else NA,
        int(e.get('trainerId') != t) if t and e.get('trainerId') else NA,
    ]


def circuit(day, xy, prior, distances):
    """Distance from previous competition sites only. No off-site geocoding."""
    if not xy or not prior:
        return [NA] * 10
    gaps = []
    for _, place in prior:
        key = place, xy
        if key not in distances:
            distances[key] = trip(place, xy)
        gaps.append(distances[key])
    last = day - prior[-1][0]
    return [
        len(gaps),
        gaps[-1],
        avg(gaps),
        avg(gaps[-3:]),
        min(gaps),
        gaps.count(0),
        last,
        sum(day - x[0] <= 7 for x in prior),
        len(set(x[1] for x in prior)),
        int(min(gaps) > 150),
    ]


def slots(r, e):
    form = r['startForm']
    lane = int(e['lane'])
    back = int(e['distance']) - int(r['baseDistance'])
    mark = min(3, max(-1, back // 20))
    track = r['trackCode']
    trip = 0 if int(e['distance']) < 1900 else 1 if int(e['distance']) <= 2300 else 2
    return [(form, lane, mark), (form, lane, mark, track), (form, lane), (form, lane, mark, trip)]


class LocalBias:
    """Shrink past performance, with a separate rate conditional on a recorded leader."""

    def __init__(self):
        self.n = self.position = self.breaks = self.dq = self.wins = self.expected = 0
        self.lead = self.known = self.wire = 0

    def query(self):
        n = self.n + 20
        return [
            self.n,
            (self.position + 10) / n,
            (self.lead + 2) / (self.known + 20),
            (self.breaks + 4) / n,
            (self.dq + 2) / n,
            (self.wins + 2) / n,
            (self.wins - self.expected) / n,
            (self.wire + 2) / (self.lead + 6),
        ]

    def observe(self, e, n, leader):
        outcome = race_results.outcome(e)
        place = outcome['place']
        self.n += 1
        self.position += (n - (place or n)) / (n - 1)
        self.wins += int(place == 1)
        self.expected += 1 / n
        self.breaks += race_results.galloped(e)
        self.dq += outcome['kind'] == 'disqualified'
        if leader is not None:
            self.known += 1
            self.lead += int(leader)
            self.wire += int(leader and place == 1)


def build(data, source):
    sink = Blocks(data, COLUMNS)
    withdrawn = defaultdict(list)
    prior = defaultdict(lambda: deque(maxlen=16))
    distances = {}
    bias = defaultdict(LocalBias)
    for iso, items in groupby(data.aligned(source), lambda g: g['key'][0]):
        day = date.fromisoformat(iso).toordinal()
        groups = list(items)
        for group in groups:
            r = group['race']
            div = rolling.division(r)
            xy = coordinate(r)
            for e, x in zip(group['starters'], group['x'], strict=True):
                sink.append('absences', absences(day, x[10], withdrawn.get((div, e['horseId'])), e))
                sink.append(
                    'circuit',
                    [
                        v
                        for role in ROLES
                        for v in circuit(day, xy, prior.get((div, role, e.get(role))), distances)
                    ],
                )
                sink.append('draw_bias', [v for slot in slots(r, e) for v in bias[div, slot].query()])
        for group in groups:
            if group.get('unlabelled'):
                continue
            r = group['race']
            xy = coordinate(r)
            div = rolling.division(r)
            leader = first_leader(r, group['starters'])
            for e in group['entries']:
                if e.get('absent'):
                    withdrawn[div, e['horseId']].append((day, e.get('driverId'), e.get('trainerId')))
            for i, e in enumerate(group['starters']):
                for slot in slots(r, e):
                    bias[div, slot].observe(
                        e, len(group['starters']), None if leader is None else i == leader
                    )
                for role in ROLES:
                    if e.get(role) and xy:
                        points = prior[div, role, e[role]]
                        if not points or points[-1] != (day, xy):
                            points.append((day, xy))
    sink.save()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('folder', type=Path)
    args = parser.parse_args()
    build(Dataset(args.folder), args.source)
