import { ErrorBox } from '../ui/primitives.jsx'
import React, { useCallback, useEffect, useState } from 'react'
import { Undo2 } from 'lucide-react'
import { Header } from './PersonCard'
import { Btn, Chip, Label, Note } from './parts'
import { repeatDecide, repeatsList } from './importApi'
import { errText } from './peopleApi'
import { fs, haptic, redText } from './ui'

// «Я» первым, дальше по числу кластеров; внутри субъекта темы тоже по числу.
const tree = (clusters) => {
  const subjects = new Map()
  clusters.forEach((c) => {
    const s = subjects.get(c.about) || { name: c.about, self: c.is_self, total: 0, topics: new Map() }
    s.total += 1
    s.topics.set(c.topic, [...(s.topics.get(c.topic) || []), c])
    subjects.set(c.about, s)
  })
  return [...subjects.values()]
    .sort((a, b) => Number(b.self) - Number(a.self) || b.total - a.total || a.name.localeCompare(b.name, 'ru'))
    .map((s) => ({ ...s, topics: [...s.topics.entries()]
      .map(([name, items]) => ({ name, items: [...items].sort((a, b) => b.count - a.count || a.id - b.id) }))
      .sort((a, b) => b.items.length - a.items.length || a.name.localeCompare(b.name, 'ru')) }))
}

function Cluster({ s, cluster, busy, onDecide }) {
  const [open, setOpen] = useState(false)          // что именно изменится
  return (
    <div className="glass" style={{ padding: '12px 14px', marginBottom: 10 }}>
      <div style={{ fontSize: fs(16), color: s.text, wordBreak: 'break-word' }}>{cluster.canonical}</div>
      <div role="button" onClick={() => setOpen(!open)}
        style={{ minHeight: 36, display: 'flex', alignItems: 'center', fontSize: fs(12), color: s.text, fontWeight: 600, cursor: 'pointer' }}>
        {open ? '▾' : '▸'} Что изменится · фактов: {cluster.count}
      </div>
      {open && cluster.changes.map((f) => (
        <div key={f.fact_id} style={{ fontSize: fs(13), color: s.text, borderTop: `1px solid ${s.brd}`, padding: '6px 0', wordBreak: 'break-word' }}>
          <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginBottom: 4 }}>
            <Chip s={s}>#{f.fact_id}</Chip>
            {f.keeper && <Chip s={s} color={s.acc}>остаётся здесь</Chip>}
            {f.status === 'pending' && <Chip s={s} color={s.amber}>на проверке</Chip>}
            {f.after === null && <Chip s={s} color={s.red}>скроется как дубль</Chip>}
          </div>
          <div>{f.before}</div>
          {f.after !== null && f.after !== f.before && <div style={{ marginTop: 4, fontWeight: 600 }}>→ {f.after}</div>}
        </div>
      ))}
      <Btn s={s} kind="primary" disabled={busy} onClick={() => onDecide(cluster, 'accept')} style={{ marginTop: 6, marginBottom: 8 }}>
        ✓ Принять для всех ({cluster.count})
      </Btn>
      <Btn s={s} disabled={busy} onClick={() => onDecide(cluster, 'reject')}>Это разное</Btn>
    </div>
  )
}

// Повторы по всей Памяти (ADR-0056): субъект → темы → кластеры. Всё обратимо.
export default function RepeatCards({ s, onClose }) {
  const [clusters, setClusters] = useState(null)
  const [open, setOpen] = useState(null)           // раскрытая тема «субъект/тема»
  const [last, setLast] = useState(null)           // последнее решение {cluster, action} — для «Отменить»
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')

  const load = useCallback(() => repeatsList().then((d) => setClusters(d.clusters)).catch((e) => setErr(errText(e))), [])
  useEffect(() => { load() }, [load])

  const run = async (fn) => {
    setBusy(true); setErr('')
    try { await fn(); haptic() } catch (e) { setErr(errText(e)); await load() } finally { setBusy(false) }
  }

  const decide = (cluster, action) => run(async () => {
    await repeatDecide(cluster.id, action)
    setLast({ cluster, action })
    await load()                                   // другой кластер мог включать те же факты
  })

  const undo = () => run(async () => {
    await repeatDecide(last.cluster.id, 'undo')
    setLast(null)
    await load()
  })

  return (
    <div style={{
      position: 'fixed', inset: 0, zIndex: 60, overflowY: 'auto', overflowX: 'hidden', WebkitOverflowScrolling: 'touch',
      padding: '10px 14px calc(env(safe-area-inset-bottom, 0px) + 24px)', 
    }}>
      <Header s={s} onBack={onClose} title="Повторы"
        sub={clusters && <div style={{ fontSize: fs(11), color: s.text }}>Кластеров: {clusters.length}</div>} />
      {last && <Btn s={s} onClick={undo} disabled={busy} style={{ marginBottom: 8 }}><Undo2 size={fs(15)} /> Отменить</Btn>}
      {err && (clusters ? <Note s={s} color={redText(s)}>{err}</Note> : <ErrorBox s={s} error={{ message: err }} refetch={() => { setErr(''); load() }} />)}
      {!clusters && !err && <Note s={s}>Загружаю…</Note>}
      {clusters && !clusters.length && <Note s={s}>Повторов на разбор нет</Note>}
      {clusters && tree(clusters).map((subject) => (
        <div key={subject.name} style={{ marginBottom: 14 }}>
          <Label s={s}>{subject.name} · {subject.total}</Label>
          {subject.topics.map((topic) => {
            const key = `${subject.name}/${topic.name}`
            return (
              <div key={key}>
                <Btn s={s} style={{ marginBottom: 8, justifyContent: 'flex-start' }} onClick={() => setOpen(open === key ? null : key)}>
                  {open === key ? '▾' : '▸'} {topic.name} · {topic.items.length}
                </Btn>
                {open === key && topic.items.map((c) => <Cluster key={c.id} s={s} cluster={c} busy={busy} onDecide={decide} />)}
              </div>
            )
          })}
        </div>
      ))}
    </div>
  )
}
