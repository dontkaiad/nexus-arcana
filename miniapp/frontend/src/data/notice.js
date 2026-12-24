// What went wrong is said on the page, with a way to try again. No browser dialogs.
let current = null
const listeners = new Set()
const tell = () => listeners.forEach((f) => f())
let timer = null

export function notify(message, retry, { label = 'Повторить', ms } = {}) {
  current = { message: String(message), retry: retry || null, label, id: Date.now() }
  clearTimeout(timer)
  // a failure with a way to try again stays until answered; everything else leaves by itself
  if (ms || !retry) timer = setTimeout(dismiss, ms || 6000)
  tell()
}
export function dismiss() { current = null; tell() }
export const subscribe = (f) => { listeners.add(f); return () => listeners.delete(f) }
export const snapshot = () => current
