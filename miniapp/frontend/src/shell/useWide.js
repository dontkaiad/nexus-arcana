import { useEffect, useState } from 'react'

// from 1100 px the computer gets its own layout, not a stretched phone
const QUERY = '(min-width: 1100px)'

export function useWide() {
  const [wide, setWide] = useState(() => window.matchMedia(QUERY).matches)
  useEffect(() => {
    const m = window.matchMedia(QUERY)
    const change = () => setWide(m.matches)
    m.addEventListener('change', change)
    return () => m.removeEventListener('change', change)
  }, [])
  return wide
}
