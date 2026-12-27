# ADR-0081: Nexus and Arcana live in the app

Status: accepted, 27 December 2026. Issue #658.

## Context

The app has two modes, day (Nexus) and night (Arcana), over a living sky. Advice for ADHD written by a model was dry, cost
money on every visit and said the same thing to every day. The two modes are now two characters: twins who hold the sun
and the moon, react to what happens on the screen and speak in short lines.

## Decision

`miniapp/frontend/src/twins/`, drawn over the page, next to `src/sky/`.

- **Drawings, not video.** A twin is a set of poses, faces, a cloud, knots or charms (`art/`, WebP; the small parts share
  one sheet). A vertex shader bends them: breath, hair, the tilt of the head, a waving arm. A pose is fetched when it is
  needed, the ones that stand still first; the phone keeps them at half the size.
- **One sun and one moon.** The sky asks `stage.carry()` where they are: at rest they are in the hands, so the light of the
  sky comes from there, and the button that switches day and night lies on them.
- **The passing is a function of the sky's progress** (`pass.js`): he throws the sun, it sinks, the moon rises into her
  hands, and back. Whoever let go yawns, waves and says bye while the other one catches; the bubble goes with the one who speaks. A finger can pull it at any speed. The cards do not travel: they
  dissolve where they stand and the new ones are there before the catch. Until both twins are loaded, the sky changes as before.
- **Lines are written by hand and chosen by code** (`lines.js`, `choose.js`). No model is called. They speak when something
  happened: a tick, a move, a new thing, an answer, a section, a failure, a poke. The same line is not said twice in a row,
  a third move of the same thing gets another face, nothing shames. Short advice for ADHD is
  among the lines (`tip`): at a poke, after the greeting, and when nothing was touched for a while.
- **The page tells them little.** Writes are heard in one place (`onWrite` in `api.js`), presses that are not writes call
  `moment(key)`. If the twins are not there, nobody listens and nothing changes.
- **Five knots, five charms.** More things than five: five are shown, how many there are stands in the menu.
- **Place.** Computer: Nexus on the left, the menu on the right, for Arcana mirrored; he stands still whatever section is
  open. The name stands over the head of its twin, the date over the cards, the streak is a small sun over the menu. How many things there are is a number by «День» in the menu, not by the hand. Phone: head and chest in the header; in a section the twin looks in only to say a line.

## Rejected

- Sprite video or Lottie: no way to mix a face, a pose and the number of knots, and several times heavier.
- A canvas for the whole page in one context with the sky: a failure of the figures would take the sky with it.
- Lines from a model: money and delay for one short phrase, and no control over what it says on a bad day.

## Consequences

- About 5 MB of pictures in the repository; a visit downloads about 1 MB before the first word, the rest while idle.
- The frame rate comes first: a canvas keeps one size for every pose, a picture is unpacked away from the main thread, the
  resolution goes down by itself when frames are slow, the glass is not blurred while the sun and the moon fly.
- A second WebGL context, and a third during the passing. At rest it draws 30 times a second on the computer, about 20
  on the phone, with the screen while something moves, nothing in a hidden tab, five times a second with «reduce motion», where they stand still.
- Without WebGL, or with `localStorage.twins_off = 1`, the app looks as it did before. The browser scenarios of other
  screens use that switch; the twins have their own (`e2e/twins.spec.mjs`).
