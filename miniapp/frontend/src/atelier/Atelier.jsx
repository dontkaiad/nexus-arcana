// The Atelier inside Nexus: what to wear, the care of the day, what asks for attention. The things themselves are looked at
// in the Atelier, one button away. Every record lives there: this screen reads it and passes the taps on. The look of the day
// is chosen there too, so both screens show the same one. When the Atelier is silent the last answer is shown with its time,
// and there is nothing to press in it.
import { useState } from 'react'
import { apiPost } from '../api'
import { notify } from '../data/notice.js'
import { load, patch, useData, useKeptFresh } from '../data/store.js'
import ModuleSteps from '../shell/ModuleSteps.jsx'
import { timeAt } from '../shell/moduleSteps.js'
import { ownerOffset } from '../sky/ownerClock.js'
import { Skeleton } from '../ui/primitives.jsx'
import Garment from './Garment.jsx'
import './atelier.css'

const PATH = '/api/shell/atelier'
const ACTS = { bought: 'Купила', back: 'Забрала' }
const degrees = (t) => `${t > 0 ? '+' : t < 0 ? '−' : ''}${Math.abs(t)}°`
// «14:20» today, «26 декабря, 14:20» before
const readAt = (iso) => {
  const offset = ownerOffset()
  const day = (ms) => new Date(ms + offset * 3600000).toLocaleDateString('ru', { day: 'numeric', month: 'long', timeZone: 'UTC' })
  const that = day(Date.parse(iso))
  return that === day(Date.now()) ? timeAt(iso, offset) : `${that}, ${timeAt(iso, offset)}`
}

function Line({ line, busy, act, still }) {
  const thing = line.thing || { name: line.text || 'вещь из образа' }
  const more = line.missing ? 'сейчас нет' : line.instead ? `вместо: ${line.instead}` : line.added ? 'по погоде' : ''
  const body = <><Garment item={thing} /><b>{thing.name}</b>{more && <small>{more}</small>}</>
  const cls = `at-cell${line.missing ? ' gone' : ''}`
  if (still || line.options < 2) return <div className={cls}>{body}</div>
  return (
    <button type="button" className={cls} disabled={busy} aria-label={`Поменять: ${thing.name}`} onClick={() => act({ action: 'swap', key: line.key })}>
      {body}<i className="at-swap" aria-hidden="true">⇄</i>
    </button>
  )
}

function Look({ look, busy, act, url, still }) {
  const sky = look.weather && [degrees(look.weather.temp), look.weather.description?.toLowerCase()].filter(Boolean).join(', ')
  if (!look.has_looks) {
    return (
      <section className="glass card at-look" aria-label="Что надеть">
        <div className="top"><h2>Что надеть</h2></div>
        <p>Образов пока нет. <a href={`${url}#/looks`}>Собери первый в Ателье</a></p>
      </section>
    )
  }
  return (
    <section className="glass card at-look" aria-label="Что надеть">
      <div className="top"><h2>Что надеть</h2>{sky && <small>{sky}</small>}</div>
      {!still && <div className="at-chips" role="group" aria-label="Куда">
        {look.occasions.map((o) => (
          <button type="button" key={o} className="chip" aria-pressed={o === look.scenario} disabled={busy}
            onClick={() => act({ action: 'occasion', scenario: o === look.scenario ? '' : o })}>{o}</button>
        ))}
      </div>}
      {still && look.scenario && <p>Повод: {look.scenario}</p>}
      {look.look && <h3 className="at-title">{look.look.title}</h3>}
      {!still && look.weather_changed && <p>Погода с утра сменилась. «Другой» подберёт заново.</p>}
      {look.note && <p>{look.note}</p>}
      {look.look && <>
        <div className="at-board">{look.lines.map((l) => <Line key={l.key} line={l} busy={busy} act={act} still={still} />)}</div>
        {still && look.worn && <p className="at-worn">Сегодня уже надела</p>}
        {!still && <div className="btns">
          <button type="button" className="btn go" disabled={busy || look.worn || !look.shown.length}
            onClick={() => act({ action: 'wear', look_id: look.look.id, shown: look.shown })}>{look.worn ? 'Записала' : 'Надела'}</button>
          <button type="button" className="btn" disabled={busy} onClick={() => act({ action: 'other' })}>Другой</button>
        </div>}
      </>}
    </section>
  )
}

function Attention({ rows, busy, act, still }) {
  return (
    <section className="glass card at-need" aria-label="Просит внимания">
      <div className="top"><h2>Просит внимания</h2></div>
      {rows.map((r) => (
        <div key={r.id} className="dr">
          <Garment item={r} />
          <span className="grow"><b>{r.name}</b><small>{r.why}</small></span>
          {!still && <button type="button" className="chip" disabled={busy} aria-label={`${ACTS[r.act]}: ${r.name}`}
            onClick={() => act({ action: r.act, item_id: r.id })}>{ACTS[r.act]}</button>}
        </div>
      ))}
    </section>
  )
}

function Silent({ data }) {
  const at = data?.generated_at && readAt(data.generated_at)
  const need = data?.attention?.length > 0
  const said = !at ? 'Вещи на месте, просто их пока не видно.'
    : data.look ? `Образ${need ? ' и «Просит внимания»' : ''} на ${at}, поменять пока нельзя.`
      : `Образа на сегодня пока нет${need ? `, «Просит внимания» на ${at}` : ''}.`
  return (
    <section className="glass card" role="status">
      <p>Ателье сейчас не отвечает. {said}</p>
      <div className="btns">
        <button type="button" className="btn" onClick={() => load(PATH)}>Попробовать ещё раз</button>
        {data?.url && <a className="btn go" href={data.url}>Открыть ателье</a>}
      </div>
    </section>
  )
}

export default function Atelier() {
  const { data, error } = useData(PATH)
  useKeptFresh(PATH, 5 * 60 * 1000)
  const [busy, setBusy] = useState(false)
  const act = async (body) => {
    setBusy(true)
    try {
      const now = await apiPost(`${PATH}/act`, body, { quiet: true })       // the answer is the whole section
      patch(PATH, () => now)
    } catch (e) {
      notify(e.status === 409 ? 'Образ уже поменялся. Посмотри, он ли это, и нажми ещё раз' : 'Ателье не ответило. Посмотри, записалось ли')
      load(PATH)
    } finally { setBusy(false) }
  }
  if (!data && !error) return <Skeleton />
  const still = !data?.available
  return (
    <div className="at">
      {still ? <Silent data={data} /> : <a className="btn go at-open" href={data.url}>Открыть ателье</a>}
      <div className="at-two">
        {data?.look && <Look look={data.look} busy={busy} act={act} url={data.url} still={still} />}
        <div className="at-side">
          <ModuleSteps />
          {data?.attention?.length > 0 && <Attention rows={data.attention} busy={busy} act={act} still={still} />}
        </div>
      </div>
    </div>
  )
}
