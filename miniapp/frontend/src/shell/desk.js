// Notifications of the computer (ADR-0082): asking for them, keeping the subscription alive, and what the worker (public/sw.js) tells the page.
import { useCallback, useEffect, useRef, useState } from 'react'
import { apiGet, apiPost, onWrite } from '../api'
import { notify } from '../data/notice.js'

const NO = 'desk_no'
const remembered = () => { try { return localStorage.getItem(NO) === '1' } catch { return false } }
const remember = () => { try { localStorage.setItem(NO, '1') } catch { /* a private window */ } }

// inside Telegram there is no such thing; the phone keeps Telegram
const supported = () => typeof window !== 'undefined' && 'serviceWorker' in navigator && 'PushManager' in window
  && 'Notification' in window && !window.Telegram?.WebApp?.initData

export const keyBytes = (key) => Uint8Array.from(atob(key.replace(/-/g, '+').replace(/_/g, '/')), (c) => c.charCodeAt(0))
const same = (a, b) => !!a && a.byteLength === b.length && new Uint8Array(a).every((x, i) => x === b[i])

async function subscribe() {
  await navigator.serviceWorker.register('/sw.js')
  const worker = await navigator.serviceWorker.ready
  const key = keyBytes((await apiGet('/api/push/key')).key)
  let sub = await worker.pushManager.getSubscription()
  // made with another key of the server: it can no longer be written to
  if (sub && !same(sub.options.applicationServerKey, key)) { await sub.unsubscribe(); sub = null }
  sub ||= await worker.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: key })
  const { endpoint, keys } = sub.toJSON()
  await apiPost('/api/push/subscribe', { endpoint, keys }, { quiet: true })
  return worker
}

const closeFor = async (ids) => {
  const worker = await navigator.serviceWorker.getRegistration()
  for (const n of await worker?.getNotifications() || []) if (ids.includes(n.data?.id)) n.close()
}

export function useDesk({ wide, onOpen, onChanged, day }) {
  const [state, setState] = useState(() => (supported() ? Notification.permission : 'none'))
  const [refused, setRefused] = useState(remembered)
  const latest = useRef({})
  latest.current = { onOpen, onChanged }

  // allowed earlier: the subscription is told to the server on every visit, so a lost one comes back by itself
  useEffect(() => {
    if (!wide || !supported() || Notification.permission !== 'granted') return
    subscribe().catch(() => {})
  }, [wide])

  useEffect(() => {
    if (!supported()) return undefined
    const onMessage = ({ data }) => {
      if (data?.desk === 'open') latest.current.onOpen(data.id)
      if (data?.desk === 'changed') latest.current.onChanged()
    }
    navigator.serviceWorker.addEventListener('message', onMessage)
    navigator.serviceWorker.startMessages?.()
    // answered on the page: the notification about the same thing goes away
    const off = onWrite(({ done, path }) => {
      const m = done === 'sent' && path.match(/^\/api\/tasks\/(\d+)\/(done|postpone|cancel)$/)
      if (m) closeFor([m[1]]).catch(() => {})
    })
    return () => { navigator.serviceWorker.removeEventListener('message', onMessage); off() }
  }, [])

  // opened by a notification while no tab was there
  const asked = useRef(new URLSearchParams(typeof window === 'undefined' ? '' : window.location.search).get('task'))
  useEffect(() => {
    if (!asked.current || !day) return
    const id = asked.current
    asked.current = null
    window.history.replaceState(window.history.state, '', window.location.pathname)
    latest.current.onOpen(id)
  }, [day])

  // done elsewhere, in Telegram for one
  useEffect(() => {
    const done = (day?.plan || []).filter((x) => x.done && x.source === 'task').map((x) => x.id)
    if (done.length && supported() && Notification.permission === 'granted') closeFor(done).catch(() => {})
  }, [day])

  const turnOn = useCallback(async () => {
    const said = await Notification.requestPermission()
    setState(said)
    if (said === 'denied') { notify('Chrome не разрешил уведомления. Включить можно в значке слева от адреса', null, { ms: 12000 }); return }
    if (said !== 'granted') return
    try {
      const worker = await subscribe()
      await worker.showNotification('Готово', { body: 'Так будут приходить напоминания', tag: 'sample', icon: '/icons/nexus-apple-180.png' })
    } catch {
      setState('failed')
      notify('Уведомления не включились', turnOn)
    }
  }, [])

  const can = wide && (state === 'default' || state === 'failed')
  const card = can && !refused ? {
    key: 'desk', question: 'Показывать напоминания на этом компьютере?', section: 'С кнопками «Сделано» и «Через час»', open: {},
    yes: { label: 'Включить', run: turnOn },
    no: { label: 'Не надо', run: () => { remember(); setRefused(true) } },
  } : null
  return { card, turnOn: can && refused ? turnOn : null }
}
