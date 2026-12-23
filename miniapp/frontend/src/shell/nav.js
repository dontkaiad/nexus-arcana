// Where the owner is lives in history.state, so «back» (the browser's, the phone's gesture, Telegram's button) closes the top layer first.
import { useCallback, useEffect, useRef, useState } from 'react'
import { ROOT, levelOf } from './logic.js'

const read = () => window.history.state?.nav || ROOT
const depthNow = () => window.history.state?.depth || 0

export function useNav() {
  const [nav, setNav] = useState(ROOT)
  const after = useRef(null)          // the place to write once the history has unwound

  useEffect(() => {
    window.history.replaceState({ nav: ROOT, depth: 0 }, '')
    const onPop = () => {
      if (after.current) {
        const { next, path } = after.current
        after.current = null
        window.history.replaceState({ nav: next, depth: depthNow() }, '', path)
      }
      setNav(read())
    }
    window.addEventListener('popstate', onPop)
    return () => window.removeEventListener('popstate', onPop)
  }, [])

  const go = useCallback((next, path) => {
    const place = { ...ROOT, ...next }
    const depth = depthNow()
    const level = levelOf(place)
    const url = path || window.location.pathname
    if (level > depth) {
      window.history.pushState({ nav: place, depth: depth + 1 }, '', url)
    } else if (level < depth) {
      after.current = { next: place, path: url }
      window.history.go(level - depth)
    } else {
      window.history.replaceState({ nav: place, depth }, '', url)
    }
    setNav(place)
  }, [])

  const back = useCallback(() => {
    if (depthNow() > 0) window.history.back()
    else { window.history.replaceState({ nav: ROOT, depth: 0 }, ''); setNav(ROOT) }
  }, [])

  // Telegram draws its own «back» in the header while there is something to close
  const deep = levelOf(nav) > 0
  useEffect(() => {
    const button = window.Telegram?.WebApp?.BackButton
    if (!button) return undefined
    if (!deep) { button.hide?.(); return undefined }
    button.onClick?.(back)
    button.show?.()
    return () => button.offClick?.(back)
  }, [deep, back])

  return { nav, go, back }
}
