// One cache for everything that is shown. A refresh runs behind the data already on screen: it never blanks it.
// Any change sent to the server refreshes what is on screen, so a thing looks the same everywhere.
import { useCallback, useEffect, useSyncExternalStore } from 'react'
import { apiGet, onChanged } from '../api'

const entries = new Map()
const EMPTY = { data: null, error: null, pending: true }

const entry = (path) => {
  let e = entries.get(path)
  if (!e) entries.set(path, (e = { snap: EMPTY, listeners: new Set(), run: 0 }))
  return e
}
const set = (e, snap) => { e.snap = snap; e.listeners.forEach((f) => f()) }

export function load(path) {
  const e = entry(path)
  const run = ++e.run
  // overtaken by a later request: whoever waits for this one waits for that one, so «loaded» means the newest answer is shown
  const settle = (snap) => {
    if (run === e.run) set(e, snap())
    else if (e.asked > run) return e.answer
  }
  e.asked = run
  e.answer = apiGet(path).then(
    (data) => settle(() => ({ data, error: null, pending: false })),
    (error) => settle(() => ({ data: e.snap.data, error, pending: false })),
  )
  return e.answer
}

// change what is shown before the server has answered; returns the way back
export function patch(path, change) {
  const e = entry(path)
  if (!e.snap.data) return () => {}
  const before = e.snap
  e.run++                     // an answer already on the way is older than this change
  set(e, { ...before, data: change(before.data) })
  return () => { e.run++; set(e, before) }
}

// what nobody shows is thrown away, so a screen that broke on it asks afresh
export function forgetUnused() {
  for (const [path, e] of entries) if (!e.listeners.size) entries.delete(path)
}

export function refreshShown() {
  for (const [path, e] of entries) if (e.listeners.size) load(path)
}
onChanged(refreshShown)

// for what changes on the server by itself: asked again on return to the tab and every `ms` while it is visible
export function useKeptFresh(path, ms) {
  useEffect(() => {
    const again = () => { if (!document.hidden) load(path) }
    const timer = setInterval(again, ms)
    document.addEventListener('visibilitychange', again)
    return () => { clearInterval(timer); document.removeEventListener('visibilitychange', again) }
  }, [path, ms])
}

export function useData(path, auto = true) {
  const subscribe = useCallback((f) => {
    if (!path) return () => {}
    const e = entry(path)
    e.listeners.add(f)
    return () => e.listeners.delete(f)
  }, [path])
  const snap = useSyncExternalStore(subscribe, () => (path ? entry(path).snap : EMPTY))
  useEffect(() => { if (auto && path) load(path) }, [path, auto])
  return { ...snap, refresh: useCallback(() => path && load(path), [path]) }
}
