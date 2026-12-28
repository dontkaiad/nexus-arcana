# Rituals: actions behind the door (ADR-0083)

`arcana/deeds/rituals` through `core/arcana_gate/rituals`.

| Action | Rule |
|---|---|
| `parse_ritual` | what the model read in a message (`arcana/deeds/ritual_parse.py`); writes nothing |
| `preview` | a checked draft from the parsed message and the card to show before saving; writes nothing |
| `draft` | checks owner and client, writes nothing; the caller saves after a confirmation |
| `save` | once per owner, client, day, content and money |
| `link_work` | closes the client's open work, or makes a done one |
| `verdict` | «сбылось / не сбылось» |
| `write_off` | takes confirmed consumables out of the stock, once per ritual, in one transaction |
| `undo_save`, `undo_verdict`, `undo_write_off` | «↩️ Вернуть», 7 days; refused for an edited row |

A ritual that carries money at save gets no «Вернуть»: money is not an action here. A ritual with written off
consumables is taken back after the write-off. Undo archives the ritual and a work that was made only for it; a work
that was open before is opened again (a repeating one goes back a cycle), unless it reads differently than the save
left it.

A payment button under a removed ritual writes nothing and says so.
