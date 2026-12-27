// Public site ID. Clear it to disable measurement for this release.
const siteId = '72b4e0931915';
const hostname = 'horse.koodattu.dev';
const choiceKey = 'hippos.visits.v1';
const sections = new Set(['home', 'calendar', 'meeting', 'tracks', 'track', 'horses', 'horse',
  'people', 'person', 'party', 'analytics', 'predictions', 'coverage', 'saved']);

export function visits(win, showChoice) {
  if (!siteId || win.location.origin !== 'https://' + hostname) return null;
  const { document, navigator, performance } = win;
  let storageFailed = false;
  function preference() {
    if (navigator.globalPrivacyControl || navigator.doNotTrack === '1' || win.doNotTrack === '1') return 'blocked';
    if (storageFailed) return 'failed';
    try {
      return win.localStorage.getItem(choiceKey) ?? 'yes';
    } catch {
      return 'blocked';
    }
  }

  let choice = preference();
  let current, pending, requests, entry;
  let documentTiming = choice === 'yes' && document.visibilityState === 'visible';
  const allowed = () => choice === 'yes' && preference() === 'yes';

  function send(event) {
    if (!allowed()) return;
    requests ??= new AbortController();
    win.fetch('https://analytics.koodattu.dev/api/track', {
      method: 'POST', credentials: 'omit', referrerPolicy: 'no-referrer', redirect: 'error',
      headers: { 'Content-Type': 'application/json' }, keepalive: true, signal: requests.signal,
      body: JSON.stringify({ site_id: siteId, hostname, ...event }),
    }).catch(() => {}); // Never retry or interrupt browsing when collection is blocked.
  }

  function flush() {
    if (!pending || document.visibilityState !== 'visible' || !allowed()) return;
    const { pathname, duration } = pending;
    pending = null;
    const properties = duration === undefined ? undefined : JSON.stringify({ render_ms: duration });
    send({ type: 'pageview', pathname, properties });
    if (documentTiming) {
      entry = pathname;
      documentTiming = false;
    }
  }

  // First paint may arrive after the initial render. Read it on departure,
  // while the first section still owns the document timings.
  function reportLoad() {
    if (!entry || !allowed()) return;
    const pathname = entry;
    entry = null;
    const ttfb = performance.getEntriesByType?.('navigation')[0]?.responseStart;
    const fcp = performance.getEntriesByName?.('first-contentful-paint', 'paint')[0]?.startTime;
    const metrics = {};
    if (ttfb > 0) metrics.ttfb = Math.round(ttfb);
    if (fcp > 0) metrics.fcp = Math.round(fcp);
    if (Object.keys(metrics).length) send({ type: 'performance', pathname, ...metrics });
  }

  function sync() {
    const next = preference();
    if (next !== choice) {
      choice = next;
      pending = entry = null;
      documentTiming = false;
      requests?.abort();
      requests = null;
      showChoice(choice);
      // Re-enabling statistics never replays previous pages.
      if (allowed() && current) pending = { pathname: current };
    }
    if (document.visibilityState !== 'visible') {
      documentTiming = false;
      reportLoad();
    }
    flush();
  }

  showChoice(choice);
  win.addEventListener('storage', sync);
  document.addEventListener('visibilitychange', sync);
  win.addEventListener('pagehide', reportLoad);
  win.addEventListener('pageshow', event => {
    if (event.persisted && current && allowed()) pending = { pathname: current };
    sync();
  });

  return {
    preference,
    choose(enabled) {
      try {
        win.localStorage.setItem(choiceKey, enabled ? 'yes' : 'no');
      } catch {
        storageFailed = true;
      }
      sync();
    },
    start() {
      if (allowed() && document.visibilityState === 'visible') return performance.now();
    },
    commit(name, started, inPlace) {
      if (inPlace && current) return;
      reportLoad();
      current = sections.has(name) ? '/' + name : null;
      pending = null;
      if (!current) documentTiming = false;
      if (!current || !allowed()) return;
      const duration = started === undefined || document.visibilityState !== 'visible'
        ? undefined : Math.round(performance.now() - started);
      pending = { pathname: current, duration };
      flush();
    },
    failed() {
      reportLoad();
      current = pending = null;
      documentTiming = false;
    },
  };
}
