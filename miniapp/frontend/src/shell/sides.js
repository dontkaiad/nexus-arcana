// Two fingers on a trackpad change the side: Nexus stands on the left, Arcana on the right, a swipe goes to the other one.
// Pure: one gesture with its inertia is one change; tests/sides.test.mjs.
const FAR = 110          // how far the fingers go, in the wheel's pixels
const QUIET = 180        // a pause that ends a gesture together with its inertia, ms

export function createSwipe() {
  let sum = 0, last = -Infinity, spent = false
  // → true: go to Arcana, false: go to Nexus, null: nothing
  return ({ dx, dy, at, night }) => {
    if (at - last > QUIET) { sum = 0; spent = false }
    last = at
    if (spent || Math.abs(dx) < Math.abs(dy) * 1.6) return null
    sum += dx
    const to = sum > 0
    if (Math.abs(sum) < FAR || to === night) return null
    spent = true
    return to
  }
}

// what scrolls sideways by itself keeps its gesture
export function scrollsSideways(node) {
  for (let n = node; n instanceof Element; n = n.parentElement) {
    if (n.scrollWidth > n.clientWidth + 1 && /auto|scroll/.test(getComputedStyle(n).overflowX)) return true
  }
  return false
}
