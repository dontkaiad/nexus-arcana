// A sheet is pulled down to close it: only when its content is already at the top.
import { useRef } from 'react'

const FAR = 90

export function useSwipeDown(onClose) {
  const at = useRef(null)
  const move = (el, dy) => { el.style.transform = dy ? `translateY(${dy}px)` : ''; el.style.transition = dy ? 'none' : 'transform .2s' }
  return {
    onTouchStart: (e) => {
      const body = e.currentTarget.querySelector('.sheet-body')
      at.current = e.touches.length === 1 && (!body || body.scrollTop <= 0) ? { y: e.touches[0].clientY, dy: 0 } : null
    },
    onTouchMove: (e) => {
      if (!at.current) return
      at.current.dy = Math.max(0, e.touches[0].clientY - at.current.y)
      move(e.currentTarget, at.current.dy)
    },
    onTouchEnd: (e) => {
      const start = at.current
      at.current = null
      if (!start) return
      move(e.currentTarget, 0)
      if (start.dy > FAR) onClose()
    },
  }
}
