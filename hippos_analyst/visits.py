"""Forward only public section views and timings from the public web app."""

import http.client
import json
import os
from contextlib import closing
from ipaddress import ip_address
from threading import BoundedSemaphore, Lock
from time import monotonic

HOST = 'horse.koodattu.dev'
SECTIONS = frozenset('/' + name for name in (
    'home', 'calendar', 'meeting', 'tracks', 'track', 'horses', 'horse',
    'people', 'person', 'party', 'analytics', 'predictions', 'coverage', 'saved',
))

# One Gunicorn process, 32 threads. Keep capacity for browsing during collector outages.
_slots = BoundedSemaphore(4)
_budget_lock = Lock()
_reset_at = 0
_remaining = 0


def _admit():
    global _reset_at, _remaining
    with _budget_lock:
        now = monotonic()
        if now >= _reset_at:
            _reset_at, _remaining = now + 1, 40
        if not _remaining:
            return False
        _remaining -= 1
        return True


def _event(data):
    if not isinstance(data, dict):
        return None
    path = data.get('pathname')
    if not isinstance(path, str) or path not in SECTIONS:
        return None
    kind = data.get('type')
    fields = data.keys() - {'type', 'pathname'}
    if any(type(data[key]) is not int or not 0 <= data[key] <= 120_000 for key in fields):
        return None
    event = {'site_id': '72b4e0931915', 'hostname': HOST, 'type': kind, 'pathname': path}
    if kind == 'pageview' and fields <= {'render_ms'}:
        if fields:
            event['properties'] = json.dumps({'render_ms': data['render_ms']})
    elif kind == 'performance' and fields and fields <= {'ttfb', 'fcp'}:
        event.update({key: data[key] for key in fields})
    else:
        return None
    return event


def collect(env):
    if (os.getenv('HIPPOS_VISITS') != 'on' or env.get('HTTP_HOST') != HOST
            or env.get('HTTP_ORIGIN') != 'https://' + HOST or env.get('HTTP_X_FORWARDED_PROTO') != 'https'):
        return 403
    if env.get('HTTP_DNT') == '1' or env.get('HTTP_SEC_GPC') == '1':
        return 204
    if env.get('QUERY_STRING') or env.get('HTTP_CONTENT_ENCODING') or env.get('CONTENT_TYPE') != 'application/json':
        return 400
    length = env.get('CONTENT_LENGTH', '')
    if not length.isdecimal() or len(length) > 3 or not 0 < int(length) <= 256:
        return 413

    # Shared Caddy replaces X-Forwarded-For. The web service has no published port.
    address = env.get('HTTP_X_FORWARDED_FOR', '')
    if '%' in address or not env.get('HTTP_USER_AGENT'):
        return 400
    try:
        ip = str(ip_address(address))
    except ValueError:
        return 400
    # Rybbit uses the original browser's request metadata to classify traffic.
    headers = {'Content-Type': 'application/json', 'X-Real-IP': ip}
    for name in ('User-Agent', 'Accept', 'Accept-Encoding', 'Accept-Language', 'Sec-Fetch-Site', 'Sec-Fetch-Mode'):
        value = env.get('HTTP_' + name.upper().replace('-', '_'))
        if value:
            if len(value) > 512 or '\r' in value or '\n' in value:
                return 400
            headers[name] = value
    if not _slots.acquire(blocking=False):
        return 429
    try:
        try:
            body = env['wsgi.input'].read(int(length))
            if len(body) != int(length):
                return 400
            event = _event(json.loads(body.decode('utf-8')))
        except (ValueError, OSError):
            return 400
        if event is None:
            return 400
        if not _admit():
            return 429
        with closing(http.client.HTTPSConnection('analytics.koodattu.dev', timeout=2)) as upstream:
            upstream.request('POST', '/api/track', json.dumps(event), headers)
            return 204 if 200 <= upstream.getresponse().status < 300 else 502
    except (OSError, http.client.HTTPException):
        return 502
    finally:
        _slots.release()
