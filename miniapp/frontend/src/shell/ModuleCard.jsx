// A card of a module in the plan, opened: its steps, ticked here and written there, and its hour for today. What the steps are,
// on which days and how long is changed in the module.
import { Check, From } from './Plan.jsx'
import { timeChoices } from './logic.js'
import { TODAY_PATH, move, tick } from './moduleActs.js'
import { dayCards, weekCards } from './moduleSteps.js'
import { useData } from '../data/store.js'
import { outboxList } from '../outbox.js'

// `opened` is the card as it was pressed; what it is now comes from where it stands: the day, or the week it was opened from
export function ModuleCard({ opened, today, planTimes }) {
  const { data: day } = useData(TODAY_PATH, false)
  const { data: week } = useData(opened.weekPath || null, false)
  const queue = outboxList()
  const inWeek = week && Object.values(weekCards(week, queue)).flat()
  const card = [...dayCards(day, today, queue), ...(inWeek || [])].find((c) => c.id === opened.id && c.day === opened.day) || opened
  const also = opened.weekPath ? [opened.weekPath] : []
  const open = card.day <= today                       // a day ahead is only looked at
  const press = (item, step) => open && tick(card, [{ item, step }], !step.done, also)
  return (
    <div className="task-card module-card">
      <p><From card={card} /> <small>{card.before ? 'за вчерашний вечер, открыто до 04:00' : !open ? 'Отметить можно в сам день' : ''}</small></p>
      {card.items.map((item) => (
        <div key={item.id} className="pick">
          {card.items.length > 1 && <small>{item.title}</small>}
          <div className="subs">
            {item.steps.map((step) => (
              <div key={step.id} className={`dr${step.done ? ' done' : ''}`}>
                <Check done={step.done} disabled={!open} label={step.title} onClick={() => press(item, step)} />
                <button type="button" className="grow" disabled={!open} onClick={() => press(item, step)}>
                  <b>{step.title}</b>{step.situational && <small>по ситуации</small>}
                </button>
              </div>
            ))}
          </div>
        </div>
      ))}
      {card.day === today && (
        <div className="pick" role="group" aria-label="Время">
          <small>Время, только на сегодня</small>
          <div>
            {[...new Set([card.usual, ...timeChoices(planTimes, card.time)])].map((t) => (
              <button key={t} type="button" className="chip" aria-pressed={t === card.time} onClick={() => t !== card.time && move(card, t === card.usual ? null : t)}>{t}</button>
            ))}
          </div>
        </div>
      )}
      {card.url && <a className="chip more" href={card.url}>Поменять шаги в ателье</a>}
    </div>
  )
}
