"""The Nexus side of the move of the cats (ADR-0080, step 5). Prints numbers only. Inside the Nexus container, from stdin:

    python - export /tmp/cats.json < scripts/cats_move.py     the cats and their facts for `cats_module load` / `check`.
                                                             Writes nothing to the database. The file holds private
                                                             records: it is made readable by its owner only.
    python - reminders [--apply]     < scripts/cats_move.py  which open task the cat app's key of each visit and course is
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


def reminders(user_id: str, *, apply: bool) -> List[str]:
    wanted = repo.reminder_keys(user_id)
    held = repo.keys_held(user_id)
    missing = [r for r in wanted if r["key"] not in held]
    lines = ["open reminders: %d" % len(wanted), "keys missing: %d" % len(missing)]
    if apply:
        lines.append("keys written: %d" % repo.add_reminder_keys(user_id, missing))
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
    courses = repo.courses_without_one_task(user_id, today)
    changed = sum(1 for k in ("tasks", "max_task_id") if before[k] != now[k])
    lines = ["tasks: %d, at the export %d" % (now["tasks"], before["tasks"]),
             "highest task id: %d, at the export %d" % (now["max_task_id"], before["max_task_id"]),
             "courses going on without exactly one task: %d" % courses,
             "open reminders without their key: %d" % keyless]
    return lines, changed + courses + keyless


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
    parser.add_argument("action", choices=("export", "reminders", "check", "word-forms"))
    parser.add_argument("file", nargs="?")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)
    if args.action in ("export", "check") and not args.file:
        parser.error("%s needs a file" % args.action)
    user_id = _owner()
    if args.action == "export":
        print("\n".join(asyncio.run(export(user_id, args.file))))
    elif args.action == "reminders":
        print("\n".join(reminders(user_id, apply=args.apply)))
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
