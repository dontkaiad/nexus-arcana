// `kind` of /api/weather → what the sky shows: [clouds, snow, rain, fog], each 0..1.

const KINDS = {
  clear: [0, 0, 0, 0],
  cloudy: [1, 0, 0, 0],
  snow: [.8, 1, 0, 0],
  rain: [1, 0, 1, 0],
  fog: [.35, 0, 0, 1],
}

export const weatherVector = (kind) => (KINDS[kind] || KINDS.clear).slice()
