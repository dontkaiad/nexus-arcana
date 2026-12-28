// The service worker of Nexus: only notifications of the computer (ADR-0082). It caches nothing and touches no request of the page.
/* global self, clients */
const post = (path, body) => fetch(`/api/push/${path}`, {
  method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
}).then((r) => { if (!r.ok) throw new Error(String(r.status)) })
const quietly = (promise) => promise.catch(() => {})
const mark = ({ id, card }, what) => quietly(post(what, { id, card }))

const show = (data, body) => self.registration.showNotification(data.title, {
  body, data, tag: `task-${data.id}`, renotify: true, requireInteraction: true, icon: '/icons/nexus-apple-180.png',
  actions: data.asked ? [{ action: 'done', title: 'Состоялось' }] : [{ action: 'done', title: 'Сделано' }, { action: 'hour', title: 'Через час' }],
})

self.addEventListener('install', () => self.skipWaiting())
self.addEventListener('activate', (e) => e.waitUntil(clients.claim()))

self.addEventListener('push', (e) => {
  const data = e.data.json()
  // «shown» only after the browser has taken it: without it Telegram says the same in a minute
  e.waitUntil(show(data, data.body).then(() => mark(data, 'shown')))
})

const pages = async () => (await clients.matchAll({ type: 'window', includeUncontrolled: true }))
  .filter((c) => ['/', '/nexus', '/arcana'].includes(new URL(c.url).pathname))

async function openCard(data) {
  const all = await pages()
  const page = all.find((c) => c.focused) || all.find((c) => c.visibilityState === 'visible') || all[0]
  if (!page) return clients.openWindow(`/nexus?task=${data.id}`)
  page.postMessage({ desk: 'open', id: data.id })
  return page.focus()
}

async function press(data, act) {
  try {
    await post('act', { id: data.id, act })
  } catch {
    return show(data, 'Не сохранилось. Нажми ещё раз или открой дело')
  }
  (await pages()).forEach((c) => c.postMessage({ desk: 'changed' }))
}

self.addEventListener('notificationclick', (e) => {
  const { data } = e.notification
  e.notification.close()
  if (!data?.id) return                       // the sample shown when they are switched on
  e.waitUntil(e.action ? press(data, e.action) : Promise.all([openCard(data), mark(data, 'seen')]))
})
self.addEventListener('notificationclose', (e) => { if (e.notification.data?.id) e.waitUntil(mark(e.notification.data, 'seen')) })
