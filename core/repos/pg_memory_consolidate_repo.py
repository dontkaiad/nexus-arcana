"""core/repos/pg_memory_consolidate_repo.py — cards of the consolidation (#424): creating them and the owner's decision.

A card is one result fact with its older values. It lives only while its sources are unchanged since the model saw them.
Accepting keeps everything needed to undo it; an old fact is never rewritten, only archived or sent to history."""
from __future__ import annotations

import json
from datetime import date
from typing import Any, Dict, List, Optional, Sequence, Tuple

from sqlalchemy import text

from core.db import get_engine
from core.memory_cleanup import RELATIONS
from core.memory_import import Subject, build_key
from core.people import owner_fact
from core.repos import pg_fact_sources_repo, pg_memory_proposals_repo

KIND = "consolidate"
RESULT_SOURCE = "memory_cleanup"
# what an undo puts back on a source row
_COLUMNS = ("person_id", "cat_id", "related_to", "subject_id", "review_status", "is_archived", "merged_into", "section_id",
            "is_current", "valid_from", "valid_to", "replaces_id", "related_person_id")


def save(user_id: str, cards: Sequence[Dict[str, Any]], model: str) -> int:
    """`cards`: {ids, was, text, category, section_id, subject, action, marks, related, person, to_self, new_section,
    name, steps, parts}. `person` — the card a fact of the owner moves to; `parts` — [{text, section_id, person, related,
    to_self}] of a cut fact (action «split»).
    Cards of one subject and section share a `card_id`: the screen shows them together."""
    with get_engine().begin() as c:
        next_card = int(c.execute(text("SELECT COALESCE(max(card_id), 0) FROM memory_cleanup_groups WHERE user_id = :u"),
                                  {"u": user_id}).scalar_one())
        screens: Dict[Tuple, int] = {}
        for card in cards:
            key = (card["subject"], card["section_id"], card["action"])
            if key not in screens:
                next_card += 1
                screens[key] = next_card
            ids = ([i for w in card["was"] for i in w["ids"]]
                   + ([i for o in card["options"] for i in o["ids"]] if card.get("options") else card["ids"]))
            payload = {k: card[k] for k in ("ids", "was", "action", "marks", "related", "person", "new_section", "name",
                                            "steps")}
            if card.get("check"):
                payload["check"] = card["check"]
            if card.get("options"):                    # «что сейчас?»: the owner picks the current value among these
                payload["options"] = card["options"]
            if card.get("parts"):                      # a cut fact: the new facts, each with its section and its card
                payload["parts"] = card["parts"]
            c.execute(text(
                "INSERT INTO memory_cleanup_groups (user_id, kind, fact_ids, summary, category, model, card_id, section_id, "
                "to_self, payload) VALUES (:u, :k, :i, :s, :c, :m, :card, :sec, :self, CAST(:p AS jsonb))"),
                {"u": user_id, "k": KIND, "i": ids, "s": card["text"], "c": card["category"], "m": model,
                 "card": screens[key], "sec": card["section_id"], "self": card["to_self"],
                 "p": json.dumps(payload, ensure_ascii=False)})
    return len(cards)


def on_open_cards(user_id: str) -> List[int]:
    """Facts still waiting on a card: they are not compared with what has just been accepted."""
    with get_engine().connect() as c:
        return list(c.execute(text("SELECT DISTINCT unnest(fact_ids) FROM memory_cleanup_groups "
                                   "WHERE user_id = :u AND status = 'open' AND kind = :k"),
                              {"u": user_id, "k": KIND}).scalars())


def close_old(user_id: str) -> int:
    """The open cards of the earlier cleanup are closed without touching a fact (they can be reopened by undo)."""
    with get_engine().begin() as c:
        return c.execute(text("UPDATE memory_cleanup_groups SET status = 'rejected', decided_at = now() "
                              "WHERE user_id = :u AND status = 'open' AND kind = 'summary'"), {"u": user_id}).rowcount


def _json(value):
    return value.isoformat() if isinstance(value, date) else value


def _state(rows, created: Sequence[int] = (), atelier: Optional[dict] = None, retired: Sequence[int] = ()) -> str:
    return json.dumps({"rows": [{"id": r.id, **{k: _json(getattr(r, k)) for k in _COLUMNS}} for r in rows],
                       "created": list(created), "atelier": atelier or {}, "retired": list(retired)}, ensure_ascii=False)


def _close(c, group_id: int, status: str, result_id: Optional[int], state: Optional[str]) -> None:
    c.execute(text("UPDATE memory_cleanup_groups SET status = :s, result_id = :r, undo_state = CAST(:b AS jsonb), "
                   "decided_at = now() WHERE id = :g"), {"s": status, "r": result_id, "b": state, "g": group_id})


def reject_facts(c, user_id: str, g, rows, *, status: str = "facts_rejected") -> None:
    c.execute(text("UPDATE memories SET review_status = 'rejected', updated_at = now() WHERE id = ANY(:i)"),
              {"i": [r.id for r in rows]})
    _close(c, g.id, status, None, _state(rows))


def _archive(c, ids: Sequence[int], into: Optional[int] = None) -> None:
    c.execute(text("UPDATE memories SET is_archived = true, merged_into = :k, updated_at = now() WHERE id = ANY(:i)"),
              {"k": into, "i": list(ids)})


def _materialize(c, user_id: str, value: str, sources, g, target: Dict[str, Any], related: Optional[int]):
    """One result fact of these sources. → (id, text to embed or None, was it created)."""
    newest = max(sources, key=lambda r: (r.source_message_date or date.min, r.id))
    if len(sources) == 1 and value == newest.fact_text and target["person_id"] == newest.person_id:
        c.execute(text("UPDATE memories SET section_id = COALESCE(:s, section_id), review_status = 'confirmed', "
                       "related_person_id = COALESCE(CAST(:r AS bigint), related_person_id), updated_at = now() "
                       "WHERE id = :i"), {"s": g.section_id, "r": related, "i": newest.id})
        return newest.id, None, False
    days = [r.source_message_date for r in sources if r.source_message_date]
    projects = list(dict.fromkeys(p for r in sources for p in (r.import_sources or [])))
    pid, cat_id, name = target["person_id"], target["cat_id"], target["related_to"]
    subject = Subject("cat", cat_id, name) if cat_id else Subject("person", pid, name)
    new = c.execute(text(
        "INSERT INTO memories (fact_text, key_name, category, scope, source, related_to, is_current, is_archived, user_id, "
        "person_id, cat_id, cat_block, review_status, source_quote, source_message_date, import_sources, mention_count, "
        "subject_id, section_id, related_person_id, locked, quote_author, source_platform, source_chat_id) VALUES (:f, :k, :cat_name, 'global', :src, :n, true, false, :u, :p, :c, "
        ":block, 'confirmed', :q, :d, :proj, :mentions, :subj, :sec, :rel, :lk, :author, :platform, :chat) RETURNING id"),
        {"f": value, "k": build_key(subject, value), "cat_name": target["category"] or newest.category,
         "src": RESULT_SOURCE, "n": name, "u": user_id, "p": pid, "c": cat_id, "block": newest.cat_block if cat_id else None,
         "q": newest.source_quote, "d": max(days) if days else None, "proj": projects or None,
         "mentions": sum(r.mention_count or 1 for r in sources), "subj": newest.subject_id, "sec": g.section_id,
         # «о ком» of the sources stays: a merged fact is still about the same person
         "rel": related or next((r.related_person_id for r in sources if r.related_person_id), None),
         "lk": any(r.locked for r in sources),
         "author": newest.quote_author, "platform": newest.source_platform, "chat": newest.source_chat_id}).scalar_one()      # the owner's lock on any source stays on the result (#423)
    pg_fact_sources_repo.copy_in(c, user_id, [r.id for r in sources], new)          # the summary has every source of its facts (#422)
    _archive(c, [r.id for r in sources], new)
    return new, owner_fact(value, name, pid), True


def _retarget(c, user_id: str, target: Dict[str, Any], newest, person_id: Optional[int], to_self: bool,
              related: Optional[int]) -> Optional[int]:
    """Moves `target` to another card when asked: the person himself, or the owner's card for her feelings (then the
    person stays as «о ком»). → the «о ком» to keep."""
    if person_id is None and to_self:
        person_id = c.execute(text("SELECT id FROM people WHERE user_id = :u AND is_self"), {"u": user_id}).scalar()
        related, target["category"] = newest.person_id, RELATIONS
    if person_id is not None:
        card = c.execute(text("SELECT id, name FROM people WHERE id = :p AND user_id = :u AND status <> 'rejected'"),
                         {"p": person_id, "u": user_id}).first()
        if card is None:
            raise LookupError("no_such_person")
        target.update(person_id=card.id, cat_id=None, related_to=card.name)
    return related


def edit_part(c, user_id: str, group_id: int, index: int, action: str, person_id: Optional[int] = None) -> dict:
    """A part of an open «split» card: `remove` it (it is a duplicate), `move` it to another person's card, or `restore` what
    the last of those did. The card keeps the part and what it was before, so nothing is lost and every step is reversible;
    accepting skips a removed part. → the payload."""
    g = c.execute(text("SELECT id, kind, status, payload FROM memory_cleanup_groups WHERE id = :g AND user_id = :u FOR UPDATE"),
                  {"g": group_id, "u": user_id}).first()
    if g is None:
        raise LookupError("not_found")
    data = dict(g.payload or {})
    parts = [dict(p) for p in data.get("parts", [])]
    if g.kind != KIND or g.status != "open" or data.get("action") != "split" or not 0 <= index < len(parts):
        raise ValueError("no_such_part")
    part = parts[index]
    if action == "remove":
        if sum(not p.get("removed") for p in parts) < 2:
            raise ValueError("last_part")                    # a card of nothing is «Отклонить», not an empty split
        part["removed"] = True
    elif action == "move":
        if c.execute(text("SELECT 1 FROM people WHERE id = :p AND user_id = :u AND status <> 'rejected'"),
                     {"p": person_id, "u": user_id}).first() is None:
            raise ValueError("no_such_person")
        part.setdefault("before", {"person": part.get("person"), "to_self": bool(part.get("to_self")),
                                   "related": part.get("related")})
        part.update(person=person_id, to_self=False, related=None, removed=False)
    elif action == "restore":
        before = part.pop("before", None)
        if before is not None:
            part.update(person=before["person"], to_self=before["to_self"], related=before["related"])
        part["removed"] = False
    else:
        raise ValueError("bad_action")
    data["parts"] = parts
    summary = "\n".join(p["text"] for p in parts if not p.get("removed"))
    c.execute(text("UPDATE memory_cleanup_groups SET payload = CAST(:p AS jsonb), summary = :s WHERE id = :g"),
              {"p": json.dumps(data, ensure_ascii=False), "s": summary, "g": group_id})
    return data


def _split(c, user_id: str, g, rows, data: dict) -> Tuple[int, List[Tuple[int, str]]]:
    """A compound fact becomes its parts: new facts with the date, the quote and the sources of the original, each in its
    section (and on its card); the original is archived and linked to the first part."""
    from types import SimpleNamespace
    source = rows[0]
    created, to_embed = [], []
    for part in (p for p in data["parts"] if not p.get("removed")):
        target = {"person_id": source.person_id, "cat_id": source.cat_id, "related_to": source.related_to, "category": None}
        related = _retarget(c, user_id, target, source, part.get("person"), bool(part.get("to_self")), part.get("related"))
        new, embed, made = _materialize(c, user_id, part["text"], [source], SimpleNamespace(section_id=part.get("section_id")),
                                        target, related)
        if not made:
            raise ValueError("part_equals_source")
        c.execute(text("UPDATE memories SET created_at = :t WHERE id = :i"), {"t": source.created_at, "i": new})
        created.append(new)
        to_embed.append((new, embed))
    _archive(c, [source.id], created[0])
    _close(c, g.id, "accepted", created[0], _state(rows, created=created))
    return created[0], to_embed


def accept(c, user_id: str, g, rows, *, summary: Optional[str] = None,
           person_id: Optional[int] = None, choice: Optional[int] = None) -> Tuple[Optional[int], List[Tuple[int, str]]]:
    """→ (the current fact or None, [(id, text to embed)]). `choice`: the option picked on a «что сейчас?» card."""
    data = g.payload
    by_id = {r.id: r for r in rows}
    final = (summary if summary is not None else g.summary).strip()
    action = data["action"]
    if action == "choose":                              # the owner says which value is current; the others go to «раньше»
        options = data["options"]
        if choice is None or not 0 <= choice < len(options):
            raise ValueError("choose_one")
        picked = options[choice]
        data = {**data, "ids": picked["ids"], "was": data["was"] + [{"fact": o["text"], "ids": o["ids"]}
                                                                    for n, o in enumerate(options) if n != choice]}
        final, action = picked["text"].strip(), "keep"
    if not final:
        raise ValueError("empty_text")
    if action == "drop":
        reject_facts(c, user_id, g, rows, status="accepted")
        return None, []
    if action in ("appearance", "item", "routine"):
        made = _to_atelier(c, user_id, action, final, data)
        _archive(c, [r.id for r in rows])
        _close(c, g.id, "accepted", None, _state(rows, atelier=made))
        return None, []

    if action == "split":
        return _split(c, user_id, g, rows, data)

    newest = max((by_id[i] for i in data["ids"]), key=lambda r: (r.source_message_date or date.min, r.id))
    target = {"person_id": newest.person_id, "cat_id": newest.cat_id, "related_to": newest.related_to, "category": None}
    if person_id is None:
        person_id = data.get("person")                     # about the person himself: onto his card
    related = _retarget(c, user_id, target, newest, person_id, bool(g.to_self), data.get("related"))

    created, to_embed, chain = [], [], []
    for value, ids in [*((w["fact"], w["ids"]) for w in data["was"]), (final, data["ids"])]:
        fact_id, embed, made = _materialize(c, user_id, value, [by_id[i] for i in ids], g, target, related)
        chain.append((fact_id, max((by_id[i].source_message_date for i in ids if by_id[i].source_message_date),
                                   default=None)))
        if made:
            created.append(fact_id)
            to_embed.append((fact_id, embed))
    for (old, _), (new, since) in zip(chain, chain[1:]):     # history: each value replaces the one before
        c.execute(text("UPDATE memories SET is_current = false, valid_to = COALESCE(:d, CURRENT_DATE) WHERE id = :i"),
                  {"d": since, "i": old})
        c.execute(text("UPDATE memories SET replaces_id = :o, valid_from = :d WHERE id = :i"),
                  {"o": old, "d": since, "i": new})
        pg_memory_proposals_repo.inherit_lock(c, user_id, [new], fresh=True)             # replacing a locked fact: locked too (#423)
    result = chain[-1][0]
    # a pending «значение изменилось» accepted here sends the fact it replaces to history, as any confirmation does
    outside = [r.replaces_id for r in rows if r.replaces_id and r.replaces_id not in by_id]
    retired = c.execute(text("UPDATE memories SET is_current = false, valid_to = CURRENT_DATE, updated_at = now() "
                             "WHERE id = ANY(:i) AND user_id = :u AND is_current RETURNING id"),
                        {"i": outside, "u": user_id}).scalars().all() if outside else []
    _close(c, g.id, "accepted", result, _state(rows, created=created, retired=retired))
    return result, to_embed


def _to_atelier(c, user_id: str, action: str, final: str, data: dict) -> dict:
    from core import obraz_memory
    from core.repos import pg_obraz_repo as obraz
    if action == "appearance":
        section = obraz_memory.section_for(final)
        before = c.execute(text("SELECT entries, trust FROM obraz_profile WHERE user_id = :u AND section = :s"),
                           {"u": user_id, "s": section}).first()
        obraz.extend_profile_section(user_id, section, entries=[final], trust="stated", conn=c)
        # what the undo needs to put back: the entry (only if it was not there), the row (only if the card made it), the trust
        return {"profile": [section, final], "had": bool(before and final in (before.entries or [])),
                "row": before is not None, "trust": before.trust if before else None}
    if action == "item":
        made = obraz.create_item(user_id, {"name": data["name"][:200], "type": "care", "care_notes": final[:2000]}, conn=c)
        return {"item": made["id"]}
    made = obraz.create_routine(user_id, {"name": data["name"][:200], "steps": data["steps"], "notes": final[:4000]},
                                conn=c)
    return {"routine": made["id"]}


def undo(c, user_id: str, g) -> None:
    state = g.undo_state
    made = state["atelier"]
    for r in state["rows"]:
        sets = ", ".join(f"{k} = CAST(:{k} AS date)" if k.startswith("valid_") else f"{k} = :{k}" for k in _COLUMNS)
        params = {**{k: r[k] for k in _COLUMNS}, "i": r["id"], "u": user_id}
        c.execute(text(f"UPDATE memories SET {sets}, updated_at = now() WHERE id = :i AND user_id = :u"), params)
        # the trigger of person_id / cat_id may have cleared a subject that has neither
        c.execute(text("UPDATE memories SET subject_id = :s WHERE id = :i AND user_id = :u"),
                  {"s": r["subject_id"], "i": r["id"], "u": user_id})
    pg_memory_proposals_repo.release_lock(c, user_id, [r["id"] for r in state["rows"]])      # the links are back as they were: so is the lock they brought
    if state["retired"]:
        c.execute(text("UPDATE memories SET is_current = true, valid_to = NULL WHERE id = ANY(:i) AND user_id = :u"),
                  {"i": state["retired"], "u": user_id})
    if state["created"]:
        c.execute(text("DELETE FROM memories WHERE id = ANY(:i) AND user_id = :u AND source = :s"),
                  {"i": state["created"], "u": user_id, "s": RESULT_SOURCE})
    if "item" in made:
        c.execute(text("DELETE FROM obraz_items WHERE id = :i AND user_id = :u"), {"i": made["item"], "u": user_id})
    if "routine" in made:
        c.execute(text("DELETE FROM obraz_routines WHERE id = :i AND user_id = :u"), {"i": made["routine"], "u": user_id})
    if "profile" in made:
        section, entry = made["profile"]
        if not made.get("had"):                    # an entry that was already there before the card stays
            c.execute(text("UPDATE obraz_profile SET entries = array_remove(entries, :e) WHERE user_id = :u AND section = :s"),
                      {"e": entry, "u": user_id, "s": section})
        if made.get("row") is False:               # the card made the whole section: it goes if nothing else is in it
            c.execute(text("DELETE FROM obraz_profile WHERE user_id = :u AND section = :s AND content = '' "
                           "AND cardinality(entries) = 0"), {"u": user_id, "s": section})
        elif made.get("trust"):
            c.execute(text("UPDATE obraz_profile SET trust = :t WHERE user_id = :u AND section = :s"),
                      {"t": made["trust"], "u": user_id, "s": section})
    c.execute(text("UPDATE memory_cleanup_groups SET status = 'open', result_id = NULL, undo_state = NULL, "
                   "decided_at = NULL WHERE id = :g"), {"g": g.id})
