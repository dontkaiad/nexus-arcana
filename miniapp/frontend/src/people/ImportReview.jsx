import { ErrorBox } from '../ui/primitives.jsx'
import React, { useCallback, useEffect, useState } from 'react'
import { Undo2 } from 'lucide-react'
import { Header } from './PersonCard'
import CleanupCards from './CleanupCards'
import { Btn, Chip, Note } from './parts'
import { importFacts, importGroups, importReview } from './importApi'
import { errText } from './peopleApi'
import { fs, haptic, redText } from './ui'

const projectLabel = (p) => p.replace(/^claude:(project:)?/, '')
const subjectLabel = (x) => (x.is_self ? 'Я' : x.cat_id ? `кот ${x.name}` : x.name)

// Группы для вкладки: название, счётчик и селектор для API (project | person_id | cat_id).
export const groupRows = (data, by) => by === 'project'
  ? (data?.projects || []).map((p) => ({ key: p.project, label: projectLabel(p.project), n: p.pending, selector: { project: p.project } }))
  : by === 'section'
    // уже разложенные по разделам, но не подтверждённые: субъект → раздел, «Принять раздел» подтверждает именно эти факты
    ? (data?.sections || []).map((x) => ({
      key: `${x.person_id}:${x.cat_id}:${x.section_id}`, label: `${subjectLabel(x)} → ${x.section}`, n: x.pending, accept: 'Принять раздел',
      selector: { ids: x.ids }, factsSelector: x.cat_id ? { cat_id: x.cat_id, section_id: x.section_id } : { person_id: x.person_id, section_id: x.section_id },
    }))
  : (data?.subjects || []).map((x) => ({
    key: `${x.person_id}:${x.cat_id}`, label: subjectLabel(x), n: x.pending,
    selector: x.cat_id ? { cat_id: x.cat_id } : { person_id: x.person_id },
  }))

// Проверка импорта пачками: по проекту-источнику и по человеку — подтвердить всё, отклонить всё или по одному.
// Всё обратимо: «Отменить» возвращает последние изменённые факты на проверку.
export default function ImportReview({ s, onClose }) {
  const [data, setData] = useState(null)
  const [by, setBy] = useState('project')
  const [open, setOpen] = useState(null)          // раскрытая группа
  const [sure, setSure] = useState(null)          // 'approve' | 'reject' — ждём второй тап
  const [queue, setQueue] = useState(null)        // разбор по одному: {title, facts, total}
  const [cards, setCards] = useState(false)       // карточки групп с итогом
  const [last, setLast] = useState(null)          // что вернуть: {ids, fact?}
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')

  const load = useCallback(() => importGroups().then(setData).catch((e) => setErr(errText(e))), [])
  useEffect(() => { load() }, [load])

  const run = async (fn) => {
    setBusy(true); setErr('')
    try { await fn(); haptic() } catch (e) { setErr(errText(e)) } finally { setBusy(false); setSure(null) }
  }

  const bulk = (action, g) => {
    if (sure !== action) { setSure(action); return }
    run(async () => {
      const r = await importReview(action, g.selector)
      setLast({ ids: r.ids })
      setOpen(null)
      await load()
    })
  }

  const oneByOne = (g) => run(async () => {
    const r = await importFacts(g.factsSelector || g.selector)
    setLast(null)
    setQueue({ title: g.label, facts: r.facts, total: r.facts.length })
  })

  const decide = (action) => run(async () => {
    const fact = queue.facts[0]
    const r = await importReview(action, { ids: [fact.id] })
    setLast({ ids: r.ids, fact })
    setQueue((q) => ({ ...q, facts: q.facts.slice(1) }))
  })

  const undo = () => run(async () => {
    await importReview('reset', { ids: last.ids })
    if (queue && last.fact) setQueue((q) => ({ ...q, facts: [last.fact, ...q.facts] }))
    setLast(null)
    if (!queue) await load()
  })

  const undoButton = last?.ids?.length > 0 && (
    <Btn s={s} onClick={undo} disabled={busy} style={{ marginBottom: 8 }}>
      <Undo2 size={fs(15)} /> Отменить ({last.ids.length})
    </Btn>
  )
  const leave = () => { setQueue(null); setLast(null); load() }
  const fact = queue?.facts[0]

  return (
    <div style={{
      position: 'fixed', inset: 0, zIndex: 60, overflowY: 'auto', overflowX: 'hidden', WebkitOverflowScrolling: 'touch',
      padding: '10px 14px calc(env(safe-area-inset-bottom, 0px) + 24px)', 
    }}>
      {cards ? (
        <CleanupCards s={s} onBack={() => { setCards(false); load() }} />
      ) : queue ? (
        <div>
          <Header s={s} onBack={leave} title={queue.title}
            right={<span style={{ fontSize: fs(13), color: s.text, fontWeight: 700, whiteSpace: 'nowrap' }}>
              {Math.min(queue.total, queue.total - queue.facts.length + 1)} / {queue.total}
            </span>} />
          {undoButton}
          {err && <Note s={s} color={redText(s)}>{err}</Note>}
          {!fact && <Note s={s}>Группа разобрана</Note>}
          {!fact && <Btn s={s} kind="primary" onClick={leave}>К группам</Btn>}
          {fact && (
            <>
              <div className="glass" style={{ padding: '12px 14px', marginBottom: 10 }}>
                <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginBottom: 6 }}>
                  <Chip s={s} color={s.acc}>{fact.about}</Chip>
                  <Chip s={s}>{fact.category}</Chip>
                </div>
                <div style={{ fontSize: fs(16), color: s.text, wordBreak: 'break-word' }}>{fact.text}</div>
                {fact.quote && fact.quote !== fact.text && (
                  <div style={{ fontSize: fs(12), color: s.text, opacity: 0.75, marginTop: 8, wordBreak: 'break-word' }}>«{fact.quote}»</div>
                )}
                {fact.similar && (
                  <div style={{ fontSize: fs(12), color: s.text, marginTop: 8, wordBreak: 'break-word' }}>
                    ≈ похоже на #{fact.similar.id}: {fact.similar.text}
                  </div>
                )}
                <div style={{ fontSize: fs(11), color: s.text, marginTop: 8 }}>
                  {fact.projects.map(projectLabel).join(', ')}{fact.date ? ` · ${fact.date}` : ''}
                </div>
              </div>
              <div style={{ display: 'flex', gap: 8, marginBottom: 8 }}>
                <Btn s={s} kind="danger" style={{ flex: 1 }} disabled={busy} onClick={() => decide('reject')}>✕ Отклонить</Btn>
                <Btn s={s} kind="primary" style={{ flex: 1 }} disabled={busy} onClick={() => decide('approve')}>✓ Принять</Btn>
              </div>
              <Btn s={s} disabled={busy} onClick={() => { setLast(null); setQueue((q) => ({ ...q, facts: q.facts.slice(1) })) }}>Пропустить</Btn>
            </>
          )}
        </div>
      ) : (
        <div>
          <Header s={s} onBack={onClose} title="Импорт"
            sub={data && <div style={{ fontSize: fs(11), color: s.text }}>На проверке: {data.pending}</div>} />
          {undoButton}
          {data?.cards > 0 && (
            <Btn s={s} kind="primary" onClick={() => { setLast(null); setCards(true) }} style={{ marginBottom: 10 }}>
              Группы с итогом: {data.cards}
            </Btn>
          )}
          <div style={{ display: 'flex', gap: 8, marginBottom: 10 }}>
            {[['project', 'По проекту'], ['subject', 'По человеку'], ['section', 'По разделу']].map(([k, label]) => (
              <Btn key={k} s={s} kind={by === k ? 'primary' : 'ghost'} style={{ flex: 1 }}
                onClick={() => { setBy(k); setOpen(null); setSure(null) }}>{label}</Btn>
            ))}
          </div>
          {data && err && <Note s={s} color={redText(s)}>{err}</Note>}
          {!data && !err && <Note s={s}>Загружаю…</Note>}
          {!data && err && <ErrorBox s={s} error={{ message: err }} refetch={() => { setErr(''); load() }} />}
          {data?.pending === 0 && !data?.cards && <Note s={s}>Проверять нечего</Note>}
          {groupRows(data, by).map((g) => (
            <div key={g.key} className="glass" style={{ padding: '10px 14px', marginBottom: 6 }}>
              <div role="button" onClick={() => { setOpen(open === g.key ? null : g.key); setSure(null) }}
                style={{ display: 'flex', alignItems: 'center', gap: 8, minHeight: 36, cursor: 'pointer' }}>
                <div style={{ flex: 1, minWidth: 0, fontSize: fs(15), color: s.text, wordBreak: 'break-word' }}>{g.label}</div>
                <Chip s={s} color={s.amber}>●{g.n}</Chip>
              </div>
              {open === g.key && (
                <div style={{ display: 'flex', flexDirection: 'column', gap: 6, marginTop: 8 }}>
                  <Btn s={s} kind="primary" disabled={busy} onClick={() => oneByOne(g)}>Пройтись по одному</Btn>
                  <Btn s={s} disabled={busy} onClick={() => bulk('approve', g)}>
                    {sure === 'approve' ? `Точно принять ${g.n}? Тап ещё раз` : `✓ ${g.accept || 'Подтвердить всё'} (${g.n})`}
                  </Btn>
                  <Btn s={s} kind="danger" disabled={busy} onClick={() => bulk('reject', g)}>
                    {sure === 'reject' ? `Точно отклонить ${g.n}? Тап ещё раз` : `✕ Отклонить всё (${g.n})`}
                  </Btn>
                </div>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  )
}
