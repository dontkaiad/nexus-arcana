// Тонкая обёртка над /api/people. Мутации идут мимо офлайн-очереди (путь не в whitelist
// outbox): ревью должно либо пройти сразу, либо показать ошибку — не «записано локально».
import { apiDelete, apiGet, apiPatch, apiPost } from '../api'

const qs = (o) => {
  const p = Object.entries(o).filter(([, v]) => v !== undefined && v !== null && v !== '')
  return p.length ? '?' + p.map(([k, v]) => `${k}=${encodeURIComponent(v)}`).join('&') : ''
}

export const listPeople = ({ status, q } = {}) => apiGet('/api/people' + qs({ status, q }))
export const createPerson = (body) => apiPost('/api/people', body)
export const getPerson = (id) => apiGet(`/api/people/${id}`)
export const patchPerson = (id, body) => apiPatch(`/api/people/${id}`, body)

// Пакетное ревью (одна транзакция): approve/reject — id фактов; reset + person_status:'pending' — undo.
export const reviewPerson = (id, { approve = [], reject = [], reset = [], person_status = 'confirmed' } = {}) =>
  apiPost(`/api/people/${id}/review`, { approve, reject, reset, person_status })

export const approveFact = (id, fid) => apiPost(`/api/people/${id}/facts/${fid}/approve`, {})
export const rejectFact = (id, fid) => apiPost(`/api/people/${id}/facts/${fid}/reject`, {})
export const restoreFact = (id, fid) => apiPost(`/api/people/${id}/facts/${fid}/restore`, {})
export const eraseFact = (id, fid) => apiPost(`/api/people/${id}/facts/${fid}/erase`, {})
export const setFactType = (id, fid, type) => apiPost(`/api/people/${id}/facts/${fid}/type`, { type })
// Категория фактов карточки «Я»: один факт тапом или пачка («Перенести в категорию…»)
export const setFactsCategory = (id, ids, category) => apiPost(`/api/people/${id}/facts/category`, { ids, category })
// «Это про…»: отдать факты другому человеку (to — id карточки или {name, relation}); обратно в «Я» — to = id карточки «Я»
export const suggestOwner = (id, ids) => apiPost(`/api/people/${id}/facts/suggest-owner`, { ids })
export const giveFacts = (id, ids, to) =>
  apiPost(`/api/people/${id}/facts/give`, typeof to === 'object' ? { ids, new_person: to } : { ids, to_person_id: to })
export const approveAll = (id) => apiPost(`/api/people/${id}/approve-all`, {})
export const rejectAll = (id) => apiPost(`/api/people/${id}/reject-all`, {})
export const addFact = (id, text, type) => apiPost(`/api/people/${id}/facts`, { text, type })
// «Похожие» факты карточки «Я»: группы, объединить (keep_id остаётся), «Это разное», разъединить
export const similarFacts = (id) => apiGet(`/api/people/${id}/similar`)
export const mergeSimilar = (id, keepId, ids) => apiPost(`/api/people/${id}/similar/merge`, { keep_id: keepId, ids })
export const dismissSimilar = (id, ids) => apiPost(`/api/people/${id}/similar/dismiss`, { ids })
export const unmergeSimilar = (id, keepId, childId) => apiPost(`/api/people/${id}/similar/unmerge`, { keep_id: keepId, id: childId })
export const duplicates = () => apiGet('/api/people/duplicates')
// Спорные «Другие имена» (совпали с именем/алиасом другого): сводка, убрать один, сбросить все
export const aliasDisputes = () => apiGet('/api/people/alias-disputes')
export const removeAlias = (id, alias) => apiPost(`/api/people/${id}/aliases/remove`, { alias })
export const aliasOk = (id, alias) => apiPost(`/api/people/${id}/aliases/ok`, { alias })
export const resetAliases = (id) => apiPost(`/api/people/${id}/aliases/reset`, {})
export const mergePerson = (id, intoId) => apiPost(`/api/people/${id}/merge`, { into_id: intoId })
export const addAccount = (id, body) => apiPost(`/api/people/${id}/accounts`, body)
export const removeAccount = (id, accId) => apiDelete(`/api/people/${id}/accounts/${accId}`)
export const setPrimaryAccount = (id, accId) => apiPost(`/api/people/${id}/accounts/${accId}/primary`, {})

// Связь клиент Арканы ↔ человек (PR-8): кандидаты — только подсказка, связывает владелец.
export const clientCandidates = (cid) => apiGet(`/api/arcana/clients/${cid}/person-candidates`)
export const linkClient = (cid, personId) => apiPost(`/api/arcana/clients/${cid}/link`, { person_id: personId })
export const unlinkClient = (cid) => apiDelete(`/api/arcana/clients/${cid}/link`)
// «Разобрать» (#561): по одной строке между карточкой клиента и карточкой человека, с «Вернуть».
export const clientSort = (cid) => apiGet(`/api/arcana/clients/${cid}/sort`)
export const moveToClient = (cid, factId) => apiPost(`/api/arcana/clients/${cid}/sort/to-client`, { fact_id: factId })
export const moveToPerson = (cid, field, line) => apiPost(`/api/arcana/clients/${cid}/sort/to-person`, { field, line })
export const undoMove = (cid, moveId) => apiPost(`/api/arcana/clients/${cid}/sort/undo`, { move_id: moveId })
export const resolveClientBirthday = (cid, use) => apiPost(`/api/arcana/clients/${cid}/link/birthday`, { use })

// Человекочитаемая ошибка из HttpError ("409 Conflict — {...}") и пр.
export function errText(e) {
  const m = String(e?.message || e || '')
  if (/already belongs/.test(m)) return 'Этот аккаунт уже у другого человека'
  if (/both_clients/.test(m)) return 'У обоих людей уже есть клиент Арканы — сначала отвяжи одного из них'
  if (/changed|undone/.test(m)) return 'Тут уже что-то поменяли — открой список заново'
  if (/secret/.test(m)) return 'Похоже на пароль или ключ: такое в Память не пишу'
  if (/person_taken/.test(m)) return 'Этот человек уже связан с другим клиентом'
  if (/person_rejected/.test(m)) return 'Отклонённого человека связать нельзя'
  if (/self_aliases/.test(m)) return 'У карточки «Я» другие имена не сбрасываются'
  if (/^404/.test(m)) return 'Не найдено (возможно, уже изменено)'
  return m.replace(/^\d+\s+[^—]*—\s*/, '') || 'Ошибка'
}
