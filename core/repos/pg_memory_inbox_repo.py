"""core/repos/pg_memory_inbox_repo.py — «На решении»: everything that waits for the owner, as cards of `memory_proposals` (ADR-0058 section 6, #422).

The card of an item of an older mechanism (an imported fact on review, a cleanup card, an agent's guess, «looks like fact N», a cluster of
repeated statements) is a proposal row with a `ref` (`fact:12`, `cleanup:7`, `cluster:3`) that points at the item; the payload holds ids,
never texts. The item keeps being decided by its own flow; `reconcile` makes the cards follow the items: a new item gets a pending card, a
decided one is closed (accepted / rejected / undone), an item that is open again reopens its card. The cards of the write path (`detail`,
`replace`, `merge`) are proposals already and are not mirrored.

`expected_open` counts the open items straight from the older state, so that the number of open cards can be compared with it."""
from __future__ import annotations

import json
import logging
from typing import Any, Dict, List, Optional, Sequence

from sqlalchemy import text

from core.db import get_engine
from core.memory_import import SOURCES
from core.repos import pg_memory_cleanup_repo as cleanup
from core.repos import pg_memory_repeats_repo as repeats
from core.repos.pg_mcp_memory_repo import OBSERVATION_SOURCE

logger = logging.getLogger("core.memory_inbox")
KINDS = ("import", "cleanup", "inference", "similar", "extracted", "repeat")
WRITE_PATH_KINDS = ("merge",)            # cards the write path makes itself: no `ref`, decided through `pg_memory_proposals_repo.decide`
_MINE = "m.user_id = :u AND m.source = ANY(:s) AND NOT m.is_archived"
_MERGE_OPEN = ("EXISTS (SELECT 1 FROM memory_proposals p JOIN memory_proposal_kinds k ON k.id = p.kind_id "
               "JOIN memory_proposal_statuses st ON st.id = p.status_id WHERE k.code = 'merge' AND st.code = 'pending' "
               "AND p.user_id = :u AND m.id = ANY(p.fact_ids))")


def _items(c, user_id: str) -> List[Dict[str, Any]]:
    """The open items, read from the older state: [{kind, ref, fact_ids, payload}]."""
    p = {"u": user_id, "s": list(SOURCES)}
    out: List[Dict[str, Any]] = []
    for r in c.execute(text(
            f"SELECT m.id, m.import_sources, m.similar_to FROM memories m WHERE {_MINE} AND m.review_status = 'pending' "
            f"AND NOT ({cleanup.ON_A_CARD}) ORDER BY m.id"), p):
        out.append({"kind": "import", "ref": f"fact:{r.id}", "fact_ids": [int(r.id)],
                    "payload": {"fact_id": int(r.id), "projects": list(r.import_sources or []), "similar_id": r.similar_to}})
    for r in c.execute(text(
            "SELECT m.id FROM memories m WHERE m.user_id = :u AND m.source = :o AND m.review_status = 'pending' "
            "AND NOT m.is_archived ORDER BY m.id"), {"u": user_id, "o": OBSERVATION_SOURCE}):
        out.append({"kind": "inference", "ref": f"fact:{r.id}", "fact_ids": [int(r.id)], "payload": {"fact_id": int(r.id)}})
    for r in c.execute(text(
            "SELECT m.id, m.similar_to FROM memories m WHERE m.user_id = :u AND m.review_status = 'pending' AND NOT m.is_archived "
            "AND m.similar_to IS NOT NULL AND NOT (m.source = ANY(:s)) AND m.source <> :o AND m.source <> :r "
            f"AND NOT {_MERGE_OPEN} ORDER BY m.id"),
            {"u": user_id, "s": list(SOURCES), "o": OBSERVATION_SOURCE, "r": cleanup.RESULT_SOURCE}):
        out.append({"kind": "similar", "ref": f"fact:{r.id}", "fact_ids": [int(r.id)],
                    "payload": {"fact_id": int(r.id), "similar_id": int(r.similar_to)}})
    for r in c.execute(text(
            "SELECT m.id FROM memories m WHERE m.user_id = :u AND m.review_status = 'pending' AND NOT m.is_archived AND m.similar_to IS NULL "
            "AND NOT (m.source = ANY(:s)) AND m.source <> :o AND m.source <> :r "
            f"AND NOT ({cleanup.ON_A_CARD}) AND NOT {_MERGE_OPEN} ORDER BY m.id"),
            {"u": user_id, "s": list(SOURCES), "o": OBSERVATION_SOURCE, "r": cleanup.RESULT_SOURCE}):
        out.append({"kind": "extracted", "ref": f"fact:{r.id}", "fact_ids": [int(r.id)], "payload": {"fact_id": int(r.id)}})
    for r in c.execute(text(f"SELECT g.id, g.kind, g.card_id, g.fact_ids FROM memory_cleanup_groups g WHERE {cleanup._LIVE} "
                            "ORDER BY g.id"), {"u": user_id}):
        out.append({"kind": "cleanup", "ref": f"cleanup:{r.id}", "fact_ids": [int(i) for i in r.fact_ids],
                    "payload": {"group_id": int(r.id), "group_kind": r.kind, "card_id": r.card_id}})
    for g in repeats.live_in(c, user_id):         # a cluster whose facts are archived or merged has no card: nothing to apply
        out.append({"kind": "repeat", "ref": f"cluster:{g['id']}", "fact_ids": [], "payload": {"cluster_id": int(g["id"])}})
    return out


def stale_clusters(user_id: str) -> int:
    """Open clusters of repeats that cannot be applied any more (their facts are archived or merged, #424): no card for them."""
    with get_engine().connect() as c:
        return len(repeats.stale_ids(c, user_id))


def expected_open(user_id: str) -> Dict[str, int]:
    """Open items per kind, counted from the older state (no card is read)."""
    with get_engine().connect() as c:
        items = _items(c, user_id)
    return {k: sum(1 for i in items if i["kind"] == k) for k in KINDS}


def open_cards(user_id: str) -> Dict[str, int]:
    """Pending cards of the mirrored kinds."""
    with get_engine().connect() as c:
        rows = c.execute(text(
            "SELECT k.code, count(*) AS n FROM memory_proposals p JOIN memory_proposal_kinds k ON k.id = p.kind_id "
            "JOIN memory_proposal_statuses s ON s.id = p.status_id WHERE p.user_id = :u AND s.code = 'pending' "
            "AND p.ref IS NOT NULL AND k.code = ANY(:k) GROUP BY k.code"), {"u": user_id, "k": list(KINDS)}).all()
    got = {r.code: int(r.n) for r in rows}
    return {k: got.get(k, 0) for k in KINDS}


def _ended(c, user_id: str, ref: str) -> str:
    """The status a card gets when its item is not open any more."""
    what, _, raw = ref.partition(":")
    i = int(raw)
    if what == "fact":
        row = c.execute(text("SELECT review_status FROM memories WHERE id = :i AND user_id = :u"), {"i": i, "u": user_id}).first()
        return {"confirmed": "accepted", "rejected": "rejected"}.get(row.review_status, "undone") if row else "undone"
    table = "memory_cleanup_groups" if what == "cleanup" else "memory_clusters"
    row = c.execute(text(f"SELECT status FROM {table} WHERE id = :i AND user_id = :u"), {"i": i, "u": user_id}).first()
    return {"accepted": "accepted", "rejected": "rejected", "facts_rejected": "rejected"}.get(row.status if row else "", "undone")


def reconcile(user_id: str) -> Dict[str, int]:
    """Makes the cards follow the items. Idempotent; one transaction. → {created, reopened, closed}."""
    made = reopened = closed = 0
    with get_engine().begin() as c:
        c.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"memory_inbox:{user_id}"})
        items = {i["ref"]: i for i in _items(c, user_id)}
        have = {r.ref: r for r in c.execute(text(
            "SELECT p.id, p.ref, s.code AS status FROM memory_proposals p JOIN memory_proposal_statuses s ON s.id = p.status_id "
            "WHERE p.user_id = :u AND p.ref IS NOT NULL"), {"u": user_id})}
        for ref, item in items.items():
            row = have.get(ref)
            if row is None:
                c.execute(text(
                    "INSERT INTO memory_proposals (user_id, kind_id, payload, status_id, fact_ids, ref) VALUES (:u, "
                    "(SELECT id FROM memory_proposal_kinds WHERE code = :k), CAST(:p AS jsonb), "
                    "(SELECT id FROM memory_proposal_statuses WHERE code = 'pending'), :f, :r)"),
                    {"u": user_id, "k": item["kind"], "p": json.dumps(item["payload"], ensure_ascii=False),
                     "f": item["fact_ids"], "r": ref})
                made += 1
            elif row.status != "pending":
                c.execute(text("UPDATE memory_proposals SET status_id = (SELECT id FROM memory_proposal_statuses WHERE code = 'pending'), "
                               "decided_at = NULL, payload = CAST(:p AS jsonb), fact_ids = :f WHERE id = :i"),
                          {"p": json.dumps(item["payload"], ensure_ascii=False), "f": item["fact_ids"], "i": row.id})
                reopened += 1
        for ref, row in have.items():
            if row.status == "pending" and ref not in items:
                c.execute(text("UPDATE memory_proposals SET status_id = (SELECT id FROM memory_proposal_statuses WHERE code = :s), "
                               "decided_at = now() WHERE id = :i"), {"s": _ended(c, user_id, ref), "i": row.id})
                closed += 1
    return {"created": made, "reopened": reopened, "closed": closed}


def sync(user_id: str) -> None:
    """A writer made (or finished) an item that waits: its card is made at once. Never fails the write."""
    try:
        reconcile(user_id)
    except Exception as e:  # noqa: BLE001
        logger.warning("inbox sync failed (%s)", type(e).__name__)


def count(user_id: str) -> Dict[str, Any]:
    """Pending cards of every kind (the cards of the write path included), after a reconcile."""
    reconcile(user_id)
    with get_engine().connect() as c:
        rows = c.execute(text(
            "SELECT k.code, count(*) AS n FROM memory_proposals p JOIN memory_proposal_kinds k ON k.id = p.kind_id "
            "JOIN memory_proposal_statuses s ON s.id = p.status_id WHERE p.user_id = :u AND s.code = 'pending' "
            "GROUP BY k.code"), {"u": user_id}).all()
    by_kind = {r.code: int(r.n) for r in rows}
    return {"total": sum(by_kind.values()), "by_kind": by_kind}


def proposal(user_id: str, proposal_id: int) -> Optional[Dict[str, Any]]:
    with get_engine().connect() as c:
        r = c.execute(text(
            "SELECT p.id, k.code AS kind, s.code AS status, p.payload, p.fact_ids, p.ref, p.created_at, p.decided_at "
            "FROM memory_proposals p JOIN memory_proposal_kinds k ON k.id = p.kind_id "
            "JOIN memory_proposal_statuses s ON s.id = p.status_id WHERE p.id = :i AND p.user_id = :u"),
            {"i": proposal_id, "u": user_id}).first()
    return dict(r._mapping) if r else None


def pending(user_id: str, kind: Optional[str] = None, limit: int = 200, offset: int = 0) -> List[Dict[str, Any]]:
    """Pending cards, oldest first. No reconcile here (call `count` or `reconcile` first)."""
    with get_engine().connect() as c:
        rows = c.execute(text(
            "SELECT p.id, k.code AS kind, p.payload, p.fact_ids, p.ref, p.created_at FROM memory_proposals p "
            "JOIN memory_proposal_kinds k ON k.id = p.kind_id JOIN memory_proposal_statuses s ON s.id = p.status_id "
            "WHERE p.user_id = :u AND s.code = 'pending' AND (CAST(:k AS text) IS NULL OR k.code = :k) "
            "ORDER BY p.id LIMIT :l OFFSET :o"), {"u": user_id, "k": kind, "l": limit, "o": offset}).all()
    return [dict(r._mapping) for r in rows]


def facts_of(user_id: str, ids: Sequence[int]) -> Dict[int, Any]:
    """What a card shows of its facts: text, category, subject, the quote and the day (from `fact_sources`, else from the old columns)."""
    if not ids:
        return {}
    with get_engine().connect() as c:
        rows = c.execute(text(
            "SELECT m.id, m.fact_text, m.category, m.related_to, m.review_status, COALESCE(p.is_self, false) AS is_self, "
            "COALESCE((SELECT s.quote FROM fact_sources s WHERE s.fact_id = m.id AND s.quote IS NOT NULL ORDER BY s.id LIMIT 1), "
            "m.source_quote) AS quote, "
            "COALESCE((SELECT max(s.message_date) FROM fact_sources s WHERE s.fact_id = m.id), m.source_message_date) AS day, "
            "COALESCE((SELECT array_agg(s.import_batch ORDER BY s.id) FROM fact_sources s WHERE s.fact_id = m.id "
            "AND s.import_batch IS NOT NULL), m.import_sources) AS projects "
            "FROM memories m LEFT JOIN people p ON p.id = m.person_id WHERE m.id = ANY(:i) AND m.user_id = :u"),
            {"i": [int(i) for i in ids], "u": user_id}).all()
    return {int(r.id): r for r in rows}


def decided(user_id: str, kind: Optional[str] = None, limit: int = 30) -> List[Dict[str, Any]]:
    """The newest decided cards (accepted or rejected), mirrored kinds and the merge cards of the write path: the ones an «undo» can still reach."""
    with get_engine().connect() as c:
        rows = c.execute(text(
            "SELECT p.id, k.code AS kind, s.code AS status, p.payload, p.fact_ids, p.ref, p.decided_at FROM memory_proposals p "
            "JOIN memory_proposal_kinds k ON k.id = p.kind_id JOIN memory_proposal_statuses s ON s.id = p.status_id "
            "WHERE p.user_id = :u AND s.code IN ('accepted', 'rejected') AND k.code = ANY(:ks) "
            "AND (CAST(:k AS text) IS NULL OR k.code = :k) ORDER BY p.decided_at DESC NULLS LAST, p.id DESC LIMIT :l"),
            {"u": user_id, "ks": [*KINDS, *WRITE_PATH_KINDS], "k": kind, "l": limit}).all()
    return [dict(r._mapping) for r in rows]


def decide_similar(user_id: str, fact_id: int, action: str) -> Optional[Dict[str, Any]]:
    """«Looks like fact N» on a pending fact: accept = it is a different thing, confirm it; reject = reject it; undo = pending again,
    with the link restored. → {changed: [ids]} or None when the fact is not a pending one of this kind (or not undoable)."""
    with get_engine().begin() as c:
        row = c.execute(text("SELECT id, review_status, similar_to, source FROM memories WHERE id = :i AND user_id = :u "
                             "AND NOT is_archived FOR UPDATE"), {"i": fact_id, "u": user_id}).first()
        if row is None:
            return None
        if action == "undo":
            link = c.execute(text("SELECT payload->>'similar_id' FROM memory_proposals WHERE user_id = :u AND ref = :r"),
                             {"u": user_id, "r": f"fact:{fact_id}"}).scalar()
            if row.review_status == "pending" or not link:
                return None
            c.execute(text("UPDATE memories SET review_status = 'pending', similar_to = CAST(:s AS bigint), updated_at = now() "
                           "WHERE id = :i"), {"s": link, "i": fact_id})
            from core.repos.pg_memory_proposals_repo import revive_replaced
            revive_replaced(c, user_id, fact_id)        # the replacement is taken back: the old fact is current again (#422, 4a)
            return {"changed": [fact_id]}
        if row.review_status != "pending" or row.similar_to is None:
            return None
        status = "confirmed" if action == "accept" else "rejected"
        c.execute(text("UPDATE memories SET review_status = :s, similar_to = CASE WHEN :s = 'confirmed' THEN NULL ELSE similar_to END, "
                       "updated_at = now() WHERE id = :i"), {"s": status, "i": fact_id})
        if status == "confirmed":
            from core.repos.pg_memory_proposals_repo import retire_replaced
            retire_replaced(c, user_id, [fact_id])
        return {"changed": [fact_id]}


def clusters_of(user_id: str, ids: Sequence[int]) -> Dict[int, Dict[str, Any]]:
    """The bare cluster rows (topic, wording) for a card whose cluster the screen of repeats cannot apply any more."""
    if not ids:
        return {}
    with get_engine().connect() as c:
        rows = c.execute(text("SELECT id, topic, canonical, status FROM memory_clusters WHERE id = ANY(:i) AND user_id = :u"),
                         {"i": [int(i) for i in ids], "u": user_id}).all()
    return {int(r.id): {"id": int(r.id), "topic": r.topic, "canonical": r.canonical, "applicable": False} for r in rows}


def decide_extracted(user_id: str, fact_id: int, action: str) -> Optional[Dict[str, Any]]:
    """A fact the bot took out of a dialogue and that waits for a check: accept = confirm (what it replaces goes to history), reject,
    undo = waiting again (what was sent to history comes back). → {changed: [ids]} or None when the fact is not in the state the action needs."""
    from core.repos.pg_memory_proposals_repo import retire_replaced, revive_replaced
    with get_engine().begin() as c:
        row = c.execute(text("SELECT review_status FROM memories WHERE id = :i AND user_id = :u AND NOT is_archived AND fact_text <> '' "
                             "FOR UPDATE"), {"i": fact_id, "u": user_id}).first()
        if row is None:
            return None
        if action == "undo":
            if row.review_status == "pending":
                return None
            c.execute(text("UPDATE memories SET review_status = 'pending', updated_at = now() WHERE id = :i"), {"i": fact_id})
            if row.review_status == "confirmed":
                revive_replaced(c, user_id, fact_id)
            return {"changed": [fact_id]}
        if row.review_status != "pending":
            return None
        status = "confirmed" if action == "accept" else "rejected"
        c.execute(text("UPDATE memories SET review_status = :s, updated_at = now() WHERE id = :i"), {"s": status, "i": fact_id})
        if status == "confirmed":
            retire_replaced(c, user_id, [fact_id])
        return {"changed": [fact_id]}
