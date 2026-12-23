// One cache for what the shell shows. A refresh runs behind the data already on screen: it never blanks it.
import { useCallback, useEffect, useSyncExternalStore } from 'react'
import { apiGet } from '../api'

const entries = new Map()
const EMPTY = { data: null, error: null }

const entry = (path) => {
  let e = entries.get(path)
  if (!e) entries.set(path, (e = { snap: EMPTY, listeners: new Set(), run: 0 }))
  return e
}
const set = (e, snap) => { e.snap = snap; e.listeners.forEach((f) => f()) }

export function load(path) {
  const e = entry(path)
  const run = ++e.run
  return apiGet(path).then(
    (data) => { if (run === e.run) set(e, { data, error: null }) },
    (error) => { if (run === e.run) set(e, { data: e.snap.data, error }) },
  )
}

// change what is shown before the server has answered; the next load brings the truth
export function patch(path, change) {
  const e = entry(path)
  if (!e.snap.data) return
  e.run++                     // an answer already on the way is older than this change
  set(e, { ...e.snap, data: change(e.snap.data) })
}

export function useData(path) {
  const subscribe = useCallback((f) => {
    if (!path) return () => {}
    const e = entry(path)
    e.listeners.add(f)
    return () => e.listeners.delete(f)
  }, [path])
  const snap = useSyncExternalStore(subscribe, () => (path ? entry(path).snap : EMPTY))
  useEffect(() => { if (path) load(path) }, [path])
  return { ...snap, refresh: useCallback(() => path && load(path), [path]) }
}
