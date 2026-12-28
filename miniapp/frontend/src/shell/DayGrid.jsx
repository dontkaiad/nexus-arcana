// The day of Nexus by the hour: a block is a thing, its height is how long it takes. A drag moves it, a drag of its lower edge
// makes it longer, a thing without a time is dragged in from the lists. A finger holds a block for a moment first, so that a scroll stays a scroll.
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { useOnce } from '../once.js'
import { Check, From, Hot, press } from './Plan.jsx'
import { plain } from './logic.js'
import { hours, lay, lengthTo, moveTo, nightOf, placeOf, said, span, tone, USUAL } from './dayGrid.js'

const HOLD = 320, SLIP = 6
const LOW = 24                               // the lowest block, in pixels

// one drag at a time: { kind: 'move' | 'length' | 'new' | 'in', item, start, dur, over, x, y }. In the week (`grid.current.days`) also
// `day`, the column under the hand, and `free`: over the strip of the day without an hour (`grid.current.strip`).
export function useDayDrag(onDrop, night) {
  const grid = useRef(null)                  // { el, from, px }, the week: { …, days, edges, axis, strip }
  const [drag, setDrag] = useState(null)
  const live = useRef(null)
  const moved = useRef(0)                    // the press that ends a drag opens nothing
  const drop = useRef(onDrop)
  drop.current = onDrop
  const isNight = useRef(night)
  isNight.current = night
  const show = (d) => { live.current = d; setDrag(d) }

  const begin = useCallback((e, kind, item) => {
    if (e.button > 0 || live.current) return
    const { clientX: x0, clientY: y0, pointerId, pointerType } = e
    const touch = pointerType !== 'mouse'
    const at = (y) => { const g = grid.current; return g ? g.from * 60 + (y - g.el.getBoundingClientRect().top) / g.px * 60 : 0 }
    const dark = nightOf(item, isNight.current)
    const first = item?.time ? placeOf(item, dark) : 0
    // where in the block, or how far from its end, it was taken. A short block is drawn higher than it lasts: there the edge that is
    // seen is under the hand, or the first pull would change the length and nothing on the screen
    const short = kind === 'length' ? at(y0) - first - (item.dur || USUAL) : 0
    const grab = kind === 'move' ? at(y0) - first : short < NEAR ? short : 0
    const place = (x, y) => {
      const g = grid.current
      if (!g) return null
      const box = g.el.getBoundingClientRect()
      const at0 = (kind === 'new' || kind === 'length') ? x0 : x
      const part = g.days && (at0 - box.left - g.axis) / (box.width - g.axis)
      const col = g.days && Math.max(0, g.edges.slice(1, -1).filter((e2) => part >= e2).length)
      const week = g.days ? { day: g.days[col] } : {}
      if (g.days && kind !== 'new' && kind !== 'length') {
        const strip = g.strip.getBoundingClientRect()
        const inside = x > box.left - 20 && x < box.right + 20
        if (inside && y >= strip.top && y < strip.bottom) return { kind, item, ...week, start: 0, dur: item.dur || USUAL, free: true, over: true, x, y }
        const dur = item.dur || USUAL
        return { kind, item, ...week, start: moveTo(at(y) - grab - (kind === 'in' ? 10 : 0), dur, g.from, dark), dur, over: inside && y >= strip.bottom && y < box.bottom + 24, x, y }
      }
      const over = kind !== 'in' || (x > box.left - 20 && x < box.right + 20 && y > box.top - 24 && y < box.bottom + 24)
      if (kind === 'length') return { kind, item, ...week, start: first, dur: lengthTo(first, at(y) - grab, dark), over: true, x, y }
      if (kind === 'new') {
        const a = moveTo(Math.floor(at(y0) / 30) * 30 + (at(y0) >= LAST_QUARTER && !dark ? 15 : 0), STEP_NEW, g.from, dark)
        return { kind, item: null, ...week, start: a, dur: Math.max(STEP_NEW, lengthTo(a, at(y), dark)), over: true, x, y }
      }
      const dur = item.dur || USUAL
      return { kind, item, start: moveTo(at(y) - grab - (kind === 'in' ? 10 : 0), dur, g.from, dark), dur, over, x, y }
    }
    let on = false, timer = 0, frame = 0, last = [x0, y0]
    // near the edge of the window the page goes along, or a list under the grid could not be dragged into it
    const page = e.currentTarget.closest('.app-scroll')
    const creep = () => {
      frame = requestAnimationFrame(creep)
      const [x, y] = last
      const by = y < 90 ? y - 90 : y > innerHeight - 110 ? y - innerHeight + 110 : 0
      if (!by || !page) return
      const was = page.scrollTop
      page.scrollTop += Math.max(-12, Math.min(12, by / 5))
      if (page.scrollTop !== was) show(place(x, y))
    }
    const start = (x, y) => {
      on = true
      last = [x, y]
      moved.current = performance.now() + 1e6
      show(place(x, y))
      if (touch) frame = requestAnimationFrame(creep)
    }
    const stop = (e2) => {
      clearTimeout(timer)
      cancelAnimationFrame(frame)
      removeEventListener('pointermove', move); removeEventListener('pointerup', up); removeEventListener('pointercancel', cancel)
      removeEventListener('touchmove', still); removeEventListener('keydown', key)
      if (on) moved.current = performance.now()
      return e2
    }
    const move = (e2) => {
      if (e2.pointerId !== pointerId) return
      if (on) { last = [e2.clientX, e2.clientY]; show(place(...last)); return }
      if (Math.hypot(e2.clientX - x0, e2.clientY - y0) < SLIP) return
      if (touch) stop()                      // it scrolls
      else start(e2.clientX, e2.clientY)
    }
    const up = (e2) => {
      if (e2.pointerId !== pointerId) return
      const d = on ? place(e2.clientX, e2.clientY) : kind === 'new' ? { ...place(x0, y0), dur: 60 } : null
      stop()
      show(null)
      // the click that the browser makes of a touch would take the focus from the new line
      if (touch && d) addEventListener('touchend', (e3) => { if (e3.cancelable) e3.preventDefault() }, { passive: false, once: true })
      if (d?.over) drop.current(d)
    }
    const cancel = () => { stop(); show(null) }
    const still = (e2) => { if (on) e2.preventDefault() }
    const key = (e2) => { if (e2.key === 'Escape' && on) { e2.stopPropagation(); cancel() } }
    addEventListener('pointermove', move); addEventListener('pointerup', up); addEventListener('pointercancel', cancel)
    addEventListener('touchmove', still, { passive: false }); addEventListener('keydown', key)
    if (touch && kind !== 'new') timer = setTimeout(() => { start(x0, y0); navigator.vibrate?.(12) }, HOLD)
  }, [])
  const dragged = useCallback(() => performance.now() - moved.current < 250, [])
  return { grid, drag, begin, dragged }
}
const STEP_NEW = 30
const NEAR = 10                              // minutes
const LAST_QUARTER = 23 * 60 + 45            // the last place a thing of the day may begin at

export function Draft({ start, dur, style, onAdd, onClose }) {
  const [text, setText] = useState('')
  const [busy, setBusy] = useState(false)
  const box = useRef(null)
  useEffect(() => { box.current?.focus({ preventScroll: true }) }, [])
  const add = useOnce(async () => {
    if (!text.trim() || busy) return onClose()
    setBusy(true)
    if (await onAdd(text.trim(), start, dur)) onClose()
    else setBusy(false)
  })
  return (
    <form className="block draft" style={style} onSubmit={(e) => { e.preventDefault(); add() }} onPointerDown={(e) => e.stopPropagation()}>
      <input ref={box} value={text} disabled={busy} onChange={(e) => setText(e.target.value)} onBlur={add} enterKeyHint="done"
        onKeyDown={(e) => { if (e.key === 'Escape') { e.stopPropagation(); setText(''); onClose() } }}
        placeholder={`Что в ${said(start)}?`} aria-label={`Новое дело, ${said(start)}`} />
    </form>
  )
}

// where it stands on the page, whatever slides in at that moment: a transform does not count
export const topOf = (node) => { let y = 0; for (let n = node; n; n = n.offsetParent) y += n.offsetTop; return y }

const about = (x) => [x.source !== 'module' && plain(x.section), x.subtasks?.length ? `${x.subtasks.filter((s) => s.done).length} из ${x.subtasks.length}` : ''].filter(Boolean).join(', ')

// `off`: how many days it is from today; `onLeaf` goes a day on or back, or to today with 0
export function DayGrid({ title, empty = 'На сегодня дел нет', off = 0, onLeaf, night, items, now, wide, selected, dnd, draft, onDraft, onAdd, onToggle, onOpen }) {
  const { grid, drag, begin, dragged } = dnd
  const timed = items.filter((x) => x.time)
  const free = items.filter((x) => !x.time)
  const [from, to] = hours(timed, now, night)
  const [px, setPx] = useState(wide ? 42 : 46)
  const el = useRef(null)
  // the whole day in one window, but never so low that an hour cannot be read
  useLayoutEffect(() => {
    const fit = () => {
      if (!el.current) return
      const shore = parseFloat(document.documentElement.style.getPropertyValue('--shore')) || window.innerHeight * .8
      // on the phone what waits may stand over the plan: it is measured from where the plan stands without it
      const top = wide ? topOf(el.current) : free.length ? 295 : 250
      setPx(Math.round(Math.min(wide ? 64 : 46, Math.max(24, (shore - top - (wide ? 26 : 0)) / (to - from)))))
    }
    fit()
    // the header and the cards over the grid come in after it and push it down
    const settle = new ResizeObserver(fit)
    for (const x of document.querySelectorAll('.app-header, .topline')) settle.observe(x)
    window.addEventListener('resize', fit)
    return () => { settle.disconnect(); window.removeEventListener('resize', fit) }
  }, [wide, from, to, free.length])
  useLayoutEffect(() => { grid.current = { el: el.current, from, px } })

  const y = (min) => (min / 60 - from) * px
  const least = LOW / px * 60
  const done = items.filter((x) => x.done).length
  const moving = drag && drag.kind !== 'new' && drag.over ? drag : null
  const shown = timed.map((x) => (moving && moving.item.id === x.id ? { ...x, at: moving.start, dur: moving.kind === 'length' ? moving.dur : x.dur } : x))
  const ghost = moving?.kind === 'in' && !shown.some((x) => x.id === moving.item.id) ? moving : drag?.kind === 'new' ? drag : null
  const open = (x) => { if (!dragged()) onOpen(x) }
  const stays = (x) => x.done || ((night || off !== 0) && !!x.repeat) || !!x.fixed || !!x.before      // a series of Nexus moves this one time
  const colour = (x) => ({ '--cat': tone(x.section) })
  // a tick of a series closes the time that is on, not the one of the day leafed to
  const shut = (x) => !!x.repeat && (x.done || off !== 0) || (off !== 0 && x.source === 'module' && !x.open)
  // where the thing in the hand lands: the hour in large letters, not under the finger, and a line across the day
  const aim = drag?.over ? drag : null
  const edge = aim && (aim.kind === 'length' ? aim.start + aim.dur : aim.start)

  return (
    <section className={`glass card plan byhour${drag ? ' dragging' : ''}`} aria-label={title}>
      <div className="top">
        <h2>{title}</h2>
        {off !== 0 && <button type="button" className="chip" onClick={() => onLeaf(0)}>Сегодня</button>}
        <span className="leaf">
          <button type="button" aria-label="День назад" onClick={() => onLeaf(off - 1)}>‹</button>
          <button type="button" aria-label="День вперёд" onClick={() => onLeaf(off + 1)}>›</button>
        </span>
        {items.length > 0 && <small>{done} из {items.length}</small>}
      </div>
      {!items.length && <p className="empty">{empty}</p>}
      {free.length > 0 && (
        <div className="allday">
          {free.map((x) => (
            <div key={x.id} className={`dr${press(x)}${x.done ? ' done' : ''}${selected === x.id ? ' sel' : ''}${drag?.item?.id === x.id ? ' lifted' : ''}`}
              style={colour(x)} onPointerDown={(e) => !stays(x) && begin(e, 'in', x)}>
              <Check done={x.done} disabled={shut(x)} label={x.title} onClick={() => !dragged() && onToggle(x)} />
              <button type="button" className="grow" onClick={() => open(x)}><b><Hot card={x} />{x.title}<From card={x} /></b><small>{about(x)}</small></button>
            </div>
          ))}
        </div>
      )}
      <div ref={el} className="grid" style={{ height: y(to * 60) }}
        onPointerDown={(e) => { if (e.target === e.currentTarget && !draft) begin(e, 'new') }}>
        {Array.from({ length: to - from + 1 }, (_, i) => from + i).map((h) => (
          <i key={h} className="hour" style={{ top: y(h * 60) }} aria-hidden="true"><span>{h % 24}:00</span></i>
        ))}
        {lay(shown, least, night).map(({ item: x, start, shown: top, end, lane, lanes }) => {
          const high = Math.max(LOW, y(end) - y(top)) - 2
          const held = moving?.item.id === x.id
          return (
            <div key={x.id} className={`dr block${press(x)}${x.done ? ' done' : ''}${selected === x.id ? ' sel' : ''}${held ? ' held' : ''}${high < 40 ? ' low' : ''}${lanes > (wide ? 2 : 1) ? ' narrow' : ''}${end <= now && !x.done ? ' past' : ''}`}
              title={`${said(start)} ${x.title}`} style={{ ...colour(x), top: y(top) + 1, height: high, left: `calc(46px + (100% - 46px) / ${lanes} * ${lane})`, width: `calc((100% - 46px) / ${lanes} - ${lane < lanes - 1 ? 4 : 0}px)` }}
              onPointerDown={(e) => !stays(x) && begin(e, 'move', x)}>
              <Check done={x.done} disabled={shut(x)} label={x.title} onClick={() => !dragged() && onToggle(x)} />
              <button type="button" className="grow" onClick={() => open(x)}>
                <b><Hot card={x} />{x.title}<From card={x} /></b><small>{said(start)}{x.dur ? `–${said(end)}` : ''}{high >= 40 && about(x) ? ` · ${about(x)}` : ''}</small>
              </button>
              {!x.done && !x.repeat && x.source !== 'module' && <i className="edge" aria-hidden="true" onPointerDown={(e) => { e.stopPropagation(); begin(e, 'length', x) }} />}
            </div>
          )
        })}
        {ghost && <div className="block ghost" style={{ ...(ghost.item && colour(ghost.item)), top: y(ghost.start) + 1, height: Math.max(LOW, ghost.dur / 60 * px) - 2 }}>
          <b>{ghost.item?.title || 'Новое дело'}</b></div>}
        {aim && <i className="aim-line" style={{ top: y(edge) }} aria-hidden="true" />}
        {aim && (
          <output className={`aim${aim.kind === 'length' ? ' under' : ''}`} style={{ top: y(edge) }}>
            {aim.kind === 'length' ? `до ${said(edge)}, ${span(aim.dur)}` : aim.kind === 'new' ? `${said(aim.start)}–${said(aim.start + aim.dur)}` : `на ${said(aim.start)}`}
          </output>
        )}
        {draft && <Draft key={draft.start} {...draft} style={{ top: y(draft.start) + 1, height: Math.max(40, draft.dur / 60 * px) - 3 }} onAdd={onAdd} onClose={() => onDraft(null)} />}
        {now >= from * 60 && <i className="now" style={{ top: y(now) }} aria-hidden="true" />}
      </div>
    </section>
  )
}

const FEW = 5

export function Loose({ items, dnd, onOpen }) {
  const [all, setAll] = useState(false)
  if (!items.length) return null
  const { drag, begin, dragged } = dnd
  return (
    <section className="glass card loose" aria-label="Без даты">
      <div className="top"><h2>Без даты</h2><small>{items.length}</small></div>
      {items.slice(0, all ? undefined : FEW).map((x) => (
        <div key={x.id} className={`take${drag?.item?.id === x.id ? ' lifted' : ''}`} style={{ '--cat': tone(x.section) }} title={plain(x.section)} onPointerDown={(e) => begin(e, 'in', x)}>
          <button type="button" className="grow" onClick={() => !dragged() && onOpen(x)}><Hot card={x} />{x.title}</button>
        </div>
      ))}
      {items.length > FEW && <button type="button" className="chip more" aria-expanded={all} onClick={() => setAll(!all)}>{all ? 'Свернуть' : `Ещё ${items.length - FEW}`}</button>}
      {drag?.kind === 'in' && !drag.over && <div className="carried" style={{ left: drag.x, top: drag.y }}>{drag.item.title}</div>}
    </section>
  )
}
