"""core/repos/pg_mcp_memory_repo.py — запись факта в Память через MCP и её отмена (ADR-0049).

Одна транзакция на запись: строка `memories` + строка журнала `mcp_memory_writes`. Общий upsert (`PgMemoryRepo.upsert`) открывает
своё соединение и не знает про журнал, поэтому у MCP-пути своя маленькая запись с теми же колонками и тем же сбросом вектора.
Журнал — единственное место, где видно, что факт записал агент (у обновлённой строки `source` перезаписан) и каким он был до этого.
Тексты фактов нигде не логируются: исключения наверх идут как есть, а логирует их вызывающий — только по типу.
"""
from __future__ import annotations

import json
from typing import Any, Dict, Optional

from sqlalchemy import func, text

from core import memory_secrets
from core.db import get_engine
from core.repos import pg_memory_proposals_repo, pg_memory_repeats_repo
from core.repos.memories_table import memories

SOURCE = "mcp"
OBSERVATION_SOURCE = "mcp_observation"      # факт, который агент ВЫВЕЛ сам (ADR-0050): всегда pending, пока владелица не ответит
UNDO_DAYS = 7
# what only a person changes after a write; the journal keeps them as the write left them, under prev["_after"] (#495)
_HERS = ("review_status", "category", "related_to", "is_current", "person_id", "cat_id", "cat_block", "key_name")
# Колонки строки, которые обновление перезаписывает: их снимок хранится в журнале и возвращается при отмене.
_PREV_COLS = ("fact_text", "category", "scope", "source", "related_to", "is_current", "review_status",
              "person_id", "cat_id", "cat_block", "key_name")


def write_fact(*, user_id: str, fact: str, key: str, category: str, related_to: str, person_id: Optional[int],
               cat_id: Optional[int], cat_block: Optional[str], status: str) -> Dict[str, Any]:
    """Новый факт или обновление строки с тем же ключом (не архивной) + строка журнала, одной транзакцией.
    Статус уже подтверждённой строки не понижается (владелица подтвердила этот факт раньше).
    → {memory_id, write_id, updated, status}."""
    memory_secrets.refuse(fact)
    with get_engine().begin() as c:
        row = c.execute(text(
            "SELECT id, fact_text, category, scope, source, related_to, is_current, review_status, person_id, cat_id, cat_block, key_name "
            "FROM memories WHERE key_name = :k AND user_id = :u AND NOT is_archived ORDER BY created_at DESC, id DESC "
            "LIMIT 1 FOR UPDATE"), {"k": key, "u": user_id}).first()
        if row:
            prev = {col: getattr(row, col) for col in _PREV_COLS}
            final = row.review_status if row.review_status == "confirmed" else status
            values: Dict[str, Any] = dict(
                fact_text=fact, category=category, scope="global", source=SOURCE, related_to=related_to or "",
                is_current=True, review_status=final, updated_at=text("now()"))
            if person_id is not None:
                values["person_id"] = person_id
            if cat_id is not None:
                values["cat_id"] = cat_id
            if cat_block is not None:                 # блок, который уже поставлен (в том числе владелицей), не перетираем
                values["cat_block"] = func.coalesce(memories.c.cat_block, cat_block)
            c.execute(memories.update().where(memories.c.id == row.id).values(**values))
            c.execute(text("UPDATE memories SET embedding = NULL WHERE id = :i"), {"i": row.id})
            memory_id, op_name = int(row.id), "updated"
        else:
            final, prev = status, None
            memory_id = int(c.execute(memories.insert().values(
                fact_text=fact, key_name=key, category=category, scope="global", source=SOURCE, related_to=related_to or "",
                is_current=True, is_archived=False, user_id=user_id, person_id=person_id, cat_id=cat_id, cat_block=cat_block,
                review_status=status).returning(memories.c.id)).scalar_one())
            op_name = "created"
        if prev is not None:
            prev = _left_as(c, user_id, memory_id, prev)
        write_id = int(c.execute(text(
            "INSERT INTO mcp_memory_writes (user_id, memory_id, op, fact_after, prev) "
            "VALUES (:u, :m, :o, :f, CAST(:p AS jsonb)) RETURNING id"),
            {"u": user_id, "m": memory_id, "o": op_name, "f": fact,
             "p": json.dumps(prev, ensure_ascii=False) if prev is not None else None}).scalar_one())
    return {"memory_id": memory_id, "write_id": write_id, "updated": op_name == "updated", "status": final}


def touch_write(user_id: str, memory_id: int, *, confirm: bool) -> Dict[str, Any]:
    """The same thought is already in Memory (ADR-0056): one more mention of that row and a journal record, so that undo
    works as for any write. → {memory_id, write_id, updated, status}."""
    with get_engine().begin() as c:
        row = c.execute(text(f"SELECT {', '.join(_PREV_COLS)} FROM memories WHERE id = :i AND user_id = :u FOR UPDATE"),
                        {"i": memory_id, "u": user_id}).first()
        prev = {col: getattr(row, col) for col in _PREV_COLS}
        pg_memory_repeats_repo.touch_in(c, user_id, [memory_id], confirm=confirm)
        status = c.execute(text("SELECT review_status FROM memories WHERE id = :i"), {"i": memory_id}).scalar_one()
        write_id = int(c.execute(text(
            "INSERT INTO mcp_memory_writes (user_id, memory_id, op, fact_after, prev) "
            "VALUES (:u, :m, 'updated', :f, CAST(:p AS jsonb)) RETURNING id"),
            {"u": user_id, "m": memory_id, "f": row.fact_text, "p": json.dumps(_left_as(c, user_id, memory_id, prev), ensure_ascii=False)}).scalar_one())
    return {"memory_id": int(memory_id), "write_id": write_id, "updated": True, "status": status}


def merge_write(user_id: str, memory_id: int, old_text: str, merged: str) -> Optional[Dict[str, Any]]:
    """One more detail into the fact (ADR-0058 §9) with a journal record. None — the fact changed since it was read."""
    memory_secrets.refuse(merged)
    with get_engine().begin() as c:
        row = c.execute(text(
            f"SELECT id, mention_count, last_mention_date, is_archived, {', '.join(_PREV_COLS)} FROM memories "
            "WHERE id = :i AND user_id = :u FOR UPDATE"), {"i": memory_id, "u": user_id}).first()
        if row is None or row.is_archived or row.fact_text != old_text:
            return None
        prev = {col: getattr(row, col) for col in _PREV_COLS}
        pg_memory_proposals_repo.rewrite(c, user_id, row, merged)
        write_id = int(c.execute(text(
            "INSERT INTO mcp_memory_writes (user_id, memory_id, op, fact_after, prev) "
            "VALUES (:u, :m, 'updated', :f, CAST(:p AS jsonb)) RETURNING id"),
            {"u": user_id, "m": memory_id, "f": merged, "p": json.dumps(_left_as(c, user_id, memory_id, prev), ensure_ascii=False)}).scalar_one())
    return {"memory_id": int(memory_id), "write_id": write_id, "updated": True, "status": row.review_status}


def undo_write(user_id: str, write_id: int) -> Dict[str, Any]:
    """Отмена записи журнала ЭТОЙ владелицы. outcome: undone | already_undone | not_found | expired | changed_since.
    Новый факт архивируется, обновлённый возвращается к снимку. Строка, текст которой с тех пор менялся, не трогается."""
    with get_engine().begin() as c:
        w = c.execute(text(
            "SELECT id, memory_id, op, fact_after, prev, undone_at, created_at < now() - make_interval(days => :d) AS old "
            "FROM mcp_memory_writes WHERE id = :w AND user_id = :u FOR UPDATE"),
            {"w": write_id, "u": user_id, "d": UNDO_DAYS}).first()
        if not w:
            return {"outcome": "not_found"}
        base = {"memory_id": int(w.memory_id), "op": w.op}
        if w.undone_at is not None:
            return {"outcome": "already_undone", **base}
        if w.old:
            return {"outcome": "expired", **base}
        m = c.execute(text("SELECT fact_text, is_archived FROM memories WHERE id = :i AND user_id = :u FOR UPDATE"),
                      {"i": w.memory_id, "u": user_id}).first()
        if not m:
            return {"outcome": "not_found"}
        if w.op == "created":
            if pg_memory_proposals_repo.merged_away(c, user_id, w.memory_id):     # its words are in another fact now: «taken back» would be untrue
                return {"outcome": "changed_since", **base}
            if not m.is_archived:
                if m.fact_text != w.fact_after:
                    return {"outcome": "changed_since", **base}
                pg_memory_proposals_repo.revive_replaced(c, user_id, w.memory_id)
                pg_memory_proposals_repo.release_lock(c, user_id, [w.memory_id], link_gone_only=False)      # the replacement is taken back (#423)
                c.execute(text("UPDATE memories SET is_archived = true, updated_at = now() WHERE id = :i"), {"i": w.memory_id})
            restored = None
        else:
            prev = w.prev or {}
            if m.fact_text != w.fact_after or _decided_since(c, user_id, w.memory_id, prev):
                return {"outcome": "changed_since", **base}
            if prev.get("review_status") != "confirmed":      # the write confirmed it and retired the older fact
                pg_memory_proposals_repo.revive_replaced(c, user_id, w.memory_id)
            c.execute(memories.update().where(memories.c.id == w.memory_id, memories.c.user_id == user_id).values(
                **{col: prev.get(col) for col in _PREV_COLS if col in prev}, updated_at=text("now()")))
            c.execute(text("UPDATE memories SET embedding = NULL WHERE id = :i"), {"i": w.memory_id})
            pg_memory_proposals_repo.release_lock(c, user_id, [w.memory_id])                 # the link as it was: so is the lock it brought (#423)
            restored = {"fact": prev.get("fact_text") or "", "related_to": prev.get("related_to") or "",
                        "category": prev.get("category") or "", "person_id": prev.get("person_id")}
        c.execute(text("UPDATE mcp_memory_writes SET undone_at = now() WHERE id = :w"), {"w": write_id})
    return {"outcome": "undone", "restored": restored, **base}


def _left_as(c, user_id: str, memory_id: int, prev: Dict[str, Any]) -> Dict[str, Any]:
    """prev with the row as this write leaves it, so that the undo can tell her later change from the write's own."""
    row = c.execute(text(f"SELECT {', '.join(_HERS)} FROM memories WHERE id = :i AND user_id = :u"),
                    {"i": memory_id, "u": user_id}).first()
    return {**prev, "_after": dict(row._mapping)}


def _decided_since(c, user_id: str, memory_id: int, prev: Dict[str, Any]) -> bool:
    """Did she change the row after the write: a yes or no to a waiting fact, «неактуально», its category or whom it is about."""
    after = prev.get("_after")
    if not after:                       # a row from before the column snapshot: the text check alone, as it was
        return False
    now = c.execute(text(f"SELECT {', '.join(_HERS)} FROM memories WHERE id = :i AND user_id = :u"),
                    {"i": memory_id, "u": user_id}).first()
    return any(getattr(now, col) != after[col] for col in _HERS)


def journal(user_id: str, before_id: Optional[int], limit: int) -> list:
    """The owner's journal rows, newest first, with the fact as it is now (the feed of assistants' changes, #495)."""
    with get_engine().connect() as c:
        rows = c.execute(text(
            "SELECT w.id, w.op, w.fact_after, w.prev->>'fact_text' AS fact_before, w.created_at, w.undone_at, "
            "m.fact_text, m.is_archived, (SELECT n.fact_after FROM mcp_memory_writes n WHERE n.user_id = w.user_id "
            "AND n.memory_id = w.memory_id AND n.undone_at IS NULL ORDER BY n.id DESC LIMIT 1) AS fact_latest "
            "FROM mcp_memory_writes w "
            "LEFT JOIN memories m ON m.id = w.memory_id AND m.user_id = w.user_id "
            "WHERE w.user_id = :u AND w.id < :b ORDER BY w.id DESC LIMIT :n"),
            {"u": user_id, "b": before_id or 2 ** 62, "n": limit}).fetchall()
    return [dict(r._mapping) for r in rows]


def review_status(user_id: str, memory_id: int) -> str:
    with get_engine().connect() as c:
        return c.execute(text("SELECT review_status FROM memories WHERE id = :i AND user_id = :u"),
                         {"i": memory_id, "u": user_id}).scalar() or ""


# ── наблюдения (ADR-0050) ────────────────────────────────────────────────────

def propose_fact(*, user_id: str, fact: str, key: str, category: str, related_to: str, person_id: int) -> Dict[str, Any]:
    """Новый pending-факт о владелице, если ключа ещё нет. Есть (не архивный) — ничего не пишем: rejected → already_rejected,
    pending → already_pending, confirmed → already_known. Проверка и вставка под одной advisory-блокировкой (владелица, ключ):
    два параллельных предложения не пройдут оба. Журнала и undo нет: решает ответ владелицы.
    → {outcome: created | already_rejected | already_pending | already_known, memory_id}."""
    memory_secrets.refuse(fact)
    with get_engine().begin() as c:
        c.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"mcp_obs:{user_id}:{key}"})
        row = c.execute(text(
            "SELECT id, review_status FROM memories WHERE key_name = :k AND user_id = :u AND NOT is_archived "
            "ORDER BY created_at DESC, id DESC LIMIT 1"), {"k": key, "u": user_id}).first()
        if row:
            outcome = {"rejected": "already_rejected", "pending": "already_pending"}.get(row.review_status, "already_known")
            return {"outcome": outcome, "memory_id": int(row.id)}
        memory_id = int(c.execute(memories.insert().values(
            fact_text=fact, key_name=key, category=category, scope="global", source=OBSERVATION_SOURCE, related_to=related_to or "",
            is_current=True, is_archived=False, user_id=user_id, person_id=person_id, review_status="pending",
        ).returning(memories.c.id)).scalar_one())
    from core.repos import pg_memory_inbox_repo
    pg_memory_inbox_repo.sync(user_id)                # the card of the guess (#422)
    return {"outcome": "created", "memory_id": memory_id}


def decide_observation(user_id: str, memory_id: int, decision: str) -> Dict[str, Any]:
    """Ответ владелицы на наблюдение: pending → confirmed | rejected, одним условным UPDATE (только source = mcp_observation
    и только pending этой владелицы). Уже решённое не трогается: → already_confirmed | already_rejected. Нет строки → not_found.
    → {outcome, row?}: `row` (текст для индекса) только при confirmed."""
    st = "confirmed" if decision == "confirmed" else "rejected"
    with get_engine().begin() as c:
        hit = c.execute(text(
            "UPDATE memories SET review_status = :st, updated_at = now(), "
            "embedding = CASE WHEN :st = 'rejected' THEN NULL ELSE embedding END "
            "WHERE id = :i AND user_id = :u AND source = :s AND review_status = 'pending' AND NOT is_archived "
            "RETURNING fact_text, related_to, category, person_id"),
            {"st": st, "i": memory_id, "u": user_id, "s": OBSERVATION_SOURCE}).first()
        if hit:
            if st == "confirmed":
                pg_memory_proposals_repo.retire_replaced(c, user_id, [memory_id])
            return {"outcome": st, "row": {"fact": hit.fact_text, "related_to": hit.related_to or "", "category": hit.category or "",
                                           "person_id": hit.person_id} if st == "confirmed" else None}
        cur = c.execute(text("SELECT review_status FROM memories WHERE id = :i AND user_id = :u AND NOT is_archived"),
                        {"i": memory_id, "u": user_id}).first()
    if cur and cur.review_status in ("confirmed", "rejected"):
        return {"outcome": f"already_{cur.review_status}", "row": None}
    return {"outcome": "not_found", "row": None}
