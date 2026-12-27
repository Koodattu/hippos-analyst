import re
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock
from zipfile import ZipFile

from hippos_analyst import backup, prediction_store, server, store


class DeploymentTests(unittest.TestCase):
    def test_host_health_methods_and_asset_revalidation(self):
        with tempfile.TemporaryDirectory() as temp:
            db = Path(temp) / 'archive.sqlite3'
            app = server.application(db, ['hippos.example', 'horse.koodattu.dev'])

            def request(path, host='hippos.example:443', method='GET', **headers):
                response = Mock()
                body = b''.join(app(dict(PATH_INFO=path, REQUEST_METHOD=method, HTTP_HOST=host,
                                         **headers), response))
                status, fields = response.call_args.args
                return int(status[:3]), dict(fields), body

            self.assertEqual(request('/healthz')[0], 503)
            self.assertFalse(db.exists())
            store.connect(db).close()
            self.assertEqual(request('/healthz')[2], b'ok')
            self.assertEqual(request('/healthz', host='other.example', HTTP_X_FORWARDED_HOST='localhost')[0], 403)
            self.assertEqual(request('/healthz', method='POST')[0], 405)
            status, headers, body = request('/app.mjs')
            self.assertEqual(status, 200)
            self.assertEqual(request('/app.mjs', HTTP_IF_NONE_MATCH=headers['ETag'])[0], 304)
            status, head, empty = request('/app.mjs', method='HEAD')
            self.assertEqual((status, int(head['Content-Length']), empty), (200, len(body), b''))

            # The page names its files by content. Only the current name may be kept for good.
            page = request('/')
            self.assertEqual(page[1]['Cache-Control'], 'private, no-cache')
            for path, mime, signature in (
                ('/favicon.ico', 'image/x-icon', b'\x00\x00\x01\x00'),
                ('/icon.svg', 'image/svg+xml', b'<svg'),
                ('/apple-icon.png', 'image/png', b'\x89PNG'),
            ):
                self.assertIn(f'href="{path}"'.encode(), page[2])
                status, headers, icon = request(path)
                self.assertEqual((status, headers['Content-Type']), (200, mime))
                self.assertTrue(icon.startswith(signature))

            named = re.search(rb'src="(/assets/[0-9a-f]{16}/app\.mjs)"', page[2])[1].decode()
            self.assertNotRegex(page[2], rb'(href|src)="/[\w-]+\.(js|mjs|css)"')
            status, headers, content = request(named)
            self.assertEqual((status, content), (200, body))
            self.assertIn('immutable', headers['Cache-Control'])
            self.assertEqual(request('/assets/0000000000000000/app.mjs')[1]['Cache-Control'], 'private, no-cache')
            self.assertEqual(request(named.replace('app.mjs', 'missing.mjs'))[0], 404)
            status, headers, _ = request(named.replace('app.mjs', 'visits.mjs'))
            self.assertEqual((status, headers['Content-Type']), (200, 'text/javascript; charset=utf-8'))
            self.assertNotIn('analytics.koodattu.dev', page[1]['Content-Security-Policy'])
            policy = request('/', host='horse.koodattu.dev')[1]['Content-Security-Policy']
            self.assertIn("connect-src 'self';", policy)
            self.assertNotIn('analytics.koodattu.dev', policy)
            self.assertIn("default-src 'self';", policy)
            for path in re.findall(rb'(?:href|src)="(/assets/[^"]+)"', page[2]):
                self.assertEqual(request(path.decode())[0], 200)

    def test_only_successful_reads_without_the_clock_are_reused_by_browsers(self):
        with tempfile.TemporaryDirectory() as temp:
            db = Path(temp) / 'archive.sqlite3'
            store.connect(db).close()
            app = server.application(db)

            def cache(path, query=''):
                response = Mock()
                app(dict(PATH_INFO=path, QUERY_STRING=query, REQUEST_METHOD='GET', HTTP_HOST='localhost'), response)
                return dict(response.call_args.args[1])['Cache-Control']

            self.assertEqual(cache('/api/overview'), 'no-store')
            self.assertEqual(cache('/api/calendar', 'from=2026-10-23&to=2026-10-24'), 'private, max-age=15')
            self.assertIn('max-age=60', cache('/api/directory/horses', 'today=2026-10-23'))
            self.assertEqual(cache('/api/directory/horses', 'today=never'), 'no-store')
            self.assertEqual(cache('/api/race', 'date=2026-10-23&track=H&number=1'), 'no-store')

    def test_live_backup_restores_archive_predictions_model_and_retains_complete_sets(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            path, dest = root / 'hippos.sqlite3', root / 'backups'
            model = root / 'v3'
            model.mkdir()
            (model / 'model.cbm').write_bytes(b'model')
            (model / 'report.json').write_text('{}')
            with closing(store.connect(path)) as archive, closing(prediction_store.connect(path)) as predictions:
                with archive, predictions:
                    archive.execute("UPDATE control SET paused_reason='transfer'")
                    predictions.execute("INSERT INTO models VALUES('v3',1,'local','{}')")
                first = backup.backup(path, dest, model=model, keep=1)
                with self.assertRaises(FileNotFoundError):
                    backup.backup(path, dest, model=root / 'missing', keep=1)
                self.assertEqual(list(dest.iterdir()), [first])
                bundle = backup.backup(path, dest, model=model, keep=1)
                self.assertEqual(list(dest.iterdir()), [bundle])
            restored = root / 'restored'
            with ZipFile(bundle) as z:
                self.assertIsNone(z.testzip())
                z.extractall(restored)
            self.assertEqual((restored / 'models/v3/model.cbm').read_bytes(), b'model')
            with closing(sqlite3.connect(restored / path.name)) as db:
                self.assertEqual(db.execute('SELECT paused_reason FROM control').fetchone(), ('transfer',))
            with closing(sqlite3.connect(restored / prediction_store.path_for(path).name)) as db:
                self.assertEqual(db.execute('SELECT id FROM models').fetchone(), ('v3',))
