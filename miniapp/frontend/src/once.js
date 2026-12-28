import { useRef } from 'react'

// One run at a time: a second Enter or press while the first is on its way does nothing (gives false). A flag in the state is
// too late for it: two quick presses both see the old one.
export function useOnce(run) {
  const on = useRef(false)
  return async (...args) => {
    if (on.current) return false
    on.current = true
    try { return await run(...args) } finally { on.current = false }
  }
}
