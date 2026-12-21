"""Rebuild form on CPU. Compare core features or score new fields with the portable network.

The portable run reads an earlier private capture and a model. It has no need
for historical feature matrices or live services. It excludes SQLite and HTTP.
"""

import argparse
import gzip
import json
import time
from collections import defaultdict, deque
from datetime import date
from itertools import groupby
from pathlib import Path

import numpy as np

from hippos_analyst import learning, predictions, rolling
from . import dataset, history, memory, sport, strength


class Card:
    def __init__(self):
        self.columns = defaultdict(list)

    def append(self, name, values):
        self.columns[name].append(values)


class Events:
    """Only keep the latest starts per horse, breed and discipline."""

    def __init__(self):
        self.table = defaultdict(lambda: deque(maxlen=history.LOOKBACK))
        self.book = strength.FormBook()

    def observe(self, g, day):
        self.book.observe(g, day)
        div = rolling.division(g['race'])
        leader = dataset.first_leader(g['race'], g['starters'])
        market = predictions.market_probs(g)
        for i, e in enumerate(g['starters']):
            row = history.event(g, day, i, leader, market)
            self.table[div, e['horseId']].append(np.asarray(row, dtype='f'))

    def augment(self, g, day, features):
        from .serving import past_events

        div = rolling.division(g['race'])
        n = len(g['starters'])
        features['sizes'] = np.array([n], dtype='i')
        draw = memory.draw_features(g['x'], np.array([0]), features['sizes'], features['pace'][:, 19])
        features['draw'] = np.column_stack(list(draw.values())).astype('f')
        past = np.zeros((n, history.LOOKBACK, len(history.COLUMNS['sequence'])), dtype='f')
        roles = np.empty((n, 1, 2), dtype='f')
        for i, e in enumerate(g['starters']):
            previous = self.table.get((div, e['horseId']))
            if previous:
                past[i, -len(previous) :] = list(previous)
            roles[i, 0] = e.get('driverId') or 0, e.get('trainerId') or 0
        features['past'] = past_events(np.float32(day), roles, past, past[..., 0] > 0)


def replay(source, folder, repeats, bundle=None):
    before = time.perf_counter()
    info = json.loads((folder / 'info.json').read_text())
    with gzip.open(source) as stream:
        if int(next(stream)) != info['source']:
            raise ValueError('Input watermark changed')
    base = rolling.History()
    form = defaultdict(sport.Sport)
    events = Events() if bundle else None
    settled, starters, future = 0, 0, []
    cutoff = info['before']
    for iso, batch in groupby(learning.read_private(source), lambda g: g['key'][0]):
        day = date.fromisoformat(iso).toordinal()
        groups = []
        for g in batch:
            if iso >= cutoff:
                if dataset.preview(g, cutoff, info['captured']):
                    g['starters'] = [e for e in g['entries'] if not e.get('absent')]
                    future.append((g, day))
            elif not rolling.reason(g):
                g['starters'] = [e for e in g['entries'] if not e.get('absent')]
                g['x'] = np.asarray(base.inputs(g, day), dtype='f')
                starters += len(g['starters'])
                groups.append(g)
        for g in groups:
            base.observe(g, day)
            if events:
                events.observe(g, day)
        sport.settle(form, groups, day)
        settled += len(groups)
    elapsed = time.perf_counter() - before
    if not future or settled != info['counts']['eligible']:
        raise ValueError('Incomplete preview input')
    if events:
        from . import serving

        serving.torch.set_num_threads(1)
        engine = serving.Runtime(bundle.parent, bundle)
        estimates = defaultdict(list)
        if any(
            m['config']['source'] != info['source'] or m['config']['start'] != cutoff
            for m in engine.info['models'].values()
        ):
            raise ValueError('Model and archive horizons disagree')
    else:
        expected = {
            key: np.load(folder / (key + '.npy'), mmap_mode='r', allow_pickle=False)[starters:]
            for key in ('base', *sport.COLUMNS)
        }
    times, totals = [], []
    for run in range(repeats):
        j = 0
        per_race = []
        for g, day in future:
            t = time.perf_counter()
            card = Card()
            g['x'] = np.asarray(base.inputs(g, day), dtype='f')
            form[rolling.division(g['race'])].inputs(g, day, card)
            if events:
                events.book.inputs(g, day, card)
            rows = {k: np.asarray(v, dtype='f') for k, v in card.columns.items()}
            rows['base'] = g['x']
            if events:
                events.augment(g, day, rows)
                raw, probs = engine.predict(rows)
            per_race.append((time.perf_counter() - t) * 1e3)
            n = len(g['starters'])
            if events:
                if not np.isclose(probs['win'].sum(), 1):
                    raise ValueError('Invalid win probabilities')
                if run == repeats - 1:
                    for name, v in raw.items():
                        estimates[name].append(v)
            elif run in (0, repeats - 1):
                for key, table in expected.items():
                    np.testing.assert_array_equal(rows[key], table[j : j + n])
            j += n
        if j + starters != info['runners']:
            raise ValueError('Card count changed')
        times.extend(per_race)
        totals.append(sum(per_race))
    result = dict(
        settled=settled,
        history_seconds=elapsed,
        fields=len(future),
        rows=j,
        columns=sum(t.shape[1] for k, t in rows.items() if k not in ('sizes', 'past')),
        single_ms=np.quantile(times, [0.5, 0.95]).tolist(),
        serial_ms=np.quantile(totals, [0.5, 0.95]).tolist(),
        repeats=repeats,
    )
    if events:
        predictions_by_name = {k: np.concatenate(v) for k, v in estimates.items()}
        # Reference outputs are opened only after the actual predictions are complete.
        with np.load(bundle / 'parity.npz', allow_pickle=False) as reference:
            result['max_logit_error'] = serving.check_fit(predictions_by_name, reference)
            sizes = [len(g['starters']) for g, _ in future]

            def picks(z):
                return [int(np.argmax(v)) for v in np.split(z[:, 0], np.cumsum(sizes)[:-1])]

            for name, v in predictions_by_name.items():
                if picks(v) != picks(reference[name]):
                    raise ValueError('Winner pick changed during CPU replay')
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('folder', type=Path)
    parser.add_argument('--repeats', type=int, default=30)
    parser.add_argument('--bundle', type=Path, help='Portable network for full pre-race inference')
    args = parser.parse_args()
    result = replay(args.source, args.folder, args.repeats, args.bundle)
    status = Path('/proc/self/status')
    if status.exists():
        line = next(row for row in status.read_text().splitlines() if row.startswith('VmHWM'))
        result['rss_kib'] = int(line.split()[1])
    print(json.dumps(result, indent=2))
