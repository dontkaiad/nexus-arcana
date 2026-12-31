"""core/repos/pg_memory_proposals_repo.py — `memory_proposals` (ADR-0058 §6) and the changes of facts behind it.

A proposal is what was done to Memory without asking (`detail`, `replace`: status accepted, can be undone) or what waits
for the owner (`merge`: status pending). `payload` holds the ids, the texts and the rows as they were, so that accepting
and undoing are one transaction each. A fact edited since is never overwritten."""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional, Sequence

from sqlalchemy import text

from core import memory_secrets
from core.db import get_engine
from core.owner import require_owner
from core.people import fact_hash

_KEY = re.compile(r"^((?:person|cat)_\d+_[a-z]+_)[0-9a-f]{8}$")
_FACT = ("SELECT id, fact_text, key_name, review_status, mention_count, last_mention_date, is_current, is_archived, locked "
         "FROM memories WHERE id = :i AND user_id = :u FOR UPDATE")


def _fact(c, user_id: str, fact_id: int):
    return c.execute(text(_FACT), {"i": fact_id, "u": user_id}).first()


def _insert(c, user_id: str, kind: str, payload: dict, status: str) -> int:
    return int(c.execute(text(
        "INSERT INTO memory_proposals (user_id, kind_id, payload, status_id, decided_at) VALUES (:u, "
        "(SELECT id FROM memory_proposal_kinds WHERE code = :k), CAST(:p AS jsonb), "
        "(SELECT id FROM memory_proposal_statuses WHERE code = :s), CASE WHEN :s = 'pending' THEN NULL ELSE now() END) "
        "RETURNING id"), {"u": user_id, "k": kind, "p": json.dumps(payload, ensure_ascii=False), "s": status}).scalar_one())


def _set_status(c, proposal_id: int, status: str, payload: dict) -> None:
    c.execute(text("UPDATE memory_proposals SET status_id = (SELECT id FROM memory_proposal_statuses WHERE code = :s), "
                   "payload = CAST(:p AS jsonb), decided_at = now() WHERE id = :i"),
              {"s": status, "p": json.dumps(payload, ensure_ascii=False), "i": proposal_id})


# ── changes of facts ─────────────────────────────────────────────────────────

def rekey(c, row, merged: str) -> str:
    """The key holds a hash of the text: with a new text the old key would let a repeat of the old words overwrite it."""
    m = _KEY.match(row.key_name or "")
    if not m:
        return row.key_name or ""
    key = m.group(1) + fact_hash(merged)
    taken = c.execute(text("SELECT 1 FROM memories WHERE key_name = :k AND id <> :i AND NOT is_archived AND user_id = "
                           "(SELECT user_id FROM memories WHERE id = :i)"), {"k": key, "i": row.id}).first()
    return row.key_name if taken else key


def rewrite(c, user_id: str, row, merged: str) -> dict:
    """One more detail in the fact: new text, new key, one more mention. → the row as it was."""
    memory_secrets.refuse(merged)
    before = {"fact_text": row.fact_text, "key_name": row.key_name, "review_status": row.review_status,
              "mention_count": row.mention_count,
              "last_mention_date": row.last_mention_date.isoformat() if row.last_mention_date else None}
    c.execute(text("UPDATE memories SET fact_text = :t, key_name = :k, mention_count = mention_count + 1, "
                   "last_mention_date = CURRENT_DATE, embedding = NULL, updated_at = now() WHERE id = :i AND user_id = :u"),
              {"t": merged, "k": rekey(c, row, merged), "i": row.id, "u": require_owner(user_id)})
    return before


def _restore(c, user_id: str, fact_id: int, before: dict) -> None:
    c.execute(text("UPDATE memories SET fact_text = :fact_text, key_name = :key_name, review_status = :review_status, "
                   "mention_count = :mention_count, last_mention_date = CAST(:last_mention_date AS date), "
                   "embedding = NULL, updated_at = now() WHERE id = :i AND user_id = :u"), {**before, "i": fact_id, "u": require_owner(user_id)})


def retire_replaced(c, user_id: str, ids: Sequence[int]) -> None:
    """A confirmed fact that replaces another one sends it to history (ADR-0058 §2)."""
    if not ids:
        return
    c.execute(text(
        "UPDATE memories o SET is_current = false, valid_to = CURRENT_DATE, updated_at = now() FROM memories n "
        "WHERE n.replaces_id = o.id AND n.id = ANY(:i) AND n.user_id = :u AND o.user_id = :u "
        "AND n.review_status = 'confirmed' AND NOT n.is_archived AND o.is_current"),
        {"i": [int(i) for i in ids], "u": user_id})
    inherit_lock(c, user_id, ids)


def revive_replaced(c, user_id: str, new_id: int) -> None:
    """The replacement is taken back: the fact it sent to history is current again."""
    c.execute(text(
        "UPDATE memories o SET is_current = true, valid_to = NULL, updated_at = now() WHERE o.user_id = :u "
        "AND o.id = (SELECT replaces_id FROM memories WHERE id = :n AND user_id = :u) "
        "AND NOT EXISTS (SELECT 1 FROM memories n2 WHERE n2.replaces_id = o.id AND n2.id <> :n AND n2.user_id = :u "   # another accepted
        "AND n2.review_status = 'confirmed' AND NOT n2.is_archived)"), {"n": new_id, "u": user_id})        # replacement still holds it in history


def inherit_lock(c, user_id: str, ids: Sequence[int], *, fresh: bool = False) -> None:
    """A fact that replaces a locked fact is locked too (#423): the owner locked the thing, not one wording of it. `locked_from` remembers whose lock it
    is, so that taking the replacement back takes the lock back (`release_lock`). A lock the owner set or cleared by hand on the row (`locked_from = 0`)
    is never inherited over; `fresh` (a new link was just made) forgets such a decision, because it was about another link."""
    if not ids:
        return
    ids = [int(i) for i in ids]
    if fresh:
        c.execute(text("UPDATE memories SET locked_from = NULL WHERE id = ANY(:i) AND user_id = :u AND locked_from = 0"), {"i": ids, "u": user_id})
    c.execute(text(
        "UPDATE memories n SET locked = true, locked_from = o.id, updated_at = now() FROM memories o "
        "WHERE n.id = ANY(:i) AND n.user_id = :u AND o.user_id = :u AND n.replaces_id = o.id AND o.locked AND NOT n.locked "
        "AND n.locked_from IS NULL"), {"i": ids, "u": user_id})


def release_lock(c, user_id: str, ids: Sequence[int], *, link_gone_only: bool = True) -> None:
    """The replacement is taken back: the lock the row inherited goes. A lock set or cleared by hand since (`locked_from` is 0 or empty) stays.
    `link_gone_only`: leave it when the row still replaces the same fact (an undo that returns a fact to «waiting» keeps the link)."""
    if not ids:
        return
    c.execute(text(
        "UPDATE memories SET locked = false, locked_from = NULL, updated_at = now() WHERE id = ANY(:i) AND user_id = :u AND locked_from > 0"
        + (" AND locked_from IS DISTINCT FROM replaces_id" if link_gone_only else "")), {"i": [int(i) for i in ids], "u": user_id})


def settle(user_id: str, memory_id: int, *, section_id: Optional[int], related_person_id: Optional[int],
           similar_to: Optional[int], replaces: Optional[int], retire: bool, own: bool = False) -> None:
    """What the write path knows about the row just written."""
    with get_engine().begin() as c:
        if replaces:                      # a fact said again after being replaced: it is not replaced by its successor
            successors = list(c.execute(text("SELECT id FROM memories WHERE replaces_id = :i AND user_id = :u"), {"i": memory_id, "u": user_id}).scalars())
            c.execute(text("UPDATE memories SET replaces_id = NULL WHERE replaces_id = :i AND user_id = :u"),
                      {"i": memory_id, "u": user_id})
            release_lock(c, user_id, successors)
        c.execute(text(
            "UPDATE memories SET section_id = COALESCE(section_id, :s), valid_to = NULL, "
            "subject_id = CASE WHEN CAST(:own AS boolean) AND person_id IS NULL AND cat_id IS NULL "
            "THEN COALESCE(subject_id, (SELECT subject_id FROM people WHERE user_id = :u AND is_self)) "
            "ELSE subject_id END, "
            "related_person_id = COALESCE(CAST(:r AS bigint), related_person_id), "
            "similar_to = COALESCE(CAST(:o AS bigint), similar_to), "
            "replaces_id = COALESCE(CAST(:x AS bigint), replaces_id), "
            "valid_from = CASE WHEN CAST(:x AS bigint) IS NULL THEN valid_from ELSE CURRENT_DATE END "
            "WHERE id = :i AND user_id = :u"),
            {"s": section_id, "r": related_person_id, "o": similar_to if similar_to != memory_id else None,
             "x": replaces if replaces != memory_id else None, "own": own, "i": memory_id, "u": user_id})
        if replaces and replaces != memory_id:
            inherit_lock(c, user_id, [memory_id], fresh=True)          # the new wording of a locked fact is locked, even while it waits (#423)
        if retire:
            retire_replaced(c, user_id, [memory_id])
    if similar_to and similar_to != memory_id:
        from core.repos import pg_memory_inbox_repo
        pg_memory_inbox_repo.sync(user_id)            # «looks like fact N» waits for an answer: its card (#422)


def assign_section(user_id: str, ids: Sequence[int], section_id: int) -> None:
    """A fact without a section that a new write matched gets the section of that write."""
    with get_engine().begin() as c:
        c.execute(text("UPDATE memories SET section_id = :s WHERE id = ANY(:i) AND user_id = :u AND section_id IS NULL"),
                  {"s": section_id, "i": [int(i) for i in ids], "u": user_id})


def forget(c, user_id: str, ids: Sequence[int]) -> None:
    """A fact is deleted or erased: proposals that keep its text go with it."""
    c.execute(text("DELETE FROM memory_proposals WHERE user_id = :u AND (payload->>'fact_id' = ANY(:i) "
                   "OR payload->>'old_id' = ANY(:i) OR payload->>'new_id' = ANY(:i))"),
              {"u": user_id, "i": [str(int(i)) for i in ids]})


def index_rows(user_id: str, ids: Sequence[int]) -> List[Any]:
    with get_engine().connect() as c:
        return c.execute(text("SELECT id, fact_text, related_to, category, person_id FROM memories "
                              "WHERE id = ANY(:i) AND user_id = :u AND fact_text <> ''"),
                         {"i": [int(i) for i in ids], "u": require_owner(user_id)}).all()


# ── proposals ────────────────────────────────────────────────────────────────

def apply_detail(user_id: str, fact_id: int, old_text: str, merged: str, new_text: str) -> Optional[int]:
    """The detail goes into the old fact at once, with a proposal to undo it. None — the fact changed since it was read."""
    with get_engine().begin() as c:
        row = _fact(c, user_id, fact_id)
        if row is None or row.is_archived or row.fact_text != old_text:
            return None
        before = rewrite(c, user_id, row, merged)
        return _insert(c, user_id, "detail",
                       {"fact_id": fact_id, "new_text": new_text, "after": merged, "before": before}, "accepted")


def log_replace(user_id: str, old_id: int, new_id: int) -> int:
    with get_engine().begin() as c:
        return _insert(c, user_id, "replace", {"old_id": old_id, "new_id": new_id}, "accepted")


def ask_merge(user_id: str, old_id: int, new_id: int, merged: str) -> Optional[int]:
    """«Объединить или оставить отдельно?»: both facts stay as they are until the owner answers."""
    with get_engine().begin() as c:
        old, new = _fact(c, user_id, old_id), _fact(c, user_id, new_id)
        if old is None or new is None or old_id == new_id:
            return None
        return _insert(c, user_id, "merge", {"old_id": old_id, "new_id": new_id, "old_text": old.fact_text,
                                             "new_text": new.fact_text, "merged": merged}, "pending")


def get(user_id: str, proposal_id: int) -> Optional[Dict[str, Any]]:
    with get_engine().connect() as c:
        row = c.execute(text(
            "SELECT p.id, k.code AS kind, s.code AS status, p.payload FROM memory_proposals p "
            "JOIN memory_proposal_kinds k ON k.id = p.kind_id JOIN memory_proposal_statuses s ON s.id = p.status_id "
            "WHERE p.id = :i AND p.user_id = :u"), {"i": proposal_id, "u": user_id}).first()
    return dict(row._mapping) if row else None


# action → {proposal kind: the status it needs}
_ALLOWED = {"undo": {"detail": "accepted", "replace": "accepted", "merge": "accepted"},
            "keep": {"replace": "accepted"}, "merge": {"merge": "pending"}, "separate": {"merge": "pending"}}


def live_text(user_id: str, fact_id: int) -> Optional[str]:
    """The words of a fact that still stands; None when it was taken back, replaced or erased."""
    from core.memory_current import current_sql
    with get_engine().connect() as c:
        return c.execute(text(f"SELECT m.fact_text FROM memories m WHERE m.id = :i AND m.user_id = :u AND {current_sql('m')}"),
                         {"i": fact_id, "u": user_id}).scalar()


def merged_away(c, user_id: str, memory_id: int) -> bool:
    """Did the owner accept «Объединить» for this fact, so that its words are in the older one now."""
    return c.execute(text(
        "SELECT 1 FROM memory_proposals p JOIN memory_proposal_kinds k ON k.id = p.kind_id "
        "JOIN memory_proposal_statuses s ON s.id = p.status_id WHERE p.user_id = :u AND k.code = 'merge' "
        "AND s.code = 'accepted' AND p.payload->>'new_id' = :i LIMIT 1"), {"u": user_id, "i": str(memory_id)}).first() is not None


def decide(user_id: str, proposal_id: int, action: str) -> Dict[str, Any]:
    """undo | keep (both facts after a replacement) | merge | separate.
    → {outcome: done | already | not_found | changed_since, kind, reindex: [ids]}."""
    with get_engine().begin() as c:
        p = c.execute(text(
            "SELECT p.id, k.code AS kind, s.code AS status, p.payload FROM memory_proposals p "
            "JOIN memory_proposal_kinds k ON k.id = p.kind_id JOIN memory_proposal_statuses s ON s.id = p.status_id "
            "WHERE p.id = :i AND p.user_id = :u FOR UPDATE OF p"), {"i": proposal_id, "u": user_id}).first()
        if not p or p.kind not in _ALLOWED[action]:
            return {"outcome": "not_found", "reindex": []}
        base = {"kind": p.kind, "reindex": []}
        if p.status != _ALLOWED[action][p.kind]:
            return {**base, "outcome": "already"}
        data, changed = dict(p.payload), {**base, "outcome": "changed_since"}
        if action == "undo" and p.kind == "detail":
            row = _fact(c, user_id, data["fact_id"])
            if row is None or row.fact_text != data["after"]:
                return changed
            _restore(c, user_id, row.id, data["before"])
            _set_status(c, p.id, "undone", data)
            return {**base, "outcome": "done", "reindex": [row.id]}
        old = _fact(c, user_id, data["old_id"])
        new = _fact(c, user_id, data["new_id"])
        if old is None or new is None:
            return changed
        if p.kind == "replace":
            revive_replaced(c, user_id, new.id)
            if action == "keep":
                c.execute(text("UPDATE memories SET replaces_id = NULL, valid_from = NULL WHERE id = :i"), {"i": new.id})
                release_lock(c, user_id, [new.id])                    # the link is gone: the lock it brought goes (#423)
                _set_status(c, p.id, "rejected", data)
            else:
                c.execute(text("UPDATE memories SET is_archived = true, updated_at = now() WHERE id = :i"), {"i": new.id})
                release_lock(c, user_id, [new.id], link_gone_only=False)
                _set_status(c, p.id, "undone", data)
            return {**base, "outcome": "done"}
        if action == "separate":
            c.execute(text("UPDATE memories SET similar_to = NULL WHERE id = :i"), {"i": new.id})
            _set_status(c, p.id, "rejected", data)
            return {**base, "outcome": "done"}
        if action == "merge":
            if (old.fact_text != data["old_text"] or new.fact_text != data["new_text"] or old.is_archived
                    or new.is_archived):
                return changed
            data["before"] = rewrite(c, user_id, old, data["merged"])
            lock = bool(old.locked or new.locked)                  # the text of both is in the kept fact: the owner's lock on either stays (#423)
            data["lock"] = {"before": bool(old.locked), "after": lock}
            if lock != bool(old.locked):
                c.execute(text("UPDATE memories SET locked = :l WHERE id = :i"), {"l": lock, "i": old.id})
            c.execute(text("UPDATE memories SET review_status = 'confirmed' WHERE id = :i"), {"i": old.id})
            c.execute(text("UPDATE memories SET is_archived = true, merged_into = :k, updated_at = now() WHERE id = :i"),
                      {"k": old.id, "i": new.id})
            _set_status(c, p.id, "accepted", data)
            return {**base, "outcome": "done", "reindex": [old.id]}
        if old.fact_text != data["merged"]:                                            # undo of an accepted merge
            return changed
        _restore(c, user_id, old.id, data["before"])
        lock = data.get("lock")
        if lock and bool(old.locked) == lock["after"] and lock["after"] != lock["before"]:      # the lock the merge added; one set by hand since stays
            c.execute(text("UPDATE memories SET locked = :l WHERE id = :i"), {"l": lock["before"], "i": old.id})
        c.execute(text("UPDATE memories SET is_archived = false, merged_into = NULL, updated_at = now() WHERE id = :i"),
                  {"i": new.id})
        _set_status(c, p.id, "undone", data)
        return {**base, "outcome": "done", "reindex": [old.id]}
