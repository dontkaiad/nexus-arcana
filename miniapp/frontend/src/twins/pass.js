// The sun and the moon go from hand to hand: a function of the sky's progress p (0 = day, 1 = night), so a finger can pull it.
const mix = (a, b, z) => a + (b - a) * z
const part = (p, a, b) => Math.min(1, Math.max(0, (p - a) / (b - a)))
// even from start to end, a little softer at both: a throw does not speed up in the air
export const pace = (k) => (k + k * k * (3 - 2 * k)) / 2
export const arc = (a, b, lift, z) => [mix(a[0], b[0], z), mix(a[1], b[1], z) - 4 * lift * z * (1 - z), mix(a[2], b[2], z)]

export const DRAWN = .06        // the arm is back, the throw begins
export const THROWN = .12       // the sun leaves the palm
export const SUNK = .32
export const SLEEPY = .3        // whoever let go yawns and says bye, and has the time to be read
export const RISEN = .56
export const CAUGHT = .78       // the moon is in the hands

// what each of them does at p; `toNight` is the way it goes
export function poses(p, toNight) {
  if (toNight) {
    return {
      nexus: { pose: p < .012 ? null : p < .085 ? 'wind' : p < SLEEPY ? 'throw' : 'yawn', hold: p < DRAWN, here: p < .8 },
      arcana: { pose: p < CAUGHT ? 'catch' : 'grab', hold: p >= CAUGHT, here: p > .32 },
    }
  }
  return {
    nexus: { pose: p > .22 ? 'catch' : p > .06 ? 'reach' : 'grab', hold: p <= .22, here: p < .68 },
    arcana: { pose: p > .985 ? null : p > .95 ? 'grab' : p > 1 - SLEEPY ? 'release' : 'yawn0', hold: p > .93, here: p > .2 },
  }
}

// page points [x, y, r] of the sun and the moon; `hands`: where the palms are (`back`: his, drawn back before the throw), `sea`: where they go under
export function flight(p, toNight, hands, sea) {
  const under = (at) => [at[0], at[1] + at[2] * 6, at[2]]
  const sunHand = hands.nexus
  const moonHand = hands.arcana
  const swing = toNight && hands.back && p < THROWN
  const [a, b] = toNight ? [THROWN, SUNK] : [.22, .44]
  const sun = swing ? (p <= DRAWN ? hands.back : arc(hands.back, sunHand, sea[3] * .8, part(p, DRAWN, THROWN)))
    : p <= a ? sunHand : p < b ? arc(sunHand, sea, sea[3], part(p, a, b) ** (toNight ? 1.15 : 1)) : under(sea)
  const [c, d] = toNight ? [RISEN, CAUGHT] : [.71, .93]
  const moon = p >= d ? moonHand : p > c ? arc(sea, moonHand, sea[3] * .8, part(p, c, d)) : under(sea)
  return { sun, moon, risen: part(p, c, d) }
}
