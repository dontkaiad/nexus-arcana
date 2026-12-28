// The week by the hour, on the computer: seven days in a row, a block is a thing and its height is how long it takes. A drag puts it on
// another day and hour, its lower edge makes it longer; over the hours stands what has a day and no hour.
import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { Check, From, Hot, press } from './Plan.jsx'
import { Draft, topOf, useDayDrag } from './DayGrid.jsx'
import { plain } from './logic.js'
import { hours, lay, nightsOf, nowOn, said, span, tone } from './dayGrid.js'
import { ownerNow } from '../sky/timeOfDay.js'
import { ownerOffset } from '../sky/ownerClock.js'

const AXIS = 42                              // the hours on the left
const LOW = 24, NAMED = 40                   // a block with a length; one without is drawn high enough for its name
const TIMED = 52                             // from this height the hour is written too: in a low block the name is worth more
const TODAY = 1.7                            // how much wider than the others: most things stand there
const FREE = 3                               // of what has no hour, at first
const minuteNow = (night) => { const n = ownerNow(ownerOffset()); return nowOn(n.hour, n.minute, night) }

export function WeekGrid({ data, night, onDrop, onAdd, onTick, onOpen, children }) {
  const { grid, drag, begin, dragged } = useDayDrag((d) => (d.kind === 'new' ? setDraft({ day: d.day, start: d.start, dur: d.dur }) : onDrop(d)), night)
  const [draft, setDraft] = useState(null)
  const [early, setEarly] = useState(false)
  const [all, setAll] = useState(false)
  const [now, setNow] = useState(() => minuteNow(night))
  useEffect(() => { const t = setInterval(() => setNow(minuteNow(night)), 30000); return () => clearInterval(t) }, [night])
  const el = useRef(null), strip = useRef(null)
  const days = night ? data.days : nightsOf(data.days)
  const timed = days.flatMap((d) => d.items.filter((x) => x.time))
  const [first, to] = hours(timed, (night ? 17 : 10) * 60, night)
  const from = early ? (night ? 12 : 6) : first
  const [px, setPx] = useState(34)
  // where each column begins, in parts of the width
  const parts = days.map((d) => (d.date === data.today ? TODAY : 1))
  const sum = parts.reduce((a, b) => a + b, 0)
  const edges = parts.reduce((a, p) => [...a, a.at(-1) + p / sum], [0])
  const at = (f) => `calc(${AXIS}px + (100% - ${AXIS}px) * ${f})`
  const columns = { gridTemplateColumns: `${AXIS}px ${parts.map((p) => `minmax(0, ${p}fr)`).join(' ')}` }
  const free = days.map((d) => d.items.filter((x) => !x.time))
  const rows = Math.max(0, ...free.map((f) => f.length))
  useLayoutEffect(() => {
    const fit = () => {
      if (!el.current) return
      const shore = parseFloat(document.documentElement.style.getPropertyValue('--shore')) || window.innerHeight * .8
      setPx(Math.round(Math.min(60, Math.max(30, (shore - topOf(el.current) - 20) / (to - from)))))
    }
    fit()
    const settle = new ResizeObserver(fit)
    for (const x of [strip.current, ...document.querySelectorAll('.app-header, .topline')]) if (x) settle.observe(x)
    window.addEventListener('resize', fit)
    return () => { settle.disconnect(); window.removeEventListener('resize', fit) }
  }, [from, to])
  useLayoutEffect(() => { grid.current = { el: el.current, strip: strip.current, from, px, axis: AXIS, edges, days: days.map((d) => d.date) } })

  const y = (min) => (min / 60 - from) * px
  const least = (x) => (x.dur ? LOW : NAMED) / px * 60
  const wide = (i, lane = 0, lanes = 1) => ({ left: `calc(${AXIS}px + (100% - ${AXIS}px) * ${edges[i] + (edges[i + 1] - edges[i]) * lane / lanes} + 2px)`, width: `calc((100% - ${AXIS}px) * ${(edges[i + 1] - edges[i]) / lanes} - 4px)` })
  const moving = drag && drag.kind !== 'new' && drag.over ? drag : null
  const itemsOf = (d) => {
    const own = d.items.filter((x) => x.time && !(moving && moving.item.id === x.id))
    if (!moving || moving.free || moving.day !== d.date) return own
    return [...own, { ...moving.item, at: moving.start, dur: moving.kind === 'length' ? moving.dur : moving.item.dur }]
  }
  const open = (x) => { if (!dragged()) onOpen(x) }
  // what only rings on this day belongs to another one: a drag would move that day
  const stays = (x, day) => x.source === 'module' ? !x.movable : x.done || (night ? !!x.repeat : !!x.ahead) || !!x.fixed || (!night && !x.late && !!x.date && x.date !== day)
  const look = (x) => ({ '--cat': tone(x.section) })
  const aim = drag?.over && !drag.free ? drag : null
  const edge = aim && (aim.kind === 'length' ? aim.start + aim.dur : aim.start)
  const col = aim ? days.findIndex((d) => d.date === aim.day) : -1

  return (
    <div className={`wg${drag ? ' dragging' : ''}`}>
      <div ref={strip} className="wg-top" style={columns}>
        <span className="wg-more">
          <button type="button" className="chip" aria-expanded={early} onClick={() => setEarly(!early)}>{early ? 'с дел' : 'раньше'}</button>
        </span>
        {days.map((d, i) => {
          const today = d.date === data.today
          return (
            <div key={d.date} data-day={d.date} role="group" aria-label={`${d.name}, ${d.day}`} className={`wg-head${today ? ' today' : ''}${drag?.free && drag.day === d.date ? ' aimed' : ''}`}>
              <h3>{d.name}<b>{d.day.split(' ')[0]}</b></h3>
              {free[i].slice(0, all ? undefined : FREE).map((x) => (
                <div key={x.id} className={`wk-item${press(x)}${x.done ? ' done' : ''}${drag?.item?.id === x.id ? ' lifted' : ''}${stays(x, d.date) ? ' stays' : ''}`} style={look(x)} title={`${x.title}\n${plain(x.section)}`}
                  onPointerDown={(e) => !stays(x, d.date) && begin(e, 'in', x)}>
                  {today && <Check done={x.done} disabled={x.done && !!x.repeat} label={x.title} onClick={() => !dragged() && onTick(x)} />}
                  <button type="button" className="grow" onClick={() => open(x)}><span className="wk-text"><b><Hot card={x} />{x.title}</b></span></button>
                </div>
              ))}
              {free[i].length > FREE && !all && <button type="button" className="chip more" onClick={() => setAll(true)}>Ещё {free[i].length - FREE}</button>}
            </div>
          )
        })}
      </div>
      {all && rows > FREE && <button type="button" className="chip more" onClick={() => setAll(false)}>Свернуть</button>}
      <div ref={el} className="wg-grid" style={{ height: y(to * 60) }} onPointerDown={(e) => { if (e.target === e.currentTarget && !draft && e.clientX - e.currentTarget.getBoundingClientRect().left > AXIS) begin(e, 'new') }}>
        {Array.from({ length: to - from + 1 }, (_, i) => from + i).map((h) => <i key={h} className="hour" style={{ top: y(h * 60) }} aria-hidden="true"><span>{h % 24}:00</span></i>)}
        {days.map((d, i) => <i key={d.date} className={`wg-col${d.date === data.today ? ' today' : ''}${col === i ? ' aimed' : ''}`} style={wide(i)} aria-hidden="true" />)}
        {days.map((d, i) => lay(itemsOf(d), least, night).map(({ item: x, start, shown, end, lane, lanes }) => {
          const today = d.date === data.today
          const high = Math.max(x.dur ? LOW : NAMED, y(end) - y(shown)) - 2
          return (
            <div key={x.id} data-on={d.date} className={`wg-block${press(x)}${x.done ? ' done' : ''}${moving?.item.id === x.id ? ' held' : ''}${stays(x, d.date) ? ' stays' : ''}`}
              title={`${said(start)}${x.dur ? `–${said(end)}` : ''} ${x.title}\n${x.from || plain(x.section)}`} style={{ ...look(x), ...wide(i, lane, lanes), top: y(shown) + 1, height: high, '--lines': Math.max(1, Math.floor((high - 5 - (high < TIMED ? 0 : 15)) / 16)) }}
              onPointerDown={(e) => !stays(x, d.date) && begin(e, 'move', x)}>
              <button type="button" className="grow" onClick={() => open(x)}>{high >= TIMED && <time>{said(start)}{x.dur && lanes === 1 ? `–${said(end)}` : ''}</time>}<b><Hot card={x} />{x.title}<From card={x} /></b></button>
              {(x.source === 'module' ? x.open : today) && lanes === 1 && <Check done={x.done} disabled={x.done && !!x.repeat} label={x.title} onClick={() => !dragged() && onTick(x)} />}
              {!x.done && !x.repeat && !x.fixed && x.source !== 'module' && <i className="edge" aria-hidden="true" onPointerDown={(e) => { e.stopPropagation(); begin(e, 'length', x) }} />}
            </div>
          )
        }))}
        {drag?.kind === 'new' && col >= 0 && <div className="wg-block ghost" style={{ ...wide(col), top: y(drag.start) + 1, height: Math.max(LOW, drag.dur / 60 * px) - 2 }} />}
        {aim && <output className={`aim${aim.kind === 'length' ? ' under' : ''}${col > 4 ? ' left' : ''}`} style={{ top: y(edge), left: at(edges[col > 4 ? col + 1 : col]) }}>
          {aim.kind === 'length' ? `до ${said(edge)}, ${span(aim.dur)}` : aim.kind === 'new' ? `${said(aim.start)}–${said(aim.start + aim.dur)}` : `${days[col].name}, ${said(aim.start)}`}</output>}
        {draft && <Draft key={`${draft.day}${draft.start}`} {...draft} style={{ ...wide(days.findIndex((d) => d.date === draft.day)), top: y(draft.start) + 1, height: Math.max(40, draft.dur / 60 * px) - 3 }}
          onAdd={(text, start, dur) => onAdd(text, draft.day, start, dur)} onClose={() => setDraft(null)} />}
        {days[0].date === data.today && now >= from * 60 && <i className="now" style={{ top: y(now), ...wide(0) }} aria-hidden="true" />}
      </div>
      {children(drag, (e, x) => begin(e, 'in', x), dragged)}
      {drag?.item && (!drag.over || drag.free) && createPortal(<div className="carried" style={{ left: drag.x, top: drag.y }}>{drag.item.title}</div>, document.querySelector('.app-shell') || document.body)}
    </div>
  )
}
