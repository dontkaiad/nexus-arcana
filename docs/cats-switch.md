# The switch: the cats move to the cat app (ADR-0080, step 8)

Nothing here has been run on production. Each step is the owner's to approve («go apply»), one sitting, in this order.
No hosts, paths or tokens: `nexus` and `cats` stand for the two application containers, `db` for the database of
Nexus. Files with records are private: mode 600, deleted at the end.

## Not before

Closed:

- [x] Both repositories merged and deployed, the flags at their defaults (off, `local`).
- [x] The cat app's own health screens read and write its tables, behind `CATS_EDITING_ENABLED` (heylark_cats#50);
      their «today» is the owner's, from Nexus (#745, heylark_cats#52).
- [x] The sitter's question over cat facts is searched in the cat app, by meaning or by words (heylark_cats#53, to be
      merged and deployed first).
- [x] kai-mcp passes the cats domain of Memory through: checked by reading its code, not live (see «After»).

Left to the owner:

- [ ] heylark_cats#53 merged and its deploy green.
- [ ] The dump of the cat app's database is encrypted, arrives on the owner's Mac and restores with the new tables
      (row counts compared).
- [ ] On the owner's word: the module tokens (read, write) on both sides and the reminders token. `CATS_BACKEND` stays
      `local`, both flags of the cat app stay off.
- [ ] The key of the search by meaning: repository secret `VOYAGE_API_KEY` of heylark_cats, then «Re-run all jobs» of
      its last deploy. It is a paid call, a few short texts per question. Without it the search goes by words.
- [ ] The time zone came from Nexus (needs the reminders token; up to 10 minutes after a start):
      `SELECT tz_offset, updated_at FROM cats.owner_state` in the cat app's database has one fresh row with the
      owner's offset.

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
| 11 | heylark_cats repository variables `CATS_SITTER_LOCAL=true`, `CATS_EDITING_ENABLED=true`; «Re-run all jobs» of its last deploy. Not by hand in `.env`: the next deploy rewrites it. | The cat tab opens; the sitter view is as before; a question about a cat is answered. | Variables off, re-run, then as step 8. |
| 12 | `nexus`: `CATS_BACKEND=api`, recreate. | The bot answers about a cat; a weight sent to the bot appears in the app; one reminder per active course in «today». | «The way back». |

## After step 12

- [ ] kai-mcp, live, on one record the owner chooses: a read of the cats domain finds a known fact; a write of a new
      fact appears in the app; its undo takes it away, and a second undo answers `already_undone`.

## The way back (after step 12)

1. `nexus`: `CATS_BACKEND=frozen`; `cats`: variable `CATS_EDITING_ENABLED=false`, re-run the deploy. Dump both databases.
2. `cats`: `python -m cats_module back > back.sql`. It refuses while reminders wait to be sent: let them go first.
3. Apply `back.sql` to the Nexus database with `psql`. It is one transaction and stops if it would delete more than
   10 % of a table; nothing changes then.
4. `nexus`: `python - word-forms --apply < scripts/cats_move.py`.
5. `nexus`: export again; `cats`: `check` on it. «no differences».
6. `nexus`: `CATS_BACKEND=local`, recreate; `cats`: variable `CATS_SITTER_LOCAL=false`, re-run the deploy.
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
