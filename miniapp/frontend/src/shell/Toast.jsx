import { useSyncExternalStore } from 'react'
import { dismiss, snapshot, subscribe } from '../data/notice.js'
import './toast.css'

export function Toast() {
  const notice = useSyncExternalStore(subscribe, snapshot)
  if (!notice) return null
  return (
    <div className={`toast${notice.label === 'Отменить' || notice.answers ? ' calm' : ''}${notice.answers ? ' ask' : ''}`} role="alert">
      <span>{notice.message}</span>
      {notice.answers?.map((a) => <button key={a.label} type="button" onClick={() => { dismiss(); a.run() }}>{a.label}</button>)}
      {notice.retry && <button type="button" onClick={() => { dismiss(); notice.retry() }}>{notice.label}</button>}
      <button type="button" aria-label="Закрыть" onClick={dismiss}>×</button>
    </div>
  )
}
