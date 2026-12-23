// The golden card: flies out after the first closed task of a day, opens from the icon by the date.
import { useEffect, useRef } from 'react'
import { createPortal } from 'react-dom'
import { rankName } from './logic.js'
import { useBackLayer } from './layers.js'
import { plural } from '../helpers.js'

function Rays() {
  const lines = []
  for (let i = 0; i < 48; i++) {
    const a = (i * Math.PI) / 24
    const out = i % 2 ? 74 : i % 4 ? 84 : 96
    lines.push(<line key={i} x1={100 + Math.cos(a) * 52} y1={100 + Math.sin(a) * 52} x2={100 + Math.cos(a) * out} y2={100 + Math.sin(a) * out} />)
  }
  return (
    <svg viewBox="0 0 200 200" fill="none" stroke="#6b430b" strokeWidth="1.3" aria-hidden="true">
      {lines}
      <circle cx="100" cy="100" r="44" /><circle cx="100" cy="100" r="34" />
      <path d="M74 100q26-24 52 0-26 24-52 0Z" /><circle cx="100" cy="100" r="8" fill="#6b430b" />
    </svg>
  )
}

export function StreakCard({ streak, onClose }) {
  const ref = useRef(null)
  useBackLayer(true, onClose)
  useEffect(() => {
    ref.current?.focus({ preventScroll: true })
    const key = (e) => { if (e.key === 'Escape') onClose() }
    window.addEventListener('keydown', key)
    return () => window.removeEventListener('keydown', key)
  }, [onClose])
  const { name, next } = rankName(streak.current)
  return createPortal(
    <div className="streak-veil" role="dialog" aria-label="Стрик" onClick={onClose}>
      <button ref={ref} type="button" className="streak-gold" onClick={onClose}>
        <Rays />
        <small className="rank">{name}</small>
        <span className="num">{streak.current}</span>
        <p>{plural(streak.current, 'день подряд', 'дня подряд', 'дней подряд')}</p>
        <small className="what">
          {streak.today ? 'Сегодня засчитано' : 'Закрой одно дело, и день засчитан'}
          {next && <><br />До {next.name} {next.at - streak.current}</>}
        </small>
        <span className="days">
          {Array.from({ length: 14 }, (_, i) => (
            <i key={i} className={(i === 13 && !streak.today) || i < 14 - Math.min(14, streak.current + (streak.today ? 0 : 1)) ? 'off' : ''} />
          ))}
        </span>
      </button>
    </div>,
    document.body,
  )
}
