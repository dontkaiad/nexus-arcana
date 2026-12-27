import { notify } from './data/notice.js'
import { enqueue, flushOutbox, isOfflineEligible, laneOf, outboxCount, outboxList } from './outbox'

const BASE = import.meta.env.VITE_API_BASE || ''

function getInitData() {
  if (typeof window !== 'undefined' && window.Telegram?.WebApp?.initData) {
    return window.Telegram.WebApp.initData
  }
  return import.meta.env.VITE_DEV_INIT_DATA || ''
}

// Бросается когда мутация не ушла из-за отсутствия сети, но легла в
// офлайн-очередь (#189). UI показывает «📴 сохранено локально», не «ошибка».
export class OfflineQueuedError extends Error {
  constructor(entry) {
    super('offline — записано локально, отправлю при связи')
    this.name = 'OfflineQueuedError'
    this.queued = true
    this.entry = entry
  }
}

// Ошибка от сервера (2xx не пришёл). permanent=true для 4xx (не ретраить).
class HttpError extends Error {
  constructor(status, statusText, bodyText) {
    super(`${status} ${statusText}${bodyText ? ` — ${bodyText.slice(0, 120)}` : ''}`)
    this.name = 'HttpError'
    this.status = status
    // 424: the server is alive, the module behind it (the Atelier) did not answer: the entry waits, the queue goes on
    this.held = status === 424
    this.permanent = status >= 400 && status < 500 && status !== 429 && !this.held
    try {                          // a refusal with words of its own: {"detail": {"code", "message"}}
      const { detail } = JSON.parse(bodyText)
      this.code = detail?.code
      this.said = detail?.message
    } catch { /* not such a body */ }
  }
}

function isNetworkError(e) {
  // fetch() бросает TypeError при обрыве сети / DNS / CORS-preflight fail
  return e instanceof TypeError || /network|failed to fetch|load failed/i.test(e?.message || '')
}

async function _raw(method, path, { body, headers = {}, idempotencyKey } = {}) {
  const h = { 'X-Telegram-Init-Data': getInitData(), ...headers }
  if (body !== undefined) h['Content-Type'] = 'application/json'
  if (idempotencyKey) h['Idempotency-Key'] = idempotencyKey
  const r = await fetch(`${BASE}${path}`, {
    method,
    headers: h,
    body: body !== undefined ? JSON.stringify(body ?? {}) : undefined,
  })
  if (!r.ok) {
    // #222: браузерный доступ (core.heylark.dev) без Telegram initData и без
    // валидной hl_session-куки — не показываем голый JSON 401, а уводим на
    // единый SSO-логин. Внутри настоящего Telegram Mini App initData всегда
    // есть, там 401 (и тем более 403 — не тот tg_id) остаётся обычной ошибкой.
    if (r.status === 401 && !getInitData()) {
      window.location.href = 'https://login.heylark.dev/?next=' + encodeURIComponent(window.location.href)
      return new Promise(() => {}) // навигация уже пошла — не резолвим, чтобы UI не мигнул ошибкой
    }
    const text = await r.text().catch(() => '')
    throw new HttpError(r.status, r.statusText, text)
  }
  return r.json()
}

// Мутация с офлайн-очередью. offline или сетевая ошибка на eligible-пути →
// enqueue + OfflineQueuedError.
async function _mutate(method, path, body, opts = {}) {
  const offline =
    typeof navigator !== 'undefined' && navigator.onLine === false
  const eligible = isOfflineEligible(path)

  const queue = () => new OfflineQueuedError(enqueue({ method, path, body, label: opts.label, idempotencyKey: opts.idempotencyKey }))
  // a write of a thing that already waits joins its queue, it does not overtake it
  const behind = eligible && outboxList().some((e) => laneOf(e) === laneOf({ path, body }))
  if ((offline || behind) && eligible) {
    const error = queue()
    if (!offline) setTimeout(flushOfflineQueue)     // the network is here: no reason to wait for the next round
    throw error
  }
  try {
    const answer = await _raw(method, path, { body, idempotencyKey: opts.idempotencyKey })
    if (!opts.quiet) watchers.forEach((f) => f())     // quiet: nothing on the screen changed
    if (answer?.undo || answer?.meeting_moved || answer?.meeting_cancelled || answer?.ask_expense) undoables.forEach((f) => f(answer.undo, answer))
    return answer
  } catch (e) {
    // moving a task with a meeting: one question first; «no» changes nothing, neither the task nor the meeting
    if (e.code === 'meeting' && !body?.meeting) {
      if (window.confirm(e.said)) return _mutate(method, path, { ...body, meeting: true }, opts)
      e.declined = true
      throw e
    }
    // a silent module (424): a tick of its step waits in the queue
    if ((isNetworkError(e) || (e.held && body?.item_id)) && eligible) {
      throw queue()
    }
    throw e
  }
}

// who wants to know that the server has taken a change
const watchers = new Set()
export const onChanged = (f) => { watchers.add(f); return () => watchers.delete(f) }
const undoables = new Set()
export const onUndoable = (f) => { undoables.add(f); return () => undoables.delete(f) }

// who wants to know what was changed and whether it went through: `done` is sent, queued or failed
const writes = new Set()
export const onWrite = (f) => { writes.add(f); return () => writes.delete(f) }
async function _write(method, path, body, opts) {
  const tell = (done) => writes.forEach((f) => f({ done, method, path, body }))
  try {
    const answer = await _mutate(method, path, body, opts)
    tell('sent')
    return answer
  } catch (e) {
    if (!e.declined) tell(e.queued ? 'queued' : 'failed')
    throw e
  }
}

// ── Публичный API ───────────────────────────────────────────────────────────

export async function apiGet(path) {
  return _raw('GET', path)
}

export async function apiPost(path, body, opts = {}) {
  return _write('POST', path, body, opts)
}

export async function apiPatch(path, body, opts = {}) {
  return _write('PATCH', path, body, opts)
}

export async function apiDelete(path, opts = {}) {
  return _write('DELETE', path, undefined, opts)
}

// SSE-поток (#191): парсит "data: {...}\n\n" построчно и допечатывает через
// onDelta по мере прихода. Не используем native EventSource — он не умеет
// выставлять кастомные заголовки, а авторизация Mini App идёт через
// X-Telegram-Init-Data (см. getInitData), не через cookie. Возвращает
// финальное "done"-событие ({summary, cached, ...}) или null, если поток
// оборвался без него (ошибка сети/сервера на середине).
export async function apiStream(path, onDelta) {
  const r = await fetch(`${BASE}${path}`, {
    headers: { 'X-Telegram-Init-Data': getInitData() },
  })
  if (!r.ok) {
    const text = await r.text().catch(() => '')
    throw new Error(`${r.status} ${r.statusText}${text ? ` — ${text.slice(0, 120)}` : ''}`)
  }
  const reader = r.body.getReader()
  const decoder = new TextDecoder()
  let buf = ''
  let finalEvent = null
  while (true) {
    const { done, value } = await reader.read()
    if (done) break
    buf += decoder.decode(value, { stream: true })
    let idx
    while ((idx = buf.indexOf('\n\n')) !== -1) {
      const block = buf.slice(0, idx).trim()
      buf = buf.slice(idx + 2)
      if (!block.startsWith('data: ')) continue
      const evt = JSON.parse(block.slice('data: '.length))
      if (evt.error) {
        throw new Error(evt.error)
      } else if (evt.done) {
        finalEvent = evt
      } else if (evt.delta !== undefined) {
        onDelta(evt.delta)
      }
    }
  }
  return finalEvent
}

// ── Офлайн-очередь: досыл ──────────────────────────────────────────────────

async function _sendQueued(entry) {
  try {
    const answer = await _raw(entry.method, entry.path, {
      body: entry.method === 'DELETE' ? undefined : entry.body,
      idempotencyKey: entry.idempotencyKey,
    })
    if (answer?.ask_expense) undoables.forEach((f) => f(answer.undo, answer))
    return answer
  } catch (e) {
    if (e instanceof HttpError && e.permanent) {
      // a queued change the server refuses is dropped from the queue: never silently
      if (e.said) notify(e.code === 'meeting' ? 'Не поменял: у дела встреча, сделай это ещё раз' : `Не сохранилось: ${e.said}`)
      e.permanent = true
      throw e
    }
    // сетевая / 5xx / 429 — оставить в очереди
    throw e
  }
}

export async function flushOfflineQueue() {
  if (typeof navigator !== 'undefined' && navigator.onLine === false) {
    return { sent: 0, failed: 0, remaining: outboxCount(), offline: true }
  }
  return flushOutbox(_sendQueued)
}

export { outboxCount, isOfflineEligible } from './outbox'
