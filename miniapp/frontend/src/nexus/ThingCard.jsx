// A thing to buy or a thing at home, opened short: name, category, priority, price or place, note. A press on a line edits it,
// saved at once with «Отменить». Empty lines and the rare switches wait under «Ещё».
import { useState } from 'react'
import { apiPatch, apiPost } from '../api'
import { useApi } from '../hooks/useApi'
import { write } from '../data/pending.js'
import { notify } from '../data/notice.js'
import { SaveMark } from '../shell/SaveMark.jsx'
import { formatRub } from '../adapters'
import { catName } from '../shell/logic.js'

const PRIOS = [['🔴', 'Срочно'], ['🟡', 'Важно'], ['⚪', 'Потом']]

const day = (iso) => {
  const d = new Date(`${iso}T12:00:00`)
  const year = d.getFullYear() !== new Date().getFullYear()
  return d.toLocaleDateString('ru-RU', { day: 'numeric', month: 'long', ...(year && { year: 'numeric' }) }).replace(' г.', '')
}

function Line({ label, value, shown, onSave, type = 'text', multiline }) {
  const [draft, setDraft] = useState(null)
  if (draft === null) {
    return (
      <button type="button" className="line" onClick={() => setDraft(String(value ?? ''))}>
        <small>{label}</small><span>{shown ?? value ?? ''}</span>
      </button>
    )
  }
  const done = () => { setDraft(null); if (draft.trim() !== String(value ?? '')) onSave(draft.trim()) }
  const Field = multiline ? 'textarea' : 'input'
  return (
    <label className="line">
      <small>{label}</small>
      <Field autoFocus aria-label={label} value={draft} type={multiline ? undefined : type} rows={multiline ? 3 : undefined}
        inputMode={type === 'number' ? 'numeric' : undefined} onChange={(e) => setDraft(e.target.value)} onBlur={done}
        onKeyDown={(e) => {
          if (e.key === 'Enter' && !multiline) e.currentTarget.blur()
          if (e.key === 'Escape') { e.stopPropagation(); setDraft(null) }
        }} />
    </label>
  )
}

// the date is read in words; the browser's own picker lies under the words
function DateLine({ label, value, onSave }) {
  return (
    <div className="line date">
      <small>{label}</small>
      <span>{value ? day(value) : 'выбрать'}</span>
      <input type="date" aria-label={label} value={value} onChange={(e) => onSave(e.target.value)}
        onClick={(e) => { try { e.currentTarget.showPicker() } catch { /* the field itself still works */ } }} />
      {value && <button type="button" className="chip" onClick={() => onSave('')}>Без срока</button>}
    </div>
  )
}

function Tiles({ label, options, value, onPick }) {
  return (
    <div className="pick" role="group" aria-label={label}>
      <small>{label}</small>
      <div>
        {options.map(([v, text]) => (
          <button key={v} type="button" className="chip" aria-pressed={v === value} onClick={() => onPick(v)}>{text}</button>
        ))}
      </div>
    </div>
  )
}

export function ThingCard({ item, kind, row, onSaved, onGone }) {
  const [more, setMore] = useState(false)
  const [removing, setRemoving] = useState(null)   // null → 'ask' → 'going'
  const { data: cats } = useApi('/api/categories?type=list')

  const now = {
    name: item.name, category: item.catFull || '', priority: (item.priority || '').split(' ')[0], price_plan: item.pricePlan || '',
    location: item.location || '', note: item.note || '', store: item.source || '', qty: item.qty ?? '', expires: (item.expires || '').slice(0, 10),
    recurring: !!item.recurring, forSitter: !!item.forSitter, sitterHidden: !!item.sitterHidden, ...row?.fields,
  }

  // the list's row carries the same names as the card for what both show
  const send = (fields, call) => write(item.id, fields, call, onSaved)
  const save = (fields, body = fields) => send(fields, () => apiPatch(`/api/lists/${item.id}`, body))
  const number = (key, v) => { const n = parseFloat(String(v).replace(/[\s₽]/g, '').replace(',', '.')) || 0; save({ [key]: n || '' }, { [key]: n }) }

  const offered = cats?.categories || []
  const front = [...new Set([now.category, ...(cats?.frequent || offered).slice(0, 4)].filter(Boolean))]
  const others = offered.filter((c) => !front.includes(c))
  const tile = (c) => [c, catName(c)]

  // [filled, line]: a filled line stands in the card, an empty one under «Ещё»
  const lines = [
    ...(kind === 'buy'
      ? [[!!now.price_plan, <Line key="price" label="Цена, ₽" type="number" value={now.price_plan} shown={now.price_plan ? `${formatRub(now.price_plan)} ₽` : ''} onSave={(v) => number('price_plan', v)} />]]
      : [[!!now.location, <Line key="place" label="Где лежит" value={now.location} onSave={(v) => save({ location: v })} />]]),
    [!!now.note, <Line key="note" label="Заметка" multiline value={now.note} onSave={(v) => save({ note: v })} />],
    ...(kind === 'buy' ? [[!!now.store, <Line key="store" label="Магазин" value={now.store} onSave={(v) => save({ store: v })} />]] : []),
    [now.qty !== '' && !(kind === 'buy' && now.qty === 1), <Line key="qty" label="Количество" type="number" value={now.qty} onSave={(v) => number('qty', v)} />],
    [!!now.expires, <DateLine key="exp" label="Срок годности" value={now.expires} onSave={(v) => save({ expires: v })} />],
  ]

  const flag = (label, key, path, field) => (
    <button type="button" className="chip" aria-pressed={now[key]}
      onClick={() => send({ [key]: !now[key] }, () => apiPost(`/api/lists/${item.id}/${path}`, { [field]: !now[key] }))}>{label}</button>
  )
  // the second press on the same place deletes; while it goes, more presses send nothing
  const remove = async () => {
    if (removing === 'going') return
    if (removing !== 'ask') return setRemoving('ask')
    setRemoving('going')
    try { await apiPost(`/api/lists/${item.id}/delete`, {}); onSaved(); onGone() } catch (e) {
      if (e.queued) return onGone()        // it waits for the network and will go: nothing has failed
      setRemoving(null); notify('Не получилось удалить', again)
    }
  }
  const again = async () => {
    try { await apiPost(`/api/lists/${item.id}/delete`, {}); onSaved(); onGone() } catch { notify('Не получилось удалить', again) }
  }

  return (
    <div className="task-card thing">
      <SaveMark row={row} />
      <Line label="Название" value={now.name} onSave={(v) => v && save({ name: v })} />
      {front.length > 0 && <Tiles label="Категория" options={front.map(tile)} value={now.category} onPick={(category) => save({ category })} />}
      {kind === 'buy' && <Tiles label="Приоритет" options={PRIOS} value={now.priority} onPick={(p) => { const priority = p === now.priority ? '' : p; save({ priority }) }} />}
      {lines.filter(([filled]) => filled).map(([, line]) => line)}
      <button type="button" className="chip more" aria-expanded={more} onClick={() => setMore(!more)}>Ещё</button>
      {more && (
        <>
          {others.length > 0 && <Tiles label="Другие категории" options={others.map(tile)} value={now.category} onPick={(category) => save({ category })} />}
          {lines.filter(([filled]) => !filled).map(([, line]) => line)}
          <div className="pick"><div>
            <button type="button" className="chip" aria-pressed={now.recurring} onClick={() => save({ recurring: !now.recurring })}>Повторяющаяся</button>
            {kind === 'buy' ? flag('Показывать ситтеру', 'forSitter', 'sitter', 'for_sitter') : flag('Скрыть от ситтера', 'sitterHidden', 'sitter-hidden', 'hidden')}
            <button type="button" className="chip" disabled={removing === 'going'} onClick={remove}>{removing ? 'Точно удалить?' : 'Удалить'}</button>
          </div></div>
        </>
      )}
    </div>
  )
}
