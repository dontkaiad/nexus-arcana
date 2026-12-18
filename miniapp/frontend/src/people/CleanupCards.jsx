import React, { useCallback, useEffect, useState } from 'react'
import { Undo2 } from 'lucide-react'
import { Header } from './PersonCard'
import { Btn, Chip, Label, Note, inputStyle } from './parts'
import { importCleanup, importDecide } from './importApi'
import { errText, listPeople } from './peopleApi'
import { fs, haptic, redText } from './ui'

const personLabel = (p) => (p.is_self ? 'Я' : p.label || p.name)

// Карточка группы из уборки Памяти (ADR-0054): один предложенный итог вместо нескольких похожих фактов.
// Ничего не применяется само: принять, поправить, отдать другому человеку или отклонить всё. Всё обратимо.
export default function CleanupCards({ s, onBack }) {
  const [queue, setQueue] = useState(null)
  const [total, setTotal] = useState(0)
  const [open, setOpen] = useState(false)          // исходники раскрыты
  const [draft, setDraft] = useState(null)         // правка текста итога
  const [picking, setPicking] = useState(false)    // выбор другого человека
  const [target, setTarget] = useState(null)       // кому отдать: {id, label}
  const [q, setQ] = useState('')
  const [found, setFound] = useState([])
  const [last, setLast] = useState(null)           // последняя решённая карточка — для «Отменить»
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')

  const load = useCallback(() => importCleanup()
    .then((d) => { setQueue(d.groups); setTotal(d.groups.length) })
    .catch((e) => setErr(errText(e))), [])
  useEffect(() => { load() }, [load])

  useEffect(() => {
    if (!picking || !q.trim()) { setFound([]); return undefined }
    const t = setTimeout(() => {
      listPeople({ q: q.trim() })
        .then((d) => setFound((d.people || []).filter((p) => p.status !== 'rejected')))
        .catch(() => setFound([]))
    }, 250)
    return () => clearTimeout(t)
  }, [q, picking])

  const group = queue?.[0]
  const fresh = () => { setOpen(false); setDraft(null); setPicking(false); setTarget(null); setQ(''); setErr('') }
  const next = () => { fresh(); setQueue((list) => list.slice(1)) }

  const run = async (fn) => {
    setBusy(true); setErr('')
    try { await fn(); haptic() } catch (e) { setErr(errText(e)) } finally { setBusy(false) }
  }

  const decide = (action) => run(async () => {
    const extra = {}
    if (action === 'accept' && draft !== null) extra.text = draft.trim()
    if (action === 'accept' && target) extra.person_id = target.id
    await importDecide(group.id, { action, ...extra })
    setLast(group)
    next()
  })

  const undo = () => run(async () => {
    await importDecide(last.id, { action: 'undo' })
    fresh()
    setQueue((list) => [last, ...list])
    setLast(null)
  })

  return (
    <div>
      <Header s={s} onBack={onBack} title="Группы"
        right={total > 0 && <span style={{ fontSize: fs(13), color: s.text, fontWeight: 700, whiteSpace: 'nowrap' }}>
          {Math.min(total, total - (queue?.length || 0) + 1)} / {total}
        </span>} />
      {last && (
        <Btn s={s} onClick={undo} disabled={busy} style={{ marginBottom: 8 }}><Undo2 size={fs(15)} /> Отменить</Btn>
      )}
      {err && <Note s={s} color={redText(s)}>{err}</Note>}
      {!queue && !err && <Note s={s}>Загружаю…</Note>}
      {queue && !group && <Note s={s}>Группы разобраны</Note>}
      {group && (
        <>
          <div className="glass" style={{ padding: '12px 14px', marginBottom: 10 }}>
            <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginBottom: 6 }}>
              <Chip s={s} color={s.acc}>{target ? `→ ${target.label}` : group.about}</Chip>
              <Chip s={s}>{group.category}</Chip>
              {!group.subject_ok && <Chip s={s} color={s.red}>про другого{group.other ? `: ${group.other}` : ''}</Chip>}
              {group.stale && <Chip s={s} color={s.amber}>возможно устарело</Chip>}
            </div>
            {draft === null
              ? <div style={{ fontSize: fs(16), color: s.text, wordBreak: 'break-word' }}>{group.summary}</div>
              : <textarea aria-label="Текст итога" value={draft} onChange={(e) => setDraft(e.target.value)} rows={4}
                  style={{ ...inputStyle(s), resize: 'vertical' }} />}
            <div role="button" onClick={() => setOpen(!open)}
              style={{ minHeight: 36, display: 'flex', alignItems: 'center', fontSize: fs(12), color: s.text, fontWeight: 600, cursor: 'pointer' }}>
              {open ? '▾' : '▸'} Исходные факты: {group.sources.length}
            </div>
            {open && group.sources.map((f) => (
              <div key={f.id} style={{ fontSize: fs(13), color: s.text, borderTop: `1px solid ${s.brd}`, padding: '6px 0', wordBreak: 'break-word' }}>
                {f.text}
                {f.quote && f.quote !== f.text && <div style={{ fontSize: fs(11), opacity: 0.75 }}>«{f.quote}»</div>}
                {f.date && <div style={{ fontSize: fs(11), opacity: 0.75 }}>{f.date}</div>}
              </div>
            ))}
          </div>

          <Btn s={s} kind="primary" disabled={busy || (draft !== null && !draft.trim())} onClick={() => decide('accept')}
            style={{ marginBottom: 8 }}>✓ Принять итог</Btn>
          <div style={{ display: 'flex', gap: 8, marginBottom: 8 }}>
            <Btn s={s} style={{ flex: 1 }} disabled={busy} onClick={() => setDraft(draft === null ? group.summary : null)}>
              {draft === null ? 'Поправить текст' : 'Вернуть текст'}
            </Btn>
            <Btn s={s} style={{ flex: 1 }} disabled={busy} onClick={() => { setPicking(!picking); setTarget(null) }}>
              Другой человек
            </Btn>
          </div>
          {picking && (
            <div style={{ marginBottom: 8 }}>
              <Label s={s}>Найти в Людях</Label>
              <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Имя или другое имя" style={inputStyle(s)} />
              {found.map((p) => (
                <Btn key={p.id} s={s} style={{ marginTop: 6 }}
                  onClick={() => { setTarget({ id: p.id, label: personLabel(p) }); setPicking(false); setQ('') }}>
                  {personLabel(p)}
                </Btn>
              ))}
            </div>
          )}
          <div style={{ display: 'flex', gap: 8 }}>
            <Btn s={s} kind="danger" style={{ flex: 1 }} disabled={busy} onClick={() => decide('reject')}>✕ Отклонить всё</Btn>
            <Btn s={s} style={{ flex: 1 }} disabled={busy} onClick={next}>Пропустить</Btn>
          </div>
        </>
      )}
    </div>
  )
}
