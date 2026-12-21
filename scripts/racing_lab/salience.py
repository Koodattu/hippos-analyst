"""Compress the input by estimating sensitivity to a change in the top two scores.

Rank features on the training prefix only. The output is a design for a new
model, never an explanation of what causally determines a race result.
"""

import argparse
import json
from pathlib import Path

import numpy as np
import torch

from . import neural, serving
from .blocks import Blocks
from .dataset import Dataset
from .probes import columns
from .scoring import Span


def field_effect(net, features):
    sizes = features['sizes']
    mask = np.arange(max(sizes)) < sizes[:, None]
    offsets = (np.cumsum(sizes) - sizes)[:, None] + np.arange(max(sizes))
    index = torch.as_tensor(np.where(mask, offsets, 0))
    valid = torch.as_tensor(mask)
    keys = net.cfg['blocks']
    x = np.column_stack([features[k] for k in keys])
    x = neural.transform(x, keys, net.cfg['preprocess'])
    x = neural.unpack(torch.as_tensor(neural.pack(x, net.scale))).requires_grad_()
    history = net.history(features['past'], index)
    logits = net.model(x[index], valid, history)[:, :, 0]
    best = logits.masked_fill(~valid, -1.0e5).topk(2, dim=1).values
    (gradient,) = torch.autograd.grad((best[:, 0] - best[:, 1]).sum(), x)
    return gradient.detach().numpy(), x.detach().numpy()


def select(data, model):
    meta = json.loads(model.with_suffix('.json').read_text())
    cfg = meta['config']
    if (
        cfg['source'] != data.info['source']
        or cfg['start'] != '2022'
        or not cfg['compact']
        or cfg['links']
        or cfg['categories']
        or not cfg['memory']
        or cfg['blocks'][0] != 'base'
    ):
        raise ValueError('Expected the pre-2022 packed network')
    net = serving.Network(model.with_suffix('.pt'), cfg)
    p = Span(data, '2019', '2022')
    if p.last != meta['first']:
        raise ValueError('Training cutoff mismatch')
    # One race in five. The sample never touches a 2022 or later result.
    fields = np.arange(0, len(p.sizes), 5)
    sizes = p.sizes[fields]
    keep = np.repeat(np.arange(len(p.sizes)) % 5 == 0, p.sizes)
    pack = dict(sizes=sizes)
    keys = []
    for key in cfg['blocks']:
        pack[key] = data.load(key)[p.rows][keep]
        keys.extend((key, c) for c in columns(data, key))
    now = np.flatnonzero(keep) + p.rows.start
    pack['past'] = serving.prior(data, now, data.load('history')[now])
    batches = []
    edge = np.r_[0, np.cumsum(sizes)]
    for i in range(0, len(fields), 128):
        b = slice(edge[i], edge[min(i + 128, len(fields))])
        part = {k: v[b] for k, v in pack.items() if k != 'sizes'}
        batches.append(field_effect(net, dict(part, sizes=sizes[i : i + 128])))
    grad, inputs = [np.concatenate(v) for v in zip(*batches, strict=True)]
    rms = np.sqrt(np.square(grad).mean(axis=0)) * inputs.std(axis=0)
    importance = np.hypot(*np.split(rms, 2))
    order = np.argsort(-importance, kind='stable')
    return dict(
        training_before=cfg['start'],
        races=len(fields),
        ranked=[
            dict(block=keys[i][0], column=keys[i][1], effect=float(importance[i]))
            for i in order
            if keys[i][0] != 'base'
        ],
    )


def apply(data, selection):
    features = selection['ranked']
    for name, left, right in [('essential', 0, 128), ('additional', 128, 320)]:
        subset = features[left:right]
        labels = [r['block'] + '__' + r['column'] for r in subset]
        table = np.empty((len(data.ids), len(labels)), dtype='f')
        for key in sorted({r['block'] for r in subset}):
            values = data.load(key)
            names = columns(data, key)
            cols = [(j, names.index(r['column'])) for j, r in enumerate(subset) if r['block'] == key]
            a, b = zip(*cols, strict=True)
            for i in range(0, len(table), 16000):
                rows = slice(i, i + 16000)
                table[rows, a] = values[rows, b]
        sink = Blocks(data, {name: labels})
        sink.values[name].frombytes(table.tobytes())
        sink.save()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    parser.add_argument('model', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--preview', type=Path)
    args = parser.parse_args()
    torch.set_num_threads(1)
    dataset = Dataset(args.folder)
    selection = select(dataset, args.model)
    with args.output.open('x') as out:
        json.dump(selection, out, indent=2)
    apply(dataset, selection)
    if args.preview:
        apply(Dataset(args.preview), selection)
