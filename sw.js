const CACHE = 'veraldar-v11'; // v10 (FILM-NAMING 10-22): 3 voice lines re-rendered under their old names
const CORE = ['/', '/start.html', '/world-tree.html', '/icon.svg', '/tokens.css', '/theme.json', '/onboarding/manifest.json', '/onboarding/brain-presets.json', '/onboarding/en/site_greet.mp3'];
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
  if (/realms\.json|realms\.provenance\.json|feed\.xml|history\.json|trends\.json|countries\.json|github\.json|github-trends\.json/.test(url.pathname)) {
    e.respondWith(fetch(e.request).catch(() => caches.match(e.request)));
    return;
  }
  e.respondWith(caches.match(e.request).then(hit => hit || fetch(e.request).then(r => {
    const copy = r.clone();
    caches.open(CACHE).then(c => c.put(e.request, copy));
    return r;
  })));
});
