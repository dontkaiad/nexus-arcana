// «Все дела»: every open thing by its day. Seven days from today, on the computer a grid by the hour (WeekGrid.jsx), on the phone a
// line for a day. Under them what was left from before, what comes later and what has no day. A drag puts a thing on another day, its hour stays;
// a press on the empty place of a day writes a new one there.
import { useCallback, useEffect, useRef, useState } from 'react'
import { useOnce } from '../once.js'
import { createPortal } from 'react-dom'
import { Check, From, Hot, press } from './Plan.jsx'
import { parseLine, plain } from './logic.js'
import { byHour, clock, dropAt, place, tone, weekBody } from './dayGrid.js'
import { ticksOf, weekCards } from './moduleSteps.js'
import { move as moveCard, tick as tickSteps } from './moduleActs.js'
import { outboxList } from '../outbox.js'
import { WeekGrid } from './WeekGrid.jsx'
import { ownerOffset } from '../sky/ownerClock.js'
import { act } from '../data/act.js'
import { load, useData } from '../data/store.js'
import { moment } from '../twins/moments.js'

const HOLD = 320, SLIP = 6
const FEW = 4, FEW_TODAY = 8                 // things of a cell at first: a long day does not push the week out of the window
const dayAt = (x, y) => document.elementsFromPoint(x, y).map((n) => n.closest?.('[data-day]')).find(Boolean)?.dataset.day || null

// { item, from, to, x, y } while a thing is in the hand
function useWeekDrag(onDrop) {
  const [drag, setDrag] = useState(null)
  const drop = useRef(onDrop)
  drop.current = onDrop
  const ended = useRef(0)
  const busy = useRef(false)
  const begin = useCallback((e, item, from) => {
    if (e.button > 0 || busy.current) return
    const { clientX: x0, clientY: y0, pointerId, pointerType } = e
    const touch = pointerType !== 'mouse'
    const page = e.currentTarget.closest('.app-scroll')
    busy.current = true
    let on = false, timer = 0, frame = 0, last = [x0, y0]
    const show = () => setDrag({ item, from, to: dayAt(...last), x: last[0], y: last[1] })
    // near the edge the page goes along: on the phone a week is longer than the window
    const creep = () => {
      frame = requestAnimationFrame(creep)
      const y = last[1]
      const by = y < 90 ? y - 90 : y > innerHeight - 110 ? y - innerHeight + 110 : 0
      if (!by || !page) return
      const was = page.scrollTop
      page.scrollTop += Math.max(-12, Math.min(12, by / 5))
      if (page.scrollTop !== was) show()
    }
    const start = () => { on = true; show(); frame = requestAnimationFrame(creep) }
    const stop = () => {
      clearTimeout(timer); cancelAnimationFrame(frame)
      removeEventListener('pointermove', move); removeEventListener('pointerup', up); removeEventListener('pointercancel', cancel)
      removeEventListener('touchmove', still); removeEventListener('keydown', key)
      if (on) ended.current = performance.now()
      busy.current = false
      setDrag(null)
    }
    const move = (e2) => {
      if (e2.pointerId !== pointerId) return
      last = [e2.clientX, e2.clientY]
      if (on) show()
      else if (Math.hypot(last[0] - x0, last[1] - y0) >= SLIP) { if (touch) stop(); else start() }
    }
    const up = (e2) => {
      if (e2.pointerId !== pointerId) return
      const to = on && dayAt(e2.clientX, e2.clientY)
      stop()
      if (to && to !== from) drop.current(item, from, to)
    }
    const cancel = () => stop()
    const still = (e2) => { if (on) e2.preventDefault() }
    const key = (e2) => { if (e2.key === 'Escape' && on) { e2.stopPropagation(); stop() } }
    addEventListener('pointermove', move); addEventListener('pointerup', up); addEventListener('pointercancel', cancel)
    addEventListener('touchmove', still, { passive: false }); addEventListener('keydown', key)
    if (touch) timer = setTimeout(() => { start(); navigator.vibrate?.(12) }, HOLD)
  }, [])
  const dragged = useCallback(() => performance.now() - ended.current < 250, [])
  return { drag, begin, dragged }
}

function NewLine({ day, onAdd, onClose }) {
  const [text, setText] = useState('')
  const [busy, setBusy] = useState(false)
  const box = useRef(null)
  useEffect(() => { box.current?.focus({ preventScroll: true }) }, [])
  const add = useOnce(async () => {
    if (busy) return
    if (!text.trim()) { onClose(); return }
    setBusy(true)
    if (await onAdd(parseLine(text, day))) onClose()
    else setBusy(false)
  })
  return (
    <form className="wk-item new" onSubmit={(e) => { e.preventDefault(); add() }}>
      <input ref={box} value={text} maxLength={300} disabled={busy} enterKeyHint="done" placeholder="Что сделать" aria-label={`Новое дело, ${day}`}
        onChange={(e) => setText(e.target.value)} onBlur={add} onKeyDown={(e) => { if (e.key === 'Escape') { e.stopPropagation(); setText(''); onClose() } }} />
    </form>
  )
}

// the things of a cell, the first ones and a way to the rest
function Things({ items, few = FEW, line, children }) {
  const [all, setAll] = useState(false)
  return (
    <div className="wk-things">
      {items.slice(0, all ? undefined : few).map(line)}
      {items.length > few && <button type="button" className="chip more" aria-expanded={all} onClick={(e) => { e.stopPropagation(); setAll(!all) }}>{all ? 'Свернуть' : `Ещё ${items.length - few}`}</button>}
      {children}
    </div>
  )
}

// what stands on no day of the seven
function Rest({ name, items, line }) {
  if (!items?.length) return null
  return <div className="wk-day none" role="group" aria-label={name}><h3>{name}<small>{items.length}</small></h3><Things items={items} line={line} /></div>
}

// `titleSlot`: the place beside the title of the section, the dates stand there. `aside`: the other lists of the section, { name, render }; a press puts one in place of the week
export function Week({ night, wide, titleSlot, onToggle, onOpen, aside = [] }) {
  const [start, setStart] = useState(null)
  const [draft, setDraft] = useState(null)
  const [other, setOther] = useState(null)
  const path = `/api/week?mode=${night ? 'arcana' : 'nexus'}${start ? `&start=${start}` : ''}`
  const { data: tasks, error } = useData(path)
  // what the modules have for these days: cards built from their answer, they stand among the things (ADR-0063)
  const cardsPath = night ? null : `/api/week/modules${start ? `?start=${start}` : ''}`
  const { data: modules } = useData(cardsPath)
  const cards = weekCards(modules, outboxList())
  const data = tasks && { ...tasks, past: tasks.days[0].date === tasks.today ? [...cards.past, ...(tasks.past || [])] : tasks.past,
    days: tasks.days.map((d) => ({ ...d, items: [...d.items, ...(cards[d.date] || [])].sort(byHour(night)) })) }
  const root = night ? '/api/arcana/works' : '/api/tasks'
  // in Arcana a thing of the small hours belongs to the night before: its date is the next day
  const dateOf = (day, time) => (night && time ? dropAt(place(time, true), day).date : day)
  // a series moves this one time: which of its days was taken is said, the nearest one may stand in the week twice
  const dayOf = (item) => data.days.find((d) => d.items.includes(item))?.date
  const once = (item) => (!night && item.repeat ? { once: true, ...(dayOf(item) ? { cycle_day: dayOf(item) } : {}) } : {})
  const isAhead = (date, time) => new Date(`${date}T${time}:00Z`).getTime() - ownerOffset() * 3600000 > Date.now() + 60000
  const lines = useWeekDrag(async (item, from, to) => {
    const date = dateOf(to, item.time)
    const onlyRings = !night && !item.date && item.remind && item.time
    const without = (list) => list?.filter((x) => x.id !== item.id)
    const moveIn = (d) => ({ ...d, loose: without(d.loose), past: without(d.past), later: without(d.later), days: d.days.map((x) => ({ ...x,
      items: x.date === from ? without(x.items) : x.date === to ? [...x.items, { ...item, date }].sort(byHour(night)) : x.items })) })
    const saved = await act(`${root}/${item.id}/edit`, { ...(onlyRings ? { time: item.time, reminder_date: to } : { date }), ...once(item) }, [[path, moveIn]])
    if (saved) load(path)
  })
  // the grid: where a block was dropped or how long it became
  const drop = async ({ kind, item, day, start: at, dur, free }) => {
    if (item.source === 'module') {                                            // its steps are of this day: only the hour moves
      const time = clock(at)
      if (day === item.day && !free && time !== item.time && await moveCard(item, time === item.usual ? null : time)) load(cardsPath)
      return
    }
    const without = (list) => list?.filter((x) => x.id !== item.id)
    const put = (fields, on = day) => (d) => ({ ...d, loose: without(d.loose), past: without(d.past), later: without(d.later),
      days: d.days.map((x) => ({ ...x, items: x.date === on ? [...without(x.items), { ...item, stands: '', ...fields }].sort(byHour(night)) : without(x.items) })) })
    const own = item.late && data.days[data.days.findIndex((d) => d.date === day) + 1]?.date
    const send = (body, fields, to = 'edit', on = own || day) => act(`${root}/${item.id}/${to}`, body, [[path, put(fields, on)]])
    let saved
    if (kind === 'length') {
      if (dur === item.dur) return
      saved = night ? await send({ duration_min: dur }, { dur }, 'duration') : await send({ duration_min: dur, explicit_duration: true }, { dur })
    } else if (free) {
      if (item.date === day && !item.time) return
      saved = item.date === day || await send({ date: day, ...once(item) }, { date: day, time: item.repeat ? item.time : '' }, 'edit', day)
      if (saved && item.time && !item.repeat) saved = await send({ no_time: true }, { date: day, time: '' }, 'edit', day)
    } else {
      const to = dropAt(at, day)
      if (to.time === item.time && to.date === item.date) return
      saved = await send(night ? { date: to.date, deadline_time: to.time } : { ...weekBody(item, to, isAhead(to.date, to.time)), ...once(item) }, to, 'edit', night ? day : to.date)
      if (saved && !item.date) moment('taken')
    }
    load(path)
  }
  const add = async ({ title, date: day, time, dur }) => {
    const date = dateOf(day, time)
    const ahead = time && isAhead(date, time)
    const saved = await act(root, night
      ? { title, date, ...(time ? { deadline_time: time } : {}), ...(dur ? { duration_min: dur } : {}), ...(ahead ? { reminder_date: date, reminder_time: time } : {}) }
      : { title, date: time ? `${date}T${time}:00` : date, ...(dur ? { duration_min: dur } : {}), ...(ahead ? { reminder_min: 0 } : {}) })
    if (!saved) return false
    moment('added')
    await load(path)
    return true
  }
  const tick = (item) => {
    if (item.source === 'module') { tickSteps(item, ticksOf(item), !item.done, [cardsPath]); return }
    const turn = (list) => list?.map((x) => (x.id === item.id ? { ...x, done: !item.done } : x))
    onToggle(item, [[path, (d) => ({ ...d, past: turn(d.past), days: d.days.map((x) => ({ ...x, items: turn(x.items) })) })]])
  }

  if (other) {
    return (
      <div className="week">
        <div className="wk-top"><button type="button" className="chip" onClick={() => setOther(null)}>‹ К неделе</button><small>{other.name}</small></div>
        {other.render()}
      </div>
    )
  }
  if (!data) return error ? <p>Не получилось загрузить дела. <button type="button" className="chip" onClick={() => load(path)}>Повторить</button></p> : <p className="empty">Секунду</p>

  const first = data.days[0].date
  const leaf = (n) => { const d = new Date(`${first}T12:00:00Z`); d.setUTCDate(d.getUTCDate() + n); const to = d.toISOString().slice(0, 10); setDraft(null); setStart(to <= data.today ? null : to) }
  // «23 – 29 дек», the month once when it is the same
  const [a, b] = [data.days[0].day, data.days.at(-1).day]
  const range = `${a.split(' ')[1] === b.split(' ')[1] ? a.split(' ')[0] : a} – ${b}`
  const dates = (
    <div className="wk-top">
      <span className="leaf">
        <button type="button" aria-label="Неделя назад" disabled={first === data.today} onClick={() => leaf(-7)}>‹</button><b>{range}</b>
        <button type="button" aria-label="Неделя вперёд" onClick={() => leaf(7)}>›</button></span>
      {data.daily.length > 0 && <small className="daily" title={data.daily.join(', ')}>Каждый день: {data.daily.join(', ')}</small>}
    </div>
  )
  const open = (x) => onOpen(x.source === 'module' ? { ...x, weekPath: cardsPath } : x)
  const thing = ({ drag, begin, dragged }, day, ticks) => (x) => {
    const stays = x.done || x.source === 'module' || (night ? !!x.repeat : !!x.ahead) || !!x.fixed || (day && x.date && x.date !== day && !night)
    return (
      <div key={x.id} className={`wk-item${press(x)}${x.done ? ' done' : ''}${drag?.item?.id === x.id && (drag.from ?? null) === day ? ' lifted' : ''}${stays ? ' stays' : ''}`}
        style={{ '--cat': tone(x.section) }} title={`${x.title}\n${plain(x.section)}`} onPointerDown={(e) => !stays && begin(e, x, day)}>
        {(x.source === 'module' ? x.open : ticks) && <Check done={x.done} disabled={x.done && !!x.repeat} label={x.title} onClick={() => !dragged() && tick(x)} />}
        <button type="button" className="grow" onClick={() => !dragged() && open(x)}><span className="wk-text">{(x.time || x.stands) && <time>{x.time || x.stands}</time>}<b><Hot card={x} />{x.title}</b></span><From card={x} /></button>
      </div>
    )
  }
  const rest = (hand) => (
    <div className="wk-rest">
      <Rest name="Раньше" items={data.past} line={thing(hand, null, true)} />
      <Rest name="Позже" items={data.later} line={thing(hand, null)} />
      <Rest name="Без даты" items={data.loose} line={thing(hand, null)} />
    </div>
  )
  const asides = aside.length > 0 && <div className="wk-aside">{aside.map((x) => <button key={x.name} type="button" className="chip" onClick={() => setOther(x)}>{x.name}</button>)}</div>
  if (wide) {
    return (
      <div className="week" role="region" aria-label="Неделя">
        {titleSlot ? createPortal(dates, titleSlot) : dates}
        <WeekGrid data={data} night={night} onDrop={drop} onTick={tick} onOpen={open}
          onAdd={(title, day, at, dur) => { const time = dropAt(at, day).time; return add({ title, date: day, time, dur }) }}>
          {(drag, begin, dragged) => rest({ drag, begin, dragged })}
        </WeekGrid>
        {asides}
      </div>
    )
  }
  const { drag, dragged } = lines
  return (
    <div className={`week${drag ? ' dragging' : ''}`} role="region" aria-label="Неделя">
      {dates}
      <div className="wk-days">{data.days.map((d) => {
        const today = d.date === data.today
        return (
          <div key={d.date} data-day={d.date} role="group" aria-label={`${d.name}, ${d.day}`}
            className={`wk-day${today ? ' today' : ''}${drag?.to === d.date && drag.from !== d.date ? ' aimed' : ''}`}
            onClick={(e) => { if (!dragged() && !e.target.closest('.wk-item')) setDraft(d.date) }}>
            <h3>{today ? (night ? 'Эта ночь' : 'Сегодня') : d.name}<small>{today ? d.name : d.day.split(' ')[0]}</small></h3>
            <Things items={d.items} few={(today ? FEW_TODAY : FEW) + (cards[d.date]?.length || 0)} line={thing(lines, d.date, today)}>
              {draft === d.date ? <NewLine day={d.date} onAdd={add} onClose={() => setDraft(null)} />
                : <button type="button" className={`wk-add${d.items.length ? '' : ' alone'}`} aria-label={`Новое дело, ${d.day}`}>+</button>}
            </Things>
          </div>
        )
      })}</div>
      {rest(lines)}
      {asides}
      {/* a pane of frosted glass would hold a fixed thing inside itself */}
      {drag && createPortal(<div className="carried" style={{ left: drag.x, top: drag.y }}>{drag.item.title}</div>, document.querySelector('.app-shell') || document.body)}
    </div>
  )
}
