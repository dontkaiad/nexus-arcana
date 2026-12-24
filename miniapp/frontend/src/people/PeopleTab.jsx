import { ErrorBox } from '../ui/primitives.jsx'
import { createPortal } from 'react-dom'
import { Icon } from '../shell/Brain.jsx'
import React, { useEffect, useState } from 'react'
import { useBackLayer } from '../shell/layers.js'
import { Search, X } from 'lucide-react'
import PersonCard, { Header } from './PersonCard'
import ReviewMode from './ReviewMode'
import PersonCreate from './PersonCreate'
import { Btn, Chip, Note, SourceLinks, inputStyle } from './parts'
import { aliasDisputes, listPeople } from './peopleApi'
import { fmtBirthday, fs, pendingOf, plural, primaryColors, redText } from './ui'

const FILTERS = [
  { k: 'all', l: 'Все', status: undefined },
  { k: 'pending', l: 'На проверке', status: 'pending' },
  { k: 'confirmed', l: <Icon name="chk" />, label: 'Подтверждённые', status: 'confirmed' },
  { k: 'rejected', l: 'Отклонённые', status: 'rejected' },
]

// Раздел «Люди»: полноэкранный оверлей над Mini App (7-я вкладка в нижней панели на 375px
// не помещается). Список → «Разобрать» (ReviewMode) или карточка человека.
// `Sheet` и тема `s` приходят из App.jsx (props; сами компоненты — ui/primitives.jsx, theme.js) — циклического импорта нет.
// initialReviewId — сразу «Разобрать по одному» для этой карточки (вход из раздела «Я» в Памяти); выход из разбора закрывает оверлей.
export default function PeopleTab({ s, Sheet, onClose, onChanged, inline, titleSlot, initialId, initialReviewId, onOpenClient }) {
  const [view, setView] = useState(initialReviewId ? { name: 'review', only: initialReviewId } : initialId ? { name: 'card', id: initialId } : { name: 'list' })
  const [filter, setFilter] = useState('all')
  const [q, setQ] = useState('')
  const [searchOpen, setSearchOpen] = useState(false)
  const [dq, setDq] = useState('')
  const [rows, setRows] = useState(null)
  const [pendingTotal, setPendingTotal] = useState(null)
  const [disp, setDisp] = useState(null)          // {total, people:[{id,disputed,aliases}]} — спорные «Другие имена»
  const [err, setErr] = useState('')
  const [tick, setTick] = useState(0)
  const [creating, setCreating] = useState(false)
  useBackLayer(view.name !== 'list', () => { setView({ name: 'list' }); refresh() })

  useEffect(() => { const t = setTimeout(() => setDq(q.trim()), 250); return () => clearTimeout(t) }, [q])

  useEffect(() => {
    if (view.name !== 'list') return undefined
    let dead = false
    setErr('')
    const f = FILTERS.find((x) => x.k === filter)          // у 'disputed' нет статуса — берём всех и режем по id
    Promise.all([listPeople({ status: f?.status, q: dq }), aliasDisputes().catch(() => null)]).then(([d, dd]) => {
      if (dead) return
      if (dd) setDisp(dd)
      const only = filter === 'disputed' && dd ? new Set((dd.people || []).map((x) => x.id)) : null
      setRows((d.people || []).filter((x) => !only || only.has(x.id)))
    }).catch((e) => !dead && (setErr(String(e.message || e)), setRows([])))
    listPeople({ status: 'pending' }).then((d) => !dead && setPendingTotal((d.people || []).filter((x) => !x.is_self).length)).catch(() => {})
    return () => { dead = true }
  }, [filter, dq, tick, view.name])

  const refresh = () => { setTick((t) => t + 1); onChanged?.() }
  const back = () => {
    if (initialReviewId) { onChanged?.(); onClose(); return }
    setView({ name: 'list' }); refresh()
  }

  const searchButton = (
    <button type="button" className="title-act" aria-label="Поиск по людям" aria-pressed={searchOpen}
      onClick={() => { setSearchOpen((v) => !v); if (searchOpen) setQ('') }}>
      {searchOpen ? <X size={fs(19)} /> : <Search size={fs(19)} />}
    </button>
  )

  return (
    <div className={inline ? 'inline-tab' : undefined} style={inline ? undefined : {
      position: 'fixed', inset: 0, zIndex: 60, overflowY: 'auto', overflowX: 'hidden', WebkitOverflowScrolling: 'touch',
      padding: '10px 14px calc(env(safe-area-inset-bottom, 0px) + 24px)',
    }}>
      {view.name === 'review' && <ReviewMode s={s} Sheet={Sheet} onExit={back} only={view.only} />}
      {view.name === 'card' && <PersonCard s={s} Sheet={Sheet} id={view.id} onBack={back} onChanged={onChanged} onOpenClient={onOpenClient}
        onStartReview={(id) => setView({ name: 'review', only: id })} />}
      {view.name === 'list' && (
        <div>
          {!inline && <Header s={s} onBack={onClose} title="Люди" right={searchButton} />}
          {/* inside a section the title belongs to the shell: the button sits on its line */}
          {inline && titleSlot && createPortal(searchButton, titleSlot)}
          {searchOpen && (
            <input autoFocus value={q} onChange={(e) => setQ(e.target.value)} placeholder="Имя или другое имя"
              style={{ ...inputStyle(s), marginBottom: 8 }} />
          )}

          <div className="acts">
          <Btn s={s} style={{ width: '100%', marginBottom: 8 }} onClick={() => setCreating(true)}>+ Человек</Btn>
          <PersonCreate s={s} Sheet={Sheet} open={creating} onClose={() => setCreating(false)}
            onCreated={(p) => { setCreating(false); refresh(); setView({ name: 'card', id: p.id }) }} />
          <Btn s={s} kind="primary" disabled={!pendingTotal} onClick={() => setView({ name: 'review' })} style={{ width: '100%', marginBottom: 8 }}>
            {pendingTotal ? `Разобрать: ${pendingTotal}` : pendingTotal === 0 ? 'Разбирать нечего' : 'Разобрать…'}
          </Btn>
          </div>
          {disp?.total > 0 && (
            <div role="button" onClick={() => setFilter(filter === 'disputed' ? 'all' : 'disputed')} style={{
              display: 'flex', alignItems: 'center', justifyContent: 'space-between', minHeight: 44, padding: '6px 12px', marginBottom: 8, borderRadius: 12, cursor: 'pointer',
              border: `1px solid ${s.amber}`, background: filter === 'disputed' ? `${s.amber}40` : `${s.amber}1f`, color: s.text, fontSize: fs(13), fontWeight: 600,
            }}>
              <span>⚠ Спорные имена: {disp.total}</span>
              <span style={{ fontSize: fs(11), fontWeight: 500 }}>{filter === 'disputed' ? 'показать всех' : 'у кого'}</span>
            </div>
          )}
          <div style={{ display: 'flex', gap: 6, overflowX: 'auto', margin: '0 -14px 10px', padding: '0 14px', scrollbarWidth: 'none' }}>
            {FILTERS.map((f) => (
              <div key={f.k} className={`pill${filter === f.k ? ' active' : ''}`} onClick={() => setFilter(f.k)} aria-label={f.label}
                style={{ flexShrink: 0, minHeight: 36, color: s.text, ...(filter === f.k ? { ...primaryColors(s), fontWeight: 600 } : {}) }}>{f.l}</div>
            ))}
          </div>

          {rows === null && <Note s={s}>Загружаю…</Note>}
          {err && <ErrorBox s={s} error={{ message: err }} refetch={() => setTick((t) => t + 1)} />}
          {rows && rows.length === 0 && !err && <Note s={s}>{dq ? 'Никого не нашла' : 'Здесь пока пусто'}</Note>}
          {(rows || []).map((p) => {
            const n = pendingOf(p)
            return (
              <div key={p.id} className="glass tap" onClick={() => setView({ name: 'card', id: p.id })}
                style={{ padding: '10px 14px', marginBottom: 6, minHeight: 56, ...(p.is_self ? { border: `1.5px solid ${s.acc}`, marginBottom: 10 } : {}) }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                  {p.is_self && <Chip s={s} color={s.acc}>Я</Chip>}
                  <div style={{ flex: 1, minWidth: 0, fontSize: fs(15), fontWeight: 500, color: s.text, wordBreak: 'break-word' }}>{p.name}</div>
                  {n > 0 && <Chip s={s} color={s.amber}>●{n}</Chip>}
                  {p.client_id && <Chip s={s} color={s.acc}><Icon name="moon" /> Клиент</Chip>}
                  {p.status === 'rejected' && <Chip s={s} color={s.red}>отклонён</Chip>}
                </div>
                {p.label && p.label !== p.name && <div style={{ fontSize: fs(12), color: s.text, marginTop: 1 }}>{p.label.slice(p.name.length + 3)}</div>}
                <div style={{ fontSize: fs(11), color: s.text, marginTop: 2, display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
                  {!p.is_self && <span><Icon name="cake" /> {fmtBirthday(p.birthday)}</span>}
                  <SourceLinks s={s} p={p} />
                  {p.counts?.confirmed > 0 && <span>✓ {p.counts.confirmed} {plural(p.counts.confirmed, 'факт', 'факта', 'фактов')}</span>}
                </div>
              </div>
            )
          })}
        </div>
      )}
    </div>
  )
}
