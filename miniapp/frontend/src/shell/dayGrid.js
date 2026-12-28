// The arithmetic of the day drawn by the hour: minutes from midnight, no page here (tests/day-grid.test.mjs).
import { catName } from './logic.js'

export const STEP = 15                    // a drag lands on a quarter of an hour
const NUDGE = 20                          // how far a thing may be drawn from its minute, to keep its whole width
export const USUAL = 30                   // how long a thing without a length is drawn
const DAY = 24 * 60
const DAWN = 6 * 60                       // the night of Arcana goes on till six in the morning (routes/shell.py: _NIGHT_ENDS)
// a card of a module is of its evening till four, when the day of the care turns (core/atelier/care_day.py)
export const LATE = 'late'
const small = (night) => (night === LATE ? 4 * 60 : night ? DAWN : 0)       // the small hours that belong to the day before
const end = (night) => DAY + small(night)
// a thing of the day may begin after midnight too, or go on after it: till four it is of that evening (`late`, routes/shell.py)
const PAST = 4 * 60
const over = (night) => (night ? end(night) : DAY + PAST)
export const nightOf = (x, night) => night || (x?.source === 'module' || x?.late ? LATE : false)

export const minutes = (time) => { const [h, m] = String(time || '').split(':').map(Number); return h * 60 + m }
// on the grid of a night two in the morning stands after midnight: 26 o'clock
export const place = (time, night) => { const m = minutes(time); return m < small(night) ? m + DAY : m }
export const placeOf = (x, night) => place(x.time, nightOf(x, night))
export const byHour = (night) => (a, b) => (a.time ? placeOf(a, night) : 1e4) - (b.time ? placeOf(b, night) : 1e4)
export const nowOn = (hour, minute, night) => place(`${hour}:${minute}`, night)
export const clock = (min) => `${String(Math.floor(min / 60) % 24).padStart(2, '0')}:${String(min % 60).padStart(2, '0')}`
export const span = (min) => [Math.floor(min / 60) && `${Math.floor(min / 60)} ч`, min % 60 && `${min % 60} мин`].filter(Boolean).join(' ')

// midnight sharp means «no time» in the data, so a thing dropped on it is kept a minute later and shown as midnight
const MIDNIGHT = DAY + 1
export const said = (min) => clock(min === MIDNIGHT ? DAY : min)

// the hours drawn: from the first thing or from now, whichever is earlier; the empty morning behind is not
// `long`: the plan of a day is drawn till four in the morning, a week only as far as something stands
export function hours(items, now, night, long) {
  const starts = items.map((x) => placeOf(x, night))
  const from = Math.min(...starts, night ? Math.max(12 * 60, now) : now < 0 ? 9 * 60 : now, 20 * 60)
  const last = night ? 0 : Math.max(0, ...items.map((x) => x.dur || nightOf(x, night) ? Math.min(over(nightOf(x, night)), placeOf(x, night) + (x.dur || USUAL)) : 0))
  return [Math.max(0, Math.floor(from / 60)), Math.max(end(night) / 60, Math.ceil(last / 60), long && !night ? over(false) / 60 : 0)]
}

// where a drop at `min` is written: the date and the time; `day` is the day or the night on screen
export function dropAt(min, day) {
  if (min < DAY) return { date: day, time: clock(min) }
  return { date: daysOn(day, 1), time: clock(min === DAY ? MIDNIGHT : min) }
}

// `n` days on from a date
export function daysOn(day, n) {
  const d = new Date(`${day}T12:00:00Z`)
  d.setUTCDate(d.getUTCDate() + n)
  return d.toISOString().slice(0, 10)
}

// things at the same time stand side by side: `lane` of `lanes`. `least`: the shortest block that can be read, in minutes,
// one for all or by the thing
export function lay(items, least, night) {
  const low = typeof least === 'function' ? least : () => least
  const blocks = items.map((x) => {
    const start = x.at ?? placeOf(x, night)         // `at`: where a drag holds it
    return { item: x, start, end: Math.min(x.dur ? over(nightOf(x, night)) : end(nightOf(x, night)), start + (x.dur || USUAL)), seen: start + Math.max(x.dur || USUAL, low(x)) }
  }).sort((a, b) => a.start - b.start || b.end - a.end)
  let group = [], till = -1
  const close = () => { const n = Math.max(0, ...group.map((b) => b.lane + 1)); group.forEach((b) => { b.lanes = n }); group = [] }
  for (const b of blocks) {
    // it only touches the drawn foot of a short thing that is over by then: it goes a little lower, not to the side
    b.shown = group.length && b.start < till ? Math.max(b.start, group[0].shown) : b.start
    const over = group.length > 0 && group.every((x) => x.end <= b.start)
    if (over && till > b.start && till - b.start <= NUDGE) { b.shown = till; b.seen += till - b.start }
    if (b.shown >= till) close()
    const busy = new Set(group.filter((x) => x.seen > b.shown).map((x) => x.lane))
    b.lane = 0
    while (busy.has(b.lane)) b.lane++
    group.push(b)
    till = group.length === 1 ? b.seen : Math.max(till, b.seen)
  }
  close()
  return blocks
}

const snap = (min) => Math.round(min / STEP) * STEP
export const moveTo = (min, dur, first, night) => Math.min(end(night) - (night ? Math.max(STEP, dur) : STEP - PAST), Math.max(first * 60, snap(min)))
export const lengthTo = (start, min, night) => Math.min(over(night) - start, Math.max(STEP, snap(min - start)))

// what the server is told: a thing of today moves its day; one that only rings today moves only the ring. A series moves this one time
export function moveBody(item, { date, time }, today, isAhead) {
  const only = item.date && item.date !== today && !item.late && date === today
  const once = item.repeat ? { once: true } : {}
  if (only || (!item.date && item.remind && item.time)) return { time, reminder_date: date, ...once }
  return { date, deadline_time: time, ...(item.remind && isAhead ? { time, reminder_date: date } : {}), ...once }
}

// the same in the week, where every thing stands on its own day: what only rings moves its ring, the rest its day with it
export function weekBody(item, { date, time }, isAhead) {
  const once = item.repeat ? { once: true } : {}
  if (!item.date && item.remind && item.time) return { time, reminder_date: date, ...once }
  return { date, deadline_time: time, ...(item.remind && isAhead ? { time, reminder_date: date } : {}), ...once }
}

// the small hours of a day of the week stand under the evening before, as in the plan of the day; those of the first day stay
export function nightsOf(days) {
  const isLate = (x, i) => i > 0 && !x.repeat && x.source !== 'module' && x.time && minutes(x.time) < PAST
  return days.map((d, i) => ({ ...d, items: [...d.items.filter((x) => !isLate(x, i)),
    ...(days[i + 1]?.items || []).filter((x) => isLate(x, i + 1)).map((x) => ({ ...x, late: true }))] }))
}

// five parts of life, not a dozen categories: the balance of a day is seen at a glance. The category itself stays in the data.
export const PARTS = { work: ['Работа', '#3a7bdc'], own: ['Своё', '#8a5cd0'], home: ['Быт', '#e3a32e'], care: ['Забота о себе', '#3fae6d'], rest: ['Отдых', '#d9609a'] }
const PART_OF = {
  'Работа': 'work', 'Проекты': 'own', 'Личный бренд': 'own', 'Дом': 'home', 'Коты': 'home', 'Документы и деньги': 'home', 'Дорога и доставки': 'home',
  'Здоровье': 'care', 'Ателье': 'care', 'Хобби и учёба': 'rest', 'Люди': 'rest',
}
// the practice has its own
const PRACTICE = { 'Расклад': '#a884ff', 'Ритуал': '#ff8657', 'Соцсети': '#4fb8f0', 'Расходники': '#e2bd55', 'Обучение': '#62cf95' }
export const partOf = (name) => PART_OF[catName(name)] || ''
export const tone = (name) => PARTS[partOf(name)]?.[1] || PRACTICE[catName(name)]
