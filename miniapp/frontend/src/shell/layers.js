// Windows inside a screen (a sheet, a person's card): «back» closes the top one first. The shell's own places live in nav.js.
import { useEffect, useRef } from 'react'

const stack = []
let unwind = 0          // entries to drop because windows were closed by their own cross
let ignore = 0

if (typeof window !== 'undefined') {
  window.addEventListener('popstate', (e) => {
    if (ignore) { ignore--; e.stopImmediatePropagation(); return }
    const top = stack.pop()
    if (top) { e.stopImmediatePropagation(); top.close() }
  }, true)
}

function drop() {
  unwind++
  if (unwind > 1) return
  queueMicrotask(() => {
    const n = unwind
    unwind = 0
    ignore++
    window.history.go(-n)
  })
}

export function useBackLayer(open, close) {
  const latest = useRef(close)
  latest.current = close
  useEffect(() => {
    if (!open) return undefined
    const layer = { close: () => latest.current() }
    window.history.pushState({ ...window.history.state }, '')
    stack.push(layer)
    return () => {
      const i = stack.indexOf(layer)
      if (i >= 0) { stack.splice(i, 1); drop() }      // closed by itself, not by «back»
    }
  }, [open])
}
