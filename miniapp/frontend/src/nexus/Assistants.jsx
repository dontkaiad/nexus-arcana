// «Что меняли помощники» (#495): what assistants wrote, newest first, with «Отменить» for a row and for a group.
import { useState } from 'react'
import { apiPost } from '../api'
import { useMany } from '../data/store.js'
import { usePending, write } from '../data/pending.js'
import { SaveMark } from '../shell/SaveMark.jsx'
import { Header } from '../people/PersonCard.jsx'
import { Btn, Note } from '../people/parts.jsx'
import { ErrorBox } from '../ui/primitives.jsx'
import { fs } from '../theme.js'

const FEED = '/api/assistants/writes'
const after = (cursor) => `${FEED}?cursor=${encodeURIComponent(cursor)}`
const GAP_MS = 10 * 60 * 1000            // rows of one author closer than this are one visit
const BATCH = 50                         // what one undo request of the server takes
const WHO = { assistant: 'помощник', unknown: 'автор неизвестен' }
const STATE = { undone: 'отменено', expired: 'срок отмены вышел', changed: 'после записи это меняли, отмены нет' }

const when = (at) => new Date(at).toLocaleString('ru-RU', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })
const plural = (n) => (n % 10 === 1 && n % 100 !== 11 ? 'запись'
  : n % 10 >= 2 && n % 10 <= 4 && (n % 100 < 10 || n % 100 >= 20) ? 'записи' : 'записей')

function groups(rows) {
  const out = []
  for (const row of rows) {
    const last = out[out.length - 1]
    if (last && last.actor === row.actor && new Date(last.rows[last.rows.length - 1].at) - new Date(row.at) <= GAP_MS) last.rows.push(row)
    else out.push({ actor: row.actor, at: row.at, key: row.key, rows: [row] })
  }
  return out
}

export default function Assistants({ s, onClose }) {
  const [count, setCount] = useState(1)
  const { pages, refresh } = useMany(FEED, after, count)
  const pending = usePending()
  const [said, setSaid] = useState({})       // row key → what the server answered when it did not take the undo
  const seen = new Set()
  const rows = pages.flatMap((p) => p.data?.rows || []).filter((r) => !seen.has(r.key) && seen.add(r.key))
  const first = pages[0]
  const last = pages[pages.length - 1]
  const silent = pages.some((p) => p.data?.unavailable?.includes('atelier'))
  const more = !!last.data?.next

  // Portions of BATCH in the order given (newest first), the next one after the answer to the one before: a portion that
  // did not get through stops the rest, and their rows come back with «повторить». One mark for each row, and «повторить»
  // sends only its own row. The list is read again once per request, not once per row.
  const undo = (keys) => {
    const send = (part) => apiPost('/api/assistants/undo', { keys: part })
    const portions = []
    let line = Promise.resolve()
    for (let i = 0; i < keys.length; i += BATCH) {
      const part = keys.slice(i, i + BATCH)
      line = i ? line.then(() => send(part)) : send(part)
      line.catch(() => {})
      portions.push(line)
    }
    const reread = new WeakMap()
    keys.forEach((key, n) => {
      let asked = false
      let request = portions[Math.floor(n / BATCH)]
      write(`assist:${key}`, { state: 'undone' }, async () => {
        if (asked) request = send([key])
        asked = true
        const result = (await request).results.find((r) => r.key === key)
        if (result.outcome === 'unavailable') throw new Error(result.message)
        setSaid((was) => ({ ...was, [key]: result.done && result.message === 'Отменено' ? undefined : result.message }))
      }, () => reread.get(request) || reread.set(request, refresh()).get(request))
    })
  }

  const undoGroup = (open) => {
    if (window.confirm(`Отменить ${open.length} ${plural(open.length)}?`)) undo(open.map((r) => r.key))
  }

  return (
    <div style={{ position: 'fixed', inset: 0, zIndex: 60, overflowY: 'auto', overflowX: 'hidden',
      padding: '10px 14px calc(env(safe-area-inset-bottom, 0px) + 24px)' }}>
      <Header s={s} onBack={onClose} title="Что меняли помощники" />
      {silent && <Note s={s}>Записей Ателье сейчас нет: оно не отвечает. Остальное на месте.</Note>}
      {first.error && !first.data && <ErrorBox s={s} error={first.error} refetch={refresh} />}
      {!first.data && !first.error && <Note s={s}>Загружаю…</Note>}
      {first.data && !rows.length && !silent && <Note s={s}>Помощники пока ничего не меняли.</Note>}
      {groups(rows).map((group, n, all) => {
        const shown = group.rows.map((r) => ({ ...r, state: pending.get(`assist:${r.key}`)?.fields.state || r.state }))
        const open = shown.filter((r) => r.state === 'open')
        const unfinished = n === all.length - 1 && more      // the rest of this visit may be on the next page
        const left = shown.filter((r) => said[r.key] && r.state !== 'undone')
        return (
          <section key={group.key} style={{ marginBottom: 14 }} aria-label={`${WHO[group.actor]}, ${when(group.at)}`}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', margin: '6px 0' }}>
              <div style={{ flex: '1 1 220px', minWidth: 0, fontSize: fs(13), fontWeight: 700, color: s.text }}>
                {WHO[group.actor]} · {when(group.at)} · {shown.length} {plural(shown.length)}
              </div>
              {open.length > 1 && !unfinished && <Btn s={s} onClick={() => undoGroup(open)}>Отменить все ({open.length})</Btn>}
            </div>
            {left.length > 0 && <Note s={s}>Не отменилось {left.length}: {left.map((r) => r.title || r.action).join(', ')}</Note>}
            {shown.map((row) => (
              <div key={row.key} className="glass" data-row={row.key} style={{ padding: '10px 14px', marginBottom: 8 }}>
                <div style={{ display: 'flex', gap: 10, alignItems: 'flex-start', flexWrap: 'wrap' }}>
                  <div style={{ flex: '1 1 220px', minWidth: 0, color: s.text, overflowWrap: 'anywhere' }}>
                    <div style={{ fontSize: fs(14), fontWeight: 600 }}>{row.action}{row.title ? `: ${row.title}` : ''}</div>
                    {row.changes.map((c, i) => (
                      <div key={i} style={{ fontSize: fs(13), marginTop: 2 }}>
                        {c.label ? `${c.label}: ` : ''}{c.was != null && c.was !== 'пусто' && <><s style={{ opacity: 0.75 }}>{c.was}</s> → </>}{c.now}
                      </div>
                    ))}
                    <div style={{ fontSize: fs(12), marginTop: 4 }}>
                      {when(row.at)}{STATE[row.state] ? ` · ${STATE[row.state]}` : ''}
                    </div>
                    {said[row.key] && <div role="status" style={{ fontSize: fs(12), marginTop: 2, fontWeight: 600 }}>{said[row.key]}</div>}
                    <SaveMark row={pending.get(`assist:${row.key}`)} />
                  </div>
                  {row.state === 'open' && <Btn s={s} onClick={() => undo([row.key])}>Отменить</Btn>}
                </div>
              </div>
            ))}
          </section>
        )
      })}
      {last.error && pages.length > 1 && <ErrorBox s={s} error={last.error} refetch={refresh} />}
      {more && <Btn s={s} onClick={() => setCount((c) => c + 1)}>Показать ещё</Btn>}
    </div>
  )
}
