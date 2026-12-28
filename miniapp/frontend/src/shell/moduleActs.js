// What a press on a step or on a card of a module sends (ADR-0063). Shown at once wherever the module is on the screen; the step
// itself lives in the module, so a tick made there and a tick made here are one.
import { apiPost } from '../api'
import { act } from '../data/act.js'
import { notify } from '../data/notice.js'
import { patch, refreshShown } from '../data/store.js'

export const TODAY_PATH = '/api/today/modules'

const change = (list, module, f) => list.map((m) => (m.module === module ? f(m) : m))
const everywhere = (paths, module, day, f) => paths.map((path) => patch(path, (d) => ({ ...d, modules: change(d.modules, module, (m) => (m.days
  ? { ...m, days: m.days.map((x) => (x.day === day ? { ...x, items: f(x.items) } : x)) } : { ...m, items: f(m.items) })) })))

// `ticks`: [{ item, step }]; `also`: another place that shows them (the week). → false when some of them did not go through
export async function tick({ module, day }, ticks, done, also = []) {
  const hit = new Set(ticks.map(({ item, step }) => `${item.id}|${step.id}`))
  const back = everywhere([TODAY_PATH, ...also], module, day, (items) => items.map((i) => ({ ...i,
    steps: i.steps.map((s) => (hit.has(`${i.id}|${s.id}`) ? { ...s, done } : s)) })))
  const sent = await Promise.allSettled(ticks.map(({ item, step }) => apiPost(`${TODAY_PATH}/${module}/act`,
    { item_id: item.id, step_id: step.id, action: done ? 'done' : 'undo', day, key: crypto.randomUUID() }, { quiet: true })))
  const lost = sent.some((r) => r.status === 'rejected' && !r.reason.queued)
  if (lost) { back.reverse().forEach((f) => f()); notify('Отметка не записалась') }
  // one refresh for the whole card; a tick that waits in the queue is drawn from the queue
  if (lost || sent.some((r) => r.status === 'fulfilled')) refreshShown()
  return !lost
}

// where the card stands today; `time: null` puts it back to its usual hour
export const move = (card, time) => act(`${TODAY_PATH}/${card.module}/move`, { card: card.card, time, day: card.day }, [[TODAY_PATH, (d) => ({ ...d,
  modules: change(d.modules, card.module, (m) => { const moves = { ...m.moves }; if (time) moves[card.card] = time; else delete moves[card.card]; return { ...m, moves } }) })]])
