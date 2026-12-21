"""Neural challengers with order-invariant fields and optional previous-start sequences."""

import argparse
import json
import math
import time
from contextlib import contextmanager
from pathlib import Path

import numpy as np
import torch
from torch import nn
from torch.nn import functional as F

from .dataset import Dataset
from . import entities
from .models import check_origin, input_blocks, matrix, summarize


def transform(x, blocks, method, *, base=True):
    if not method:
        return x
    if not blocks or blocks[0] != 'base':
        raise ValueError('Semantic scaling requires the base features first')
    if not x.flags.writeable:
        x = x.copy()
    x[x == -999] = np.nan
    if base:
        for i in [10, 12, 13, 14, 15, 16, 18, 19, 22]:
            x[x[:, i] < 0, i] = np.nan
    if method == 'signed_log':
        np.arcsinh(x, out=x)
    elif method != 'missing':
        raise ValueError('Unknown transform')
    return x


def scaling(x_train):
    # Bound extreme earnings and streaks using only earlier observations.
    sample = x_train[:: max(1, len(x_train) // 40000)].copy()
    sample[sample == -999] = np.nan
    sample[0, np.all(~np.isfinite(sample), axis=0)] = 0
    low, high = np.nanpercentile(sample, [1, 99], axis=0)
    clipped = np.clip(sample, low, high)
    return np.nanmean(clipped, axis=0).astype('f'), np.nanstd(clipped, axis=0).clip(0.01).astype('f')


def normalized_values(values, stats):
    x = values.copy()
    x[x == -999] = np.nan
    x -= stats[0]
    x /= stats[1]
    np.clip(x, -5, 5, out=x)
    return x


def normalize(values, stats):
    x = normalized_values(values, stats)
    missing = ~np.isfinite(x)
    x[missing] = 0
    return np.column_stack((x, missing))


def pack(x, stats):
    """Reserve zero for missing, code the clipped range [-5, 5] with 255 levels."""
    z = normalized_values(x, stats)
    np.rint(z * (127 / 5), out=z)
    z += 128
    z[~np.isfinite(z)] = 0
    return z.astype('uint8')


def unpack(codes):
    missing = codes == 0
    values = (codes.float() - 128) * (5 / 127)
    return torch.cat((values.masked_fill(missing, 0), missing), dim=-1)


def packed_inputs(data, blocks, stop, finish, method):
    """Build the training matrix in bounded chunks. Normalize held-out rows using past data."""
    width = sum(part.shape[1] for part in input_blocks(data, blocks, limit=finish))
    packed = np.empty((finish, width), dtype='uint8')
    offset, stats = 0, []
    for i, part in enumerate(input_blocks(data, blocks, limit=finish)):
        hi = offset + part.shape[1]
        sample = part[: stop : max(1, stop // 40000)].copy()
        stats.append(scaling(transform(sample, blocks, method, base=i == 0)))
        for start in range(0, finish, 16384):
            batch = slice(start, min(start + 16384, finish))
            values = transform(part[batch].copy(), blocks, method, base=i == 0)
            packed[batch, offset:hi] = pack(values, stats[-1])
        offset = hi
    return torch.as_tensor(packed), tuple(np.concatenate(items) for items in zip(*stats))


def remove_blocks(data, x, blocks, omit):
    """Keep the original width and random initialization when ablating specific blocks."""
    if not set(omit) < set(blocks):
        raise ValueError('Remove only a proper subset of the input blocks')
    start = 0
    for name in blocks:
        end = start + data.load(name).shape[1]
        if name in omit:
            x[:, start:end] = 0
        start = end
    if x.shape[1] != start:
        raise ValueError('Cannot mask projected inputs')


def dense_inputs(x, stop, finish, device):
    """Keep transformations independent of training dates, then scale only the past."""
    if not 0 < stop < finish <= len(x):
        raise ValueError('Bad scaling or forecast range')
    stats = scaling(x[:stop])
    # Store only full-precision values on the GPU. A value outside the clipped
    # range represents missing data until the batch reaches the network.
    inputs = torch.empty((finish, x.shape[1]), device=device)
    for offset in range(0, finish, 65536):
        rows = slice(offset, min(offset + 65536, finish))
        values = normalized_values(x[rows], stats)
        values[~np.isfinite(values)] = 6.0
        inputs[rows] = torch.as_tensor(values, device=device)
    return inputs, stats


def expand_inputs(values):
    missing = values == 6.0
    return torch.cat((values.masked_fill(missing, 0), missing), dim=-1)


class SharedInputs:
    """One local batch of fits on identical raw features, possibly at different cutoffs."""

    def __init__(self, data, jobs):
        self.data = data
        self.finish = data.starts[max(data.cut(job.get('end', '2025')) for job in jobs)]
        self.key = self.values = self.span = self.ready = None

    def prepare(self, blocks, no_prices, omit, preprocess, stop, finish, device):
        key = tuple(blocks), no_prices, tuple(omit), preprocess
        span = stop, finish, device
        if self.key != key:
            self.values = self.ready = self.span = None
            x = matrix(self.data, blocks, no_prices=no_prices, limit=self.finish)
            if omit:
                remove_blocks(self.data, x, blocks, omit)
            self.values = transform(x, blocks, preprocess)
            self.key = key
        if self.span != span:
            # Throw away the previous GPU tensor before allocating the next one.
            self.ready = None
            if device == 'cuda':
                torch.cuda.empty_cache()
            self.ready = dense_inputs(self.values, stop, finish, device)
            self.span = span
        return self.ready


class Sequence:
    """Fetch only older rows. Current-day numbers and IDs are used solely for time gaps and equality."""

    def __init__(self, data, stop, end, device, *, no_prices=False, extended=False, links=()):
        raw = data.load('sequence')[:end]
        index = data.load('history')[:end]
        for offset in range(0, end, 50000):
            block = index[offset : offset + 50000]
            if ((block >= 0) & (raw[np.maximum(block, 0), 0] >= raw[offset : offset + len(block), :1])).any():
                raise ValueError('History includes the current date or a later date')
        values = raw[:, 1:-2]
        if no_prices:
            values = np.delete(values, [12, 13], axis=1)
        if extended:
            if no_prices:
                raise ValueError('Extended memory uses earlier prices')
            values = np.column_stack((values, data.load('archive')[:end]))
        self.stats = scaling(values[:stop])
        self.normal = torch.as_tensor(normalize(values, self.stats), device=device)
        self.when = torch.tensor(raw[:, 0], device=device)
        self.identity = torch.tensor(raw[:, -2:], device=device)
        self.index = torch.tensor(index, dtype=torch.long, device=device)
        self.related = []
        if links:
            keys = data.load('entities')[:end]
            for name in links:
                indices = entities.past_starts(raw[:, 0], keys[:, entities.COLUMNS.index(name)])
                self.related.append(torch.as_tensor(indices, dtype=torch.long, device=device))

    def inputs(self, ids, relation=None):
        indices = (self.index if relation is None else self.related[relation])[ids]
        mask = indices >= 0
        j = indices.clamp_min(0)
        age = torch.log1p((self.when[ids, None] - self.when[j]).clamp_min(0)) / 5
        now = self.identity[ids, None, :]
        same = (now == self.identity[j]) & (now != 0)
        values = torch.cat((self.normal[j], age[..., None], same, mask[..., None]), dim=-1)
        return values * mask[..., None]


class RelevantStarts(nn.Module):
    """Pool earlier efforts by affinity with today's runner and field. Empty histories give zero."""

    def __init__(self, cols, memory):
        super().__init__()
        self.query = nn.Linear(cols, 32)
        self.events = nn.Sequential(nn.Linear(memory, 64), nn.SiLU(), nn.Linear(64, 64))

    def forward(self, x, history):
        valid = history[..., -1].bool()
        key, value = self.events(history).chunk(2, dim=-1)
        weight = (self.query(x).unsqueeze(-2) * key).sum(-1) / math.sqrt(32)
        weights = weight.masked_fill(~valid, -1.0e5).softmax(-1) * valid
        return (weights[..., None] * value).sum(-2)


class FieldNet(nn.Module):
    """No slot positions or raw IDs. Each horse may attend to the other starters."""

    def __init__(
        self,
        cols,
        hidden,
        dropout,
        context,
        memory,
        teacher=False,
        embeddings=(),
        relation_count=0,
        attentive=False,
        members=1,
        bends=0.0,
        residual=0.0,
    ):
        super().__init__()
        if members < 1 or bends < 0 or (residual and not teacher):
            raise ValueError('Invalid member count, piecewise basis or price residual')
        self.bends = bends
        self.residual = residual
        if bends:
            if cols % 2:
                raise ValueError('Expected normalized columns and missing indicators')
            cols *= 2
        self.sequence = nn.GRU(memory, 32, batch_first=True) if memory and not attentive else None
        self.entities = nn.ModuleList(nn.Embedding(n, 8, padding_idx=0) for n in embeddings)
        cols += 8 * len(embeddings)
        self.weighted = RelevantStarts(cols, memory) if attentive else None
        self.related = nn.ModuleList(RelevantStarts(cols, memory) for _ in range(relation_count))
        width = cols + 32 * (int(bool(memory)) + relation_count)
        # A small shared-weight ensemble inspired by BatchEnsemble. Members see
        # the same race and history, but have distinct input and hidden scales.
        self.members = members
        if members > 1:
            self.input_scale = nn.Parameter(torch.empty(members, 1, width).bernoulli_().mul_(2).sub_(1))
            self.latent_scale = nn.Parameter(torch.ones(members, 1, hidden))
        self.encode = nn.Sequential(
            nn.Linear(width, hidden),
            nn.LayerNorm(hidden),
            nn.SiLU(),
            nn.Dropout(dropout),
            nn.Linear(hidden, hidden),
            nn.SiLU(),
        )
        self.context = context
        self.attend = nn.MultiheadAttention(hidden, 4, batch_first=True) if context == 'attention' else None
        width = hidden * (1 if context == 'none' else 2)
        self.out = nn.Sequential(
            nn.Linear(width, hidden), nn.SiLU(), nn.Dropout(dropout), nn.Linear(hidden, 7 if teacher else 6)
        )

    def forward(self, x, valid, history=None, categories=None, related=(), *, skip_padding=False):
        if self.bends:
            # Two changes of slope per numeric feature. Missing features are zero plus a flag.
            z = x[..., : x.shape[-1] // 2]
            x = torch.cat((x, F.relu(z - self.bends), F.relu(-z - self.bends)), dim=-1)
        if self.entities:
            x = torch.cat((x, *(layer(categories[:, :, i]) for i, layer in enumerate(self.entities))), dim=-1)
        pooled = [layer(x, events) for layer, events in zip(self.related, related, strict=True)]
        if self.sequence is not None:
            if skip_padding:
                _, z = self.sequence(history[valid])
                state = z.new_zeros((*valid.shape, z.shape[-1]))
                state[valid] = z[0]
                pooled.append(state)
            else:
                _, z = self.sequence(history.flatten(0, 1))
                pooled.append(z[0].reshape(*x.shape[:2], -1))
        elif self.weighted is not None:
            pooled.append(self.weighted(x, history))
        if pooled:
            x = torch.cat((x, *pooled), dim=-1)
        if self.members > 1:
            if skip_padding or (not self.training and x.device.type == 'cpu' and not valid.all()):
                # The wide first layer acts on runners independently. Compute
                # real starters only, then restore the field layout for attention.
                active = self.encode(x[valid][:, None] * self.input_scale[:, 0]) * self.latent_scale[:, 0]
                h = active.new_zeros((*valid.shape, *active.shape[1:]))
                h[valid] = active
                h = h.transpose(1, 2)
            else:
                h = self.encode(x[:, None] * self.input_scale) * self.latent_scale
            h = h.flatten(0, 1)
            valid = valid.repeat_interleave(self.members, dim=0)
        else:
            h = self.encode(x)
        if self.attend is not None:
            summary, _ = self.attend(h, h, h, key_padding_mask=~valid, need_weights=False)
            h = torch.cat((h, summary), dim=-1)
        elif self.context in ('mean', 'relative', 'peak'):
            valid = valid.unsqueeze(-1)
            mean = (h * valid).sum(dim=1, keepdim=True) / valid.sum(dim=1, keepdim=True)
            if self.context == 'relative':
                var = ((h - mean).square() * valid).sum(dim=1, keepdim=True) / valid.sum(dim=1, keepdim=True)
                signal = (h - mean) / (var + 0.01).sqrt()
            elif self.context == 'peak':
                signal = h - h.masked_fill(~valid, -1.0e5).amax(dim=1, keepdim=True)
            else:
                signal = mean.expand_as(h)
            h = torch.cat((h, signal), dim=-1)
        z = self.out(h)
        if self.residual:
            # Predict a correction to the network's own public estimate. Actual
            # support remains a training target, never a current input.
            z = torch.cat((z[..., :1] + self.residual * z[..., 6:].detach(), z[..., 1:]), dim=-1)
        if self.members > 1 and not self.training:
            return z.reshape(len(x), self.members, *z.shape[1:]).mean(dim=1)
        return z


def learn(
    output,
    labels,
    valid,
    podium_weight,
    extra,
    teacher=0.0,
    distill=0.0,
    order_weight=0.0,
    power=1.0,
    favourite=0.0,
    focus=0.0,
    contrast=0.0,
    challenge=0.0,
    price_error=0.0,
    runner_up=0.0,
    expected=0.0,
    margins=0.0,
    withheld=(),
    guidance=0.0,
    *,
    starters_per_race=None,
):
    # The second and third heads condition on previous places in the loss only.
    # No result is part of the network input, even during training.
    pos, place, lead = labels[:, :, :3].unbind(-1)

    def loss(scores, mask, target):
        logp = F.log_softmax(scores.masked_fill(~mask, -1e5), dim=1)
        return -(logp * target).sum(dim=1).mean()

    winner = (pos == 1) & valid
    target = winner
    if guidance:
        # All zero before any out-of-time teacher forecasts exist. Do not
        # dilute the true winner in that part of the training archive.
        prior = labels[:, :, -1] * valid
        target = winner * (1 - guidance * prior.sum(dim=1, keepdim=True)) + guidance * prior
    value = loss(output[:, :, 0], valid, target)
    if margins:
        # Learn that a narrow loss is different from losing by several seconds.
        # Compare recorded finishers only, skipping fields with no measured winner.
        time = labels[:, :, -1]
        measured = valid & (time > 0) & (pos > 0)
        usable = (measured & winner).any(dim=1, keepdim=True) & (measured.sum(dim=1, keepdim=True) >= 2)
        times = (-time / 1.5).masked_fill(~measured, -1.0e5)
        target = F.softmax(times, dim=1) * usable
        value += margins * loss(output[:, :, 0], measured, target)
    if expected:
        # Under a Plackett-Luce choice model, expected position is one plus the
        # sum of pairwise probabilities of losing. Unplaced starters share last.
        n = valid.sum(dim=1, keepdim=True)
        margins = output[:, None, :, 0] - output[:, :, None, 0]
        rank = 0.5 + (torch.sigmoid(margins) * valid[:, None, :]).sum(dim=2)
        actual = torch.where(pos > 0, pos, n)
        error = ((rank - actual) / (n - 1)).square()
        value += expected * ((error * valid).sum(dim=1, keepdim=True) / n).mean()
    if challenge:
        # Put extra weight on the one rival who would actually displace the winner.
        score = output[:, :, 0]
        best_other = score.masked_fill(~valid | winner, -1.0e5).amax(dim=1)
        correct = (score * winner).sum(dim=1)
        value += challenge * F.softplus(best_other - correct).mean()
    if runner_up:
        # A separate, weaker training signal for the win head from the other podium places.
        remaining = valid & ~winner
        for rank, scale in ((2, 0.8), (3, 0.65)):
            placed = (pos == rank) & valid & (place >= 0)
            value += runner_up * loss(scale * output[:, :, 0], remaining, placed)
            remaining = remaining & ~placed
    if focus:
        # Smooth maximum-utility term. Compare against log likelihood alone.
        choice = F.softmax((output[:, :, 0] * 3.0).masked_fill(~valid, -1e5), dim=1)
        value -= focus * (choice * winner).sum(dim=1).mean()
    if podium_weight:
        ok = (place >= 0) & valid
        placed = winner
        for i in (1, 2):
            target = (pos == i + 1) & ok
            value += podium_weight * loss(output[:, :, i], valid & ~placed, target)
            placed = placed | target
    if extra:
        # Withholding a target leaves the head and its initialization intact.
        # This lets us isolate the effect of *teaching* it on winner accuracy.
        incidents = 0.0
        if 'incidents' not in withheld:
            gait = F.binary_cross_entropy_with_logits(
                output[:, :, 4:6], labels[:, :, [3, 4]], reduction='none'
            )
            denominator = valid.sum() if starters_per_race is None else starters_per_race * len(valid)
            incidents = (gait * valid[..., None]).sum() / denominator
        front = 0.0 if 'lead' in withheld else loss(output[:, :, 3], valid, (lead > 0) & valid)
        value += extra * (incidents + front)
    if (teacher or distill) and 'public' not in withheld:
        # A soft target from already settled training fields. No test price enters the model.
        historical = labels[:, :, 5].clamp_min(0) * valid
        if power != 1.0:
            historical = historical**power
            historical /= historical.sum(dim=1, keepdim=True).clamp_min(1e-10)
        if teacher:
            value += teacher * loss(output[:, :, 6], valid, historical)
            if price_error:
                # Price levels are comparable within a book only. Never impute an absent book.
                known = (historical > 0) & valid
                raw = output[:, :, 6] - historical.clamp_min(1.0e-8).log()
                count = known.sum(dim=1, keepdim=True).clamp_min(1)
                diff = raw - (raw * known).sum(dim=1, keepdim=True) / count
                value += price_error * ((diff.square() * known).sum(dim=1, keepdim=True) / count).mean()
            if contrast:
                # Learn to correct the *training* public price using the gap between the two heads.
                prior = historical.clamp_min(1.0e-10).log()
                corrected = prior + output[:, :, 0] - output[:, :, 6].detach()
                value += contrast * loss(corrected, valid, winner & (historical > 0))
            if favourite:
                tied = (historical == historical.amax(dim=1, keepdim=True)) & (historical > 0)
                value += favourite * loss(
                    output[:, :, 6], valid, tied / tied.sum(dim=1, keepdim=True).clamp_min(1)
                )
        if distill:
            value += distill * loss(output[:, :, 0], valid, historical)
    if order_weight:
        rank = pos.masked_fill(pos == 0, 99)
        beat = (rank[:, :, None] < rank[:, None, :]) & valid[:, :, None] & valid[:, None, :]
        margins = output[:, :, 0, None] - output[:, None, :, 0]
        value += (
            order_weight
            * ((F.softplus(-margins) * beat).sum(dim=(1, 2)) / beat.sum(dim=(1, 2)).clamp_min(1)).mean()
        )
    return value


@contextmanager
def forecast_precision(enabled):
    """Keep saved CUDA forecasts comparable with CPU execution of the same model."""
    if not enabled:
        yield
        return
    # On the tested PyTorch 2.10 / cu126 build the per-RNN override alone
    # did not reproduce CPU results. Scope the cuDNN override to export only.
    previous = torch.backends.cudnn.allow_tf32
    try:
        torch.backends.cudnn.allow_tf32 = False
        yield
    finally:
        torch.backends.cudnn.allow_tf32 = previous


def accumulate(group, forward, rows, active, y, members, micro_batch, *loss_args):
    """Split activations without changing the race or runner weights in the loss."""
    split = 0 < micro_batch < len(group)
    # Most losses average over races, but gallop and DQ average over starters.
    # Use the full batch's denominator even when the last part is shorter.
    density = active[group].sum() / len(group) if split else None
    for part in group.split(micro_batch) if split else (group,):
        outcomes, valid = y[rows[part]], active[part]
        if members > 1:
            outcomes = outcomes.repeat_interleave(members, dim=0)
            valid = valid.repeat_interleave(members, dim=0)
        loss = learn(forward(part), outcomes, valid, *loss_args, starters_per_race=density)
        if split:
            loss = loss * (len(part) / len(group))
        loss.backward()


def train(
    data,
    directory,
    name,
    blocks,
    *,
    start='2022',
    end='2025',
    seed=42,
    epochs=15,
    save_at=(),
    hidden=96,
    dropout=0.2,
    context='mean',
    memory=False,
    podium_weight=0.4,
    extra=0.15,
    batch=256,
    lr=0.002,
    device='cuda',
    save=False,
    teacher=0.0,
    distill=0.0,
    order_weight=0.0,
    no_prices=False,
    decay=False,
    train_since='',
    division=None,
    blind=False,
    preprocess=None,
    categories=(),
    minimum=12,
    power=1.0,
    favourite=0.0,
    focus=0.0,
    links=(),
    attentive=False,
    contrast=0.0,
    half_life=0.0,
    input_drop=0.0,
    stop_at=None,
    omit=(),
    mounted=None,
    challenge=0.0,
    price_error=0.0,
    runner_up=0.0,
    compact=False,
    expected=0.0,
    members=1,
    bends=0.0,
    residual=0.0,
    margins=0.0,
    shared=None,
    micro_batch=0,
    withheld=(),
    skip_padding=False,
    guidance=0.0,
):
    first, last = data.cut(start), data.cut(end)
    left = data.cut(train_since)
    check_origin(data, blocks, first)
    if not 0 <= micro_batch <= batch:
        raise ValueError('The micro-batch must fit within one optimizer step')
    if withheld and (save or residual or set(withheld) - {'incidents', 'lead', 'public'}):
        raise ValueError('Withheld training targets require a diagnostic run without export or residuals')
    if not 0 <= left < first < last or context not in ('mean', 'attention', 'none', 'relative', 'peak'):
        raise ValueError('Invalid neural trial')
    if no_prices and (teacher or distill):
        raise ValueError('Price-free model cannot use an odds target')
    if not 0 <= guidance < 1 or (guidance and (no_prices or margins)):
        raise ValueError(
            'Forecast guidance requires an independent target column and access to earlier prices'
        )
    if no_prices and preprocess:
        raise ValueError('Price-free projection changes base indices')
    if power <= 0 or ((favourite or contrast or price_error) and not teacher):
        raise ValueError('Invalid historical market objective')
    if not memory and (links or attentive):
        raise ValueError('Role-specific history requires memory')
    if len(set(links)) != len(links) or not 0 <= input_drop < 1 or half_life < 0:
        raise ValueError('Invalid history, dropout or recency')
    train_ids = [
        i
        for i in range(left, first)
        if (not division or data.races[i]['breed'] in division)
        and (mounted is None or data.races[i]['monte'] == mounted)
    ]
    if not train_ids:
        raise ValueError('No matching training races')
    stop, finish = data.starts[first], data.starts[last]
    folder = Path(directory)
    folder.mkdir(exist_ok=True, parents=True)
    final = epochs if stop_at is None else stop_at
    stats_at = sorted(set([*save_at, final]))
    if not 1 <= min(stats_at) <= max(stats_at) <= final <= epochs:
        raise ValueError('Invalid checkpoint schedule')
    if any((folder / f'{name}_{k}.json').exists() for k in stats_at):
        raise FileExistsError(name)
    torch.manual_seed(seed)
    torch.set_num_threads(1 if device == 'cpu' else 4)
    t = time.perf_counter()
    if compact:
        if omit or no_prices:
            raise ValueError('Packed training requires unprojected feature blocks')
        inputs, stats = packed_inputs(data, blocks, stop, finish, preprocess)
        inputs = inputs.to(device)
    elif shared is not None:
        if shared.data is not data:
            raise ValueError('Shared features must come from this dataset')
        inputs, stats = shared.prepare(blocks, no_prices, omit, preprocess, stop, finish, device)
    else:
        x = matrix(data, blocks, no_prices=no_prices, limit=finish)
        if omit:
            remove_blocks(data, x, blocks, omit)
        x = transform(x, blocks, preprocess)
        inputs, stats = dense_inputs(x, stop, finish, device)
        del x
    width = inputs.size(1) * 2
    # The scoring function below does not receive evaluation labels.
    fields = ['position', 'place', 'lead', 'gallop', 'dq']
    if teacher or distill:
        fields.append('market')
    targets = [data.label(k)[:stop] for k in fields]
    if guidance:
        from .guidance import targets as forecast_targets

        protocol = json.loads((data.folder.parent / 'walkExtended.json').read_text())
        targets.append(forecast_targets(data, start, protocol))
    if margins:
        seconds = data.load('sequence')[:stop, 7] * data.base[:stop, 1] / 1000
        targets.append(np.where(np.isfinite(seconds), seconds, 0))
    label = np.column_stack(targets)
    y = torch.as_tensor(label, device=device)
    seq = (
        Sequence(data, stop, finish, device, no_prices=no_prices, extended=memory == 'extended', links=links)
        if memory
        else None
    )
    size = int(data.sizes[:last].max())
    slots = np.arange(size)[None, :]
    rows = torch.as_tensor(data.starts[:last, None] + slots, device=device)
    active = torch.as_tensor(slots < data.sizes[:last, None], device=device)
    rows = rows.masked_fill(~active, 0)
    n_history = seq.normal.size(1) + 4 if memory else 0
    encoded, vocab = None, []
    if categories:
        codes, vocab = entities.encode(data, categories, stop, finish, minimum)
        encoded = torch.tensor(codes, device=device)
    embedding_sizes = [int(m.max()) + 1 for m in vocab]
    net = FieldNet(
        width,
        hidden,
        dropout,
        context,
        n_history,
        teacher,
        embedding_sizes,
        len(links),
        attentive,
        members,
        bends,
        residual,
    ).to(device)
    pool = torch.tensor(train_ids, device=device)
    if half_life:
        dates = np.array(data.days[:first], dtype='datetime64[D]').astype(int)[train_ids]
        weights = torch.tensor(2.0 ** ((dates - dates.max()) / (365.25 * half_life)), device=device)
    optimizer = torch.optim.AdamW(net.parameters(), lr=lr, weight_decay=0.01)

    def forward(race_ids):
        ids = rows[race_ids]
        batch_x = unpack(inputs[ids]) if compact else expand_inputs(inputs[ids])
        features = F.dropout(batch_x, p=input_drop, training=net.training)
        return net(
            features,
            active[race_ids],
            seq.inputs(ids) if seq else None,
            encoded[ids] if encoded is not None else None,
            [seq.inputs(ids, j) for j in range(len(links))],
            skip_padding=skip_padding,
        )

    for epoch in range(1, final + 1):
        net.train()
        if decay:
            rate = lr * (0.15 + 0.85 * math.cos((epoch - 1) * math.pi / (2 * epochs)) ** 2)
            for param in optimizer.param_groups:
                param['lr'] = rate
        order = pool[
            torch.multinomial(weights, len(train_ids), replacement=True)
            if half_life
            else torch.randperm(len(train_ids), device=device)
        ]
        for group in order.split(batch):
            optimizer.zero_grad(set_to_none=True)
            accumulate(
                group,
                forward,
                rows,
                active,
                y,
                members,
                micro_batch,
                podium_weight,
                extra,
                teacher,
                distill,
                order_weight,
                power,
                favourite,
                focus,
                contrast,
                challenge,
                price_error,
                runner_up,
                expected,
                margins,
                withheld,
                guidance,
            )
            nn.utils.clip_grad_norm_(net.parameters(), 1.0)
            optimizer.step()
        if epoch not in stats_at:
            continue
        net.eval()
        exporting = save and epoch == final and device == 'cuda'
        with torch.no_grad(), forecast_precision(exporting):
            raw = (
                torch.cat(
                    [
                        forward(ids)[active[ids]]
                        for ids in torch.arange(first, last, device=device).split(micro_batch or batch)
                    ]
                )
                .cpu()
                .numpy()
            )
        if raw.shape != (finish - stop, 7 if teacher else 6) or not np.isfinite(raw).all():
            raise ValueError('Invalid neural output')
        key = f'{name}_{epoch}'
        cfg = dict(
            blocks=blocks,
            context=context,
            memory=memory,
            podium_weight=podium_weight,
            extra=extra,
            start=start,
            end=end,
            seed=seed,
            epochs=epoch,
            hidden=hidden,
            dropout=dropout,
            batch=batch,
            lr=lr,
            device=device,
            source=data.info['source'],
            teacher=teacher,
            distill=distill,
            order_weight=order_weight,
            no_prices=no_prices,
            decay=decay,
            train_since=train_since,
            division=division,
            preprocess=preprocess,
            categories=categories,
            minimum=minimum,
            power=power,
            favourite=favourite,
            focus=focus,
            contrast=contrast,
            half_life=half_life,
            links=links,
            attentive=attentive,
            input_drop=input_drop,
            schedule_epochs=epochs,
            omit=omit,
            mounted=mounted,
            challenge=challenge,
            price_error=price_error,
            runner_up=runner_up,
            compact=compact,
            expected=expected,
            members=members,
            bends=bends,
            residual=residual,
            margins=margins,
        )
        if micro_batch:
            cfg['micro_batch'] = micro_batch
        if skip_padding:
            cfg['skip_padding'] = True
        if guidance:
            cfg['guidance'] = guidance
        if withheld:
            cfg['withheld'] = withheld
        metrics = None if blind else summarize(data, first, last, raw[:, 0])
        result = dict(
            config=cfg, first=first, last=last, metrics=metrics, seconds=round(time.perf_counter() - t, 1)
        )
        if exporting:
            result['inference_precision'] = 'ieee'
        with (folder / (key + '.npy')).open('xb') as f:
            np.save(f, raw[:, 0], allow_pickle=False)
        with (folder / (key + '_tasks.npy')).open('xb') as f:
            np.save(f, raw[:, 1:], allow_pickle=False)
        with (folder / (key + '.json')).open('x') as out:
            json.dump(result, out, allow_nan=False, indent=2)
        if save and epoch == final:
            torch.save(
                dict(
                    state=net.state_dict(),
                    scale=[torch.tensor(s) for s in stats],
                    vocab=[torch.tensor(m) for m in vocab],
                    history_scale=[torch.tensor(s) for s in seq.stats] if seq else [],
                ),
                folder / (key + '.pt'),
            )
        print(key, result['seconds'], metrics, flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    parser.add_argument('plan', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    data = Dataset(args.folder, training_only=True)
    jobs = json.loads(args.plan.read_text())
    # Keep one CPU matrix and one GPU tensor at most. Compact CPU jobs still
    # build their own columns in bounded chunks. No cache survives the command.
    reuse = len(jobs) > 1 and all(j.get('device', 'cuda') == 'cuda' and not j.get('compact') for j in jobs)
    shared = SharedInputs(data, jobs) if reuse else None
    for job in jobs:
        train(data, args.output, shared=shared, **job)
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
