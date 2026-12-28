// What the day screen says about the steps of a module (ADR-0063, kind `steps`): pure, tested without a browser.
export const PART_TITLES = { morning: 'Утро', day: 'День', evening: 'Вечер', any: 'По графику' }
const PARTS = Object.keys(PART_TITLES)

// ticks still waiting in the offline queue are shown as done: the last one of a step wins
export function withPending(items, module, day, queue) {
  const path = `/api/today/modules/${module}/act`
  const waiting = new Map(queue.filter((e) => e.path === path && e.body.day === day)
    .map((e) => [`${e.body.item_id}|${e.body.step_id}`, e.body.action === 'done']))
  return items.map((item) => ({ ...item, steps: item.steps.map((s) => (
    waiting.has(`${item.id}|${s.id}`) ? { ...s, done: waiting.get(`${item.id}|${s.id}`) } : s)) }))
}

// a step «по ситуации» is never owed: it is counted only when a part has nothing else
export function partRows(items) {
  return PARTS.map((part) => {
    const inPart = items.filter((i) => i.kind === 'steps' && (i.part || 'any') === part)
    const steps = inPart.flatMap((i) => i.steps)
    const owed = steps.filter((s) => !s.situational)
    const counted = owed.length ? owed : steps
    const done = counted.filter((s) => s.done).length
    return { part, title: PART_TITLES[part], items: inPart, done, total: counted.length,
      note: done === counted.length ? 'готово' : `${done} из ${counted.length}` }
  }).filter((row) => row.items.length)
}

const SHORT = { morning: 'утро', day: 'день', evening: 'вечер', any: 'график' }
// what of the day's steps still hangs: how many in all, and by the parts of the day in words
export function stepsLeft(items) {
  const parts = PARTS.map((part) => [part, items.filter((i) => i.kind === 'steps' && (i.part || 'any') === part)
    .flatMap((i) => i.steps).filter((s) => !s.done && !s.situational).length]).filter(([, n]) => n)
  return { total: parts.reduce((sum, [, n]) => sum + n, 0), said: parts.map(([part, n]) => `${SHORT[part]}\u00a0${n}`).join(', ') }
}

export const timeAt = (iso, offset) => new Date(Date.parse(iso) + offset * 3600000).toISOString().slice(11, 16)

// ── the cards in the plan of the day and of the week ────────────────────────
// Built from what the module answers each time, nothing is copied: a routine changed there is changed here. The morning and the
// evening are one card each; a routine with a name for its `card` has its own. What stands in the daytime has no card: those are
// rules for the whole day, not a deed. `moves` is where she put a card today.
const COMMON = { morning: ['Уход: утро', '11:00'], evening: ['Уход: вечер', '00:00'] }
const SHORTEST = 10                          // minutes of a common card whose routines do not say
const EVENING = '17:00', NIGHT_ENDS = '04:00'

export function cardsOf(items, { module, from, url, day, moves = {} }) {
  const groups = new Map()
  for (const item of items) {
    if (item.kind !== 'steps' || (!item.card && item.part === 'day')) continue
    const key = item.card ? item.id : item.part === 'morning' ? 'morning' : 'evening'
    groups.set(key, [...(groups.get(key) || []), item])
  }
  return [...groups].map(([card, group]) => {
    const own = !COMMON[card]
    const [title, hour] = own ? [group[0].card, COMMON[group[0].part === 'morning' ? 'morning' : 'evening'][1]] : COMMON[card]
    const usual = group.map((i) => i.time).find(Boolean) || hour
    const steps = group.flatMap((i) => i.steps)
    const owed = steps.filter((s) => !s.situational)
    const counted = owed.length ? owed : steps
    return { id: `${module}:${card}`, source: 'module', module, card, title, from, url, day, items: group, usual, time: moves[card] || usual,
      dur: group.reduce((sum, i) => sum + (i.minutes || 0), 0) || (own ? 0 : SHORTEST),
      section: group[0].about === 'cats' ? 'Коты' : 'Ателье', cat: '', prio: '', repeat: '', date: '',
      subtasks: counted, done: counted.length > 0 && counted.every((s) => s.done) }
  })
}

// `careDay` is the day the module is in: later ones are only looked at, and only a card of that day may be put at another hour
const moduleCards = (m, items, day, queue, careDay) =>
  cardsOf(withPending(items, m.module, day, queue), { module: m.module, from: m.link_title, url: m.url, day, moves: day === careDay ? m.moves : {} })
    .map((c) => ({ ...c, open: day <= careDay, movable: day === careDay }))

// The day of the care turns at four, the day on the screen at midnight. In between the evening of yesterday is still open: it
// stands over the hours, and the cards of the new day come when the old one is over.
export function dayCards(data, today, queue) {
  if (!data?.modules || !today) return []
  const cards = data.modules.flatMap((m) => moduleCards(m, m.items, data.day, queue, data.day))
  return data.day === today ? cards : stillOpen(cards)
}
const stillOpen = (cards) => cards.filter((c) => [c.usual, c.time].some((t) => t >= EVENING || t < NIGHT_ENDS)).map((c) => ({ ...c, time: '', before: true, movable: false }))

// → { date: cards }, and under `past` the evening of yesterday that is still open and not done
export function weekCards(data, queue) {
  const out = { past: [] }
  for (const m of data?.modules || []) {
    for (const d of m.days) {
      const cards = moduleCards(m, d.items, d.day, queue, data.day)
      if (d.day < data.start) out.past.push(...stillOpen(cards).filter((c) => !c.done))
      else out[d.day] = [...(out[d.day] || []), ...cards]
    }
  }
  return out
}

// what a press on the tick of a whole card writes: the owed steps that are not done yet, or every ticked one back
export const ticksOf = (card) => card.items.flatMap((item) => item.steps
  .filter((s) => (card.done ? s.done : !s.done && (!s.situational || card.subtasks.includes(s)))).map((step) => ({ item, step })))
