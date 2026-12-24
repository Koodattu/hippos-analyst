// Runs before the first paint, so a saved theme never flashes the other one.
(() => {
  const key = 'hippos.theme';
  const system = matchMedia('(prefers-color-scheme: dark)');
  const root = document.documentElement;
  const saved = () => {
    try { return localStorage.getItem(key); } catch { return null; }
  };
  function apply(theme = saved()) {
    root.dataset.theme = ['light','dark'].includes(theme) ? theme : system.matches ? 'dark' : 'light';
    document.querySelector('meta[name="theme-color"]').content = root.dataset.theme === 'dark' ? '#18211d' : '#ffffff';
  }
  system.addEventListener('change', () => apply());
  window.toggleTheme = () => {
    const next = root.dataset.theme === 'dark' ? 'light' : 'dark';
    try { localStorage.setItem(key, next); } catch { /* The choice still holds for this visit. */ }
    apply(next);
    return next;
  };
  apply();
})();
