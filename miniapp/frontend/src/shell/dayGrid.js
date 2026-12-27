// The arithmetic of the day drawn by the hour: minutes from midnight, no page here (tests/day-grid.test.mjs).
export const STEP = 15                    // a drag lands on a quarter of an hour
export const USUAL = 30                   // how long a thing without a length is drawn
const END = 24 * 60

export const minutes = (time) => { const [h, m] = String(time || '').split(':').map(Number); return h * 60 + m }
export const clock = (min) => `${String(Math.floor(min / 60) % 24).padStart(2, '0')}:${String(min % 60).padStart(2, '0')}`
export const span = (min) => [Math.floor(min / 60) && `${Math.floor(min / 60)} ч`, min % 60 && `${min % 60} мин`].filter(Boolean).join(' ')

// the hours drawn: from the first thing or from now, whichever is earlier; the empty morning behind is not
export function hours(items, now) {
  const starts = items.map((x) => minutes(x.time))
  const from = Math.min(...starts, now < 5 * 60 ? 9 * 60 : now, 20 * 60)
  return [Math.max(0, Math.floor(from / 60)), 24]
}

// things at the same time stand side by side: `lane` of `lanes`. `least`: the shortest block that can be read, in minutes
export function lay(items, least) {
  const blocks = items.map((x) => {
    const start = minutes(x.time)
    return { item: x, start, end: Math.min(END, start + (x.dur || USUAL)), seen: start + Math.max(x.dur || USUAL, least) }
  }).sort((a, b) => a.start - b.start || b.end - a.end)
  let group = [], till = -1
  const close = () => { const n = Math.max(0, ...group.map((b) => b.lane + 1)); group.forEach((b) => { b.lanes = n }); group = [] }
  for (const b of blocks) {
    if (b.start >= till) close()
    const busy = new Set(group.filter((x) => x.seen > b.start).map((x) => x.lane))
    b.lane = 0
    while (busy.has(b.lane)) b.lane++
    group.push(b)
    till = group.length === 1 ? b.seen : Math.max(till, b.seen)
  }
  close()
  return blocks
}

const snap = (min) => Math.round(min / STEP) * STEP
export const moveTo = (min, dur, first) => Math.min(END - Math.max(STEP, dur), Math.max(first * 60, snap(min)))
export const lengthTo = (start, min) => Math.min(END - start, Math.max(STEP, snap(min - start)))

// what the server is told: a thing of today moves its day; one that only rings today moves only the ring
export function moveBody(item, { date, time }, today, isAhead) {
  const only = item.date && item.date !== today && date === today
  if (only || (!item.date && item.remind && item.time)) return { time, reminder_date: date }
  return { date, deadline_time: time, ...(item.remind && isAhead ? { time, reminder_date: date } : {}) }
}
