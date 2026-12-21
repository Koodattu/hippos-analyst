"""Fetch only missing, public track forecasts for a private noncommercial study.

Source and attribution: https://open-meteo.com/en/docs/previous-runs-api (CC BY 4.0).
No horse, race or person identifiers are sent. Stops on any refusal or bad response.
"""

import argparse
import gzip
import json
import re
import time
from collections import Counter, defaultdict
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, build_opener

from hippos_analyst import api, learning

VARIABLES = ('temperature_2m_previous_day1', 'precipitation_previous_day1', 'wind_speed_10m_previous_day1')


def quarters(source, through):
    venues, dates = defaultdict(Counter), Counter()
    for g in learning.read_private(source):
        day, track, _ = g['key']
        r = g['race']
        if not '2024-01-01' <= day <= through or not r.get('latitude') or not r.get('longitude'):
            continue
        lat, lon = float(r['latitude']), float(r['longitude'])
        if not (59 <= lat <= 71 and 19 <= lon <= 32 and re.fullmatch('[A-Z0-9_-]+', track)):
            continue
        venues[track][(round(lat, 3), round(lon, 3))] += 1
        first = date(int(day[:4]), ((int(day[5:7]) - 1) // 3) * 3 + 1, 1)
        dates[track, first] += 1
    for (track, start), n in dates.most_common():
        end = min(
            (start + timedelta(days=93)).replace(day=1) - timedelta(days=1), date.fromisoformat(through)
        )
        yield track, start, end, venues[track].most_common(1)[0][0], n


def download(source, directory, through, limit=1):
    if not 1 <= limit <= 300:
        raise ValueError('Choose 1–300 missing quarters')
    directory.mkdir(exist_ok=True, parents=True)
    opener = build_opener(api.NoRedirects())
    count = 0
    for track, start, end, (lat, lon), _ in quarters(source, through):
        path = directory / f'rolling-weather-{track}-{start}.json.gz'
        if path.exists() or (source.parent.parent / path.name).exists():
            continue
        if count >= limit:
            break
        if count:
            time.sleep(6)
        query = urlencode(
            dict(
                latitude=lat,
                longitude=lon,
                hourly=','.join(VARIABLES),
                start_date=start,
                end_date=end,
                timezone='UTC',
            )
        )
        request = Request(
            'https://previous-runs-api.open-meteo.com/v1/forecast?' + query,
            headers={'User-Agent': 'hippos-analyst/0.1 (noncommercial weather research)'},
        )
        with opener.open(request, timeout=45) as reply:
            obj = json.load(reply)
        data = obj['hourly']
        length = ((end - start).days + 1) * 24
        if (
            obj.get('utc_offset_seconds') != 0
            or data['time'][0] != str(start) + 'T00:00'
            or data['time'][-1] != str(end) + 'T23:00'
            or any(len(data[k]) != length for k in ('time', *VARIABLES))
        ):
            raise ValueError('Unexpected weather response')
        with gzip.open(path, 'xt', encoding='utf-8') as file:
            json.dump(data, file, allow_nan=False)
        count += 1
        if count == 1 or count % 20 == 0:
            print('Saved quarters', count, flush=True)
    print('Total downloaded', count)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('directory', type=Path)
    parser.add_argument('--through', required=True)
    parser.add_argument('--limit', type=int, default=1)
    args = parser.parse_args()
    download(args.source, args.directory, args.through, args.limit)
