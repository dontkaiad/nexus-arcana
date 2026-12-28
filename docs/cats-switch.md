# The switch: the cats move to the cat app (ADR-0080, step 8)

Nothing here has been run on production. Each step is the owner's to approve («go apply»), one sitting, in this order.
No hosts, paths or tokens: `nexus` and `cats` stand for the two application containers, `db` for the database of
Nexus. Files with records are private: mode 600, deleted at the end.

## Not before

- [ ] Merged and deployed, both repositories, with every flag off.
- [ ] The dump of the cat app's database is encrypted, arrives on the owner's Mac and restores with the new tables
      (row counts compared).
- [ ] The cat app's own health screens read and write its tables. Today they go through Nexus, which refuses them
      after the switch.
- [ ] Decided what replaces the sitter's question over cat facts (the app has no embedding model yet).
- [ ] kai-mcp checked to pass the cats domain of Memory through.
- [ ] On the owner's word: the module tokens (read, write) on both sides and the reminders token. `CATS_BACKEND` stays
      `local`, `CATS_EDITING_ENABLED` and `CATS_SITTER_LOCAL` stay off.

## The switch

| # | Step | Check | Way back from here |
|---|---|---|---|
| 1 | `nexus`: `python - gate < scripts/cats_move.py`. `cats`: `python -m cats_module gate`. | Both exit 0. | — |
| 2 | `CATS_BACKEND=frozen`, recreate `nexus`. | A message about a cat is answered «the cats are moving». | `local`, recreate. |
| 3 | Dump both databases. | Both files are not empty. | `local`. |
| 4 | `cats`: `python -m cats_module sitter save answer.json`. | «saved: N cards». | `local`. |
| 5 | `nexus`: `python - export /tmp/cats.json < scripts/cats_move.py`; copy the file into `cats`. | Numbers look right; «photos that did not open: 0». | `local`. |
| 6 | `cats`: `python -m cats_module load cats.json` (add `--replace` after a failed attempt). | «no differences»; «nothing was written». | `local`. |
| 7 | On «go apply»: the same with `--apply`, then `check cats.json --photos`. | «no differences». | `local`; the loaded rows stay unread. |
| 8 | `nexus`: `python - reminders < scripts/cats_move.py`, then with `--apply`; then `check /tmp/cats.json`. | «no differences». | `reminders --undo --apply`, `local`. |
| 9 | `cats`: `python -m cats_module sitter compare answer.json`. | «no differences». | As step 8. |
| 10 | Again step 5 into a new file, then `cats`: `check` on it. Catches a write that got past `frozen`. | «no differences». | As step 8. |
| 11 | `cats`: `CATS_SITTER_LOCAL=true`, `CATS_EDITING_ENABLED=true`, the reminders token; recreate. | The cat tab opens; the sitter view is as before. | Flags off, then as step 8. |
| 12 | `nexus`: `CATS_BACKEND=api`, recreate. | The bot answers about a cat; a weight sent to the bot appears in the app; one reminder per active course in «today». | «The way back». |

## The way back (after step 12)

1. `nexus`: `CATS_BACKEND=frozen`; `cats`: `CATS_EDITING_ENABLED=false`. Dump both databases.
2. `cats`: `python -m cats_module back > back.sql`. It refuses while reminders wait to be sent: let them go first.
3. Apply `back.sql` to the Nexus database with `psql`. It is one transaction and stops if it would delete more than
   10 % of a table; nothing changes then.
4. `nexus`: `python - word-forms --apply < scripts/cats_move.py`.
5. `nexus`: export again; `cats`: `check` on it. «no differences».
6. `nexus`: `CATS_BACKEND=local`; `cats`: `CATS_SITTER_LOCAL=false`. Recreate both.
7. `nexus`: `python - reminders < scripts/cats_move.py` and `check`: every course has its own task.

## Broken off

| Where | What is left | Go on |
|---|---|---|
| 2–5 | Nothing written anywhere. | Run the step again, or `local`. |
| 6, 7 | The load is one transaction: all of it or none. | Run again; after a finished one add `--replace`. |
| 8 | Keys written by the script are marked and harmless under `local`. | Run again: it refreshes them; `--undo` removes them. |
| 11 | The app shows its own tables while Nexus is `frozen`: the same data. | Finish, or flags off. |
| 12 | Nexus not restarted: still `frozen`. | Recreate. |
| The way back, 3 | `back.sql` is one transaction. | Apply again; twice is once. |

Delete `cats.json`, `answer.json` and `back.sql` when done. The dumps stay until the owner says otherwise.
