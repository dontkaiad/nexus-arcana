# Zarya: the booking site and the owner's section (design reference)

Not wired to runtime. The design approved by the owner on 25 December 2026; days, hours and names in it are invented.

- `site-1.webp`, `site-2.webp`, `phone-and-owner.webp`: every screen. Start here. (Headings are in a fallback font in the pictures; the real one is Playfair Display.)
- `site.dc.html`: the site. Markup with inline styles, `<style>` with both palettes and all the motion, then a class with the texts,
  the states and the tooth pattern of the key. `{{name}}`, `<sc-if>` and `<sc-for>` are the notation of the design tool: read it, do not ship it.
- `owner-section.dc.html`: «Запись», the owner's section inside Nexus.

Pictures for the real site: `miniapp/backend/booking_web/assets/`. The four poses share one frame (2:3), so they lie on top of each other.
`key-1` and `key-2` are cut out of `zarya-keys` and swing on their own; the eyelids are two inline SVGs that fit every pose.
