// «Заря»: the owner's side of booking, one screen for both modes. Nexus shows the meetings, Arcana the consultations;
// the hours are common, and what belongs to the other side is only «занято». Requests, the keys already given, the hours of the week, one-off windows,
// days away, meeting types and history. All through /api/booking/*; the week's arithmetic is windows.js.
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { apiDelete, apiGet, apiPatch, apiPost } from '../api'
import { load, useData } from '../data/store.js'
import { notify } from '../data/notice.js'
import { Skeleton } from '../ui/primitives.jsx'
import { ownerOffset } from '../sky/ownerClock.js'
import { ownerNow } from '../sky/timeOfDay.js'
import { useWide } from '../shell/useWide.js'
import { cellState, change, offsetName, ownerZone, paint, requests, shownHours, span, hhmm, weekly, whole } from './windows.js'
import './booking.css'

const API = '/api/booking'
const PATHS = { requests: `${API}/requests`, windows: `${API}/availability`, blocks: `${API}/blocks`, types: `${API}/meeting-types`, history: `${API}/history` }
const DAYS = ['пн', 'вт', 'ср', 'чт', 'пт', 'сб', 'вс']
const BRUSHES = [['friends', 'Встреча'], ['arcana', 'Консультация']]
const KIND = { friends: 'Встреча', arcana: 'Консультация' }
const STATUS = {
  pending: 'ждёт ответа', confirmed: 'с ключом', declined: 'отказано',
  cancelled_by_owner: 'отменено мной', cancelled_by_requester: 'отменил гость',
}

// an instant in the owner's zone
const at = (iso, offset) => new Date(new Date(iso).getTime() + offset * 3600000)
const say = (iso, offset, opts) => at(iso, offset).toLocaleString('ru-RU', { timeZone: 'UTC', ...opts })
const when = (iso, offset) => say(iso, offset, { weekday: 'short', day: 'numeric', month: 'long', hour: '2-digit', minute: '2-digit' })
const short = (iso, offset) => `${say(iso, offset, { weekday: 'short' })}, ${say(iso, offset, { hour: '2-digit', minute: '2-digit' })}`
const day = (iso, offset) => say(iso, offset, { day: 'numeric', month: 'long' })
const inputDate = (iso, offset) => at(iso, offset).toISOString().slice(0, 10)
const inputTime = (iso, offset) => at(iso, offset).toISOString().slice(11, 16)
const dateName = (d) => new Date(`${d}T00:00:00Z`).toLocaleDateString('ru-RU', { timeZone: 'UTC', weekday: 'short', day: 'numeric', month: 'long' })

const send = (op) => {
  if (op.method === 'DELETE') return apiDelete(`${PATHS.windows}/${op.id}`)
  if (op.method === 'PATCH') return apiPatch(`${PATHS.windows}/${op.id}`, op.body)
  return apiPost(PATHS.windows, op.body)
}

// one request with the notice of a failure; true when the server has taken it
async function tried(run, taken = 'Это время уже занято') {
  try { await run(); return true } catch (e) {
    notify(e?.status === 409 ? taken : 'Не получилось, попробуй ещё раз')
    return false
  }
}

function Loaded({ path, children }) {
  const { data, error } = useData(path)
  if (data) return children(data)
  if (!error) return <Skeleton />
  return <p>Не получилось загрузить. <button type="button" className="bk-link" onClick={() => load(path)}>Повторить</button></p>
}

// a button that asks once more before it does what cannot be taken back
function Sure({ children, sure, onYes, className = 'btn' }) {
  const [asked, setAsked] = useState(false)
  useEffect(() => { if (!asked) return undefined; const t = setTimeout(() => setAsked(false), 4000); return () => clearTimeout(t) }, [asked])
  return <button type="button" className={className} onClick={() => (asked ? onYes() : setAsked(true))}>{asked ? sure : children}</button>
}

function Move({ booking, offset, onDone }) {
  const [date, setDate] = useState(inputDate(booking.start, offset))
  const [time, setTime] = useState(inputTime(booking.start, offset))
  const [hours, setHours] = useState(booking.hours || 1)
  const go = async (e) => {
    e.preventDefault()
    const body = { start: `${date}T${time}:00${offsetName(offset)}`, hours: Number(hours) }
    if (await tried(() => apiPost(`${API}/${booking.id}/reschedule`, body))) { load(PATHS.requests); load(PATHS.history); onDone() }
  }
  return (
    <form className="bk-form" onSubmit={go}>
      <label>День<input type="date" required value={date} onChange={(e) => setDate(e.target.value)} /></label>
      <label>Время<input type="time" required value={time} onChange={(e) => setTime(e.target.value)} /></label>
      <label>Часов<input type="number" required min="0.5" max="12" step="0.5" value={hours} onChange={(e) => setHours(e.target.value)} /></label>
      <button type="submit" className="btn go">Перенести</button>
    </form>
  )
}

const who = (r, types) => {
  const type = types?.find((t) => t.id === r.meeting_type_id)
  return `${r.requester_name}, ${(type?.title || KIND[r.context] || '').toLowerCase()}`
}

function Asking({ list, types, offset }) {
  const [said, setSaid] = useState('')
  const [busy, setBusy] = useState(null)
  const decide = async (r, yes) => {
    setBusy(r.id); setSaid('')
    let answer
    if (await tried(async () => { answer = await apiPost(`${API}/requests/${r.id}/${yes ? 'confirm' : 'decline'}`) })) {
      setSaid(yes
        ? `Ключ отдан: ${r.requester_name}. ${answer?.zarya_dm_sent ? 'Заря уже написала.' : 'Написать Заря не смогла, ответь сама.'}`
        : 'Заря извинится за тебя и предложит другие дни.')
    }
    setBusy(null); load(PATHS.requests)
  }
  return (
    <section className="glass card bk-card" aria-label="Просят ключ">
      <h3>Просят ключ</h3>
      {list.length === 0 && !said && <p className="bk-soft">Никто не ждёт ответа</p>}
      {list.map((r) => (
        <article key={r.id} className="bk-ask">
          <div>
            <b>{who(r, types)}</b>
            <span>{when(r.start, offset)}</span>
            {r.note && <span className="bk-soft">«{r.note}»</span>}
            {r.contact && <span className="bk-soft">Ответить: {r.contact}</span>}
          </div>
          <div className="btns">
            <button type="button" className="btn go" disabled={busy === r.id} onClick={() => decide(r, true)}>Дать ключ</button>
            <button type="button" className="btn" disabled={busy === r.id} onClick={() => decide(r, false)}>Отказать</button>
          </div>
        </article>
      ))}
      {said && <p role="status" className="bk-said">{said}</p>}
    </section>
  )
}

function Given({ list, types, offset }) {
  const [open, setOpen] = useState(null)
  const cancel = async (r) => {
    if (await tried(() => apiPost(`${API}/${r.token}/cancel`))) { setOpen(null); load(PATHS.requests); load(PATHS.history) }
  }
  return (
    <section className="glass card bk-card" aria-label="Уже с ключом">
      <h3>Уже с ключом</h3>
      {list.length === 0 && <p className="bk-soft">Пока никого</p>}
      {list.slice(0, 8).map((r) => (
        <div key={r.id}>
          <button type="button" className="bk-row" aria-expanded={open === r.id} onClick={() => setOpen(open === r.id ? null : r.id)}>
            <span className="bk-when"><b>{short(r.start, offset)}</b><small>{day(r.start, offset)}</small></span>
            <span>{r.requester_name}, {(r.note || KIND[r.context]).toLowerCase()}</span>
          </button>
          {open === r.id && (
            <div className="bk-open">
              <span className="bk-soft">{who(r, types)}{r.contact ? `. Ответить: ${r.contact}` : ''}</span>
              <Move booking={r} offset={offset} onDone={() => setOpen(null)} />
              <Sure sure="Точно отменить?" onYes={() => cancel(r)}>Отменить запись</Sure>
            </div>
          )}
        </div>
      ))}
    </section>
  )
}

const cellName = (state) => (state.odd.length ? 'окно не по часам' : state.kinds.map((k) => KIND[k].toLowerCase()).join(' и ') || 'закрыто')

function Week({ side, rows, offset, dates, onDates }) {
  const wide = useWide()
  const [brush, setBrush] = useState(side)
  const [all, setAll] = useState(false)
  const [today] = useState(() => (new Date(`${ownerNow(offset).date}T00:00:00Z`).getUTCDay() + 6) % 7)
  const [one, setOne] = useState(today)
  const [stroke, setStroke] = useState(null)          // { cells: Set of "day-hour", clear }
  const [pending, setPending] = useState(null)        // rows as they will be, while the server is being told
  const [past, setPast] = useState([])                // changes that can be taken back, the newest last
  const [note, setNote] = useState('')
  const live = useRef(null)
  live.current = stroke

  const shown = pending || rows
  const hours = shownHours(rows, offset, all)
  const days = wide ? [0, 1, 2, 3, 4, 5, 6] : [one]
  const preview = useMemo(() => {
    if (!stroke) return shown
    return paint(shown, offset, brush, [...stroke.cells].map(parse), stroke.clear).rows
  }, [shown, stroke, offset, brush])

  // the change on the screen at once, then told to the server; what stands there now is asked first
  const apply = useCallback(async (from, to) => {
    let ok = false
    try {
      const { windows } = await apiGet(PATHS.windows)
      for (const op of requests(windows, from, to)) await send(op)
      ok = true
    } catch { notify('Окна не сохранились, попробуй ещё раз') }
    await load(PATHS.windows)
    setPending(null)
    return ok
  }, [])

  const commit = useCallback(async (cells, clear) => {
    const { rows: next, locked } = paint(rows, offset, brush, cells, clear)
    setNote(locked.length ? 'Окно не по целым часам я не трогаю: убери его ниже целиком.' : '')
    const made = change(weekly(rows), weekly(next))
    if (!made.removed.length && !made.added.length) return
    setPending(next)
    if (await apply(made.removed, made.added)) setPast((p) => [...p, made].slice(-20))
  }, [rows, offset, brush, apply])

  const back = async () => {
    const made = past[past.length - 1]
    setNote('')
    setPending(rows)
    if (await apply(made.added, made.removed)) setPast((p) => p.slice(0, -1))
  }

  const start = (cell, e) => {
    if (pending || e.button > 0) return
    e.preventDefault()
    e.currentTarget.releasePointerCapture?.(e.pointerId)       // so that a drag reaches the other cells
    setStroke({ cells: new Set([key(cell)]), clear: cellState(rows, offset, cell).kinds.includes(brush) })
  }
  const over = (e) => {
    if (!live.current) return
    const k = document.elementFromPoint(e.clientX, e.clientY)?.closest('[data-cell]')?.dataset.cell
    if (k && !live.current.cells.has(k)) setStroke((s) => s && { ...s, cells: new Set([...s.cells, k]) })
  }
  useEffect(() => {
    if (!stroke) return undefined
    const end = () => {
      const s = live.current
      setStroke(null)
      if (s) commit([...s.cells].map(parse), s.clear)
    }
    const drop = () => setStroke(null)
    window.addEventListener('pointerup', end)
    window.addEventListener('pointercancel', drop)
    return () => { window.removeEventListener('pointerup', end); window.removeEventListener('pointercancel', drop) }
  }, [!!stroke, commit]) // eslint-disable-line react-hooks/exhaustive-deps

  const odd = weekly(rows).filter((r) => !whole(r, offset))
  const off = rows.filter((r) => r.weekday !== null && r.active === false)
  const oddText = (r) => {
    const [a, b] = span(r, offset)
    return `${DAYS[((Math.floor(a / 1440) % 7) + 7) % 7]} ${hhmm(a % 1440)}–${hhmm(b % 1440)}, ${KIND[r.context].toLowerCase()}`
  }

  return (
    <section className="glass card bk-card bk-week" aria-label="Когда ключи висят">
      <div className="bk-head">
        <h3>Когда ключи висят</h3>
        <div role="group" aria-label="Чем красишь" className="bk-brushes">
          {BRUSHES.map(([id, name]) => <button key={id} type="button" className={`bk-brush ${id}`} aria-pressed={brush === id} onClick={() => setBrush(id)}>{name}</button>)}
        </div>
      </div>
      {!wide && (
        <div className="bk-days" role="group" aria-label="День недели">
          {DAYS.map((d, i) => {
            const has = hours.some((hour) => cellState(preview, offset, { day: i, hour }).kinds.length)
            return <button key={d} type="button" aria-pressed={one === i} className={has ? 'has' : ''} onClick={() => setOne(i)}>{d}</button>
          })}
        </div>
      )}
      <div className="bk-grid" style={{ '--cols': days.length }} onPointerMove={over} aria-busy={!!pending}>
        {wide && <span />}
        {wide && days.map((d) => <span key={d} className="bk-dayname">{DAYS[d]}</span>)}
        {!wide && <span />}
        {!wide && <span className="bk-dayname">{DAYS[one]}</span>}
        {hours.map((hour) => [
          <span key={`h${hour}`} className="bk-hour">{hour}:00</span>,
          ...days.map((d) => {
            const cell = { day: d, hour }
            const state = cellState(preview, offset, cell)
            return (
              <button key={key(cell)} type="button" data-cell={key(cell)} className={`bk-cell ${state.kinds.join(' ')}${state.odd.length ? ' odd' : ''}`}
                aria-pressed={state.kinds.includes(brush)} aria-label={`${DAYS[d]} ${hour}:00, ${cellName(state)}`}
                onPointerDown={(e) => start(cell, e)}
                onClick={(e) => { if (e.detail === 0 && !pending) commit([cell], state.kinds.includes(brush)) }} />
            )
          }),
        ])}
      </div>
      <div className="bk-under">
        <p className="bk-soft">Повторяется каждую неделю. Занятое время Заря убирает сама.</p>
        <div className="bk-tools">
          {past.length > 0 && <button type="button" className="bk-small" disabled={!!pending} onClick={back}>Отменить</button>}
          <button type="button" className="bk-small" aria-pressed={all} onClick={() => setAll(!all)}>Все часы</button>
          <button type="button" className="bk-small" aria-expanded={dates} onClick={onDates}>Меня не будет</button>
        </div>
      </div>
      {note && <p role="status" className="bk-said">{note}</p>}
      {[...odd.map((r) => [r, oddText(r)]), ...off.map((r) => [r, `${DAYS[r.weekday]} ${r.start_time}–${r.end_time}, выключено`])].map(([r, text]) => (
        <div key={r.id} className="bk-item">
          <span>{text}</span>
          <Sure className="bk-small" sure="Точно убрать?" onYes={async () => { await tried(() => apiDelete(`${PATHS.windows}/${r.id}`)); load(PATHS.windows) }}>Убрать</Sure>
        </div>
      ))}
    </section>
  )
}
const key = (c) => `${c.day}-${c.hour}`
const parse = (k) => { const [d, h] = k.split('-').map(Number); return { day: d, hour: h } }

// one-off windows: «только 9 января»
function OneOff({ side, rows, offset }) {
  const today = ownerNow(offset).date
  const [form, setForm] = useState({ context: side, date: '', from: '14:00', to: '18:00' })
  const [edit, setEdit] = useState(null)
  const list = rows.filter((r) => r.specific_date && r.specific_date >= today).sort((a, b) => (a.specific_date + a.start_time).localeCompare(b.specific_date + b.start_time))
  const set = (k) => (e) => setForm({ ...form, [k]: e.target.value })
  const save = async (e) => {
    e.preventDefault()
    if (form.to <= form.from) { notify('Конец раньше начала'); return }
    const body = { context: form.context, specific_date: form.date, start_time: form.from, end_time: form.to }
    const ok = await tried(() => (edit ? apiPatch(`${PATHS.windows}/${edit}`, body) : apiPost(PATHS.windows, { ...body, tz: ownerZone(offset) })))
    if (ok) { setEdit(null); setForm({ ...form, date: '' }) }
    load(PATHS.windows)
  }
  return (
    <div className="bk-part">
      <h4>Разовые окна</h4>
      {list.length === 0 && <p className="bk-soft">Разовых окон нет</p>}
      {list.map((r) => (
        <div key={r.id} className="bk-item">
          <span>только {dateName(r.specific_date)}, {r.start_time}–{r.end_time}, {KIND[r.context].toLowerCase()}{r.active === false ? ', выключено' : ''}</span>
          <span className="bk-tools">
            <button type="button" className="bk-small" onClick={() => { setEdit(r.id); setForm({ context: r.context, date: r.specific_date, from: r.start_time, to: r.end_time }) }}>Изменить</button>
            <Sure className="bk-small" sure="Точно убрать?" onYes={async () => { await tried(() => apiDelete(`${PATHS.windows}/${r.id}`)); load(PATHS.windows) }}>Убрать</Sure>
          </span>
        </div>
      ))}
      <form className="bk-form" onSubmit={save} aria-label="Разовое окно">
        <label>Для чего<select value={form.context} onChange={set('context')}>{BRUSHES.map(([id, name]) => <option key={id} value={id}>{name}</option>)}</select></label>
        <label>День<input type="date" required min={today} value={form.date} onChange={set('date')} /></label>
        <label>С<input type="time" required value={form.from} onChange={set('from')} /></label>
        <label>До<input type="time" required value={form.to} onChange={set('to')} /></label>
        <button type="submit" className="btn go">{edit ? 'Сохранить' : 'Повесить ключ'}</button>
      </form>
    </div>
  )
}

function Away({ blocks, offset }) {
  const today = ownerNow(offset).date
  const [form, setForm] = useState({ from: '', to: '', reason: '' })
  const [edit, setEdit] = useState(null)
  const set = (k) => (e) => setForm({ ...form, [k]: e.target.value })
  const zone = offsetName(offset)
  const list = blocks.filter((b) => inputDate(b.end_at, offset) >= today).sort((a, b) => a.start_at.localeCompare(b.start_at))
  const save = async (e) => {
    e.preventDefault()
    const to = form.to || form.from
    if (to < form.from) { notify('Конец раньше начала'); return }
    const body = { start: `${form.from}T00:00:00${zone}`, end: `${to}T23:59:00${zone}`, reason: form.reason }
    const ok = await tried(() => (edit ? apiPatch(`${PATHS.blocks}/${edit}`, body) : apiPost(PATHS.blocks, body)))
    if (ok) { setEdit(null); setForm({ from: '', to: '', reason: '' }) }
    load(PATHS.blocks)
  }
  return (
    <div className="bk-part">
      <h4>Меня не будет</h4>
      {list.length === 0 && <p className="bk-soft">Ничего не отмечено</p>}
      {list.map((b) => (
        <div key={b.id} className="bk-item">
          <span>{day(b.start_at, offset)}{inputDate(b.start_at, offset) === inputDate(b.end_at, offset) ? '' : ` – ${day(b.end_at, offset)}`}{b.reason ? `, ${b.reason}` : ''}</span>
          <span className="bk-tools">
            <button type="button" className="bk-small" onClick={() => { setEdit(b.id); setForm({ from: inputDate(b.start_at, offset), to: inputDate(b.end_at, offset), reason: b.reason || '' }) }}>Изменить</button>
            <Sure className="bk-small" sure="Точно убрать?" onYes={async () => { await tried(() => apiDelete(`${PATHS.blocks}/${b.id}`)); load(PATHS.blocks) }}>Убрать</Sure>
          </span>
        </div>
      ))}
      <form className="bk-form" onSubmit={save} aria-label="Меня не будет">
        <label>С дня<input type="date" required value={form.from} onChange={set('from')} /></label>
        <label>По день<input type="date" min={form.from} value={form.to} onChange={set('to')} /></label>
        <label className="grow">Почему<input type="text" value={form.reason} maxLength={120} onChange={set('reason')} /></label>
        <button type="submit" className="btn go">{edit ? 'Сохранить' : 'Отметить'}</button>
      </form>
    </div>
  )
}

function Types({ side, types }) {
  const [form, setForm] = useState({ title: '', duration: 60 })
  const [edit, setEdit] = useState(null)
  const set = (k) => (e) => setForm({ ...form, [k]: e.target.value })
  const save = async (e) => {
    e.preventDefault()
    const body = { title: form.title.trim(), duration_min: Number(form.duration) }
    if (!body.title) return
    const ok = await tried(() => (edit
      ? apiPatch(`${PATHS.types}/${edit}`, body)
      : apiPost(PATHS.types, { ...body, context: side, slug: `t-${Date.now().toString(36)}` })))
    if (ok) { setEdit(null); setForm({ ...form, title: '' }) }
    load(PATHS.types)
  }
  return (
    <div className="bk-part">
      {types.length === 0 && <p className="bk-soft">Типов нет</p>}
      {types.map((t) => (
        <div key={t.id} className="bk-item">
          <span>{t.title || t.slug}, {t.duration_min} мин</span>
          <span className="bk-tools">
            <button type="button" className="bk-small" onClick={() => { setEdit(t.id); setForm({ title: t.title, duration: t.duration_min }) }}>Изменить</button>
            <Sure className="bk-small" sure="Точно убрать?" onYes={async () => { await tried(() => apiDelete(`${PATHS.types}/${t.id}`)); load(PATHS.types) }}>Убрать</Sure>
          </span>
        </div>
      ))}
      <form className="bk-form" onSubmit={save} aria-label="Тип встречи">
        <label className="grow">Название<input type="text" required value={form.title} maxLength={60} onChange={set('title')} /></label>
        <label>Минут<input type="number" required min="15" max="720" step="15" value={form.duration} onChange={set('duration')} /></label>
        <button type="submit" className="btn go">{edit ? 'Сохранить' : 'Добавить'}</button>
      </form>
    </div>
  )
}

function History({ list, offset }) {
  const [open, setOpen] = useState(null)
  if (!list.length) return <p className="bk-soft">Броней пока не было</p>
  return (
    <div className="bk-part">
      {list.map((r) => (
        <div key={r.id}>
          <div className="bk-item">
            <span>{when(r.start, offset)}, {r.requester_name}{r.note ? `, «${r.note}»` : ''}<small>{STATUS[r.status] || r.status}</small></span>
            {['pending', 'confirmed'].includes(r.status) && <button type="button" className="bk-small" aria-expanded={open === r.id} onClick={() => setOpen(open === r.id ? null : r.id)}>Перенести</button>}
          </div>
          {open === r.id && <Move booking={r} offset={offset} onDone={() => setOpen(null)} />}
        </div>
      ))}
    </div>
  )
}

// what takes her time in the coming weeks, as the site's calendar shows it to her
function Busy({ side, events, offset }) {
  const byDay = new Map()
  for (const e of [...events].sort((a, b) => a.start.localeCompare(b.start))) {
    const d = inputDate(e.start, offset)
    if (d < ownerNow(offset).date) continue
    if (!byDay.has(d)) byDay.set(d, [])
    byDay.get(d).push(e)
  }
  if (!byDay.size) return <p className="bk-soft">Ничего не занято</p>
  return (
    <div className="bk-part">
      {[...byDay].map(([d, list]) => (
        <div key={d}>
          <h4>{dateName(d)}</h4>
          {list.map((e, i) => (
            <div key={i} className="bk-item">
              <span>{e.allDay ? 'весь день' : `${inputTime(e.start, offset)}–${inputTime(e.end, offset)}`}, {(!e.side || e.side === side) && e.title ? e.title : 'занято'}</span>
            </div>
          ))}
        </div>
      ))}
    </div>
  )
}

// «a line at the bottom, opened when needed»: nothing is asked until then
function Fold({ name, children }) {
  const [open, setOpen] = useState(false)
  return (
    <div className="bk-fold">
      <button type="button" className="bk-row" aria-expanded={open} onClick={() => setOpen(!open)}><b>{name}</b><span aria-hidden="true">{open ? '−' : '+'}</span></button>
      {open && children}
    </div>
  )
}

// what the meetings' side says about the consultations: that someone waits, never who
function Elsewhere({ onOpen }) {
  return (
    <section className="glass card bk-card" aria-label="Заявка в Аркане">
      <button type="button" className="btn" onClick={onOpen}>В Аркане ждёт заявка</button>
    </section>
  )
}

export default function Booking({ side, openPractice }) {
  const { data: today } = useData('/api/day?mode=nexus')
  const offset = typeof today?.tz_offset === 'number' ? today.tz_offset : ownerOffset() ?? 3
  const { data: types } = useData(PATHS.types)
  const [dates, setDates] = useState(false)             // the one-off windows and the days away, opened by their button
  return (
    <div className="bk">
      <div className="bk-side">
        <Loaded path={PATHS.requests}>{({ requests: list }) => (<>
          {side === 'arcana'
            ? <Asking list={list.filter((r) => r.status === 'pending' && r.context === side)} types={types?.types} offset={offset} />
            : list.some((r) => r.status === 'pending' && r.context !== side) && <Elsewhere onOpen={openPractice} />}
          <Given list={list.filter((r) => r.status === 'confirmed' && r.context === side)} types={types?.types} offset={offset} />
        </>)}</Loaded>
      </div>
      <div className="bk-main">
        <Loaded path={PATHS.windows}>{({ windows }) => (<>
          <Week side={side} rows={windows} offset={offset} dates={dates} onDates={() => setDates(!dates)} />
          {dates && (
            <section className="glass card bk-card" aria-label="По датам">
              <Loaded path={PATHS.blocks}>{({ blocks }) => <Away blocks={blocks} offset={offset} />}</Loaded>
              <OneOff side={side} rows={windows} offset={offset} />
            </section>
          )}
        </>)}</Loaded>
        <section className="glass card bk-card" aria-label="Ещё">
          <Fold name={side === 'arcana' ? 'Виды консультаций' : 'Типы встреч'}><Loaded path={PATHS.types}>{({ types: all }) => <Types side={side} types={all.filter((t) => t.context === side && t.active !== false)} />}</Loaded></Fold>
          <Fold name="История"><Loaded path={PATHS.history}>{({ bookings }) => <History list={bookings.filter((r) => r.context === side)} offset={offset} />}</Loaded></Fold>
          <Fold name="Что занято"><Loaded path={`${API}/calendar?days=45&back=7`}>{({ events }) => <Busy side={side} events={events} offset={offset} />}</Loaded></Fold>
          <a className="bk-link" href="https://booking.heylark.dev">Открыть сайт Зари</a>
        </section>
      </div>
    </div>
  )
}
