# Readings: actions behind the door (ADR-0083)

`arcana/deeds/sessions` through `core/arcana_gate/sessions`.

| Action | Rule |
|---|---|
| `draft` | checks owner and client, writes nothing; the caller saves after a confirmation |
| `save` | once per owner, client, day, question, cards, bottom card, deck, theme and money |
| `link_work` | closes the client's open work, or makes a done one |
| `verdict` | «сбылось / не сбылось» |
| `undo_save`, `undo_verdict` | «↩️ Вернуть», 7 days; refused for an edited reading |

A reading that carries money at save gets no «Вернуть»: money is not an action here. Undo archives the reading, drops it
from the voice index, clears the theme summaries, and archives a work that was made only for it; a work that was open
before stays done.
