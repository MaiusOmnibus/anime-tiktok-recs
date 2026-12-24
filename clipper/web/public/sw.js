// Keeps the app's own files so it opens at once. Videos, clips and all data always come from the server.
const CACHE = 'clipper-2'
self.addEventListener('install', e => { e.waitUntil(caches.open(CACHE).then(c => c.addAll(['/', '/icon-192.png']))); self.skipWaiting() })
self.addEventListener('activate', e => e.waitUntil(caches.keys().then(ks => Promise.all(ks.filter(k => k !== CACHE).map(k => caches.delete(k)))).then(() => self.clients.claim())))
self.addEventListener('fetch', e => {
  const u = new URL(e.request.url)
  if (e.request.method !== 'GET' || u.origin !== location.origin || u.pathname.startsWith('/api/') || u.pathname.startsWith('/oauth/')) return
  const keep = r => { if (r.ok) { const c = r.clone(); caches.open(CACHE).then(x => x.put(e.request.mode === 'navigate' ? '/' : e.request, c)) } return r }
  if (e.request.mode === 'navigate') e.respondWith(fetch(e.request).then(keep).catch(() => caches.match('/')))
  else if (u.pathname.startsWith('/assets/')) e.respondWith(caches.match(e.request).then(r => r || fetch(e.request).then(keep)))
})
