// Seven days from today side by side (on the phone one under another): what stands on each. A drag puts a thing on another day,
// its hour stays; a press on the empty place of a day writes a new one there. The eighth place holds what has no day yet.
import { useCallback, useEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { Check } from './Plan.jsx'
import { parseLine, plain } from './logic.js'
import { tone } from './dayGrid.js'

const HOLD = 320, SLIP = 6
const FEW = 6                                // of what has no day, at first
const dayAt = (x, y) => document.elementsFromPoint(x, y).map((n) => n.closest?.('[data-day]')).find(Boolean)?.dataset.day || null

// { item, from, to, x, y } while a thing is in the hand
export function useWeekDrag(onDrop) {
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
  const add = async () => {
    if (busy) return
    if (!text.trim()) { onClose(); return }
    setBusy(true)
    if (await onAdd(parseLine(text, day))) onClose()
    else setBusy(false)
  }
  return (
    <form className="wk-item new" onSubmit={(e) => { e.preventDefault(); add() }}>
      <input ref={box} value={text} maxLength={300} disabled={busy} enterKeyHint="done" placeholder="Что сделать" aria-label={`Новое дело, ${day}`}
        onChange={(e) => setText(e.target.value)} onBlur={add} onKeyDown={(e) => { if (e.key === 'Escape') { e.stopPropagation(); setText(''); onClose() } }} />
    </form>
  )
}

export function Views({ week, night, onChange }) {
  return (
    <span className="views" role="group" aria-label="Что показать">
      {[[false, night ? 'Ночь' : 'День'], [true, 'Неделя']].map(([v, label]) => (
        <button key={label} type="button" aria-pressed={v === week} onClick={() => v !== week && onChange(v)}>{label}</button>
      ))}
    </span>
  )
}

export function Week({ data, failed, night, dnd, views, onStart, onAdd, onToggle, onOpen, onRetry }) {
  const [draft, setDraft] = useState(null)
  const [all, setAll] = useState(false)
  const { drag, begin, dragged } = dnd
  const loose = data?.loose || []
  const first = data?.days[0]?.date
  const moved = first && first !== data.today
  const leaf = (n) => { const d = new Date(`${first}T12:00:00Z`); d.setUTCDate(d.getUTCDate() + n); const to = d.toISOString().slice(0, 10); onStart(to <= data.today ? null : to) }
  // «23 – 29 дек», the month once when it is the same
  const [a, b] = data ? [data.days[0].day, data.days.at(-1).day] : ['', '']
  const range = `${a.split(' ')[1] === b.split(' ')[1] ? a.split(' ')[0] : a} – ${b}`
  return (
    <section className={`glass card week${drag ? ' dragging' : ''}`} aria-label="Неделя">
      <div className="top">{views}
        {data && <span className="leaf">
          <button type="button" aria-label="Раньше" disabled={!moved} onClick={() => leaf(-7)}>‹</button><small>{range}</small>
          <button type="button" aria-label="Дальше" onClick={() => leaf(7)}>›</button></span>}
      </div>
      {!data && (failed ? <p>Не получилось загрузить неделю. <button type="button" className="chip" onClick={onRetry}>Повторить</button></p> : <p className="empty">Секунду</p>)}
      {data?.daily.length > 0 && <p className="daily">Каждый день: {data.daily.join(', ')}</p>}
      <div className="wk-days">
        {data?.days.map((d) => {
          const today = d.date === data.today
          return (
            <div key={d.date} data-day={d.date} role="group" aria-label={`${d.name}, ${d.day}`}
              className={`wk-day${today ? ' today' : ''}${drag?.to === d.date && drag.from !== d.date ? ' aimed' : ''}`}
              onClick={(e) => { if (!dragged() && (e.target === e.currentTarget || e.target.classList.contains('wk-room'))) setDraft(d.date) }}>
              <h3>{today ? (night ? 'Эта ночь' : 'Сегодня') : d.name}<small>{today ? d.name : d.day}</small></h3>
              {d.items.map((x) => {
                const stays = x.done || !!x.repeat || !!x.fixed || (x.date && x.date !== d.date && !night)
                return (
                  <div key={x.id} className={`wk-item${x.done ? ' done' : ''}${drag?.item.id === x.id && drag.from === d.date ? ' lifted' : ''}${stays ? ' stays' : ''}`}
                    style={{ '--cat': tone(x.section) }} title={plain(x.section)} onPointerDown={(e) => !stays && begin(e, x, d.date)}>
                    {today && <Check done={x.done} disabled={x.done && !!x.repeat} label={x.title} onClick={() => !dragged() && onToggle(x)} />}
                    <button type="button" className="grow" onClick={() => !dragged() && onOpen(x)}>{x.time && <time>{x.time}</time>}<b>{x.title}</b></button>
                  </div>
                )
              })}
              {draft === d.date && <NewLine day={d.date} onAdd={onAdd} onClose={() => setDraft(null)} />}
              <div className="wk-room" aria-hidden="true" />
            </div>
          )
        })}
        {loose.length > 0 && (
          <div className="wk-day none" role="group" aria-label="Без даты">
            <h3>Без даты<small>{loose.length}</small></h3>
            {loose.slice(0, all ? undefined : FEW).map((x) => (
              <div key={x.id} className={`wk-item${drag?.item.id === x.id ? ' lifted' : ''}`} style={{ '--cat': tone(x.section) }} title={plain(x.section)} onPointerDown={(e) => begin(e, x, null)}>
                <button type="button" className="grow" onClick={() => !dragged() && onOpen(x)}><b>{x.title}</b></button>
              </div>
            ))}
            {loose.length > FEW && <button type="button" className="chip more" aria-expanded={all} onClick={() => setAll(!all)}>{all ? 'Свернуть' : `Ещё ${loose.length - FEW}`}</button>}
          </div>
        )}
      </div>
      {/* a pane of frosted glass would hold a fixed thing inside itself */}
      {drag && createPortal(<div className="carried" style={{ left: drag.x, top: drag.y }}>{drag.item.title}</div>, document.querySelector('.app-shell') || document.body)}
    </section>
  )
}

