// The one line: what is written is searched in every section at once, Enter writes it down. No model.
import { useEffect, useMemo, useRef, useState } from 'react'
import { findItems, isSlash } from './logic.js'

export function Line({ night, items, labels, kinds, onFocus, onHit, onWrite, onKind, busy, error }) {
  const [text, setText] = useState('')
  const [focus, setFocus] = useState(false)
  const input = useRef(null)
  const hits = useMemo(() => findItems(items, text, 5), [items, text])

  useEffect(() => {
    const key = (e) => {
      const at = document.activeElement
      if (at === input.current && e.key === 'Escape') {
        if (input.current.value) setText('')
        else input.current.blur()
      } else if (isSlash(e) && !/^(INPUT|TEXTAREA|SELECT)$/.test(at?.tagName) && !at?.isContentEditable) {
        e.preventDefault()
        input.current?.focus()
      }
    }
    window.addEventListener('keydown', key)
    return () => window.removeEventListener('keydown', key)
  }, [])

  const submit = async (e) => {
    e.preventDefault()
    const line = text.trim()
    if (!line || busy) return
    if (await onWrite(line)) { setText(''); input.current?.blur() }
  }

  return (
    <form className="line" onSubmit={submit} onFocus={() => { setFocus(true); onFocus?.() }}
      onBlur={(e) => { if (!e.currentTarget.contains(e.relatedTarget)) setFocus(false) }}>
      <label className="glass find">
        <input ref={input} value={text} onChange={(e) => setText(e.target.value)} autoComplete="off"
          aria-label="Записать или найти" placeholder={night ? 'Запиши работу или найди клиента' : 'Запиши дело или найди что угодно'} />
        <kbd>/</kbd>
      </label>
      {error && <p className="line-error" role="alert">{error}</p>}
      {focus && text.trim().length >= 2 && (
        <div className="glass drop" data-dense>
          <p className="hint">{busy ? 'Записываю' : `Enter: записать ${night ? 'работой' : 'делом'}`}</p>
          {hits.map((h, i) => (
            <button key={`${h.section}-${i}`} type="button" className="hit" onClick={() => { setText(''); input.current?.blur(); onHit(h) }}>
              <b>{h.title}</b><small>{labels[h.section]}{h.sub ? `, ${h.sub}` : ''}</small>
            </button>
          ))}
          <div className="kinds">
            <span>Записать другое:</span>
            {kinds.map((k) => (
              <button key={k.key} type="button" className="chip" onClick={() => { input.current?.blur(); onKind(k.key) }}>{k.label}</button>
            ))}
          </div>
        </div>
      )}
    </form>
  )
}
