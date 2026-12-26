// The Atelier inside Nexus: what to wear, the care of the day, what asks for attention, the wardrobe. Every record lives in
// the Atelier: this screen reads it and passes the taps on, it keeps nothing of its own.
import { useMemo, useState } from 'react'
import { useData } from '../data/store.js'
import ModuleSteps from '../shell/ModuleSteps.jsx'
import { Skeleton } from '../ui/primitives.jsx'
import Garment from './Garment.jsx'
import './atelier.css'

const GROUPS = [['', 'Всё'], ['clothing', 'Одежда'], ['shoes', 'Обувь'], ['accessory', 'Аксессуары'], ['jewelry', 'Украшения'], ['care', 'Уход']]
const CARE = ['care', 'hygiene', 'perfume']
const inGroup = (i, g) => !g || (g === 'care' ? CARE.includes(i.type) : i.type === g)

function Look({ look, occasions }) {
  const [occasion, setOccasion] = useState('')
  const [worn, setWorn] = useState(false)
  const [first, ...rest] = look.lines
  return (
    <section className="glass card at-look" aria-label="Что надеть">
      <div className="top"><h2>Что надеть</h2><small>{look.why}</small></div>
      <div className="at-chips" role="group" aria-label="Куда">
        {occasions.map((o) => <button type="button" key={o} className="chip" aria-pressed={o === occasion} onClick={() => setOccasion(o === occasion ? '' : o)}>{o}</button>)}
      </div>
      <div className="at-board">
        {[first, ...rest].map((l) => (
          <button type="button" key={l.id} className="at-cell" aria-label={l.name}>
            <Garment item={l} /><b>{l.name}</b>{l.instead && <small>вместо: {l.instead}</small>}
          </button>
        ))}
      </div>
      <div className="btns">
        <button type="button" className="btn go" disabled={worn} onClick={() => setWorn(true)}>{worn ? 'Записала' : 'Надела'}</button>
        <button type="button" className="btn">Другой</button>
      </div>
    </section>
  )
}

function Attention({ rows }) {
  return (
    <section className="glass card at-need" aria-label="Просит внимания">
      <div className="top"><h2>Просит внимания</h2></div>
      {rows.map((r) => (
        <div key={r.id} className="dr">
          <Garment item={r} />
          <span className="grow"><b>{r.name}</b><small>{r.why}</small></span>
          <button type="button" className="chip">{r.act}</button>
        </div>
      ))}
    </section>
  )
}

function Wardrobe({ items, total, url }) {
  const [group, setGroup] = useState('')
  const [q, setQ] = useState('')
  const shown = useMemo(() => items.filter((i) => inGroup(i, group) && i.name.toLowerCase().includes(q.trim().toLowerCase())), [items, group, q])
  return (
    <section className="glass card at-all" aria-label="Гардероб">
      <div className="top"><h2>Гардероб</h2><small>{total} вещей</small></div>
      <div className="at-tools">
        <div className="at-chips" role="group" aria-label="Что показать">
          {GROUPS.map(([k, t]) => <button type="button" key={k} className="chip" aria-pressed={k === group} onClick={() => setGroup(k)}>{t}</button>)}
        </div>
        <input type="search" aria-label="Найти вещь" placeholder="Найти вещь" value={q} onChange={(e) => setQ(e.target.value)} />
      </div>
      <div className="at-grid">
        {shown.map((i) => (
          <button type="button" key={i.id} className="at-cell" aria-label={i.name}>
            <Garment item={i} /><b>{i.name}</b>{i.mark && <small>{i.mark}</small>}
          </button>
        ))}
      </div>
      {!shown.length && <p>Такой вещи нет.</p>}
      <a className="at-full" href={url}>Образы, мерки и план гардероба в Ателье</a>
    </section>
  )
}

export default function Atelier() {
  const { data } = useData('/api/shell/atelier')
  if (!data) return <Skeleton />
  return (
    <div className="at">
      <div className="at-two">
        {data.look && <Look look={data.look} occasions={data.occasions} />}
        <div className="at-side">
          <ModuleSteps />
          {data.attention?.length > 0 && <Attention rows={data.attention} />}
        </div>
      </div>
      {data.items && <Wardrobe items={data.items} total={data.total} url={data.url} />}
    </div>
  )
}
