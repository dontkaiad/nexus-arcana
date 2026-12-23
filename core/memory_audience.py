"""core/memory_audience.py — who may see a fact: owner, agents, sitter (#423, ADR-0058 section 4).

An audience is a rank: owner (1) < agents (2) < sitter (3). A fact of audience rank N is seen by a reader of rank <= N, so a `sitter` fact is seen by
everyone, an `agents` fact by agents and the owner, an `owner` fact by the owner alone. **No audience means the owner only** (a closed default).

Until the old columns go (step 7) the old rules stay the ground truth for the existing readers, and the audience of a fact is DERIVED from them:
  agents  = the fact passes the scope of the kai-mcp token (`core/memory_mcp_scope.py`) — the very SQL the reader runs;
  sitter  = it passes that scope AND `core/cat_blocks.sitter_sql` (profile / care / relations, health only «critical»);
  owner   = everything else, and everything the closing rules below name.
So the transfer changes nobody's rights: it writes down what the readers see today.

Two reading modes of a reader (`MEMORY_AUDIENCE_STRICT`, default off):
  legacy (default) — a fact with no audience is decided by the old rule exactly as before; an audience that is set can only NARROW (the owner closed it);
  strict — a reader sees a fact only when its audience is open to the reader's rank; no audience = owner only.
After `scripts/memory_audience_move.py` has run and its check says «совпало» the two modes give the same answer; strict is the target (step 7).

The mechanism that closes intimate topics and traumas from agents is `CLOSED_FROM_AGENTS` below. It is EMPTY: the owner decides what goes in."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

OWNER, AGENTS, SITTER = "owner", "agents", "sitter"
CODES = (OWNER, AGENTS, SITTER)


@dataclass(frozen=True)
class ClosedRules:
    """What is closed from agents and sitters even when the old rules would open it. All three empty = nothing extra is closed.
    sections: «topic.section» codes; topics: topic codes (all their sections); words: regexps (case-insensitive) over the fact text."""
    sections: frozenset = frozenset()
    topics: frozenset = frozenset()
    words: Tuple[str, ...] = ()

    @property
    def empty(self) -> bool:
        return not (self.sections or self.topics or self.words)

    def closes(self, section_code: Optional[str], fact: str) -> bool:
        code = (section_code or "").strip().lower()
        if code and (code in self.sections or code.split(".", 1)[0] in self.topics):
            return True
        return any(re.search(w, fact or "", re.I) for w in self.words)


CLOSED_FROM_AGENTS = ClosedRules()


def strict() -> bool:
    from core.config import config
    return bool(getattr(config, "memory_audience_strict", False))


def consumer_of(setting: str) -> str:
    """The audience a token reads as: the named one, `agents` when empty or unknown (never wider than named)."""
    return (setting or "").strip().lower() if (setting or "").strip().lower() in CODES else AGENTS


def reader_sql(consumer: str, alias: str = "memories", *, strict_mode: Optional[bool] = None) -> str:
    """` AND …` for the WHERE of a query that serves a reader of this audience; empty for the owner. `alias` is the table name or alias."""
    if consumer == OWNER:
        return ""
    a = alias + "." if alias else ""
    open_ = (f"{a}audience_id IN (SELECT id FROM memory_audiences WHERE rank >= "
             f"(SELECT rank FROM memory_audiences WHERE code = '{consumer}'))")
    use_strict = strict() if strict_mode is None else strict_mode
    return f" AND ({open_})" if use_strict else f" AND ({a}audience_id IS NULL OR {open_})"


# ── what a fact's audience is, from the old rules ────────────────────────────

def _scope(user_id: str):
    from core.config import config
    from core.memory_mcp_scope import TrustedScope
    return TrustedScope.from_setting(config.mcp_memory_read_topics)


def _case(user_id: str, params: dict, closed_sql: str) -> str:
    """CASE … END giving the audience code of a row of `memories`, from the rules the readers run today."""
    from core import cat_blocks
    agents = "TRUE " + _scope(user_id).sql(params, user_id, with_audience=False)
    return (f"CASE WHEN {closed_sql} THEN 'owner' WHEN ({agents}) AND {cat_blocks.sitter_sql(with_audience=False)} THEN 'sitter' "
            f"WHEN ({agents}) THEN 'agents' ELSE 'owner' END")


def _closed_sql(params: dict) -> str:
    """The closing rules as SQL over `memories` (sections come from `memory_sections`); `false` while the list is empty."""
    r = CLOSED_FROM_AGENTS
    if r.empty:
        return "false"
    params["ca_sections"] = sorted(r.sections)
    params["ca_topics"] = sorted(r.topics)
    params["ca_words"] = list(r.words)
    return ("(memories.section_id IN (SELECT s.id FROM memory_sections s JOIN memory_topics t ON t.id = s.topic_id WHERE "
            "t.code || '.' || s.code = ANY(CAST(:ca_sections AS text[])) OR t.code = ANY(CAST(:ca_topics AS text[]))) "
            "OR EXISTS (SELECT 1 FROM unnest(CAST(:ca_words AS text[])) w WHERE memories.fact_text ~* w))")


def _targets(ids: Optional[Sequence[int]], params: dict) -> str:
    if ids is None:
        return ""
    params["ids"] = [int(i) for i in ids]
    return " AND memories.id = ANY(:ids)"


def plan(c, user_id: str, ids: Optional[Sequence[int]] = None) -> Dict[str, List[int]]:
    """The audience each fact WITHOUT one would get: {code: [ids]}; reads only."""
    from sqlalchemy import text
    params: dict = {"u": user_id}
    case = _case(user_id, params, _closed_sql(params))
    rows = c.execute(text(f"SELECT memories.id, {case} AS a FROM memories WHERE memories.user_id = :u "
                          f"AND memories.audience_id IS NULL{_targets(ids, params)} ORDER BY memories.id"), params)
    out: Dict[str, List[int]] = {k: [] for k in CODES}
    for r in rows:
        out[r.a].append(int(r.id))
    return out


def write(c, user_id: str, groups: Dict[str, List[int]]) -> int:
    """Writes the audiences of `plan`; only rows still without one. → rows written."""
    from sqlalchemy import text
    n = 0
    for code, ids in groups.items():
        if ids:
            n += c.execute(text("UPDATE memories SET audience_id = (SELECT id FROM memory_audiences WHERE code = :c) "
                                "WHERE user_id = :u AND id = ANY(:i) AND audience_id IS NULL"), {"c": code, "u": user_id, "i": ids}).rowcount
    return n


def assign(user_id: str, ids: Iterable[int]) -> int:
    """A fact has just been written: its audience. Never raises. → rows written."""
    import logging

    from core.db import get_engine
    ids = [int(i) for i in ids]
    if not ids:
        return 0
    try:
        with get_engine().begin() as c:
            return write(c, user_id, plan(c, user_id, ids))
    except Exception as e:  # noqa: BLE001
        logging.getLogger("core.memory_audience").warning("audience assign failed (%s)", type(e).__name__)
        return 0


def set_one(user_id: str, fact_id: int, code: str) -> bool:
    """The owner's hand: `owner` closes the fact, `agents` / `sitter` open it. → False when there is no such fact or code."""
    from core.repos import pg_memory_marks_repo
    return code in CODES and pg_memory_marks_repo.set_marks(user_id, fact_id, audience=code) is not None
