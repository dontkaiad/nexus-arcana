// The day of Nexus by the hour: a block is a thing, its height is how long it takes. A drag moves it, a drag of its lower edge
// makes it longer, a thing without a time is dragged in from the lists. A finger holds a block for a moment first, so that a scroll stays a scroll.
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { Check } from './Plan.jsx'
import { clock, hours, lay, lengthTo, minutes, moveTo, span, USUAL } from './dayGrid.js'

const HOLD = 320, SLIP = 6

// one drag at a time: { kind: 'move' | 'length' | 'new' | 'in', item, start, dur, over, x, y }
export function useDayDrag(onDrop) {
  const grid = useRef(null)                  // { el, from, px }
  const [drag, setDrag] = useState(null)
  const live = useRef(null)
  const moved = useRef(0)                    // the press that ends a drag opens nothing
  const drop = useRef(onDrop)
  drop.current = onDrop
  const show = (d) => { live.current = d; setDrag(d) }

  const begin = useCallback((e, kind, item) => {
    if (e.button > 0 || live.current) return
    const { clientX: x0, clientY: y0, pointerId, pointerType } = e
    const touch = pointerType !== 'mouse'
    const at = (y) => { const g = grid.current; return g ? g.from * 60 + (y - g.el.getBoundingClientRect().top) / g.px * 60 : 0 }
    const first = item?.time ? minutes(item.time) : 0
    // where in the block, or how far from its end, it was taken
    const grab = kind === 'move' ? at(y0) - first : kind === 'length' ? at(y0) - first - (item.dur || USUAL) : 0
    const place = (x, y) => {
      const g = grid.current
      if (!g) return null
      const box = g.el.getBoundingClientRect()
      const over = kind !== 'in' || (x > box.left - 20 && x < box.right + 20 && y > box.top - 24 && y < box.bottom + 24)
      if (kind === 'length') return { kind, item, start: first, dur: lengthTo(first, at(y) - grab), over: true, x, y }
      if (kind === 'new') {
        const a = moveTo(Math.floor(at(y0) / 30) * 30, STEP_NEW, g.from)
        return { kind, item: null, start: a, dur: Math.max(STEP_NEW, lengthTo(a, at(y))), over: true, x, y }
      }
      const dur = item.dur || USUAL
      return { kind, item, start: moveTo(at(y) - grab - (kind === 'in' ? 10 : 0), dur, g.from), dur, over, x, y }
    }
    let on = false, timer = 0
    const start = (x, y) => { on = true; moved.current = performance.now() + 1e6; show(place(x, y)) }
    const stop = (e2) => {
      clearTimeout(timer)
      removeEventListener('pointermove', move); removeEventListener('pointerup', up); removeEventListener('pointercancel', cancel)
      removeEventListener('touchmove', still); removeEventListener('keydown', key)
      if (on) moved.current = performance.now()
      return e2
    }
    const move = (e2) => {
      if (e2.pointerId !== pointerId) return
      if (on) { show(place(e2.clientX, e2.clientY)); return }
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

function Draft({ start, dur, style, onAdd, onClose }) {
  const [text, setText] = useState('')
  const [busy, setBusy] = useState(false)
  const box = useRef(null)
  useEffect(() => { box.current?.focus({ preventScroll: true }) }, [])
  const add = async () => {
    if (!text.trim() || busy) return onClose()
    setBusy(true)
    if (await onAdd(text.trim(), start, dur)) onClose()
    else setBusy(false)
  }
  return (
    <form className="block draft" style={style} onSubmit={(e) => { e.preventDefault(); add() }} onPointerDown={(e) => e.stopPropagation()}>
      <input ref={box} value={text} disabled={busy} onChange={(e) => setText(e.target.value)} onBlur={add} enterKeyHint="done"
        onKeyDown={(e) => { if (e.key === 'Escape') { e.stopPropagation(); setText(''); onClose() } }}
        placeholder={`Что в ${clock(start)}?`} aria-label={`Новое дело, ${clock(start)}`} />
    </form>
  )
}

const about = (x) => [x.section, x.subtasks?.length ? `${x.subtasks.filter((s) => s.done).length} из ${x.subtasks.length}` : ''].filter(Boolean).join(', ')

export function DayGrid({ items, now, wide, selected, dnd, draft, onDraft, onAdd, onToggle, onOpen }) {
  const { grid, drag, begin, dragged } = dnd
  const timed = items.filter((x) => x.time)
  const free = items.filter((x) => !x.time)
  const [from, to] = hours(timed, now)
  const [px, setPx] = useState(wide ? 42 : 46)
  const el = useRef(null)
  // as high as the window allows, but never so low that an hour cannot be read
  useLayoutEffect(() => {
    if (!wide) { setPx(46); return undefined }
    const fit = () => {
      const top = (el.current?.getBoundingClientRect().top || 0) + (el.current?.closest('.app-scroll')?.scrollTop || 0)
      const shore = parseFloat(document.documentElement.style.getPropertyValue('--shore')) || window.innerHeight * .85
      setPx(Math.round(Math.min(64, Math.max(34, (shore - top - 26) / (to - from)))))
    }
    fit()
    window.addEventListener('resize', fit)
    return () => window.removeEventListener('resize', fit)
  }, [wide, from, to, free.length])
  useLayoutEffect(() => { grid.current = { el: el.current, from, px } })

  const y = (min) => (min / 60 - from) * px
  const least = 27 / px * 60
  const done = items.filter((x) => x.done).length
  const moving = drag && drag.kind !== 'new' && drag.over ? drag : null
  const shown = timed.map((x) => (moving && moving.item.id === x.id ? { ...x, time: clock(moving.start), dur: moving.kind === 'length' ? moving.dur : x.dur } : x))
  const ghost = moving?.kind === 'in' && !shown.some((x) => x.id === moving.item.id) ? moving : drag?.kind === 'new' ? drag : null
  const open = (x) => { if (!dragged()) onOpen(x) }

  return (
    <section className={`glass card plan day${drag ? ' dragging' : ''}`} aria-label="План">
      <div className="top"><h2>План</h2>{items.length > 0 && <small>{done} из {items.length}</small>}</div>
      {!items.length && <p className="empty">На сегодня дел нет</p>}
      {free.length > 0 && (
        <div className="allday">
          {free.map((x) => (
            <div key={x.id} className={`dr${x.done ? ' done' : ''}${selected === x.id ? ' sel' : ''}${drag?.item?.id === x.id ? ' lifted' : ''}`}
              onPointerDown={(e) => !x.done && !x.repeat && begin(e, 'in', x)}>
              <Check done={x.done} disabled={x.done && !!x.repeat} label={x.title} onClick={() => !dragged() && onToggle(x)} />
              <button type="button" className="grow" onClick={() => open(x)}><b>{x.title}</b><small>{about(x)}</small></button>
            </div>
          ))}
        </div>
      )}
      <div ref={el} className="grid" style={{ height: y(to * 60) }}
        onPointerDown={(e) => { if (e.target === e.currentTarget && !draft) begin(e, 'new') }}>
        {Array.from({ length: to - from + 1 }, (_, i) => from + i).map((h) => (
          <i key={h} className="hour" style={{ top: y(h * 60) }} aria-hidden="true"><span>{h % 24}:00</span></i>
        ))}
        {lay(shown, least).map(({ item: x, start, end, lane, lanes }) => {
          const high = Math.max(27, y(end) - y(start)) - 3
          const held = moving?.item.id === x.id
          return (
            <div key={x.id} className={`dr block${x.done ? ' done' : ''}${selected === x.id ? ' sel' : ''}${held ? ' held' : ''}${high < 40 ? ' low' : ''}${end <= now && !x.done ? ' past' : ''}`}
              style={{ top: y(start) + 1, height: high, left: `calc(46px + (100% - 46px) / ${lanes} * ${lane})`, width: `calc((100% - 46px) / ${lanes} - ${lane < lanes - 1 ? 4 : 0}px)` }}
              onPointerDown={(e) => !x.done && !x.repeat && begin(e, 'move', x)}>
              <Check done={x.done} disabled={x.done && !!x.repeat} label={x.title} onClick={() => !dragged() && onToggle(x)} />
              <button type="button" className="grow" onClick={() => open(x)}>
                <b>{x.title}</b><small>{clock(start)}{x.dur ? `–${clock(end)}` : ''}{high >= 40 && about(x) ? ` · ${about(x)}` : ''}</small>
              </button>
              {!x.done && !x.repeat && <i className="edge" aria-hidden="true" onPointerDown={(e) => { e.stopPropagation(); begin(e, 'length', x) }} />}
            </div>
          )
        })}
        {ghost && <div className="block ghost" style={{ top: y(ghost.start) + 1, height: Math.max(27, ghost.dur / 60 * px) - 3 }}>
          <b>{ghost.item?.title || 'Новое дело'}</b><small>{clock(ghost.start)}–{clock(ghost.start + ghost.dur)}</small></div>}
        {drag?.kind === 'length' && <output className="len" style={{ top: y(drag.start + drag.dur) + 4 }}>{span(drag.dur)}</output>}
        {draft && <Draft key={draft.start} {...draft} style={{ top: y(draft.start) + 1, height: Math.max(40, draft.dur / 60 * px) - 3 }} onAdd={onAdd} onClose={() => onDraft(null)} />}
        {now >= from * 60 && <i className="now" style={{ top: y(now) }} aria-hidden="true" />}
      </div>
    </section>
  )
}

const FEW = 5

export function Loose({ items, dnd, onTake, onOpen }) {
  const [all, setAll] = useState(false)
  if (!items.length) return null
  const { drag, begin, dragged } = dnd
  return (
    <section className="glass card loose" aria-label="Без даты">
      <div className="top"><h2>Без даты</h2><small>{items.length}</small></div>
      {items.slice(0, all ? undefined : FEW).map((x) => (
        <div key={x.id} className={`take${drag?.item?.id === x.id ? ' lifted' : ''}`} onPointerDown={(e) => begin(e, 'in', x)}>
          <button type="button" className="grow" onClick={() => !dragged() && onOpen(x)}><b>{x.title}</b><small>{x.section}</small></button>
          <button type="button" className="plus" onPointerDown={(e) => e.stopPropagation()} onClick={() => onTake(x)} aria-label={`На сегодня: ${x.title}`}><i aria-hidden="true">+</i></button>
        </div>
      ))}
      {items.length > FEW && <button type="button" className="chip more" aria-expanded={all} onClick={() => setAll(!all)}>{all ? 'Свернуть' : `Ещё ${items.length - FEW}`}</button>}
      {drag?.kind === 'in' && !drag.over && <div className="carried" style={{ left: drag.x, top: drag.y }}>{drag.item.title}</div>}
    </section>
  )
}
