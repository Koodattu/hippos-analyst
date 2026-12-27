import io
import json
import os
import time
import unittest
from unittest.mock import Mock, patch

from hippos_analyst import server


class VisitTests(unittest.TestCase):
    def setUp(self):
        self.app = server.application('unused.sqlite3', ['horse.koodattu.dev'])
        env = patch.dict(os.environ, HIPPOS_VISITS='on')
        env.start()
        self.addCleanup(env.stop)
        connection = patch('http.client.HTTPSConnection')
        self.https = connection.start()
        self.addCleanup(connection.stop)
        self.client = self.https.return_value
        self.client.getresponse.return_value.status = 200

    def post(self, payload=None, **changes):
        if payload is None:
            payload = {'type': 'pageview', 'pathname': '/horse'}
        data = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        env = {
            'REQUEST_METHOD': 'POST', 'PATH_INFO': '/visit', 'HTTP_HOST': 'horse.koodattu.dev',
            'HTTP_ORIGIN': 'https://horse.koodattu.dev', 'HTTP_X_FORWARDED_PROTO': 'https',
            'HTTP_X_FORWARDED_FOR': '192.0.2.15', 'HTTP_USER_AGENT': 'Example browser',
            'CONTENT_TYPE': 'application/json', 'CONTENT_LENGTH': str(len(data)),
            'wsgi.input': io.BytesIO(data), **changes,
        }
        response = Mock()
        body = b''.join(self.app(env, response))
        status, headers = response.call_args.args
        self.assertEqual(dict(headers)['Cache-Control'], 'no-store')
        if status.startswith('204'):
            self.assertEqual(body, b'')
            self.assertNotIn('Content-Length', dict(headers))
        return int(status[:3])

    def test_rebuilds_public_view_without_private_headers(self):
        self.assertEqual(self.post({'type': 'pageview', 'pathname': '/horse', 'render_ms': 0},
                                   HTTP_X_REAL_IP='203.0.113.1', HTTP_COOKIE='private', HTTP_AUTHORIZATION='private',
                                   HTTP_REFERER='https://horse.koodattu.dev/?id=123'), 204)
        self.https.assert_called_once_with('analytics.koodattu.dev', timeout=2)
        method, path, body, headers = self.client.request.call_args.args
        self.assertEqual((method, path), ('POST', '/api/track'))
        self.assertEqual(headers, {'X-Real-IP': '192.0.2.15', 'User-Agent': 'Example browser',
                                   'Content-Type': 'application/json'})
        event = json.loads(body)
        self.assertEqual(json.loads(event.pop('properties')), {'render_ms': 0})
        self.assertEqual(event, {'site_id': '72b4e0931915', 'hostname': 'horse.koodattu.dev',
                                 'type': 'pageview', 'pathname': '/horse'})
        self.client.close.assert_called_once()

    def test_preserves_browser_negotiation_and_fetch_metadata_for_classification(self):
        headers = {'Accept': '*/*', 'Accept-Encoding': 'gzip, br', 'Accept-Language': 'fi-FI,fi;q=0.9',
                   'Sec-Fetch-Site': 'same-origin', 'Sec-Fetch-Mode': 'cors'}
        env = {'HTTP_' + key.upper().replace('-', '_'): value for key, value in headers.items()}
        self.assertEqual(self.post(**env, HTTP_COOKIE='private', HTTP_ORIGIN='https://horse.koodattu.dev'), 204)
        self.assertEqual(self.client.request.call_args.args[3], {
            **headers, 'Content-Type': 'application/json', 'X-Real-IP': '192.0.2.15', 'User-Agent': 'Example browser',
        })
        self.assertEqual(self.post(HTTP_ACCEPT='value\r\nCookie: private'), 400)
        self.assertEqual(self.client.request.call_count, 1)

    def test_accepts_missing_render_time_and_partial_document_metrics(self):
        self.assertEqual(self.post(), 204)
        self.assertNotIn('properties', json.loads(self.client.request.call_args.args[2]))
        for timings in ({'ttfb': 56}, {'fcp': 300}, {'ttfb': 89, 'fcp': 270}):
            event = {'type': 'performance', 'pathname': '/home', **timings}
            self.assertEqual(self.post(event, HTTP_X_FORWARDED_FOR='2001:db8::1'), 204)
            self.assertEqual(json.loads(self.client.request.call_args.args[2]),
                             {'site_id': '72b4e0931915', 'hostname': 'horse.koodattu.dev', **event})

    def test_refusals_and_disabled_transport_never_reach_rybbit(self):
        self.assertEqual(self.post(HTTP_DNT='1'), 204)
        self.assertEqual(self.post(HTTP_SEC_GPC='1'), 204)
        with patch.dict(os.environ, HIPPOS_VISITS='off'):
            self.assertEqual(self.post(), 403)
        self.https.assert_not_called()

    def test_rejects_untrusted_requests(self):
        for changes, status in [
            ({'HTTP_HOST': 'localhost'}, 403), ({'HTTP_ORIGIN': 'https://other.invalid'}, 403),
            ({'HTTP_X_FORWARDED_PROTO': 'http'}, 403), ({'REQUEST_METHOD': 'GET'}, 405),
            ({'HTTP_X_FORWARDED_FOR': '192.0.2.1, 203.0.113.2'}, 400), ({'HTTP_X_FORWARDED_FOR': ''}, 400),
            ({'QUERY_STRING': 'name=private'}, 400), ({'CONTENT_TYPE': 'text/plain'}, 400),
            ({'HTTP_CONTENT_ENCODING': 'gzip'}, 400), ({'CONTENT_LENGTH': '700'}, 413),
            ({'CONTENT_LENGTH': 'abc'}, 413), ({'CONTENT_LENGTH': '240'}, 400),
        ]:
            with self.subTest(changes=changes):
                self.assertEqual(self.post(**changes), status)
        self.https.assert_not_called()

    def test_rejects_unknown_sections_fields_and_invalid_times(self):
        view = {'type': 'pageview', 'pathname': '/horse'}
        for payload in [
            b'not json', b'null', b'[]', {**view, 'pathname': '/privacy'}, {**view, 'pathname': ['/horse']},
            {**view, 'pathname': '/horse?id=1'}, {**view, 'type': 'custom_event'},
            {**view, 'site_id': 'other'}, {**view, 'properties': '{"name":"private"}'},
            {**view, 'render_ms': True}, {**view, 'render_ms': -1}, {**view, 'render_ms': 120001},
            {**view, 'ttfb': 23}, {**view, 'type': 'performance'},
            {**view, 'type': 'performance', 'fcp': 'private'},
        ]:
            with self.subTest(payload=payload):
                self.assertEqual(self.post(payload), 400)
        self.https.assert_not_called()

    def test_bursts_are_dropped_until_the_next_window(self):
        with patch('hippos_analyst.visits.monotonic') as clock:
            clock.return_value = time.monotonic() + 2
            for _ in range(40):
                self.assertEqual(self.post(), 204)
            self.assertEqual(self.post(), 429)
            self.assertEqual(self.client.request.call_count, 40)
            clock.return_value += 1
            self.assertEqual(self.post(), 204)

    def test_no_retry_or_redirect_on_failure(self):
        self.client.getresponse.return_value.status = 307
        self.assertEqual(self.post(), 502)
        self.client.request.side_effect = TimeoutError()
        self.assertEqual(self.post(), 502)
        self.assertEqual(self.client.request.call_count, 2)
        self.assertEqual(self.client.close.call_count, 2)
