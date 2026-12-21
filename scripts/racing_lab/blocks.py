"""Write independent named feature blocks in identical starter order."""

import json
from array import array

import numpy as np


class Blocks:
    def __init__(self, dataset, columns, *, bounded=False):
        self.data = dataset
        self.columns = columns
        self.values = {k: array('f') for k in columns}
        self.headers = {}
        self.counts = {}
        for name, keys in columns.items():
            if len(set(keys)) != len(keys):
                raise ValueError(f'Duplicate column in {name}')
            path = dataset.folder / (name + '.npy')
            if path.exists() or path.with_suffix('.columns.json').exists():
                raise FileExistsError(name)
            if bounded:
                # Append contiguous rows without keeping a growing output mapping resident.
                # The companion metadata, published last, marks the array complete.
                header = dict(
                    shape=(len(dataset.ids), len(keys)), fortran_order=False, descr=np.dtype('f').str
                )
                with path.open('xb') as out:
                    np.lib.format.write_array_header_1_0(out, header)
                    self.headers[name] = out.tell()
                self.counts[name] = 0

    def flush(self, name):
        width = len(self.columns[name])
        rows = np.frombuffer(self.values[name], dtype='f').reshape(-1, width)
        first = self.counts[name]
        last = first + len(rows)
        if last > len(self.data.ids) or np.isinf(rows).any():
            raise ValueError(f'Bad rows in {name}')
        with (self.data.folder / (name + '.npy')).open('ab') as out:
            if out.tell() != self.headers[name] + first * width * rows.itemsize:
                raise ValueError('Output size changed for ' + name)
            out.write(rows)
        self.counts[name] = last
        self.values[name] = array('f')

    def append(self, name, row):
        if len(row) != len(self.columns[name]):
            raise ValueError(f'{name} has {len(row)} values for {len(self.columns[name])} columns')
        self.values[name].extend(row)
        if self.headers and len(self.values[name]) >= 131072:
            self.flush(name)

    def save(self):
        for name, columns in self.columns.items():
            if self.headers:
                self.flush(name)
                if self.counts[name] != len(self.data.ids):
                    raise ValueError(f'Incomplete rows in {name}')
                shape = (self.counts[name], len(columns))
            else:
                rows = np.frombuffer(self.values[name], dtype=np.float32).reshape(-1, len(columns))
                if len(rows) != len(self.data.ids) or np.isinf(rows).any():
                    raise ValueError(f'Bad rows in {name}')
                with (self.data.folder / (name + '.npy')).open('xb') as f:
                    np.save(f, rows, allow_pickle=False)
                shape = rows.shape
            with (self.data.folder / (name + '.columns.json')).open('x') as f:
                json.dump(dict(source=self.data.info['source'], block=name, columns=columns), f, indent=2)
            print(name, shape, flush=True)
