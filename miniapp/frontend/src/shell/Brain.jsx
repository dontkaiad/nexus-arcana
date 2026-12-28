// The phone's «Мозг» (Arcana: «Практика»): the search and the sections as tiles.
import { useMemo, useState } from 'react'
import { ICONS } from './art.js'
import { findItems } from './logic.js'

// drawn as a line of the text around it wherever it stands; the menu and the tiles restyle it in shell.css
export const Icon = ({ name }) => (
  <svg viewBox="0 0 32 32" width="1.2em" height="1.2em" fill="none" stroke="currentColor" strokeWidth="2.2"
    strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d={ICONS[name]} /></svg>
)

export function Brain({ failed, night, sections, counts, notes = {}, items, labels, onFocus, onOpen }) {
  const [q, setQ] = useState('')
  const hits = useMemo(() => findItems(items, q), [items, q])
  const tile = (x) => (
    <button key={x.key} type="button" className="glass tile" onClick={() => onOpen(x.key)}>
      <Icon name={x.icon} />
      <span><b>{x.label}</b><small>{notes[x.key] || x.hint(counts[x.key])}</small></span>
    </button>
  )
  const apps = sections.filter((x) => x.app)
  return (
    <>
      <label className="glass find">
        <input value={q} onChange={(e) => setQ(e.target.value)} onFocus={onFocus} autoComplete="off" aria-label="Поиск"
          placeholder={night ? 'Клиент, карта, трава' : 'Спроси или найди что угодно'} />
      </label>
      {q.trim().length >= 2 ? (
        <section className="glass card">
          {hits.map((h, i) => (
            <button key={`${h.section}-${i}`} type="button" className="hit" onClick={() => onOpen(h.section)}>
              <b>{h.title}</b><small>{labels[h.section]}{h.sub ? `, ${h.sub}` : ''}</small>
            </button>
          ))}
          {failed ? <p role="alert">Поиск не загрузился. <button type="button" className="btn" onClick={failed}>Повторить</button></p>
            : !hits.length && <p>{items ? 'Ничего не нашлось' : 'Секунду, собираю'}</p>}
        </section>
      ) : (
        <>
          <div className="tiles">{sections.filter((x) => !x.app).map(tile)}</div>
          {apps.length > 0 && <><div className="lab">Приложения</div><div className="tiles">{apps.map(tile)}</div></>}
        </>
      )}
    </>
  )
}

export function Rail({ night, sections, counts, notes = {}, current, onHome, onOpen, onDesk }) {
  const button = (x) => (
    <button key={x.key} type="button" aria-current={current === x.key} onClick={() => onOpen(x.key)}>
      <Icon name={x.icon} /><span>{x.label}{notes[x.key] && <em>{notes[x.key]}</em>}</span><small>{counts[x.key] || ''}</small>
    </button>
  )
  const apps = sections.filter((x) => x.app)
  return (
    <nav className="glass rail" aria-label="Разделы">
      <button type="button" aria-current={!current} onClick={onHome}>
        <svg viewBox="0 0 32 32" aria-hidden="true">
          <path d={night ? 'M26 19A11 11 0 1 1 13 6a9 9 0 0 0 13 13Z' : 'M16 22a6 6 0 1 0 0-12 6 6 0 0 0 0 12ZM16 3v3M16 26v3M3 16h3M26 16h3M7 7l2 2M23 23l2 2M7 25l2-2M23 9l2-2'} />
        </svg>
        <span>{night ? 'Ночь' : 'День'}</span><small>{counts.day || ''}</small>
      </button>
      {sections.filter((x) => !x.app).map(button)}
      {apps.length > 0 && <><p>Приложения</p>{apps.map(button)}</>}
      {onDesk && <button type="button" className="on-desk" onClick={onDesk}><span>Включить уведомления</span></button>}
    </nav>
  )
}
