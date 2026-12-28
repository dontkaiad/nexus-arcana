// The tick of a thing and the list of its subtasks. The day itself is DayGrid.jsx.
import { normPrio } from '../helpers.js'

export function Check({ done, onClick, label, disabled }) {
  return (
    <button type="button" className="ck" aria-pressed={done} aria-label={label} disabled={disabled} onClick={onClick}><i /></button>
  )
}

// where a card comes from, when it is not a task of Nexus
// The colour of a card is its category, so how much it presses is said by other means: «срочно» has a red mark, «потом» is paler,
// «важно» is what most things are and has nothing.
export const press = (x) => (normPrio(x.prio) === '⚪' ? ' later' : '')
export const Hot = ({ card }) => normPrio(card.prio) === '🔴' && <i className="hot-mark" role="img" aria-label="Срочно" title="Срочно">!</i>
export const From = ({ card }) => card.source === 'module' && <i className="from">{card.from.toLowerCase()}</i>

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
