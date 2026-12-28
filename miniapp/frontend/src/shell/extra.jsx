// Sections that had no screen of their own: notes, the cash desk.
import { useState } from 'react'
import { act } from '../data/act.js'
import { load, useData } from '../data/store.js'
import { useOnce } from '../once.js'
import { plain } from './logic.js'
import { Skeleton } from '../ui/primitives.jsx'
import { CashSheet, StatsSheet } from '../arcana/CashStats.jsx'

const Failed = ({ path }) => (
  <section className="glass card">
    <p>Не получилось загрузить.</p>
    <button type="button" className="btn" onClick={() => load(path)}>Повторить</button>
  </section>
)

function Loaded({ path, children }) {
  const { data, error } = useData(path)
  if (!data) return error ? <Failed path={path} /> : <Skeleton />
  return children(data)
}

const NOTES = '/api/notes'
const SHOWN = 12                             // tags at first, her most used ones

// one note: a press opens its tags, a press on a tag puts it on or takes it off
function Note({ note, tags, open, onOpen }) {
  const [text, setText] = useState('')
  const [all, setAll] = useState(false)
  const has = (t) => note.tags.includes(t)
  const save = (next) => next.length > 0 && act(`${NOTES}/${note.id}/tags`, { tags: next },
    [[NOTES, (d) => ({ ...d, notes: d.notes.map((n) => (n.id === note.id ? { ...n, tags: next } : n)) })]])
  const add = useOnce(async (e) => {
    e.preventDefault()
    const word = text.trim()
    if (!word) return
    const known = tags.find((t) => plain(t).toLowerCase() === plain(word).toLowerCase()) || word
    if (has(known) || await save([...note.tags, known])) { setText(''); load(NOTES) }
  })
  const offered = [...note.tags, ...tags.filter((t) => !has(t))]
  return (
    <div className="note">
      <button type="button" className="grow" aria-expanded={open} onClick={onOpen}>
        <b>{note.title}</b>
        <small>{[...note.tags, note.date].filter(Boolean).join(', ') || 'без тега'}</small>
      </button>
      {open && (
        <div className="pick" role="group" aria-label="Теги">
          <div>
            {offered.slice(0, all ? undefined : Math.max(SHOWN, note.tags.length)).map((t) => (
              <button key={t} type="button" className="chip" aria-pressed={has(t)} disabled={has(t) && note.tags.length === 1}
                onClick={() => save(has(t) ? note.tags.filter((x) => x !== t) : [...note.tags, t])}>{t}</button>
            ))}
            {!all && offered.length > SHOWN && <button type="button" className="chip more" onClick={() => setAll(true)}>Ещё {offered.length - SHOWN}</button>}
          </div>
          <form onSubmit={add}><input value={text} maxLength={40} placeholder="Новый тег" aria-label="Новый тег" enterKeyHint="done" onChange={(e) => setText(e.target.value)} /></form>
        </div>
      )}
    </div>
  )
}

export function Notes() {
  const [open, setOpen] = useState(null)
  return (
    <Loaded path={NOTES}>{({ notes, tags = [] }) => (
      <section className="glass card list">
        {notes.length === 0 && <p>Заметок пока нет</p>}
        {notes.map((n) => <Note key={n.id} note={n} tags={tags} open={open === n.id} onOpen={() => setOpen(open === n.id ? null : n.id)} />)}
      </section>
    )}</Loaded>
  )
}

export function Cash({ s }) {
  const [sheet, setSheet] = useState(null)
  const { data: pnl, refresh } = useData('/api/arcana/finance/pnl')
  return (
    <section className="glass card">
      <div className="btns">
        <button type="button" className="btn go" disabled={!pnl} onClick={() => setSheet('cash')}>Касса за месяц</button>
        <button type="button" className="btn" onClick={() => setSheet('stats')}>Статистика практики</button>
      </div>
      {sheet === 'cash' && <CashSheet s={s} pnl={pnl} onClose={() => setSheet(null)} onPaid={() => { setSheet(null); refresh() }} />}
      {sheet === 'stats' && <StatsSheet s={s} onClose={() => setSheet(null)} />}
    </section>
  )
}
