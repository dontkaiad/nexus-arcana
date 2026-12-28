"""The Nexus side of the move of the cats (ADR-0080, step 5). Prints numbers only. Inside the Nexus container, from stdin:

    python - gate                    < scripts/cats_move.py  may the switch start now: exit 1 if not
    python - export /tmp/cats.json < scripts/cats_move.py     the cats and their facts for `cats_module load` / `check`.
                                                             Writes nothing to the database. The file holds private
                                                             records: it is made readable by its owner only.
    python - reminders [--apply] [--undo] < scripts/cats_move.py
                                     which open task the cat app's key of each visit and course is;
                                     --undo removes the keys this script wrote
    python - check /tmp/cats.json    < scripts/cats_move.py  after the import: tasks untouched since the export, every
                                                             course going on has one task, every open reminder has its key
    python - word-forms [--apply]    < scripts/cats_move.py  after the way back: how a message finds each cat

Without --apply nothing is written. `check` exits 1 on any difference.
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from typing import Any, Awaitable, Callable, Dict, List, Optional

from core.repos import pg_cats_move_repo as repo

Fetch = Callable[[str], Awaitable[Optional[bytes]]]


async def _download(url: str) -> Optional[bytes]:
    import httpx

    try:
        async with httpx.AsyncClient(timeout=30, follow_redirects=True) as client:
            answer = await client.get(url)
        return answer.content if answer.status_code == 200 else None
    except httpx.HTTPError:
        return None


async def export(user_id: str, path: str, fetch: Fetch = _download) -> List[str]:
    data = repo.dump(user_id)
    data["photos"] = []
    for cat in data["cats"]:
        if cat["photo_url"]:
            content = await fetch(cat["photo_url"])
            data["photos"].append({"cat_id": cat["id"], "size": None if content is None else len(content),
                                   "sha256": None if content is None else hashlib.sha256(content).hexdigest()})
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        os.fchmod(f.fileno(), 0o600)                                   # a file that was there keeps its old rights otherwise
        json.dump(data, f, ensure_ascii=False)
    lines = ["%s: %d" % (name, len(rows)) for name, rows in data.items() if isinstance(rows, list)]
    return lines + ["photos that did not open: %d" % sum(1 for p in data["photos"] if p["sha256"] is None)]


def reminders(user_id: str, *, apply: bool, undo: bool = False) -> List[str]:
    if undo:
        written = repo.switch_keys(user_id)
        lines = ["keys this script wrote: %d" % len(written)]
        if apply:
            return lines + ["keys removed: %d" % repo.delete_switch_keys(user_id, written)]
        return lines + ["dry run: nothing was removed (--apply removes)"]
    wanted = repo.reminder_keys(user_id)
    held = repo.keys_held(user_id)
    off = [r for r in wanted if r["key"] not in held or held[r["key"]] != r["task_id"]]
    gone = sorted(set(repo.switch_keys(user_id)) - {r["key"] for r in wanted})
    lines = ["open reminders: %d" % len(wanted), "keys missing or naming another task: %d" % len(off),
             "keys of this script with nothing to remind about: %d" % len(gone)]
    if apply:
        lines.append("keys written: %d" % repo.write_reminder_keys(user_id, off))
        lines.append("keys removed: %d" % repo.delete_switch_keys(user_id, gone))
    else:
        lines.append("dry run: nothing was written (--apply writes)")
    return lines


def check(user_id: str, path: str, today=None) -> tuple:
    """(lines, number of differences)."""
    with open(path, encoding="utf-8") as f:
        before = json.load(f)["nexus"]
    now = repo.dump(user_id)["nexus"]
    today = today or datetime.now(timezone(timedelta(hours=3))).date()
    held = repo.keys_held(user_id)
    keyless = sum(1 for r in repo.reminder_keys(user_id) if held.get(r["key"]) != r["task_id"])
    courses = repo.courses_without_their_task(user_id, today)
    orphans = repo.medicine_reminders_of_no_course(user_id)
    changed = sum(1 for k in ("tasks", "max_task_id") if before[k] != now[k])
    lines = ["tasks: %d, at the export %d" % (now["tasks"], before["tasks"]),
             "highest task id: %d, at the export %d" % (now["max_task_id"], before["max_task_id"]),
             "courses going on without their own task: %d" % courses,
             "daily medicine reminders of no course: %d" % orphans,
             "open reminders without their key: %d" % keyless]
    return lines, changed + courses + orphans + keyless


def gate(user_id: str, now: Optional[datetime] = None) -> tuple:
    """May the switch start now? (lines, number of reasons against). No sitter for seven days, not near the morning reminder."""
    now = now or datetime.now(timezone(timedelta(hours=3)))
    sitter = repo.care_period_near(user_id, now.date(), now.date() + timedelta(days=7))
    morning = 8 * 60 <= now.hour * 60 + now.minute <= 10 * 60
    return (["a care period now or within 7 days: %s" % ("yes" if sitter else "no"),
             "within an hour of the 09:00 reminders: %s" % ("yes" if morning else "no")], int(sitter) + int(morning))


def word_forms(user_id: str, *, apply: bool) -> List[str]:
    stale = repo.stale_word_forms(user_id, fix=apply)
    return ["cards with stale word forms: %d" % stale, "rewritten" if apply else "dry run: nothing was written (--apply writes)"]


def _owner() -> str:
    found = repo.owners()
    if len(found) != 1:
        sys.exit("expected the cats of one owner, found %d" % len(found))
    return found[0]


def main(argv: List[str]) -> None:
    parser = argparse.ArgumentParser(prog="cats_move")
    parser.add_argument("action", choices=("gate", "export", "reminders", "check", "word-forms"))
    parser.add_argument("file", nargs="?")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--undo", action="store_true", help="reminders: remove the keys this script wrote")
    args = parser.parse_args(argv)
    if args.action in ("export", "check") and not args.file:
        parser.error("%s needs a file" % args.action)
    user_id = _owner()
    if args.action == "gate":
        lines, against = gate(user_id)
        print("\n".join(lines))
        if against:
            sys.exit("do not switch now")
    elif args.action == "export":
        print("\n".join(asyncio.run(export(user_id, args.file))))
    elif args.action == "reminders":
        print("\n".join(reminders(user_id, apply=args.apply, undo=args.undo)))
    elif args.action == "word-forms":
        print("\n".join(word_forms(user_id, apply=args.apply)))
    else:
        lines, differences = check(user_id, args.file)
        print("\n".join(lines))
        if differences:
            sys.exit("differences: %d" % differences)
        print("no differences")


if __name__ == "__main__":
    main(sys.argv[1:])
