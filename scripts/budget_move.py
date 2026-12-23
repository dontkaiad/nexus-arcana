#!/usr/bin/env python3
"""scripts/budget_move.py — the budget plan leaves memory for `budget_lines` / `budget_windfall` (#421, ADR-0058 section 7).

    python -m scripts.budget_move                 dry run (default): counts only, writes nothing
    python -m scripts.budget_move --apply         WRITES: only after the owner's «go apply» and a dump of `memories` + the budget tables
    python -m scripts.budget_move --undo          puts back ONLY the rows this move archived and removes ONLY the lines it created

What moves: the live memory rows `income_` / `постоянно_` / `разовый_` / `лимит_` (read the way the readers read them) and the
counters `impulse_windfall_бонус_{period}`. A line the table already has is kept (a newer write wins). The old live rows are
archived; so are the switched-off old rows of the budget (history, not copied). Rows that do not read as a plan line are left alone
and counted. Nothing here prints an amount, a name or a text: only counts and «совпало / не совпало».
`--apply` saves a manifest in `data/` (a volume, mode 600) before the commit; `--undo` reads the newest unused one.
After `--apply` the readers the bots and the Mini App use (`load_budget_data`, `get_limits`, the positions the classifier matches
spending against, the grouped Mini App view) are asked again and compared with their answer from before the move.

AFTER STEP 4 of #421 (the readers no longer fall back to the old memory rows; the trigger `memories_reserved_guard` refuses a live
row with these keys): `--undo` does NOT give a working rollback. It cannot un-archive a row (the guard refuses it) and nothing
would read the row if it did. A rollback needs the code before step 4 and the migration `e2a4c6b8d0f3` downgraded first. The
script is kept as the record of how the rows were moved; `--apply` has nothing left to move.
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
from typing import Dict, List, Optional

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from sqlalchemy import text  # noqa: E402

from core import budget_lines  # noqa: E402
from core.data_paths import data_dir  # noqa: E402

WINDFALL_PREFIX = "impulse_windfall_бонус_"
# keys of the budget that may sit in memory switched off: copied never, archived so that no row of the budget is left among the facts
OLD_PREFIXES = tuple(budget_lines.LEGACY_PREFIX.values()) + ("обязательно_", "долг_", "цель_", WINDFALL_PREFIX)
LIVE = "is_current AND NOT is_archived"


def _engine():
    from arcana.repos.pg_sessions_repo import get_engine
    return get_engine()


def _like(prefix: str) -> str:
    return prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def _rows(conn, live: bool) -> List[dict]:
    conds = " OR ".join(f"lower(key_name) LIKE :p{i}" for i, _ in enumerate(OLD_PREFIXES))
    params = {f"p{i}": _like(p) for i, p in enumerate(OLD_PREFIXES)}
    flag = LIVE if live else "NOT is_current AND NOT is_archived"
    return [dict(r._mapping) for r in conn.execute(text(
        f"SELECT id, key_name, fact_text, related_to, user_id FROM memories WHERE ({conds}) AND {flag} ORDER BY id"), params)]


def plan(conn) -> dict:
    live = _rows(conn, True)
    want: List[dict] = []                    # lines to write: {user_id, kind, ln}
    windfall: List[dict] = []
    archive: List[int] = []
    left = 0
    for r in live:
        key = (r["key_name"] or "").strip().lower()
        if key.startswith(WINDFALL_PREFIX.lower()):
            try:
                windfall.append({"user_id": r["user_id"] or "", "period": key[len(WINDFALL_PREFIX):], "amount": float(r["fact_text"])})
                archive.append(r["id"])
            except ValueError:
                left += 1
            continue
        kind = budget_lines.kind_of_key(key)
        if kind is None:                      # a live долг_ / цель_ / обязательно_ row: not this step's business
            left += 1
            continue
        ln = budget_lines.parse_legacy(kind, key, r["fact_text"], r["related_to"])
        if ln is None:
            left += 1
            continue
        want.append({"user_id": r["user_id"] or "", "kind": kind, "ln": ln})
        archive.append(r["id"])
    old = _rows(conn, False)
    archive_old = [r["id"] for r in old]
    have = {(r.user_id, r.code, r.slug) for r in conn.execute(text(
        "SELECT l.user_id, k.code, l.slug FROM budget_lines l JOIN budget_line_kinds k ON k.id = l.kind_id"))}
    have_w = {(r.user_id, r.period_start) for r in conn.execute(text("SELECT user_id, period_start FROM budget_windfall"))}
    kept = [w for w in want if (w["user_id"], w["kind"], w["ln"].slug) in have]
    write = [w for w in want if (w["user_id"], w["kind"], w["ln"].slug) not in have]
    wf_write = [w for w in windfall if (w["user_id"], w["period"]) not in have_w]
    per_kind = {k: sum(1 for w in write if w["kind"] == k) for k in budget_lines.KINDS}
    return {"write": write, "windfall": wf_write, "archive": archive + archive_old, "stats": {
        "live old rows": len(live), **{f"lines to write ({k})": n for k, n in per_kind.items()},
        "counters to write": len(wf_write), "lines already in the table (kept)": len(kept),
        "live rows left alone (do not read as a plan line)": left,
        "live rows to archive": len(archive), "switched-off old rows to archive (not copied)": len(archive_old)}}


def _manifest_dir() -> str:
    return data_dir()


def _manifest_files() -> List[str]:
    return sorted(glob.glob(os.path.join(_manifest_dir(), "budget_move_*.json")))


def _write_manifest(body: dict) -> str:
    os.makedirs(_manifest_dir(), exist_ok=True)
    path = os.path.join(_manifest_dir(), f"budget_move_{datetime.now(timezone.utc):%Y%m%d%H%M%S%f}.json")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(body, fh, ensure_ascii=False)
    return path


def apply(write: bool) -> dict:
    manifest = None
    try:
        with _engine().begin() as conn:
            p = plan(conn)
            if write:
                kinds = {r.code: r.id for r in conn.execute(text("SELECT code, id FROM budget_line_kinds"))}
                created: List[int] = []
                for w in p["write"]:
                    ln = w["ln"]
                    created.append(conn.execute(text(
                        "INSERT INTO budget_lines (user_id, kind_id, slug, name, category, amount, manual) "
                        "VALUES (:u, :k, :s, :n, :c, :a, :m) ON CONFLICT (user_id, kind_id, slug) DO NOTHING RETURNING id"),
                        {"u": w["user_id"], "k": kinds[w["kind"]], "s": ln.slug, "n": ln.name, "c": ln.category, "a": ln.amount,
                         "m": ln.manual}).scalar())
                for w in p["windfall"]:
                    conn.execute(text("INSERT INTO budget_windfall (user_id, period_start, amount) VALUES (:u, :p, :a) "
                                      "ON CONFLICT DO NOTHING"), {"u": w["user_id"], "p": w["period"], "a": w["amount"]})
                if p["archive"]:
                    conn.execute(text("UPDATE memories SET is_archived = true WHERE id = ANY(:ids)"), {"ids": p["archive"]})
                manifest = _write_manifest({
                    "archived": p["archive"], "lines": [i for i in created if i],
                    "windfall": [[w["user_id"], w["period"], w["amount"]] for w in p["windfall"]]})   # before the commit: no manifest, no change
    except Exception:
        if manifest and os.path.exists(manifest):
            os.remove(manifest)
        raise
    p["manifest"] = manifest
    return p


def undo() -> dict:
    """Puts back what the newest unused manifest says: the rows it archived, the lines and counters it created (a line that was
    edited since is kept: it holds a newer value)."""
    files = _manifest_files()
    if not files:
        raise SystemExit("ERROR: no unused manifest in data/ — nothing to undo")
    path = files[-1]
    with open(path, encoding="utf-8") as fh:
        man = json.load(fh)
    with _engine().begin() as conn:
        removed = kept = 0
        for lid in man["lines"]:
            n = conn.execute(text("DELETE FROM budget_lines WHERE id = :i AND updated_at = created_at"), {"i": lid}).rowcount
            removed, kept = removed + n, kept + (1 - n)
        for user_id, period, amount in man["windfall"]:             # a counter that grew since is kept
            conn.execute(text("DELETE FROM budget_windfall WHERE user_id = :u AND period_start = :p AND amount = :a"),
                         {"u": user_id, "p": period, "a": amount})
        back = 0
        if man["archived"]:
            back = conn.execute(text("UPDATE memories SET is_archived = false WHERE id = ANY(:ids) AND is_archived"),
                                {"ids": man["archived"]}).rowcount
    os.rename(path, path + ".undone")
    return {"rows put back": back, "lines removed": removed, "lines kept (edited since)": kept}


# ── the check: the same readers, before and after ───────────────────────────────────────────────────────────

async def snapshot(user_ids: List[str]) -> Dict[str, object]:
    """What the readers answer now, normalised so that a renamed key or a different order is not a difference. Amounts stay inside."""
    from core.budget import display_limit_name, get_limits, load_budget_data
    from core.classifier import _known_budget_positions
    out: Dict[str, object] = {}
    for u in user_ids:
        data = await load_budget_data(u)
        out[f"{u}/plan"] = {
            "доходы": sorted((d["name"], d["amount"]) for d in data["доходы"]),
            "постоянные": sorted((d["name"], d["amount"]) for d in data["постоянные"]),
            "разовые": sorted((d["name"], d["amount"]) for d in data["разовые"]),
            "лимиты": sorted((display_limit_name(d["name"]), d["amount"]) for d in data["лимиты"])}
        out[f"{u}/limits"] = sorted((await get_limits(u)).items())
        fixed, one_time = await _known_budget_positions(u)
        out[f"{u}/positions"] = (sorted(fixed), sorted(one_time))
        out[f"{u}/screen"] = await _screen(u)
    return out


async def _screen(user_id: str):
    from miniapp.backend.routes.memory import _group_budget_lines
    groups = await _group_budget_lines(user_id)
    return sorted((g["title"], g["meta"], tuple(sorted((i["name"], i["emoji"], i["amount"], i["unit"]) for i in g["items"])))
                  for g in groups)


def compare(before: Dict[str, object], after: Dict[str, object]) -> Dict[str, List[int]]:
    """{reader: [same, different]} over the owners."""
    res: Dict[str, List[int]] = {}
    for k in before:
        name = k.split("/", 1)[1]
        same = before[k] == after.get(k)
        res.setdefault(name, [0, 0])[0 if same else 1] += 1
    return res


def main(argv: Optional[list] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--apply", action="store_true", help="WRITE; only after the owner's «go apply» and a dump")
    ap.add_argument("--undo", action="store_true", help="put back what the newest manifest says")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.ERROR)
    if a.undo:
        print(undo())
        return 0
    with _engine().connect() as conn:
        owners = sorted({r["user_id"] or "" for r in _rows(conn, True)})
    before = asyncio.run(snapshot(owners)) if a.apply else None
    p = apply(a.apply)
    for k, v in p["stats"].items():
        print(f"{k}: {v}")
    if not a.apply:
        print("\nПРОБНЫЙ ПРОГОН: ничего не записано.")
        return 0
    print(f"манифест для отката: {os.path.basename(p['manifest'])}")
    res = compare(before, asyncio.run(snapshot(owners)))
    bad = 0
    names = {"plan": "бюджет (доход, постоянные, разовые, лимиты)", "limits": "лимиты по категориям", "positions": "позиции для разбора трат",
             "screen": "экран Mini App"}
    for k, (same, diff) in res.items():
        print(f"сверка, {names.get(k, k)}: {'совпало' if diff == 0 else 'НЕ совпало'} ({same} из {same + diff})")
        bad += diff
    return 0 if bad == 0 else 3


if __name__ == "__main__":
    sys.exit(main())
