import { escapeHtml as e, returnContext, route } from './model.mjs';
import { fi as t } from './locales/fi.mjs';
import { icon, link, roleText } from './ui.mjs';
import { avatar, rememberFaces } from './photos.mjs';

export const searchDialog = () => `<dialog id="site-search" class="site-search" aria-label="${e(t.searchAll)}">
  <form method="dialog" role="search">${icon('search')}<input type="search" name="q" autocomplete="off" spellcheck="false" maxlength="200" aria-label="${e(t.searchAll)}" placeholder="${e(t.searchAll)}">
    <button type="button" class="icon-button" data-close-search aria-label="${e(t.closeSearch)}">${icon('close')}</button></form>
  <div class="search-results" aria-live="polite"></div></dialog>`;

export function searchResults({horses, people, tracks}, returnTo) {
  const row = (target, params, picture, name, detail) => `<li>${link(target,{...params,returnTo},`${picture}<span><strong>${e(name)}</strong><small>${e(detail)}</small></span>`)}</li>`;
  const groups = [
    [t.horses, horses.map(h => row('horse',{id:h.id},avatar('horse',h.id,h.name),h.name,[t.breeds[h.breed] || h.breed, h.age && t.yearsOld(h.age)].filter(Boolean).join(' · ')))],
    [t.people, people.map(p => row(['owner','breeder'].includes(p.role) ? 'party' : 'person',{role:p.role,id:p.id},avatar(p.role,p.id,p.name),p.name || t.unnamedPerson(p.id),roleText(p.roles || [p.role])))],
    [t.tracks, tracks.map(([code,name]) => row('track',{id:`hippos-${code}`},`<span class="avatar">${icon('pin')}</span>`,name,''))],
  ].filter(([,rows]) => rows.length);
  return groups.length ? groups.map(([title,rows]) => `<section><h2>${e(title)}</h2><ul>${rows.join('')}</ul></section>`).join('')
    : `<p class="muted">${e(t.noMatches)}</p>`;
}

export function bindSearch({today, tracks}) {
  const dialog = document.querySelector('#site-search'), input = dialog.querySelector('input'), results = dialog.querySelector('.search-results');
  let timer, request;
  async function search() {
    request?.abort();
    const q = input.value.trim();
    if (q.length < 2) { results.replaceChildren(); return; }
    request = new AbortController();
    const {signal} = request;
    const read = async kind => {
      const response = await fetch(`/api/directory/${kind}?${new URLSearchParams({q,today:today(),sort:'entries',dir:'desc'})}`, {signal});
      if (!response.ok) throw Error('search');
      const data = await response.json();
      rememberFaces(data.avatars);
      return data.rows.slice(0,6);
    };
    try {
      const [horses, people] = await Promise.all([read('horses'), read('people')]);
      const term = q.toLocaleLowerCase('fi');
      const found = Object.entries(tracks()).filter(([,name]) => name.toLocaleLowerCase('fi').includes(term)).slice(0,4);
      results.innerHTML = searchResults({horses,people,tracks:found}, returnContext(location.hash || route('home')));
    } catch (error) {
      if (error.name !== 'AbortError') results.innerHTML = `<p class="muted">${e(t.error)}</p>`;
    }
  }
  const open = () => { if (!dialog.open) dialog.showModal(); input.select(); };
  input.addEventListener('input', () => { clearTimeout(timer); timer = setTimeout(search,180); });
  dialog.querySelector('form').addEventListener('submit', async event => {
    event.preventDefault();
    // Enter can arrive before the pause that starts a search.
    clearTimeout(timer);
    await search();
    results.querySelector('a')?.click();
  });
  dialog.addEventListener('click', event => {
    if (event.target === dialog || event.target.closest('[data-close-search],a')) dialog.close();
  });
  dialog.addEventListener('error', event => { if (event.target.closest?.('.avatar')) event.target.remove(); }, true);
  for (const button of document.querySelectorAll('[data-open-search]')) button.addEventListener('click', open);
  document.addEventListener('keydown', event => {
    if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k') { event.preventDefault(); open(); }
  });
}
