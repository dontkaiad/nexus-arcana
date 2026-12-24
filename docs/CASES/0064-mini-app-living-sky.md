# ADR-0064: The Mini App's living sky and glass without live blur

- **Status:** Accepted
- **Date:** 2026-12-24
- **Relates to:** epic #487, #488, #503 (glass and precipitation revised)
- **Code:** `miniapp/frontend/src/sky/`, `miniapp/frontend/src/tokens.js`

## Context

Nexus is the day and Arcana is the night: one animated sky under all screens, a transition between the two, glass cards
over it. It has to stay smooth on an average Android phone and must not heat a laptop where the page stays open all day.
The reference is `src/_design_refs/living-sky.html`.

## Decision

1. **The sky's state lives outside React** (`sky/engine.js`). A frame never renders the app; React hears from the engine
   once, when the transition passes its middle and the screens have to change.
2. **The sky is one WebGL fragment shader.** It lowers its own resolution when frames are slow, is capped by pixel count,
   runs on a timer at rest and stops in a background tab. Without WebGL or with a lost context a CSS gradient stands in.
3. **Glass is see-through, not blurred.** A card is a translucent fill over the real sky, so scrolling costs the page
   nothing beyond compositing. Rain and snow are one full-screen canvas behind the cards and are seen through them; it
   keeps running while the page scrolls. What lies over text (a sheet, the search drop, a window's head) is solid: the
   card's tint over the middle colour of the sky.
   A card is tinted with its sky's own colour, not white: white glass turned every time of day into the same milk. How
   much it hides is set by text contrast: 4.5 for text, muted text and accent over the darkest or lightest place of that
   sky, hills included.
   Cards dissolve from the shore. The shore is one value (`sky/shore.js`): the shader draws the sea up to it, the engine
   measures the sky's canvas and hands the same line to the page's mask in pixels, not in `vh`, which inside Telegram
   on Android is not the drawn height.
4. **Colours are two things.** CSS reads custom properties, screens read the same values as hex in `s`, because they append
   an alpha to them.
5. **Full-screen windows hide the screen under them** and stand over the same sky, so their cards are see-through like any other.
   While one is open the sun and the moon wait above the frame.
6. **The page scrolls in its own container** with a mask at the bottom, as in the reference: cards dissolve into the water
   above the menu. A mask clips `position: fixed` descendants, so overlays rendered inside a screen leave through a portal.

## Rejected

- **`backdrop-filter`**: a live blur over an animated background stutters on average Android hardware.
- **Glass computed in JavaScript into a canvas per card** (the first version): the colour followed a scroll one frame
  late and changed in jumps on a phone, and every card carried a second canvas for precipitation. Measured at 360 px,
  CPU x6, rain: the 95th percentile frame went from 21 ms to 17 ms and the worst from 28 ms to 19 ms without them.
- **A gradient and CSS particles**, as before: no sunset, no weather inside the sky.
- **A rendering library**: one full-screen triangle does not need it.

## Trade-offs

- The sky under a card is not blurred: the sun, the hills and the stars are seen sharp through it.
- The window no longer scrolls: a new fixed overlay inside a screen has to go through `ui/OutOfScroll.jsx`.
