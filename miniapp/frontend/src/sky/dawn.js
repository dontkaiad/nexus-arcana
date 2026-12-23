// The full rise happens once a day (the owner's day), later openings get a short one.

const FULL = { from: .44, duration: 1600, delay: 350 }
const SHORT = { from: .12, duration: 500, delay: 0 }

// → null (no animation) or { from, to, duration, delay }
export function dawnPlan({ lastDate, today, night, calm }) {
  if (calm) return null
  const plan = lastDate === today ? SHORT : FULL
  const to = night ? 1 : 0
  return { ...plan, from: night ? 1 - plan.from : plan.from, to }
}
