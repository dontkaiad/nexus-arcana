# ADR-0064: The Mini App's living sky and glass without live blur

- **Status:** Accepted
- **Date:** 2026-12-24
- **Relates to:** epic #487, #488
- **Code:** `miniapp/frontend/src/sky/`, `miniapp/frontend/src/glass/`, `miniapp/frontend/src/tokens.js`

## Context

Nexus is the day and Arcana is the night: one animated sky under all screens, a transition between the two, glass cards
over it. It has to stay smooth on an average Android phone and must not heat a laptop where the page stays open all day.
The reference is `src/_design_refs/living-sky.html`.

## Decision

1. **The sky's state lives outside React** (`sky/engine.js`). A frame never renders the app; React hears from the engine
   once, when the transition passes its middle and the screens have to change.
2. **The sky is one WebGL fragment shader.** It lowers its own resolution when frames are slow, is capped by pixel count,
   runs on a timer at rest and stops in a background tab. Without WebGL or with a lost context a CSS gradient stands in.
3. **Glass is computed, not blurred** (`glass/`). The sky is a formula, so the colour under a card is computed in
   JavaScript into a canvas of a few pixels and stretched. Only cards on screen have a canvas.
4. **Colours are two things.** CSS reads custom properties, screens read the same values as hex in `s`, because they append
   an alpha to them.
5. **Full-screen windows hide the screen under them** and stand over the same sky, so their cards are computed like any other.
   While one is open the sun and the moon wait above the frame.
6. **The page scrolls in its own container** with a mask at the bottom, as in the reference: cards dissolve into the water
   above the menu. A mask clips `position: fixed` descendants, so overlays rendered inside a screen leave through a portal.

## Rejected

- **`backdrop-filter`**: a live blur over an animated background stutters on average Android hardware.
- **One canvas for all cards**: it lags behind the page while scrolling.
- **A gradient and CSS particles**, as before: no sunset, no weather inside the sky.
- **A rendering library**: one full-screen triangle does not need it.

## Trade-offs

- `glass/compute.js` repeats in JavaScript what the shader draws; a change of the sky's colours has to reach both.
- Glass knows the sky only: a card does not show another element lying under it.
- The window no longer scrolls: a new fixed overlay inside a screen has to go through `ui/OutOfScroll.jsx`.
