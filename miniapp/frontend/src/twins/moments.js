// The screens tell the twins what happened; nobody listens, nothing breaks.
const listeners = new Set()
export const moment = (key, data) => listeners.forEach((f) => f(key, data))
export const onMoment = (f) => { listeners.add(f); return () => listeners.delete(f) }
