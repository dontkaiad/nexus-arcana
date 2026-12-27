// Which moment a thing on the screen is. Pure: tests/twins.test.mjs walks through it.

const TASK = /^\/api\/(?:tasks|arcana\/works)\/([^/]+)\/(\w+)$/

// a write that went through, by its address; null: nothing to say about it
export function momentOfWrite({ method, path, body }, { today, movedTimes = 1 } = {}) {
  const at = path.split('?')[0]
  const deed = TASK.exec(at)
  if (deed) {
    const [, , what] = deed
    if (what === 'cancel') return 'dropped'
    if (what === 'postpone') return movedTimes >= 3 ? 'again' : 'moved'
    if (what === 'edit' && body?.date && body.date !== today) return movedTimes >= 3 ? 'again' : 'moved'
    return null                                                  // «done» and «reopen» are told by the plan itself
  }
  if (method === 'DELETE') return /^\/api\/(tasks|lists|memory)/.test(at) ? 'dropped' : null
  if (method !== 'POST') return null
  if (at === '/api/tasks' || at === '/api/arcana/works' || at === '/api/memory' || at === '/api/arcana/grimoire') return 'added'
  if (at === '/api/lists') return 'added'
  if (at === '/api/arcana/clients') return 'client'
  if (at === '/api/people') return 'added'
  if (at === '/api/finance') return 'spent'
  if (/^\/api\/lists\/[^/]+\/(checkout|done)$/.test(at)) return 'bought'
  if (/^\/api\/arcana\/sessions\/[^/]+\/verify$/.test(at)) return 'yes'
  if (/\/act$/.test(at)) return 'done'
  return null
}

// the task a write moves to another day, to count how many times it was moved
export function movedTask({ path, body }, today) {
  const deed = TASK.exec(path.split('?')[0])
  if (!deed) return null
  return deed[2] === 'postpone' || (deed[2] === 'edit' && body?.date && body.date !== today) ? deed[1] : null
}

// after a tick: how much of the plan is left decides what is said
export function momentOfTick(plan, done) {
  if (!done) return 'reopened'
  const left = plan.filter((x) => !x.done).length
  if (!left) return 'all'
  if (left === 1 && plan.length > 2) return 'last'
  if (plan.length >= 4 && left === Math.floor(plan.length / 2)) return 'half'
  return 'done'
}

// the first word of a visit
export function momentOfVisit({ night, hour, daysAway, plan, waiting, weather }) {
  if (daysAway >= 3) return 'away'
  if (night ? hour >= 5 && hour < 11 : hour >= 23 || hour < 5) return night ? 'morning' : 'late'
  if (!night && hour < 11) return 'morning'
  if (hour >= 18) return 'evening'
  if (weather === 'snow' || weather === 'rain') return weather
  return plan || waiting ? 'hello' : 'empty'
}

// and what the day looks like, a little later
export function momentOfDay({ plan, waiting }) {
  const left = plan.filter((x) => !x.done)
  if (waiting.some((c) => /просроч/i.test(c.section || ''))) return 'urgent'
  if (left.length >= 7) return 'many'
  if (left.length) return 'plan'
  return plan.length ? null : 'empty'
}

// a line of the moment, never the one that was just said
export function pickLine(lines, last, random = Math.random) {
  const free = lines.filter((x) => x !== last)
  return (free.length ? free : lines)[Math.floor(random() * (free.length || lines.length))]
}
