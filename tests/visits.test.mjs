import test from 'node:test';
import assert from 'node:assert/strict';
import { visits } from '../hippos_analyst/web/visits.mjs';

function browser(choice, origin = 'https://horse.koodattu.dev') {
  const events = [], states = [];
  const win = Object.assign(new EventTarget(), {
    location: { origin, hash: '#/horse?id=123&name=Private' },
    document: Object.assign(new EventTarget(), { visibilityState: 'visible', title: 'Private' }),
    navigator: {},
    localStorage: { getItem: () => choice, setItem: (_, value) => { choice = value; } },
    performance: {
      now: () => 180.5,
      getEntriesByType: () => [{ responseStart: 53.8 }],
      getEntriesByName: () => [],
    },
    async fetch(url, options) {
      events.push({ url, ...options, body: JSON.parse(options.body) });
      return new Response(null, { status: 204 });
    },
  });
  const tracker = visits(win, state => states.push(state));
  function visible(value) {
    win.document.visibilityState = value ? 'visible' : 'hidden';
    win.document.dispatchEvent(new Event('visibilitychange'));
  }
  return { win, tracker, events, states, visible };
}

test('permission starts at the current section without replay or private fields', () => {
  const { tracker, events, states, visible } = browser(null);
  assert.equal(tracker.start(), undefined);
  tracker.commit('home');
  tracker.choose(false);
  tracker.commit('horse');
  assert.equal(events.length, 0);
  tracker.choose(true);
  visible(false);
  visible(true);
  assert.deepEqual(states, [null, 'no', 'yes']);
  assert.equal(events.length, 1);
  const [event] = events;
  assert.equal(event.url, 'https://analytics.koodattu.dev/api/track');
  assert.equal(event.credentials, 'omit');
  assert.equal(event.referrerPolicy, 'no-referrer');
  assert.equal(event.redirect, 'error');
  assert.deepEqual(event.body, {
    site_id: '72b4e0931915', hostname: 'horse.koodattu.dev', type: 'pageview', pathname: '/horse',
  });
  tracker.commit('private/name');
  assert.equal(events.length, 1);
});

test('first paint may arrive late and belongs to the entry page exactly once', () => {
  const { win, tracker, events, visible } = browser('yes');
  tracker.commit('horses', 120);
  tracker.commit('horses', 130, true);
  win.performance.getEntriesByName = () => [{ startTime: 192 }];
  tracker.commit('horse', 140);
  tracker.commit('horse', 160);
  visible(false);
  win.dispatchEvent(new Event('pagehide'));
  visible(true);
  win.dispatchEvent(Object.assign(new Event('pageshow'), { persisted: true }));
  assert.deepEqual(events.map(({body}) => [body.type, body.pathname]), [
    ['pageview', '/horses'], ['performance', '/horses'], ['pageview', '/horse'],
    ['pageview', '/horse'], ['pageview', '/horse'],
  ]);
  assert.deepEqual(JSON.parse(events[0].body.properties), { render_ms: 61 });
  assert.deepEqual(events[1].body, {
    site_id: '72b4e0931915', hostname: 'horse.koodattu.dev', type: 'performance',
    pathname: '/horses', ttfb: 54, fcp: 192,
  });
});

test('hidden, failed and withdrawn visits are discarded, including across tabs', () => {
  const { win, tracker, events, visible } = browser('yes');
  visible(false);
  tracker.commit('people');
  tracker.failed();
  visible(true);
  assert.equal(events.length, 0);
  tracker.commit('saved');
  visible(false);
  tracker.commit('person');
  win.localStorage.setItem('', 'no');
  win.dispatchEvent(new Event('storage'));
  visible(true);
  assert.equal(events.length, 1);
  assert.ok(events[0].signal.aborted);
  tracker.choose(true);
  tracker.choose(false);
  tracker.commit('home');
  assert.equal(events.length, 2);
});

test('no collection on previews, privacy signals or storage failure', () => {
  assert.equal(browser('yes', 'http://localhost:8765').tracker, null);
  assert.equal(browser('yes', 'https://horse.koodattu.dev.example').tracker, null);
  for (const setting of [{ globalPrivacyControl: true }, { doNotTrack: '1' }]) {
    const { tracker, win, events } = browser('yes');
    Object.assign(win.navigator, setting);
    tracker.commit('home');
    assert.equal(events.length, 0);
  }
  const { tracker, win, events } = browser('yes');
  win.localStorage.setItem = () => { throw new Error('unavailable'); };
  tracker.choose(false);
  tracker.commit('home');
  assert.equal(events.length, 0);
});

test('withdrawing before leaving suppresses timing, and blocked requests never retry', async () => {
  const { tracker, win, events, visible } = browser('yes');
  tracker.commit('home', tracker.start());
  tracker.choose(false);
  visible(false);
  visible(true);
  assert.equal(events.length, 1);
  let attempts = 0;
  win.fetch = async () => { attempts++; throw new TypeError('blocked'); };
  tracker.choose(true);
  await Promise.resolve();
  assert.equal(attempts, 1);
});
