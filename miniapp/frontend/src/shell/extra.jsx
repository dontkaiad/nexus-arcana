// Sections that had no screen of their own: notes, the Atelier and Zarya summaries, the cash desk.
import { useState } from 'react'
import { apiPost } from '../api'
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

const when = (iso) => new Date(iso).toLocaleString('ru-RU', { day: 'numeric', month: 'long', hour: '2-digit', minute: '2-digit' })

export function Zarya() {
  const path = '/api/booking/requests'
  const [error, setError] = useState('')
  const decide = async (id, what) => {
    setError('')
    try { await apiPost(`/api/booking/requests/${id}/${what}`) } catch { setError('Не получилось, попробуй ещё раз') }
    load(path)
  }
  return (
    <>
      <Loaded path={path}>{({ requests }) => (
        <section className="glass card list">
          {requests.length === 0 && <p>Записей впереди нет</p>}
          {requests.map((r) => (
            <div key={r.id} className="note">
              <b>{r.requester_name}</b>
              <small>{when(r.start)}{r.status === 'pending' ? ', ждёт ответа' : ''}</small>
              {r.status === 'pending' && (
                <div className="btns">
                  <button type="button" className="btn go" onClick={() => decide(r.id, 'confirm')}>Подтвердить</button>
                  <button type="button" className="btn" onClick={() => decide(r.id, 'decline')}>Отклонить</button>
                </div>
              )}
            </div>
          ))}
        </section>
      )}</Loaded>
      {error && <p className="line-error" role="alert">{error}</p>}
      <section className="glass card"><a className="btn" href="https://booking.heylark.dev">Открыть Зарю</a></section>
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
