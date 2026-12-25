// What was pressed on a thing of a list and is not yet read back from the server (#491). It lies over the server's rows,
// so it shows at once, on every tab; the writes of one thing go one after another, and a failed one takes back only what
// nobody has changed since.
import { useSyncExternalStore } from 'react'
import { onSettled } from '../outbox.js'

let rows = new Map()          // id → { fields, state: 'saving' | 'saved' | 'queued' | 'failed', retry }
const lines = new Map()       // id → { tail, flying, queued, failed: [], version: { field: n } }
const queued = new Map()      // id of an entry of the offline queue → what to do with its outcome
const listeners = new Set()
const SAVED_MS = 2000

onSettled((entry, outcome) => {
  const then = queued.get(entry.id)
  queued.delete(entry.id)
  then?.(outcome)
})

function put(id, row) {
  rows = new Map(rows)
  if (row) rows.set(id, row)
  else rows.delete(id)
  listeners.forEach((f) => f())
}
const shown = (id) => rows.get(id)?.fields || {}
const without = (fields, keys) => Object.fromEntries(Object.entries(fields).filter(([k]) => !keys.includes(k)))

// one word for a thing with several writes: a refusal outweighs a request on its way, that one outweighs a waiting entry
function say(id, fields) {
  const line = lines.get(id)
  line.failed = line.failed.filter((f) => f.live().length)       // a newer press has replaced what was refused
  const state = line.failed.length ? 'failed' : line.flying ? 'saving' : line.queued ? 'queued' : 'saved'
  const retry = state === 'failed' ? () => line.failed.splice(0).forEach((f) => f.again()) : undefined
  put(id, { fields, state, retry })
  if (state === 'saved') setTimeout(() => { if (rows.get(id)?.state === 'saved') put(id, null) }, SAVED_MS)
}

// fields: what to show at once; call: the request; after: reads the list again. → true unless the server refused it
export function write(id, fields, call, after) {
  const line = lines.get(id) || { tail: Promise.resolve(), flying: 0, queued: 0, failed: [], version: {} }
  lines.set(id, line)
  const keys = Object.keys(fields)
  const mine = keys.map((k) => (line.version[k] = (line.version[k] || 0) + 1))
  const untouched = () => keys.filter((k, i) => line.version[k] === mine[i])
  const refused = () => {
    const back = untouched()
    line.failed.push({ live: untouched, again: () => write(id, fields, call, after) })
    say(id, without(shown(id), back))
  }
  // the row of the server first, only then our words come off it
  const taken = async (done) => {
    await after?.()
    done()
    say(id, without(shown(id), untouched()))
  }
  line.flying++
  say(id, { ...shown(id), ...fields })

  const run = line.tail.then(async () => {
    try {
      await call()
    } catch (e) {
      line.flying--
      if (!e.queued) { refused(); return false }
      line.queued++
      queued.set(e.entry.id, async (outcome) => {
        if (outcome === 'sent') return taken(() => line.queued--)
        line.queued--
        refused()
        await after?.()
      })
      say(id, shown(id))
      return true
    }
    await taken(() => line.flying--)
    return true
  })
  line.tail = run
  return run
}

// «Отменить» was pressed: what the server says is the truth again
export function forget() {
  rows = new Map()
  lines.forEach((line) => { line.failed = [] })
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
