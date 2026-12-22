#!/usr/bin/env python3
"""scripts/settings_move.py — the timezone and the city leave memory for `user_settings` (#421, ADR-0058 section 7).

    python -m scripts.settings_move                 dry run (default): counts only, writes nothing
    python -m scripts.settings_move --apply         WRITES: only after the owner's «go apply» and a dump of `memories` + `user_settings`
    python -m scripts.settings_move --undo          puts the archived rows back and empties the moved fields

What moves: the live memory rows `tz_{tg_id}` (the offset) and `city_{tg_id}` / `location_{tg_id}` (the city). A field the settings
row already has is NOT overwritten (a newer write wins); the old row is archived either way. A value that does not parse (an offset
outside -12..14) is counted and left alone. Nothing here prints a value: only counts and «совпало / не совпало».
After `--apply` the same readers the bots use (`get_user_tz`, `get_user_city`, `get_whereabouts`) are asked for every moved account and
compared with what the old rows said."""
from __future__ import annotations

import argparse
import asyncio
import logging
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional, Tuple

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from sqlalchemy import text  # noqa: E402

KEY_RE = re.compile(r"^(tz|city|location)_(-?\d+)$")
LIVE = "is_current AND NOT is_archived"


def _engine():
    from arcana.repos.pg_sessions_repo import get_engine
    return get_engine()


def legacy_rows(conn, archived: bool = False) -> List[dict]:
    flag = "is_archived" if archived else LIVE
    rows = conn.execute(text(
        f"SELECT id, key_name, fact_text, user_id FROM memories WHERE key_name ~ '^(tz|city|location)_-?[0-9]+$' AND {flag} ORDER BY id"
    )).fetchall()
    out = []
    for r in rows:
        kind, tg = KEY_RE.match(r.key_name).groups()
        out.append({"id": r.id, "kind": "tz" if kind == "tz" else "city", "tg_id": int(tg), "value": (r.fact_text or "").strip(),
                    "user_id": r.user_id or "", "key": kind})
    return out


def plan(conn) -> dict:
    """What the move would do. `want` = {tg_id: {user_id, utc_offset?, city?}}; `archive` = ids of rows that are handled."""
    rows = legacy_rows(conn)
    want: Dict[int, dict] = {}
    archive: List[int] = []
    bad = 0
    # `city_` beats `location_` (the reader asked `city_` first)
    for r in sorted(rows, key=lambda r: (r["key"] == "location", r["id"])):
        w = want.setdefault(r["tg_id"], {"user_id": r["user_id"]})
        if r["kind"] == "tz":
            try:
                off = int(r["value"])
            except ValueError:
                bad += 1
                continue
            if not -12 <= off <= 14:
                bad += 1
                continue
            w.setdefault("utc_offset", off)
        else:
            if not r["value"]:
                bad += 1
                continue
            w.setdefault("city", r["value"])
        archive.append(r["id"])
    have = {r.tg_id: r for r in conn.execute(text("SELECT tg_id, utc_offset, city FROM user_settings")).fetchall()}
    insert_tz = insert_city = skip_tz = skip_city = 0
    for tg, w in want.items():
        h = have.get(tg)
        if "utc_offset" in w:
            if h is not None and h.utc_offset is not None:
                skip_tz += 1
            else:
                insert_tz += 1
        if "city" in w:
            if h is not None and (h.city or "").strip():
                skip_city += 1
            else:
                insert_city += 1
    return {"want": want, "archive": archive, "stats": {
        "live legacy rows": len(rows), "accounts": len(want), "offsets to write": insert_tz, "cities to write": insert_city,
        "offsets already in the table (kept)": skip_tz, "cities already in the table (kept)": skip_city,
        "rows left alone (bad value)": bad, "rows to archive": len(archive)}}


def apply(write: bool) -> dict:
    eng = _engine()
    with eng.begin() as conn:
        p = plan(conn)
        if write:
            for tg, w in p["want"].items():
                conn.execute(text(
                    "INSERT INTO user_settings (tg_id, user_id, utc_offset, city) VALUES (:tg, :u, :o, :c) "
                    "ON CONFLICT (tg_id) DO UPDATE SET "
                    "utc_offset = COALESCE(user_settings.utc_offset, EXCLUDED.utc_offset), "
                    "city = COALESCE(NULLIF(user_settings.city, ''), EXCLUDED.city), "
                    "user_id = COALESCE(NULLIF(user_settings.user_id, ''), EXCLUDED.user_id), updated_at = now()"),
                    {"tg": tg, "u": w["user_id"], "o": w.get("utc_offset"), "c": w.get("city")})
            if p["archive"]:
                conn.execute(text("UPDATE memories SET is_archived = true WHERE id = ANY(:ids)"), {"ids": p["archive"]})
    return p


def undo() -> dict:
    eng = _engine()
    with eng.begin() as conn:
        rows = legacy_rows(conn, archived=True)
        for r in rows:
            col = "utc_offset" if r["kind"] == "tz" else "city"
            conn.execute(text(f"UPDATE user_settings SET {col} = NULL WHERE tg_id = :tg"), {"tg": r["tg_id"]})
        if rows:
            conn.execute(text("UPDATE memories SET is_archived = false WHERE id = ANY(:ids)"), {"ids": [r["id"] for r in rows]})
    return {"rows put back": len(rows)}


async def verify(before: Dict[int, dict]) -> Tuple[int, int]:
    """Asks the bots' own readers for every moved account and compares with what the old rows said. Returns (same, different)."""
    from core import location as loc
    loc.invalidate_tz_cache()
    same = diff = 0
    for tg, w in before.items():
        ok = True
        if "utc_offset" in w:
            ok &= await loc.get_user_tz(tg) == w["utc_offset"]
        if "city" in w:
            ok &= await loc.get_user_city(tg, w["user_id"]) == w["city"]
        if "utc_offset" in w and w["user_id"]:
            now = await loc.get_whereabouts(tg, w["user_id"])
            expect = datetime.now(timezone(timedelta(hours=w["utc_offset"])))
            got = datetime.strptime(now["local_time"], "%Y-%m-%dT%H:%M").replace(tzinfo=timezone(timedelta(hours=w["utc_offset"])))
            ok &= abs((expect - got).total_seconds()) < 180 and now["utc_offset"] == w["utc_offset"]
        same, diff = (same + 1, diff) if ok else (same, diff + 1)
    return same, diff


def main(argv: Optional[list] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--apply", action="store_true", help="WRITE; only after the owner's «go apply» and a dump")
    ap.add_argument("--undo", action="store_true", help="put the archived rows back and empty the moved fields")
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
    same, diff = asyncio.run(verify(p["want"]))
    print(f"сверка (пояс, город, местное время): совпало {same}, не совпало {diff}")
    return 0 if diff == 0 else 3


if __name__ == "__main__":
    sys.exit(main())
