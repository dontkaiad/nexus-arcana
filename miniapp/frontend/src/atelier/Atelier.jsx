// The Atelier inside Nexus: what to wear and the care of the day, and over them, only when there is one, what is in repair.
// What runs out stands among the purchases. The things themselves are looked at in the Atelier, one button away, beside the
// title. Every record lives there: this screen reads it and passes the taps on. The look of the day is chosen there too, so
// both screens show the same one. When the Atelier is silent the last answer is shown with its time, and there is nothing
// to press in it.
import { useState } from 'react'
import { createPortal } from 'react-dom'
import { apiPost } from '../api'
import { notify } from '../data/notice.js'
import { load, patch, useData, useKeptFresh } from '../data/store.js'
import ModuleSteps from '../shell/ModuleSteps.jsx'
import { readAt } from '../shell/readAt.js'
import { Skeleton } from '../ui/primitives.jsx'
import Garment from './Garment.jsx'
import './atelier.css'

const PATH = '/api/shell/atelier'
const inRepair = (data) => (data?.attention || []).filter((r) => r.act === 'back')      // what is to buy is in the purchases
const degrees = (t) => `${t > 0 ? '+' : t < 0 ? '−' : ''}${Math.abs(t)}°`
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

function Repair({ rows, busy, act, still }) {
  return (
    <section className="glass card at-repair" aria-label="В починке">
      <small>В починке</small>
      {rows.map((r) => (
        <span key={r.id} className="at-away">
          <Garment item={r} /><b>{r.name}</b>
          {!still && <button type="button" className="chip" disabled={busy} aria-label={`Забрала: ${r.name}`}
            onClick={() => act({ action: 'back', item_id: r.id })}>Забрала</button>}
        </span>
      ))}
    </section>
  )
}

function Silent({ data }) {
  const at = data?.generated_at && readAt(data.generated_at)
  const away = inRepair(data).length > 0
  const said = !at ? 'Вещи на месте, просто их пока не видно.'
    : data.look ? `Образ${away ? ' и «В починке»' : ''} на ${at}, поменять пока нельзя.`
      : `Образа на сегодня пока нет${away ? `, «В починке» на ${at}` : ''}.`
  return (
    <section className="glass card" role="status">
      <p>Ателье сейчас не отвечает. {said}</p>
      <div className="btns">
        <button type="button" className="btn" onClick={() => load(PATH)}>Попробовать ещё раз</button>
      </div>
    </section>
  )
}

// `titleSlot`: the place beside the title of the section, the way to the Atelier stands there and takes no row of its own
export default function Atelier({ titleSlot, wide }) {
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
  const away = inRepair(data)
  return (
    <div className="at">
      {data?.url && titleSlot && createPortal(<a className="chip at-open" href={data.url} aria-label="Открыть ателье">{wide ? 'Открыть ателье' : 'Открыть'}</a>, titleSlot)}
      {still && <Silent data={data} />}
      {away.length > 0 && <Repair rows={away} busy={busy} act={act} still={still} />}
      <div className="at-two">
        {data?.look && <Look look={data.look} busy={busy} act={act} url={data.url} still={still} />}
        <div className="at-side"><ModuleSteps /></div>
      </div>
    </div>
  )
}
