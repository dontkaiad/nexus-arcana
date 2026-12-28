"""core/memory_inbox.py — the screen «На решении»: cards of everything that waits for the owner and one way to decide them (#422).

The cards are `memory_proposals` rows (`core/repos/pg_memory_inbox_repo.py`); a decision goes to the flow that owns the item (import review,
cleanup card, agent's guess, «looks like», cluster, merge) and the cards follow. No model is called here; embeddings of new facts are
built after a decision, a failure leaves the fact without a vector. Texts of facts are never logged.

Uniform actions: `accept`, `reject`, `reject_facts` (cleanup only), `undo`. What each kind offers is `ACTIONS`."""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict, List, Optional, Tuple

from core.atelier import CardError
from core import memory_write
from core.people import owner_fact
from core.rag import _embed
from core.repos import pg_memory_cleanup_repo as cleanup
from core.repos import pg_memory_import_repo as imports
from core.repos import pg_memory_inbox_repo as inbox
from core.repos import pg_memory_proposals_repo as proposals
from core.repos import pg_memory_repeats_repo as repeats

logger = logging.getLogger("core.memory_inbox")

# what a card of a kind offers while it waits / after it was decided
ACTIONS: Dict[str, Dict[str, Tuple[str, ...]]] = {
    "import":    {"pending": ("accept", "reject"), "decided": ("undo",)},
    "inference": {"pending": ("accept", "reject"), "decided": ()},
    "similar":   {"pending": ("accept", "reject"), "decided": ("undo",)},
    "extracted": {"pending": ("accept", "reject"), "decided": ("undo",)},
    "cleanup":   {"pending": ("accept", "reject", "reject_facts"), "decided": ("undo",)},
    "repeat":    {"pending": ("accept", "reject"), "decided": ("undo",)},
    "merge":     {"pending": ("accept", "reject"), "decided": ("undo",)},
}


class Refused(Exception):
    """`code`: not_found | bad_action | already | changed_since | outdated | empty_text | no_such_person."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


sync_after_write = inbox.sync                                       # writers call it after their transaction


# ── cards ────────────────────────────────────────────────────────────────────

def offered(kind: str, status: str) -> Tuple[str, ...]:
    """The buttons of a card in a status. A merge that was kept apart cannot be taken back: only an accepted one has an undo."""
    if status == "pending":
        return ACTIONS.get(kind, {}).get("pending", ())
    if kind == "merge" and status != "accepted":
        return ()
    return ACTIONS.get(kind, {}).get("decided", ())


def _fact(r: Any) -> Dict[str, Any]:
    return {"id": int(r.id), "text": r.fact_text, "category": r.category, "about": "я" if r.is_self else (r.related_to or ""),
            "quote": r.quote, "date": r.day.isoformat() if r.day else None, "projects": list(r.projects or [])}


def _card(p: Dict[str, Any], status: str, facts: Dict[int, Any], rich: Dict[str, Dict[int, Any]]) -> Dict[str, Any]:
    kind, data = p["kind"], p["payload"] or {}
    card: Dict[str, Any] = {"id": p["id"], "kind": kind, "status": status, "actions": list(offered(kind, status)),
                            "created_at": p["created_at"].isoformat() if p.get("created_at") else None}
    if kind in ("import", "inference", "similar", "extracted"):
        f = facts.get(int(data.get("fact_id", 0)))
        card["fact"] = _fact(f) if f is not None else None
        sim = facts.get(int(data.get("similar_id") or 0))
        card["similar"] = {"id": int(sim.id), "text": sim.fact_text} if sim is not None else None
        if kind == "import":
            card["projects"] = list(data.get("projects") or [])
    elif kind == "cleanup":
        card["card"] = rich["cleanup"].get(int(data.get("group_id", 0)))
    elif kind == "repeat":
        card["cluster"] = rich["repeat"].get(int(data.get("cluster_id", 0)))
    elif kind == "merge":
        card["old"] = {"id": data.get("old_id"), "text": data.get("old_text")}
        card["new"] = {"id": data.get("new_id"), "text": data.get("new_text")}
        card["merged"] = data.get("merged")
    return card


def cards(user_id: str, *, kind: Optional[str] = None, status: str = "pending", limit: int = 100, offset: int = 0) -> Dict[str, Any]:
    """The cards of one status (`pending`, or `decided`: the newest decided ones, for undo) and the counts of the open ones."""
    counts = inbox.count(user_id)                                   # reconciles first
    rows = inbox.pending(user_id, kind, limit, offset) if status == "pending" else inbox.decided(user_id, kind, limit)
    ids = [i for p in rows for i in (p["fact_ids"] or [])]
    ids += [int((p["payload"] or {}).get("similar_id") or 0) for p in rows]
    facts = inbox.facts_of(user_id, [i for i in ids if i])
    rich = {"cleanup": {}, "repeat": {}}
    if any(p["kind"] == "cleanup" for p in rows):
        rich["cleanup"] = {g["id"]: g for g in cleanup.live(user_id)}
    if any(p["kind"] == "repeat" for p in rows):
        wanted = [int((p["payload"] or {}).get("cluster_id", 0)) for p in rows if p["kind"] == "repeat"]
        rich["repeat"] = {**inbox.clusters_of(user_id, wanted), **{g["id"]: {**g, "applicable": True} for g in repeats.live(user_id)}}
    return {"counts": counts, "cards": [_card(p, p.get("status", status), facts, rich) for p in rows]}


# ── decisions ────────────────────────────────────────────────────────────────

async def _embed_and_store(user_id: str, pairs: List[Tuple[int, str]]) -> None:
    if not pairs:
        return
    vectors = await asyncio.to_thread(_embed, [t for _, t in pairs], input_type="document")  # empty: the facts stay without a vector
    for (fact_id, _), vector in zip(pairs, vectors or []):
        await asyncio.to_thread(cleanup.set_vector, user_id, fact_id, vector)


def accept_cleanup(user_id: str, group_id: int, *, text: Optional[str] = None, person_id: Optional[int] = None,
                   choice: Optional[int] = None) -> Tuple[int, List[Tuple[int, str]], List[int]]:
    """Accepts a cleanup card. → (result fact id, [(fact id, text to embed)], ids of the facts to ask «repeat?» about)."""
    result, to_embed = cleanup.accept(user_id, group_id, summary=text, person_id=person_id, choice=choice)
    pairs = to_embed if isinstance(to_embed, list) else [(result, to_embed)] if to_embed else []
    ask = [result] if isinstance(to_embed, list) and any(i == result for i, _ in pairs) else []
    return result, pairs, ask


def _decide_cluster(user_id: str, cluster_id: int, action: str) -> Tuple[int, List[Tuple[int, str]]]:
    result = {"accept": repeats.accept, "reject": repeats.reject, "undo": repeats.undo}[action](user_id, cluster_id)
    return result["changed"], [(r["id"], owner_fact(r["fact"], r["related_to"], r["person_id"])) for r in result["reindex"]]


async def decide(user_id: str, proposal_id: int, action: str, *, text: Optional[str] = None, person_id: Optional[int] = None,
                 choice: Optional[int] = None) -> Dict[str, Any]:
    """Decides one card. Raises `Refused`. → {outcome: done, kind, ask: [fact ids to check for a repeat], counts}."""
    card = await asyncio.to_thread(inbox.proposal, user_id, proposal_id)
    if card is None:
        raise Refused("not_found")
    kind, data, status = card["kind"], card["payload"] or {}, card["status"]
    allowed = offered(kind, status)
    if action not in allowed:
        raise Refused("already" if status != "pending" else "bad_action")
    ask: List[int] = []
    try:
        if kind == "import":
            ids = [int(data["fact_id"])]
            done = await asyncio.to_thread(imports.review, user_id, {"accept": "approve", "reject": "reject", "undo": "reset"}[action], ids=ids)
            if not done:
                raise Refused("changed_since")
        elif kind == "inference":
            from core import mcp_memory
            res = await mcp_memory.decide_observation(user_id, int(data["fact_id"]), "confirmed" if action == "accept" else "rejected")
            if res["outcome"] not in ("confirmed", "rejected"):
                raise Refused("changed_since")
        elif kind == "similar":
            res = await asyncio.to_thread(inbox.decide_similar, user_id, int(data["fact_id"]), action)
            if res is None:
                raise Refused("changed_since")
        elif kind == "extracted":
            res = await asyncio.to_thread(inbox.decide_extracted, user_id, int(data["fact_id"]), action)
            if res is None:
                raise Refused("changed_since")
            if action == "accept":
                await memory_write.reindex(user_id, res["changed"])         # a confirmed fact is found by search: its vector
        elif kind == "cleanup":
            gid = int(data["group_id"])
            if action == "accept":
                _, pairs, ask = await asyncio.to_thread(accept_cleanup, user_id, gid, text=text, person_id=person_id, choice=choice)
                await _embed_and_store(user_id, pairs)
            else:
                await asyncio.to_thread({"reject": cleanup.reject, "reject_facts": cleanup.reject_facts, "undo": cleanup.undo}[action],
                                        user_id, gid)
        elif kind == "repeat":
            _, pairs = await asyncio.to_thread(_decide_cluster, user_id, int(data["cluster_id"]), action)
            await _embed_and_store(user_id, pairs)
        elif kind == "merge":
            res = await asyncio.to_thread(proposals.decide, user_id, proposal_id,
                                          {"accept": "merge", "reject": "separate", "undo": "undo"}[action])
            if res["outcome"] != "done":
                raise Refused("changed_since" if res["outcome"] == "changed_since" else "already")
            await memory_write.reindex(user_id, res["reindex"])
    except cleanup.Outdated:
        raise Refused("outdated")
    except repeats.Outdated:
        raise Refused("outdated")
    except LookupError as e:
        raise Refused(str(e) if str(e) in ("no_such_person",) else "not_found")
    except CardError as e:                                   # its words are for the screen
        raise Refused(str(e))
    except ValueError as e:
        raise Refused(str(e) if str(e) == "empty_text" else "bad_action")
    counts = await asyncio.to_thread(inbox.count, user_id)                 # the cards follow the items
    return {"outcome": "done", "kind": kind, "ask": ask, "counts": counts}
