// One way to change something: shown at once, taken back and offered again if the server did not take it.
import { apiPost } from '../api'
import { patch } from './store.js'
import { dismiss, notify } from './notice.js'

export async function act(path, body, changes = []) {
  dismiss()
  const undo = changes.map(([p, change]) => patch(p, change))
  try {
    return (await apiPost(path, body)) || {}
  } catch (e) {
    if (e.queued) return {}
    undo.reverse().forEach((back) => back())
    if (e.declined) return null                                  // «no» to a question is not a failure
    if (e.said) notify(e.said)                                   // a refusal with a reason: a retry would get it again
    else notify('Не сохранилось', () => act(path, body, changes))
    return null
  }
}
