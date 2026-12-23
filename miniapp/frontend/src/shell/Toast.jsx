import { useSyncExternalStore } from 'react'
import { dismiss, snapshot, subscribe } from '../data/notice.js'

export function Toast() {
  const notice = useSyncExternalStore(subscribe, snapshot)
  if (!notice) return null
  return (
    <div className="toast" role="alert">
      <span>{notice.message}</span>
      {notice.retry && <button type="button" onClick={() => { dismiss(); notice.retry() }}>Повторить</button>}
      <button type="button" aria-label="Закрыть" onClick={dismiss}>×</button>
    </div>
  )
}
