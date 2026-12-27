// The title on the sky: emblem and name, the date, the weather, the streak by day and the moon by night.
import { EMBLEM_DAY, EMBLEM_NIGHT } from './art.js'
import { plural } from '../helpers.js'
import { moonPath } from './logic.js'
import { cityName } from '../ui/weather.jsx'

const degrees = (t) => `${t > 0 ? '+' : t < 0 ? '−' : ''}${Math.abs(t)}°`

// the streak: a small gold sun with the number in it, of the same gold as the card it opens; not counted yet today: only its outline
function StreakSun({ days, today }) {
  return (
    <svg viewBox="0 0 48 48" className={today ? 'lit' : ''} aria-hidden="true">
      <defs><linearGradient id="sun-gold" x1="0" y1="0" x2="1" y2="1"><stop stopColor="#fff3cd" /><stop offset=".5" stopColor="#f7d27c" /><stop offset="1" stopColor="#dd9a3c" /></linearGradient></defs>
      <path d="M24.0 0.0L27.4 7.1L32.2 4.1L33.6 9.7L41.0 7.0L38.3 14.4L43.9 15.8L40.9 20.6L48.0 24.0L40.9 27.4L43.9 32.2L38.3 33.6L41.0 41.0L33.6 38.3L32.2 43.9L27.4 40.9L24.0 48.0L20.6 40.9L15.8 43.9L14.4 38.3L7.0 41.0L9.7 33.6L4.1 32.2L7.1 27.4L0.0 24.0L7.1 20.6L4.1 15.8L9.7 14.4L7.0 7.0L14.4 9.7L15.8 4.1L20.6 7.1Z" />
      <circle cx="24" cy="24" r="14.5" />
      <text x="24" y="24" textAnchor="middle" dominantBaseline="central" fontSize={days > 99 ? 13 : days > 9 ? 16 : 18}>{days}</text>
    </svg>
  )
}

// the moon of today: the silver sister of that sun, with the light on the side of its phase
function MoonSign({ turn }) {
  return (
    <svg viewBox="0 0 48 48" aria-hidden="true">
      <defs><linearGradient id="moon-silver" x1="0" y1="0" x2="1" y2="1"><stop stopColor="#ffffff" /><stop offset=".55" stopColor="#d5dcff" /><stop offset="1" stopColor="#8f9be0" /></linearGradient></defs>
      <path className="rays" d="M42.6 24.0L47.6 24.0M43.0 31.9h.01M37.2 37.2L39.7 39.7M31.9 43.0h.01M24.0 42.6L24.0 47.6M16.1 43.0h.01M10.8 37.2L8.3 39.7M5.0 31.9h.01M5.4 24.0L0.4 24.0M5.0 16.1h.01M10.8 10.8L8.3 8.3M16.1 5.0h.01M24.0 5.4L24.0 0.4M31.9 5.0h.01M37.2 10.8L39.7 8.3M43.0 16.1h.01" />
      <circle cx="24" cy="24" r="15" />
      <path className="lit" d={moonPath(turn, 24, 13)} />
    </svg>
  )
}

export function Header({ night, title, sub, emblem, weather, streak, onStreak, moon, onMoon, onBack, backLabel, waiting, children }) {
  const w = emblem && weather && !weather.error ? weather : null
  return (
    <>
      <h1>
        {onBack && <button type="button" className="back-arrow" onClick={onBack} aria-label={backLabel}>‹</button>}
        {emblem && <i className="emblem" aria-hidden="true" dangerouslySetInnerHTML={{ __html: night ? EMBLEM_NIGHT : EMBLEM_DAY }} />}
        <span>{title}</span>
        {children}
        {!emblem && waiting}
      </h1>
      {(sub || w || streak || moon || (emblem && waiting)) && <div className="meta">
        <div className="when">
          <p>{sub}</p>
          {w && <p className="weather">{[cityName(w.city), degrees(w.temp), String(w.description || '').toLowerCase()].filter(Boolean).join(', ')}</p>}
        </div>
        {emblem && waiting}
        {streak && (
          <button type="button" className="chip-streak" onClick={onStreak} aria-label={`Стрик: ${streak.current}`}>
            <StreakSun days={streak.current} today={streak.today} /><span className="words">{plural(streak.current, 'день', 'дня', 'дней')} подряд</span>
          </button>
        )}
        {moon && (
          <button type="button" className="chip-streak moon" onClick={onMoon} aria-label={`Луна: ${moon.name}`}>
            <MoonSign turn={moon.turn} /><span className="words">{moon.name}</span>
          </button>
        )}
      </div>}
    </>
  )
}
