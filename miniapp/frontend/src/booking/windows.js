// The week of «Запись»: hour cells on the screen, windows (from–to) on the server. No React, no requests.
// A window keeps its wall clock in its own zone; the screen shows the owner's zone.

const DAY = 1440
const WEEK = 7 * DAY
export const LAST_HOUR = 22                     // a window cannot end at 24:00, so 23:00–24:00 cannot be a cell
export const DEFAULTS = { slot_minutes: 60, min_notice_hours: 12, max_advance_days: 60, buffer_before_min: 0, buffer_after_min: 0, active: true }
const KEPT = ['slot_minutes', 'min_notice_hours', 'max_advance_days', 'buffer_before_min', 'buffer_after_min', 'tz']

export const minutes = (hhmm) => { const [h, m] = String(hhmm).split(':').map(Number); return h * 60 + (m || 0) }
export const hhmm = (min) => `${String(Math.floor(min / 60)).padStart(2, '0')}:${String(min % 60).padStart(2, '0')}`
const mod = (n, m) => ((n % m) + m) % m

export function zoneOffset(tz, at = new Date()) {
  const fixed = /^([+-])(\d{1,2}):(\d{2})$/.exec(tz || '')
  if (fixed) return (fixed[1] === '+' ? 1 : -1) * (Number(fixed[2]) + Number(fixed[3]) / 60)
  try {
    const name = new Intl.DateTimeFormat('en-US', { timeZone: tz || 'Europe/Moscow', timeZoneName: 'longOffset' })
      .formatToParts(at).find((p) => p.type === 'timeZoneName').value
    const m = /GMT([+-])(\d{2}):(\d{2})/.exec(name)
    return m ? (m[1] === '+' ? 1 : -1) * (Number(m[2]) + Number(m[3]) / 60) : 0
  } catch { return 3 }                          // the server's fallback (core/booking/slots.py)
}

export function offsetName(offset) {
  const min = Math.round(Math.abs(offset) * 60)
  return `${offset < 0 ? '-' : '+'}${hhmm(min)}`
}
export const ownerZone = (offset) => (offset === 3 ? 'Europe/Moscow' : offsetName(offset))

export const weekly = (rows) => rows.filter((r) => r.weekday !== null && r.weekday !== undefined && r.active !== false)

// where a weekly window stands in the owner's week, in minutes from Monday 00:00
export function span(row, offset) {
  const shift = Math.round((offset - zoneOffset(row.tz)) * 60)
  const from = mod(row.weekday * DAY + minutes(row.start_time) + shift, WEEK)
  return [from, from + minutes(row.end_time) - minutes(row.start_time)]
}
export const whole = (row, offset) => span(row, offset).every((t) => t % 60 === 0)

const cellSpan = ({ day, hour }) => [day * DAY + hour * 60, day * DAY + hour * 60 + 60]
// a window that runs over Sunday midnight is also met at the start of the week
const turns = ([a, b]) => [[a, b], [a - WEEK, b - WEEK]]
const overlaps = (s, [c, d]) => turns(s).some(([a, b]) => a < d && c < b)

// what a cell shows: which kinds cover it, and whether a window with minutes lies on it
export function cellState(rows, offset, cell) {
  const at = cellSpan(cell)
  const here = weekly(rows).filter((r) => overlaps(span(r, offset), at))
  const odd = here.filter((r) => !whole(r, offset))
  return { kinds: ['friends', 'arcana'].filter((k) => here.some((r) => r.context === k && !odd.includes(r))), odd }
}

// the hours the grid shows: the evening by default, and every hour that has a window
export function shownHours(rows, offset, all) {
  if (all) return Array.from({ length: LAST_HOUR + 1 }, (_, h) => h)
  const set = new Set([13, 14, 15, 16, 17, 18, 19, 20, 21, 22])
  for (let day = 0; day < 7; day++) {
    for (let hour = 0; hour <= LAST_HOUR; hour++) {
      const s = cellState(rows, offset, { day, hour })
      if (s.kinds.length || s.odd.length) set.add(hour)
    }
  }
  return [...set].sort((a, b) => a - b)
}

// an interval of the owner's week back to rows in a window's own zone; over midnight it is two rows
function toRows([from, to], template, offset) {
  const shift = Math.round((offset - zoneOffset(template.tz)) * 60)
  const out = []
  let a = mod(from - shift, WEEK)
  let left = to - from
  while (left > 0) {
    const day = Math.floor(a / DAY)
    const start = a - day * DAY
    // 23:59 is the latest end a stored window can have
    const len = Math.min(left, DAY - start)
    const end = Math.min(start + len, DAY - 1)
    if (end > start) out.push({ ...template, weekday: day % 7, start_time: hhmm(start), end_time: hhmm(end) })
    a = mod(a + len, WEEK)
    left -= len
  }
  return out
}

function without(intervals, [c, d]) {
  return intervals.flatMap(([a, b]) => {
    let pieces = [[a, b]]
    for (const [x, y] of turns([c, d])) pieces = pieces.flatMap(([p, q]) => (x < q && p < y ? [[p, x], [y, q]].filter(([m, n]) => m < n) : [[p, q]]))
    return pieces
  })
}

// One stroke of the brush. `cells` in the owner's week, `clear` takes the brush's kind away, otherwise the cells
// become that kind. Cells under a window with minutes are left alone and returned as `locked`.
export function paint(rows, offset, brush, cells, clear) {
  const locked = cells.filter((c) => cellState(rows, offset, c).odd.length)
  const free = cells.filter((c) => !locked.includes(c))
  let next = weekly(rows).filter((r) => whole(r, offset))
  const rest = rows.filter((r) => !next.includes(r))
  const cut = (kind) => {
    next = next.flatMap((r) => {
      if (r.context !== kind) return [r]
      const before = [span(r, offset)]
      let after = before
      for (const c of free) after = without(after, cellSpan(c))
      if (JSON.stringify(after) === JSON.stringify(before)) return [r]
      return after.flatMap((i, n) => toRows(i, n ? { ...r, id: undefined } : r, offset))
    })
  }
  if (clear) cut(brush)
  else {
    cut(brush === 'friends' ? 'arcana' : 'friends')
    const want = free.filter((c) => !cellState(next, offset, c).kinds.includes(brush)).map(cellSpan).sort((a, b) => a[0] - b[0])
    const runs = want.reduce((out, [a, b]) => {
      const last = out[out.length - 1]
      if (last && last[1] === a && Math.floor(a / DAY) === Math.floor(last[0] / DAY)) last[1] = b
      else out.push([a, b])
      return out
    }, [])
    const fresh = { context: brush, specific_date: null, tz: ownerZone(offset), ...DEFAULTS }
    const plain = (r) => r.context === brush && KEPT.every((k) => r[k] === fresh[k])
    for (const [a, b] of runs) {
      let [from, to] = [a, b]
      // neighbouring hours with the same settings become one window
      const near = next.filter((r) => { const [x, y] = span(r, offset); return plain(r) && (y === a || x === b) && Math.floor(x / DAY) === Math.floor(a / DAY) })
      for (const r of near) { const [x, y] = span(r, offset); from = Math.min(from, x); to = Math.max(to, y) }
      next = next.filter((r) => !near.includes(r))
      next.push(...toRows([from, to], near[0] || fresh, offset))
    }
  }
  return { rows: [...rest, ...next], locked }
}

const FIELDS = ['context', 'weekday', 'specific_date', 'start_time', 'end_time', 'active', ...KEPT]
export const same = (a, b) => FIELDS.every((f) => (a[f] ?? null) === (b[f] ?? null))
const body = (r) => Object.fromEntries(FIELDS.map((f) => [f, r[f] ?? null]))

// what one change took away and what it put instead
export function change(before, after) {
  const left = [...after]
  const removed = before.filter((r) => {
    const i = left.findIndex((x) => same(x, r))
    if (i < 0) return true
    left.splice(i, 1)
    return false
  })
  return { removed, added: left }
}

// the requests that turn `from` (rows that stand now) into `to`; a row is found by what it says, its id may be new
export function requests(current, from, to) {
  const taken = new Set()
  const stand = from.map((r) => {
    const found = current.find((x) => !taken.has(x.id) && (x.id === r.id && same(x, r))) || current.find((x) => !taken.has(x.id) && same(x, r))
    if (found) taken.add(found.id)
    return found
  }).filter(Boolean)
  const wanted = [...to]
  const patches = []
  const deletes = []
  for (const row of stand) {
    const i = wanted.findIndex((w) => w.id === row.id)
    if (i >= 0) patches.push({ method: 'PATCH', id: row.id, body: body(wanted.splice(i, 1)[0]) })
    else deletes.push({ method: 'DELETE', id: row.id })
  }
  const posts = wanted.map((w) => ({ method: 'POST', body: Object.fromEntries(Object.entries(body(w)).filter(([, v]) => v !== null)) }))
  return [...deletes, ...patches, ...posts]
}
