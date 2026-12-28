// Service worker of the post pages (scope /beitraege/).
// Caches nothing private: only the offline page and the icon. Photos shared
// from the gallery (Android) wait in their own cache until "Neuer Beitrag"
// takes them.
const VERSION = 'beitraege-{{ version }}';
const SHARED = 'beitraege-geteilt';
const OFFLINE = '{{ offline_url }}';
const SHARE = '{{ share_url }}';
const NEW = '{{ new_url }}';
const ICON = '{{ icon_url }}';

function appUrl(value) {
  if (typeof value !== 'string' || !value) return null;
  try {
    const url = new URL(value, self.location.origin);
    if (url.origin === self.location.origin && url.pathname.startsWith('/beitraege/')
        && !/%2f|%5c/i.test(url.pathname)) return url.href;
  } catch (_) {}
  return null;
}

self.addEventListener('push', (event) => {
  let message = {};
  try { message = event.data.json() || {}; } catch (_) {}
  const text = value => typeof value === 'string' ? value : '';
  event.waitUntil(self.registration.showNotification(text(message.title).trim() || 'OK-Tools', {
    body: text(message.body), tag: text(message.tag), icon: ICON, badge: ICON,
    data: {url: appUrl(message.url) || self.registration.scope},
  }));
});

async function openNotification(url) {
  try {
    const windows = await self.clients.matchAll({type: 'window'});
    const existing = windows.find(client => appUrl(client.url) && client.frameType !== 'nested');
    if (existing) {
      const focused = await existing.focus();
      const seen = new Promise((resolve) => {
        const channel = new MessageChannel();
        channel.port1.onmessage = () => resolve(true);
        setTimeout(() => resolve(false), 1500);
        focused.postMessage({type: 'open', url}, [channel.port2]);
      });
      // The page decides, it may hold unsaved text. No answer: it cannot listen (offline page).
      if (await seen || await focused.navigate(url)) return;
    }
  } catch (_) { /* The window may have closed. */ }
  return self.clients.openWindow(url);
}

self.addEventListener('notificationclick', (event) => {
  event.notification.close();
  const data = event.notification.data;
  event.waitUntil(openNotification(appUrl(data && data.url) || self.registration.scope));
});

self.addEventListener('install', (event) => {
  event.waitUntil(caches.open(VERSION).then((cache) => cache.addAll([OFFLINE, ICON])));
  self.skipWaiting();
});

self.addEventListener('activate', (event) => {
  event.waitUntil(caches.keys()
    .then((keys) => Promise.all(keys
      .filter((key) => key !== VERSION && key !== SHARED)
      .map((key) => caches.delete(key))))
    .then(() => self.clients.claim()));
});

async function takeShare(request) {
  const form = await request.formData();
  const cache = await caches.open(SHARED);
  for (const key of await cache.keys()) await cache.delete(key);
  const files = form.getAll('fotos').filter((f) => f && typeof f !== 'string' && f.size);
  let count = 0;
  for (const file of files.slice(0, 10)) {
    await cache.put(`${SHARE}${count}`, new Response(file, {headers: {
      'Content-Type': file.type || 'application/octet-stream',
      'X-Name': encodeURIComponent(file.name || `foto-${count}.jpg`),
    }}));
    count += 1;
  }
  const meta = {
    title: form.get('title') || '', text: form.get('text') || '', url: form.get('url') || '',
    count, more: Math.max(files.length - 10, 0),
  };
  await cache.put(`${SHARE}meta`, new Response(JSON.stringify(meta),
    {headers: {'Content-Type': 'application/json'}}));
  return Response.redirect(`${NEW}?geteilt=1`, 303);
}

self.addEventListener('fetch', (event) => {
  const request = event.request;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;
  if (request.method === 'POST' && url.pathname === SHARE) {
    event.respondWith(takeShare(request));
    return;
  }
  if (request.method === 'GET' && request.mode === 'navigate') {
    event.respondWith(fetch(request).catch(() => caches.match(OFFLINE)));
  }
});
