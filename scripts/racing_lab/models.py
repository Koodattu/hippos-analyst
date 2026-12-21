"""Train grouped, frozen challengers. Input columns are selected by block, never from outcomes."""

import argparse
import json
import time
from pathlib import Path

import numpy as np

from .dataset import Dataset

THREADS = 5


def softmax(scores, sizes):
    """Stable probabilities summing to one in each field."""
    start = np.r_[0, np.cumsum(sizes)[:-1]]
    z = np.asarray(scores, dtype=np.float64)
    weight = np.exp(z - np.repeat(np.maximum.reduceat(z, start), sizes))
    return weight / np.repeat(np.add.reduceat(weight, start), sizes)


def targets(data, label):
    if label in ('blend', 'teacher'):
        # Half / double weight for the historical implied distribution where the book is complete.
        prior = data.label('market')
        w = 0.5 if label == 'blend' else 2.0
        return np.where(prior > 0, (data.label('win') + w * prior) / (1 + w), data.label('win'))
    if label == 'ordered':
        return np.where(data.label('place') >= 0, data.label('position'), data.label('win'))
    if label == 'graded':
        pos = data.label('position')
        return np.where(pos > 0, np.maximum(0, 4 - pos), 0)
    if label == 'clean':
        clean = (data.label('dq') + data.label('gallop') + data.label('nonfinish')) == 0
        win = data.label('win')
        valid = np.add.reduceat(clean * win, data.starts[:-1]) == 1
        return np.where(clean & valid[data.ids], win, -1)
    if label == 'incident':
        return np.maximum(data.label('dq'), data.label('gallop'))
    if label in ('finishes', 'break_finisher'):
        completed = (data.label('dq') + data.label('nonfinish')) == 0
        if label == 'finishes':
            return completed.astype('f')
        return np.where(completed, data.label('gallop'), -1)
    return data.label(label)


def without_prices(name, cols):
    """Negative control. Also remove indirect evidence like past errors versus the favourite."""
    excluded = {
        'base': {'past_odds5', 'past_odds', 'rel_odds5', 'rel_odds'},
        'rivals': {'next_surprise'},
        'ability': {
            'market',
            'market_relative',
            'best_market',
            'last_market',
            'last_miss',
            'last_miss_mean',
            'market_peak',
            'ceiling_gap',
            'move_market',
        },
        'bridge': {'price'},
        'transfer': {'price'},
    }
    if name == 'market':
        return []
    if name == 'relative':
        return [
            i
            for i, k in enumerate(cols)
            if not k.startswith(
                ('weighted_support_', 'median_market_rank_', 'recent_implied_level_', 'max_share_')
            )
        ]
    if name == 'selection':
        return [i for i, k in enumerate(cols) if k.endswith(('_n', '_strength', '_clock'))]
    if name not in {
        *excluded,
        'pairs',
        'people',
        'grade',
        'form',
        'gear',
        'speed',
        'pace',
        'risk',
        'qualifying',
        'decisions',
        'venue',
        'context',
        'draw',
        'extended_marks',
        'faults',
        'clocks',
        'pony',
        'simulation',
        'absences',
        'circuit',
        'draw_bias',
        'time_raw',
        'time_going',
        'time_meeting',
    }:
        raise ValueError(f'No price-free projection for {name}')
    return [i for i, k in enumerate(cols) if k not in excluded.get(name, ()) and not k.endswith('_surprise')]


def check_origin(data, blocks, first):
    """Fixed feature selection has a date of its own. It cannot travel back to earlier folds."""
    if not blocks or len(set(blocks)) != len(blocks):
        raise ValueError('Expected distinct feature groups')
    if {'essential', 'additional'}.intersection(blocks) and first < data.cut('2022'):
        raise ValueError('The compressed feature set was chosen on pre-2022 races')
    if data.info.get('captured') and first > data.cut(data.info['before']):
        raise ValueError('Unlabelled cards cannot enter training')


def input_blocks(data, blocks, no_prices=False, limit=None):
    if any(
        not name.isidentifier() or name in ('sequence', 'history', 'labels', 'archive', 'entities')
        for name in blocks
    ):
        raise ValueError('Only pre-race feature blocks are accepted')
    if blocks == ['base'] and not no_prices:
        yield data.base[:limit]
        return
    for name in blocks:
        if name == 'base':
            rows, columns = data.base, data.info['features']
        else:
            features = json.loads((data.folder / (name + '.columns.json')).read_text())
            if features['block'] != name or features['source'] != data.info['source']:
                raise ValueError(f'Unknown or stale feature block {name}')
            rows = data.load(name)
            if rows.shape != (len(data.ids), len(features['columns'])):
                raise ValueError('Invalid feature block')
            columns = features['columns']
        rows = rows[:limit]
        if no_prices:
            rows = rows[:, without_prices(name, columns)]
        yield rows


def matrix(data, blocks, no_prices=False, limit=None):
    parts = list(input_blocks(data, blocks, no_prices, limit))
    return parts[0] if len(parts) == 1 else np.column_stack(parts)


def grouped_loss(y, groups, ordered):
    """Conditional choice loss and diagonal Hessian, optionally discounted through third."""
    starts = np.r_[0, np.cumsum(groups)[:-1]]
    winner = (y == 1) if ordered else y
    details = []
    if ordered:
        for pos, scale, amount in [(2, 0.78, 0.45), (3, 0.65, 0.3)]:
            target = y == pos
            valid = np.add.reduceat(target, starts) == 1
            rows = ((y == 0) | (y >= pos)) & np.repeat(valid, groups)
            if valid.any():
                details.append((rows, groups[valid] + 1 - pos, target[rows], scale, amount))

    def objective(predictions, _):
        probs = softmax(predictions, groups)
        grad, hess = probs - winner, probs * (1 - probs)
        for rows, counts, target, scale, amount in details:
            p = softmax(predictions[rows] * scale, counts)
            grad[rows] += amount * scale * (p - target)
            hess[rows] += amount * scale**2 * p * (1 - p)
        return grad, hess

    return objective


class TrainingColumns:
    """Keep inputs memory mapped. Construct a few columns of numeric bins at a time."""

    def __init__(self, read, indices):
        self.read = read
        self.indices = indices
        self.shape = len(indices), sum(part.shape[1] for part in read())

    def __len__(self):
        return len(self.indices)

    def dataset(self, labels, groups, params):
        import lightgbm as lgb

        dataset = None
        offset = 0
        # Drop each mapping once its bins are built. Keeping all mappings here
        # pins gigabytes of file-backed pages on a constrained container.
        for values in self.read():
            for start in range(0, values.shape[1], 48):
                part = values[self.indices, start : start + 48]
                names = [f'Column_{offset + i}' for i in range(part.shape[1])]
                chunk = lgb.Dataset(
                    part, label=labels, group=groups, params=params, feature_name=names
                ).construct()
                if dataset is None:
                    dataset = chunk
                else:
                    dataset.add_features_from(chunk)
                offset += part.shape[1]
                del part, chunk
        if dataset is None or dataset.num_feature() != offset or dataset.num_data() != len(self):
            raise ValueError('Column assembly failed')
        return dataset

    def predict(self, model):
        blocks = list(self.read())
        result = []
        for i in range(0, len(self), 4096):
            rows = self.indices[i : i + 4096]
            x = np.column_stack([part[rows] for part in blocks])
            result.append(model.predict(x, raw_score=True, num_threads=1))
        return np.concatenate(result)


def fit(x, y, ids, test, kind, steps, depth, seed, device, lr, penalty, output=None):
    if len(x) != len(ids) or not len(x) or not len(test):
        raise ValueError('Bad train/test dimensions')
    if kind.startswith('cat'):
        from catboost import CatBoostRanker, CatBoostClassifier, Pool

        binary = kind == 'cat_binary'
        loss = {
            'cat': 'QuerySoftMax',
            'cat_yeti': 'YetiRank',
            'cat_binary': 'Logloss',
            'cat_pair': 'PairLogit',
        }[kind]
        pool = Pool(x, label=y, group_id=None if binary else ids, thread_count=THREADS)
        cls = CatBoostClassifier if binary else CatBoostRanker
        model = cls(
            loss_function=loss,
            iterations=steps,
            depth=depth,
            learning_rate=lr,
            l2_leaf_reg=penalty,
            random_seed=seed,
            border_count=64,
            thread_count=THREADS,
            allow_writing_files=False,
            **(dict(task_type='GPU', gpu_ram_part=0.45, devices='0') if device == 'GPU' else {}),
        )
        model.fit(pool, verbose=False)
        if output:
            model.save_model(str(output) + '.cbm')
        return model.predict(
            test, thread_count=THREADS, **(dict(prediction_type='RawFormulaVal') if binary else {})
        )
    groups = np.bincount(ids)
    groups = groups[groups > 0]
    if kind.startswith('lgb'):
        import lightgbm as lgb

        if kind in ('lgb_group', 'lgb_pl'):
            objective = grouped_loss(y, groups, kind == 'lgb_pl')
        else:
            objective = {'lgb': 'lambdarank', 'lgb_xe': 'rank_xendcg', 'lgb_binary': 'binary'}[kind]
        limited = isinstance(x, TrainingColumns)
        params = dict(
            objective=objective,
            learning_rate=lr,
            num_leaves=2**depth - 1,
            min_data_in_leaf=150,
            lambda_l2=penalty,
            verbosity=-1,
            num_threads=1 if limited else THREADS,
            seed=seed,
            force_col_wise=True,
        )
        options = dict(labels=np.ascontiguousarray(y), groups=groups if objective != 'binary' else None)
        if limited:
            params['histogram_pool_size'] = 96
            dataset = x.dataset(
                **options, params=dict(params, objective='none' if callable(objective) else objective)
            )
        else:
            dataset = lgb.Dataset(x, label=options['labels'], group=options['groups'])
        model = lgb.train(params, dataset, num_boost_round=steps)
        del dataset
        if output:
            model.save_model(str(output) + '.txt')
        if isinstance(test, TrainingColumns):
            return test.predict(model)
        return model.predict(test, raw_score=True, num_threads=params['num_threads'])
    if kind.startswith('xgb'):
        import xgboost as xgb

        objective = {'xgb': 'rank:ndcg', 'xgb_binary': 'binary:logistic', 'xgb_pair': 'rank:pairwise'}[kind]
        train = xgb.DMatrix(x, label=y, nthread=THREADS)
        if kind != 'xgb_binary':
            train.set_group(groups)
        params = dict(
            objective=objective,
            eta=lr,
            max_depth=depth,
            min_child_weight=20,
            reg_lambda=penalty,
            tree_method='hist',
            device='cuda' if device == 'GPU' else 'cpu',
            nthread=THREADS,
            seed=seed,
            max_bin=64,
        )
        model = xgb.train(params, train, num_boost_round=steps)
        if output:
            model.save_model(str(output) + '.ubj')
        return model.predict(xgb.DMatrix(test, nthread=THREADS), output_margin=True)
    raise ValueError('Unknown model')


def summarize(data, first, last, scores):
    if data.info.get('captured') and first >= data.cut(data.info['before']):
        return None
    sizes = data.sizes[first:last]
    ps = softmax(scores, sizes)
    a, b = data.starts[first], data.starts[last]
    wins = data.label('win')[a:b].astype(bool)
    starts = data.starts[first:last] - a
    mask = ps >= np.repeat(np.maximum.reduceat(ps, starts), sizes) - 1e-12
    hit = mask[wins] / np.add.reduceat(mask, starts)
    m = data.label('market')[a:b][wins] > 0
    return dict(
        n=int(len(hit)),
        hits=float(hit.sum()),
        loss=float(-np.log(ps[wins].clip(1e-15)).mean()),
        paired=int(m.sum()),
        paired_hits=float(hit[m].sum()),
    )


def trial(
    data,
    directory,
    name,
    blocks,
    *,
    start='2022',
    end='2025',
    train_since='',
    kind='cat',
    label='win',
    device='GPU',
    steps=300,
    depth=5,
    lr=0.09,
    penalty=4,
    seed=42,
    save=False,
    blind=False,
    bounded=False,
):
    first, last = data.cut(start), data.cut(end)
    left = data.cut(train_since)
    if not 0 <= left < first < last or data.days[first - 1] >= data.days[first]:
        raise ValueError('Bad chronological split')
    check_origin(data, blocks, first)
    args = dict(
        name=name,
        blocks=blocks,
        start=start,
        end=end,
        train_since=train_since,
        kind=kind,
        label=label,
        device=device,
        steps=steps,
        depth=depth,
        lr=lr,
        penalty=penalty,
        seed=seed,
        source=data.info['source'],
    )
    if bounded:
        if not kind.startswith('lgb') or device != 'CPU':
            raise ValueError('Bounded mode requires CPU LightGBM')
        args['bounded'] = True
    directory = Path(directory)
    directory.mkdir(exist_ok=True, parents=True)
    target = directory / (name + '.json')
    if target.exists():
        result = json.loads(target.read_text())
        if result['config'] != args or not (directory / (name + '.npy')).exists():
            raise ValueError('Results already recorded for a different configuration')
        return result
    t = time.perf_counter()
    a, b, c = data.starts[[left, first, last]]
    y = targets(data, label)[a:b]
    valid = y >= 0
    if bounded:

        def inputs():
            return input_blocks(data, blocks, limit=c)

        x_train = TrainingColumns(inputs, a + np.flatnonzero(valid))
        test = TrainingColumns(inputs, np.arange(b, c))
    else:
        x = matrix(data, blocks, limit=c)
        x_train, test = x[a:b], x[b:c]
        if not valid.all():
            x_train = x_train[valid]
    ids, y = data.ids[a:b][valid], y[valid]
    raw = fit(
        x_train,
        y,
        ids,
        test,
        kind,
        steps,
        depth,
        seed,
        device,
        lr,
        penalty,
        directory / name if save else None,
    )
    if raw.shape != (c - b,) or not np.isfinite(raw).all():
        raise ValueError('Invalid predictions')
    result = dict(
        config=args,
        first=first,
        last=last,
        train_rows=len(y),
        features=test.shape[1],
        seconds=round(time.perf_counter() - t, 2),
    )
    if not blind and label in ('win', 'graded', 'blend', 'teacher', 'ordered'):
        result['metrics'] = summarize(data, first, last, raw)
    with (directory / (name + '.npy')).open('xb') as f:
        np.save(f, raw, allow_pickle=False)
    with target.open('x') as f:
        json.dump(result, f, indent=2, allow_nan=False)
    print(name, result['seconds'], result.get('metrics', label), flush=True)
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    parser.add_argument('plan', type=Path, help='JSON list of trial arguments')
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    data = Dataset(args.folder)
    for job in json.loads(args.plan.read_text()):
        trial(data, args.output, **job)
