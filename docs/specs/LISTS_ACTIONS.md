# Lists: what each bot does (#377 stage 4)

The starting point of «one list engine». It describes the code as it is; the tables stay apart (`nexus_lists`,
`arcana_inventory`, see [LISTS.md](LISTS.md)). The behaviour pinned here is tested in `tests/test_lists_two_bots.py`.

## Already shared

`core/list_manager.py` (add, check, bulk check, checklist, inventory search and update, recurring clones) behind
`core/repos/lists_repo.py`. Both bots call it. What is duplicated lives in `nexus/handlers/lists.py` and
`arcana/handlers/lists.py`.

## The same in both

| Piece | Note |
|---|---|
| drawing the whole list | one function, `core/list_view.py` |
| `_fetch_all_display_items` | line for line |
| `/list`, navigation, the screens (overview, buy, check, inventory) | same functions in both files; compare before moving |
| toggling an item | Arcana adds the «what is left» mode |
| checkout: ticked checklist items are done at once, purchases wait for a sum | the answer differs, see below |

## Different

| Action | Nexus | Arcana |
|---|---|---|
| default category of a purchase | `💳 Прочее` | `🕯️ Расходники` |
| `💳 Прочее` belongs to | Nexus | counted as Arcana's own as well |
| answer to a written purchase | a record card with «↩️ Вернуть»; a reply to it edits the item | a plain list, no undo, no reply |
| checkout answer | one card in place of the list, budget remarks under it | separate messages, no budget remarks |
| a finished checklist group | named on the card | asks «Завершить работу?» |
| inventory add | a record card, nothing asked | asks for the expiry date, «Пропустить» |
| `lt_remain_*` («what is left») | gone, old buttons answer «из старого диалога» | still there |
| «сумма X», purchases crossed off by money, MCP undo button | only here | not present |

## Order of moves (one action per PR)

1. Drawing the list and toggling an item: identical, no decision needed.
2. Checking off and the checkout sum: one flow, the words stay in the bot.
3. Buying: shared parsing and de-duplication; default category and «not mine» answer are parameters of the bot.
4. Checklist and inventory add.

Needs the owner's word before steps 2 to 4: whether Arcana gets the card with «Вернуть» and stops asking for the
expiry date, as Nexus did (#693), or keeps its own answers.

## Practice items behind the door (ADR-0083)

Adding a purchase or a stock item of the practice is one action, `arcana/deeds/supplies.add`, through
`core/arcana_gate/supplies`: the bot's two handlers and the App. Owner required, the same open item is not added twice,
`practice_writes` keeps the row, «↩️ Вернуть» under the bot's reply archives it (7 days). The bot's handlers are still
not reached by a plain message: Arcana's router has no list types. MCP keeps its own journal (`arcana_inventory_add`).
