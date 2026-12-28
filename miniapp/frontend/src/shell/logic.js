// Rules of the one line, without a model: the time and the day of a new task, and the search over what is loaded.

const TIME = /(?:^|\s)(?:в\s+)?([01]?\d|2[0-3]):([0-5]\d)(?=$|[\s,.!?])/i
const DAY = /(?:^|\s)(сегодня|завтра|послезавтра)(?=$|[\s,.!?])/i
const SHIFT = { сегодня: 0, завтра: 1, послезавтра: 2 }

const addDays = (iso, n) => new Date(Date.parse(`${iso}T00:00:00Z`) + n * 86400000).toISOString().slice(0, 10)

// «полить цветы завтра в 18:00» → { title, date: 'YYYY-MM-DD', time: 'HH:MM' | '' }
export function parseLine(text, today) {
  let rest = ` ${text.trim()} `
  let time = ''
  let shift = null
  const t = rest.match(TIME)
  if (t) {
    time = `${t[1].padStart(2, '0')}:${t[2]}`
    rest = rest.replace(t[0], ' ')
  }
  const d = rest.match(DAY)
  if (d) {
    shift = SHIFT[d[1].toLowerCase()]
    rest = rest.replace(d[0], ' ')
  }
  const title = rest.replace(/\s+/g, ' ').trim()
  // a line that is nothing but a time or a day stays as written
  if (!title) return { title: text.trim(), date: today, time: '' }
  return { title, date: addDays(today, shift ?? 0), time }
}

const norm = (s) => String(s || '').toLowerCase().replace(/ё/g, 'е')

export function findItems(items, query, limit = 30) {
  const q = norm(query).trim()
  if (q.length < 2) return []
  const out = []
  for (const it of items || []) {
    if (norm(`${it.title} ${it.sub} ${it.words}`).includes(q)) out.push(it)
    if (out.length >= limit) break
  }
  return out
}

// «/» puts the cursor into the line; in the Russian layout the same key types «.»
export const isSlash = (e) => !e.ctrlKey && !e.metaKey && !e.altKey && (e.code === 'Slash' || e.key === '/')

export function rankName(days) {
  if (days >= 100) return { name: 'Invictus', next: null }
  if (days >= 30) return { name: 'Феникс', next: { name: 'Invictus', at: 100 } }
  if (days >= 7) return { name: 'Гелиос', next: { name: 'Феникса', at: 30 } }
  return { name: 'Солярис', next: { name: 'Гелиоса', at: 7 } }
}

// ── the history stack ───────────────────────────────────────────────────────
export const ROOT = { tab: 'day', section: null, open: null }

// how many «back» presses lead from the day to this place
export function levelOf({ tab, section, open }) {
  const screen = tab === 'brain' ? (section ? 2 : 1) : tab === 'add' || section ? 1 : 0
  return screen + (open ? 1 : 0)
}

// ── the tiles of a task ─────────────────────────────────────────────────────
// «Выходные» is the coming Saturday; on a Saturday it is Sunday
export function dayChoices(today) {
  if (!today) return []
  const weekday = new Date(`${today}T00:00:00Z`).getUTCDay()
  const weekend = addDays(today, weekday === 6 ? 1 : (6 - weekday + 7) % 7 || 6)
  const out = [[today, 'Сегодня'], [addDays(today, 1), 'Завтра']]
  if (weekend !== out[1][0]) out.push([weekend, 'Выходные'])
  return out
}

const USUAL = ['09:00', '12:00', '15:00', '18:00', '21:00']

// the times already in the day come first, the usual ones fill up to five
export function timeChoices(planTimes, current) {
  const set = new Set([current, ...(planTimes || [])].filter(Boolean))
  for (const t of USUAL) { if (set.size >= 5) break; set.add(t) }
  return [...set].sort()
}

// a category's name without its emoji
export const plain = (name) => String(name || '').replace(/^[^\p{L}\p{N}]+/u, '')

// former names still lie in the data; the screen says the current one (core/categories.py)
const RENAMED = { 'Жильё': 'Дом', 'Жилье': 'Дом', 'Боты': 'Проекты', 'Разработка': 'Проекты', 'Хобби/Учеба': 'Хобби и учёба' }
export const catName = (name) => RENAMED[plain(name)] || plain(name)

// the moon in a few words, for the card of Arcana
const MOON_WORDS = ['Её не видно. Всё начинается заново.', 'Тонкий серп, растёт.', 'Светлая половина справа, растёт.', 'Больше половины, скоро полная.',
  'Круглая и самая яркая.', 'Идёт на убыль, ещё больше половины.', 'Светлая половина слева, убывает.', 'Тонкий серп, скоро новая.']
export const moonWords = (moon) => MOON_WORDS[moon.idx] || ''

// the lit part of a drawn moon: half of its edge and the line of the shadow; `turn` 0 new, .25 its right half, .5 full
export function moonPath(turn, c, r) {
  const k = Math.cos(turn * 2 * Math.PI)
  const waxing = turn < .5
  return `M${c} ${c - r}A${r} ${r} 0 0 ${waxing ? 1 : 0} ${c} ${c + r}A${Math.abs(k * r).toFixed(2)} ${r} 0 0 ${waxing === k > 0 ? 0 : 1} ${c} ${c - r}Z`
}
