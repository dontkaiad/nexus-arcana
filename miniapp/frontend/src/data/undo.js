// «Отменить» for the last one-press action (#512). The server keeps what was before and answers a write with a token;
// every write goes through apiPost, so no button has code of its own for this.
import { useEffect, useRef } from 'react'
import { apiPost, onUndoable } from '../api'
import { notify } from './notice.js'

const listeners = new Set()

async function takeBack(token) {
  try {
    await apiPost('/api/undo', { token })
    listeners.forEach((f) => f(token))
  } catch (e) {
    if (e.status === 409) notify('Отменить уже нельзя')
    else notify('Не получилось отменить', () => takeBack(token))
  }
}

// a «done» that wrote the expense of the task's note says how much, next to the way back
// a moved meeting and a move that could not keep the reminder say so
const said = (answer) => {
  if (answer?.expense) return `Сделано · расход ${Math.round(answer.expense.amount).toLocaleString('ru-RU')} ₽`
  const meeting = (answer?.meeting_moved && 'встреча перенесена') || (answer?.meeting_cancelled && 'встреча отменена')
  const news = [meeting && (answer.notify_warn || meeting), answer?.reminder_dropped && 'напоминание снято: уже в прошлом']
  return ['Сделано', ...news.filter(Boolean)].join(' · ')
}

onUndoable((token, answer) => (token
  ? notify(said(answer), () => takeBack(token), { label: 'Отменить', ms: 6000 })
  : notify(said(answer))))                          // the friend is told already: no way back to offer

// what a screen keeps on its own on top of the server's data is forgotten when an action is taken back;
// `reset` gets the token of that action
export function useUndone(reset) {
  const last = useRef(reset)
  useEffect(() => { last.current = reset })
  useEffect(() => {
    const f = (token) => last.current(token)
    listeners.add(f)
    return () => listeners.delete(f)
  }, [])
}
