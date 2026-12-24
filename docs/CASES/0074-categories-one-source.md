# 0074. One source for categories

Status: accepted for implementation; the final list waits for the owner's confirmation before the migration runs. Issue: #539.

## Problem

Task, list and money categories lived in several hand-kept lists (classifier prompt, list manager, lookup table, photo and
inventory prompts) that had drifted apart. A spelling difference (`ё` / `е`) sent household chores to «Прочее» without a
trace, the inventory hints named categories that did not exist, and habits bought through the shopping list were booked as
groceries.

## Decision

`core/categories.py` is the source: a stable key, a name, the domains it is offered in (tasks, lists, finance), former
names and a hint for the classifier. Prompts, checks and pickers are built from it; `tests/test_categories.py` fails when
code or a prompt names a category the source does not know, or a task or list category has no icon.

**Stored values.** Tasks: the lookup table holds names without emoji; a rename is a rename of the dictionary row, so
tasks follow without a data script. Lists and finance keep their stored «emoji word» values: reports and limits depend on
them, and the screens strip the emoji and say the current name. An icon is therefore chosen by name in one frontend file.

**Old spellings** are understood everywhere (`find`, `match_code`), so code and database may be deployed in either order.

**Unknown category**: counted and logged without the value, then the usual fallback. Over MCP an explicit unknown
category is refused; an omitted one is chosen by the classifier, as in the bot.

**Habits** have one word list, used by the finance prompts, the shopping parser and the photo parser; the two parsers also
apply it after the model, because this category has its own limit.

**Old rows**: `scripts/categories_move.py`, rules only, a dry run by default.

## Alternatives rejected

- *Store keys everywhere.* Cleanest, but rewrites every money record and every filter for no visible gain.
- *Let the model re-sort old records.* Costs money and cannot be reviewed line by line.

## Trade-offs

Two representations stay (names for tasks, «emoji word» for lists and money) until finance values are revisited. Keyword
rules for old rows are conservative and leave unclear records where they are.
