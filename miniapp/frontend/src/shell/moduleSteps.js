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
