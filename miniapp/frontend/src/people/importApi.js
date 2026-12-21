// Разбор импортированных фактов (/api/memory/import, ADR-0053). Мутации идут мимо офлайн-очереди, как ревью людей.
import { apiGet, apiPost } from '../api'

const qs = (o) => '?' + Object.entries(o).filter(([, v]) => v !== undefined && v !== null)
  .map(([k, v]) => `${k}=${encodeURIComponent(v)}`).join('&')

export const importGroups = () => apiGet('/api/memory/import/groups')
export const importFacts = (group) => apiGet('/api/memory/import/facts' + qs(group))
export const importReview = (action, selector) => apiPost('/api/memory/import/review', { action, ...selector })
export const importCleanup = () => apiGet('/api/memory/import/cleanup')
export const importDecide = (groupId, body) => apiPost(`/api/memory/import/cleanup/${groupId}`, body)
// Одна часть карточки-разреза: убрать / перенести другому человеку / вернуть.
export const importPart = (groupId, body) => apiPost(`/api/memory/import/cleanup/${groupId}/part`, body)

// Повторы по всей Памяти (/api/memory/repeats, ADR-0056).
export const repeatsList = () => apiGet('/api/memory/repeats')
export const repeatDecide = (clusterId, action) => apiPost(`/api/memory/repeats/${clusterId}`, { action })
