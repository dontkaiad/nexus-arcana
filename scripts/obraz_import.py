"""scripts/obraz_import.py — loads extracted documents into the Atelier import staging.

    python scripts/obraz_import.py [DIR] [--check] [--user-id ID]
    python scripts/obraz_import.py --target-links FILE [--check] [--user-id ID]

DIR (default: import_data/) holds *.json files and is ignored by git and by the Docker build: the documents are
private. Nothing goes into the working tables here, only drafts. The Atelier has no screen for them any more: review
and commit them through /api/obraz/import/staging, /status and /commit.
Running it again is safe: a document is recognised by the hash of its text, a fragment by its own hash.
--check validates the files without touching the database.

One file is one document:

    {
      "source": {"origin": "file",            // notion | gdrive | file
                 "title": "Заметки про уход",
                 "location": "notes/care.md",  // url or path, optional
                 "priority": 1,                // required: 1 = current documents, 2 = old ones
                 "raw_text": "the whole document"},
      "fragments": [
        {"ref": "раздел 1, абзац 2",
         "target_type": "item",                // item | wishlist | routine | profile | guide | measure | look |
                                               // target | service | unmapped
         "payload": {"type": "care", "name": "Шампунь «Капля»", "areas": ["волосы"]},
         "confidence": 0.8, "trust": "stated", "notes": "optional"},
        {"ref": "раздел 3", "target_type": "unmapped", "payload": {"text": "…"},
         "status": "excluded", "exclude_reason": "оглавление"}   // dealt with, but deliberately not imported
      ]
    }

Payload keys by target (any other key is kept in the record's attrs; sums such as `total` are not stored):
  item, wishlist  columns of an item (state may be `rejected`; role: primary | backup | avoid);
                  material: one name; a note with details («хлопок 95%, эластан 5%») is split on commit into the
                  listed material and `composition`;
                  links[{url, shop, price, price_date, promo_until, verdict, verdict_reason}];
                  analogs[{name | purchase_no, verdict, verdict_reason, price, price_date, shop}]
  routine         name, steps[text | {order, text, item_name | purchase_no}], periodicity, notes, condition,
                  schedule_kind (daily_am | daily_pm | every_n_days | weekly | monthly | rare), every_n_days
  profile         section (color_type | figure | wear_rules | palette), content, entries[]
  guide           title, body_md, tags[], category, item_name, routine_name
  measure         name (of the measurement type), value, measured_on, date_precision (exact | approx),
                  unit (to create a new type), note
  look            title, scenario, seasons[], weather, notes, items[{item_name | purchase_no | free_text}]
  target          category (the name of the target), spec, target_qty, note
  service         kind (salon | master | atelier | clinic), name, url, address, price_note, valid_until,
                  status (found | contacted | used), notes

Every piece of the document that has no place goes into an `unmapped` fragment, so the coverage report shows it.

Which things count towards a target is a separate file, loaded after the items and targets are committed:

    {"Носки": {"items": [{"name": "Носки в полоску", "qty": 2}],   // exact names of things
               "buy": [7],                                       // purchase numbers from the wishlist
               "buy_names": ["Носки шерстяные, набор 3 шт"],      // purchases without a number
               "note": "optional"}}

It is all or nothing, and running it again replaces the links of the targets it names. A target counts the sum
of `qty` of its things that are at hand; a purchase counts from the moment it is marked as owned, with the pack
size from its name («набор 3 шт»), else its `qty`, else one.

On the server the folder is copied into the running container and removed afterwards:
    docker cp import_data nexus-bot:/tmp/import_data
    docker exec nexus-bot python scripts/obraz_import.py /tmp/import_data
    docker exec -u 0 nexus-bot rm -rf /tmp/import_data
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.repos import pg_obraz_import_repo as imports  # noqa: E402
from core.repos import pg_obraz_repo as repo  # noqa: E402


async def _owner_user_id() -> str:
    """The one owner behind the allowed accounts; more than one means --user-id is needed."""
    from core.config import config
    from core.user_manager import get_user_id

    found = {u for u in [await get_user_id(tg_id) for tg_id in config.allowed_ids] if u}
    if len(found) != 1:
        raise SystemExit(f"cannot tell the owner ({len(found)} candidates): pass --user-id")
    return found.pop()


def run(directory: Path, user_id: Optional[str], *, check_only: bool = False) -> int:
    """Returns the number of files that could not be loaded; each file is loaded whole or not at all."""
    files = sorted(directory.glob("*.json"))
    if not files:
        print(f"no *.json in {directory}")
        return 1
    failed = 0
    for path in files:
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
            if imports.is_target_links(doc):
                print(f"skip  {path.name}: target links, load them with --target-links")
                continue
            if check_only:
                checked = imports.check_document(doc)
                print(f"ok    {path.name}: {len(checked['fragments'])} fragments, priority {checked['priority']}")
                continue
            result = imports.load_document(user_id, doc)
        except (OSError, ValueError) as e:                    # JSONDecodeError is a ValueError
            failed += 1
            print(f"FAIL  {path.name}: {e}")
            continue
        state = "new" if result["new_source"] else "known"
        changed = ", priority changed" if result["priority_changed"] else ""
        changed += f", {result['excluded']} newly excluded" if result["excluded"] else ""
        print(f"ok    {path.name}: {state} document, {result['added']} added, {result['skipped']} already there{changed}")
    return failed


def run_target_links(path: Path, user_id: Optional[str], *, check_only: bool = False) -> int:
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
        if check_only:
            print(f"ok    {path.name}: {len(imports.check_target_links(doc))} targets")
            return 0
        result = imports.load_target_links(user_id, doc)
    except (OSError, ValueError) as e:
        print(f"FAIL  {path.name}: {e}")
        return 1
    print(f"ok    {path.name}: {result['targets']} targets, {result['links']} links")
    rows = repo.list_targets(user_id)
    print("\nнорма | надо | засчитано")
    for row in rows:
        print(f"{row['category']} | {row['target_qty']} | {row['have']}")
    print(f"итого: засчитано {sum(r['have'] for r in rows)} из {sum(r['target_qty'] for r in rows)}, "
          f"норм с нулём: {sum(1 for r in rows if not r['have'])}")
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Load documents into the Atelier import staging")
    parser.add_argument("directory", nargs="?", default="import_data", type=Path)
    parser.add_argument("--check", action="store_true", help="only validate the files")
    parser.add_argument("--user-id", help="owner of the data (default: the owner of the allowed accounts)")
    parser.add_argument("--target-links", type=Path, metavar="FILE", help="load which things count towards targets")
    args = parser.parse_args(argv)
    from core.config import config
    if not args.check and config.atelier_backend == "api":
        print("the Atelier has moved (ATELIER_BACKEND=api): these tables are frozen, nothing was loaded")
        return 1
    if args.target_links:
        user_id = args.user_id or (None if args.check else asyncio.run(_owner_user_id()))
        return run_target_links(args.target_links, user_id, check_only=args.check)
    if not args.directory.is_dir():
        print(f"no such folder: {args.directory}")
        return 1
    user_id = args.user_id
    if not args.check and not user_id:
        user_id = asyncio.run(_owner_user_id())
    return 1 if run(args.directory, user_id, check_only=args.check) else 0


if __name__ == "__main__":
    raise SystemExit(main())
