// A thing of the day, edited by tiles: a press is saved at once. What is needed rarely (the name, an exact day and hour,
// the reminder, deleting) lives under the last button, which says what is there.
import { useUndone } from '../data/undo.js'
import { useEffect, useRef, useState } from 'react'
import { useOnce } from '../once.js'
import { useApi } from '../hooks/useApi'
import { adaptLists } from '../adapters'
import { act } from '../data/act.js'
import { load, refreshShown } from '../data/store.js'
import { Subtasks } from './Plan.jsx'
import { normPrio } from '../helpers.js'
import { catName, dayChoices, timeChoices } from './logic.js'
import { span } from './dayGrid.js'

const PRIOS = [['🔴', 'Срочно'], ['🟡', 'Важно'], ['⚪', 'Потом']]
const LENGTHS = [[15, '15 м'], [30, '30 м'], [60, '1 ч'], [90, '1,5 ч'], [120, '2 ч'], [180, '3 ч'], [240, '4 ч'], [360, '6 ч'], [480, '8 ч']]
const RINGS = [[0, 'Вовремя'], [15, 'За 15 минут'], [60, 'За час'], [null, 'Не напоминать']]

// `onClear` — a press on the chosen tile takes the choice back
// `rest`: what does not stand in the row at once opens in the same place, not somewhere below
function Row({ label, options, rest = [], value, onPick, onClear }) {
  const [all, setAll] = useState(false)
  return (
    <div className="pick" role="group" aria-label={label}>
      <small>{label}</small>
      <div>
        {(all ? [...options, ...rest] : options).map(([v, text]) => (
          <button key={String(v)} type="button" className="chip" aria-pressed={v === value} onClick={() => (v !== value ? onPick(v) : onClear?.())}>{text}</button>
        ))}
        {!all && rest.length > 0 && <button type="button" className="chip more" onClick={() => setAll(true)}>Ещё {rest.length}</button>}
      </div>
    </div>
  )
}

// what «Ещё» opened stands under the edge of the card, on the computer under the water too: it is brought up to be seen
const bringUp = (el) => el?.scrollIntoView({ block: 'start', behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' })

// a line that is saved when it is left or by Enter
function Name({ value, onSave }) {
  const [text, setText] = useState(value)
  useEffect(() => setText(value), [value])
  const leave = () => { const t = text.trim(); if (!t) setText(value); else if (t !== value) onSave(t) }
  return (
    <label className="pick"><small>Название</small>
      <input value={text} maxLength={300} onChange={(e) => setText(e.target.value)} onBlur={leave} onKeyDown={(e) => { if (e.key === 'Enter') e.currentTarget.blur() }} />
    </label>
  )
}

function Exact({ date, time, onSave }) {
  return (
    <div className="pick" role="group" aria-label="Точно"><small>Точный день и час</small>
      <div>
        <input type="date" aria-label="День" value={date || ''} onChange={(e) => e.target.value && onSave({ date: e.target.value })} />
        <input type="time" aria-label="Час" value={time || ''} disabled={!date} onChange={(e) => e.target.value && onSave({ time: e.target.value })} />
      </div>
    </div>
  )
}

// the points of a thing: ticked off here, written here one after another
function Points({ items, onToggle, onAdd }) {
  const [text, setText] = useState('')
  const put = useOnce(onAdd)
  const add = async (e) => {
    e.preventDefault()
    const title = text.trim()
    if (title && await put(title)) setText('')
  }
  return (
    <div className="pick points" role="group" aria-label="Подзадачи">
      <small>Подзадачи{items.length > 0 && `, ${items.filter((x) => x.done).length} из ${items.length}`}</small>
      {items.length > 0 && <Subtasks items={items} onToggle={onToggle} />}
      <form onSubmit={add}>
        <input value={text} maxLength={300} enterKeyHint="done" placeholder="Добавить подзадачу" aria-label="Добавить подзадачу" onChange={(e) => setText(e.target.value)} />
      </form>
    </div>
  )
}

// what the card starts from: the plan's row knows most, the list that opened it the rest
function start(type, payload, item) {
  const x = { ...payload, ...item }
  if (type === 'work' && x.payload) {
    const w = x.payload
    return { id: w.id, title: w.title, date: String(w.deadline || '').slice(0, 10), time: String(w.deadline || '').slice(11, 16), cat: w.category || '', prio: normPrio(w.priority), subtasks: (w.subtasks || []).map((s) => ({ id: s.id, title: s.name, done: s.done })), repeat: w.repeat && w.repeat !== 'Нет' ? w.repeat : '',
      dur: w.duration_min || 0, status: w.status === 'done' ? 'done' : w.status === 'archived' ? 'cancelled' : 'open', who: w.client?.name || '' }
  }
  // a list says its dates in words and keeps the plain ones beside
  const listed = 'deadlineDateRaw' in x
  return {
    id: x.id, title: x.title, date: (listed ? x.deadlineDateRaw : x.date) || '', time: (listed ? x.deadlineTime : x.time) || '', cat: x.cat || '', prio: normPrio(x.prio),
    repeat: x.repeat || x.rpt || '', remind: !!(x.remind || x.reminderTimeRaw), status: x.status || (x.done ? 'done' : 'not_started'), subtasks: x.subtasks || null,
    dur: x.dur || x.duration_min || 0, note: x.note || '', sitter: !!(x.sitter || x.forSitter),
    ring: x.ring || (x.reminderDateRaw && x.reminderTimeRaw ? `${x.reminderDateRaw}T${x.reminderTimeRaw}` : ''),
  }
}

// how long before its hour a thing rings; undefined: at some moment of its own
const before = (task) => {
  if (!task.ring) return null
  const gap = (new Date(`${task.date}T${task.time}`) - new Date(task.ring)) / 60000
  return RINGS.some(([m]) => m === gap) ? gap : undefined
}
const earlier = (date, time, min) => {
  const at = new Date(new Date(`${date}T${time}:00Z`).getTime() - min * 60000).toISOString()
  return [at.slice(0, 10), at.slice(11, 16)]
}

export function TaskCard({ type, payload, item, today, shownDay = today, planTimes, dayPath, onClose }) {
  const base = start(type, payload, item)
  const [changed, setChanged] = useState({})
  const [more, setMore] = useState(false)
  const [ticked, setTicked] = useState([])
  const [added, setAdded] = useState([])
  const [removing, setRemoving] = useState(false)
  // what the card showed before each action made in it: «Отменить» goes one step back, not to how it was opened.
  // An action made elsewhere leaves the card's starting point unknown, so the card closes.
  const steps = useRef({})
  useUndone((token) => {
    const step = steps.current[token]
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
  const own = (base.subtasks || (checklist ? adaptLists(checklist).map((c) => ({ id: c.id, title: c.name, done: c.done })) : []))
  const subtasks = [...own, ...added.filter((x) => !own.some((y) => String(y.id) === String(x.id)))].map((x) => (ticked.includes(x.id) ? { ...x, done: true } : x))
  const root = isWork ? '/api/arcana/works' : '/api/tasks'

  // `whole`: the exact day and hour at the bottom move the series itself, the tiles only this one time
  const save = async (fields, whole = false) => {
    const next = { ...task, ...fields }
    const was = changed
    setChanged((c) => ({ ...c, ...fields }))
    const body = {}
    if ('cat' in fields) body.cat = fields.cat
    if ('prio' in fields) body.prio = fields.prio
    if ('title' in fields) body.title = fields.title
    if ('dur' in fields) Object.assign(body, { duration_min: fields.dur || null }, isWork ? {} : { explicit_duration: true })
    if (fields.ring === '') body.no_reminder = true
    else if (fields.ring) [body.reminder_date, body.time] = fields.ring.split('T')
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
        setChanged((c) => ({ ...c, ring: `${body.date}T${next.time}` }))
      }
    }
    if (!isWork && task.repeat && !whole && ('date' in fields || 'time' in fields)) body.once = true
    const row = { ...('cat' in fields ? { cat: fields.cat, section: catName(fields.cat) } : {}), ...fields }
    const saved = await act(`${root}/${task.id}/${isWork && 'dur' in fields ? 'duration' : 'edit'}`, body, [[dayPath, (d) => ({
      ...d,
      plan: d.plan.map((x) => (x.id === task.id ? { ...x, ...row, date: x.date } : x))
        .filter((x) => x.id !== task.id || !('date' in fields) || fields.date === shownDay)
        .sort((a, b) => (a.time || '99').localeCompare(b.time || '99')),
    })]])
    if (saved?.undo) steps.current[saved.undo] = { changed: was }
    if (!saved) setChanged((c) => Object.fromEntries(Object.entries(c).filter(([k]) => !(k in fields))))
  }

  const toggle = async (sub) => {
    setTicked((t) => [...t, sub.id])
    const saved = await act(`/api/lists/${sub.id}/done`)
    if (saved?.undo) steps.current[saved.undo] = { ticked: sub.id }
    if (!saved) setTicked((t) => t.filter((id) => id !== sub.id))
    else refreshShown()
  }
  const add = async (title) => {
    const saved = await act(`${root}/${task.id}/subtasks`, { title })
    if (!saved) return false
    setAdded((a) => [...a, { id: saved.id ?? `new-${a.length}`, title, done: false }])
    refreshShown()                                     // the week under the card has it too
    return true
  }
  const remove = async () => {
    if (!removing) { setRemoving(true); return }
    if (!await act(`${root}/${task.id}/cancel`, undefined, [[dayPath, (d) => ({ ...d, plan: d.plan.filter((x) => x.id !== task.id), loose: d.loose?.filter((x) => x.id !== task.id) })]])) return
    onClose()
    load(dayPath)
  }

  if (closed) {
    return (
      <div className="task-card">
        <p>{task.status === 'done' ? 'Сделано' : 'Удалено'}{catName(task.cat) && `, ${catName(task.cat)}`}</p>
        {task.note && <p><small>{task.note}</small></p>}
        {subtasks.length > 0 && <div className="pick"><small>Подзадачи</small><Subtasks items={subtasks.map((x) => ({ ...x, done: true }))} onToggle={() => {}} /></div>}
        {!isWork && <button type="button" className="chip more" onClick={async () => { if (await act(`${root}/${task.id}/reopen`)) { onClose(); load(dayPath) } }}>Вернуть в дела</button>}
      </div>
    )
  }

  const offered = cats?.categories || []
  // one of each part of life stands in the row, always in its place; the chosen one is there too, the rest opens in the same row
  const front = [...new Set([...(cats?.front || offered.slice(0, 4)), task.cat].filter(Boolean))]
  const categories = front.map((c) => [c, catName(c)])
  const others = offered.filter((c) => !front.includes(c)).map((c) => [c, catName(c)])
  const rings = task.date && task.time && !task.repeat ? before(task) : false
  return (
    <div className="task-card">
      {(task.who || task.note) && <p><small>{[task.who, task.note].filter(Boolean).join('. ')}</small></p>}
      <Points items={subtasks} onToggle={toggle} onAdd={add} />
      <Row label="День" options={task.repeat ? dayChoices(today) : [...dayChoices(today), ['', 'Без даты']]} value={task.date}
        onPick={(date) => save(date ? { date } : { date: '', time: '' })} />
      {isWork && task.repeat
        ? <p><small>Повторяется, час меняется ниже, в «Точное время»</small></p>
        : <Row label="Время" options={timeChoices(planTimes, task.time).map((t) => [t, t])} value={task.time} onPick={(time) => save({ time })} onClear={() => task.date && !task.repeat && save({ time: '' })} />}
      {!isWork && task.repeat && <p><small>Повторяется. День и время здесь меняются на один раз, вся серия двигается ниже, в «Точное время»</small></p>}
      <Row label="Сколько займёт" options={LENGTHS.some(([m]) => m === task.dur) || !task.dur ? LENGTHS : [[task.dur, span(task.dur)], ...LENGTHS]} value={task.dur}
        onPick={(dur) => save({ dur })} onClear={() => save({ dur: 0 })} />
      {categories.length > 0 && <Row label="Раздел" options={categories} rest={others} value={task.cat} onPick={(cat) => save({ cat })} />}
      <Row label="Приоритет" options={PRIOS} value={task.prio} onPick={(prio) => save({ prio })} />
      <div className="pick"><div>
        <button type="button" className="chip" aria-expanded={more} onClick={() => setMore(!more)}>{more ? 'Свернуть' : isWork ? 'Точное время' : 'Название, точное время, напоминание'}</button>
        <button type="button" className="chip" onClick={remove} onBlur={() => setRemoving(false)}>{removing ? 'Точно удалить?' : 'Удалить'}</button>
      </div></div>
      {more && (
        <div className="task-more" ref={bringUp}>
          {!isWork && <Name value={task.title} onSave={(title) => save({ title })} />}
          <Exact date={task.date} time={task.time} onSave={(fields) => save(fields, true)} />
          {!isWork && rings !== false && (
            <Row label="Напоминание" options={RINGS} value={rings} onPick={(m) => save({ ring: m === null ? '' : earlier(task.date, task.time, m).join('T') })} />
          )}
          {!isWork && catName(task.cat) === 'Коты' && (
            <div className="pick"><div>
              <button type="button" className="chip" aria-pressed={task.sitter} onClick={async () => {
                const sitter = !task.sitter
                setChanged((c) => ({ ...c, sitter }))
                if (!await act(`${root}/${task.id}/sitter`, { for_sitter: sitter })) setChanged((c) => ({ ...c, sitter: !sitter }))
              }}>Показывать ситтеру</button>
            </div></div>
          )}
        </div>
      )}
    </div>
  )
}
