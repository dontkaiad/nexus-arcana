"""core/mcp_memory.py — запись факта в Память из MCP и её отмена (ADR-0049). Без LLM: текст уже понял агент.

Что тут: проверка полей, выбор «о ком» (я / один человек / один кот; тёзки и неизвестное имя ничего не пишут), категория
из открытых тем ADR-0048, статус (здоровье другого человека — pending), ключ из кода, запись в одной транзакции с журналом
(`core/repos/pg_mcp_memory_repo.py`), отмена и тексты уведомлений. Маршруты (miniapp/backend/routes/mcp_memory_write.py) и
кнопка «Отменить» в боте зовут одни и те же `remember` и `undo_write`.

Тексты фактов не пишутся ни в журнал, ни в алерты: исключения наверх идут как есть, логирует вызывающий — только тип.
"""
from __future__ import annotations

import asyncio
import html
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from core import memory_secrets
from core import memory_domains
from core.bot_notify import BatchedNote
from core.memory_reserved import ordinary_category
from core.memory_mcp_scope import (PEOPLE_CATEGORY, SENSITIVE_RX_PY, TopicScope, TrustedScope, is_client_data,
                                    names_others_health)
from core.people import RELATIONS, fact_hash, guess_fact_type, related_to_str

FACT_MAX = 300
ABOUT_MAX = 80
CATS_CATEGORY = "🐾 Коты"
PRACTICE_CATEGORY = "🔮 Практика"
DEFAULT_SELF_CATEGORY = "🛒 Предпочтения"
REMEMBER_LIMIT_PER_DAY = 50
UNDO_LIMIT_PER_DAY = 50
UNDO_CALLBACK = "mcp_mem_undo:"
OBS_CALLBACK = "mcp_obs:"                  # mcp_obs:y:<id> | mcp_obs:n:<id> (ADR-0050)
PROPOSE_LIMIT_PER_DAY = 10

_CTRL = re.compile(r"[\x00-\x1f\x7f\u2028\u2029]")
_SENSITIVE = re.compile(SENSITIVE_RX_PY, re.I)


class McpMemoryError(Exception):
    """Отказ с честной причиной: status, короткий код, сообщение и необязательные кандидаты (тёзки)."""

    def __init__(self, status: int, code: str, message: str, candidates: Optional[List[dict]] = None) -> None:
        super().__init__(message)
        self.status, self.code, self.message, self.candidates = status, code, message, candidates

    def detail(self) -> dict:
        d: Dict[str, Any] = {"code": self.code, "message": self.message}
        if self.candidates is not None:
            d["candidates"] = self.candidates
        return d


# ── поля ─────────────────────────────────────────────────────────────────────

def clean_fact(raw: str) -> str:
    """1..300 символов, одна строка, без управляющих символов и без < >: текст уходит в Telegram с parse_mode=HTML."""
    fact = (raw or "").strip()
    kind = memory_secrets.find(fact)
    if kind:
        raise McpMemoryError(422, "secret", f"memory holds no secrets ({kind}); nothing was written. Write where it is kept instead")
    if not 1 <= len(fact) <= FACT_MAX:
        raise McpMemoryError(422, "bad_fact", f"fact must be 1..{FACT_MAX} characters")
    if _CTRL.search(fact):
        raise McpMemoryError(422, "bad_fact", "fact must be one line without control characters")
    if "<" in fact or ">" in fact:
        raise McpMemoryError(422, "bad_fact", "fact must not contain < or >")
    return fact


def clean_about(raw: str) -> str:
    about = " ".join((raw or "").split())
    if not 1 <= len(about) <= ABOUT_MAX or _CTRL.search(raw or ""):
        raise McpMemoryError(422, "bad_about", f"about must be 1..{ABOUT_MAX} characters on one line")
    return about


def is_sensitive(fact: str, category: str, scope: TopicScope) -> bool:
    """Здоровье / СДВГ / психика: категория здоровья или СДВГ либо слова из словаря чтения (ADR-0048)."""
    return category in scope.self_categories or bool(_SENSITIVE.search(fact or ""))


# ── о ком ────────────────────────────────────────────────────────────────────

@dataclass
class Target:
    kind: str                      # self | person | cat
    id: int
    name: str
    aliases: List[str]
    relation: Optional[str] = None

    @property
    def label(self) -> str:
        if self.kind == "self":
            return "я"
        if self.kind == "cat":
            return f"кот {self.name}"
        rel = RELATIONS.get(self.relation or "", "")
        return f"{self.name} ({rel})" if rel else self.name


def _candidates(people: List[dict], cats: List[dict]) -> List[dict]:
    out = [{"type": "person", "id": int(p["id"]), "name": p["name"], "role": RELATIONS.get(p.get("relation") or "", "")}
           for p in people]
    out += [{"type": "cat", "id": int(c["id"]), "name": c["name"], "role": "кот"} for c in cats]
    return out


def resolve_target(user_id: str, about: str, person_id: Optional[int], cat_id: Optional[int],
                   category: Optional[str], fact: str = "") -> Target:
    """Один человек или один кот владельца. Ничего не создаёт и не угадывает: тёзки → 409 с кандидатами, неизвестное → 404."""
    from core.memory_routing import _SELF_WORDS
    from core import cats_gate
    from core.repos import pg_people_repo as prepo
    if person_id is not None and cat_id is not None:
        raise McpMemoryError(422, "bad_target", "give person_id or cat_id, not both")
    if about.lower() in _SELF_WORDS:
        if person_id is not None or cat_id is not None:
            raise McpMemoryError(422, "bad_target", "person_id and cat_id do not go with about 'я'")
        me = prepo.find_self(user_id)
        if not me:
            raise McpMemoryError(409, "no_self_card", "the owner card does not exist")
        return Target("self", int(me["id"]), me["name"], list(me.get("aliases") or []))
    only_cat = category == CATS_CATEGORY
    only_person = bool(category) and not only_cat
    people, offered = ([], []) if only_cat else prepo.resolve_mention(user_id, about, fact)
    if person_id is not None and not only_cat:          # the owner already chose: the quote does not narrow the choice away
        by_name, by_word = prepo.resolve_mention(user_id, about)
        people = list({int(p["id"]): p for p in people + by_name + by_word}.values())
    cats = [] if only_person else cats_gate.gateway().resolve_cat(user_id, [about])
    if person_id is not None:
        people, cats = [p for p in people if int(p["id"]) == person_id], []
        if not people:
            raise McpMemoryError(422, "bad_target", "person_id is not one of the people matching about")
    elif cat_id is not None:
        people, cats = [], [c for c in cats if int(c["id"]) == cat_id]
        if not cats:
            raise McpMemoryError(422, "bad_target", "cat_id is not one of the cats matching about")
    found = len(people) + len(cats)
    if found == 0 and category and person_id is None and cat_id is None:
        # имя есть, но у другого вида: «Рыжик» с категорией Люди или «Маша» с категорией Коты — это не «неизвестное имя»
        other = cats_gate.gateway().resolve_cat(user_id, [about]) if only_person else prepo.resolve_mention(user_id, about, fact)[0]
        if other:
            raise McpMemoryError(422, "bad_category", "the Cats category goes with a cat only, and a cat takes only that category")
    if found == 0 and offered:
        raise McpMemoryError(409, "ambiguous_person", "nobody has the whole name; nothing was written, ask the owner which one",
                             _candidates(offered, []))
    if found == 0:
        raise McpMemoryError(404, "unknown_person",
                             "no person or cat with this name; nothing was written and no card was created, ask the owner")
    if found > 1:
        raise McpMemoryError(409, "ambiguous_person", "several matches; nothing was written, ask the owner which one",
                             _candidates(people, cats))
    if people:
        p = prepo.get_person(user_id, int(people[0]["id"]))
        if not p:
            raise McpMemoryError(404, "unknown_person", "no person with this name")
        return Target("person", int(p["id"]), p["name"], list(p.get("aliases") or []), p.get("relation"))
    return Target("cat", int(cats[0]["id"]), cats[0]["name"], list(cats[0].get("aliases") or []))


# ── категория и статус ───────────────────────────────────────────────────────

def check_category(raw: Optional[str], scope: TopicScope) -> Optional[str]:
    """Названная клиентом категория → полное имя из открытого списка; не названа → None. Закрытая или неизвестная → 422."""
    if not (raw and raw.strip()):
        return None
    cat = scope.match_category(raw)
    if cat is None:
        hint = " (practice lives in Arcana)" if "практик" in raw.lower() and not scope.trusted else ""
        raise McpMemoryError(422, "closed_topic", f"this topic is closed for MCP writes{hint}")
    return cat


def choose_category(raw: Optional[str], target: Target, fact: str, scope: TopicScope) -> str:
    """Категория из открытого списка. Закрытая или неизвестная → 422 closed_topic. Коты — только с котом, и наоборот."""
    cat = check_category(raw, scope)
    if cat:
        pass
    elif target.kind == "cat":
        cat = CATS_CATEGORY
    elif target.kind == "person":
        cat = PEOPLE_CATEGORY
    else:
        from core.memory_subjects import keyword_category
        guess = keyword_category(fact, [])
        cat = guess if guess and scope.match_category(guess) and guess != CATS_CATEGORY else DEFAULT_SELF_CATEGORY
    if scope.match_category(cat) is None:                           # умолчание закрыто суженной настройкой токена
        raise McpMemoryError(422, "closed_topic", "this topic is closed for MCP writes")
    if (target.kind == "cat") != (cat == CATS_CATEGORY):
        raise McpMemoryError(422, "bad_category", "the Cats category goes with a cat only, and a cat takes only that category")
    return cat


def choose_status(user_id: str, target: Target, fact: str, category: str) -> str:
    """Здоровье другого человека — на проверку, для любого агента, доверенного тоже (решение владелицы, #388): факт о
    человеке про здоровье, а на своей карточке («я») — про здоровье И с упоминанием другого (`names_others_health`, критерий
    фильтра чтения). Всё остальное (в том числе здоровье самой владелицы) — сразу. Категории здоровья берутся из полного
    списка, а не из профиля токена: у `TrustedScope` нет тем «только про себя»."""
    if target.kind == "self":
        return "pending" if names_others_health(user_id, fact=fact, category=category) else "confirmed"
    health = category in TopicScope.from_setting("").self_categories or bool(_SENSITIVE.search(fact or ""))
    return "pending" if target.kind == "person" and health else "confirmed"


def build_key(target: Target, fact: str) -> str:
    """Ключ из кода, как у фактов из чата: тот же факт даёт тот же ключ и обновляет строку, а не дублирует её."""
    if target.kind == "cat":
        from core.cats import cat_fact_key
        return cat_fact_key(target.id, guess_fact_type(fact), fact)
    return "person_%d_%s_%s" % (target.id, guess_fact_type(fact), fact_hash(fact))


# ── чужие клиенты ────────────────────────────────────────────────────────────

async def _refuse_client_data(user_id: str, fact: str, category: str, target: Target) -> None:
    """The one topic a write is closed for: the practice about another client of Arcana (same predicate as the search)."""
    person_id = None if target.kind == "cat" else target.id
    if await asyncio.to_thread(lambda: is_client_data(user_id, fact=fact, category=category, person_id=person_id)):
        raise McpMemoryError(422, "client_data",
                             "this is practice data about another client; it lives in Arcana, nothing was written")


# ── запись и отмена ──────────────────────────────────────────────────────────

async def _reindex(memory_id: int, fact: str, related_to: str, category: str, person_id: Optional[int]) -> None:
    """Вектор строки после записи или отмены. Сбой не откатывает запись: поиск по словам работает и без вектора.
    В журнал — только тип исключения."""
    import logging
    try:
        from core import memory_rag
        embed_text = memory_rag._embed_text(fact, related_to, category, person_id)
        await asyncio.wait_for(asyncio.to_thread(memory_rag.index_memory, str(memory_id), embed_text), 10)
    except Exception as e:  # noqa: BLE001
        logging.getLogger("core.mcp_memory").warning("mcp memory reindex failed (%s)", type(e).__name__)


async def _remember_in_cat_app(user_id: str, fact: str, target) -> Dict[str, Any]:
    """CATS_BACKEND frozen or api (ADR-0080): the fact goes to the cat app, or nowhere. The undo id is that of the app's journal."""
    from core import cats_gate
    from core.people import guess_fact_type
    undo_id = None
    try:
        try:
            cats_gate.check_local_write()
        except cats_gate.CatsMoved:
            res = await cats_gate.gateway().add_fact(user_id, text=fact, cat_id=target.id if target.kind == "cat" else None,
                                                     fact_type=guess_fact_type(fact), block="unsorted")
            if res.get("write_id"):
                await asyncio.to_thread(memory_domains.keep_cat_write, user_id, res["write_id"])
                undo_id = memory_domains.CATS_ID_BASE + res["write_id"]
    except cats_gate.CatsError as e:
        raise McpMemoryError(503, "cats_unavailable", e.say) from None
    return {"id": undo_id, "undo_id": undo_id, "status": "saved", "about": target.label, "category": CATS_CATEGORY,
            "updated": False, "domain": "cats", "fact": fact}


async def remember(user_id: str, *, fact: str, about: str, person_id: Optional[int] = None, cat_id: Optional[int] = None,
                   category: Optional[str] = None, scope: Optional[TopicScope] = None) -> Dict[str, Any]:
    """Проверить, найти, записать. → {id, undo_id, status, about, category, updated} + `fact` для сообщения владелице
    (наружу, агенту, текст не отдаётся: маршрут берёт `public()`)."""
    from core.repos import pg_mcp_memory_repo as repo
    scope = scope or TrustedScope.from_setting("")
    fact, about = clean_fact(fact), clean_about(about)
    cat_hint = check_category(category, scope)                      # закрытая тема отказывает раньше поиска человека
    target = await asyncio.to_thread(resolve_target, user_id, about, person_id, cat_id, cat_hint, fact)
    cat = choose_category(category, target, fact, scope)
    await _refuse_client_data(user_id, fact, cat, target)            # by the named category: the dictionary is practice
    cat = ordinary_category(cat)
    status = await asyncio.to_thread(choose_status, user_id, target, fact, cat)
    skipped: List[str] = []
    from core.atelier import appearance
    # her own looks live in the Atelier; a fact that waits for a review (another person's health) stays in memory
    if target.kind == "self" and status != "pending" and appearance.is_appearance(fact, cat) and memory_domains.is_open(scope):
        there, silent = await memory_domains.remember(user_id, fact)
        if there:
            unknown = there.get("unknown", False)
            return {"id": there.get("undo_id"), "undo_id": there.get("undo_id"), "status": "unknown" if unknown else "saved",
                    "about": target.label, "category": appearance.APPEARANCE_CATEGORY, "updated": False,
                    "domain": memory_domains.ATELIER, "fact": fact,
                    **({"duplicate": True} if there.get("duplicate") else {}),
                    **({"skipped": [memory_domains.ATELIER]} if unknown else {})}
        if silent:
            skipped = [memory_domains.ATELIER]
    from core import cats_gate
    if (target.kind == "cat" or (target.kind == "self" and cat == CATS_CATEGORY)) and cats_gate.writes_away(user_id):
        return await _remember_in_cat_app(user_id, fact, target)
    key = build_key(target, fact)
    related = target.name if target.kind == "cat" else related_to_str(target.name, target.aliases)
    from core import cat_blocks, memory_repeats, memory_write
    person, pet = (None, target.id) if target.kind == "cat" else (target.id, None)
    cat_block = cat_blocks.normalize(None) if pet else None
    plan = await memory_write.decide(user_id, fact, kind=target.kind, person_id=person, cat_id=pet, related_to=related,
                                     category=cat, key=key, cat_block=cat_block, status=status)
    res, extra = None, {}
    if plan.outcome == "same":                                      # no second row for the same thought (ADR-0056)
        res = await asyncio.to_thread(
            lambda: repo.touch_write(user_id, plan.old_ids[0], confirm=status == "confirmed"))
        await memory_write.assign(user_id, plan.old_ids, plan)
        extra, fact = {"duplicate": True}, plan.old_text
    elif plan.outcome == "detail":
        res = await asyncio.to_thread(repo.merge_write, user_id, plan.old_ids[0], plan.old_text, plan.merged)
        if res:
            await memory_write.assign(user_id, plan.old_ids, plan)
            await memory_write.reindex(user_id, plan.old_ids)
            extra, fact = {"merged": True, "old_fact": plan.old_text}, plan.merged
        else:                                                       # the old fact changed meanwhile: a new row
            plan = memory_write.Plan(section=plan.section, similar_to=plan.old_ids[0], own=plan.own)
    if res is None:
        res = await asyncio.to_thread(
            lambda: repo.write_fact(user_id=user_id, fact=fact, key=key, category=cat, related_to=related, person_id=person,
                                    cat_id=pet, cat_block=cat_block, status=status))
        await _reindex(res["memory_id"], fact, related, cat, person)
        if res["updated"]:                                          # the same row said again: one more mention
            await memory_repeats.touch(user_id, [res["memory_id"]], confirm=False)
        proposal, similar = await memory_write.settle(user_id, res["memory_id"], plan, log=False)
        if similar:
            extra["similar_to"] = similar
        if plan.outcome == "replace":
            extra.update(replaced=True, old_fact=plan.old_text)
        if plan.ask and proposal:
            extra.update(proposal_id=proposal, old_fact=plan.old_text)
    saved = "pending" if res["status"] == "pending" else "saved"        # review_status confirmed → saved
    where = await asyncio.to_thread(_where, user_id, res["memory_id"])  # the agent sees where it went (#638)
    if where:
        extra.update(section=where[0], section_name=where[1])
    return {"id": res["memory_id"], "undo_id": res["write_id"], "status": saved, "about": target.label,
            "category": cat, "updated": res["updated"], "fact": fact, **extra, **({"skipped": skipped} if skipped else {})}


def _where(user_id: str, memory_id: int):
    """The section of the written row; a failed read never fails a write."""
    try:
        from core.repos import pg_memory_taxonomy_repo
        return pg_memory_taxonomy_repo.section_of(user_id, int(memory_id))
    except Exception as e:  # noqa: BLE001
        import logging
        logging.getLogger("core.mcp_memory").warning("mcp memory section not read (%s)", type(e).__name__)
        return None


def public(result: Dict[str, Any]) -> Dict[str, Any]:
    """Ответ агенту: без текста факта (ни нового, ни старого)."""
    return {k: v for k, v in result.items() if k not in ("fact", "old_fact", "proposal_id")}


async def undo_write(user_id: str, write_id: int, scope: Optional[TopicScope] = None) -> Dict[str, Any]:
    """Одна функция отмены: и для маршрута, и для кнопки. → {outcome, memory_id?, op?}."""
    from core.repos import pg_mcp_memory_repo as repo
    if int(write_id) >= memory_domains.CATS_ID_BASE:                 # written in the cat app
        return await memory_domains.undo_cat(user_id, int(write_id), scope)
    if int(write_id) >= memory_domains.ID_BASE:                      # written to the Atelier, not to memory
        return await memory_domains.undo(user_id, int(write_id), scope)
    res = await asyncio.to_thread(repo.undo_write, user_id, int(write_id))
    restored = res.pop("restored", None)
    if res["outcome"] == "undone" and restored:
        await _reindex(res["memory_id"], restored["fact"], restored["related_to"], restored["category"], restored["person_id"])
    return res


# ── наблюдения (ADR-0050) ────────────────────────────────────────────────────

_PROPOSE_REFUSALS = {
    "already_rejected": "the owner already said no to this fact; nothing was written",
    "already_pending": "this fact is already waiting for the owner's answer; nothing was written",
    "already_known": "the owner already has this fact; nothing was written",
}


async def propose(user_id: str, *, fact: str, about: str = "я", category: Optional[str] = None,
                  scope: Optional[TopicScope] = None) -> Dict[str, Any]:
    """Наблюдение: факт о владелице, который агент вывел сам. Те же проверки, что у remember, но только о владелице,
    не здоровье, и ВСЕГДА pending (source mcp_observation). Ключ уже есть → ничего не пишем (409 с кодом).
    → {id, status: pending, fact}; `public()` отдаёт агенту только id и статус."""
    from core.memory_routing import _SELF_WORDS
    from core.repos import pg_mcp_memory_repo as repo
    scope = scope or TrustedScope.from_setting("")
    fact, about = clean_fact(fact), clean_about(about)
    if about.lower() not in _SELF_WORDS:
        raise McpMemoryError(422, "others_not_allowed", "observations are only about the owner; nothing was written")
    check_category(category, scope)                                  # закрытая тема отказывает раньше всего остального
    target = await asyncio.to_thread(resolve_target, user_id, about, None, None, None)
    cat = choose_category(category, target, fact, scope)
    await _refuse_client_data(user_id, fact, cat, target)
    cat = ordinary_category(cat)                                     # budget and dictionary categories are not an agent's
    if not scope.trusted and is_sensitive(fact, cat, scope):
        raise McpMemoryError(422, "health_not_allowed", "health and the psyche are not proposed; nothing was written")
    from core import memory_write
    key = build_key(target, fact)
    plan = await memory_write.decide(user_id, fact, kind="self", person_id=target.id, category=cat, key=key,
                                     trusted=False, status="pending")
    if plan.outcome == "same":
        status = await asyncio.to_thread(repo.review_status, user_id, plan.old_ids[0])
        outcome = "already_pending" if status == "pending" else "already_known"
        raise McpMemoryError(409, outcome, _PROPOSE_REFUSALS[outcome])
    res = await asyncio.to_thread(
        lambda: repo.propose_fact(user_id=user_id, fact=fact, key=key, category=cat,
                                  related_to=related_to_str(target.name, target.aliases), person_id=target.id))
    if res["outcome"] != "created":
        raise McpMemoryError(409, res["outcome"], _PROPOSE_REFUSALS[res["outcome"]])
    await memory_write.settle(user_id, res["memory_id"], plan, log=False)
    return {"id": res["memory_id"], "status": "pending", "fact": fact}


async def decide_observation(user_id: str, memory_id: int, decision: str) -> Dict[str, Any]:
    """Одна функция ответа на наблюдение (её зовёт кнопка): confirmed | rejected | already_confirmed | already_rejected | not_found."""
    from core.repos import pg_mcp_memory_repo as repo
    res = await asyncio.to_thread(repo.decide_observation, user_id, int(memory_id), decision)
    row = res.pop("row", None)
    if row:                                                          # подтверждённое видно поиску: вектор строится сейчас
        await _reindex(int(memory_id), row["fact"], row["related_to"], row["category"], row["person_id"])
    return {"outcome": res["outcome"], "memory_id": int(memory_id)}


# ── тексты ───────────────────────────────────────────────────────────────────

def chat_text(fact: str, about: str, status: str, *, duplicate: bool = False, similar_to: Optional[int] = None,
              old_fact: str = "", merged: bool = False) -> str:
    """Сообщение владелице в её личный чат (HTML, текст экранирован)."""
    tail = " <i>(на проверке)</i>" if status == "pending" else ""
    if similar_to:
        tail += f"\n≈ похоже на #{int(similar_to)}"
    if old_fact:
        tail += f"\nбыло: {html.escape(old_fact)}"
    verb = ("Claude повторил, это уже было" if duplicate else "Claude дописал" if merged else "Claude запомнил")
    return BatchedNote(f"🧠 {verb}: {html.escape(fact)} → {html.escape(about)}{tail}")


def undo_keyboard(write_id: int) -> dict:
    return {"inline_keyboard": [[{"text": "↩️ Отменить", "callback_data": f"{UNDO_CALLBACK}{int(write_id)}"}]]}


def undo_chat_text(memory_id: int) -> str:
    return ""                                     # отмену агент видит в ответе маршрута (#492)


def alert_written(memory_id: int, status: str) -> str:
    """В лог-группу: только тип и id, без текста, имени и категории."""
    return f"🤖 Claude {'отправил на проверку' if status == 'pending' else 'записал в память'}: #{int(memory_id)}"


def alert_undone(memory_id: int) -> str:
    return f"🤖 Отменена запись в памяти: #{int(memory_id)}"


def observation_text(fact: str) -> str:
    return f"🔎 Claude заметил: {html.escape(fact)}. Верно?"


def observation_keyboard(memory_id: int) -> dict:
    i = int(memory_id)
    return {"inline_keyboard": [[{"text": "✅ Да", "callback_data": f"{OBS_CALLBACK}y:{i}"},
                                 {"text": "❌ Нет", "callback_data": f"{OBS_CALLBACK}n:{i}"}]]}


def alert_proposed(memory_id: int) -> str:
    return f"🤖 Claude предложил факт на проверку: #{int(memory_id)}"


def alert_observation(memory_id: int, outcome: str) -> str:
    return f"🔎 Наблюдение #{int(memory_id)}: {'подтверждено' if outcome == 'confirmed' else 'отклонено'}"


OBS_WORDS = {
    "confirmed": "✅ Записал",
    "rejected": "❌ Не буду запоминать",
    "already_confirmed": "Уже записано",
    "already_rejected": "Уже отклонено",
    "not_found": "Не нашёл это наблюдение",
}


UNDO_WORDS = {
    "undone": "↩️ Отменено",
    "already_undone": "Уже отменено",
    "expired": "Срок отмены (7 дней) вышел",
    "changed_since": "Факт уже менялся, отмена не сработала",
    "not_found": "Не нашёл эту запись",
}


async def send_alert(text: str) -> None:
    """Строка в лог-группу в формате остальных действий Claude. Только тип и id (их собирают alert_*): текст факта сюда не попадает.
    Сбой отправки запись не роняет."""
    import logging
    from core.bot_notify import notify_log_group
    from core.config import config
    from core.ops_alert import format_event
    try:
        await notify_log_group(format_event("kai-mcp", "🤖", "claude", text), config.log_thread_kaimcp or config.log_thread_nexus)
    except Exception as e:  # noqa: BLE001
        logging.getLogger("core.mcp_memory").warning("mcp memory alert failed (%s)", type(e).__name__)


def one_line(raw: Optional[str], field: str) -> Optional[str]:
    """One line without control characters and without < >; None for nothing."""
    if raw is None:
        return None
    text = raw.strip()
    if not text:
        return None
    if _CTRL.search(text) or "<" in text or ">" in text:
        raise McpMemoryError(422, f"bad_{field}", f"{field} must be one line without control characters and without < >")
    return text
