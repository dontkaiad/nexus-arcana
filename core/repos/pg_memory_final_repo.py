"""core/repos/pg_memory_final_repo.py — the final consolidation of the accepted facts, applied as ONE batch (#424).

A plan (a private file, never in the repo) lists groups: some source facts and the facts they become. The whole plan is
applied in one transaction after a check that no source changed since the plan was cut; a source that changed stops
everything. Sources are never deleted: they are archived and point to the new fact (`merged_into`), a fact that is only
dropped is rejected. The batch is stored in `memory_placement_batches` (kind «final»); one command puts the memory back
exactly as it was, and refuses when a touched row was changed by hand since.

Plan shape (JSON):
  {"version": 1,
   "sources": {"<id>": {fact_text, person_id, cat_id, section_id, review_status, is_archived, is_current,
                         related_person_id, merged_into, valid_from, valid_to, replaces_id, category, related_to}},
   "groups":  [{"was": [ids], "new": [{"text", "person_id", "section_id", "related_person_id", "category",
                                       "history": bool, "valid_from": "YYYY-MM-DD"|null, "chain": bool}]}]}
A group with no `new` drops its sources; one source with one `new` of the same text and person only changes the section
(or «о ком»); everything else makes new facts. `history`: the new fact is an older value (not current). `chain`: the
current fact of the group replaces the group's first history fact."""
from __future__ import annotations

import json
from datetime import date
from typing import Any, Dict, List, Sequence, Tuple

from sqlalchemy import text

from core.db import get_engine
from core.memory_import import Subject, build_key
from core.people import owner_fact
from core.repos import pg_fact_sources_repo, pg_memory_proposals_repo

RESULT_SOURCE = "memory_cleanup"
KIND = "final"
# what is compared with the plan before anything is written
EXPECT = ("fact_text", "person_id", "cat_id", "section_id", "review_status", "is_archived", "is_current",
          "related_person_id", "merged_into", "valid_from", "valid_to", "replaces_id", "category", "related_to")
# what apply changes on a row and undo puts back
STATE = ("person_id", "cat_id", "related_to", "subject_id", "related_subject_id", "review_status", "is_archived",
         "merged_into", "section_id", "is_current", "valid_from", "valid_to", "replaces_id", "related_person_id", "category",
         "updated_at")
_DATES = ("valid_from", "valid_to")


class BadPlan(ValueError):
    """The plan is malformed or names a person or a section that is not there."""


class Changed(ValueError):
    """Rows changed since the plan was cut (or since the batch was applied): nothing was written."""

    def __init__(self, ids: Sequence[int]):
        super().__init__("changed")
        self.ids = sorted(ids)


def _plain(value: Any) -> Any:
    return value.isoformat() if hasattr(value, "isoformat") else value


def validate(plan: Dict[str, Any]) -> None:
    """Shape checks that need no database."""
    if plan.get("version") != 1 or not isinstance(plan.get("groups"), list) or not isinstance(plan.get("sources"), dict):
        raise BadPlan("shape")
    seen: List[int] = []
    for g in plan["groups"]:
        if not g.get("was"):
            raise BadPlan("empty_group")
        seen += [int(i) for i in g["was"]]
    if len(seen) != len(set(seen)):
        raise BadPlan("source_twice")
    if set(seen) != {int(i) for i in plan["sources"]}:
        raise BadPlan("sources_do_not_match_groups")
    for g in plan["groups"]:
        place_only = _kind(g, plan["sources"]) == "same"
        for n in g.get("new", []):
            if not str(n.get("text", "")).strip() or not n.get("person_id"):
                raise BadPlan("bad_new")
            if not n.get("section_id") and not (place_only and plan["sources"][str(g["was"][0])]["section_id"] is None):
                raise BadPlan("no_section")                     # only a fact with no section that stays put may have none


def _kind(g: Dict[str, Any], src: Dict[str, Any]) -> str:
    """drop | same (only the place changes) | rewrite."""
    new = g.get("new") or []
    if not new:
        return "drop"
    if (len(g["was"]) == 1 and len(new) == 1 and new[0]["text"] == src[str(g["was"][0])]["fact_text"]
            and new[0]["person_id"] == src[str(g["was"][0])]["person_id"] and not new[0].get("history")):
        return "same"
    return "rewrite"


def _load(c, user_id: str, ids: Sequence[int], *, lock: bool = True):
    """The rows by id; a check that writes nothing reads them without a lock (a read-only session may not lock)."""
    return {r.id: r for r in c.execute(text(
        "SELECT * FROM memories WHERE id = ANY(:i) AND user_id = :u ORDER BY id" + (" FOR UPDATE" if lock else "")),
        {"i": list(ids), "u": user_id}).all()}


def _check(rows: Dict[int, Any], sources: Dict[str, Dict[str, Any]]) -> None:
    bad = [int(i) for i, exp in sources.items()
           if int(i) not in rows or any(_plain(getattr(rows[int(i)], k)) != exp[k] for k in EXPECT)]
    if bad:
        raise Changed(bad)


def _check_targets(c, user_id: str, plan: Dict[str, Any]) -> None:
    moving = [g for g in plan["groups"] if _kind(g, plan["sources"]) != "same"]      # a fact that stays on its card needs no check of it
    people = {n["person_id"] for g in moving for n in g.get("new", [])}
    people |= {n["related_person_id"] for g in plan["groups"] for n in g.get("new", []) if n.get("related_person_id")}
    sections = {n["section_id"] for g in plan["groups"] for n in g.get("new", []) if n.get("section_id")}
    have = set(c.execute(text("SELECT id FROM people WHERE id = ANY(:i) AND user_id = :u AND status <> 'rejected'"),
                         {"i": list(people), "u": user_id}).scalars())
    have_s = set(c.execute(text("SELECT id FROM memory_sections WHERE id = ANY(:i)"), {"i": list(sections)}).scalars())
    if people - have or sections - have_s:
        raise BadPlan("no_such_person_or_section")


def _state(row) -> Dict[str, Any]:
    return {k: _plain(getattr(row, k)) for k in STATE}


def _put_back(c, user_id: str, fact_id: int, st: Dict[str, Any]) -> None:
    """Writes the saved columns; the subject columns come last, because the trigger of a person change recomputes them."""
    def assign(k: str) -> str:
        return (f"{k} = CAST(:{k} AS date)" if k in _DATES else f"{k} = CAST(:{k} AS timestamptz)" if k == "updated_at"
                else f"{k} = :{k}")
    sets = ", ".join(assign(k) for k in STATE if k not in ("subject_id", "related_subject_id"))
    c.execute(text(f"UPDATE memories SET {sets} WHERE id = :i AND user_id = :u"), {**st, "i": fact_id, "u": user_id})
    c.execute(text("UPDATE memories SET subject_id = :s, related_subject_id = :r WHERE id = :i AND user_id = :u"),
              {"s": st["subject_id"], "r": st["related_subject_id"], "i": fact_id, "u": user_id})


def _create(c, user_id: str, item: Dict[str, Any], sources: Sequence[Any]) -> Tuple[int, str]:
    """One new fact from `sources`: the date, the quote, the projects and the mentions of what it comes from."""
    newest = max(sources, key=lambda r: (r.source_message_date or date.min, r.id))
    person = c.execute(text("SELECT id, name FROM people WHERE id = :p AND user_id = :u"),
                       {"p": item["person_id"], "u": user_id}).one()
    same_card = newest.person_id == person.id
    name = newest.related_to if same_card and newest.related_to else person.name
    days = [r.source_message_date for r in sources if r.source_message_date]
    projects = list(dict.fromkeys(p for r in sources for p in (r.import_sources or [])))
    history = bool(item.get("history"))
    new = c.execute(text(
        "INSERT INTO memories (fact_text, key_name, category, scope, source, related_to, is_current, is_archived, user_id, "
        "person_id, review_status, source_quote, source_message_date, import_sources, mention_count, section_id, "
        "related_person_id, valid_from, locked) VALUES (:f, :k, :cat, 'global', :src, :n, :cur, false, :u, :p, 'confirmed', :q, :d, "
        ":proj, :mentions, :sec, :rel, CAST(:vf AS date), :lk) RETURNING id"),
        {"f": item["text"], "k": build_key(Subject("person", person.id, name), item["text"]),
         "cat": item.get("category") or newest.category, "src": RESULT_SOURCE, "n": name, "cur": not history, "u": user_id,
         "p": person.id, "q": newest.source_quote, "d": max(days) if days else None, "proj": projects or None,
         "mentions": sum(r.mention_count or 1 for r in sources), "sec": item["section_id"],
         "rel": item.get("related_person_id"), "vf": item.get("valid_from"),
         "lk": any(r.locked for r in sources)}).scalar_one()      # the owner's lock on any source stays on the new fact (#423)
    pg_fact_sources_repo.copy_in(c, user_id, [r.id for r in sources], new)          # (#422)
    return new, owner_fact(item["text"], name, person.id)


def apply(user_id: str, plan: Dict[str, Any], *, write: bool = False) -> Dict[str, Any]:
    """Checks the plan against the database; with `write` also applies it, in one transaction.
    → {counts…, batch, embed: [(fact id, text)]}. Raises `Changed` / `BadPlan` before anything is written."""
    validate(plan)
    src = plan["sources"]
    with get_engine().begin() as c:
        rows = _load(c, user_id, [int(i) for i in src], lock=write)
        _check(rows, src)
        _check_targets(c, user_id, plan)
        count = {"sources": len(src), "unchanged": 0, "moved": 0, "dropped": 0, "rewritten_sources": 0, "created": 0,
                 "created_history": 0, "sources_now_current": sum(1 for r in rows.values() if r.is_current)}
        kinds = [_kind(g, src) for g in plan["groups"]]
        for g, k in zip(plan["groups"], kinds):
            if k == "drop":
                count["dropped"] += len(g["was"])
            elif k == "rewrite":
                count["rewritten_sources"] += len(g["was"])
                count["created"] += sum(1 for n in g["new"] if not n.get("history"))
                count["created_history"] += sum(1 for n in g["new"] if n.get("history"))
            elif _same_place(g["new"][0], rows[g["was"][0]]):
                count["unchanged"] += 1
            else:
                count["moved"] += 1
        if not write:
            return {**count, "batch": None, "embed": []}
        before = {i: _state(r) for i, r in rows.items()}
        created: List[int] = []
        embed: List[Tuple[int, str]] = []
        for g, k in zip(plan["groups"], kinds):
            ids = [int(i) for i in g["was"]]
            if k == "drop":
                c.execute(text("UPDATE memories SET review_status = 'rejected', updated_at = now() WHERE id = ANY(:i)"), {"i": ids})
            elif k == "same":
                n = g["new"][0]
                c.execute(text("UPDATE memories SET section_id = :s, related_person_id = :r, category = COALESCE(:cat, category), "
                               "updated_at = now() WHERE id = :i AND (section_id IS DISTINCT FROM :s OR related_person_id "
                               "IS DISTINCT FROM :r OR category IS DISTINCT FROM COALESCE(:cat, category))"),
                          {"s": n["section_id"], "r": n.get("related_person_id"), "cat": n.get("category"), "i": ids[0]})
            else:
                made: List[Tuple[int, bool]] = []
                for n in g["new"]:
                    fact_id, embed_text = _create(c, user_id, n, [rows[i] for i in ids])
                    made.append((fact_id, bool(n.get("history"))))
                    created.append(fact_id)
                    embed.append((fact_id, embed_text))
                first = next((f for f, h in made if not h), made[0][0])
                c.execute(text("UPDATE memories SET is_archived = true, merged_into = :k, updated_at = now() "
                               "WHERE id = ANY(:i)"), {"k": first, "i": ids})
                older = next((f for f, h in made if h), None)
                if older and any(n.get("chain") for n in g["new"]):
                    c.execute(text("UPDATE memories SET replaces_id = :o WHERE id = :i"), {"o": older, "i": first})
                    pg_memory_proposals_repo.inherit_lock(c, user_id, [first], fresh=True)          # replacing a locked fact: locked too (#423)
        after_rows = _load(c, user_id, list(rows) + created)
        batch = c.execute(text("INSERT INTO memory_placement_batches (user_id, model, items) VALUES (:u, :m, CAST(:j AS jsonb)) "
                               "RETURNING id"),
                          {"u": user_id, "m": KIND, "j": json.dumps({
                              "kind": KIND, "before": before, "created": created,
                              "after": {str(i): _state(r) for i, r in after_rows.items()}}, ensure_ascii=False)}).scalar_one()
    return {**count, "batch": batch, "embed": embed}


def _same_place(n: Dict[str, Any], row) -> bool:
    return (n["section_id"] == row.section_id and n.get("related_person_id") == row.related_person_id
            and (n.get("category") or row.category) == row.category)


def undo(user_id: str, batch_id: int) -> Dict[str, int]:
    """Puts the memory back as it was before the batch. Stops, writing nothing, when a touched row was changed since."""
    with get_engine().begin() as c:
        batch = c.execute(text("SELECT * FROM memory_placement_batches WHERE id = :b AND user_id = :u FOR UPDATE"),
                          {"b": batch_id, "u": user_id}).first()
        if batch is None or not isinstance(batch.items, dict) or batch.items.get("kind") != KIND:
            raise LookupError("not_found")
        if batch.status != "applied":
            raise ValueError("already_undone")
        items = batch.items
        rows = _load(c, user_id, [int(i) for i in items["after"]])
        moved = [int(i) for i, st in items["after"].items() if int(i) not in rows or _state(rows[int(i)]) != st]
        if moved:
            raise Changed(moved)
        for i, st in items["before"].items():
            _put_back(c, user_id, int(i), st)
        if items["created"]:
            c.execute(text("DELETE FROM memories WHERE id = ANY(:i) AND user_id = :u AND source = :s"),
                      {"i": items["created"], "u": user_id, "s": RESULT_SOURCE})
        c.execute(text("UPDATE memory_placement_batches SET status = 'undone', undone_at = now() WHERE id = :b"), {"b": batch_id})
    return {"restored": len(items["before"]), "removed": len(items["created"])}
