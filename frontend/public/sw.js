const CACHE = 'krikbuzz-static-v1';
const CORE = ['/', '/manifest.webmanifest'];
self.addEventListener('install', event => {
  event.waitUntil(caches.open(CACHE).then(cache => cache.addAll(CORE)));
  self.skipWaiting();
});
self.addEventListener('activate', event => {
  event.waitUntil(caches.keys().then(keys => Promise.all(keys.filter(k => k !== CACHE).map(k => caches.delete(k)))));
  self.clients.claim();
});
self.addEventListener('fetch', event => {
  const url = new URL(event.request.url);
  if (event.request.method !== 'GET' || url.origin !== self.location.origin) return;
  if (url.pathname.startsWith('/api/')) {
    if (url.pathname.endsWith('/scorecard')) {
      event.respondWith(fetch(event.request).then(response => {
        const copy = response.clone(); caches.open(CACHE).then(cache => cache.put(event.request, copy)); return response;
      }).catch(() => caches.match(event.request)));
    }
    return;
  }
  event.respondWith(caches.match(event.request).then(cached => cached || fetch(event.request).then(response => {
    if (response.ok) { const copy = response.clone(); caches.open(CACHE).then(cache => cache.put(event.request, copy)); }
    return response;
  }).catch(() => caches.match('/'))));
});
self.addEventListener('notificationclick', event => {
  event.notification.close();
  event.waitUntil(clients.matchAll({type:'window',includeUncontrolled:true}).then(windows => {
    const existing = windows.find(client => client.url.includes(self.location.origin));
    return existing ? existing.focus() : clients.openWindow(event.notification.data?.url || '/');
  }));
});

self.addEventListener('push', event => {
  let data = {title:'Krikbuzz Live',body:'A wicket has fallen!',url:'/'};
  try { if (event.data) data = {...data, ...event.data.json()}; } catch {}
  event.waitUntil(self.registration.showNotification(data.title, {body:data.body,icon:'/icons/icon-192.png',badge:'/icons/icon-192.png',data:{url:data.url || '/'}}));
});
