"""core/memory_write.py — the one write path of Memory (ADR-0058 §9): choose a section, look for the same thing, decide.

`decide` says what a new fact is to the old ones: the same thought (no new row), the same thing with a new detail (merged
into the old fact when code sees nothing is lost or invented, else a question to the owner), a changed value or a new
fact of a `single_current` section (the old one goes to history), or a new thing. `store` runs a whole write around the
caller's own insert; the MCP and import paths call `decide` and keep their own transactions.

Only the owner's own words change a confirmed fact by themselves. A failure here never loses a write."""
from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from core import memory_secrets
from core import memory_repeats as repeats
from core import memory_taxonomy as taxonomy
from core.repos import pg_memory_proposals_repo as proposals
from core.repos import pg_memory_repeats_repo as repeats_repo
from core.repos import pg_memory_taxonomy_repo

logger = logging.getLogger("core.memory_write")

# words a merge may add on its own to join two records
_GLUE = repeats.stems("также кроме того ещё еще при этом который")
_NEGATIONS = re.compile(r"\b(?:не|ни|нет|без|нельзя|никогда)\b", re.I)
_KEEP_BOTH_KINDS = ("restriction", "important")            # an allergy or a ban never goes to history by a model's word


def load_sections() -> Dict[str, Any]:
    """The sections from the database; empty on any failure — the fact is then written without one."""
    try:
        return pg_memory_taxonomy_repo.sections()
    except Exception as e:  # noqa: BLE001
        logger.warning("memory sections unavailable (%s)", type(e).__name__)
        return {}


def merge_keeps(old: str, new: str, merged: str) -> bool:
    """Every word, number and negation of the old text is in the merged one, something new is added, nothing is invented."""
    s_old, s_new, s_merged = repeats.stems(old), repeats.stems(new), repeats.stems(merged)
    if not s_old <= s_merged or not (repeats.numbers(old) | repeats.numbers(new)) <= repeats.numbers(merged):
        return False
    if s_merged - s_old - s_new - _GLUE or not s_merged - s_old:
        return False
    n_old, n_new, n_merged = (len(_NEGATIONS.findall(x or "")) for x in (old, new, merged))
    return max(n_old, n_new) <= n_merged <= n_old + n_new


@dataclass
class Plan:
    outcome: str = "new"                       # same | detail | replace | new
    section: Any = None                        # pg_memory_taxonomy_repo.Section or None
    related_person_id: Optional[int] = None
    old_ids: List[int] = field(default_factory=list)
    old_text: str = ""
    merged: str = ""
    similar_to: Optional[int] = None
    replaces: Optional[int] = None
    ask: bool = False                          # «объединить или оставить отдельно?»
    own: bool = False                          # about the owner: the subject even without her card on the row

    @property
    def section_id(self) -> Optional[int]:
        return self.section.id if self.section else None


@dataclass
class Stored:
    outcome: str
    memory_id: Any
    fact: str
    was_updated: bool = False
    old_fact: str = ""
    merged: str = ""
    proposal_id: Optional[int] = None
    similar_to: Optional[int] = None
    ask: bool = False                          # the proposal waits for the owner


async def decide(user_id: str, fact: str, *, kind: Optional[str], person_id: Optional[int] = None,
                 cat_id: Optional[int] = None, related_to: str = "", related_person_id: Optional[int] = None,
                 category: str = "", key: str = "", cat_block: Optional[str] = None, proposed: str = "",
                 trusted: bool = True, status: str = "confirmed", embed=None, ask=None) -> Plan:
    """What to do with a fact about to be written. `kind` — self | person | cat | None (unknown subject: no section).
    `trusted` — the owner's own words (bot, app, MCP remember); `status` — what the new row would get."""
    plan = Plan(related_person_id=related_person_id, own=kind == "self")
    try:
        sections = await asyncio.to_thread(load_sections) if kind else {}
        code = taxonomy.choose(kind, fact, taxonomy.open_to(sections, kind), category=category, cat_block=cat_block,
                               proposed=proposed)
        plan.section = sections.get(code)
        unsure = not code or code.endswith(".general")     # «общее» = nobody knows yet: compare with every section
        verdict = await repeats.check(user_id, fact, person_id=person_id, cat_id=cat_id, related_to=related_to,
                                      category=category, key=key, section_id=None if unsure else plan.section_id,
                                      related_person_id=related_person_id, embed=embed, ask=ask)
        if unsure and verdict.fact_ids:                    # the old fact knows better where this belongs
            old = await asyncio.to_thread(pg_memory_taxonomy_repo.fact, user_id, verdict.fact_ids[0])
            plan.section = next((s for s in sections.values() if old and s.id == old.section_id), plan.section)
        owner = trusted and status == "confirmed"
        if verdict.kind == "same":
            plan.outcome, plan.old_ids, plan.old_text = "same", verdict.fact_ids, verdict.text
            return plan
        if verdict.kind == "detail":
            if owner and verdict.status == "confirmed" and merge_keeps(verdict.text, fact, verdict.merged):
                plan.outcome, plan.old_ids = "detail", [verdict.fact_id]
                plan.old_text, plan.merged = verdict.text, verdict.merged
                return plan
            plan.similar_to, plan.old_text, plan.merged = verdict.fact_id, verdict.text, verdict.merged
            plan.ask = trusted and bool(verdict.merged)
        elif verdict.kind == "changed" and not (plan.section and plan.section.kind in _KEEP_BOTH_KINDS):
            plan.replaces, plan.old_text = verdict.fact_id, verdict.text
        elif verdict.kind in ("close", "changed"):
            plan.similar_to = verdict.fact_id
        if not plan.replaces and plan.section and plan.section.single_current:
            current = await asyncio.to_thread(repeats_repo.current_in_section, user_id,
                                              repeats.Subject(person_id, cat_id, related_to or ""),
                                              plan.section.id, related_person_id)
            if current and current.key_name != key:
                plan.replaces, plan.old_text = current.id, current.fact_text
                plan.similar_to, plan.ask = None, False
        if plan.replaces and owner:
            plan.outcome = "replace"
    except Exception as e:  # noqa: BLE001 — a failed check never loses a write
        logger.warning("memory write path failed (%s)", type(e).__name__)
        return Plan(related_person_id=related_person_id, section=plan.section, own=plan.own)
    return plan


async def confirm_same(user_id: str, plan: Plan, *, confirm: bool = True) -> None:
    """Said again: one more mention of the old facts, and their section if they had none."""
    await repeats.touch(user_id, plan.old_ids, confirm=confirm)
    await assign(user_id, plan.old_ids, plan)


async def assign(user_id: str, ids: List[int], plan: Plan) -> None:
    if plan.section_id:
        try:
            await asyncio.to_thread(proposals.assign_section, user_id, ids, plan.section_id)
        except Exception as e:  # noqa: BLE001
            logger.warning("section assign failed (%s)", type(e).__name__)


async def reindex(user_id: str, ids: List[int]) -> None:
    """New vectors after a text changed. A failure leaves the fact without a vector: word search still finds it."""
    try:
        from core import memory_rag
        for row in await asyncio.to_thread(proposals.index_rows, user_id, ids):
            embed_text = memory_rag._embed_text(row.fact_text, row.related_to or "", row.category or "", row.person_id)
            await asyncio.wait_for(asyncio.to_thread(memory_rag.index_memory, str(row.id), embed_text), 10)
    except Exception as e:  # noqa: BLE001
        logger.warning("memory reindex failed (%s)", type(e).__name__)


async def merge(user_id: str, plan: Plan, fact: str) -> Optional[int]:
    """Put the detail into the old fact. → proposal id, or None when it could not be done (write the fact as new)."""
    try:
        old = plan.old_ids[0]
        proposal = await asyncio.to_thread(proposals.apply_detail, user_id, old, plan.old_text, plan.merged, fact)
    except Exception as e:  # noqa: BLE001
        logger.warning("memory merge failed (%s)", type(e).__name__)
        return None
    if proposal:
        await assign(user_id, plan.old_ids, plan)
        await reindex(user_id, plan.old_ids)
    return proposal


def _mark(user_id: str, memory_id: int, section_code: str) -> None:
    """The mark of a freshly written fact (#423): «only to a direct question» for money and intimate sections. It cannot fail the write: it logs the
    class of its error and goes on. The lock of a fact is never set here: only the owner's hand sets it."""
    from core import memory_marks
    try:
        memory_marks.apply(user_id, memory_id, section_code)
    except Exception as e:  # noqa: BLE001
        logger.warning("memory marks failed (%s)", type(e).__name__)


async def settle(user_id: str, memory_id: Any, plan: Plan, *, log: bool = True) -> Tuple[Optional[int], Optional[int]]:
    """After the caller wrote the row: section, links to older facts, the proposal. → (proposal id, similar_to).
    `log=False` — the caller keeps its own undo (MCP journal) and needs no proposal for a replacement."""
    if not memory_id:
        return None, None
    try:
        mid = int(memory_id)
        await asyncio.to_thread(proposals.settle, user_id, mid, section_id=plan.section_id,
                                related_person_id=plan.related_person_id, similar_to=plan.similar_to,
                                replaces=plan.replaces, retire=plan.outcome == "replace", own=plan.own)
        await asyncio.to_thread(_mark, user_id, mid, plan.section.code if plan.section else "")
        proposal = None
        if plan.outcome == "replace" and plan.replaces != mid and log:
            proposal = await asyncio.to_thread(proposals.log_replace, user_id, plan.replaces, mid)
        elif plan.ask:
            proposal = await asyncio.to_thread(proposals.ask_merge, user_id, plan.similar_to, mid, plan.merged)
        return proposal, plan.similar_to if plan.similar_to != mid else None
    except Exception as e:  # noqa: BLE001 — the fact is written; only the links are lost
        logger.warning("memory settle failed (%s)", type(e).__name__)
        return None, plan.similar_to


async def store(user_id: str, fact: str, writer: Callable[[], Awaitable[Tuple[Any, bool]]], **about) -> Stored:
    """One whole write. `writer` inserts (or updates by key) the row and returns (id, was_updated); `about` — see `decide`.
    Errors of the writer go up to the caller."""
    memory_secrets.refuse(fact)                   # before the model and the embeddings see it (#554)
    plan = await decide(user_id, fact, **about)
    if plan.outcome == "same":
        await confirm_same(user_id, plan)
        return Stored("same", str(plan.old_ids[0]), plan.old_text, was_updated=True)
    if plan.outcome == "detail":
        proposal = await merge(user_id, plan, fact)
        if proposal:
            return Stored("detail", str(plan.old_ids[0]), plan.merged, was_updated=True, old_fact=plan.old_text,
                          proposal_id=proposal)
        plan = Plan(section=plan.section, related_person_id=plan.related_person_id, similar_to=plan.old_ids[0], own=plan.own)
    memory_id, was_updated = await writer()
    proposal, similar = await settle(user_id, memory_id, plan)
    return Stored(plan.outcome, memory_id, fact, was_updated=was_updated, old_fact=plan.old_text, merged=plan.merged,
                  proposal_id=proposal, similar_to=similar, ask=plan.ask and proposal is not None)


async def answer(user_id: str, proposal_id: int, action: str) -> str:
    """A button under a message: undo | keep | merge | separate. → done | already | not_found | changed_since."""
    out = await asyncio.to_thread(proposals.decide, user_id, proposal_id, action)
    if out["reindex"]:
        await reindex(user_id, out["reindex"])
    return out["outcome"]


async def ask_repeat(user_id: str, fact_id: int, *, exclude: List[int], embed=None, ask=None) -> Optional[Dict[str, Any]]:
    """A fact written past the write path (a consolidation card, #424): is it already in Memory? → what
    `memory_proposal_ui` needs to ask «объединить или оставить отдельно», or None. Nothing is merged here."""
    try:
        row = await asyncio.to_thread(pg_memory_taxonomy_repo.fact, user_id, fact_id)
        if row is None:
            return None
        verdict = await repeats.check(user_id, row.fact_text, person_id=row.person_id, cat_id=row.cat_id,
                                      category=row.category or "", section_id=row.section_id,
                                      exclude=[fact_id, *exclude], embed=embed, ask=ask)
        if verdict.kind not in ("same", "detail") or not verdict.fact_ids:
            return None
        proposal = await asyncio.to_thread(proposals.ask_merge, user_id, verdict.fact_ids[0], fact_id,
                                           verdict.merged or verdict.text)
    except Exception as e:  # noqa: BLE001 — the fact is written; only the question is lost
        logger.warning("repeat question failed (%s)", type(e).__name__)
        return None
    return {"proposal_id": proposal, "ask_merge": True, "fact": row.fact_text, "old_fact": verdict.text,
            "similar_to": verdict.fact_ids[0]} if proposal else None


async def refile(user_id: str, fact_id: int, *, code: str = "") -> None:
    """The owner changed the type or the block of a card fact: the section follows. `code` — the section itself
    (a person's fact); empty — a cat fact, chosen from its block. Never touches cat_block."""
    try:
        sections = await asyncio.to_thread(load_sections)
        row = await asyncio.to_thread(pg_memory_taxonomy_repo.fact, user_id, fact_id)
        if not sections or row is None:
            return
        if not code:
            if not row.cat_id and row.category != "🐾 Коты":
                return
            code = taxonomy.choose(taxonomy.CAT, row.fact_text, taxonomy.open_to(sections, taxonomy.CAT),
                                   cat_block=row.cat_block)
        if code in sections:
            await asyncio.to_thread(pg_memory_taxonomy_repo.set_section, user_id, fact_id, sections[code].id)
    except Exception as e:  # noqa: BLE001 — the type or the block is already changed
        logger.warning("memory refile failed (%s)", type(e).__name__)


async def subject_of(user_id: str, *, person_id: Optional[int], cat_id: Optional[int], category: str) -> str:
    """self | person | cat of a stored fact: which topics it may be filed under."""
    if cat_id or (category == "🐾 Коты" and not person_id):
        if not cat_id:
            return taxonomy.SELF                       # «про котов вообще» is the owner's
        return taxonomy.CAT
    if person_id and person_id != await asyncio.to_thread(pg_memory_taxonomy_repo.self_person_id, user_id):
        return taxonomy.PERSON
    return taxonomy.SELF


async def set_section(user_id: str, fact_id: int, code: str) -> str:
    """The owner picks the section on the screen. → ok | not_found | bad_section."""
    sections = await asyncio.to_thread(load_sections)
    row = await asyncio.to_thread(pg_memory_taxonomy_repo.fact, user_id, fact_id)
    if row is None:
        return "not_found"
    subject = await subject_of(user_id, person_id=row.person_id, cat_id=row.cat_id, category=row.category)
    if code not in taxonomy.open_to(sections, subject):
        return "bad_section"
    await asyncio.to_thread(pg_memory_taxonomy_repo.set_section, user_id, fact_id, sections[code].id)
    return "ok"
