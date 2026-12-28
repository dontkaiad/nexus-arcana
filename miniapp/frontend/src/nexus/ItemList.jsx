// «Покупки» and «Инвентарь»: categories as chips on top, one card of rows grouped under a category header, the tick on the left.
// A press on a name edits it in place; the arrow opens the thing (on the computer beside the list, on the phone as a sheet).
import { useState } from 'react'
import { SaveMark } from '../shell/SaveMark.jsx'
import { formatRub } from '../adapters'
import { groupByCat } from '../helpers.js'
import { catName } from '../shell/logic.js'
import { categoryIcon } from './categoryIcons.js'
import { Check } from '../shell/Plan.jsx'

const ALL = 'Всё'
const NONE = 'Без категории'
const section = (x) => catName(x.catFull) || ''
const URGENT = { '🔴': 'срочно', '🟡': 'важно' }

// what stands under the name: where it lies or what it costs, then the rest
function about(x, kind) {
  const parts = kind === 'inv'
    ? [x.location, x.exp && `до ${x.exp}`, x.note]
    : [URGENT[(x.priority || '').split(' ')[0]], x.pricePlan && `${formatRub(x.pricePlan)}₽`,
      x.done && x.price && x.price !== x.pricePlan && `факт ${formatRub(x.price)}₽`, x.source, x.note]
  return parts.filter(Boolean).join(' · ')
}

// a press on the name edits it where it stands; the rest of the thing opens by the arrow or the line under the name
function Row({ x, kind, mark, selected, onToggle, onOpen, onRename }) {
  const [draft, setDraft] = useState(null)
  const name = x.name
  const amount = x.qty != null && (kind === 'inv' || x.qty !== 1) ? `, ${x.qty} шт` : ''
  const sub = about(x, kind)
  const done = () => {
    const next = draft.trim()
    setDraft(null)
    if (next && next !== name) onRename(x, next)
  }
  return (
    <div className="item">
      <div className={`dr${x.done ? ' done' : ''}${selected === x.id ? ' sel' : ''}`}>
        {kind === 'buy' && <Check done={x.done} disabled={x.done} label={x.name} onClick={() => onToggle(x)} />}
        <div className="grow">
          {draft === null
            ? <button type="button" className="name" aria-label={`Переименовать: ${name}`} onClick={() => setDraft(name)}><b>{name}{amount}</b></button>
            : <input className="rename" autoFocus aria-label="Название" value={draft} onChange={(e) => setDraft(e.target.value)} onBlur={done}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') e.currentTarget.blur()
                  if (e.key === 'Escape') { e.stopPropagation(); setDraft(null) }
                }} />}
          {sub && <button type="button" className="sub" onClick={() => onOpen(x)}><small>{sub}</small></button>}
          <SaveMark row={mark} />
        </div>
        <button type="button" className="open" aria-label={`Открыть: ${name}`} onClick={() => onOpen(x)}>›</button>
      </div>
    </div>
  )
}

// a thing that lives in the Atelier: it is looked at here and changed there; one to be bought is ticked off here too
function Guest({ x, onBuy }) {
  const text = <><b>{x.name}</b>{x.about && <small>{x.about}</small>}</>
  return (
    <div className="item">
      <div className="dr">{onBuy && <Check done={false} label={x.name} onClick={() => onBuy(x)} />}{x.link
        ? <a className="grow guest" href={x.link} target="_blank" rel="noreferrer" aria-label={`Открыть в Ателье: ${x.name}`}>{text}</a>
        : <div className="grow guest">{text}</div>}</div>
    </div>
  )
}

const FEW = 4                  // of a shelf of the Atelier among all the rest: a wardrobe would bury the cables

// the icon of a category stands once, over its things
function Group({ name, things, row, folded }) {
  const [all, setAll] = useState(false)
  const few = folded && !all && things.length > FEW + 1
  const Mark = categoryIcon(name)
  return (
    <div role="group" aria-label={name || NONE}>
      <h3 className="cat-head"><Mark weight="duotone" aria-hidden="true" /><span>{name || NONE}</span><small>{things.length}</small></h3>
      <div className="rows">{(few ? things.slice(0, FEW) : things).map(row)}</div>
      {few && <button type="button" className="chip more" onClick={() => setAll(true)}>Ещё {things.length - FEW}</button>}
    </div>
  )
}

export function ItemList({ items, kind, pending, selected, onToggle, onOpen, onRename, onBuy }) {
  const [picked, setPicked] = useState(ALL)
  const [showDone, setShowDone] = useState(false)
  const names = [...new Set(groupByCat(items).flatMap(([, g]) => g).map(section).filter(Boolean))]
  const chip = names.includes(picked) ? picked : ALL
  const shown = groupByCat(items.filter((x) => chip === ALL || section(x) === chip)).flatMap(([, g]) => g)
  const open = shown.filter((x) => !x.done)
  const done = shown.filter((x) => x.done)
  // a thing just ticked off leaves for the folded section: its mark waits there, a failed one is back among the open
  const row = (x) => x.link !== undefined ? <Guest key={x.id} x={x} onBuy={onBuy} /> : <Row key={x.id} x={x} kind={kind} mark={pending?.get(x.id)} selected={selected} onToggle={onToggle} onOpen={onOpen} onRename={onRename} />
  const groups = [...new Set(open.map(section))].map((n) => [n, open.filter((x) => section(x) === n)])
  return (
    <div className="itemlist">
      {names.length > 0 && (
        <div className="chips tabrow" role="group" aria-label="Категории">
          {[ALL, ...names].map((n) => <button key={n} type="button" className="chip" aria-pressed={n === chip} onClick={() => setPicked(n)}>{n}</button>)}
        </div>
      )}
      <section className="glass card">
        {open.length > 0 && <div className="groups">{groups.map(([n, things]) => <Group key={`${n}${chip}`} name={n} things={things} row={row} folded={chip === ALL && things.every((x) => x.link !== undefined)} />)}</div>}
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
