#!/usr/bin/env python3
"""scripts/settings_owner_move.py — the zone and the city go from one row per Telegram account (`user_settings`) to one row per owner
(`owner_settings`) (#468, after #421).

    python -m scripts.settings_owner_move           dry run (default): counts only, writes nothing
    python -m scripts.settings_owner_move --apply   WRITES: only after the owner's «go apply» and a dump of `user_settings` + `owner_settings`
    python -m scripts.settings_owner_move --undo    empties ONLY the fields this move wrote (and the rows it created)

What moves: for every owner (`user_id` not empty) the offset and the city of her accounts. The moves are never guessed:
- all accounts of one owner agree (or only one has the field) → the value is written to the owner row;
- the accounts of one owner DISAGREE on a field → nothing is written for that field, the number of such owners is printed, the owner decides;
- a field the owner row already has is kept (a newer write wins);
- a row without `user_id` is counted and left alone (the account keeps working by its own row).
`user_settings` is not changed or deleted: it stays the read fallback until a later migration drops it.
Nothing here prints a value: only counts and «совпало / не совпало». `--apply` saves a manifest in `data/` (a volume, mode 600): the fields it
wrote, with their values; `--undo` reads the newest unused manifest and touches nothing else (a field changed since is kept).
After `--apply` the bots' own readers are asked for every account of every moved owner and compared with the plan.
"""
from __future__ import annotations

import argparse
import asyncio
import glob
import json
import logging
import os
import sys
from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from sqlalchemy import text  # noqa: E402

from core.data_paths import data_dir  # noqa: E402


def _engine():
    from arcana.repos.pg_sessions_repo import get_engine
    return get_engine()


def plan(conn) -> dict:
    """`want` = {user_id: {utc_offset?, city?, tg_ids}} (what the owner row should get); `writes` = the fields really written (not yet there)."""
    rows = conn.execute(text("SELECT tg_id, user_id, utc_offset, city FROM user_settings ORDER BY tg_id")).fetchall()
    no_owner = sum(1 for r in rows if not (r.user_id or "").strip())
    by_owner: Dict[str, List] = {}
    for r in rows:
        if (r.user_id or "").strip():
            by_owner.setdefault(r.user_id, []).append(r)
    have = {r.user_id: r for r in conn.execute(text("SELECT user_id, utc_offset, city FROM owner_settings")).fetchall()}
    want: Dict[str, dict] = {}
    writes: Dict[str, dict] = {}
    conflicts = write_tz = write_city = keep = 0
    for uid, accs in by_owner.items():
        w: dict = {"tg_ids": [a.tg_id for a in accs]}
        offsets = {a.utc_offset for a in accs if a.utc_offset is not None}
        cities = {(a.city or "").strip() for a in accs if (a.city or "").strip()}
        if len(offsets) > 1:
            conflicts += 1
        elif offsets:
            w["utc_offset"] = next(iter(offsets))
        if len(cities) > 1:
            conflicts += 1
        elif cities:
            w["city"] = next(iter(cities))
        want[uid] = w
        h = have.get(uid)
        wr: dict = {"new_row": h is None}
        if "utc_offset" in w:
            if h is not None and h.utc_offset is not None:
                keep += 1
            else:
                write_tz += 1
                wr["utc_offset"] = w["utc_offset"]
        if "city" in w:
            if h is not None and (h.city or "").strip():
                keep += 1
            else:
                write_city += 1
                wr["city"] = w["city"]
        writes[uid] = wr
    return {"want": want, "writes": writes, "stats": {
        "account rows": len(rows), "owners": len(by_owner), "rows without owner (left alone)": no_owner,
        "offsets to write": write_tz, "cities to write": write_city, "fields already on the owner row (kept)": keep,
        "fields where the accounts disagree (NOT written, the owner decides)": conflicts}}


def _manifest_dir() -> str:
    return data_dir()


def _manifest_files(used: bool = False) -> List[str]:
    return sorted(glob.glob(os.path.join(_manifest_dir(), "settings_owner_move_*.json" + (".undone" if used else ""))))


def _write_manifest(p: dict) -> str:
    os.makedirs(_manifest_dir(), exist_ok=True)
    path = os.path.join(_manifest_dir(), f"settings_owner_move_{datetime.now(timezone.utc):%Y%m%d%H%M%S%f}.json")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump({"written": p["writes"]}, fh, ensure_ascii=False)
    return path


def apply(write: bool) -> dict:
    manifest = None
    try:
        with _engine().begin() as conn:
            p = plan(conn)
            if write:
                for uid, wr in p["writes"].items():
                    if "utc_offset" not in wr and "city" not in wr:
                        continue
                    conn.execute(text(
                        "INSERT INTO owner_settings (user_id, utc_offset, city) VALUES (:u, :o, :c) "
                        "ON CONFLICT (user_id) DO UPDATE SET "
                        "utc_offset = COALESCE(owner_settings.utc_offset, EXCLUDED.utc_offset), "
                        "city = COALESCE(NULLIF(owner_settings.city, ''), EXCLUDED.city), updated_at = now()"),
                        {"u": uid, "o": wr.get("utc_offset"), "c": wr.get("city")})
                manifest = _write_manifest(p)          # before the commit: no manifest, no change
    except Exception:
        if manifest and os.path.exists(manifest):
            os.remove(manifest)
        raise
    p["manifest"] = manifest
    return p


def undo() -> dict:
    files = _manifest_files()
    if not files:
        raise SystemExit("ERROR: no unused manifest in data/ — nothing to undo")
    path = files[-1]
    with open(path, encoding="utf-8") as fh:
        man = json.load(fh)
    cleared = kept = 0
    with _engine().begin() as conn:
        for uid, wr in man["written"].items():
            for col in ("utc_offset", "city"):
                if col in wr:
                    n = conn.execute(text(f"UPDATE owner_settings SET {col} = NULL WHERE user_id = :u AND {col} = :v"),
                                     {"u": uid, "v": wr[col]}).rowcount
                    cleared, kept = cleared + n, kept + (1 - n)
            if wr.get("new_row"):
                conn.execute(text("DELETE FROM owner_settings WHERE user_id = :u AND utc_offset IS NULL AND city IS NULL"), {"u": uid})
    os.rename(path, path + ".undone")
    return {"fields cleared": cleared, "fields kept (changed since)": kept}


async def verify(want: Dict[str, dict]) -> Tuple[int, int]:
    """Asks the bots' own readers for every account of every moved owner and compares with the plan. Returns (same, different)."""
    from core import location as loc
    loc.invalidate_tz_cache()
    same = diff = 0
    for uid, w in want.items():
        for tg in w["tg_ids"]:
            ok = True
            if "utc_offset" in w:
                ok &= await loc.get_user_tz(tg) == w["utc_offset"]
            if "city" in w:
                ok &= await loc.get_user_city(tg, uid) == w["city"]
            same, diff = (same + 1, diff) if ok else (same, diff + 1)
    return same, diff


def main(argv: Optional[list] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--apply", action="store_true", help="WRITE; only after the owner's «go apply» and a dump")
    ap.add_argument("--undo", action="store_true", help="empty the fields the last move wrote")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.ERROR)
    if a.undo:
        print(undo())
        return 0
    p = apply(a.apply)
    for k, v in p["stats"].items():
        print(f"{k}: {v}")
    if not a.apply:
        print("\nПРОБНЫЙ ПРОГОН: ничего не записано.")
        return 0
    print(f"манифест для отката: {os.path.basename(p['manifest'])}" if p.get("manifest") else "манифест: нечего записывать")
    same, diff = asyncio.run(verify(p["want"]))
    print(f"сверка (пояс, город по аккаунтам): совпало {same}, не совпало {diff}")
    return 0 if diff == 0 else 3


if __name__ == "__main__":
    sys.exit(main())
