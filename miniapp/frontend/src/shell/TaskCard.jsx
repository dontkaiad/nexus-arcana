// A thing of the day, edited by tiles: day, time, section, priority. A press is saved at once; the rest lives under «Ещё».
import { useUndone } from '../data/undo.js'
import { useState, useRef } from 'react'
import { useApi } from '../hooks/useApi'
import { adaptLists } from '../adapters'
import { act } from '../data/act.js'
import { TaskSheet } from '../nexus/TaskSheet.jsx'
import { WorkSheet } from '../arcana/WorkSheet.jsx'
import { Subtasks } from './Plan.jsx'
import { normPrio } from '../helpers.js'
import { catName, dayChoices, timeChoices } from './logic.js'

const PRIOS = [['🔴', 'Срочно'], ['🟡', 'Важно'], ['⚪', 'Потом']]

// `onClear` — a press on the chosen tile takes the choice back
function Row({ label, options, value, onPick, onClear }) {
  return (
    <div className="pick" role="group" aria-label={label}>
      <small>{label}</small>
      <div>
        {options.map(([v, text]) => (
          <button key={v} type="button" className="chip" aria-pressed={v === value} onClick={() => (v !== value ? onPick(v) : onClear?.())}>{text}</button>
        ))}
      </div>
    </div>
  )
}

// what the card starts from: the plan's row knows most, the list that opened it the rest
function start(type, payload, item) {
  const x = { ...payload, ...item }
  if (type === 'work' && x.payload) {
    const w = x.payload
    return { id: w.id, title: w.title, date: String(w.deadline || '').slice(0, 10), time: String(w.deadline || '').slice(11, 16), cat: w.category || '', prio: normPrio(w.priority), subtasks: (w.subtasks || []).map((s) => ({ id: s.id, title: s.name, done: s.done })), repeat: '', sheet: w }
  }
  return {
    id: x.id, title: x.title, date: x.date || '', time: x.time || '', cat: x.cat || '', prio: normPrio(x.prio), repeat: x.repeat || x.rpt || '', remind: !!x.remind,
    status: x.status || (x.done ? 'done' : 'not_started'), subtasks: x.subtasks || null,
    sheet: { id: x.id, title: x.title, category: x.cat, priority: x.prio, deadline: x.date, subtasks: [] },
  }
}

export function TaskCard({ s, type, payload, item, today, planTimes, dayPath, onClose, onClosed }) {
  const base = start(type, payload, item)
  const [changed, setChanged] = useState({})
  const [more, setMore] = useState(false)
  const [ticked, setTicked] = useState([])
  // what the card showed before each action made in it: «Отменить» goes one step back, not to how it was opened.
  // An action made elsewhere leaves the card's starting point unknown, so the card closes.
  const before = useRef({})
  useUndone((token) => {
    const step = before.current[token]
    if (!step) return onClose()
    if (step.changed) setChanged(step.changed)
    if (step.ticked) setTicked((t) => t.filter((id) => id !== step.ticked))
  })
  const task = { ...base, ...changed }
  const isWork = type === 'work'
  const closed = task.status === 'done' || task.status === 'cancelled'

  const { data: cats } = useApi(`/api/categories?type=${isWork ? 'work' : 'task'}`)
  // a task opened from a list brings no subtasks: its checklist carries its name
  const { data: checklist } = useApi(!isWork && !base.subtasks && base.title ? `/api/lists?type=check&group=${encodeURIComponent(base.title)}` : null)
  const subtasks = (base.subtasks || (checklist ? adaptLists(checklist).map((c) => ({ id: c.id, title: c.name, done: c.done })) : []))
    .map((x) => (ticked.includes(x.id) ? { ...x, done: true } : x))

  const save = async (fields) => {
    const next = { ...task, ...fields }
    const earlier = changed
    setChanged((c) => ({ ...c, ...fields }))
    const body = {}
    if ('cat' in fields) body.cat = fields.cat
    if ('prio' in fields) body.prio = fields.prio
    if (fields.date === '') {
      body.no_date = true
    } else if (fields.time === '') {
      body.no_time = true
    } else if ('date' in fields || 'time' in fields) {
      body.date = next.date || today
      if (next.time) body.deadline_time = next.time
      // a task with a reminder is reminded at its new moment, if that moment is still ahead
      if (!isWork && next.remind && next.time && new Date(`${body.date}T${next.time}`) > new Date()) {
        Object.assign(body, { time: next.time, reminder_date: body.date })
      }
    }
    const row = { ...('cat' in fields ? { cat: fields.cat, section: catName(fields.cat) } : {}), ...fields }
    const saved = await act(`${isWork ? '/api/arcana/works' : '/api/tasks'}/${task.id}/edit`, body, [[dayPath, (d) => ({
      ...d,
      plan: d.plan.map((x) => (x.id === task.id ? { ...x, ...row, date: x.date } : x))
        .filter((x) => x.id !== task.id || !('date' in fields) || fields.date === today)
        .sort((a, b) => (a.time || '99').localeCompare(b.time || '99')),
    })]])
    if (saved?.undo) before.current[saved.undo] = { changed: earlier }
    if (!saved) setChanged((c) => Object.fromEntries(Object.entries(c).filter(([k]) => !(k in fields))))
  }

  const sheet = isWork
    ? <WorkSheet s={s} work={{ ...base.sheet, subtasks: [] }} onClose={onClose} />
    : <TaskSheet s={s} hideChecklist onClose={onClose} onClosed={onClosed} task={{ ...task, rpt: task.repeat }} />
  if (closed) return sheet

  const offered = cats?.categories || []
  // the chosen one and up to four of the most used stand in the row, the rest under «Ещё»
  const front = [...new Set([task.cat, ...(cats?.frequent || offered).slice(0, 4)].filter(Boolean))]
  const categories = front.map((c) => [c, catName(c)])
  const others = offered.filter((c) => !front.includes(c)).map((c) => [c, catName(c)])
  return (
    <div className="task-card">
      <Row label="День" options={task.repeat ? dayChoices(today) : [...dayChoices(today), ['', 'Без даты']]} value={task.date}
        onPick={(date) => save(date ? { date } : { date: '', time: '' })} />
      {task.repeat
        ? <p><small>Повторяется, время меняется в «Ещё»</small></p>
        : <Row label="Время" options={timeChoices(planTimes, task.time).map((t) => [t, t])} value={task.time} onPick={(time) => save({ time })} onClear={() => task.date && save({ time: '' })} />}
      {categories.length > 0 && <Row label="Раздел" options={categories} value={task.cat} onPick={(cat) => save({ cat })} />}
      <Row label="Приоритет" options={PRIOS} value={task.prio} onPick={(prio) => save({ prio })} />
      {subtasks.length > 0 && (
        <div className="pick">
          <small>Подзадачи</small>
          <Subtasks items={subtasks} onToggle={async (sub) => {
            setTicked((t) => [...t, sub.id])
            const saved = await act(`/api/lists/${sub.id}/done`)
            if (saved?.undo) before.current[saved.undo] = { ticked: sub.id }
            if (!saved) setTicked((t) => t.filter((id) => id !== sub.id))
          }} />
        </div>
      )}
      <button type="button" className="chip more" aria-expanded={more} onClick={() => setMore(!more)}>Ещё</button>
      {more && others.length > 0 && <Row label="Другие разделы" options={others} value={task.cat} onPick={(cat) => save({ cat })} />}
      {more && sheet}
    </div>
  )
}
