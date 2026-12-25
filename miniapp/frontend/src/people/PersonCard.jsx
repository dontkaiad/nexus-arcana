import { Icon } from '../shell/Brain.jsx'
import { ErrorBox } from '../ui/primitives.jsx'
import React, { useCallback, useEffect, useState } from 'react'
import { ArrowLeft, Pencil } from 'lucide-react'
import FactGroups from './FactGroups'
import MergePicker from './MergePicker'
import PersonEdit from './PersonEdit'
import Accounts from './Accounts'
import BulkReview from './BulkReview'
import SimilarFacts from './SimilarFacts'
import GiveSheet from './GiveSheet'
import { EMPTY_FILTER, applyFilter, clampSelection, flatten, idsOf, regroup, regroupByCategory, toggleId } from './bulkFilter'
import { Btn, Chip, Note, Tick, inputStyle, Label } from './parts'
import {
  addFact, approveAll, approveFact, eraseFact, errText, getPerson, rejectAll, rejectFact, removeAlias, resetAliases, restoreFact, aliasOk, setFactType, reviewPerson, unmergeSimilar, setFactsCategory, giveFacts,
} from './peopleApi'
import { STATUS_LABEL, TYPE_CHOICES, fmtBirthday, fs, haptic, plural, primaryColors, redText, statusColor, typeMeta } from './ui'

// Факт, который заменён более новым: он остаётся в карточке как история.
const isPast = (f) => f.review_status === 'confirmed' && f.is_current === false

// Карточка человека вне режима разбора: правка, ручной факт, склейка, ревью по одному факту.
// embedded — «Я» внутри раздела Памяти: без шапки/аккаунтов, факты по категориям (смена тапом, «Перенести в категорию…»).
export default function PersonCard({ s, Sheet, id, onBack, onChanged, onStartReview, onOpenClient, embedded = false }) {
  const [p, setP] = useState(null)
  const [err, setErr] = useState('')
  const [expanded, setExpanded] = useState(new Set())
  const [edit, setEdit] = useState(false)
  const [merge, setMerge] = useState(false)
  const [adding, setAdding] = useState(false)
  const [text, setText] = useState('')
  const [type, setType] = useState('other')
  const [busy, setBusy] = useState(false)
  const [confirmRej, setConfirmRej] = useState(false)
  const [eraseId, setEraseId] = useState(null)        // факт, для которого ждём второй тап «Стереть»
  const [flt, setFlt] = useState(EMPTY_FILTER)        // фильтры массового разбора (только карточка «Я»)
  const [selected, setSelected] = useState(new Set()) // мультивыбор фактов (чекбоксы)
  const [catFlt, setCatFlt] = useState('all')         // фильтр по категории «Я» (только embedded)
  const [moveOpen, setMoveOpen] = useState(false)      // выбор категории для «Перенести…»
  const [giveIds, setGiveIds] = useState(null)         // факты, которые отдаём другому человеку («Это про…»)

  const load = useCallback(async () => {
    try { setP(await getPerson(id)); setErr('') } catch (e) { setErr(errText(e)) }
  }, [id])
  useEffect(() => { load() }, [load])

  const act = async (fn) => {
    setBusy(true); setErr('')
    try { await fn(); haptic(); await load(); onChanged?.() } catch (e) { setErr(errText(e)) } finally { setBusy(false) }
  }

  const toggle = (fid) => setExpanded((prev) => { const n = new Set(prev); n.has(fid) ? n.delete(fid) : n.add(fid); return n })

  if (!p) {
    return (
      <div>
        <Header s={s} onBack={onBack} title="" />
        {err ? <ErrorBox s={s} error={{ message: err }} refetch={load} /> : <Note s={s}>Загружаю…</Note>}
      </div>
    )
  }
  const pend = p.counts?.pending || 0
  const allFacts = p.is_self ? flatten(p.facts) : []
  const bulkOn = p.is_self && allFacts.length > 0
  const SHOW_MAX = 120                                 // сколько фактов рисуем (остальные — только под действие по фильтру)
  const catMode = embedded && p.is_self
  const catChoices = p.category_choices || []
  const byCat = (arr) => (catMode && catFlt !== 'all' ? arr.filter((f) => f.category === catFlt) : arr)
  const filteredFacts = bulkOn ? byCat(applyFilter(allFacts, flt)) : []
  const shownGroups = bulkOn ? (catMode ? regroupByCategory(filteredFacts.slice(0, SHOW_MAX), catChoices) : regroup(filteredFacts.slice(0, SHOW_MAX))) : p.facts
  const visibleIds = idsOf(shownGroups)
  const sel = clampSelection(selected, visibleIds)     // выбор работает внутри текущего фильтра и видимого набора
  const changeFlt = (f) => { setSelected(new Set()); setFlt(f) }
  // person_status не трогаем: массовое ревью выбранных фактов не должно менять статус самого человека
  const reviewSel = (kind) => act(async () => {
    const ids = [...sel]
    await reviewPerson(p.id, { [kind]: ids, person_status: p.status })
    setSelected(new Set())
  })
  const moveSel = (category) => act(async () => {
    await setFactsCategory(p.id, [...sel], category)
    setSelected(new Set()); setMoveOpen(false)
  })
  const age = p.age != null ? ` · ${p.age} ${plural(p.age, 'год', 'года', 'лет')}` : ''

  return (
    <div>
      {!embedded && <Header s={s} onBack={onBack} title={p.name}
        right={<div onClick={() => setEdit(true)} style={{ width: 44, height: 44, display: 'flex', alignItems: 'center', justifyContent: 'center', cursor: 'pointer' }}><Pencil size={fs(17)} color={s.tS} /></div>} />}

      {!embedded && (<>
      {p.label && p.label !== p.name && <div style={{ fontSize: fs(13), color: s.text, margin: '0 2px 4px' }}>{p.label.slice(p.name.length + 3)}</div>}
      <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', alignItems: 'center', margin: '2px 0 6px' }}>
        {p.is_self
          ? <Chip s={s} color={s.acc}>Я</Chip>
          : <Chip s={s} color={statusColor(s, p.status)}>{STATUS_LABEL[p.status] || p.status}</Chip>}
        <span style={{ fontSize: fs(12), color: s.text, fontWeight: 500 }}>
          <Icon name="cake" /> {fmtBirthday(p.birthday)}{age}
        </span>
        {p.client_id && (
          <span role="button" onClick={() => onOpenClient?.(p.client_id)} style={{ cursor: 'pointer', minHeight: 32, display: 'inline-flex', alignItems: 'center' }}>
            <Chip s={s} color={s.acc}><Icon name="moon" /> Клиент Арканы ›</Chip>
          </span>
        )}
      </div>
      <Accounts s={s} person={p} onChanged={() => { load(); onChanged?.() }} />
      <Aliases s={s} p={p} busy={busy} act={act} />
      {p.notes && <div style={{ fontSize: fs(12), color: s.text, whiteSpace: 'pre-wrap', margin: '4px 0 8px', wordBreak: 'break-word' }}>{p.notes}</div>}

      </>)}

      {err && <Note s={s} color={redText(s)}>{err}</Note>}

      {p.facts.length === 0 && <Note s={s}>Фактов пока нет</Note>}
      {p.is_self && <SimilarFacts s={s} personId={p.id} onChanged={() => { load(); onChanged?.() }} />}
      {catMode && (p.categories || []).length > 0 && (
        <div style={{ display: 'flex', gap: 6, overflowX: 'auto', flexWrap: 'nowrap', margin: '4px -16px 6px', padding: '0 16px', scrollbarWidth: 'none', WebkitOverflowScrolling: 'touch' }}>
          {[{ name: 'all', count: (p.categories || []).reduce((n, c) => n + c.count, 0) }, ...p.categories].map((c) => {
            const on = catFlt === c.name
            return (
              <span key={c.name} role="button" onClick={() => { setSelected(new Set()); setCatFlt(c.name) }} style={{
                flexShrink: 0, minHeight: 34, padding: '6px 10px', borderRadius: 999, fontSize: fs(12), fontWeight: on ? 700 : 500, cursor: 'pointer',
                display: 'inline-flex', alignItems: 'center', color: s.text, border: `1px solid ${on ? s.acc : s.brd}`, background: on ? `${s.acc}22` : 'transparent',
              }}>{c.name === 'all' ? 'Все' : c.name} <span style={{ opacity: 0.7, marginLeft: 4 }}>{c.count}</span></span>
            )
          })}
        </div>
      )}
      {bulkOn && (
        <BulkReview s={s} facts={allFacts} flt={flt} setFlt={changeFlt} busy={busy}
          onApprove={(ids) => act(() => reviewPerson(p.id, { approve: ids }))}
          onReject={(ids) => act(() => reviewPerson(p.id, { reject: ids }))}
          onReset={(ids) => act(() => reviewPerson(p.id, { reset: ids }))} />
      )}
      {bulkOn && filteredFacts.length > SHOW_MAX && (
        <Note s={s}>Показано {SHOW_MAX} из {filteredFacts.length}: действия выше применяются ко всем {filteredFacts.length}</Note>
      )}
      {visibleIds.length > 0 && (
        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', margin: '4px 0 6px' }}>
          <Btn s={s} style={{ flex: 1, minWidth: 140 }} onClick={() => setSelected(new Set(visibleIds))}>☑︎ Выбрать все видимые ({visibleIds.length})</Btn>
          {sel.size > 0 && <Btn s={s} style={{ flex: 1, minWidth: 120 }} onClick={() => setSelected(new Set())}>Снять выбор</Btn>}
        </div>
      )}
      <FactGroups s={s} groups={shownGroups} expanded={expanded} onToggle={toggle} showMentions={p.is_self}
        onChangeType={catMode ? undefined : (f, t) => act(() => setFactType(p.id, f.id, t))}
        categories={catMode ? catChoices : undefined}
        onChangeCategory={catMode ? (f, c) => act(() => setFactsCategory(p.id, [f.id], c)) : undefined}
        onUnmerge={(f, m) => act(() => unmergeSimilar(p.id, f.id, m.id))}
        textStyle={(f) => (f.review_status === 'rejected' ? { textDecoration: 'line-through', color: s.tS } : isPast(f) ? { opacity: 0.6 } : {})}
        left={(f, t) => (
          <>
            <Tick s={s} on={sel.has(f.id)} onClick={() => setSelected(toggleId(sel, f.id))} color={t === 'important' ? s.red : undefined} />
            <div title={f.review_status} style={{ width: 8, height: 8, borderRadius: 4, margin: '0 6px 0 0', flexShrink: 0, background: isPast(f) ? s.tS : statusColor(s, f.review_status) }} />
          </>
        )}
        right={(f) => (
          <div style={{ display: 'flex', alignItems: 'center', flexShrink: 0 }}>
            {p.is_self && f.review_status !== 'rejected' && (
              <div role="button" aria-label="это про другого человека" title="Это про…" onClick={() => setGiveIds([f.id])} style={iconBtn(s.text)}>👤</div>
            )}
            {!p.is_self && p.self_id && f.review_status !== 'rejected' && (
              <div role="button" aria-label="вернуть в Я" title="Вернуть в «Я»" onClick={() => act(() => giveFacts(p.id, [f.id], p.self_id))} style={textBtn(s.text)}>↩︎ в «Я»</div>
            )}
            {f.review_status === 'pending' && (<>
              <div role="button" aria-label="принять" onClick={() => act(() => approveFact(p.id, f.id))} style={iconBtn(s.text)}>✓</div>
              <div role="button" aria-label="отклонить" onClick={() => act(() => rejectFact(p.id, f.id))} style={iconBtn(redText(s))}>✕</div>
            </>)}
            {f.review_status === 'confirmed' && (
              <div role="button" onClick={() => act(() => rejectFact(p.id, f.id))} style={textBtn(redText(s))}>✕ убрать</div>
            )}
          </div>
        )}
        caption={(f) => (
          <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap', margin: '-4px 0 6px 26px' }}>
            <span style={{ fontSize: fs(10), fontWeight: 700, letterSpacing: '0.3px', color: s.text }}>
              {f.review_status === 'pending' ? 'на проверке' : isPast(f) ? 'было раньше' : f.review_status === 'confirmed' ? 'принят' : 'отклонён'}
            </span>
            {f.review_status === 'rejected' && (<>
              <div role="button" onClick={() => act(() => restoreFact(p.id, f.id))} style={pillBtn(s, s.text)}>вернуть</div>
              {eraseId === f.id
                ? <div role="button" onClick={() => { setEraseId(null); act(() => eraseFact(p.id, f.id)) }} style={pillBtn(s, redText(s), true)}>Стереть навсегда?</div>
                : <div role="button" onClick={() => setEraseId(f.id)} style={pillBtn(s, redText(s))}>Стереть</div>}
            </>)}
          </div>
        )}
      />

      {adding ? (
        <div style={{ marginTop: 8 }}>
          <Label s={s}>Новый факт</Label>
          <input value={text} onChange={(e) => setText(e.target.value)} placeholder="Например: аллергия на орехи" style={inputStyle(s)} />
          <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', margin: '8px 0' }}>
            {TYPE_CHOICES.map((t) => (
              <div key={t} onClick={() => setType(t)} style={{
                padding: '8px 12px', minHeight: 36, borderRadius: 999, fontSize: fs(12), cursor: 'pointer',
                border: `1px solid ${type === t ? primaryColors(s).background : s.tS}`, background: type === t ? primaryColors(s).background : 'transparent', color: type === t ? primaryColors(s).color : s.text,
              }}>{typeMeta(t).label.toLowerCase()}</div>
            ))}
          </div>
          <div style={{ display: 'flex', gap: 8 }}>
            <Btn s={s} style={{ flex: 1 }} onClick={() => { setAdding(false); setText('') }}>Отмена</Btn>
            <Btn s={s} kind="primary" style={{ flex: 1 }} disabled={busy || !text.trim()}
              onClick={() => act(async () => { await addFact(p.id, text.trim(), type); setText(''); setAdding(false) })}>Добавить</Btn>
          </div>
        </div>
      ) : (
        <Btn s={s} style={{ marginTop: 6 }} onClick={() => setAdding(true)}>＋ Добавить факт</Btn>
      )}

      {sel.size > 0 && (
        <div data-selection-bar="1" className="glass" style={{
          position: 'sticky', bottom: 8, zIndex: 20, display: 'flex', alignItems: 'center', gap: 8, padding: '8px 10px', margin: '10px 0',
          boxShadow: '0 4px 18px rgba(0,0,0,0.25)',
        }}>
          <span style={{ fontSize: fs(13), fontWeight: 700, color: s.text, flex: 1, minWidth: 0 }}>Выбрано {sel.size}:</span>
          <Btn s={s} kind="primary" disabled={busy} style={{ minWidth: 104 }} onClick={() => reviewSel('approve')}>✓ Принять</Btn>
          <Btn s={s} kind="danger" disabled={busy} style={{ minWidth: 104 }} onClick={() => reviewSel('reject')}>✕ Отклонить</Btn>
          {catMode && <Btn s={s} disabled={busy} style={{ minWidth: 104 }} onClick={() => setMoveOpen(!moveOpen)}>Перенести…</Btn>}
          {p.is_self && <Btn s={s} disabled={busy} style={{ minWidth: 104 }} onClick={() => setGiveIds([...sel])}><Icon name="user" /> Отдать…</Btn>}
          {!p.is_self && p.self_id && <Btn s={s} disabled={busy} style={{ minWidth: 104 }} onClick={() => act(async () => { await giveFacts(p.id, [...sel], p.self_id); setSelected(new Set()) })}>↩︎ В «Я»</Btn>}
        </div>
      )}
      {catMode && sel.size > 0 && moveOpen && (
        <div className="glass" style={{ padding: '8px 10px', margin: '0 0 10px' }}>
          <div style={{ fontSize: fs(12), fontWeight: 700, color: s.text, marginBottom: 6 }}>Перенести {sel.size} в категорию:</div>
          <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
            {catChoices.map((c) => (
              <span key={c} role="button" onClick={() => !busy && moveSel(c)} style={{
                minHeight: 36, padding: '0 12px', borderRadius: 18, display: 'inline-flex', alignItems: 'center', cursor: 'pointer',
                fontSize: fs(12), fontWeight: 600, color: s.text, border: `1px solid ${s.brd}`,
              }}>{c}</span>
            ))}
          </div>
        </div>
      )}

      <div style={{ display: 'flex', flexDirection: 'column', gap: 8, marginTop: 16 }}>
        {p.is_self && pend > 0 && onStartReview && (
          <Btn s={s} kind="primary" onClick={() => onStartReview(p.id)}>Разобрать по одному ({pend})</Btn>
        )}
        {pend > 0 && !p.is_self && (
          <Btn s={s} kind={p.is_self ? 'ghost' : 'primary'} disabled={busy} onClick={() => act(() => approveAll(p.id))}>✓ Принять все ({pend}){p.is_self ? '' : ' и подтвердить'}</Btn>
        )}
        {!p.is_self && <div style={{ display: 'flex', gap: 8 }}>
          <Btn s={s} style={{ flex: 1 }} onClick={() => setMerge(true)}>Склеить с…</Btn>
          {p.status === 'rejected'
            ? <Btn s={s} style={{ flex: 1 }} disabled={busy} onClick={() => act(() => approveAll(p.id))}>Вернуть</Btn>
            : confirmRej
              ? <Btn s={s} kind="danger" style={{ flex: 1 }} disabled={busy} onClick={() => act(async () => { await rejectAll(p.id); setConfirmRej(false) })}>Точно отклонить?</Btn>
              : <Btn s={s} kind="danger" style={{ flex: 1 }} onClick={() => setConfirmRej(true)}>Не мой чел</Btn>}
        </div>}
      </div>

      {p.is_self && <GiveSheet s={s} Sheet={Sheet} personId={p.id} ids={giveIds} onClose={() => setGiveIds(null)}
        onDone={() => { setGiveIds(null); setSelected(new Set()); load(); onChanged?.() }} />}
      <PersonEdit s={s} Sheet={Sheet} person={p} open={edit} onClose={() => setEdit(false)}
        onSaved={() => { setEdit(false); load(); onChanged?.() }} />
      <MergePicker s={s} Sheet={Sheet} person={p} open={merge} onClose={() => setMerge(false)}
        onMerged={() => { setMerge(false); onChanged?.(); onBack() }} />
    </div>
  )
}

const RESET_OVER = 5       // больше стольких «других имён» — показываем «Сбросить»

// «Другие имена»: обычные — чипы; спорные (совпали с именем/алиасом другого) — строка с подписью «также у: …» и ✕ в один тап.
function Aliases({ s, p, busy, act }) {
  const [confirmReset, setConfirmReset] = useState(false)
  const info = p.aliases_info || (p.aliases || []).map((a) => ({ alias: a, also: [] }))
  if (info.length === 0) return null
  const plain = info.filter((i) => i.also.length === 0)
  const disputed = info.filter((i) => i.also.length > 0)
  return (
    <div style={{ marginBottom: 6 }}>
      {plain.length > 0 && (
        <div style={{ display: 'flex', gap: 4, flexWrap: 'wrap', marginBottom: 4 }}>
          {plain.map((i) => <Chip key={i.alias} s={s}>{i.alias}</Chip>)}
        </div>
      )}
      {disputed.map((i) => (
        <div key={i.alias} data-disputed="1" style={{
          display: 'flex', alignItems: 'center', gap: 8, minHeight: 44, padding: '2px 4px 2px 12px', marginBottom: 4, borderRadius: 12,
          border: `1px solid ${s.amber}`, background: `${s.amber}26`,
        }}>
          <div style={{ flex: 1, minWidth: 0, wordBreak: 'break-word' }}>
            <div style={{ fontSize: fs(13), fontWeight: 600, color: s.text }}>{i.alias}</div>
            <div style={{ fontSize: fs(11), color: s.text }}>
              также у: {i.also.map((o) => (o.is_self ? 'Я' : o.name)).join(', ')}
            </div>
          </div>
          <div role="button" aria-label="тёзки, ок" onClick={() => !busy && act(() => aliasOk(p.id, i.alias))}
            style={{ minHeight: 44, padding: '0 10px', display: 'flex', alignItems: 'center', fontSize: fs(12), fontWeight: 700, color: s.text, cursor: 'pointer', flexShrink: 0, textDecoration: 'underline', textDecorationStyle: 'dotted', textUnderlineOffset: 3 }}>Тёзки, ок</div>
          <div role="button" aria-label="убрать другое имя" onClick={() => !busy && act(() => removeAlias(p.id, i.alias))}
            style={{ width: 44, height: 44, display: 'flex', alignItems: 'center', justifyContent: 'center', fontSize: 18, fontWeight: 700, color: redText(s), cursor: 'pointer', flexShrink: 0 }}>✕</div>
        </div>
      ))}
      {!p.is_self && info.length > RESET_OVER && (
        confirmReset
          ? <Btn s={s} kind="danger" style={{ marginTop: 4 }} disabled={busy}
              onClick={() => act(async () => { await resetAliases(p.id); setConfirmReset(false) })}>Точно сбросить {info.length} имён? Останется только имя</Btn>
          : <Btn s={s} style={{ marginTop: 4 }} onClick={() => setConfirmReset(true)}>Сбросить другие имена ({info.length})</Btn>
      )}
    </div>
  )
}

const textBtn = (c) => ({
  minHeight: 44, padding: '0 10px', display: 'flex', alignItems: 'center', fontSize: 13, fontWeight: 700, color: c,
  cursor: 'pointer', whiteSpace: 'nowrap',
})

const pillBtn = (s, c, strong) => ({
  minHeight: 36, padding: '6px 12px', borderRadius: 999, display: 'inline-flex', alignItems: 'center', fontSize: 12, fontWeight: 600,
  color: c, border: `1px solid ${c}66`, cursor: 'pointer', background: strong ? `${c}22` : 'transparent',
})

const iconBtn = (c) => ({
  width: 40, height: 44, display: 'flex', alignItems: 'center', justifyContent: 'center',
  fontSize: 18, color: c, cursor: 'pointer', fontWeight: 700,
})

export function Header({ s, onBack, title, right, sub }) {
  return (
    <div className="win-head" style={{ display: 'flex', alignItems: 'center', gap: 4, minHeight: 48 }}>
      {onBack && <div onClick={onBack} style={{ width: 44, height: 44, marginLeft: -10, display: 'flex', alignItems: 'center', justifyContent: 'center', cursor: 'pointer' }}>
        <ArrowLeft size={fs(20)} color={s.text} />
      </div>}
      <div style={{ flex: 1, minWidth: 0 }}>
        <div className="page-title" style={{ whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>{title}</div>
        {sub}
      </div>
      {right}
    </div>
  )
}
