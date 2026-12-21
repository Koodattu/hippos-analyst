"""Learn horse, driver and trainer effects jointly from past fields, by division.

A strong driver can be booked for already strong horses. Credit each member
only for the part of the surprise consistent with its uncertainty, reducing
the credit as the sample grows. The two independent signals measure racing
form and the public's assessment in earlier complete books.
"""

import argparse
from pathlib import Path

import numpy as np

from .blocks import Blocks
from .dataset import Dataset
from .entities import COLUMNS as ROLES

STATS = (
    'horse driver trainer uncertainty driver_uncertainty trainer_uncertainty '
    'field_advantage vs_best best_rival strength public_class_gap change_team '
    'latest_error last_driver last_trainer'
).split()
COLUMNS = dict(ratings=[s + '_' + name for s in ('performance', 'support') for name in STATS])


def center(values, starts, index, sizes):
    return values - (np.add.reduceat(values, starts, axis=0) / sizes[:, None])[index]


class Ratings:
    def __init__(self, maximum):
        self.offset = np.r_[0, np.cumsum(maximum + 1)[:-1]]
        shape = (sum(maximum + 1), 2)
        self.mean = np.zeros(shape)
        self.information = np.zeros(shape)
        self.last = np.zeros(shape[0])
        self.previous = np.full((*shape, 3), np.nan)
        self.day = 0

    def daily(self, day, ids, starts, cost, grade, targets):
        if not (day == day[0]).all() or day[0] <= self.day:
            raise ValueError('Update only once after the whole day')
        self.day = day[0]
        sizes = np.diff(np.r_[starts, len(ids)])
        field = np.repeat(np.arange(len(starts)), sizes)
        keys = ids + self.offset
        known = (ids != 0)[:, :, None]
        age = day[:, None] - self.last[keys]
        # Faster decay and greater initial uncertainty for the horse.
        decay = np.exp2(-age / [240, 720, 480])[:, :, None]
        scale = np.array([1.2, 0.15, 0.20])[None, :, None]
        var = scale * (1 - decay**2) + decay**2 / (1 / scale + self.information[keys])
        mean = self.mean[keys] * decay
        # Class anchors unraced horses, without permanently identifying a horse with a purse.
        mean[:, 0] += grade[:, None] * (1 - decay[:, 0])
        strength = mean.sum(axis=1) - cost[:, None]
        expected = center(strength, starts, field, sizes)
        best = np.maximum.reduceat(strength, starts, axis=0)[field]
        second = np.maximum.reduceat(np.where(strength == best, -np.inf, strength), starts, axis=0)[field]
        single = np.add.reduceat((strength == best).astype(int), starts, axis=0)[field] == 1
        rival = np.where((strength == best) & single, second, best)
        last = self.previous[keys[:, 0]]
        team = mean[:, 1:].sum(axis=1) - last[:, :, 1:].sum(axis=2)
        features = np.concatenate(
            (
                mean.transpose(0, 2, 1),
                var.transpose(0, 2, 1),
                np.stack(
                    (expected, strength - rival, rival, strength, strength - grade[:, None], team), axis=2
                ),
                last,
            ),
            axis=2,
        )
        # All outcomes enter below this line. Multiple starts of one connection on the same
        # day contribute independent evidence, each against the same morning prior.
        observed = np.isfinite(targets)
        residual = np.where(observed, (targets - expected).clip(-3, 3), 0)
        noise = [1.9, 0.55] + var.sum(axis=1, keepdims=True) - var
        precision = known * observed[:, None, :] / noise
        self.mean[keys] = mean * known
        self.information[keys] = 1 / var - 1 / scale
        self.last[keys] = self.day
        which, inverse = np.unique(keys.ravel(), return_inverse=True)
        extra = np.zeros((len(which), 2))
        shift = np.zeros_like(extra)
        np.add.at(extra, inverse, precision.reshape(-1, 2))
        np.add.at(shift, inverse, (precision * residual[:, None]).reshape(-1, 2))
        initial = np.zeros_like(extra)
        initial[inverse] = (1 / var).reshape(-1, 2)
        self.mean[which] += shift / (initial + extra)
        self.information[which] += extra
        self.previous[keys[:, 0]] = np.stack(
            (np.where(observed, residual, np.nan), mean[:, 1], mean[:, 2]), axis=2
        )
        return features.reshape(len(ids), -1)


def build(data):
    ids = data.load('entities')[:, [ROLES.index(s) for s in ('horse', 'driver', 'trainer')]]
    if np.any(ids[:, 0] == 0):
        raise ValueError('Missing horse')
    day = data.load('sequence')[:, 0]
    starts = data.starts[:-1]
    normal = np.array([r['form'] == 'RYHMALAHTO' for r in data.races])[data.ids]
    cost = normal * ((data.base[:, 0] - 4) * 0.075).clip(0, 0.6)
    cost += 46 * data.base[:, 2].clip(0) / data.base[:, 1].clip(1000)
    grade = np.nan_to_num(data.load('grade')[:, 2] - np.log(1000)).clip(-2, 2)
    result = data.load('sequence')[:, 1]
    public = data.label('market')
    targets = np.column_stack((3.6 * (0.5 - result), np.where(public > 0, np.log(public.clip(1e-8)), np.nan)))
    targets = center(targets, starts, data.ids, data.sizes)
    edges = np.r_[0, np.flatnonzero(day[1:] != day[:-1]) + 1, len(ids)]
    ratings = Ratings(ids.max(axis=0))
    table = np.empty((len(ids), len(COLUMNS['ratings'])), dtype='f')
    for a, b in zip(edges, edges[1:]):
        rows = slice(a, b)
        first, last = data.ids[a], data.ids[b - 1] + 1
        table[rows] = ratings.daily(
            day[rows], ids[rows], starts[first:last] - a, cost[rows], grade[rows], targets[rows]
        )
    sink = Blocks(data, COLUMNS)
    sink.values['ratings'].frombytes(table.tobytes())
    sink.save()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    build(Dataset(parser.parse_args().folder))
