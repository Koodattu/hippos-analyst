"""Aggregate evaluation, with matched cohorts for every head-to-head comparison."""

from collections import Counter

import numpy as np
from scipy.stats import rankdata

from . import podium
from .models import softmax
from .scoring import paired_interval, summarize


def describe(period, scores, mask):
    result = summarize(period.evaluate(scores), mask)
    n = int(mask.sum())
    return dict(n=n, hits=round(n * result['hit'], 5), **result)


def places(period, scores, mask):
    mask = mask & period.complete
    stats = Counter()
    for i in np.flatnonzero(mask):
        j = period.starts[i]
        n = period.sizes[i]
        stats.update(podium.measure(scores[j : j + n].tolist(), period.races[i]['podium']))
    return (
        dict(n=int(mask.sum()), **{key: float(v / mask.sum()) for key, v in stats.items()})
        if mask.any()
        else {}
    )


def binary(y, p, bins=5):
    """Report observed frequencies by equally sized groups of runners and discrimination."""
    y = np.asarray(y, dtype=bool)
    p = np.asarray(p, dtype=float)
    if not len(y) or len(y) != len(p) or not np.isfinite(p).all() or p.min() < 0 or p.max() > 1:
        raise ValueError('Invalid event probabilities')
    ranks = rankdata(p)
    n = int(y.sum())
    auc = (float(ranks[y].sum()) - n * (n + 1) / 2) / (n * (len(y) - n)) if 0 < n < len(y) else None
    groups = []
    for group in np.array_split(np.argsort(p), min(bins, len(y))):
        groups.append(dict(n=len(group), observed=float(y[group].mean()), predicted=float(p[group].mean())))
    return dict(
        n=len(y),
        positive=n,
        auc=auc,
        brier=float(np.square(p - y).mean()),
        loss=float(-np.log(np.where(y, p, 1 - p).clip(1e-15)).mean()),
        groups=groups,
    )


def paired(period, challenger, benchmark, mask):
    left, right = period.evaluate(challenger), period.evaluate(benchmark)
    return {
        key: paired_interval(period.days[mask], (left[key] - right[key])[mask])
        for key in ('hit', 'loss', 'brier')
    }


def picks(period, scores):
    """Return sole picks. Entries at tied indices are placeholders, excluded by the mask."""
    top = scores >= np.maximum.reduceat(scores, period.starts)[period.ids] - 1e-12
    clear = np.add.reduceat(top, period.starts) == 1
    return clear, np.minimum.reduceat(np.where(top, np.arange(len(scores)), len(scores)), period.starts)


def head_to_head(period, first, second, mask):
    """Partition races with unique picks. Tied races still count in the main accuracy estimates."""
    clear_a, left = picks(period, softmax(first, period.sizes))
    clear_b, right = picks(period, softmax(second, period.sizes))
    keep = mask & clear_a & clear_b
    win = np.flatnonzero(period.winner)
    a, b = left == win, right == win
    return dict(
        valid=int(keep.sum()),
        tied=int((mask & ~keep).sum()),
        agree=int((keep & (left == right)).sum()),
        both=int((keep & a & b).sum()),
        first=int((keep & a & ~b).sum()),
        second=int((keep & ~a & b).sum()),
        neither=int((keep & ~a & ~b).sum()),
    )


def disagreements(period, network, tree, mask):
    """Split unique, conflicting picks by the closing favourite. No forecasting rule."""
    clear_a, left = picks(period, softmax(network, period.sizes))
    clear_b, right = picks(period, softmax(tree, period.sizes))
    clear_market, choice = picks(period, period.market)
    conflict = mask & clear_a & clear_b & (left != right)
    priced = period.paired & clear_market
    win = np.flatnonzero(period.winner)
    result = {}
    for key, rows in [
        ('network', priced & (left == choice)),
        ('tree', priced & (right == choice)),
        ('other', priced & (left != choice) & (right != choice)),
        ('tie', period.paired & ~clear_market),
        ('missing', ~period.paired),
    ]:
        rows = conflict & rows
        result[key] = dict(
            n=int(rows.sum()),
            network=int((rows & (left == win)).sum()),
            tree=int((rows & (right == win)).sum()),
            favourite=int((rows & (choice == win)).sum()) if key not in ('tie', 'missing') else None,
        )
    if sum(r['n'] for r in result.values()) != int(conflict.sum()):
        raise ValueError('Favourite categories must partition the disagreement sample')
    return result


def changed_favourites(period, corrected, mask):
    """Where did combining with closing prices displace a unique favourite?"""
    market = period.market
    clear, top = picks(period, market)
    unique, pick = picks(period, softmax(corrected, period.sizes))
    changed = mask & period.paired & clear & unique & (top != pick)
    difference = market[top] - market[pick]
    answer = {}
    for key, lo, hi in [
        ('close', 0, 0.02),
        ('narrow', 0.02, 0.05),
        ('medium', 0.05, 0.10),
        ('wide', 0.10, 1.01),
    ]:
        rows = changed & (difference >= lo) & (difference < hi)
        answer[key] = dict(
            n=int(rows.sum()),
            alternative=int(period.winner[pick[rows]].sum()),
            favourite=int(period.winner[top[rows]].sum()),
        )
    if sum(v['n'] for v in answer.values()) != changed.sum():
        raise ValueError('Unexpected market probability gap')
    return answer


def reason_groups(period, model, hazard):
    """Describe errors without treating the observed incident as a pre-race intervention."""
    market = period.market
    pm = softmax(model, period.sizes)
    a, left = picks(period, pm)
    b, right = picks(period, market)
    valid = period.paired & a & b
    x = period.data.base[period.rows]
    same = left == right
    win = np.flatnonzero(period.winner)
    hit1, hit2 = win == left, win == right
    gallop, dq, finish = (period.label(k) for k in ('gallop', 'dq', 'nonfinish'))
    cases = dict(both=hit1 & hit2, model_only=hit1 & ~hit2, market_only=~hit1 & hit2, neither=~hit1 & ~hit2)
    result = dict(valid=int(valid.sum()), tied=int(period.paired.sum() - valid.sum()), cases={})
    for key, case in cases.items():
        mask = valid & case
        vals = dict(n=int(mask.sum()), agree=int((mask & same).sum()))
        for label, seq in [('model', left), ('market', right)]:
            j = seq[mask]
            vals[label] = dict(
                gallop=int(gallop[j].sum()),
                dq=int(dq[j].sum()),
                incident=int(((gallop[j] + dq[j]) > 0).sum()),
                did_not_finish=int(finish[j].sum()),
                short=int((x[j, 8] < 3).sum()),
                risk=float(hazard[j].mean()) if len(j) else None,
            )
        result['cases'][key] = vals
    result['missed'] = {}
    for name, p, index in [('model', pm, left), ('market', market, right)]:
        wrong = valid & (index != win)
        surprise = p[win] < 0.05
        confident = p[index] >= 0.5
        result['missed'][name] = dict(
            n=int(wrong.sum()),
            gallop=int(gallop[index[wrong]].sum()),
            dq=int(dq[index[wrong]].sum()),
            either=int(((gallop + dq)[index[wrong]] > 0).sum()),
            outsider=int((wrong & surprise).sum()),
            backed=int((valid & confident).sum()),
            backed_lost=int((wrong & confident).sum()),
            backed_broke=int(gallop[index[wrong & confident]].sum()),
        )
    result['subsets'] = {}
    gaps = []
    for source, margin in [('market', market[right] - market[left]), ('model', pm[left] - pm[right])]:
        for lo, hi in [(0, 0.02), (0.02, 0.05), (0.05, 0.1), (0.1, 0.2), (0.2, 1.01)]:
            gaps.append((source + '_gap_' + str(round(lo * 100)), ~same & (margin >= lo) & (margin < hi)))
    for label, subset in [
        *gaps,
        ('agree', same),
        ('disagree', ~same),
        ('both_far', ~same & (market[right] > 0.4)),
        ('debut', x[left, 8] < 3),
        ('seasoned', x[left, 8] >= 3),
        ('risky', hazard[left] >= 0.4),
        ('safe', hazard[left] < 0.1),
        ('strong', pm[left] >= 0.5),
        ('open', pm[left] < 0.25),
    ]:
        q = valid & subset
        if q.any():
            result['subsets'][label] = dict(
                n=int(q.sum()),
                model=float(hit1[q].mean()),
                market=float(hit2[q].mean()),
                model_gallop=float(gallop[left[q]].mean()),
                market_gallop=float(gallop[right[q]].mean()),
                model_conf=float(pm[left[q]].mean()),
                market_conf=float(market[right[q]].mean()),
            )
    return result


def subgroups(period, scores, mask):
    market = np.log(period.market.clip(1e-14))
    predictor = {k: period.evaluate(v) for k, v in dict(**scores, market=market).items()}
    buckets = {}
    for name in ('breed', 'kind', 'form', 'monte', 'distance'):
        values = np.array([r[name] for r in period.races])
        if name == 'distance':
            v = values.astype(float)
            buckets.update(sprint=v < 1900, standard=(v >= 1900) & (v <= 2300), long=v > 2300)
        else:
            for value in np.unique(values):
                buckets[name + '_' + str(value)] = values == value
    for what, edge in [
        ('year', period.days.astype('U4')),
        ('venue', np.array([r['key'][1] for r in period.races])),
    ]:
        for v in np.unique(edge):
            if (edge == v).sum() >= 100:
                buckets[what + '_' + str(v)] = edge == v
    x = period.data.base[period.rows]
    any_short = np.minimum.reduceat(x[:, 8], period.starts) < 3
    starters = np.array([r['profiles'] == r['n'] for r in period.races])
    verified = np.array([r['same'] for r in period.races])
    buckets.update(
        small=period.sizes <= 8,
        mid=(period.sizes >= 9) & (period.sizes <= 12),
        large=period.sizes > 12,
        at_least_one_new=any_short,
        established=~any_short,
        profiles=starters,
        same_card=verified,
    )
    result = {}
    for name, subset in buckets.items():
        m = subset & mask
        if m.any():
            result[name] = dict(
                n=int(m.sum()),
                **{
                    k: summarize(v, m)
                    for k, v in predictor.items()
                    if k != 'market' or period.paired[m].all()
                },
            )
    return result


def reliability(period, scores, mask):
    metric = period.evaluate(scores)
    rates = []
    for lo, hi in zip(
        (0, 0.15, 0.25, 0.35, 0.45, 0.55, 0.65, 0.75), (0.15, 0.25, 0.35, 0.45, 0.55, 0.65, 0.75, 1.001)
    ):
        take = mask & (metric['confidence'] >= lo) & (metric['confidence'] < hi)
        if take.any():
            rates.append(dict(lo=lo, hi=min(hi, 1), n=int(take.sum()), **summarize(metric, take)))
    return rates


def trio_metrics(period, probability, cohort):
    """Individual chance of inclusion, compared with realized binary places on complete podiums."""
    cohort = cohort & period.complete
    mask = cohort[period.ids]
    starts = np.r_[0, np.cumsum(period.sizes[cohort])[:-1]]
    if not np.allclose(np.add.reduceat(probability[mask], starts), 3.0):
        raise ValueError('Place probabilities do not sum to three')
    stats = binary(period.label('place')[mask], probability[mask], 10)
    stats['ranking'] = places(period, probability, cohort)
    return stats
