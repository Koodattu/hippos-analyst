"""Package the private CPU checkpoint and out-of-time logits, never names, labels or cards."""

import argparse
import io
import json
from pathlib import Path
from zipfile import ZipFile

import numpy as np

from . import feedback, serving
from .dataset import Dataset
from .scoring import Period


def build(root, export, matrix, walk, destination):
    data = Dataset(matrix)
    meta = json.loads((export / 'manifest.json').read_text())
    (name,) = meta['groups']['net']
    model = meta['models'][name]
    cfg = model['config']
    path = serving.path_for(root, name, '.pt')
    if (
        model['sha256'] != serving.checksum(path)
        or cfg['source'] != data.info['source']
        or cfg['start'] != data.info['before']
        or meta['schema'] != serving.schema(data, [cfg])
    ):
        raise ValueError('Checkpoint does not match the training matrix')
    span = Period(data, feedback.warmup(data), cfg['start'])
    scores = feedback.historical_scores(data, walk)
    if scores.shape != (len(span.ids), 5) or not np.array_equal(scores, scores.astype('f')):
        raise ValueError('Expected lossless single-precision teacher scores')
    history = io.BytesIO()
    np.savez_compressed(
        history,
        scores=scores.astype('f'),
        sizes=span.sizes,
        signatures=np.array([r['signature'] for r in span.races], dtype='S64'),
    )
    info = dict(
        groups={'net': ['six']},
        models={'six': model},
        parameters=None,
        schema=meta['schema'],
        through=span.days[-1],
        races=int(span.last),
    )
    with ZipFile(destination, 'x') as out:
        out.writestr('manifest.json', json.dumps(info))
        out.write(path, 'six.pt')
        out.writestr('history.npz', history.getvalue())
    print(span.last, len(scores), serving.checksum(destination))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('root', 'export', 'matrix', 'walk', 'destination'):
        parser.add_argument(key, type=Path)
    build(**vars(parser.parse_args()))
