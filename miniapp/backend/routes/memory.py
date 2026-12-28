"""miniapp/backend/routes/memory.py — GET /api/memory, GET /api/memory/adhd (PG-native)."""
from __future__ import annotations

import asyncio
import logging
from typing import Any, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

import re
from datetime import datetime

from core import cats_gate, memory_write
from core.config import config
from core.claude_client import ask_claude
from core.memory_search import answer
from core.user_manager import get_user_id
from core.repos import pg_memory_taxonomy_repo as taxonomy_repo
from core.repos.pg_memory_repo import PgMemoryRepo, Memory

from miniapp.backend import cache
from miniapp.backend.auth import current_user_id

logger = logging.getLogger("miniapp.memory")

router = APIRouter()
_memory_repo = PgMemoryRepo()

# Категории, которые принадлежат бюджету и ADHD — исключаем из общего /api/memory,
# для них есть /api/finance и /api/memory/adhd.
EXCLUDED_CATEGORIES = {
    "🦋 СДВГ",
    "📥 Доход",
    "🔒 Постоянные",
    "📋 Долги",
    "🎯 Цели",
}

# «💰 Лимит» — специальная категория бюджета. НЕ показываем плоским списком
# (сырые строки «постоянно: … — 20000₽/мес»), а отдаём сгруппированной
# структурой по префиксу ключа при cat="💰 Лимит". Записи бюджета опознаём по
# префиксу ключа (в БД все они лежат под категорией «💰 Лимит», но матч по
# ключу надёжнее — не зависит от того, каким путём факт создан).
LIMIT_CATEGORY = "💰 Лимит"
_BUDGET_KEY_PREFIXES = ("income_", "постоянно_", "разовый_", "лимит_")
# лимит «фикс» / «разовые» — агрегаты (= суммы Постоянных / Разовых, уже
# показанных отдельными группами), не самостоятельные позиции.
_BUDGET_AGGREGATE_SLUGS = {"фикс", "разовые"}

_RU_MONTHS = {
    1: "январь", 2: "февраль", 3: "март", 4: "апрель", 5: "май", 6: "июнь",
    7: "июль", 8: "август", 9: "сентябрь", 10: "октябрь", 11: "ноябрь", 12: "декабрь",
}
_EMOJI_RE = re.compile(r"[\U0001F000-\U0001FAFF☀-➿]")


def _item(ln, group: str) -> dict:
    """Строка плана → {id, name, emoji, amount, unit} для экрана «💰 Лимит» (имя без хвоста «(🏠 Жильё)» и без эмодзи у лимита)."""
    raw = ln.category or ln.name if ln.kind == "limit" else (f"{ln.name} ({ln.category})" if ln.category else ln.name)
    emoji_m = _EMOJI_RE.search(raw)
    emoji = emoji_m.group(0) if emoji_m else ""
    name = raw[len(emoji):].strip() if ln.kind == "limit" and emoji and raw.startswith(emoji) else ln.name
    return {"id": ln.id, "name": name, "emoji": emoji, "amount": int(round(ln.amount)),
            "unit": "₽" if group == "📦 Разовые" else "₽/мес"}


async def _group_budget_lines(user_id: str) -> list[dict]:
    """[{title, meta, subtitle?, items:[{id,name,emoji,amount,unit}]}] — непустые группы плана бюджета (budget_lines, #421)."""
    from core import budget_lines
    kinds = (("income", "📥 Доход"), ("fixed", "🔒 Постоянные"), ("one_time", "📦 Разовые"), ("limit", "📊 Лимиты категорий"))
    buckets: dict[str, list[dict]] = {}
    for kind, title in kinds:
        items = []
        for ln in await budget_lines.lines(user_id, kind):
            if kind == "limit" and ln.slug in _BUDGET_AGGREGATE_SLUGS:
                continue
            items.append(_item(ln, title))
        buckets[title] = items

    now = datetime.now()
    groups: list[dict] = []
    for title, items in buckets.items():
        if not items:
            continue
        g = {
            "title": title,
            "meta": "{:,} ₽".format(sum(i["amount"] for i in items)).replace(",", " "),
            "items": items,
        }
        if title == "📦 Разовые":
            g["subtitle"] = "{} {}".format(_RU_MONTHS.get(now.month, ""), now.year)
        groups.append(g)
    return groups

# tz_{tg_id}/city_{tg_id} (core/location.py:set_user_location) — не «твоя
# память», а внутреннее состояние бота (нужно погоде и дедлайнам задач).
# Раньше они утекали в общий список как ничего не говорящие "5"/"Бор" —
# Кай приняла их за баг/мусор. Прячем из списка, оставляя рабочими под
# капотом (get_user_tz/_resolve_city_from_memory ходят напрямую по key,
# этот фильтр их не касается).
# impulse_windfall_бонус_{период} (nexus/handlers/finance.py:
# _apply_windfall_plan) — тот же случай: внутренний счётчик потолка
# бонуса в Импульсивные, не факт для показа Кай.
# цель_{имя} — цели живут под категорией «💰 Лимит» (Haiku), но их экран —
# Финансы → Цели (/api/finance?view=goals), не Память. Ключ не попадает ни в
# _BUDGET_KEY_PREFIXES (сгруппированный вид), ни в EXCLUDED_CATEGORIES
# (хранятся как «💰 Лимит», не «🎯 Цели») — без этой строки протекали сырой
# карточкой «цель: … — 100000₽» в плоский список Памяти.
from core.memory_mcp_scope import EXCLUDED_KEY_PREFIXES  # noqa: E402  (одно место: Mini App и MCP)

# #49: канонический список категорий (из core/memory.py CATEGORIES,
# без бюджетных/ADHD). Возвращаем всегда, чтобы фронт показывал все табы,
# даже если в какой-то категории пусто.
CANONICAL_CATEGORIES = [
    "🏥 Здоровье",
    "🛒 Предпочтения",
    "💼 Работа",
    "🏠 Быт",
    "🔄 Паттерн",
    "💡 Инсайт",
    "🔮 Практика",
    "🐾 Коты",
]


PEOPLE_CATEGORY = "👥 Люди"


def _all_categories(present: set[str]) -> list[str]:
    """#49(b): канонический список + реально встреченные + всегда «💰 Лимит» (спец-вид)."""
    seen = set(CANONICAL_CATEGORIES)
    extra = sorted(c for c in present if c not in seen and c not in (LIMIT_CATEGORY, PEOPLE_CATEGORY))
    return list(CANONICAL_CATEGORIES) + extra + [LIMIT_CATEGORY]


def _section_labels() -> dict[int, dict]:
    """{section_id: {code, label}} for the lists."""
    return {s.id: {"code": code, "label": f"{s.emoji} {s.topic_name} · {s.name}"}
            for code, s in memory_write.load_sections().items()}


def _serialize_memory(mem: Memory, sections: Optional[dict] = None, self_id: Optional[int] = None) -> dict:
    subject = "cat" if mem.cat_id else ("person" if mem.person_id and mem.person_id != self_id else "self")
    return {
        "section": (sections or {}).get(mem.section_id),
        "subject": subject,            # which topics the section may be picked from
        "id": mem.id,
        "text": mem.fact,
        "cat": mem.category or None,
        "related": mem.related_to or None,
        "key": mem.key or None,
        "date": mem.date or None,   # created_at[:10]; front decides whether to show (#6)
        "is_current": bool(mem.is_current),   # #6: обратимая «неактуально»
        # Факт о человеке: открыть карточку (👥) + провенанс при раскрытии
        "person_id": mem.person_id,
        "person_name": (mem.related_to.split(" | ")[0] or None) if mem.person_id and mem.related_to else None,
        "source_quote": mem.source_quote or None,
        "source_platform": mem.source_platform or None,
        "source_message_date": mem.source_message_date or None,
    }


async def _fetch_rows(user_id: str, include_inactive: bool) -> List[Memory]:
    """Записи Памяти юзера. include_inactive=False → только is_current."""
    try:
        return await _memory_repo.find_recent(
            is_current=None if include_inactive else True,
            user_id=user_id,
            page_size=500,
        )
    except Exception as e:
        logger.warning("_fetch_rows PG query failed: %s", e)
        return []


def _is_misc(mem: Memory) -> bool:
    """«Разное»: факт без субъекта — не человек, не кот, не «Я», не бюджет и не СДВГ-профиль (у него свой экран)."""
    c = mem.category or None
    if c == LIMIT_CATEGORY or (mem.key or "").lower().startswith(_BUDGET_KEY_PREFIXES):
        return False
    if c in EXCLUDED_CATEGORIES or c == PEOPLE_CATEGORY or mem.person_id or mem.cat_id:
        return False
    return not (mem.key or "").startswith(EXCLUDED_KEY_PREFIXES)


def _section_counts(user_id: str) -> dict:
    """Счётчики разделов Памяти из БД: я / люди / коты. Разное считается отдельно (по тем же правилам, что список)."""
    from sqlalchemy import text
    from core.db import get_engine
    with get_engine().connect() as c:
        me = c.execute(text("SELECT id FROM people WHERE user_id = :u AND is_self"), {"u": user_id}).scalar()
        mine = c.execute(text(
            "SELECT count(*) FILTER (WHERE review_status <> 'rejected'), count(*) FILTER (WHERE review_status = 'pending'), "
            "count(*) FILTER (WHERE review_status <> 'rejected' AND category = '❓ Проверить автора') FROM memories "
            "WHERE person_id = :p AND NOT is_archived AND fact_text <> ''"), {"p": me}).one() if me else (0, 0, 0)
        ppl = c.execute(text(
            "SELECT count(*), count(*) FILTER (WHERE status = 'pending') FROM people "
            "WHERE user_id = :u AND NOT is_self AND status <> 'rejected'"), {"u": user_id}).one()
    try:
        cats_n = len(cats_gate.gateway().cards(user_id))
    except Exception:
        cats_n = 0
    return {"me": {"id": me, "total": mine[0], "pending": mine[1], "review": mine[2]},
            "people": {"total": ppl[0], "pending": ppl[1]}, "cats": {"total": cats_n}}


@router.get("/memory/topics")
async def memory_topics(tg_id: int = Depends(current_user_id)) -> dict[str, Any]:
    """Topics and their sections (ADR-0058) for the section picker of a fact."""
    sections = await asyncio.to_thread(memory_write.load_sections)
    topics: dict[str, dict] = {}
    for code, s in sections.items():
        topic = topics.setdefault(s.topic, {"code": s.topic, "name": f"{s.emoji} {s.topic_name}", "subject": s.subject,
                                            "sections": []})
        topic["sections"].append({"code": code, "name": s.name})
    return {"topics": list(topics.values())}


class MissBody(BaseModel):
    trace: int


@router.post("/memory/miss")
async def memory_miss(body: MissBody, tg_id: int = Depends(current_user_id)) -> dict[str, Any]:
    """«Не то»: the search did not find what was asked; kept to fix the search by (#491)."""
    from core import memory_trace
    user_id = (await get_user_id(tg_id)) or ""
    if not user_id or not await asyncio.to_thread(memory_trace.mark_missed, body.trace, user_id):
        raise HTTPException(status_code=404, detail="not found")
    return {"ok": True}


class SectionBody(BaseModel):
    code: str


@router.patch("/memory/{memory_id}/section")
async def memory_set_section(memory_id: int, body: SectionBody, tg_id: int = Depends(current_user_id)) -> dict[str, Any]:
    user_id = (await get_user_id(tg_id)) or ""
    result = await memory_write.set_section(user_id, memory_id, body.code)
    if result == "not_found":
        raise HTTPException(status_code=404, detail="fact not found")
    if result == "bad_section":
        raise HTTPException(status_code=422, detail="bad section")
    return {"ok": True, "id": memory_id, "code": body.code}


@router.get("/memory/sections")
async def memory_sections(tg_id: int = Depends(current_user_id)) -> dict[str, Any]:
    """Разделы Памяти по субъекту — 👤 Я · 👥 Люди · 🐾 Коты · 📌 Разное — со счётчиками (раздел выводится из данных)."""
    user_id = (await get_user_id(tg_id)) or ""
    counts = await asyncio.to_thread(_section_counts, user_id)
    raw = await _fetch_rows(user_id, False)
    counts["misc"] = {"total": sum(1 for m in raw if _is_misc(m))}
    return counts


@router.get("/memory")
async def get_memory(
    tg_id: int = Depends(current_user_id),
    cat: Optional[str] = Query(None, description="фильтр по категории"),
    q: Optional[str] = Query(None, description="case-insensitive contains по тексту"),
    include_inactive: bool = Query(False, description="показать записи с is_current=False"),
    section: Optional[str] = Query(None, description="me — факты «Я» (с cat=категория «Я»); misc/пусто — как раньше"),
) -> dict[str, Any]:
    user_id = (await get_user_id(tg_id)) or ""
    if section == "me":
        return await _self_section(user_id, cat)
    raw = await _fetch_rows(user_id, include_inactive)

    visible: list[Memory] = []
    categories: set[str] = set()
    for mem in raw:
        c = mem.category or None
        # ЛЮБАЯ строка категории «💰 Лимит» — это бюджет, у неё свой
        # сгруппированный экран, в плоский личный список она не идёт (не
        # только по префиксу ключа — ключ мог сгенериться нестандартно, тогда
        # строка протекала карточкой и, если деактивирована планом, с
        # пометкой «неактуально»). Сгруппированный вид зеркалит бюджет, а он
        # считает только is_current=True — include_inactive этого не касается.
        if c == LIMIT_CATEGORY or (mem.key or "").lower().startswith(_BUDGET_KEY_PREFIXES):
            continue
        if c in EXCLUDED_CATEGORIES:
            continue
        # Факты о людях живут в разделе «Люди» (единый вход): в общем списке их нет, находятся только поиском.
        # Так же с котами: факт, привязанный к карточке кота (cat_id), живёт в «Коты»; факты категории «Коты»
        # без кота остаются в списке (в «Коты» они в блоке «Общее про котов»).
        if not q and (c == PEOPLE_CATEGORY or mem.person_id or mem.cat_id):
            continue
        if (mem.key or "").startswith(EXCLUDED_KEY_PREFIXES):
            continue
        if c:
            categories.add(c)
        visible.append(mem)

    # «💰 Лимит» — сгруппированный спец-вид (Постоянные / Разовые / Лимиты / Доход)
    if cat == LIMIT_CATEGORY:
        return {
            "items": [],
            "categories": _all_categories(categories),
            "grouped": True,
            "groups": await _group_budget_lines(user_id),
        }

    if cat:
        visible = [m for m in visible if (m.category or None) == cat]
    note, trace = "", None
    if q and q.strip():
        # Единый поиск с ботом (core.memory_search.answer): понимание вопроса → прямой запрос по
        # человеку ИЛИ гибрид (FTS + vector → RRF → Haiku-реранк); потом пересечение с видимыми.
        # Ищет только по актуальным (is_current) записям, include_inactive на поиск не влияет.
        by_id = {m.id: m for m in visible}
        from core.memory_trace import Tracer
        tracer, err = Tracer("miniapp", user_id, q), None
        try:
            res = await answer(q, user_id=user_id, k=20, do_rerank=True, trace=tracer)
        except Exception as e:
            logger.warning("get_memory search failed: %s", e)
            res, err = None, e
        trace = await asyncio.to_thread(tracer.finish, err)
        found = res.memories if res else []
        visible = [by_id[m.id] for m in found if m.id in by_id]
        visible += [m for m in found if str(m.id).startswith("-")]                # facts of the cat app: no row here
        if res is not None and not visible:
            note = _search_note(res)

    labels = await asyncio.to_thread(_section_labels)
    self_id = await asyncio.to_thread(taxonomy_repo.self_person_id, user_id)
    out = {
        "items": [_serialize_memory(m, labels, self_id) for m in visible],
        "categories": _all_categories(categories),
    }
    if note:
        out["note"] = note
    if trace:
        out["trace"] = trace                  # «не то» under the results marks this question
    return out


async def _self_section(user_id: str, cat: Optional[str]) -> dict[str, Any]:
    """Раздел «Я»: факты карточки «Я» (кроме отклонённых) плоским списком, фильтр по категории «Я» (cat)."""
    from core.memory_subjects import SELF_CATEGORIES
    from core.repos import pg_people_repo as prepo
    me = await asyncio.to_thread(prepo.find_self, user_id)
    if not me:
        return {"items": [], "categories": list(SELF_CATEGORIES)}
    facts = [f for f in await asyncio.to_thread(prepo.list_facts, user_id, me["id"]) if f["review_status"] != "rejected"]
    present = {f["category"] for f in facts if f["category"]}
    if cat:
        facts = [f for f in facts if f["category"] == cat]
    labels = await asyncio.to_thread(_section_labels)
    items = [{"id": f["id"], "text": f["text"], "cat": f["category"], "review_status": f["review_status"],
              "section": labels.get(f["section_id"]), "subject": "self", "person_id": me["id"], "mention_count": f["mention_count"] or 1} for f in facts]
    return {"items": items, "categories": [c for c in SELF_CATEGORIES if c in present]}


def _search_note(res) -> str:
    """Короткое пояснение к пустой выдаче поиска (понятый запрос без фактов / неизвестное имя / ДР)."""
    from core.memory import _structured_text
    if res.route in ("direct", "birthday", "unknown_person"):
        import re as _re
        return _re.sub(r"<[^>]+>", "", _structured_text(res))
    return ""


# ── /api/memory/adhd ────────────────────────────────────────────────────────

async def _adhd_records(user_id: str) -> List[Memory]:
    try:
        return await _memory_repo.find_by_category(
            "🦋 СДВГ",
            is_current=True,
            user_id=user_id,
            page_size=100,
        )
    except Exception as e:
        logger.warning("_adhd_records PG query failed: %s", e)
        return []


def _clean_profile_text(text: str) -> str:
    """Убирает markdown-заголовки и ведущую подпись «СДВГ-профиль …»."""
    import re
    lines = (text or "").strip().splitlines()
    while lines:
        first = lines[0].strip()
        if not first:
            lines.pop(0)
            continue
        stripped = re.sub(r"^#+\s*", "", first).strip().strip("*_").strip()
        if stripped.lower().startswith(("сдвг-профиль", "сдвг профиль", "профиль")):
            lines.pop(0)
            continue
        if first.startswith("#"):
            lines.pop(0)
            continue
        break
    return "\n".join(lines).strip()


async def _generate_adhd_profile(tg_id: int, records: List[Memory]) -> str:
    cached = cache.get_profile(tg_id)
    if cached:
        cleaned = _clean_profile_text(cached["text"])
        if cleaned != cached["text"]:
            cache.set_profile(tg_id, cleaned)
        return cleaned

    if not records:
        return ""

    lines = []
    for r in records:
        if r.fact:
            lines.append(f"- {r.fact}")
    context = "\n".join(lines)
    prompt = (
        "Вот что я знаю про её СДВГ-паттерны, триггеры и работающие стратегии:\n\n"
        f"{context}"
    )
    system = (
        "Ты — внешний мозг Кай. Сгенерируй персональный СДВГ-профиль Кай "
        "на основе этих записей: паттерны, триггеры, стратегии. "
        "Женский род. 2-3 абзаца живого текста без буллетов. "
        "Не пиши заголовки, не пиши «СДВГ-профиль» в начале — только сам текст."
    )
    try:
        text = await ask_claude(
            prompt=prompt,
            system=system,
            role="wellbeing",
            max_tokens=800,
            temperature=0,
        )
    except Exception as e:
        logger.error("Sonnet profile generation failed: %s", e)
        return ""
    text = _clean_profile_text(text or "")
    if text:
        cache.set_profile(tg_id, text)
    return text


_PATTERN_KW = (
    "забыва", "теря", "откладыва", "прокрастин", "кладёт",
    "громко", "быстро говор", "утро начинается", "сова",
    "не существует", "неосознанно", "гиперфокус",
)
_STRATEGY_KW = (
    "помогают", "помогает", "стратеги", "витамин", "кольц",
    "будильник", "список", "порядок", "структур",
)
_TRIGGER_KW = (
    "мешает", "триггер", "хуже", "шум", "раздраж",
    "плохой сон", "не может найти", "не на виду", "не могу",
)


def _classify_adhd(fact: str) -> str:
    low = fact.lower()
    if any(k in low for k in _PATTERN_KW):
        return "patterns"
    if any(k in low for k in _STRATEGY_KW):
        return "strategies"
    if any(k in low for k in _TRIGGER_KW):
        return "triggers"
    return "specifics"


@router.get("/memory/adhd")
async def get_memory_adhd(tg_id: int = Depends(current_user_id)) -> dict[str, Any]:
    user_id = (await get_user_id(tg_id)) or ""
    raw = await _adhd_records(user_id)
    groups: dict[str, list[str]] = {
        "patterns": [], "strategies": [], "triggers": [], "specifics": [],
    }
    for mem in raw:
        if not mem.fact:
            continue
        groups[_classify_adhd(mem.fact)].append(mem.fact)
    profile = await _generate_adhd_profile(tg_id, raw)
    return {
        "profile": profile,
        "groups": groups,
    }
