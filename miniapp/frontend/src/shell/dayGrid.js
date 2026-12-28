// The arithmetic of the day drawn by the hour: minutes from midnight, no page here (tests/day-grid.test.mjs).
import { catName } from './logic.js'

export const STEP = 15                    // a drag lands on a quarter of an hour
export const USUAL = 30                   // how long a thing without a length is drawn
const DAY = 24 * 60
const DAWN = 6 * 60                       // the night of Arcana goes on till six in the morning (routes/shell.py: _NIGHT_ENDS)
const end = (night) => (night ? DAY + DAWN : DAY)

export const minutes = (time) => { const [h, m] = String(time || '').split(':').map(Number); return h * 60 + m }
// on the grid of a night two in the morning stands after midnight: 26 o'clock
export const place = (time, night) => { const m = minutes(time); return night && m < DAWN ? m + DAY : m }
export const nowOn = (hour, minute, night) => place(`${hour}:${minute}`, night)
export const clock = (min) => `${String(Math.floor(min / 60) % 24).padStart(2, '0')}:${String(min % 60).padStart(2, '0')}`
export const span = (min) => [Math.floor(min / 60) && `${Math.floor(min / 60)} ч`, min % 60 && `${min % 60} мин`].filter(Boolean).join(' ')

// midnight sharp means «no time» in the data, so a thing dropped on it is kept a minute later and shown as midnight
const MIDNIGHT = DAY + 1
export const said = (min) => clock(min === MIDNIGHT ? DAY : min)

// the hours drawn: from the first thing or from now, whichever is earlier; the empty morning behind is not
export function hours(items, now, night) {
  const starts = items.map((x) => place(x.time, night))
  const from = Math.min(...starts, night ? Math.max(12 * 60, now) : now < 5 * 60 ? 9 * 60 : now, 20 * 60)
  return [Math.max(0, Math.floor(from / 60)), end(night) / 60]
}

// where a drop at `min` is written: the date and the time; `day` is the day or the night on screen
export function dropAt(min, day) {
  if (min < DAY) return { date: day, time: clock(min) }
  const next = new Date(`${day}T12:00:00Z`)
  next.setUTCDate(next.getUTCDate() + 1)
  return { date: next.toISOString().slice(0, 10), time: clock(min === DAY ? MIDNIGHT : min) }
}

// things at the same time stand side by side: `lane` of `lanes`. `least`: the shortest block that can be read, in minutes
export function lay(items, least, night) {
  const blocks = items.map((x) => {
    const start = x.at ?? place(x.time, night)      // `at`: where a drag holds it
    return { item: x, start, end: Math.min(end(night), start + (x.dur || USUAL)), seen: start + Math.max(x.dur || USUAL, least) }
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
export const moveTo = (min, dur, first, night) => Math.min(end(night) - Math.max(STEP, dur), Math.max(first * 60, snap(min)))
export const lengthTo = (start, min, night) => Math.min(end(night) - start, Math.max(STEP, snap(min - start)))

// what the server is told: a thing of today moves its day; one that only rings today moves only the ring
export function moveBody(item, { date, time }, today, isAhead) {
  const only = item.date && item.date !== today && date === today
  if (only || (!item.date && item.remind && item.time)) return { time, reminder_date: date }
  return { date, deadline_time: time, ...(item.remind && isAhead ? { time, reminder_date: date } : {}) }
}

// a colour for each part of life (core/categories.py), so that a day is seen at a glance; the rest wear the colour of the screen
const TONES = {
  'Дом': '#e3a32e', 'Коты': '#f2804a', 'Ателье': '#e0609a', 'Здоровье': '#3fae6d', 'Работа': '#3a7bdc', 'Разработка': '#7a5fe0', 'Личный бренд': '#c455d4',
  'Документы и деньги': '#8f8a3c', 'Люди': '#e6c93a', 'Дорога и доставки': '#22a6c4', 'Хобби и учёба': '#86bf3f',
  'Расклад': '#a884ff', 'Ритуал': '#ff8657', 'Соцсети': '#4fb8f0', 'Расходники': '#e2bd55', 'Обучение': '#62cf95',
}
export const tone = (name) => TONES[catName(name)]
