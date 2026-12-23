// The owner's UTC offset, taken from answers the screens already load (no request of its own).
// The last value is kept for the next opening.

const KEY = 'sky_tz_offset'
const listeners = new Set()

export function ownerOffset() {
  try {
    const v = localStorage.getItem(KEY)
    return v === null ? null : Number(v)
  } catch { return null }
}

export function rememberOwnerOffset(offset) {
  if (typeof offset !== 'number' || offset === ownerOffset()) return
  try { localStorage.setItem(KEY, String(offset)) } catch { return }
  listeners.forEach((f) => f())
}

export function onOwnerOffset(f) {
  listeners.add(f)
  return () => listeners.delete(f)
}
