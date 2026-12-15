// AlachPlanets offline: the page, its code and every night already opened keep working without a network
// (at the telescope). Page and code: network first (an update shows at once), the cache when offline.
// Packs, maps, fonts, pictures: from the cache, refreshed in the background.
const CACHE = 'alachplanets-v1';
const SHELL = ['./', 'index.html', 'css/tonight.css', 'js/app.js', 'js/ephem.js', 'js/constellations.js', 'js/stars.js',
  'fonts/Geist-Regular.woff2', 'fonts/Geist-Medium.woff2', 'fonts/Geist-SemiBold.woff2', 'img/avatar.jpg', 'data/manifest.json'];

self.addEventListener('install', e => { e.waitUntil(caches.open(CACHE).then(c => c.addAll(SHELL)).then(() => self.skipWaiting())); });
self.addEventListener('activate', e => {
  e.waitUntil(caches.keys().then(ks => Promise.all(ks.filter(k => k !== CACHE).map(k => caches.delete(k)))).then(() => self.clients.claim()));
});
self.addEventListener('fetch', e => {
  const u = new URL(e.request.url);
  if (e.request.method !== 'GET' || u.origin !== location.origin) return;
  const fresh = e.request.mode === 'navigate' || /\.(html|js|css)$/.test(u.pathname) || u.pathname.endsWith('/manifest.json');
  e.respondWith(caches.open(CACHE).then(async c => {
    const hit = await c.match(e.request, { ignoreSearch: e.request.mode === 'navigate' });
    const net = fetch(e.request).then(r => { if (r.ok) c.put(e.request, r.clone()); return r; });
    if (fresh) return net.catch(() => hit || Response.error());
    if (hit) { net.catch(() => {}); return hit; }
    return net;
  }));
});
