# ADR-0062 — A thing's colour is a category from a fixed list; the free text is the shade

- **Issue:** #447
- **Status:** Accepted
- **Date:** 2026-12-21
- **Relates to:** ADR-0045 (wardrobe domain), ADR-0060 (wardrobe changes over MCP), ADR-0008 (closed lists)
- **Code conforms to:** `core/repos/obraz_tables.py` (`COLOR_CATEGORIES`, `PALETTE_TYPES`), `core/obraz_colors.py`,
  `core/repos/pg_obraz_repo.py` (`_item_values`, `create_item`, `update_item`, `palette`),
  `alembic/versions/c7e9a1b3d5f6_obraz_color_category.py`, `core/obraz_write.py`, `core/repos/pg_obraz_mcp_repo.py`,
  `core/obraz_read.py`, `miniapp/backend/routes/obraz.py`, `miniapp/backend/routes/mcp_obraz_write.py`,
  `miniapp/frontend/src/atelier/` (`logic.js`, `ColorPicker.jsx`, `ItemForm.jsx`, `Unfilled.jsx`, `ui.jsx`),
  `tests/test_obraz_colors.py`
- Update this ADR in the same PR that changes the list, the text → category rule or what the palette counts.

## Context

The colour of a thing was one free-text field. The overview palette counted those texts, so one colour split into many
swatches: «чёрный», «Deep Black» and «чёрный, еле видная бордовая клетка» were three colours, «тёмно-серый графит» and
«тёмно-серый графит (асфальт)» two. The palette also counted things on discard or for sale and care products (a lash dye),
which are not part of what is worn.

## Decision

- `obraz_items.color_category`: a code from `COLOR_CATEGORIES` (21 entries: the neutrals, the earth tones, the accents of
  the brand palette, metals, and `multi` for a print), checked by a CHECK constraint, as every other closed list of the
  wardrobe domain. Each code carries a label and one swatch; `multi` has none and is drawn as a striped swatch.
- `color` stays free text and becomes the shade or pattern. A card shows «чёрный · еле видная бордовая клетка».
- An empty category follows the text on every write path (web, bot photo, import, MCP): `core/obraz_colors.category_of`
  reads the first part of the text («X / Y», «X, Y», «X или Y» name X first) and, inside it, the last colour word, which
  is the head of a Russian compound («тёмно-серый графит» → graphite). A picked category is never changed by the text.
  Clearing the category while a text stands gives the text's category back.
- The migration fills existing rows with a frozen copy of that rule plus two readings by hand of texts whose head word
  misleads («хаки/петроль» → petrol, «зелёно-серый» → green). A test keeps the frozen copy equal to the living rule on
  every other sample.
- The palette counts categories of owned things of the worn types (clothing, shoes, accessories, jewellery), not on
  discard and not for sale. A coloured thing whose text names no known colour is counted apart as «без категории».
- The item form picks the category from swatches; the «Не заполнено» block asks for the category, not for the shade.
- MCP: every thing tool takes `color_category`; the read shows it as «цвет: чёрный [black]» with the shade apart. An edit
  that changes only the text records the category in the undo snapshot, since it may have been filled.

## Alternatives

- **A lookup table with a foreign key (ADR-0008).** The wardrobe domain keeps its closed lists as tuples with CHECK
  constraints and mirrors them in the frontend; the list also needs a swatch per code for the UI. One more table would
  not remove the migration needed to add a colour.
- **Normalising the free text in place.** It loses the shade («в бордовую клетку») and keeps the next new spelling open.
- **Several categories per thing.** A two-colour thing is rare in this wardrobe; `multi` and the shade text cover it, and
  one category keeps the palette a count of things.

## Consequences

- A new colour is a migration (CHECK) plus the entry in `COLOR_CATEGORIES`, its mirror in `logic.js`, and its stems in
  `core/obraz_colors.py`.
- Text-only writers (the bot's photo reading, import, an agent) get a category without knowing the list.
