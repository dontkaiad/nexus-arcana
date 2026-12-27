// Where a twin stands on the page. Pure numbers; the common stage of the twins is 1000 units high, their feet are at its bottom.
export const WIDE = 1100

const FEET = 998
const HEAD = 138
const OVER = 156               // over the head: the name, and what he says
const CROWN = { nexus: 419, arcana: 616 }      // the middle of the head
// the part of the stage a figure takes: from its edge of the window to the inner elbow
const SIDE = { nexus: [158, 690], arcana: [404, 902] }
const PLACE = 532              // the same for both: one scale, so that neither is bigger than the other
// on the phone only the head, the chest and the hands are seen
const BUST = { top: 118, bottom: 676, nexus: [262, 690], arcana: [400, 772] }

export const phoneHeader = (safeTop) => 196 + safeTop

// `unit`: css pixels in one unit of the stage; `x0`, `y0`: the page point of the stage's corner; `column`: what the page gives away
export function layout({ width, height, name, safeTop = 0 }) {
  if (width >= WIDE) {
    const [from, to] = SIDE[name]
    const unit = Math.min(width * .285 / PLACE, (height - OVER) / (FEET - HEAD), 1)
    const column = Math.round((to - from) * unit)
    const x0 = name === 'nexus' ? -from * unit : width - to * unit
    return { unit, x0, y0: height - FEET * unit, column, wide: true, bottom: height, head: Math.round(x0 + CROWN[name] * unit), title: Math.max(12, Math.round(height - (FEET - HEAD) * unit - OVER + 12)) }
  }
  const header = phoneHeader(safeTop)
  const [from, to] = BUST[name]
  const unit = (header - safeTop) / (BUST.bottom - BUST.top)
  const x0 = name === 'nexus' ? -from * unit : width - to * unit
  return { unit, x0, y0: safeTop - BUST.top * unit, column: Math.round((to - from) * unit), wide: false, bottom: header }
}

// a page point on a twin's drawing
export const onDrawing = (rig, at, x, y) => [((x - at.x0) / at.unit - rig.dx) / rig.scale, ((y - at.y0) / at.unit - rig.dy) / rig.scale]
// a point of a twin's drawing on the page
export const onPage = (rig, at, x, y) => [at.x0 + (x * rig.scale + rig.dx) * at.unit, at.y0 + (y * rig.scale + rig.dy) * at.unit]
