"""Compare development fits. Use only 2022–23 for temperature scaling before checking 2024."""

import argparse
import json
from pathlib import Path

from .dataset import Dataset
from .scoring import Period, summarize


def evaluate(data, root, folders):
    early = Period(data, '2022', '2024')
    later = Period(data, '2024', '2025')
    dev = Period(data, '2022', '2025')
    result = {}
    for folder in folders:
        for path in (root / folder).glob('*.json'):
            item = json.loads(path.read_text())
            if not item.get('metrics') or item.get('first') != dev.first or item.get('last') != dev.last:
                continue
            cfg = item['config']
            stem = path.with_suffix('')
            values = early.read(stem)
            weight = float(early.fit(values)[0])
            later_scores = later.read(stem)
            m = later.evaluate(later_scores * weight)
            raw = dev.evaluate(dev.read(stem))
            if abs(raw['hit'].sum() - item['metrics']['hits']) > 1e-4:
                raise ValueError(f'Hit count changed for {stem.name}')
            result[folder + '/' + path.stem] = dict(
                dev=summarize(raw),
                paired=summarize(raw, dev.paired),
                temperature=weight,
                last=summarize(m),
                last_paired=summarize(m, later.paired),
                train_seconds=item.get('seconds'),
                algorithm=cfg.get('kind', 'network'),
                label=cfg.get('label', 'win'),
                blocks=cfg.get('blocks'),
            )
    return result


def display(results, n=20):
    choices = sorted(results.items(), key=lambda kv: kv[1]['last']['loss'])
    for key, entry in choices[:n]:
        print(
            key,
            *(
                round(x, 5)
                for x in (
                    entry['dev']['hit'],
                    entry['dev']['loss'],
                    entry['last']['hit'],
                    entry['last']['loss'],
                    entry['last_paired']['hit'],
                    entry['temperature'],
                )
            ),
        )


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('experiments', nargs='+')
    args = parser.parse_args()
    runs = evaluate(Dataset(args.folder), args.folder.parent, args.experiments)
    with args.output.open('x', encoding='utf-8') as out:
        json.dump(runs, out, indent=2, allow_nan=False)
    print(len(runs), 'development score files')
    display(runs)
