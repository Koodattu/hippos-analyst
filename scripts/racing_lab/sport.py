"""Event-time sporting features. Learn from settled days, never from an unfinished field."""

import argparse
import math
import re
from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import date
from itertools import groupby
from pathlib import Path
from statistics import median

from hippos_analyst import prediction_features as f, predictions, race_results, rolling
from .blocks import Blocks
from .dataset import Dataset, first_leader

NA = float('nan')
COLUMNS = dict(
    form=(
        'span previous_gap mean_rest max_rest starts7 starts28 starts90 starts365 '
        'first3_rank last3_rank median5 median12 spread5 best3 tops3 tops10 form14 form60 form180 '
        'win30 win365 place365 peak_form last_clean clean_mean clean_starts starts_since_win '
        'last_gallop last_dq breaks3 breaks10 dq3 dq10 streak_bad cold_return'
    ).split(),
    speed=(
        'raw_last raw_best12 raw_median5 raw_median12 time_trend speed_count365 speed_best365 '
        'speed90 speed_at_track speed_auto speed_handicap last_gap median_gap best_gap '
        'last_relative recent_relative last_adjusted best_adjusted mean_adjusted '
        'median_adjusted clean_speed last_total_gap speed_best60'
    ).split(),
    grade=(
        'first_prize ceiling log_prize last_purse median_purse recent_purse peak_purse '
        'drop_from_last drop_from_median best_win_purse best_place_purse earnings365 '
        'earnings90 earnings30 income_class prior_class_rate prior_class_places '
        'purse_relative_earnings high_class_starts wins_same_or_up avg_first3_prize'
    ).split(),
    market=(
        'known last_share median_share max_share recent_share last_log_support recent_log_support '
        'weighted_support median_support last_market_rank median_market_rank last_error mean_error '
        'mean_error_long fav_rate fav_fail fav_breaks prior_ignored last_surprise previous_vs_form '
        'peer_implied_level max_implied_level recent_implied_level'
    ).split(),
    rivals=(
        'elo elo_change opponent_rating best_opp_rating last_opponent_rating old_elo_diff '
        'peer_count rematches repeated_strength last_rematch next_count next_result '
        'next_surprise next_average rival_n rival_experience driver_win_rate trainer_win_rate '
        'mixed_experience strong_opponents starter_quality top_two_vs_self'
    ).split(),
    pace=(
        'front first_form lane_n lane_prior individual_front last_front driver_front open_3 close_3 '
        'early_wins late_wins start_speed avg_pace_change last_pace_change pace_finish last_finish_pace '
        'pace_drop pace_recovery predicted_front lead_chance uncontested rival_pressure inner_pressure '
        'outer_pressure pressure_others'
    ).split(),
    venue=(
        'venue_n venue_win venue_top venue_finish venue_km recent_venue same_season season_success '
        'season_finish month hour weekday same_hour same_distance same_distance_performance '
        'today_trip km_last km28 delta_distance new_distance new_method '
        'auto_starts auto_success auto_break volt_starts volt_success volt_break '
        'handicap_starts handicap_success cold_experience cold_strength heavy_experience heavy_strength'
    ).split(),
    gear=[
        f'{part}_{key}'
        for part in ('front', 'rear', 'sulky')
        for key in ('last', 'n', 'use', 'changed', 'win_on', 'win_off', 'risk_on', 'risk_off')
    ],
)
# Reference to the actual field, ignoring missing and sentinel values.
RELATIVE = {
    'form': ['last3_rank', 'form60', 'clean_mean', 'win365', 'tops10'],
    'speed': ['raw_median5', 'best_adjusted', 'median_adjusted', 'speed_best365', 'best_gap'],
    'grade': ['median_purse', 'earnings365', 'income_class', 'peak_purse', 'best_place_purse'],
    'market': ['weighted_support', 'median_market_rank', 'recent_implied_level', 'max_share'],
    'rivals': ['elo', 'last_opponent_rating', 'next_average'],
    'pace': ['predicted_front', 'early_wins'],
}
COLUMNS['relative'] = [
    f'{name}_{key}'
    for block, cols in RELATIVE.items()
    for name in cols
    for key in ('diff', 'rank', 'vs_best')
]


def avg(values):
    # Keep the original left-to-right accumulation used to build the study.
    # Python 3.12 changed float sum, even for equal purses in a single field.
    total = 0
    for value in values:
        total += value
    return total / len(values) if values else NA


def med(values):
    return median(values) if values else NA


def recent(values):
    return values[-1] if values else NA


def ew(events, attr, day, half_life):
    weight = value = 0
    for event in events:
        x = getattr(event, attr)
        if math.isfinite(x):
            w = 2 ** ((event.day - day) / half_life)
            weight += w
            value += w * x
    return value / weight if weight else NA


def seconds(time):
    parts = re.fullmatch(r'(\d+)\.(\d{2})\.(\d)', str(time))
    if not parts or int(parts[2]) >= 60:
        return NA
    total = int(parts[1]) * 60 + int(parts[2]) + int(parts[3]) / 10
    return total if 40 <= total <= 1800 else NA


def coordinate(race):
    a, b = (f.number(race.get(k), NA) for k in ('latitude', 'longitude'))
    return (a, b) if 59 <= a <= 71 and 19 <= b <= 32 else None


def trip(a, b):
    if not a or not b:
        return NA
    lat, lon = a
    return 111.2 * math.hypot(lat - b[0], (lon - b[1]) * math.cos(math.radians((lat + b[0]) / 2)))


def log_prize(race):
    amount = f.number(race.get('firstPrice'))
    return math.log(amount) if amount > 0 else NA


def gear(entry):
    return tuple({'K': 1, 'E': 0}.get(entry.get(k)) for k in ('shoesFront', 'shoesBack', 'americanSulkyKEX'))


@dataclass(slots=True)
class Field:
    track: str
    xy: tuple | None
    month: int
    hour: int
    form: str
    purse: float
    strength: float
    participants: dict
    cold: bool
    heavy: bool
    opening: float
    closing: float
    later: int = 0
    later_strength: float = 0.0
    later_surprise: float = 0.0


@dataclass(slots=True)
class Run:
    day: int
    field: Field
    position: int
    rank: float
    win: int
    top: int
    broke: int
    dq: int
    earnings: float
    distance: float
    back: int
    leader: float
    gear: tuple
    km: float
    gap: float
    relative: float
    adjusted: float
    total_gap: float
    share: float
    support: float
    market_rank: float
    surprise: float
    implied: float
    change: float
    own_next: tuple | None = None


def query_form(h, day):
    last = h[-1]
    strength = [v.rank for v in h]
    gaps = [b.day - a.day for a, b in zip(h, h[1:])][-5:]
    clean = [v.rank for v in h[-10:] if not v.broke and not v.dq]
    year = [v for v in h if v.day >= day - 365]
    month = [v for v in year if v.day >= day - 30]
    counts = [sum(v.day >= day - days for v in year) for days in (7, 28, 90)]
    wins = [i for i, v in enumerate(reversed(h)) if v.win]
    return [
        day - h[0].day,
        gaps[-1] if gaps else NA,
        avg(gaps),
        max(gaps, default=NA),
        *counts,
        len(year),
        avg(strength[:3]),
        avg(strength[-3:]),
        med(strength[-5:]),
        med(strength[-12:]),
        max(strength[-5:]) - min(strength[-5:]),
        max(strength[-3:]),
        sum(v.top for v in h[-3:]),
        sum(v.top for v in h[-10:]),
        *(ew(h, 'rank', day, n) for n in (14, 60, 180)),
        (sum(v.win for v in month) + 1) / (len(month) + 10),
        (sum(v.win for v in year) + 1) / (len(year) + 10),
        (sum(v.top for v in year) + 3) / (len(year) + 10),
        max(strength),
        recent(clean),
        avg(clean),
        len(clean),
        wins[0] if wins else len(h),
        last.broke,
        last.dq,
        sum(v.broke for v in h[-3:]),
        sum(v.broke for v in h[-10:]),
        sum(v.dq for v in h[-3:]),
        sum(v.dq for v in h[-10:]),
        sum(v.broke or v.dq for v in h[-3:]),
        int(day - last.day >= 60),
    ]


def query_speed(h, day, track):
    times = [v for v in h if math.isfinite(v.km)]
    vals = [v.km for v in times]
    year = [v.km for v in times if v.day >= day - 365]
    gaps = [v.gap for v in times[-5:]]
    adjusted = [v.adjusted for v in times[-10:]]
    relative = [v.relative for v in times[-5:]]
    return [
        recent(vals),
        min(vals[-12:], default=NA),
        med(vals[-5:]),
        med(vals[-12:]),
        avg(vals[-3:]) - avg(vals[-8:-3]),
        len(year),
        min(year, default=NA),
        ew(times, 'km', day, 90),
        min((v.km for v in times if v.field.track == track), default=NA),
        min((v.km for v in times if v.field.form == 'RYHMALAHTO'), default=NA),
        min((v.km for v in times if v.field.form == 'TASOITUSAJO'), default=NA),
        recent(gaps),
        med(gaps),
        min(gaps, default=NA),
        recent(relative),
        avg(relative),
        recent(adjusted),
        min(adjusted, default=NA),
        avg(adjusted[-5:]),
        med(adjusted),
        med([v.km for v in times[-8:] if not v.broke]),
        h[-1].total_gap,
        min((v.km for v in times if day - v.day <= 60), default=NA),
    ]


def query_grade(h, day, race):
    purse = log_prize(race)
    past = [v.field.purse for v in h]
    money = [sum(v.earnings for v in h if day - v.day <= delta) for delta in (365, 90, 30)]
    similar = [v for v in h if abs(v.field.purse - purse) < 0.4]
    higher = [v for v in h if v.field.purse >= purse - 0.05]
    return [
        f.number(race.get('firstPrice')),
        race.get('ceiling') or NA,
        purse,
        recent(past),
        med(past[-5:]),
        avg(past[-3:]),
        max(past, default=NA),
        recent(past) - purse,
        med(past[-5:]) - purse,
        max((v.field.purse for v in h if v.win), default=NA),
        max((v.field.purse for v in h if v.top), default=NA),
        *money,
        math.log1p(money[0]) - purse,
        (1 + sum(v.win for v in similar)) / (10 + len(similar)),
        (3 + sum(v.top for v in similar)) / (10 + len(similar)),
        math.log1p(sum(v.earnings for v in h[-5:])) - purse,
        len(higher),
        sum(v.win for v in higher),
        avg(past[:3]),
    ]


def query_market(h, day):
    q = [v for v in h if math.isfinite(v.share)]
    if not q:
        return [0] + [NA] * (len(COLUMNS['market']) - 1)
    shares = [v.share for v in q[-5:]]
    favourites = [v for v in q if v.market_rank == 1]
    last = q[-1]
    return [
        len(q),
        last.share,
        med(shares),
        max(shares),
        avg(shares[-3:]),
        last.support,
        avg([v.support for v in q[-3:]]),
        ew(q, 'support', day, 60),
        med([v.support for v in q[-5:]]),
        last.market_rank,
        med([v.market_rank for v in q[-5:]]),
        last.surprise,
        avg([v.surprise for v in q[-5:]]),
        avg([v.surprise for v in q]),
        len(favourites) / len(q),
        sum(1 - v.win for v in favourites),
        sum(v.broke for v in favourites),
        sum(v.market_rank > 3 and v.win for v in q),
        int(last.win and last.market_rank >= 4),
        last.share - avg([v.win for v in q[-5:]]),
        last.implied,
        max(v.implied for v in q[-8:]),
        ew(q, 'implied', day, 45),
    ]


def query_rivals(h, opponents, rating, field):
    seen = [v for v in h[-10:] if opponents.intersection(v.field.participants)]
    duels = [(v.rank, other) for v in seen for k, other in v.field.participants.items() if k in opponents]
    next_form, next_error = [], []
    for v in h[-5:]:
        count = v.field.later - int(v.own_next is not None)
        if count:
            own, miss = v.own_next or (0, 0)
            next_form.append((v.field.later_strength - own + 0.5 * 4) / (count + 4))
            next_error.append((v.field.later_surprise - miss) / (count + 4))
    ratings = field[-1]
    rivals = [v.field.strength for v in h[-5:]]
    return [
        rating,
        sum(v.change for v in h[-3:]),
        avg(rivals),
        max(rivals, default=NA),
        recent(rivals),
        rating - recent(rivals),
        len(duels),
        len(seen),
        avg([a - b for a, b in duels]),
        avg([seen[-1].rank - r for k, r in seen[-1].field.participants.items() if k in opponents])
        if seen
        else NA,
        len(next_form),
        recent(next_form),
        avg(next_error),
        avg(next_form),
        *field[:-1],
        sum(r > rating for r in ratings),
        avg(ratings),
        sum(sorted(ratings)[-2:]) / 2 - rating,
    ]


def rate(values, key, weight=5, prior=0.1):
    return (sum(getattr(v, key) for v in values) + prior * weight) / (weight + len(values))


def query_venue(h, day, track, race, km, month, hour):
    venue = [v for v in h if v.field.track == track]
    season = [v for v in h if min(abs(month - v.field.month), 12 - abs(month - v.field.month)) <= 1]
    similar = [v for v in h if abs(km - v.distance) <= 200]
    auto = [v for v in h if v.field.form == 'RYHMALAHTO']
    volt = [v for v in h if v.field.form == 'TASOITUSAJO']
    back = [v for v in h if v.back]
    cold = [v for v in h if v.field.cold]
    heavy = [v for v in h if v.field.heavy]
    trips = [trip(a.field.xy, b.field.xy) for a, b in zip(h, h[1:]) if b.day >= day - 28]
    return [
        len(venue),
        rate(venue, 'win'),
        rate(venue, 'top', prior=0.3),
        rate(venue, 'rank', prior=0.5),
        med([v.km for v in venue if math.isfinite(v.km)]),
        int(track == h[-1].field.track),
        len(season),
        rate(season, 'win'),
        rate(season, 'rank', prior=0.5),
        month,
        hour,
        (day - 1) % 7,
        sum(abs(hour - v.field.hour) <= 2 for v in h),
        len(similar),
        rate(similar, 'rank', prior=0.5),
        trip(h[-1].field.xy, coordinate(race)),
        recent(trips),
        sum(trips),
        km - h[-1].distance,
        int(not similar),
        int(h[-1].field.form != race.get('startForm')),
        len(auto),
        rate(auto, 'rank', prior=0.5),
        rate(auto, 'broke', prior=0.2),
        len(volt),
        rate(volt, 'rank', prior=0.5),
        rate(volt, 'broke', prior=0.2),
        len(back),
        rate(back, 'rank', prior=0.5),
        len(cold),
        rate(cold, 'rank', prior=0.5),
        len(heavy),
        rate(heavy, 'rank', prior=0.5),
    ]


def query_gear(h):
    row = []
    for i in range(3):
        obs = [v for v in h if v.gear[i] is not None]
        on = [v for v in obs if v.gear[i]]
        off = [v for v in obs if not v.gear[i]]
        row.extend(
            [
                obs[-1].gear[i] if obs else NA,
                len(obs),
                len(on) / len(obs) if obs else NA,
                int(obs[-1].gear[i] != obs[-2].gear[i]) if len(obs) >= 2 else NA,
                rate(on, 'win'),
                rate(off, 'win'),
                rate(on, 'broke', prior=0.2),
                rate(off, 'broke', prior=0.2),
            ]
        )
    return row


def query_pace(h, lane, form, info, index):
    valid = [v for v in h if math.isfinite(v.leader)]
    first = [v for v in valid if v.leader]
    others = [v for v in valid if not v.leader]
    related = [v for v in valid if v.field.form == form]
    timed = [v for v in h if math.isfinite(v.field.opening) and math.isfinite(v.field.closing)]
    changes = [v.field.closing - v.field.opening for v in timed[-5:]]
    last_gaps = [v.field.closing - v.km for v in timed[-5:] if math.isfinite(v.km)]
    pace = [v.field.opening for v in first[-5:]]
    wins = [v for v in timed if v.win]
    ln, lp, hp, dp, est = info[index]
    rivals = [(x[4], j) for j, x in enumerate(info) if j != index]
    return [
        rate(valid, 'leader'),
        rate(related, 'leader'),
        ln,
        lp,
        hp,
        recent([v.leader for v in valid]),
        dp,
        med([v.field.opening for v in timed[-3:]]),
        med([v.field.closing for v in timed[-3:]]),
        rate(first, 'win'),
        rate(others, 'win'),
        avg(pace),
        avg(changes),
        recent(changes),
        avg(last_gaps),
        recent(last_gaps),
        sum(v.field.closing > v.field.opening for v in wins),
        sum(v.field.closing < v.field.opening for v in wins),
        est,
        est / sum(x[4] for x in info),
        est * math.prod(1 - p for p, j in rivals),
        sum(p for p, j in rivals),
        sum(p for p, j in rivals if lane[j] < lane[index]),
        sum(p for p, j in rivals if lane[j] > lane[index]),
        max(p for p, j in rivals),
    ]


def relative(rows, sink):
    """Separate block for within-field contrasts to test their marginal benefit."""
    result = [[] for _ in rows]
    for name, names in RELATIVE.items():
        for key in names:
            idx = COLUMNS[name].index(key)
            values = [r[name][idx] for r in rows]
            known = sorted(v for v in values if math.isfinite(v))
            mean = avg(known)
            for value, features in zip(values, result, strict=True):
                if math.isfinite(value):
                    features.extend(
                        [
                            value - mean,
                            (known.index(value) + 0.5 * known.count(value)) / len(known),
                            value - known[-1],
                        ]
                    )
                else:
                    features.extend([NA] * 3)
    for row in result:
        sink.append('relative', row)


def residual(group):
    # Estimate a track-day variant from runners' earlier comparable times.
    times = [f.kilometre_seconds(e.get('kilometerTime')) for e in group['starters']]
    rows = [
        t - v[16]
        for t, v, e in zip(times, group['x'], group['starters'], strict=True)
        if t and v[16] > 0 and not race_results.galloped(e) and race_results.outcome(e)['place']
    ]
    return med(rows) if len(rows) >= 3 else NA


def rating_performance(ability, others):
    # A one-bit change can break an exact tie and flip the within-field rank.
    # Use the same accumulation order as the other historical averages.
    return avg([1 / (1 + math.exp(other - ability)) for other in others])


class Sport:
    def __init__(self):
        self.forms = defaultdict(lambda: deque(maxlen=100))
        self.elo = defaultdict(float)
        self.front = defaultdict(lambda: [0, 0])

    def front_keys(self, e, form):
        return [(form, key, e.get(key)) for key in ('lane', 'horseId', 'driverId')]

    def chances(self, e, form):
        records = [self.front.get(key, (0, 0)) for key in self.front_keys(e, form)]
        (ln, ls), (hn, hs), (dn, ds) = records
        lane = (ls + 2) / (ln + 20)
        horse = (hs + 0.5) / (hn + 5)
        driver = (ds + 3) / (dn + 30)
        propensity = lane**0.8 * horse**0.75 * driver**0.35 / 0.1**0.9
        return ln, lane, horse, driver, min(0.95, propensity)

    def inputs(self, group, day, sink):
        date_iso, track, _ = group['key']
        race, entries = group['race'], group['starters']
        month, hour = int(date_iso[5:7]), int((race.get('plannedTime') or '-1')[:2])
        form = race['startForm']
        info = [self.chances(e, form) for e in entries]
        lane = [f.number(e.get('lane')) for e in entries]
        participants = {e['horseId'] for e in entries}
        ratings = [self.elo[e['horseId']] for e in entries]
        x = group['x']
        field = [
            int((x[:, 8] < 3).sum()),
            float(x[:, 8].mean()),
            float(x[:, 24].mean()),
            float(x[:, 26].mean()),
            float(x[:, 8].std()),
            ratings,
        ]
        rows = []
        for i, e in enumerate(entries):
            horse = e['horseId']
            h = list(self.forms[horse])
            distance = f.number(e.get('distance'))
            values = {name: [NA] * len(COLUMNS[name]) for name in ('form', 'speed', 'venue', 'gear')}
            if h:
                values.update(
                    form=query_form(h, day),
                    speed=query_speed(h, day, track),
                    venue=query_venue(h, day, track, race, distance, month, hour),
                    gear=query_gear(h),
                )
            values.update(
                grade=query_grade(h, day, race),
                market=query_market(h, day),
                rivals=query_rivals(h, participants - {horse}, ratings[i], field),
                pace=query_pace(h, lane, form, info, i),
            )
            for name, row in values.items():
                sink.append(name, row)
            rows.append(values)
        relative(rows, sink)

    def observe(self, g, day, variant):
        race, entries = g['race'], g['starters']
        iso, track, _ = g['key']
        leader = first_leader(race, entries)
        marks = race.get('marks') or []
        conditions = race.get('trackCondition') or ''
        n = len(entries)
        odds = predictions.market_probs(g)
        positions = [race_results.outcome(e)['place'] for e in entries]
        ranks = [(n - (pos or n)) / (n - 1) for pos in positions]
        times = [
            (f.kilometre_seconds(e.get('kilometerTime')) or NA) if pos else NA
            for e, pos in zip(entries, positions, strict=True)
        ]
        good = [t for t in times if math.isfinite(t)]
        midpoint = med(good)
        win = positions.index(1)
        win_time = seconds(entries[win].get('totalTime'))
        strengths = [self.elo[e['horseId']] for e in entries]
        field = Field(
            track,
            coordinate(race),
            int(iso[5:7]),
            int((race.get('plannedTime') or '-1')[:2]),
            race['startForm'],
            log_prize(race),
            avg(strengths),
            dict(zip((e['horseId'] for e in entries), ranks, strict=True)),
            'TALVI' in conditions,
            'RASKAS' in conditions,
            marks[0][0] if leader is not None else NA,
            marks[-1][0] if leader is not None else NA,
        )
        for i, e in enumerate(entries):
            h = e['horseId']
            share = odds[i] if odds else NA
            support = math.log(share * n) if odds else NA
            surprise = int(win == i) - share
            expected = rating_performance(strengths[i], strengths[:i] + strengths[i + 1 :])
            delta = (0.8 if len(self.forms[h]) < 6 else 0.5) * (ranks[i] - expected)
            self.elo[h] += delta
            if leader is not None:
                for key in self.front_keys(e, race['startForm']):
                    if rolling.valid_identity(key[-1]):
                        counter = self.front[key]
                        counter[0] += 1
                        counter[1] += int(i == leader)
            obs = Run(
                day,
                field,
                positions[i] or 0,
                ranks[i],
                int(win == i),
                int(0 < (positions[i] or 0) <= 3),
                int(race_results.galloped(e)),
                int(race_results.outcome(e)['kind'] == 'disqualified'),
                max(f.number(e.get('price')), 0),
                f.number(e.get('distance')),
                int(f.number(e.get('distance')) > f.number(race.get('baseDistance'))),
                int(i == leader) if leader is not None else NA,
                gear(e),
                times[i],
                times[i] - times[win],
                times[i] - midpoint,
                times[i] - variant,
                seconds(e.get('totalTime')) - win_time if positions[i] else NA,
                share,
                support,
                1 + sum(v > share for v in odds) if odds else NA,
                surprise,
                support + field.strength,
                delta,
            )
            if self.forms[h]:
                prior = self.forms[h][-1]
                prior.own_next = (ranks[i], surprise if odds else 0)
                prior.field.later += 1
                prior.field.later_strength += prior.own_next[0]
                prior.field.later_surprise += prior.own_next[1]
            self.forms[h].append(obs)


def settle(histories, groups, day):
    """Freeze a whole meeting's speed corrections before updating historical form."""
    effects = defaultdict(list)
    for group in groups:
        value = residual(group)
        if math.isfinite(value):
            effects[group['key'][1]].append((group['key'], value))
    for group in groups:
        others = [v for key, v in effects[group['key'][1]] if key != group['key']]
        variant = med(others) * len(others) / (len(others) + 3) if others else 0
        histories[rolling.division(group['race'])].observe(group, day, variant)


def build(data, source, *, bounded=False):
    histories = defaultdict(Sport)
    sink = Blocks(data, COLUMNS, bounded=bounded)
    count = 0
    for iso, batch in groupby(data.aligned(source), lambda g: g['key'][0]):
        day = date.fromisoformat(iso).toordinal()
        groups = list(batch)
        for group in groups:
            histories[rolling.division(group['race'])].inputs(group, day, sink)
            count += 1
            if count % 10000 == 0:
                print(count, iso, flush=True)
        settle(histories, [g for g in groups if not g.get('unlabelled')], day)
    sink.save()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('folder', type=Path)
    parser.add_argument('--bounded', action='store_true', help='Write numeric blocks in small batches')
    args = parser.parse_args()
    build(Dataset(args.folder), args.source, bounded=args.bounded)
