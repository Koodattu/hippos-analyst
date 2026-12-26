"""Prepare archive-wide lists and statistics between requests, so no visitor waits for them."""

import logging
import sqlite3
import threading
import time
from contextlib import closing
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from . import insights, packing

# The collector commits every few seconds. Rebuilding this often costs a few seconds of work.
INTERVAL = 300
# Reading the finished values between rebuilds stops the system from moving them to disk
# while nobody visits, which made the next visitor wait for seconds.
TOUCH = 60


def pages(today):
    """Requests whose shared data is worth having ready."""
    month = (date.fromisoformat(today) - timedelta(days=30)).isoformat()
    # The orders these lists open in, which read every record.
    yield '/api/directory/horses', {'sort': 'next_date', 'dir': 'asc'}
    yield '/api/directory/people', {'sort': 'entries', 'dir': 'desc'}
    yield '/api/directory/people', {'q': 'a', 'role': 'driver'}
    for role in ('driver', 'trainer'):
        yield '/api/directory/people', {'role': role, 'sort': 'entries', 'dir': 'desc'}
    for role in ('horse', 'driver', 'trainer'):
        for period in ('year', 'all'):
            yield '/api/analytics', {'role': role, 'period': period}
    yield '/api/coverage', {'view': 'summary'}
    for mode in ('forecast', 'backtest'):
        yield '/api/predictions/results', {'from': month, 'to': today, 'mode': mode, 'scope': 'recorded'}
    yield '/api/insights', {}


class Warm:
    """The current shared values and the archive version they describe, replaced as one pair."""

    def __init__(self, open_archive, read):
        self.open_archive, self.read = open_archive, read
        self.current = None, {}
        self.built = None
        self.lock = threading.Lock()
        self.thread = None

    def start(self):
        # Called from the serving process: threads started before Gunicorn forks would be lost.
        with self.lock:
            if self.thread is None:
                self.thread = threading.Thread(target=self.run, name='warm', daemon=True)
                self.thread.start()

    def run(self):
        while True:
            started = time.monotonic()
            try:
                if not self.refresh():
                    self.touch()
                while time.monotonic() - started < INTERVAL:
                    time.sleep(TOUCH)
                    self.touch()
            except Exception:
                # Requests keep the previous values; the next round tries again.
                logging.getLogger(__name__).exception('Preparing shared data failed')
                time.sleep(TOUCH)

    def touch(self):
        version, values = self.current
        if self.built is None:
            return
        with closing(self.open_archive()) as db:
            for path, params in pages(self.built[1]):
                self.prepare(db, values, version, path, {'today': self.built[1], **params})

    def refresh(self):
        """Replace the values if the archive or the day has changed."""
        today = datetime.now(ZoneInfo('Europe/Helsinki')).date().isoformat()
        previous = self.current[1]
        values = {}
        facts = previous.get('insights')
        if facts and time.monotonic() - facts[0] < insights.REFRESH_SECONDS:
            values['insights'] = facts
        with closing(self.open_archive()) as db:
            version = packing.version(db)
            if self.built == (version, today):
                return False
            for path, params in pages(today):
                self.prepare(db, values, version, path, {'today': today, **params})
            # Rebuilt facts start without the totals of each year.
            for year in insights.years(values) if values.get('insights') is not facts else ():
                self.prepare(db, values, version, '/api/insights', {'today': today, 'year': year})
        self.current = version, values
        self.built = version, today
        return True

    def prepare(self, db, values, version, path, params):
        db.execute('BEGIN')
        try:
            self.read(db, values, version, path, {key: [value] for key, value in params.items()})
        except (LookupError, sqlite3.OperationalError):
            logging.getLogger(__name__).warning('Could not prepare %s', path)
        finally:
            db.rollback()
