// Where the sea meets the land, as a share of the sky's height from the bottom. One value for two readers:
// the sky's shader draws the shore there, and the engine tells the page (`--shore`, `--water`) so that cards go under the water there (water.js).
export const SHORE = { tall: .21, wide: .15, tallBelow: .75 }

export const shoreAt = (width, height) => (width / height < SHORE.tallBelow ? SHORE.tall : SHORE.wide)
