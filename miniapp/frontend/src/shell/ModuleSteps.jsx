// The steps the modules have for today (ADR-0063): a card under the tasks. One view for every module; a module that is
// silent shows its last known steps, and a tick waits in the queue. The part of the day that is now stands open,
// unless `folded`.
import { useEffect, useRef, useState } from 'react'
import { load, useData, useKeptFresh } from '../data/store'
import { outboxList } from '../outbox'
import { ownerOffset } from '../sky/ownerClock.js'
import { TODAY_PATH as PATH, tick } from './moduleActs.js'
import { Check } from './Plan.jsx'
import { partRows, timeAt, withPending } from './moduleSteps.js'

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
    await tick({ module, day: data.day }, [{ item, step }], !step.done)
    redraw((n) => n + 1)                  // a tick may wait in the queue
  }

  return (data?.modules || []).map((m) => {
    const rows = partRows(withPending(m.items, m.module, data.day, outboxList()))
    const shown = open[m.module] ?? data.part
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
        <div className="parts">
          {rows.map((row) => (
            <button key={row.part} type="button" aria-expanded={shown === row.part} aria-label={`${row.title} · ${row.note}`}
              onClick={() => setOpen((o) => ({ ...o, [m.module]: shown === row.part ? '' : row.part }))}>
              <b>{row.title}</b><small>{row.note}</small>
            </button>
          ))}
        </div>
        {rows.filter((row) => row.part === shown).flatMap((row) => row.items).map((item) => (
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
      </section>
    )
  })
}
