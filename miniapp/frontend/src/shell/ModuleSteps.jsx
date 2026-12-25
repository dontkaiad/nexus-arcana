// The steps the modules have for today (ADR-0063): a card under the tasks. One view for every module; a module that is
// silent shows its last known steps, and a tick waits in the queue. The part of the day that is now stands open.
import { useEffect, useRef, useState } from 'react'
import { apiPost } from '../api'
import { load, patch, useData, useKeptFresh } from '../data/store'
import { notify } from '../data/notice'
import { outboxList } from '../outbox'
import { ownerOffset } from '../sky/ownerClock.js'
import { Check } from './Plan.jsx'
import { partRows, timeAt, withPending } from './moduleSteps.js'

const PATH = '/api/today/modules'
const AGAIN = 500                       // a double press is one press

export default function ModuleSteps({ queued }) {
  const { data } = useData(PATH)
  useKeptFresh(PATH, 5 * 60 * 1000)
  useEffect(() => { load(PATH) }, [queued])        // the queue has moved: ask what the module holds now
  const [open, setOpen] = useState({})
  const pressed = useRef(new Map())
  const [, redraw] = useState(0)

  const toggle = async (module, item, step) => {
    const lane = `${module}|${item.id}|${step.id}`
    if (performance.now() - (pressed.current.get(lane) ?? -AGAIN) < AGAIN) return
    pressed.current.set(lane, performance.now())
    const done = !step.done
    const back = patch(PATH, (d) => ({ ...d, modules: d.modules.map((m) => (m.module !== module ? m : { ...m,
      items: m.items.map((i) => (i.id !== item.id ? i : { ...i,
        steps: i.steps.map((s) => (s.id === step.id ? { ...s, done } : s)) })) })) }))
    try {
      await apiPost(`${PATH}/${module}/act`,
        { item_id: item.id, step_id: step.id, action: done ? 'done' : 'undo', day: data.day, key: crypto.randomUUID() })
    } catch (e) {
      if (e.queued) redraw((n) => n + 1)
      else { back(); notify('Отметка не записалась') }
    }
  }

  return (data?.modules || []).map((m) => {
    const rows = partRows(withPending(m.items, m.module, data.day, outboxList()))
    return (
      <section key={m.module} className="glass card module-steps" aria-label={m.title}>
        <div className="top">
          <h2>{m.title}</h2>
          {m.url && <a href={m.url}>{m.link_title}</a>}
        </div>
        {!m.available && (
          <p className="empty">
            {m.generated_at ? `${m.link_title} не отвечает, это на ${timeAt(m.generated_at, ownerOffset())}` : `${m.link_title} не отвечает`}
          </p>
        )}
        {rows.map((row) => {
          const key = `${m.module}|${row.part}`
          const shown = open[key] ?? row.part === data.part
          return (
            <div key={row.part} className="item">
              <div className="dr">
                <button type="button" className="grow" aria-expanded={shown} onClick={() => setOpen((o) => ({ ...o, [key]: !shown }))}>
                  <b>{row.title} · {row.note}</b>
                </button>
              </div>
              {shown && row.items.map((item) => (
                <div key={item.id} className="subs">
                  <small>{item.title}</small>
                  {item.steps.map((step) => (
                    <div key={step.id} className={`dr${step.done ? ' done' : ''}`}>
                      <Check done={step.done} label={step.title} onClick={() => toggle(m.module, item, step)} />
                      <button type="button" className="grow" onClick={() => toggle(m.module, item, step)}>
                        <b>{step.title}</b>
                        {step.situational && <small>по ситуации: не пропуск, если не было повода</small>}
                      </button>
                    </div>
                  ))}
                </div>
              ))}
            </div>
          )
        })}
      </section>
    )
  })
}
