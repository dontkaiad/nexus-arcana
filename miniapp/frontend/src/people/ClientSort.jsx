import React, { useCallback, useEffect, useState } from 'react'
import { Btn, Note } from './parts'
import { clientSort, errText, moveToClient, moveToPerson, undoMove } from './peopleApi'
import { fs, redText } from './ui'

const WHERE = { notes: 'заметка', request: 'запрос' }

// «Разобрать» (#561): слева по смыслу — что известно о человеке, ниже — строки карточки клиента. Каждая строка
// переезжает только по тапу и только одна; сделанное остаётся в «Перенесено» с «Вернуть».
export function ClientSort({ s, Sheet, client, onClose }) {
  const [data, setData] = useState(null)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')

  const load = useCallback(() => clientSort(client.id).then(setData).catch((e) => setErr(errText(e))), [client.id])
  useEffect(() => { load() }, [load])

  const run = async (call) => {
    setBusy(true); setErr('')
    try { await call() } catch (e) { setErr(errText(e)) } finally { await load(); setBusy(false) }
  }

  const row = (key, text, hint, label, call) => (
    <div key={key} style={{ display: 'flex', gap: 8, alignItems: 'center', padding: '8px 0', borderBottom: `1px solid ${s.brd}` }}>
      <div style={{ flex: 1, minWidth: 0 }}>
        <div style={{ fontSize: fs(13), color: s.text, wordBreak: 'break-word' }}>{text}</div>
        {hint && <div style={{ fontSize: fs(10), color: s.tM }}>{hint}</div>}
      </div>
      <Btn s={s} disabled={busy} onClick={() => run(call)}>{label}</Btn>
    </div>
  )
  const title = (text) => <div style={{ fontSize: fs(11), color: s.tS, fontWeight: 600, marginTop: 14 }}>{text}</div>

  return (
    <Sheet open s={s} onClose={onClose} title="Разобрать">
      {err && <Note s={s} color={redText(s)}>{err}</Note>}
      {!data && !err && <Note s={s}>Загружаю…</Note>}
      {data && (
        <>
          {title('О человеке (в Людях)')}
          {data.facts.length === 0 && <Note s={s}>Фактов нет</Note>}
          {data.facts.map((f) => row(`f${f.id}`, f.text, null, 'К клиенту', () => moveToClient(client.id, f.id)))}
          {title('У клиента (в Аркане)')}
          {data.lines.length === 0 && <Note s={s}>Заметок и запроса нет</Note>}
          {data.lines.map((l, i) => row(`l${i}`, l.text, WHERE[l.field], 'В Люди', () => moveToPerson(client.id, l.field, l.text)))}
          {data.moved.length > 0 && title('Перенесено')}
          {data.moved.map((m) => row(`m${m.id}`, m.text, m.direction === 'to_client' ? '→ к клиенту' : '→ в Люди', 'Вернуть', () => undoMove(client.id, m.id)))}
        </>
      )}
    </Sheet>
  )
}
