// «План»: today's things by time. On the phone subtasks unfold in place; on the computer a press opens the thing on the left.
import { useState } from 'react'

export function Check({ done, onClick, label, disabled }) {
  return (
    <button type="button" className="ck" aria-pressed={done} aria-label={label} disabled={disabled} onClick={onClick}><i /></button>
  )
}

const count = (subtasks) => `${subtasks.filter((s) => s.done).length} из ${subtasks.length}`

export function Subtasks({ items, onToggle }) {
  return (
    <div className="subs">
      {items.map((s) => (
        <div key={s.id} className={`dr${s.done ? ' done' : ''}`}>
          <Check done={s.done} disabled={s.done} label={s.title} onClick={() => onToggle(s)} />
          <div className="grow"><b>{s.title}</b></div>
        </div>
      ))}
    </div>
  )
}

export function Plan({ title, items, wide, selected, onToggle, onSubtask, onOpen }) {
  const [unfolded, setUnfolded] = useState({})
  const done = items.filter((x) => x.done).length
  return (
    <section className="glass card plan" aria-label={title}>
      <div className="top"><h2>{title}</h2><small>{done} из {items.length}</small></div>
      {items.map((x) => {
        const subs = x.subtasks || []
        const fold = !wide && subs.length > 0
        const check = <Check done={x.done} disabled={x.done && (x.source === 'work' || !!x.repeat)} label={x.title} onClick={() => onToggle(x)} />
        const name = (
          <button type="button" className="grow" aria-expanded={fold ? !!unfolded[x.id] : undefined}
            onClick={() => (fold ? setUnfolded((u) => ({ ...u, [x.id]: !u[x.id] })) : onOpen(x))}>
            <b>{x.title}</b>
            <small>{x.section}{subs.length ? `, ${count(subs)}` : ''}</small>
          </button>
        )
        return (
          <div key={x.id} className="item">
            <div className={`dr${x.done ? ' done' : ''}${selected === x.id ? ' sel' : ''}`}>
              {wide && check}
              {wide ? <time>{x.time}</time> : <button type="button" className="when" onClick={() => onOpen(x)} aria-label={`Открыть: ${x.title}`}><time>{x.time}</time></button>}
              {name}
              {!wide && check}
            </div>
            {fold && unfolded[x.id] && <Subtasks items={subs} onToggle={onSubtask} />}
          </div>
        )
      })}
    </section>
  )
}
