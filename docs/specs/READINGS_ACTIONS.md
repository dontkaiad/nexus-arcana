# Readings: actions behind the door (ADR-0083)

`arcana/deeds/sessions` through `core/arcana_gate/sessions`.

| Action | Rule |
|---|---|
| `parse_reading` | what the model read in a message (`arcana/deeds/reading_parse.py`); writes nothing |
| `preview` | a checked draft from the parsed message and the card to show before saving; writes nothing |
| `draft` | checks owner and client, writes nothing; the caller saves after a confirmation |
| `save` | once per owner, client, day, question, cards, bottom card, deck, theme and money |
| `link_work` | closes the client's open work, or makes a done one |
| `verdict` | «сбылось / не сбылось» |
| `undo_save`, `undo_verdict` | «↩️ Вернуть», 7 days; refused for an edited reading |

A reading that carries money at save gets no «Вернуть»: money is not an action here. Undo archives the reading, drops it
from the voice index, clears the theme summaries, and archives a work that was made only for it. A work that was open
before is opened again (`closed_work`), a repeating one goes back a cycle, unless the work reads differently than that
save left it or another reading of the same send still lives.

A payment button under a removed reading writes nothing and says so (`core/payment`: the owner's, not archived).
