// UI colour tokens per sky. `--nx-*` is Nexus, `--ar-*` is Arcana; `s` (the JS mirror) stays hex
// because screens append an alpha to it (`${s.acc}22`).

import { DAY, NIGHT } from './sky/palettes.js'

// The one switch of the Nexus set: 'sky' — dark text in the sky's colour, 'white' — white text on dark glass.
export const NEXUS_TEXT = 'sky'

const ON_LIGHT = { red: '#85281d', amber: '#644109', good: '#225137' }
const ON_DARK = { red: '#ffb09f', amber: '#f0c070', good: '#8fd6a8' }

// `gb` is the least a card hides and is not lowered by eye: below it text, muted text and accent drop under 4.5
// against the darkest place of that sky; the status colours are picked to read there too (tests/shell-logic.test.mjs).
const light = (ink, soft, acc, on, line, sh, g, ga, gb) => ({ ink, soft, acc, on, line, sh, g, ga, gb, ...ON_LIGHT })
const dark = (ink, soft, acc, on, g, ga, gb, line, sh) => ({ ink, soft, acc, on, g, ga, gb, line, sh, ...ON_DARK })

const NEXUS_SKY = [
  light('#24475a', '#3a586a', '#2a5b6a', '#f3fffb', 'rgba(36,71,90,.18)', 'rgba(6,40,44,.26)', [226, 236, 236], .82, .76),
  light('#07494b', '#215c58', '#0a615d', '#f3fffb', 'rgba(7,73,75,.18)', 'rgba(6,40,44,.26)', [184, 240, 224], .89, .84),
  light('#5a1f36', '#70344a', '#7d2b48', '#fff4ef', 'rgba(90,31,54,.18)', 'rgba(90,30,40,.28)', [252, 208, 198], .85, .79),
]
// white text over the day sky: the sky under the glass is dimmed too, as in the reference
const NEXUS_WHITE = { ...dark('#f6fffb', '#c9e8df', '#ffe0a1', '#123f42', [6, 66, 73], .6, .5, 'rgba(225,255,245,.17)', 'rgba(4,40,46,.42)'), dim: .74 }
const ARCANA = [
  dark('#fbefe9', '#d9bdb8', '#e9bda4', '#35131c', [66, 23, 36], .77, .67, 'rgba(255,205,185,.16)', 'rgba(20,2,8,.55)'),
  dark('#eff3ff', '#b4bfe0', '#8fe3d6', '#0b1a2c', [38, 38, 96], .64, .52, 'rgba(200,210,255,.15)', 'rgba(2,3,20,.55)'),
]

// Frosted glass (the computer, shell.css): the sky under it is already blurred and lifted, so the tint is thin and the
// card has the colours of the sky, not one flat colour. [tint, upper left, lower right]
const FROST = [[[244, 248, 250], .58, .52], [[226, 255, 246], .54, .48], [[255, 236, 228], .67, .61]]
const FROST_NIGHT = [[[66, 23, 36], .62, .54], [[38, 38, 96], .6, .52]]

// the middle of the sky, the solid ground of what floats over text (a sheet, the search drop)
const under = (row) => [3, 4, 5].map((i) => Math.round(row[i] * 255)).join(',')

export function palette(night, dayPhase, nightPhase) {
  if (night) return { ...ARCANA[nightPhase], frost: FROST_NIGHT[nightPhase], under: under(NIGHT[nightPhase]) }
  return { ...(NEXUS_TEXT === 'white' ? NEXUS_WHITE : NEXUS_SKY[dayPhase]), frost: FROST[dayPhase], under: under(DAY[dayPhase]) }
}

// the object screens receive as `s`
export function theme(p) {
  const rgb = p.g.join(',')
  return {
    text: p.ink, tS: p.soft, tM: p.soft, acc: p.acc, on: p.on, brd: p.line,
    red: p.red, amber: p.amber, good: p.good,
    card: `rgba(${rgb},${p.gb})`,
    // opaque backing for places that must hide what scrolls under them
    base: `rgb(${rgb})`,
  }
}

const VARS = { ink: 'text', soft: 'text-soft', acc: 'acc', on: 'on', line: 'brd', red: 'red', amber: 'amber', good: 'good' }

export function applyTokens(night, p, root = document.documentElement) {
  const set = (k, v) => root.style.setProperty(k, v)
  const prefix = night ? '--ar-' : '--nx-'
  for (const [key, name] of Object.entries(VARS)) set(prefix + name, p[key])
  set(prefix + 'text-mute', p.soft)
  set(prefix + 'card', `rgba(${p.g.join(',')},${p.gb})`)
  set('--ink', p.ink)
  set('--soft', p.soft)
  set('--acc', p.acc)
  set('--on', p.on)
  set('--g', p.g.join(','))
  // how much of the sky a card hides, from its upper left corner to the lower right one
  set('--ga', p.ga)
  set('--gb', p.gb)
  set('--f', p.frost[0].join(','))
  set('--fa', p.frost[1])
  set('--fb', p.frost[2])
  set('--under', p.under)
  set('--line', p.line)
  set('--sh', p.sh)
}
