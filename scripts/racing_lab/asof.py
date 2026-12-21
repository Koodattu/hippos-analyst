"""Erase all race-day outcomes, rebuild features, and compare them with retrospective inputs.

Local falsification test, not a reconstruction of last-minute scratches or corrections.
The private extract stays in the ignored experiment directory.
"""

import argparse
import gzip
import json
from copy import copy
from pathlib import Path

import numpy as np

from hippos_analyst import learning, rolling
from . import dataset, feedback, track_speed, weather_analysis

# The final active lineup is held fixed. No race-day equipment, actual weather,
# prices, split notes or finish fields survive this allowlist.
RACE = (
    'date trackCode startNumber plannedTime startType eventType monte startForm '
    'baseDistance firstPrice ceiling latitude longitude'
).split()
ENTRY = 'programNumber lane distance absent horseId driverId trainerId'.split()


def open_race(group):
    race = {k: group['race'].get(k) for k in RACE}
    race.update(status='0', marks=[])
    entries = [{k: e.get(k) for k in ENTRY} for e in group['entries']]
    return race, entries


def prepare(study, source, folder, day):
    folder.mkdir()
    target = folder / 'withheld.jsonl.gz'
    with gzip.open(source) as stream:
        if int(next(stream)) != study.info['source']:
            raise ValueError('Different input watermark')
    with gzip.open(target, 'xt', encoding='utf-8', compresslevel=1) as output:
        print(study.info['source'], file=output)
        for group in learning.read_private(source):
            stamp = group['key'][0]
            if stamp > day:
                break
            if stamp == day:
                if rolling.reason(group):
                    continue
                race, entries = open_race(group)
            else:
                race, entries = group['race'], group['entries']
            print(
                json.dumps([race, entries, group['signature']], separators=(',', ':'), allow_nan=False),
                file=output,
            )
    # A synthetic open card. The epoch sentinel is never interpreted as an actual observation.
    dataset.build(target, folder, day, captured=1)
    return check_rows(study, dataset.Dataset(folder))


def check_rows(study, data):
    day = data.info['before']
    first = study.cut(day)
    count = study.days.count(day)
    if not first or not count or len(data.races) != first + count or data.days != study.days[: first + count]:
        raise ValueError('Select a complete day with scheduled times for all races')
    if not np.all(data.labels[data.starts[first] :] == -1):
        raise ValueError('Current results leaked into labels')
    for a, b in zip(study.races[: first + count], data.races, strict=True):
        if any(a[k] != b[k] for k in ('key', 'signature', 'n')):
            raise ValueError('Active fields changed')
    return dict(day=day, history=first, fields=count, starters=int(len(data.ids) - data.starts[first]))


def speed(study, data):
    check_rows(study, data)
    w = weather_analysis.read_audit(study)
    stop = study.cut(data.info['before'])
    track_speed.run(data, {key: v[:stop] for key, v in w.items()}, data)


def misses(study, data):
    # Saved earlier model scores can span beyond the masked day. Validate
    # their full row counts, but compute residuals only on the prefix.
    check_rows(study, data)
    index = copy(study)
    index.info = dict(study.info, before=data.info['before'])
    index.labels = data.labels
    earlier = feedback.past_errors(index, study.folder.parent / 'walk')
    feedback.write_history(data, data.folder / 'withheld.jsonl.gz', earlier[: len(data.ids)])


def audit(study, data, blocks):
    stats = check_rows(study, data)
    begin = int(data.starts[stats['history']])
    if not np.array_equal(data.labels[:begin], study.labels[:begin]):
        raise ValueError('History changed')
    # Check every feature for all prior races and for the withheld date. The
    # raw event table and extended memory can only be read via earlier indices.
    widths = {}
    for key in sorted({*blocks, 'entities', 'history', 'sequence', 'archive'}):
        a, b = study.load(key), data.load(key)
        end = begin if key in ('sequence', 'archive') else len(data.ids)
        if b.shape[0] != len(data.ids) or b.shape[1:] != a.shape[1:]:
            raise ValueError('Unexpected shape for ' + key)
        for start in range(0, end, 8192):
            rows = slice(start, min(start + 8192, end))
            if not np.array_equal(a[rows], b[rows], equal_nan=True):
                raise ValueError(f'Input changed in {key}, rows {rows}')
        if key in blocks:
            widths[key] = b.shape[1]
    seq = data.load('sequence')
    h = data.load('history')[begin:]
    known = h[h >= 0]
    if (known >= begin).any() or (seq[known, 0] >= seq[begin, 0]).any():
        raise ValueError('Day-of information in memory')
    if not np.array_equal(
        seq[begin:, [0, -2, -1]], study.load('sequence')[begin : len(data.ids), [0, -2, -1]]
    ):
        raise ValueError('Role comparison keys or dates changed')
    return dict(**stats, widths=widths, columns=sum(widths.values()), pointers=len(known))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('study', type=Path)
    parser.add_argument('folder', type=Path)
    sub = parser.add_subparsers(dest='mode', required=True)
    init = sub.add_parser('prepare')
    init.add_argument('source', type=Path)
    init.add_argument('day')
    sub.add_parser('speed')
    sub.add_parser('misses')
    check = sub.add_parser('check')
    check.add_argument('output', type=Path)
    check.add_argument('blocks', nargs='+')
    args = parser.parse_args()
    base = dataset.Dataset(args.study)
    if args.mode == 'prepare':
        print(prepare(base, args.source, args.folder, args.day))
    elif args.mode == 'speed':
        speed(base, dataset.Dataset(args.folder))
    elif args.mode == 'misses':
        misses(base, dataset.Dataset(args.folder))
    else:
        result = audit(base, dataset.Dataset(args.folder), args.blocks)
        with args.output.open('x') as out:
            json.dump(result, out, indent=2, allow_nan=False)
        print(result)
