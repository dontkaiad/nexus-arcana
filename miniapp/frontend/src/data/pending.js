// What was pressed on a thing of a list and is not yet read back from the server (#491). It lies over the server's rows,
// so it shows at once, on every tab; the writes of one thing go one after another, and a failed one takes back only what
// nobody has changed since.
import { useSyncExternalStore } from 'react'

let rows = new Map()          // id → { fields, state: 'saving' | 'saved' | 'queued' | 'failed', retry }
const lines = new Map()       // id → { tail, waiting, version: { field: n } }
const listeners = new Set()
const SAVED_MS = 2000

function put(id, row) {
  rows = new Map(rows)
  if (row) rows.set(id, row)
  else rows.delete(id)
  listeners.forEach((f) => f())
}
const at = (id) => rows.get(id) || { fields: {} }
const without = (fields, keys) => Object.fromEntries(Object.entries(fields).filter(([k]) => !keys.includes(k)))

// fields: what to show at once; call: the request; after: reads the list again. → true unless the server refused it
export function write(id, fields, call, after) {
  const line = lines.get(id) || { tail: Promise.resolve(), waiting: 0, version: {} }
  lines.set(id, line)
  const keys = Object.keys(fields)
  const mine = keys.map((k) => (line.version[k] = (line.version[k] || 0) + 1))
  const untouched = () => keys.filter((k, i) => line.version[k] === mine[i])
  line.waiting++
  put(id, { fields: { ...at(id).fields, ...fields }, state: 'saving' })

  const run = line.tail.then(async () => {
    try {
      await call()
    } catch (e) {
      line.waiting--
      if (e.queued) { put(id, { ...at(id), state: 'queued' }); return true }
      const back = untouched()
      put(id, { fields: without(at(id).fields, back), state: 'failed', retry: () => write(id, fields, call, after) })
      return false
    }
    await after?.()                       // the row of the server first, only then our words come off it
    line.waiting--
    const failed = at(id).state === 'failed' ? at(id) : null
    const left = without(at(id).fields, untouched())
    if (failed) put(id, { ...failed, fields: left })
    else if (line.waiting) put(id, { fields: left, state: 'saving' })
    else {
      put(id, { fields: left, state: 'saved' })
      setTimeout(() => { if (at(id).state === 'saved') put(id, null) }, SAVED_MS)
    }
    return true
  })
  line.tail = run
  return run
}

// «Отменить» was pressed: what the server says is the truth again
export function forget() {
  rows = new Map()
  listeners.forEach((f) => f())
}

// the card writes under the names of the request, the list shows under the names of the adapter
const SHOWN_AS = { category: 'catFull', price_plan: 'pricePlan', store: 'source' }

export const overlay = (item, pending) => {
  const row = pending.get(item.id)
  if (!row) return item
  return { ...item, ...Object.fromEntries(Object.entries(row.fields).map(([k, v]) => [SHOWN_AS[k] || k, v])) }
}

export function usePending() {
  return useSyncExternalStore((f) => { listeners.add(f); return () => listeners.delete(f) }, () => rows)
}
