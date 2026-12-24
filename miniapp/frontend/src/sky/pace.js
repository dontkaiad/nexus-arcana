// How often and how finely the sky is drawn when nothing moves on it but the sea. «Computer» is the wide layout.
const WIDE = 1100

// A soft sky does not need every pixel of a retina window. Measured on the owner's laptop: at 2.2e6 the graphics
// card's load went up by half with the faster rest, so the size stays and only the pace changed.
export const MAX_PIXELS = 1.3e6

// ms from one frame to the next. A window that is seen but not active is drawn the same: the sea beside another
// window must not stutter. A hidden tab is not here at all: it draws nothing.
export function restMs({ width, falling, calm }) {
  if (calm) return 1000
  return falling || width >= WIDE ? 33 : 66
}
