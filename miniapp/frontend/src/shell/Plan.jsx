// The tick of a thing and the list of its subtasks. The day itself is DayGrid.jsx.

export function Check({ done, onClick, label, disabled }) {
  return (
    <button type="button" className="ck" aria-pressed={done} aria-label={label} disabled={disabled} onClick={onClick}><i /></button>
  )
}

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
