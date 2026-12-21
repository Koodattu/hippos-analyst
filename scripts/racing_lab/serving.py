"""Re-score private test cards with frozen weights on a CPU, without reading the full dataset.

The packer is offline. The runtime below consumes only the precomputed starter
features and a bounded history for those starters. No live database reads.
"""

import argparse
import hashlib
import json
import time
from pathlib import Path

import numpy as np
import torch

from . import ensemble, entities, neural
from .models import input_blocks, softmax


def prior(data, rows, indices, *, extended=True):
    """Only take result columns from strictly older starts. Strip absolute dates and IDs."""
    raw = data.load('sequence')
    valid = indices >= 0
    j = np.maximum(0, indices)
    extra = data.load('archive')[j] if extended else None
    return past_events(raw[rows, 0, None], raw[rows, None, -2:], raw[j], valid, extra)


def past_events(day, now, previous, valid, extra=None):
    age = day - previous[..., 0]
    if np.any(valid & (age <= 0)):
        raise ValueError('History contains current-day or later rows')
    same = (now == previous[..., -2:]) & (now != 0)
    attributes = previous[..., 1:-2]
    if extra is not None:
        attributes = np.concatenate((attributes, extra), axis=-1)
    result = np.concatenate(
        (attributes, np.log1p(age.clip(0))[..., None] / 5, same, valid[..., None]), axis=-1
    )
    result[~valid] = 0
    return result.astype('f')


def feature_pack(span, configs):
    data = span.data
    rows = np.arange(span.rows.start, span.rows.stop)
    keys = list(dict.fromkeys(k for cfg in configs for k in cfg['blocks']))
    result = {k: x[span.rows] for k, x in zip(keys, input_blocks(data, keys), strict=True)}
    result['sizes'] = span.sizes
    extended = any(cfg.get('memory') == 'extended' for cfg in configs)
    if any(cfg.get('memory') for cfg in configs):
        result['past'] = prior(data, rows, data.load('history')[rows], extended=extended)
    for key in {k for cfg in configs for k in cfg.get('links', ())}:
        dates = data.load('sequence')[:, 0]
        codes = data.load('entities')[:, entities.COLUMNS.index(key)]
        result['past_' + key] = prior(data, rows, entities.past_starts(dates, codes)[rows], extended=extended)
    return result


def path_for(root, name, suffix):
    path = (root / (name + suffix)).resolve()
    if not path.is_relative_to(root.resolve()):
        raise ValueError('Model path escapes the study')
    return path


def checksum(path):
    with path.open('rb') as src:
        return hashlib.file_digest(src, 'sha256').hexdigest()


def schema(data, configs):
    """Track ordered numeric columns as well as recurrent features."""
    from .probes import columns

    names = {k for cfg in configs for k in cfg['blocks']}
    if any(cfg.get('memory') for cfg in configs):
        names.add('sequence')
    if any(cfg.get('memory') == 'extended' for cfg in configs):
        names.add('archive')
    if any(not k.isidentifier() for k in names):
        raise ValueError('Unexpected block name')
    return {k: columns(data, k) for k in sorted(names)}


def export(span, root, groups, folder, params=None):
    """Inputs and reference outputs use separate files. The latter are only for parity tests."""
    folder.mkdir(parents=True)
    metadata = {}
    reference = {}
    for key, files in groups.items():
        for name in files:
            meta = json.loads(path_for(root, name, '.json').read_text())
            cfg = meta['config']
            if meta['first'] != span.first or meta['last'] < span.last:
                raise ValueError('Expected predictions from the matching forecast origin')
            if cfg.get('no_prices') or cfg.get('omit') or cfg.get('categories'):
                raise ValueError('Unsupported projected or category inputs')
            suffix = {'net': '.pt', 'cat': '.cbm'}.get(key, '.txt')
            if key == 'cat' and cfg.get('kind') != 'cat':
                raise ValueError('Expected the CatBoost ranking model')
            path = path_for(root, name, suffix)
            metadata[name] = dict(config=cfg, sha256=checksum(path), suffix=suffix)
            reference[name] = span.read(root / name)
            if key == 'net':
                reference[name] = np.column_stack(
                    [
                        reference[name],
                        *[
                            span.read(root / name, k)
                            for k in ('second', 'third', 'lead', 'gallop', 'dq', 'teacher')
                        ],
                    ]
                )
    configs = [m['config'] for m in metadata.values()]
    pack = feature_pack(span, configs)
    np.savez_compressed(folder / 'input.npz', **pack)
    np.savez_compressed(folder / 'parity.npz', **reference)
    with (folder / 'manifest.json').open('x') as out:
        json.dump(
            dict(
                groups=groups,
                models=metadata,
                parameters=params,
                n=len(span.sizes),
                schema=schema(span.data, configs),
                first=span.days[0],
                last=span.days[-1],
            ),
            out,
            allow_nan=False,
            indent=2,
        )


class Network:
    def __init__(self, path, cfg):
        self.cfg = cfg
        state = torch.load(path, weights_only=True, map_location='cpu')
        self.scale = tuple(x.numpy() for x in state['scale'])
        self.past = tuple(x.numpy() for x in state['history_scale'])
        # A model trained at a different cutoff may have different scaling,
        # even if it reads exactly the same columns.
        self.input_key = (
            tuple(cfg['blocks']),
            cfg['preprocess'],
            cfg.get('compact', False),
            tuple(x.tobytes() for x in self.scale),
        )
        self.history_key = tuple(x.tobytes() for x in self.past)
        memory = 2 * len(self.past[0]) + 4 if self.past else 0
        self.model = neural.FieldNet(
            len(self.scale[0]) * 2,
            cfg['hidden'],
            cfg['dropout'],
            cfg['context'],
            memory,
            cfg['teacher'],
            relation_count=len(cfg['links']),
            attentive=cfg['attentive'],
            members=cfg.get('members', 1),
            bends=cfg.get('bends', 0.0),
            residual=cfg.get('residual', 0.0),
        )
        self.model.load_state_dict(state['state'])
        self.model.eval()

    def history(self, table, index):
        width = len(self.past[0])
        x = neural.normalize(table[:, :, :width].reshape(-1, width), self.past)
        x = np.concatenate((x.reshape(*table.shape[:2], -1), table[:, :, -4:]), axis=-1)
        return torch.as_tensor(x * table[:, :, -1:])[index]

    def prepare(self, features):
        x = np.column_stack([features[k] for k in self.cfg['blocks']])
        x = neural.transform(x, self.cfg['blocks'], self.cfg['preprocess'])
        if self.cfg.get('compact'):
            return neural.unpack(torch.as_tensor(neural.pack(x, self.scale)))
        return torch.as_tensor(neural.normalize(x, self.scale))

    def __call__(self, features, rows, valid, cache):
        if self.input_key not in cache:
            cache[self.input_key] = self.prepare(features)[rows]

        def events(source):
            key = source, self.history_key
            if key not in cache:
                cache[key] = self.history(features[source], rows)
            return cache[key]

        history = events('past') if self.past else None
        related = [events('past_' + k) for k in self.cfg['links']]
        with torch.inference_mode():
            output = self.model(cache[self.input_key], valid, history, related=related)
        return output[valid].numpy().astype('d')


class Runtime:
    def __init__(self, root, folder):
        self.info = json.loads((folder / 'manifest.json').read_text())
        self.models = {}
        for name, meta in self.info['models'].items():
            file = path_for(root, name, meta['suffix'])
            if checksum(file) != meta['sha256']:
                raise ValueError('Model digest mismatch')
            if meta['suffix'] == '.pt':
                self.models[name] = Network(file, meta['config'])
            elif meta['suffix'] == '.cbm':
                from catboost import CatBoostRanker

                model = CatBoostRanker()
                model.load_model(str(file))
                self.models[name] = model
            else:
                import lightgbm as lgb

                self.models[name] = lgb.Booster(model_file=str(file))

    def from_matrix(self, span):
        """Predict from independently rebuilt features. No saved scores or example inputs."""
        data = span.data
        configs = [model['config'] for model in self.info['models'].values()]
        if span.first != data.cut(data.info['before']) or any(
            cfg['source'] != data.info['source']
            or cfg['start'] != data.info['before']
            or span.days[-1] >= cfg['end']
            for cfg in configs
        ):
            raise ValueError('Wrong archive or model origin')
        if self.info.get('schema') != schema(data, configs):
            raise ValueError('Model feature names or order changed')
        return self.predict(feature_pack(span, configs))

    def predict(self, features, *, winner_only=False):
        sizes = features['sizes']
        offsets = np.arange(sizes.max())
        mask = offsets < sizes[:, None]
        index = (np.cumsum(sizes) - sizes)[:, None] + offsets
        rows = torch.as_tensor(np.where(mask, index, 0))
        valid = torch.as_tensor(mask)
        params = self.info['parameters']
        # Scope shared inputs to this one request. A new card can revise
        # history, drivers or withdrawals even if every field size is unchanged.
        raw, groups, matrices, prepared = {}, {}, {}, {}
        for key, files in self.info['groups'].items():
            if winner_only and params and key != 'net' and key not in params['win']:
                continue
            for name in files:
                model = self.models[name]
                if key == 'net':
                    raw[name] = model(features, rows, valid, prepared)
                    continue
                keys = tuple(self.info['models'][name]['config']['blocks'])
                if keys not in matrices:
                    matrices[keys] = np.column_stack([features[k] for k in keys])
                x = matrices[keys]
                if key == 'cat':
                    raw[name] = model.predict(x, thread_count=1)
                else:
                    raw[name] = model.predict(x, raw_score=True, num_threads=1)
            mean = np.mean([raw[name] for name in files], axis=0)
            if key == 'net':
                for i, k in enumerate(('net', 'second', 'third', 'lead', 'gallop', 'dq', 'teacher')):
                    groups[k] = mean[:, i]
            else:
                groups[key] = mean
        if params and winner_only:
            probs = {'win': softmax(ensemble.combine(params['win'], groups), sizes)}
        elif params:
            probs = ensemble.predict(params, groups, sizes)
        else:
            probs = {'win': softmax(groups['cat' if 'cat' in groups else 'net'], sizes)}
        return raw, probs


def check_fit(raw, reference):
    if set(raw) != set(reference):
        raise ValueError('Missing score comparison')
    worst = 0.0
    for name, y in raw.items():
        np.testing.assert_allclose(y, reference[name], atol=2e-4, rtol=2.0e-5)
        worst = max(worst, float(np.max(np.abs(y - reference[name]))))
    return worst


def measure(root, folder, repeats):
    start = time.perf_counter()
    torch.set_num_threads(1)
    runtime = Runtime(root, folder)
    with np.load(folder / 'input.npz', allow_pickle=False) as src:
        features = dict(src)
    raw, forecast = runtime.predict(features)
    elapsed = time.perf_counter() - start
    with np.load(folder / 'parity.npz', allow_pickle=False) as reference:
        error = check_fit(raw, reference)
    sizes = features['sizes']
    edges = np.r_[0, np.cumsum(sizes)]
    samples = [
        dict({k: x[a:b] for k, x in features.items() if k != 'sizes'}, sizes=sizes[i : i + 1])
        for i, (a, b) in enumerate(zip(edges[:-1], edges[1:], strict=True))
    ]
    result = dict(
        load_and_score_seconds=elapsed,
        peak_logit_difference=error,
        races=len(sizes),
        starters=len(forecast['win']),
        model_bytes=sum(
            path_for(root, k, m['suffix']).stat().st_size for k, m in runtime.info['models'].items()
        ),
    )
    times = {'field': [], 'batch': []}

    def timed(key, card, a, b):
        t = time.perf_counter()
        _, response = runtime.predict(card, winner_only=key.startswith('winner'))
        times[key].append((time.perf_counter() - t) * 1000)
        for k, v in response.items():
            np.testing.assert_allclose(v, forecast[k][a:b], atol=1.0e-5, rtol=1.0e-4)

    if runtime.info['parameters']:
        times.update(winner_field=[], winner_batch=[])
    for i in range(repeats):
        k = i % len(samples)
        timed('field', samples[k], edges[k], edges[k + 1])
        timed('batch', features, 0, edges[-1])
        if 'winner_field' in times:
            timed('winner_field', samples[k], edges[k], edges[k + 1])
            timed('winner_batch', features, 0, edges[-1])
    for k, s in times.items():
        result[k] = dict(n=len(s), median_ms=float(np.median(s)), p95_ms=float(np.quantile(s, 0.95)))
    status = Path('/proc/self/status')
    if status.exists():
        peak = next(line for line in status.read_text().splitlines() if line.startswith('VmHWM'))
        result['peak_rss_kib'] = int(peak.split()[1])
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root', type=Path)
    parser.add_argument('folder', type=Path)
    parser.add_argument('--repeats', default=100, type=int)
    parser.add_argument(
        '--forecast',
        type=Path,
        nargs=2,
        metavar=('MATRIX', 'OUTPUT'),
        help='Score the open fields from rebuilt features instead of benchmarking',
    )
    args = parser.parse_args()
    if args.forecast:
        from . import preview
        from .dataset import Dataset

        torch.set_num_threads(1)
        span = preview.unlabelled(Dataset(args.forecast[0]))
        engine = Runtime(args.root, args.folder)
        _, probs = engine.from_matrix(span)
        preview.save(span, probs, args.forecast[1])
    else:
        print(json.dumps(measure(args.root, args.folder, args.repeats), indent=2))
