"""Private, read-only matrix for offline experiments. Outcomes never enter feature selection."""

import argparse
import gzip
import json
from array import array
from collections import Counter
from pathlib import Path

import numpy as np

from hippos_analyst import learning, prediction_features as f, predictions, race_results, rolling
from . import podium

OUTCOMES = ('win', 'position', 'place', 'market', 'gallop', 'dq', 'lead', 'nonfinish', 'profile')
BASE = (
    'lane distance handicap field_size start_form mounted breed rating horse_n horse_win '
    'rest wins5 finish5 last_finish breaks5 km_best km_mean km_n past_odds5 past_odds '
    'earnings earnings5 earnings_last driver_n driver_win trainer_n trainer_win type '
    'rel_rating rel_win rel_finish rel_best rel_km rel_odds5 rel_odds rel_earnings '
    'rel_driver rel_trainer hd_n hd_rate dt_n dt_rate ht_n ht_rate'
).split()


def save_matrix(path, values, ncols):
    with path.open('xb') as f:
        np.save(f, np.frombuffer(values, dtype=np.float32).reshape(-1, ncols), allow_pickle=False)


def first_leader(race, starters):
    marks = race.get('marks') or []
    if not 2 <= len(marks) <= 5 or not marks[0][1]:
        return None
    ids = [str(e['programNumber']) for e in starters]
    return ids.index(marks[0][1]) if marks[0][1] in ids else None


def preview(group, before, captured):
    """Unlabelled research cards from one offline capture, without assuming live freshness."""
    if not captured or group['key'][0] < before:
        return False
    r, entries = group['race'], group['entries']
    stamp = f.scheduled_at(r)
    return (
        r.get('status') == '0'
        and rolling.supported(r)
        and stamp is not None
        and stamp > captured + 300
        and len({e['horseId'] for e in entries}) == len(entries)
        and sum(not e.get('absent') for e in entries) >= 2
        and all(str(e.get('placing') or '0') == '0' and not e.get('disqualifiedCode') for e in entries)
    )


def build(source, folder, before, captured=None):
    folder.mkdir(exist_ok=True, parents=True)
    stats = Counter()
    x, y = array('f'), array('f')
    with gzip.open(source) as stream:
        watermark = int(next(stream))
    records = (
        g for g in learning.read_private(source) if g['key'][0] < before or preview(g, before, captured)
    )
    eligible = rolling.stream(records, lambda g: not g['reason'] or g['key'][0] >= before, stats)
    with (folder / 'races.jsonl').open('x', encoding='utf-8') as out:
        for g in eligible:
            r, entries = g['race'], g['starters']
            future = g['key'][0] >= before
            if future:
                winner = order = lead = odds = None
            else:
                (winner,) = [i for i, e in enumerate(entries) if race_results.winner(e)]
                order = podium.finish(entries)
                lead = first_leader(r, entries)
                odds = predictions.market_probs(g)
            prior = r.get('before', {})
            meta = dict(
                key=g['key'],
                signature=g['signature'],
                n=len(entries),
                kind=r['startType'],
                breed=r['eventType'],
                monte=r['monte'],
                form=r['startForm'],
                distance=r['baseDistance'],
                winner=winner,
                podium=order,
                market=odds is not None,
                leader=lead,
                before=bool(prior),
                same=prior.get('same', False),
                profiles=sum(bool(e.get('born')) for e in entries),
            )
            if future:
                meta.update(unlabelled=True, numbers=[str(e['programNumber']) for e in entries])
            print(json.dumps(meta, separators=(',', ':')), file=out)
            for i, (e, row) in enumerate(zip(entries, g['x'], strict=True)):
                result = race_results.outcome(e)
                if len(row) != len(BASE):
                    raise ValueError('Production inputs changed')
                x.extend(row)
                if future:
                    y.extend([-1] * len(OUTCOMES))
                    continue
                y.extend(
                    (
                        int(i == winner),
                        result['place'] or 0,
                        int(i in order) if order else -1,
                        odds[i] if odds else -1,
                        int(race_results.galloped(e)),
                        int(result['kind'] == 'disqualified'),
                        int(i == lead) if lead is not None else -1,
                        int(result['kind'] == 'nonfinish'),
                        int(bool(e.get('born'))),
                    )
                )
    save_matrix(folder / 'base.npy', x, len(BASE))
    save_matrix(folder / 'labels.npy', y, len(OUTCOMES))
    summary = dict(
        source=watermark,
        before=before,
        counts=stats,
        runners=len(x) // len(BASE),
        features=BASE,
        labels=OUTCOMES,
    )
    if captured:
        summary['captured'] = captured
    with (folder / 'info.json').open('x', encoding='utf-8') as f:
        json.dump(summary, f, indent=2)
    return summary


class Dataset:
    def __init__(self, folder, *, training_only=False):
        self.folder = Path(folder)
        self.info = json.loads((self.folder / 'info.json').read_text())
        with (self.folder / 'races.jsonl').open(encoding='utf-8') as file:
            races = map(json.loads, file)
            if training_only:
                # The CPU trainer needs dates, sizes and optional discipline filters only.
                self.races = [
                    dict(key=(r['key'][0],), n=r['n'], breed=r['breed'], monte=r['monte']) for r in races
                ]
            else:
                self.races = list(races)
        self.base = self.load('base')
        self.labels = self.load('labels')
        self.sizes = np.array([r['n'] for r in self.races], dtype=np.int32)
        self.starts = np.r_[0, np.cumsum(self.sizes)]
        self.days = [r['key'][0] for r in self.races]
        self.ids = np.repeat(np.arange(len(self.sizes), dtype=np.int32), self.sizes)
        if (
            self.days != sorted(self.days)
            or len(self.base) != len(self.ids)
            or len(self.labels) != len(self.ids)
            or self.info['features'] != BASE
            or tuple(self.info['labels']) != OUTCOMES
        ):
            raise ValueError('Inconsistent experiment data')

    def load(self, name):
        return np.load(self.folder / (name + '.npy'), allow_pickle=False, mmap_mode='r')

    def cut(self, day):
        from bisect import bisect_left

        return bisect_left(self.days, day)

    def label(self, name):
        return self.labels[:, OUTCOMES.index(name)]

    def aligned(self, source):
        with gzip.open(source) as stream:
            if int(next(stream)) != self.info['source']:
                raise ValueError('Input watermark changed')
        index = 0
        for g in learning.read_private(source):
            future = g['key'][0] >= self.info['before']
            if future and not self.info.get('captured'):
                break
            if future and not preview(g, self.info['before'], self.info['captured']):
                continue
            if not future and rolling.reason(g):
                continue
            g['unlabelled'] = future
            race = self.races[index]
            g['starters'] = [e for e in g['entries'] if not e.get('absent')]
            if (
                race['signature'] != g['signature']
                or tuple(race['key']) != g['key']
                or race['n'] != len(g['starters'])
            ):
                raise ValueError('Feature rows changed')
            g['x'] = self.base[self.starts[index] : self.starts[index + 1]]
            yield g
            index += 1
        if index != len(self.races):
            raise ValueError('Input truncated')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('folder', type=Path)
    parser.add_argument('--before', required=True)
    parser.add_argument(
        '--include-preview',
        action='store_true',
        help='Also include cards that were open at the local source file timestamp',
    )
    args = parser.parse_args()
    print(
        build(
            args.source,
            args.folder,
            args.before,
            args.source.stat().st_mtime if args.include_preview else None,
        )
    )
