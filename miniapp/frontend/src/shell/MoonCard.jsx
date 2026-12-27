// The card of the moon: how it looks today, what moon it is and what comes next. The night sister of the golden card.
import { useEffect, useRef } from 'react'
import { createPortal } from 'react-dom'
import { MoonFace } from '../sky/moonFace.jsx'
import { plural } from '../helpers.js'
import { useBackLayer } from './layers.js'
import { moonWords } from './logic.js'

const SHORT = { 0: 'новая', 2: 'четверть', 4: 'полная', 6: 'четверть' }
const day = (iso) => new Date(`${iso}T12:00:00Z`).toLocaleDateString('ru-RU', { day: 'numeric', month: 'short', timeZone: 'UTC' }).replace('.', '')

export function MoonCard({ moon, onClose }) {
  const ref = useRef(null)
  useBackLayer(true, onClose)
  useEffect(() => {
    ref.current?.focus({ preventScroll: true })
    const key = (e) => { if (e.key === 'Escape') onClose() }
    window.addEventListener('keydown', key)
    return () => window.removeEventListener('keydown', key)
  }, [onClose])
  return createPortal(
    <div className="streak-veil" role="dialog" aria-label="Луна сегодня" onClick={onClose}>
      <button ref={ref} type="button" className="moon-card" onClick={onClose}>
        <MoonFace turn={moon.turn} size={196} />
        <span className="name">{moon.name}</span>
        <p>{moonWords(moon)}</p>
        <small>Освещена на {moon.illum}%{moon.days > 0 && `, ${moon.days} ${plural(moon.days, 'день', 'дня', 'дней')} от новолуния`}</small>
        <span className="next">
          {moon.next.map((x) => (
            <span key={x.date} aria-label={`${x.name}, ${day(x.date)}`}>
              <MoonFace turn={x.idx / 8} size={34} /><b>{day(x.date)}</b><i>{SHORT[x.idx]}</i>
            </span>
          ))}
        </span>
      </button>
    </div>,
    document.body,
  )
}
