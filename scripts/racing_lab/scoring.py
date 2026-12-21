"""Forward scoring, probability calibration and paired uncertainty for grouped fields."""

import json
from pathlib import Path

import numpy as np
from scipy.optimize import minimize
from scipy.special import expit

from .models import softmax


class Span:
    """A fixed span, possibly unlabelled. Match scores by watermark, dates and row counts."""

    def __init__(self, dataset, start, end):
        self.data = dataset
        self.first, self.last = dataset.cut(start), dataset.cut(end)
        if self.first >= self.last:
            raise ValueError('Empty evaluation period')
        self.rows = slice(*dataset.starts[[self.first, self.last]])
        self.races = dataset.races[self.first : self.last]
        self.days = np.array(dataset.days[self.first : self.last])
        self.sizes = dataset.sizes[self.first : self.last]
        self.ids = dataset.ids[self.rows] - self.first
        self.starts = dataset.starts[self.first : self.last] - self.rows.start

    def read(self, stem, task=None):
        path = Path(stem)
        result = json.loads(path.with_suffix('.json').read_text())
        if (
            result['config']['source'] != self.data.info['source']
            or result['first'] > self.first
            or result['last'] < self.last
        ):
            raise ValueError(f'Predictions do not match test period for {path.name}')
        begin, finish = self.data.starts[[result['first'], result['last']]]
        suffix = '_tasks.npy' if task is not None else '.npy'
        a = np.load(str(path) + suffix, allow_pickle=False, mmap_mode='r')
        if len(a) != finish - begin:
            raise ValueError('Predictions missing runners')
        a = a[self.rows.start - begin : self.rows.stop - begin]
        if task is not None:
            a = a[:, ('second', 'third', 'lead', 'gallop', 'dq', 'teacher').index(task)]
        if not np.isfinite(a).all():
            raise ValueError('Nonfinite predictions')
        return a.astype('d')


class Period(Span):
    """Evaluation and calibration require confirmed outcomes for every race."""

    def __init__(self, dataset, start, end):
        super().__init__(dataset, start, end)
        if (self.label('win') < 0).any():
            raise ValueError('An unlabelled field cannot enter calibration or evaluation')
        self.winner = self.label('win').astype(bool)
        self.market = self.label('market').astype('d')
        self.paired = self.market[self.winner] > 0
        self.complete = self.label('place')[self.starts] >= 0
        if not (np.add.reduceat(self.winner, self.starts) == 1).all():
            raise ValueError('A race does not have exactly one winner')
        if not np.array_equal(self.market > 0, self.paired[self.ids]):
            raise ValueError('Incomplete market')

    def label(self, name):
        return self.data.label(name)[self.rows]

    def fit(self, scores, mask=None, position=1, **opts):
        """Conditional rank likelihood with earlier finishers removed from the choice set."""
        if position not in (1, 2, 3):
            raise ValueError('Unsupported position')
        races = np.ones(len(self.sizes), bool) if mask is None else mask.copy()
        finish = self.label('position')
        eligible = races[self.ids]
        if position > 1:
            races &= self.complete
            eligible = races[self.ids] & ((finish == 0) | (finish >= position))
        if opts.get('offset') is not None:
            opts['offset'] = np.asarray(opts['offset'])[eligible]
        return rank_fit(
            scores[eligible], (finish[eligible] == position), self.sizes[races] - (position - 1), **opts
        )

    def evaluate(self, scores):
        return race_metrics(softmax(scores, self.sizes), self.sizes, self.winner)


def rank_fit(scores, actual, sizes, *, penalty=0.0, signed=False, offset=None):
    """Fit temperatures or a regularized log-linear pool, using only prior out-of-time predictions."""
    x = np.asarray(scores, dtype='d').reshape(len(actual), -1)
    target = np.asarray(actual, dtype='d')
    if not len(sizes) or min(sizes) < 1 or sum(sizes) != len(target) or not np.isfinite(x).all():
        raise ValueError('Invalid design')
    starts = np.r_[0, np.cumsum(sizes)[:-1]]
    if not np.allclose(np.add.reduceat(target, starts), 1.0) or np.any(target < 0):
        raise ValueError('Expected normalized outcomes in each field')
    base = 0 if offset is None else np.asarray(offset, dtype='d')

    def objective(weights):
        logits = base + x @ weights
        p = softmax(logits, sizes)
        loss = -target @ np.log(p.clip(1e-300)) / len(sizes)
        grad = x.T @ (p - target) / len(sizes)
        return loss + penalty * (weights @ weights) / 2, grad + penalty * weights

    width = x.shape[1]
    result = minimize(
        objective,
        np.full(width, 0.0 if signed else 1.0 / width),
        jac=True,
        bounds=[(-5.0 if signed else 0.0, 5.0)] * width,
        method='L-BFGS-B',
        options={'maxiter': 500, 'ftol': 1e-11, 'gtol': 1e-7},
    )
    if not result.success:
        raise RuntimeError(result.message)
    return result.x


def race_metrics(probabilities, sizes, winner):
    """Fractional credit for tied picks, natural log loss and full-field Brier by race."""
    p = np.asarray(probabilities, dtype='d')
    starts = np.r_[0, np.cumsum(sizes)[:-1]]
    if not (
        len(p) == sum(sizes)
        and (p >= 0).all()
        and np.allclose(np.add.reduceat(p, starts), 1.0)
        and (np.add.reduceat(winner, starts) == 1).all()
    ):
        raise ValueError('Invalid field probabilities or winners')
    best = np.maximum.reduceat(p, starts)
    picked = p >= np.repeat(best, sizes) - 1e-12
    return dict(
        hit=picked[winner] / np.add.reduceat(picked, starts),
        loss=-np.log(p[winner].clip(1e-15)),
        confidence=best,
        brier=np.add.reduceat((p - winner) ** 2, starts),
    )


def summarize(metrics, mask=None):
    return {k: float((v if mask is None else v[mask]).mean()) for k, v in metrics.items()}


def paired_interval(days, delta, n=4000, seed=1531):
    """Paired dates, resampling whole days. Keep the point estimate race-weighted."""
    bins = np.unique(days, return_inverse=True)[1]
    sums, counts = np.bincount(bins, weights=delta), np.bincount(bins)
    if len(counts) < 2:
        raise ValueError('Insufficient days for resampling')
    random = np.random.default_rng(seed)
    values = []
    for i in range(0, n, 128):
        indices = random.integers(len(counts), size=(min(128, n - i), len(counts)))
        values.extend(sums[indices].sum(axis=1) / counts[indices].sum(axis=1))
    return dict(
        mean=float(np.mean(delta)), days=len(counts), interval=np.quantile(values, [0.025, 0.975]).tolist()
    )


def inclusion(logits, sizes):
    """Exact top-three marginals for three sequential, possibly distinct, rank logits.

    Sum over each possible first and second. For third place subtract the two
    excluded rows and columns. No future order or realized lead is needed.
    """
    z = np.asarray(logits, dtype='d')
    sizes = np.asarray(sizes)
    if z.shape != (sizes.sum(), 3) or min(sizes) < 3 or not np.isfinite(z).all():
        raise ValueError('Expected three scores per active starter and at least three finishers')
    values = np.empty(len(z))
    starts = np.r_[0, np.cumsum(sizes)[:-1]]
    for n in np.unique(sizes):
        rows = starts[sizes == n, None] + np.arange(n)
        if n == 3:
            values[rows] = 1.0
            continue
        a = z[rows]
        # Clipping the extreme tail prevents cancellation if one runner is nearly certain.
        weights = np.exp(np.maximum(a - a.max(axis=1, keepdims=True), -28))
        win, two, three = weights.transpose(2, 0, 1)
        win /= win.sum(axis=1, keepdims=True)
        pair = win[:, :, None] * two[:, None, :] * (~np.eye(n, dtype=bool))
        pair /= (two.sum(axis=1, keepdims=True) - two)[:, :, None]
        remaining = three.sum(axis=1)[:, None, None] - three[:, :, None] - three[:, None, :]
        cond = pair / remaining.clip(1e-14)
        third = three * (cond.sum(axis=(1, 2))[:, None] - cond.sum(axis=1) - cond.sum(axis=2))
        values[rows] = win + pair.sum(axis=1) + third
    if not np.allclose(np.add.reduceat(values, starts), 3.0, atol=1e-5):
        raise ArithmeticError('Invalid top-three mass')
    return values.clip(0.0, 1.0)


def project_three(scores, sizes):
    """A separate baseline, adjust the logistic intercept in each race to total three places."""
    sizes = np.asarray(sizes)
    if min(sizes) < 3 or sum(sizes) != len(scores):
        raise ValueError('Invalid place cohort')
    start = np.r_[0, np.cumsum(sizes)[:-1]]
    low, high = -np.maximum.reduceat(scores, start) - 40.0, -np.minimum.reduceat(scores, start) + 40.0
    for _ in range(42):
        mid = (low + high) / 2
        p = expit(scores + np.repeat(mid, sizes))
        below = np.add.reduceat(p, start) < 3
        low, high = np.where(below, mid, low), np.where(below, high, mid)
    return p
