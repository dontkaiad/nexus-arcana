// «Покупки» and «Инвентарь» as in the design reference: categories as chips on top, one card of rows, the tick on the left,
// a press on a row opens the thing (on the computer beside the list, on the phone as a sheet).
import { useState } from 'react'
import { formatRub } from '../adapters'
import { groupByCat } from '../helpers.js'
import { plain } from '../shell/logic.js'
import { Check } from '../shell/Plan.jsx'

const ALL = 'Всё'
const section = (x) => plain(x.catFull) || ''
const URGENT = { '🔴': 'срочно', '🟡': 'важно' }

// what stands under the name: where it lies or what it costs, then the rest
function about(x, kind, chip) {
  const parts = kind === 'inv'
    ? [x.location, x.exp && `до ${x.exp}`, x.note]
    : [URGENT[(x.priority || '').split(' ')[0]], x.pricePlan && `${formatRub(x.pricePlan)}₽`,
      x.done && x.price && x.price !== x.pricePlan && `факт ${formatRub(x.price)}₽`, x.source, x.note]
  if (chip === ALL) parts.push(section(x))
  return parts.filter(Boolean).join(' · ')
}

function Row({ x, kind, chip, selected, onToggle, onOpen }) {
  const amount = x.qty != null && (kind === 'inv' || x.qty !== 1) ? `, ${x.qty} шт` : ''
  const sub = about(x, kind, chip)
  return (
    <div className="item">
      <div className={`dr${x.done ? ' done' : ''}${selected === x.id ? ' sel' : ''}`}>
        {kind === 'buy' && <Check done={x.done} disabled={x.done} label={x.name} onClick={() => onToggle(x)} />}
        <button type="button" className="grow" onClick={() => onOpen(x)}>
          <b>{x.name}{amount}</b>
          {sub && <small>{sub}</small>}
        </button>
      </div>
    </div>
  )
}

export function ItemList({ items, kind, selected, onToggle, onOpen }) {
  const [picked, setPicked] = useState(ALL)
  const [showDone, setShowDone] = useState(false)
  const names = [...new Set(groupByCat(items).flatMap(([, g]) => g).map(section).filter(Boolean))]
  const chip = names.includes(picked) ? picked : ALL
  const shown = groupByCat(items.filter((x) => chip === ALL || section(x) === chip)).flatMap(([, g]) => g)
  const open = shown.filter((x) => !x.done)
  const done = shown.filter((x) => x.done)
  const row = (x) => <Row key={x.id} x={x} kind={kind} chip={chip} selected={selected} onToggle={onToggle} onOpen={onOpen} />
  return (
    <div className="itemlist">
      {names.length > 0 && (
        <div className="chips tabrow" role="group" aria-label="Категории">
          {[ALL, ...names].map((n) => <button key={n} type="button" className="chip" aria-pressed={n === chip} onClick={() => setPicked(n)}>{n}</button>)}
        </div>
      )}
      <section className="glass card">
        {open.map(row)}
        {!open.length && <p className="empty">{kind === 'buy' ? 'Всё куплено' : 'Здесь пусто'}</p>}
        {done.length > 0 && (
          <>
            <button type="button" className="chip more" aria-expanded={showDone} onClick={() => setShowDone(!showDone)}>
              {kind === 'buy' ? 'Куплено' : 'Использовано'} ({done.length})
            </button>
            {showDone && done.map(row)}
          </>
        )}
      </section>
    </div>
  )
}
