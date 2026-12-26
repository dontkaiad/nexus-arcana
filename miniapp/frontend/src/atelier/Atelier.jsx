// The Atelier inside Nexus: what to wear, the care of the day, what asks for attention, the wardrobe. Every record lives in
// the Atelier: this screen reads it and passes the taps on, it keeps nothing of its own. The look of the day is chosen there
// too, so both screens show the same one.
import { useMemo, useState } from 'react'
import { apiPost } from '../api'
import { notify } from '../data/notice.js'
import { load, patch, useData, useKeptFresh } from '../data/store.js'
import ModuleSteps from '../shell/ModuleSteps.jsx'
import { Skeleton } from '../ui/primitives.jsx'
import Garment from './Garment.jsx'
import './atelier.css'

const PATH = '/api/shell/atelier'
const GROUPS = [['', 'Всё'], ['clothing', 'Одежда'], ['shoes', 'Обувь'], ['accessory', 'Аксессуары'], ['jewelry', 'Украшения'], ['care', 'Уход']]
const CARE = ['care', 'hygiene', 'perfume']
const inGroup = (i, g) => !g || (g === 'care' ? CARE.includes(i.type) : i.type === g)
const fold = (s) => s.toLowerCase().replaceAll('ё', 'е')
const ACTS = { bought: 'Купила', back: 'Забрала' }
const FIRST = 12                        // the rest is a tap away: two hundred things at once are a wall
const things = (n) => `${n} ${n % 10 === 1 && n % 100 !== 11 ? 'вещь' : [2, 3, 4].includes(n % 10) && ![12, 13, 14].includes(n % 100) ? 'вещи' : 'вещей'}`
const degrees = (t) => `${t > 0 ? '+' : t < 0 ? '−' : ''}${Math.abs(t)}°`

function Line({ line, busy, act }) {
  const thing = line.thing || { name: line.text || 'вещь из образа' }
  const more = line.missing ? 'сейчас нет' : line.instead ? `вместо: ${line.instead}` : line.added ? 'по погоде' : ''
  const body = <>{line.thing ? <Garment item={thing} /> : <span className="at-pic at-words" aria-hidden="true" />}<b>{thing.name}</b>{more && <small>{more}</small>}</>
  const cls = `at-cell${line.missing ? ' gone' : ''}`
  if (line.options < 2) return <div className={cls}>{body}</div>
  return (
    <button type="button" className={cls} disabled={busy} aria-label={`Поменять: ${thing.name}`} onClick={() => act({ action: 'swap', key: line.key })}>
      {body}<i className="at-swap" aria-hidden="true">⇄</i>
    </button>
  )
}

function Look({ look, busy, act, url }) {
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
      <div className="at-chips" role="group" aria-label="Куда">
        {look.occasions.map((o) => (
          <button type="button" key={o} className="chip" aria-pressed={o === look.scenario} disabled={busy}
            onClick={() => act({ action: 'occasion', scenario: o === look.scenario ? '' : o })}>{o}</button>
        ))}
      </div>
      {look.look && <h3 className="at-title">{look.look.title}</h3>}
      {look.weather_changed && <p>Погода с утра сменилась. «Другой» подберёт заново.</p>}
      {look.note && <p>{look.note}</p>}
      {look.look && <>
        <div className="at-board">{look.lines.map((l) => <Line key={l.key} line={l} busy={busy} act={act} />)}</div>
        <div className="btns">
          <button type="button" className="btn go" disabled={busy || look.worn || !look.shown.length}
            onClick={() => act({ action: 'wear', look_id: look.look.id, shown: look.shown })}>{look.worn ? 'Записала' : 'Надела'}</button>
          <button type="button" className="btn" disabled={busy} onClick={() => act({ action: 'other' })}>Другой</button>
        </div>
      </>}
    </section>
  )
}

function Attention({ rows, busy, act }) {
  return (
    <section className="glass card at-need" aria-label="Просит внимания">
      <div className="top"><h2>Просит внимания</h2></div>
      {rows.map((r) => (
        <div key={r.id} className="dr">
          <Garment item={r} />
          <span className="grow"><b>{r.name}</b><small>{r.why}</small></span>
          <button type="button" className="chip" disabled={busy} aria-label={`${ACTS[r.act]}: ${r.name}`}
            onClick={() => act({ action: r.act, item_id: r.id })}>{ACTS[r.act]}</button>
        </div>
      ))}
    </section>
  )
}

function Wardrobe({ items, total, url }) {
  const [group, setGroup] = useState('')
  const [q, setQ] = useState('')
  const [all, setAll] = useState(false)
  const found = useMemo(() => items.filter((i) => inGroup(i, group) && fold(i.name).includes(fold(q.trim()))), [items, group, q])
  const shown = all || q.trim() ? found : found.slice(0, FIRST)
  return (
    <section className="glass card at-all" aria-label="Гардероб">
      <div className="top"><h2>Гардероб</h2><small>{things(total)}</small></div>
      <div className="at-tools">
        <div className="at-chips" role="group" aria-label="Что показать">
          {GROUPS.map(([k, t]) => <button type="button" key={k} className="chip" aria-pressed={k === group} onClick={() => setGroup(k)}>{t}</button>)}
        </div>
        <input type="search" aria-label="Найти вещь" placeholder="Найти вещь" value={q} onChange={(e) => setQ(e.target.value)} />
      </div>
      <div className="at-grid">
        {shown.map((i) => <div key={i.id} className="at-cell"><Garment item={i} /><b>{i.name}</b>{i.mark && <small>{i.mark}</small>}</div>)}
      </div>
      {shown.length < found.length && <button type="button" className="btn at-more" onClick={() => setAll(true)}>Показать все {found.length}</button>}
      {!found.length && <p>Такой вещи нет.</p>}
      <a className="at-full" href={url}>Добавить вещь, образы, мерки и план в Ателье</a>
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
  if (!data?.available) {
    return (
      <div className="at">
        <section className="glass card" role="status">
          <p>Ателье сейчас не отвечает. Вещи на месте, просто их пока не видно.</p>
          <button type="button" className="btn" onClick={() => load(PATH)}>Попробовать ещё раз</button>
        </section>
        <ModuleSteps />
      </div>
    )
  }
  return (
    <div className="at">
      <div className="at-two">
        {data.look && <Look look={data.look} busy={busy} act={act} url={data.url} />}
        <div className="at-side">
          <ModuleSteps />
          {data.attention.length > 0 && <Attention rows={data.attention} busy={busy} act={act} />}
        </div>
      </div>
      <Wardrobe items={data.items} total={data.total} url={data.url} />
    </div>
  )
}
