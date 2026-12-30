const CACHE = 'veraldar-v24-fork-fe30a4'; // v24: world-tree #hidden is news only; v23: it opens on headlines, a story per tap; v22: world-tree #hidden (hidden/dig.json, network first); v21: the fork mark in black and white replaces the triangle everywhere (brand/MARK, brand/icons.py write the icons, their ?v= and the end of this name); css v17, main film ?v=4; v20: start.html: on Omarchy, the newest release (site.css v16); v19: world-tree #evolution rebuilt as one story in 7 chapters (verdict stamps read from evolution.json every night); v18: evolution.json (world-tree AI EVOLUTION lines) fetched network-first like the other data files; v17: hovering a theme with a mouse previews it (site.js v15); v16: the theme picker as a grid of cards (css v14); v15: the three close-ups re-recorded on today's app (?v=2); v14: the short start page + the 40 s main film (films/yggdrasil.* ?v=2); v13: the triangle icon replaces the Y-tree mark (icon.svg etc., all pages v=6); the voice door's files left the first page
const CORE = ['/', '/start.html', '/site.css?v=17', '/site.js?v=17', '/tokens.css', '/icon.svg', '/fonts/commit-mono-400-regular.woff'];
self.addEventListener('install', e => {
  // a new door replaces the old one on the next visit, not after every tab closes
  e.waitUntil(caches.open(CACHE).then(c => c.addAll(CORE)).then(() => self.skipWaiting()));
});
self.addEventListener('activate', e => {
  e.waitUntil(caches.keys().then(ks => Promise.all(ks.filter(k => k !== CACHE).map(k => caches.delete(k)))).then(() => self.clients.claim()));
});
const fresh = (req) => fetch(req).then(r => {
  const copy = r.clone();
  caches.open(CACHE).then(c => c.put(req, copy));
  return r;
}).catch(() => caches.match(req));
self.addEventListener('fetch', e => {
  const url = new URL(e.request.url);
  if (e.request.method !== 'GET' || url.origin !== location.origin) return;
  // pages + the door's small files: network first (offline: the last copy) —
  // cache-first kept a phone on an old door after a deploy
  if (e.request.mode === 'navigate' || /\.html$|onboarding\/[^/]+\.json$/.test(url.pathname)) {
    e.respondWith(fresh(e.request));
    return;
  }
  if (/realms\.json|realms\.provenance\.json|feed\.xml|history\.json|trends\.json|countries\.json|github\.json|github-trends\.json|evolution\.json|hidden\/dig\.json/.test(url.pathname)) {
    e.respondWith(fetch(e.request).catch(() => caches.match(e.request)));
    return;
  }
  e.respondWith(caches.match(e.request).then(hit => hit || fetch(e.request).then(r => {
    const copy = r.clone();
    caches.open(CACHE).then(c => c.put(e.request, copy));
    return r;
  })));
});
