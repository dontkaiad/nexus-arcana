import React, { useCallback, useEffect, useState } from 'react'
import { Undo2 } from 'lucide-react'
import { Header } from './PersonCard'
import { Btn, Chip, Label, Note, inputStyle } from './parts'
import { importCleanup, importDecide, importPart } from './importApi'
import { errText, listPeople } from './peopleApi'
import { fs, haptic, redText } from './ui'

const personLabel = (p) => (p.is_self ? 'Я' : p.label || p.name)

const byCard = (groups) => {
  const cards = new Map()
  groups.forEach((g) => cards.set(g.card, [...(cards.get(g.card) || []), g]))
  return [...cards.values()]
}

// Что сделает «Принять», если это не обычный факт
const ACTIONS = {
  drop: 'описание приложения или документа: отклонить',
  split: 'разрезать на части: каждая станет фактом',
  choose: 'что сейчас? даты не решают: выбери значение',
  arcana: 'в Arcana (домен ещё не подключён): факт остаётся как есть, не склеивается',
  appearance: 'в профиль стиля Ателье',
  item: 'в Ателье: вещь ухода',
  routine: 'в Ателье: рутина',
}

// Один предложенный итог со своими кнопками. Ничего не применяется само.
function Proposal({ s, group, busy, onDecide, onPart }) {
  const [open, setOpen] = useState(false)          // исходники раскрыты
  const [draft, setDraft] = useState(null)         // правка текста итога
  const [picking, setPicking] = useState(false)    // выбор другого человека: true — для всей карточки, число — для части
  const [target, setTarget] = useState(null)       // кому отдать: {id, label}
  const [sure, setSure] = useState(false)          // отклонение фактов ждёт второй тап
  const [q, setQ] = useState('')
  const [found, setFound] = useState([])

  useEffect(() => {
    if (!picking || !q.trim()) { setFound([]); return undefined }
    const t = setTimeout(() => {
      listPeople({ q: q.trim() })
        .then((d) => setFound((d.people || []).filter((p) => p.status !== 'rejected')))
        .catch(() => setFound([]))
    }, 250)
    return () => clearTimeout(t)
  }, [q, picking])

  const accept = () => onDecide(group, {
    action: 'accept',
    ...(draft !== null ? { text: draft.trim() } : {}),
    ...(target ? { person_id: target.id } : {}),
  })

  return (
    <div className="glass" style={{ padding: '12px 14px', marginBottom: 10 }}>
      <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginBottom: 6 }}>
        <Chip s={s} color={s.acc}>{target ? `→ ${target.label}` : group.to_self ? `${group.about} → Я` : group.about}</Chip>
        <Chip s={s}>{group.section || group.category}</Chip>
        {ACTIONS[group.action] && <Chip s={s} color={s.amber}>{ACTIONS[group.action]}</Chip>}
        {group.check && <Chip s={s} color={s.red}>проверь: {group.check}</Chip>}
        {group.new_section && <Chip s={s} color={s.amber}>новый раздел? {group.new_section}</Chip>}
        {group.move_to && <Chip s={s} color={s.amber}>на карточку: {group.move_to}</Chip>}
        {group.related && <Chip s={s}>о ком: {group.related}</Chip>}
        {group.to_self && <Chip s={s} color={s.amber}>твои чувства</Chip>}
        {!group.subject_ok && !group.to_self && <Chip s={s} color={s.red}>про другого{group.other ? `: ${group.other}` : ''}</Chip>}
        {group.stale && <Chip s={s} color={s.amber}>возможно устарело</Chip>}
      </div>
      {draft === null
        ? <div style={{ fontSize: fs(16), color: s.text, wordBreak: 'break-word' }}>{group.summary}</div>
        : <textarea aria-label="Текст итога" value={draft} onChange={(e) => setDraft(e.target.value)} rows={4}
            style={{ ...inputStyle(s), resize: 'vertical' }} />}
      {group.name && <div style={{ fontSize: fs(12), color: s.text, fontWeight: 600 }}>название: {group.name}</div>}
      {group.parts?.map((part, n) => (
        <div key={`part-${n}`} style={{ fontSize: fs(13), color: s.text, opacity: part.removed ? 0.5 : 0.9, wordBreak: 'break-word', marginBottom: 4 }}>
          <span style={{ textDecoration: part.removed ? 'line-through' : 'none' }}>
            → [{part.section}{part.move_to ? ` · на карточку: ${part.move_to}` : ''}{part.to_self ? ' · твои чувства' : ''}] {part.text}
          </span>
          {group.action === 'split' && (
            <div style={{ display: 'flex', gap: 6, marginTop: 2 }}>
              {part.removed || part.moved
                ? <Btn s={s} disabled={busy} onClick={() => onPart(group, n, { action: 'restore' })}>Вернуть часть</Btn>
                : (
                  <>
                    <Btn s={s} disabled={busy} onClick={() => onPart(group, n, { action: 'remove' })}>Убрать часть</Btn>
                    <Btn s={s} disabled={busy} onClick={() => { setPicking(picking === n ? false : n); setTarget(null); setQ('') }}>
                      Другому человеку
                    </Btn>
                  </>
                )}
            </div>
          )}
        </div>
      ))}
      {group.was?.map((old, n) => (
        <div key={n} style={{ fontSize: fs(13), color: s.text, opacity: 0.75, wordBreak: 'break-word' }}>раньше: {old}</div>
      ))}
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
      {group.action === 'choose' && group.options?.map((option, n) => (
        <Btn key={`option-${n}`} s={s} kind="primary" disabled={busy} style={{ marginTop: 6 }}
          onClick={() => onDecide(group, { action: 'accept', choice: n })}>Сейчас: {option}</Btn>
      ))}
      {group.action !== 'choose' && (
        <Btn s={s} kind="primary" disabled={busy || (draft !== null && !draft.trim())} onClick={accept}
          style={{ marginTop: 6, marginBottom: 8 }}>✓ Принять</Btn>
      )}
      <div style={{ display: 'flex', gap: 8, marginBottom: 8 }}>
        {group.action !== 'split' && group.action !== 'choose' && (
          <Btn s={s} style={{ flex: 1 }} disabled={busy} onClick={() => setDraft(draft === null ? group.summary : null)}>
            {draft === null ? 'Поправить текст' : 'Вернуть текст'}
          </Btn>
        )}
        <Btn s={s} style={{ flex: 1 }} disabled={busy} onClick={() => { setPicking(picking === true ? false : true); setTarget(null) }}>
          Другой человек
        </Btn>
      </div>
      {picking && (
        <div style={{ marginBottom: 8 }}>
          <Label s={s}>Найти в Людях</Label>
          <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Имя или другое имя" style={inputStyle(s)} />
          {found.map((p) => (
            <Btn key={p.id} s={s} style={{ marginTop: 6 }}
              onClick={() => {
                if (typeof picking === 'number') onPart(group, picking, { action: 'move', person_id: p.id })
                else setTarget({ id: p.id, label: personLabel(p) })
                setPicking(false); setQ('')
              }}>
              {personLabel(p)}
            </Btn>
          ))}
        </div>
      )}
      <Btn s={s} disabled={busy} onClick={() => onDecide(group, { action: 'reject' })} style={{ marginBottom: 8 }}>
        Отклонить предложение
      </Btn>
      <Btn s={s} kind="danger" disabled={busy}
        onClick={() => (sure ? onDecide(group, { action: 'reject_facts' }) : setSure(true))}>
        {sure ? 'Точно отклонить? Тап ещё раз'
          : group.sources.length > 1 ? `✕ Отклонить факты (${group.sources.length})` : '✕ Отклонить факт'}
      </Btn>
    </div>
  )
}

// Карточка уборки Памяти (ADR-0054): похожие, но разные итоги рядом, у каждого свои кнопки. Всё обратимо.
export default function CleanupCards({ s, onBack }) {
  const [cards, setCards] = useState(null)
  const [total, setTotal] = useState(0)
  const [last, setLast] = useState(null)           // последнее решение {group, action} — для «Отменить»
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')

  const load = useCallback(() => importCleanup()
    .then((d) => { const list = byCard(d.groups); setCards(list); setTotal(list.length) })
    .catch((e) => setErr(errText(e))), [])
  useEffect(() => { load() }, [load])

  const run = async (fn) => {
    setBusy(true); setErr('')
    try { await fn(); haptic() } catch (e) { setErr(errText(e)) } finally { setBusy(false) }
  }

  const decide = (group, body) => run(async () => {
    await importDecide(group.id, body)
    setLast({ group, action: body.action })
    setCards((list) => list.map((c) => c.filter((g) => g.id !== group.id)).filter((c) => c.length))
  })

  // часть разреза: убрать, перенести другому человеку или вернуть; карточка остаётся на экране с новыми частями
  const editPart = (group, index, body) => run(async () => {
    const { parts } = await importPart(group.id, { index, ...body })
    setCards((list) => list.map((c) => c.map((g) => (g.id === group.id
      ? { ...g, parts, summary: parts.filter((p) => !p.removed).map((p) => p.text).join('\n') } : g))))
  })

  // весь раздел одним тапом: по одному решению на карточку, чтобы ошибка остановила на месте
  const acceptAll = (groups) => run(async () => {
    const done = []
    try {
      for (const group of groups.filter((g) => g.action !== 'choose')) {       // «что сейчас?» решается только выбором
        await importDecide(group.id, { action: 'accept' })
        done.push(group)
      }
    } finally {
      const ids = new Set(done.map((g) => g.id))
      if (done.length) setLast({ groups: done, group: done[0], action: 'accept' })
      setCards((list) => list.map((c) => c.filter((g) => !ids.has(g.id))).filter((c) => c.length))
    }
  })

  const undo = () => run(async () => {
    const groups = last.groups || [last.group]
    for (const group of [...groups].reverse()) await importDecide(group.id, { action: 'undo' })
    const { group } = last
    setCards((list) => (list[0]?.[0].card === group.card
      ? [[...list[0], ...groups].sort((a, b) => a.id - b.id), ...list.slice(1)]
      : [groups, ...list]))
    setLast(null)
  })

  const card = cards?.[0]

  return (
    <div>
      <Header s={s} onBack={onBack} title="Группы"
        right={total > 0 && <span style={{ fontSize: fs(13), color: s.text, fontWeight: 700, whiteSpace: 'nowrap' }}>
          {Math.min(total, total - (cards?.length || 0) + 1)} / {total}
        </span>} />
      {last && (
        <Btn s={s} onClick={undo} disabled={busy} style={{ marginBottom: 8 }}><Undo2 size={fs(15)} /> Отменить</Btn>
      )}
      {last?.action === 'reject' && (
        <Note s={s}>Предложение отклонено. Факты ({last.group.sources.length}) вернулись в список на проверке без изменений.</Note>
      )}
      {err && <Note s={s} color={redText(s)}>{err}</Note>}
      {!cards && !err && <Note s={s}>Загружаю…</Note>}
      {cards && !card && <Note s={s}>Группы разобраны</Note>}
      {card && (
        <>
          {card.length > 1 && <Label s={s}>
            {card[0].kind === 'consolidate' ? `${card[0].section || ACTIONS[card[0].action]}: ${card.length}` : `Похожие, но разные: ${card.length}`}
          </Label>}
          {card[0].kind === 'consolidate' && card.length > 1 && (
            <Btn s={s} kind="primary" disabled={busy} onClick={() => acceptAll(card)} style={{ marginBottom: 10 }}>
              ✓ Принять раздел ({card.length})
            </Btn>
          )}
          {card.map((g) => <Proposal key={g.id} s={s} group={g} busy={busy} onDecide={decide} onPart={editPart} />)}
          <Btn s={s} disabled={busy} onClick={() => { setErr(''); setCards((list) => list.slice(1)) }}>Пропустить карточку</Btn>
        </>
      )}
    </div>
  )
}
