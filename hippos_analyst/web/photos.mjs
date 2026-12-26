import { escapeHtml as e } from './model.mjs';
import { fi as t } from './locales/fi.mjs';

function external(url, host) {
  try {
    const parsed = new URL(url);
    return parsed.protocol === 'https:' && parsed.hostname === host && !parsed.username && !parsed.password ? parsed.href : '';
  } catch { return ''; }
}

// Lists and previews show the picture only. The profile itself also says where it comes from.
export function photoFigure(photo, name, compact = false) {
  if (!photo || !/^\/media\/[a-f0-9]{64}\.jpg$/.test(photo.url)) {
    return compact ? '' : `<div class="photo-placeholder">${e(t.noPhoto)}</div>`;
  }
  const hippos = photo.provider === 'hippos';
  const source = external(photo.source_url, hippos ? 'heppa.hippos.fi' : 'commons.wikimedia.org');
  const licence = external(photo.license_url, 'creativecommons.org');
  if (!source || (!hippos && !licence)) return compact ? '' : `<div class="photo-placeholder">${e(t.noPhoto)}</div>`;
  return `<figure class="profile-photo${compact ? ' compact-photo' : ''}">
    <div class="photo-frame"><img src="${e(photo.url)}" alt="${e(t.photoOf(name))}" width="${Number(photo.width)||640}" height="${Number(photo.height)||480}" decoding="async" ${compact ? 'loading="lazy"' : ''}><span class="photo-error" hidden>${e(t.photoUnavailable)}</span></div>
    ${compact ? '' : hippos ? `<figcaption><a href="${e(source)}" target="_blank" rel="noreferrer" data-tip="${e(t.photoHipposRights)}">${e(t.photoHippos)}</a></figcaption>` : `<figcaption>${e(t.photoCredit(photo.author))} · <a href="${e(licence)}" target="_blank" rel="noreferrer">${e(photo.license)}</a>
      <details><summary>${e(t.photoDetails)}</summary><a href="${e(source)}" target="_blank" rel="noreferrer">${e(photo.title || t.photoDetails)}</a>${photo.attribution ? `<p>${e(photo.attribution)}</p>` : ''}${photo.credit ? `<p>${e(photo.credit)}</p>` : ''}${photo.description ? `<p>${e(photo.description)}</p>` : ''}${photo.thumbnail ? `<p>${e(t.photoThumbnail)}</p>` : ''}</details>
    </figcaption>`}</figure>`;
}

// Portraits arrive beside each list. Keep them, so rows repeated elsewhere have theirs too.
const faces = new Map();
export function rememberFaces(avatars = {}) {
  for (const [kind, people] of Object.entries(avatars))
    for (const [id, face] of Object.entries(people)) faces.set(`${kind}:${id}`, face);
}
export const trackTitle = code => faces.get(`track:${code}`)?.name || code;

// Without a photo a horse keeps its own registered coat colour.
export function coatTone(colour = '') {
  if (/kimo/.test(colour)) return 'grey';
  if (/voikko|hallakko|hiirakko/.test(colour)) return 'dun';
  if (/ruunikko|ruunikon/.test(colour)) return /^(tumman|mustan)/.test(colour) ? 'dark-bay' : 'bay';
  if (/rauti/.test(colour)) return /^(tumman|sysi)/.test(colour) ? 'liver' : /^vaalean/.test(colour) ? 'light-chestnut' : 'chestnut';
  return /mustan?|kulomusta/.test(colour) ? 'black' : '';
}

export function initials(name) {
  const words = String(name ?? '').replace(/[^\p{L}\p{N}\s'-]/gu, '').split(/[\s-]+/).filter(Boolean);
  return [words[0], words.length > 1 ? words.at(-1) : ''].map(word => [...(word || '')][0] || '').join('').toUpperCase();
}

export function avatar(kind, id, name, cls = '') {
  const face = faces.get(`${kind}:${id}`) || {};
  const photo = /^\/(media\/[a-f0-9]{64}|images\/thumbs\/[\w-]+)\.jpg$/.test(face.photo) ? face.photo : '';
  const tone = kind === 'horse' ? coatTone(face.coat) : '';
  return `<span class="avatar ${['horse','track'].includes(kind) ? kind : 'person'} ${tone ? `coat-${tone}` : ''} ${cls}" aria-hidden="true">${e(initials(name))}${photo
    ? `<img src="${e(photo)}" alt="" width="40" height="40" loading="lazy" decoding="async">` : ''}</span>`;
}

export function handlePhotoError(event) {
  const img = event.target;
  if (img.tagName !== 'IMG') return;
  if (!img.closest('.profile-photo')) {
    if (img.closest('.avatar')) img.remove();
    return;
  }
  img.hidden = true;
  const fallback = img.parentElement.querySelector('.photo-error');
  if (fallback) fallback.hidden = false;
}
