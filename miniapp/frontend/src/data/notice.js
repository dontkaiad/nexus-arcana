// What went wrong is said on the page, with a way to try again. No browser dialogs.
let current = null
const listeners = new Set()
const tell = () => listeners.forEach((f) => f())
let timer = null

export function notify(message, retry, { label = 'Повторить', ms, answers } = {}) {
  current = { message: String(message), retry: retry || null, label, answers: answers || null, id: Date.now() }
  clearTimeout(timer)
  // a question and a failure with a way to try again stay until answered; everything else leaves by itself
  if (ms || (!retry && !answers)) timer = setTimeout(dismiss, ms || 6000)
  tell()
}
export function dismiss() { current = null; tell() }
export const subscribe = (f) => { listeners.add(f); return () => listeners.delete(f) }
export const snapshot = () => current
