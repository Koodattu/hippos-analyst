"""Private local cache of public FMI hourly weather observations. No race data in requests.

Ilmatieteen laitoksen avoin data, säähavaintojen tuntiarvot (CC BY 4.0).
https://www.ilmatieteenlaitos.fi/avoin-data-lisenssi
"""

import argparse
import calendar
import gzip
import json
import math
import re
import time
from collections import defaultdict
from datetime import date
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, build_opener
from xml.etree import ElementTree

from hippos_analyst import api
from .sport import trip

FIELDS = ('TA_PT1H_AVG', 'PRA_PT1H_ACC', 'WS_PT1H_AVG', 'RH_PT1H_AVG')
MAX_DISTANCE = 35.0


def parse(xml):
    """Match station coordinates and UTC observations without relying on row order by site."""
    if b'<!DOCTYPE' in xml or b'<!ENTITY' in xml:
        raise ValueError('Unexpected XML declaration')
    root = ElementTree.fromstring(xml)
    stations, records = {}, []
    for element in root.findall('.//{*}Point'):
        code = element.get('{http://www.opengis.net/gml/3.2}id', '')
        match = re.fullmatch('point-([0-9]+)', code)
        if match:
            xy = tuple(map(float, element.findtext('{*}pos').split()))
            stations[xy] = int(match[1])
    for grid in root.findall('.//{*}MultiPointCoverage'):
        fields = tuple(field.get('name') for field in grid.findall('.//{*}field'))
        if set(fields) != set(FIELDS) or len(fields) != len(FIELDS):
            raise ValueError('Unknown FMI series')
        order = [fields.index(f) for f in FIELDS]
        points = grid.findtext('.//{*}positions').strip().splitlines()
        values = grid.findtext('.//{*}doubleOrNilReasonTupleList').strip().splitlines()
        for line, row in zip(points, values, strict=True):
            lat, lon, instant = line.split()
            xy = float(lat), float(lon)
            obs = row.split()
            if len(obs) != len(fields) or xy not in stations:
                raise ValueError('Missing observation coordinate or value')
            sample = [float(obs[i]) for i in order]
            records.append([stations[xy], int(instant), *[v if math.isfinite(v) else None for v in sample]])
    if not records:
        raise ValueError('FMI returned no hourly records')
    return dict(stations={str(code): xy for xy, code in stations.items()}, rows=records)


def fetch(opener, start, end, **region):
    args = dict(
        service='WFS',
        version='2.0.0',
        request='getFeature',
        storedquery_id='fmi::observations::weather::hourly::multipointcoverage',
        parameters=','.join(FIELDS),
        starttime=start,
        endtime=end,
        **region,
    )
    request = Request(
        'https://opendata.fmi.fi/wfs?' + urlencode(args),
        headers={'User-Agent': 'hippos-analyst/0.1 (private weather study)', 'Accept-Encoding': 'gzip'},
    )
    with opener.open(request, timeout=60) as response:
        stream = (
            gzip.GzipFile(fileobj=response)
            if response.headers.get('Content-Encoding') == 'gzip'
            else response
        )
        xml = stream.read(6_000_001)
        if len(xml) > 6_000_000:
            raise ValueError('Unexpected FMI payload size')
    return parse(xml)


def months(data):
    available = defaultdict(set)
    coords = data.load('context')[data.starts[:-1], 4:6]
    for day, (lat, lon) in zip(data.days, coords, strict=True):
        if 59 <= lat <= 71 and 19 <= lon <= 32:
            available[day[:7]].add((round(float(lat), 4), round(float(lon), 4)))
    return available


def choose(catalog, locations):
    """For each variable include a nearby reporting station and a fallback where possible."""
    ids = set()
    observed = defaultdict(set)
    for code, _, *values in catalog['rows']:
        for i, v in enumerate(values):
            if v is not None:
                observed[code].add(i)
    for xy in locations:
        distances = sorted((trip(xy, ll), int(k)) for k, ll in catalog['stations'].items())
        for variable in (0, 1, 2):
            candidates = [s for d, s in distances if d <= MAX_DISTANCE and variable in observed[s]]
            ids.update(candidates[:2])
    return sorted(ids)


def download(data, folder, limit):
    if not 1 <= limit <= 650:
        raise ValueError('Select a bounded run')
    folder.mkdir(exist_ok=True, parents=True)
    opener = build_opener(api.NoRedirects())
    periods = months(data)
    catalogs = {}
    count = 0

    def cached(key, *args, **kwargs):
        nonlocal count
        path = folder / (key + '.json.gz')
        if path.exists():
            if key.startswith('catalog'):
                with gzip.open(path) as src:
                    return json.load(src)
            return
        if count:
            time.sleep(4)
        try:
            value = fetch(opener, *args, **kwargs)
        except TimeoutError:
            # Retry a lost connection once. HTTP errors and rate limits always stop the run.
            print('Reading timed out for', key, 'retrying once after a pause', flush=True)
            time.sleep(45)
            value = fetch(opener, *args, **kwargs)
        with gzip.open(path, 'xt', encoding='utf-8', compresslevel=3) as out:
            json.dump(value, out, separators=(',', ':'), allow_nan=False)
        count += 1
        if count < 4 or count % 20 == 0:
            print(count, key, len(value['stations']), len(value['rows']), flush=True)
        return value

    for month, locations in sorted(periods.items(), reverse=True):
        year, m = map(int, month.split('-'))
        if year not in catalogs:
            catalogs[year] = cached(
                f'catalog-{year}', f'{year}-07-14T10:00:00Z', f'{year}-07-14T13:00:00Z', bbox='19,59,32,71'
            )
            if count >= limit:
                return
        ids = choose(catalogs[year], locations)
        last = min(str(date(year, m, calendar.monthrange(year, m)[1])), data.days[-1])
        for i in range(0, len(ids), 18):
            chunk = ids[i : i + 18]
            cached(
                f'hourly-{month}-{i}',
                month + '-01T00:00:00Z',
                last + 'T23:00:00Z',
                fmisid=','.join(map(str, chunk)),
            )
            if count >= limit:
                return
    print('Saved requests', count)


if __name__ == '__main__':
    from .dataset import Dataset

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--limit', type=int, default=1)
    args = parser.parse_args()
    download(Dataset(args.folder), args.output, args.limit)
