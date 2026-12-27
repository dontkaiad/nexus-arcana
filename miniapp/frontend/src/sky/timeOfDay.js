// The sky follows the owner's clock, not the phone's. Pure functions.

const HOUR = 3600000

// `offset` is the owner's UTC offset in hours; null while unknown → the phone's clock.
export function ownerNow(offset, now = new Date()) {
  if (typeof offset !== 'number' || !Number.isFinite(offset)) {
    return { hour: now.getHours(), minute: now.getMinutes(), date: isoDate(now.getFullYear(), now.getMonth() + 1, now.getDate()) }
  }
  const d = new Date(now.getTime() + offset * HOUR)
  return { hour: d.getUTCHours(), minute: d.getUTCMinutes(), date: isoDate(d.getUTCFullYear(), d.getUTCMonth() + 1, d.getUTCDate()) }
}

const isoDate = (y, m, d) => `${y}-${String(m).padStart(2, '0')}-${String(d).padStart(2, '0')}`

// Nexus: 0 morning, 1 day, 2 evening
export const dayPhase = (hour) => (hour >= 5 && hour < 11 ? 0 : hour >= 11 && hour < 17 ? 1 : 2)

// Arcana: 0 burgundy sunset, 1 deep night (22:00–5:00)
export const nightPhase = (hour) => (hour >= 22 || hour < 5 ? 1 : 0)
