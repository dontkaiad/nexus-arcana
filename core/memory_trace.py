"""core/memory_trace.py — трассировка вопроса к памяти в таблицу memory_trace (одна строка на вопрос).

`Tracer` — вызываемый объект `trace(step, data)`, который уже понимают `memory_search.answer` и `memory_answer.generate`.
Копит события, считает время каждого шага и в конце `finish()` пишет ОДНУ строку: исходный вопрос, разбор, кандидаты
FTS/вектора с рангами, выбор реранка, итоговые id, итог генерации / причину fallback, латентность по шагам.
Тексты фактов не пишутся — только id. Любой сбой записи молча проглатывается: трассировка не должна ломать ответ.
"""
from __future__ import annotations

import json
import logging
import time
from typing import Any, Dict, List, Optional

logger = logging.getLogger("core.memory_trace")


def _ms(delta: float) -> int:
    """Секунды → мс, в разумных пределах (часы могут быть подменены/сдвинуты — отрицательное и гигантское не пишем)."""
    return max(0, min(int(delta * 1000), 3_600_000))


def _ints(v):
    """id из Memory бывают строками ('226') — колонки bigint[] и JSON держим числами. Не число → пропускаем."""
    out = []
    for x in v or []:
        try:
            out.append(int(x))
        except (TypeError, ValueError):
            continue
    return out


class Tracer:
    def __init__(self, bot: str, user_id: str, question: str) -> None:
        self.bot, self.user_id, self.question = bot, user_id or "", (question or "").strip()
        self._t0 = self._last = time.monotonic()
        self.events: List[tuple] = []                 # (step, data, ms_since_prev)

    def __call__(self, step: str, data: Optional[dict] = None) -> None:
        now = time.monotonic()
        self.events.append((step, data or {}, _ms(now - self._last)))
        self._last = now

    def _ev(self, step: str) -> Optional[dict]:
        for s, d, _ in self.events:
            if s == step:
                return d
        return None

    def row(self, error: Optional[BaseException] = None) -> Dict[str, Any]:
        parse, legs, rrf = self._ev("parse") or {}, self._ev("legs") or {}, self._ev("rrf")
        rer, res = self._ev("rerank"), self._ev("result") or {}
        rfail = self._ev("rerank_failed")
        direct = self._ev("direct")
        gen_in, gen_out, gen_fb = self._ev("gen_input"), self._ev("gen_output"), self._ev("gen_fallback")
        vec_ids, scores = _ints(legs.get("vec")), legs.get("vec_scores") or []
        latency: Dict[str, int] = {}
        for s, _, ms in self.events:
            latency[s] = latency.get(s, 0) + ms
        gen: Optional[dict] = None
        if gen_in is not None or gen_out is not None or gen_fb is not None:
            gen = {"attempted": gen_in is not None, "ok": gen_out is not None,
                   "reason": (gen_fb or {}).get("reason"), "check": (gen_fb or {}).get("check"),
                   "used_ids": _ints((gen_out or {}).get("used_ids")), "bad_ids": _ints((gen_fb or {}).get("ids"))}
        return {
            "bot": self.bot, "user_id": self.user_id, "question": self.question,
            "subject": res.get("subject") or parse.get("subject"), "types": list(res.get("types") or parse.get("types") or []),
            "intent": parse.get("intent"), "route": res.get("route"), "kind": res.get("kind"),
            "parse": {"people": _ints(parse.get("people")), "cats": _ints(parse.get("cats")),
                      **({"direct_ids": _ints(direct.get("ids"))} if direct else {})} if parse or direct else None,
            "fts": [[i, r + 1] for r, i in enumerate(_ints(legs.get("fts")))] if legs else None,
            "vec": [[i, r + 1, round(scores[r], 3) if r < len(scores) else None] for r, i in enumerate(vec_ids)] if legs else None,
            "rrf_ids": _ints((rrf or {}).get("ids")) if rrf is not None else None,
            "rerank": ({"ran": True, "ids": _ints((rer or {}).get("ids")), "failed": (rfail or {}).get("reason")} if rer is not None or rfail
                       else {"ran": False, "ids": None, "failed": None}) if legs else None,
            "final_ids": _ints(res.get("ids")) if res else None, "gen": gen, "latency": latency,
            "total_ms": _ms(time.monotonic() - self._t0),
            "error": type(error).__name__ if error else None,
        }

    def finish(self, error: Optional[BaseException] = None) -> Optional[int]:
        """Writes the row and gives its id; None when it could not be written."""
        try:
            r = self.row(error)
            import sqlalchemy as sa
            from core.db import get_engine
            j = lambda v: None if v is None else json.dumps(v, ensure_ascii=False)       # noqa: E731
            with get_engine().begin() as c:
                return c.execute(sa.text(
                    "INSERT INTO memory_trace (bot, user_id, question, subject, types, intent, route, kind, parse, fts, vec, "
                    "rrf_ids, rerank, final_ids, gen, latency, total_ms, error) VALUES (:bot, :user_id, :question, :subject, "
                    ":types, :intent, :route, :kind, CAST(:parse AS jsonb), CAST(:fts AS jsonb), CAST(:vec AS jsonb), :rrf_ids, "
                    "CAST(:rerank AS jsonb), :final_ids, CAST(:gen AS jsonb), CAST(:latency AS jsonb), :total_ms, :error) RETURNING id"),
                    {**r, "parse": j(r["parse"]), "fts": j(r["fts"]), "vec": j(r["vec"]), "rerank": j(r["rerank"]),
                     "gen": j(r["gen"]), "latency": j(r["latency"])}).scalar_one()
        except Exception:
            logger.warning("memory_trace: запись не удалась", exc_info=True)
            return None


def mark_missed(trace_id: int, user_id: str) -> bool:
    """«Не то» under an answer: the question stays in the owner's base past the usual term."""
    import sqlalchemy as sa
    from core.db import get_engine
    from core.owner import require_owner
    with get_engine().begin() as c:
        return c.execute(sa.text("UPDATE memory_trace SET missed = true WHERE id = :i AND user_id = :u"),
                         {"i": int(trace_id), "u": require_owner(user_id)}).rowcount > 0


RETENTION_DAYS = 30


def purge_old(days: int = RETENTION_DAYS) -> int:
    """Удалить трассы старше `days` дней. → сколько строк удалено."""
    import sqlalchemy as sa
    from core.db import get_engine
    with get_engine().begin() as c:
        return c.execute(sa.text("DELETE FROM memory_trace WHERE ts < now() - make_interval(days => :d) AND NOT missed"), {"d": days}).rowcount


async def purge_old_traces() -> None:
    """Ежедневная задача планировщика: чистка memory_trace. Сбой не роняет планировщик."""
    import asyncio
    try:
        n = await asyncio.to_thread(purge_old)
        logger.info("memory_trace: удалено старше %d дней: %d", RETENTION_DAYS, n)
    except Exception:
        logger.warning("memory_trace purge failed", exc_info=True)
