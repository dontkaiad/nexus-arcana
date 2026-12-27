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

const rubles = (amount) => `${amount.toLocaleString('ru-RU', { maximumFractionDigits: 2 })} ₽`

// «done» of a task whose note names a sum without a currency: nothing is written until «Да»
function askExpense({ task_id: id, cycle, amount }, token) {
  const back = token ? { retry: () => takeBack(token), label: 'Отменить' } : {}
  const send = async (write) => {
    try {
      const { expense } = await apiPost(`/api/tasks/${id}/expense`, { cycle, write })
      if (!write) return
      if (!expense) notify('Этот вопрос уже закрыт, расход не записан')
      else notify(`Расход ${rubles(expense.amount)} записан`, back.retry, { label: back.label, ms: 6000 })
    } catch {
      notify('Не получилось записать расход', () => send(write))
    }
  }
  notify(`Сделано. Записать расход ${rubles(amount)}?`, back.retry,
    { label: back.label, answers: [{ label: 'Да', run: () => send(true) }, { label: 'Нет', run: () => send(false) }] })
}

// a «done» that wrote the expense of the task's note says how much, next to the way back
// a moved meeting and a move that could not keep the reminder say so
const said = (answer) => {
  if (answer?.expense) return `Сделано · расход ${Math.round(answer.expense.amount).toLocaleString('ru-RU')} ₽`
  const meeting = (answer?.meeting_moved && 'встреча перенесена') || (answer?.meeting_cancelled && 'встреча отменена')
  const news = [meeting && (answer.notify_warn || meeting), answer?.reminder_dropped && 'напоминание снято: уже в прошлом']
  return ['Сделано', ...news.filter(Boolean)].join(' · ')
}

onUndoable((token, answer) => {
  if (answer?.ask_expense) askExpense(answer.ask_expense, token)
  else if (token) notify(said(answer), () => takeBack(token), { label: 'Отменить', ms: 6000 })
  else notify(said(answer))                         // the friend is told already: no way back to offer
})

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
