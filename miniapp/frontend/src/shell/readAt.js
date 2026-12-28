import { ownerOffset } from '../sky/ownerClock.js'
import { timeAt } from './moduleSteps.js'

// «14:20» today, «26 декабря, 14:20» before
export const readAt = (iso) => {
  const offset = ownerOffset()
  const day = (ms) => new Date(ms + offset * 3600000).toLocaleDateString('ru', { day: 'numeric', month: 'long', timeZone: 'UTC' })
  const that = day(Date.parse(iso))
  return that === day(Date.now()) ? timeAt(iso, offset) : `${that}, ${timeAt(iso, offset)}`
}
