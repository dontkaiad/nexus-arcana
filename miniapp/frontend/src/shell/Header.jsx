// The title on the sky: emblem and name, the date, the weather, the streak.
import { EMBLEM_DAY, EMBLEM_NIGHT } from './art.js'
import { plural } from '../helpers.js'
import { cityName } from '../ui/weather.jsx'

const degrees = (t) => `${t > 0 ? '+' : t < 0 ? '−' : ''}${Math.abs(t)}°`

export function StreakIcon({ filled }) {
  return (
    <svg viewBox="0 0 22 22" fill={filled ? '#ffd77a' : 'none'} stroke="#ffd77a" strokeWidth="1.8" strokeLinecap="round" aria-hidden="true">
      <circle cx="11" cy="11" r="4.5" />
      <path d="M11 1.5v2M11 18.5v2M1.5 11h2M18.5 11h2M4.3 4.3l1.4 1.4M16.3 16.3l1.4 1.4M4.3 17.7l1.4-1.4M16.3 5.7l1.4-1.4" />
    </svg>
  )
}

export function Header({ night, title, sub, emblem, weather, streak, onStreak, onBack, backLabel, children }) {
  const w = emblem && weather && !weather.error ? weather : null
  return (
    <>
      <h1>
        {onBack && <button type="button" className="back-arrow" onClick={onBack} aria-label={backLabel}>‹</button>}
        {emblem && <i className="emblem" aria-hidden="true" dangerouslySetInnerHTML={{ __html: night ? EMBLEM_NIGHT : EMBLEM_DAY }} />}
        <span>{title}</span>
        {children}
      </h1>
      {(sub || w || streak) && <div className="meta">
        <div className="when">
          <p>{sub}</p>
          {w && <p className="weather">{[cityName(w.city), degrees(w.temp), String(w.description || '').toLowerCase()].filter(Boolean).join(', ')}</p>}
        </div>
        {streak && (
          <button type="button" className="chip-streak" onClick={onStreak} aria-label={`Стрик: ${streak.current}`}>
            <StreakIcon filled={streak.today} />{streak.current}<span className="words">{plural(streak.current, 'день', 'дня', 'дней')} подряд</span>
          </button>
        )}
      </div>}
    </>
  )
}
