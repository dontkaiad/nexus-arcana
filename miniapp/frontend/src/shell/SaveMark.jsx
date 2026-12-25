// The quiet word beside a thing: it is being saved, it is saved, or it was not and can be sent again.
const WORDS = { saving: 'сохраняется…', saved: 'сохранено', queued: 'ждёт сети', failed: 'не сохранилось' }

export function SaveMark({ row }) {
  if (!row?.state) return null
  return (
    <small className={`savemark ${row.state}`} role="status">
      {WORDS[row.state]}
      {row.retry && <button type="button" onClick={row.retry}>повторить</button>}
    </small>
  )
}
