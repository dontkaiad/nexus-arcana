// Sections that had no screen of their own: notes, the Atelier summary, the cash desk.
import { useState } from 'react'
import { load, useData } from '../data/store.js'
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

export function Notes() {
  return (
    <Loaded path="/api/notes">{({ notes }) => (
      <section className="glass card list">
        {notes.length === 0 && <p>Заметок пока нет</p>}
        {notes.map((n) => (
          <div key={n.id} className="note">
            <b>{n.title}</b>
            <small>{[...n.tags, n.date].filter(Boolean).join(', ')}</small>
          </div>
        ))}
      </section>
    )}</Loaded>
  )
}

export function Atelier() {
  return (
    <>
      <Loaded path="/api/shell/atelier">{(d) => (<>
        <section className="glass card">
          {d.available ? <p>Вещей: {d.total}</p> : <p>{d.message}</p>}
          {d.archived > 0 && <small>В архиве: {d.archived}</small>}
        </section>
        <section className="glass card">
          <p>Уход, образы и гардероб живут в самом Ателье.</p>
          <a className="btn go" href={d.url || '/atelier.html'}>Открыть Ателье</a>
        </section>
      </>)}</Loaded>
    </>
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
