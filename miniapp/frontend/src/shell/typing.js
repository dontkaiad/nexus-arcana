// Is there an unfinished text in the card or the form that is open: written, not sent and not saved by leaving the field.
let field = null
if (typeof document !== 'undefined') {
  document.addEventListener('input', (e) => { if (e.target.closest?.('.task-card, .sheet')) field = e.target }, true)
  document.addEventListener('submit', () => { field = null }, true)
  // a line of the card outside a form is saved when it is left
  document.addEventListener('focusout', (e) => { if (e.target === field && !field.form && field.closest('.task-card')) field = null }, true)
}
export const typing = () => !!field && field.isConnected && !!field.value.trim()
