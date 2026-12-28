"""core/memory_search.py — ЕДИНЫЙ информационный поиск по 🧠 Память.

Один путь для `search_memory` (бот), `get_memories_for_context` (контекст в
промпты) и Mini App `GET /memory?q=`:

    FTS top-20 (Postgres, 'russian', ts_rank)  ┐
                                               ├─ RRF ─ [Haiku-реранк] ─ top-k
    vector top-20 (Voyage + pgvector, cosine)  ┘

Реранк Haiku — опциональный (`rerank=True` для search_memory/Mini App; контекстный
путь идёт без него: дальше всё равно LLM, она сама отфильтрует).

Фильтры живут ровно в одном месте (`filters_sql`) и общие для обеих ног:
is_current, не is_archived, review_status='confirmed', НЕ rejected-человек,
НЕ tombstone (fact_text = '' — «Стереть» из карточки человека).

Деструктивные пути (забудь / удали / деактивация / алиасы) этот модуль НЕ
используют — там остаётся точный ILIKE (`PgMemoryRepo.search(match_all=True)`).

Этап 2 — `answer()`: сначала `core.query_parse` разбирает вопрос (субъект + тип), и если
структура ясна — прямой запрос по person_id + type (без гибрида); гибрид только когда
структурно не разобрать, либо для фактов «Я» (у них тип не хранится) — внутри моих фактов
со строгим реранком. `person_ids` / `subject_self` сужают гибрид; `trace` — колбэк шагов.

Graceful: нет ключа Voyage → только FTS; сбой Haiku → порядок RRF; сбой БД → [].
"""
from __future__ import annotations
from core import cat_blocks, cats_gate
from core.owner import require_owner

import asyncio
import json
import logging
import os
import re
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Sequence, Tuple

import sqlalchemy as sa

from core.claude_client import ask_claude
from core.db import get_engine
from core.people import owner_fact, person_label
from core.rag import _embed, _vec_literal
from core.repos.memories_table import memories
from core.memory_mcp_scope import exc_name
from core.repos.pg_memory_repo import Memory, _row_to_memory

logger = logging.getLogger("core.memory_search")

FTS_TOP = 20
VEC_TOP = 20
RRF_K = 60
RERANK_MAX_CANDIDATES = 25
DEFAULT_K = 5

# Служебные и вопросительные слова: в FTS-запросе только шум. «не» нарочно тут же —
# русская конфигурация и так считает его стоп-словом; негацию («что я не ем»)
# несёт вектор, поэтому поиск всегда гибридный.
_STOP = {
    "про", "о", "об", "и", "не", "это", "что", "как", "из", "по", "для", "на", "в",
    "с", "к", "у", "за", "от", "я", "мне", "мой", "моя", "мои", "ли", "а", "но",
    "или", "когда", "где", "кто", "какой", "какая", "какие", "есть", "был", "была",
    "было", "были", "меня", "мы", "ты", "он", "она", "они",
}
_WORD_RE = re.compile(r"\w+", re.UNICODE)

# Единые фильтры чтения. `fact_text <> ''` — tombstone («Стереть»: текст очищен,
# ключ + review_status='rejected' остаются). review_status='confirmed' уже режет
# tombstone, второе условие — страховка на случай ручной правки статуса.
_FILTERS = """
    is_current = true
    AND is_archived = false
    AND review_status = 'confirmed'
    AND fact_text <> ''
    AND NOT EXISTS (SELECT 1 FROM people p
                    WHERE p.id = memories.person_id AND p.status = 'rejected')
    AND COALESCE(memories.cat_id, 0) <> ALL(CAST(:hidden_cats AS bigint[]))
    AND (CAST(:moved_cats AS text) = '' OR memories.person_id IS NOT NULL OR COALESCE(memories.category, '') <> :moved_cats)
"""


def filters_sql(params: dict, user_id: str) -> str:
    """What every read of facts applies; facts of a removed cat card are out. Fills `params`."""
    params["hidden_cats"] = cats_gate.hidden_ids(user_id)
    params["moved_cats"] = cats_gate.moved_category(user_id)
    return _FILTERS


@dataclass
class Hit:
    memory_id: int
    score: float                      # RRF-сумма (после реранка — всё равно RRF, позиция = порядок)
    memory: Optional[Memory] = None   # заполняется после загрузки строк
    fts_rank: Optional[int] = None    # 1-based позиция в FTS-выдаче
    vec_rank: Optional[int] = None    # 1-based позиция в векторной выдаче
    vec_score: Optional[float] = None  # cosine similarity
    reranked: bool = False
    topic: Optional[str] = None       # полка (#467): код темы и раздела, где лежит факт
    section: Optional[str] = None
    section_name: str = ""


Trace = Callable[[str, dict], None]


def fts_query(query: str) -> str:
    """Запрос → строка для to_tsquery('russian', …): слова через ' | '.
    Сырые слова (без нашего падежного стеммера — иначе двойной стемминг), без
    стоп-слов. Только \\w+, так что инъекции в синтаксис tsquery невозможны."""
    words: List[str] = []
    seen = set()
    for w in _WORD_RE.findall((query or "").lower()):
        if len(w) < 2 or w in _STOP or w in seen:
            continue
        seen.add(w)
        words.append(w)
    return " | ".join(words)


def _scope_sql(scope: str, params: dict, user_id: str) -> str:
    sql = ""
    if scope and scope != "global":
        sql += " AND (scope = :scope OR scope = 'global')"
        params["scope"] = scope
    sql += " AND user_id = :uid"
    params["uid"] = require_owner(user_id)
    return sql


def _person_sql(person_ids: Optional[Sequence[int]], params: dict, subject_self: bool = False,
                cat_ids: Optional[Sequence[int]] = None) -> str:
    """person_ids — только факты этих людей; cat_ids — только факты этих котов (оба набора — «или»: имя совпало
    и с человеком, и с котом); subject_self — только факты владельца: без person_id ЛИБО привязанные к карточке «Я»."""
    if subject_self:
        return (" AND (person_id IS NULL OR EXISTS (SELECT 1 FROM people s "
                "WHERE s.id = memories.person_id AND s.user_id = memories.user_id AND s.is_self))")
    conds = []
    if person_ids:
        params["pids"] = [int(p) for p in person_ids]
        conds.append("person_id = ANY(:pids)")
    if cat_ids:
        params["cids"] = [int(c) for c in cat_ids]
        conds.append("cat_id = ANY(:cids)")
    return (" AND (" + " OR ".join(conds) + ")") if conds else ""


def _fts_leg(query: str, scope: str, user_id: str, person_ids, n: int, subject_self: bool = False,
             cat_ids=None, topics=None) -> List[int]:
    tsq = fts_query(query)
    if not tsq:
        return []
    params: dict = {"tsq": tsq, "n": n}
    extra = _scope_sql(scope, params, user_id) + _person_sql(person_ids, params, subject_self, cat_ids)
    if topics is not None:
        extra += topics.sql(params, user_id)
    sql = sa.text(f"""
        SELECT id FROM memories, to_tsquery('russian', :tsq) q
        WHERE fts @@ q AND {filters_sql(params, user_id)} {extra}
        ORDER BY ts_rank(fts, q) DESC, id DESC
        LIMIT :n
    """)
    try:
        with get_engine().connect() as conn:
            return [r[0] for r in conn.execute(sql, params).all()]
    except Exception as e:
        logger.warning("memory_search FTS failed: %s", exc_name(e, topics is not None))
        return []


def _vector_leg(query: str, scope: str, user_id: str, person_ids, n: int, subject_self: bool = False,
                cat_ids=None, topics=None) -> List[tuple]:
    """[(id, cosine_similarity)] по убыванию близости."""
    vecs = _embed(query, input_type="query")
    if not vecs:
        return []
    params: dict = {"q": _vec_literal(vecs[0]), "n": n}
    extra = _scope_sql(scope, params, user_id) + _person_sql(person_ids, params, subject_self, cat_ids)
    if topics is not None:
        extra += topics.sql(params, user_id)
    sql = sa.text(f"""
        SELECT id, 1 - (embedding <=> CAST(:q AS vector)) AS score
        FROM memories
        WHERE embedding IS NOT NULL AND {filters_sql(params, user_id)} {extra}
        ORDER BY embedding <=> CAST(:q AS vector)
        LIMIT :n
    """)
    try:
        with get_engine().connect() as conn:
            return [(r[0], float(r[1])) for r in conn.execute(sql, params).all()]
    except Exception as e:
        logger.warning("memory_search vector failed: %s", exc_name(e, topics is not None))
        return []


def _load(ids: List[int], user_id: str) -> Dict[int, Memory]:
    if not ids:
        return {}
    q = sa.select(memories).where(memories.c.id.in_(ids), memories.c.user_id == require_owner(user_id))
    with get_engine().connect() as conn:
        rows = conn.execute(q).fetchall()
    return {int(r.id): _row_to_memory(r) for r in rows}


async def load_shown(ids: List[int], user_id: str) -> Dict[int, Memory]:
    """The facts of an answer by their ids, to show them again. A negative id is a fact of the cat app, asked there."""
    found = await asyncio.to_thread(_load, [i for i in ids if i > 0], user_id)
    away = {i for i in ids if i < 0}
    if away:
        from core import memory_domains
        from core.config import config
        owner = config.cats_api_owner_user_id            # only the owner is ever answered from the app
        facts, _ = await memory_domains.cat_facts(owner, None)
        for f in facts:
            i = -int(f["id"])
            if i in away:
                found[i] = _app_memory(f, f.get("cat_id"), owner)
    return found


def rrf_fuse(fts_ids: Sequence[int], vec: Sequence[tuple], k: int = RRF_K) -> List[Hit]:
    """Reciprocal Rank Fusion. Возвращает Hit без Memory (грузится позже)."""
    by_id: Dict[int, Hit] = {}

    def _hit(i: int) -> Hit:
        if i not in by_id:
            by_id[i] = Hit(memory_id=i, score=0.0)
        return by_id[i]

    for rank, i in enumerate(fts_ids, 1):
        h = _hit(i)
        h.fts_rank = rank
        h.score += 1.0 / (k + rank)
    for rank, (i, sc) in enumerate(vec, 1):
        h = _hit(i)
        h.vec_rank = rank
        h.vec_score = sc
        h.score += 1.0 / (k + rank)
    return sorted(by_id.values(), key=lambda h: (-h.score, -h.memory_id))


# ── Haiku-реранк ──────────────────────────────────────────────────────────────

_RERANK_SYSTEM = (
    "Ты ранжируешь кандидатов поиска по личным заметкам пользователя (🧠 Память). "
    "Дан запрос и кандидаты с полями id/факт/категория/связь. Факты о людях "
    "начинаются с имени человека. Категория и связь — контекст, которого не хватает "
    "самому тексту: например категория «🐾 Коты» рядом со словом «тучка» — кличка "
    "питомца.\n"
    "ЖЁСТКИЕ ПРАВИЛА:\n"
    "1. Отрицание в запросе и утверждение в факте (или наоборот) = НЕрелевантно: "
    "на «что я не ем» факт «люблю рыбу» не подходит; на «что любит X» факт «X не любит …» не подходит.\n"
    "2. Факт о другом человеке, чем в запросе, = нерелевантно. Если в запросе нет "
    "человека, а факт про конкретного другого человека — тоже нерелевантно.\n"
    "3. Совпадение слова недостаточно: нужен тот же смысл. Лучше вернуть меньше "
    "или [] — пустой ответ лучше неверного.\n"
    "Верни ТОЛЬКО JSON-массив id релевантных кандидатов, от самого релевантного "
    "к менее релевантному, не больше N штук. Если релевантных нет — []. Никакого "
    "текста до или после JSON, никакого markdown."
)


def _candidate_line(m: Memory) -> str:
    parts = [f"id={m.id}", f'факт="{owner_fact(m.fact, m.related_to, m.person_id)}"']
    if m.category:
        parts.append(f'категория="{m.category}"')
    if m.related_to:
        parts.append(f'связь="{m.related_to}"')
    return " ".join(parts)


async def rerank(query: str, hits: List[Hit], top_n: int, hint: str = "", trace: Optional[Trace] = None) -> List[Hit]:
    """Haiku упорядочивает/отсекает кандидатов. Валидный `[]` = «ничего
    релевантного» → []. Сбой Haiku/битый JSON → порядок RRF (top_n)."""
    if not hits:
        return []
    cands = hits[:RERANK_MAX_CANDIDATES]
    prompt = (
        f"Запрос пользователя: {query!r}\nN = {top_n}\n"
        + (f"Разбор запроса: {hint}\n" if hint else "")
        + "\nКандидаты:\n"
        + "\n".join(_candidate_line(h.memory) for h in cands)
    )
    try:
        raw = await ask_claude(
            prompt=prompt, system=_RERANK_SYSTEM,
            role="memory_rerank", max_tokens=120, temperature=0,
        )
        cleaned = (raw or "").strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
        ids = json.loads(cleaned)
        if not isinstance(ids, list):
            raise ValueError("rerank JSON is not a list")
    except Exception as e:
        logger.warning("memory_search rerank failed (%s) → RRF order", e)
        if trace:
            try:
                trace("rerank_failed", {"reason": type(e).__name__})
            except Exception:
                pass
        return hits[:top_n]
    by_id = {str(h.memory.id): h for h in cands}
    out: List[Hit] = []
    for i in ids:
        h = by_id.pop(str(i), None)
        if h is not None:
            h.reranked = True
            out.append(h)
        if len(out) >= top_n:
            break
    return out


# ── Публичный API ─────────────────────────────────────────────────────────────

async def hybrid_search(
    query: str,
    user_id: str = "",
    scope: str = "",
    k: int = DEFAULT_K,
    do_rerank: bool = True,
    person_ids: Optional[Sequence[int]] = None,
    trace: Optional[Trace] = None,
    subject_self: bool = False,
    hint: str = "",
    cat_ids: Optional[Sequence[int]] = None,
    topics=None,
) -> List[Hit]:
    """FTS top-20 + vector top-20 → RRF → [Haiku-реранк] → top-k.

    `topics` (core.memory_mcp_scope.TopicScope) — фильтр тем MCP (ADR-0048): условие подмешано в оба запроса ДО top-k;
    при нём запрос и тексты в лог не пишутся."""
    query = (query or "").strip()
    if not query:
        return []

    def _t(step: str, data: dict) -> None:
        if trace:
            try:
                trace(step, data)
            except Exception:  # трейс не должен ронять поиск
                pass

    fts_ids, vec = await asyncio.gather(
        asyncio.to_thread(_fts_leg, query, scope, user_id, person_ids, FTS_TOP, subject_self, cat_ids, topics),
        asyncio.to_thread(_vector_leg, query, scope, user_id, person_ids, VEC_TOP, subject_self, cat_ids, topics),
    )
    hits = rrf_fuse(fts_ids, vec)
    _t("legs", {"fts": list(fts_ids), "vec": [i for i, _ in vec], "vec_scores": [sc for _, sc in vec]})
    if not hits:
        return []
    loaded = await asyncio.to_thread(_load, [h.memory_id for h in hits], user_id)
    final: List[Hit] = []
    for h in hits:
        m = loaded.get(h.memory_id)
        if m is None:   # строка исчезла/сменилась между запросами
            continue
        h.memory = m
        final.append(h)
    _t("rrf", {"ids": [h.memory.id for h in final]})
    if do_rerank:
        final = await rerank(query, final, k, hint, trace)
        _t("rerank", {"ids": [h.memory.id for h in final]})
    else:
        final = final[:k]
    if topics is None:
        logger.info(
            "hybrid_search: q=%r rerank=%s ids=%s", query[:60], do_rerank,
            [(h.memory.id, round(h.score, 4), h.fts_rank, h.vec_rank) for h in final],
        )
    else:
        logger.info("hybrid_search (mcp): n=%d", len(final))     # без запроса и без текстов
    return final


async def search_memories(query: str, **kw) -> List[Memory]:
    """Удобная обёртка: только Memory, без метаданных."""
    return [h.memory for h in await hybrid_search(query, **kw)]


# ── Подсказки по объекту (покупка «как обычно», предпочтения списков): тот же гибридный путь, что у вопросов ───────

_NEGATIVE = re.compile(r"\bне\b|\bни\b|ненавид|терпеть не|бесит|раздража|нельзя|избега|боится|никогда", re.I)


async def object_facts(obj: str, user_id: str = "", k: int = 3, positive_only: bool = True) -> List[Memory]:
    """Факты ВЛАДЕЛЬЦА по объекту («молоко», «орехи»): FTS + вектор → RRF, без реранка (дёшево: один эмбеддинг запроса).
    Берутся только факты с лексическим совпадением (FTS): вектор всегда найдёт «ближайший», даже нерелевантный.
    positive_only: «не ем X», «ненавижу X», «аллергия на X» не должны превращаться в «как обычно X» — такие отбрасываются.
    Фильтры чтения общие (confirmed, не tombstone, не rejected-человек); факты других людей не берутся (subject_self)."""
    obj = (obj or "").strip()
    if len(obj) < 2:
        return []
    hits = await hybrid_search(obj, user_id=user_id, k=max(k * 4, 8), do_rerank=False, subject_self=True)
    out: List[Memory] = []
    for h in hits:
        m = h.memory
        if h.fts_rank is None or m is None or not (m.fact or "").strip():
            continue
        if positive_only:
            t = m.fact
            if _NEGATIVE.search(t) or query_parse.fact_type_from_text(t) in (query_parse.DISLIKES, query_parse.IMPORTANT):
                continue
        out.append(m)
        if len(out) >= k:
            break
    return out


# ── Этап 2: понимание вопроса до поиска ───────────────────────────────────────

from core import query_parse  # noqa: E402  (после определения Hit/гибрида — нет циклов)

DIRECT_LIMIT = 20
_TYPE_SQL = "COALESCE(substring(key_name from '^person_[0-9]+_([a-z]+)_[0-9a-f]{8}$'), 'other')"
_CAT_TYPE_SQL = "COALESCE(substring(key_name from '^cat_[0-9]+_([a-z]+)_[0-9a-f]{8}$'), 'other')"


@dataclass
class Group:
    """Блок результата: один человек или кот (тёзки → несколько блоков) либо общий набор (оба id пусты)."""
    label: str = ""
    person_id: Optional[int] = None
    cat_id: Optional[int] = None
    hits: List[Hit] = field(default_factory=list)
    birthday: str = ""        # «ДР: 05.03» (intent=birthday)
    truncated: List[dict] = field(default_factory=list)   # полка: разделы, которые не влезли в потолок (#467)


@dataclass
class Result:
    route: str                # shelf | direct | birthday | hybrid | hybrid_self | hybrid_person | hybrid_cat | unknown_person | none
    kind: str                 # facts | birthday | none | unknown_person
    subject: str              # self | person | cat | ambiguous | unknown_person | unclear
    types: Tuple[str, ...] = ()
    groups: List[Group] = field(default_factory=list)
    unknown_name: str = ""
    shelf: bool = False       # ответ прочитан полкой по разделам (route == "shelf")
    also: List[Hit] = field(default_factory=list)   # «ещё нашлось» (#477): совпадения по словам вопроса вне прочитанной полки

    @property
    def hits(self) -> List[Hit]:
        return [h for g in self.groups for h in g.hits]

    @property
    def memories(self) -> List[Memory]:
        return [h.memory for h in self.hits]


def understanding_enabled() -> bool:
    return os.environ.get("MEMORY_QUERY_UNDERSTANDING", "1").strip().lower() not in ("0", "false", "off", "no")


def _resolve_people(user_id: str, mentions: List[str]) -> List[Dict]:
    from core.repos import pg_people_repo as prepo
    return prepo.resolve(user_id, mentions)


def _word_in_facts(user_id: str, word: str, topics=None) -> bool:
    """Слово встречается в подтверждённых фактах владельца → это скорее предмет, а не неизвестный человек."""
    tsq = fts_query(word)
    if not tsq:
        return False
    params: dict = {"tsq": tsq}
    extra = _scope_sql("", params, user_id)
    if topics is not None:
        extra += topics.sql(params, user_id)
    sql = sa.text(f"SELECT 1 FROM memories, to_tsquery('russian', :tsq) q "
                  f"WHERE fts @@ q AND {filters_sql(params, user_id)} {extra} LIMIT 1")
    try:
        with get_engine().connect() as conn:
            return conn.execute(sql, params).first() is not None
    except Exception:
        return True       # при сомнении не объявляем «такого человека нет»


def _resolve_cats(user_id: str, mentions: List[str], quiet: bool = False) -> List[Dict]:
    """Коты владельца по упоминанию (имя, клички, падежи). Любой сбой (нет таблицы, БД) — пусто: поиск идёт как раньше."""
    try:
        from core import cats_gate
        return cats_gate.gateway().resolve_cat(user_id, mentions)
    except Exception:
        logger.warning("cat resolve for memory search failed, searching without cats", exc_info=not quiet)
        return []


def _people_labels(person_ids: Sequence[int], user_id: str) -> Dict[int, str]:
    if not person_ids:
        return {}
    with get_engine().connect() as conn:
        rows = conn.execute(sa.text("SELECT id, name, notes, relation, about FROM people WHERE id = ANY(:i) AND user_id = :u"),
                            {"i": [int(i) for i in person_ids], "u": require_owner(user_id)}).all()
    out = {}
    for r in rows:
        if r.relation or r.about:               # «Сёма Лисов — друг, …» (карточка «кто это»)
            out[r.id] = person_label(r.name, r.relation, r.about)
            continue
        note = " ".join((r.notes or "").split())[:40]   # карточки без «кто это» — как раньше
        out[r.id] = f"{r.name} ({note})" if note else r.name
    return out


def effective_type(fact_text: str, stored: str) -> str:
    """Тип факта для выдачи: ТЕКСТ перекрывает тип, поставленный Haiku при импорте, где лексикон сработал
    («не любит X» не бывает likes); где не сработал — остаётся сохранённый тип."""
    return query_parse.fact_type_from_text(fact_text) or stored


# the kind of the section → the type of a fact; the other kinds say nothing about it
_SECTION_TYPE_SQL = ("(SELECT CASE k.code WHEN 'likes' THEN 'likes' WHEN 'dislikes' THEN 'dislikes' "
                     "WHEN 'important' THEN 'important' WHEN 'restriction' THEN 'important' END "
                     "FROM memory_sections s JOIN memory_section_kinds k ON k.id = s.kind_id "
                     "WHERE s.id = memories.section_id)")


def _direct_facts(person_id: int, types: Sequence[str], user_id: str, topics=None) -> List[Memory]:
    """Подтверждённые факты человека нужных типов, важные первыми. Только общие фильтры чтения
    (confirmed, не tombstone, не rejected-человек, is_current, не archived). Тип — по тексту (лексикон),
    а где лексикон молчит — по ключу person_<id>_<type>_<hash>."""
    return _direct_rows("person_id", person_id, _TYPE_SQL, types, user_id, topics)


def _direct_cat_facts(cat_id: int, types: Sequence[str], user_id: str, topics=None) -> List[Memory]:
    """То же для кота: факты с cat_id, тип — по тексту, иначе по ключу cat_<id>_<type>_<hash>."""
    return _direct_rows("cat_id", cat_id, _CAT_TYPE_SQL, types, user_id, topics)


def _direct_rows(col: str, ent_id: int, type_sql: str, types: Sequence[str], user_id: str,
                 topics=None) -> List[Memory]:
    params: dict = {"eid": int(ent_id)}
    extra = _scope_sql("", params, user_id)
    if topics is not None:
        extra += topics.sql(params, user_id)
    sql = sa.text(f"""
        SELECT id, COALESCE({_SECTION_TYPE_SQL}, {type_sql}) AS t FROM memories
        WHERE {col} = :eid AND {filters_sql(params, user_id)} {extra}
        ORDER BY id
    """)
    with get_engine().connect() as conn:
        rows = [(r[0], r[1]) for r in conn.execute(sql, params).all()]
    loaded = _load([i for i, _ in rows], user_id)
    rank = {"important": 0, "likes": 1, "dislikes": 2}
    picked = []
    for i, stored in rows:
        m = loaded.get(i)
        if m is None:
            continue
        t = effective_type(m.fact, stored)
        if t in types:
            picked.append((rank.get(t, 3), i, m))
    picked.sort(key=lambda x: (x[0], x[1]))
    return [m for _, _, m in picked[:DIRECT_LIMIT]]


def _all_cats(user_id: str) -> List[Dict]:
    """«What may the cats not eat»: every cat. A silent app with no snapshot is said by one block of the answer."""
    from core import cats_gate
    try:
        return [c for c in cats_gate.gateway().list_cats(user_id) if c["status"] == "confirmed"]
    except cats_gate.CatsError:
        return [{"id": 0, "name": "Коты"}]


def _app_memory(f: Dict, cid: Optional[int], user_id: str) -> Memory:
    """A fact of the cat app as a line of an answer. Its id is negative: no action of Memory can reach a row by it."""
    return Memory(id=str(-int(f["id"])), fact=f["text"], category="🐾 Коты", cat_id=cid, user_id=user_id, date=f.get("date") or "")


async def cat_group(user_id: str, scope, cat: Optional[Dict], types: Sequence[str] = ()) -> "Group":
    """The facts of one cat (None: about all cats) from the cat app, as a block of an answer."""
    from core import memory_domains
    cid = cat["id"] if cat else None
    found, skipped = await memory_domains.cat_facts(user_id, scope, cat_id=cid or None)
    if skipped:
        found = [{"id": 0, "text": "Приложение котов сейчас не отвечает: посмотреть не могу.", "date": ""}]
    else:
        if cat is None:
            found = [f for f in found if f.get("cat_id") is None]
        if types:
            found = [f for f in found if effective_type(f["text"], f.get("type") or "") in types]
    hits = [Hit(memory_id=-int(f["id"]), score=0.0, memory=_app_memory(f, cid, user_id)) for f in found[:DIRECT_LIMIT]]
    return Group(label=cat["name"] if cat else "общее про котов", cat_id=cid, hits=hits)


async def _cats_elsewhere(plan, user_id: str, scope, topics, hint: str, hybrid) -> "Result":
    """A question about a cat while the cats live in their app: people here, cats from the app. A silent app is said in
    the answer itself, never an empty one. A domain fact has a negative id: no action of Memory can reach a row by it."""
    from core import memory_domains
    groups: List[Group] = []
    if plan.people:
        ids = [p["id"] for p in plan.people]
        labels = await asyncio.to_thread(_people_labels, ids, user_id)
        found = await hybrid("hybrid_person", plan.subject, plan.types, person_ids=ids, hint=hint)
        for p in plan.people:
            hits = [h for g in found.groups for h in g.hits if h.memory.person_id == p["id"]]
            groups.append(Group(label=labels.get(p["id"], p["name"]), person_id=p["id"], hits=hits))
    elif not plan.cats:                      # the word «cat» and no name: the owner's own facts may hold the answer too
        found = await hybrid("hybrid", plan.subject, plan.types, hint=hint)
        groups += [Group(label="в Памяти", hits=g.hits) for g in found.groups if g.hits]
    for c in plan.cats or await asyncio.to_thread(_all_cats, user_id):
        groups.append(await cat_group(user_id, topics or scope, c, plan.types))
    general = await cat_group(user_id, topics or scope, None, plan.types)
    if general.hits and not (general.hits[0].memory.id == "0" and any(g.cat_id for g in groups)):   # a silent app is said once
        groups.append(general)
    return Result(route="direct", kind="facts" if any(g.hits for g in groups) else "none", subject=plan.subject,
                  types=plan.types, groups=groups)


def _hint_for(plan) -> str:
    bits = [f"субъект={plan.subject}"]
    if plan.types:
        bits.append("тип=" + "/".join(plan.types))
    if plan.negated:
        bits.append("в запросе есть отрицание")
    return ", ".join(bits)


def _shelf_groups(user_id: str, plan, scope, query: str) -> List[Group]:
    """Полки субъектов вопроса: один блок на человека / кота / владельца (тёзки — разные блоки). Пустые полки не возвращаются."""
    from core import memory_shelf as shelf
    words = query_parse.tokens(query)
    hint = plan.hint
    subjects: List[Tuple[shelf.Subject, str]] = []
    if plan.subject == "self" or (plan.subject == "unclear" and not plan.people and not plan.cats):
        subjects.append((shelf.Subject("self"), ""))
    else:
        labels = _people_labels([p["id"] for p in plan.people], user_id)
        subjects += [(shelf.Subject("person", p["id"]), labels.get(p["id"], p["name"])) for p in plan.people]
        subjects += [(shelf.Subject("cat", c["id"]), c["name"]) for c in plan.cats]
    groups: List[Group] = []
    for subj, label in subjects:
        asked = shelf.asked_sections(subj, hint, plan.types)
        read = shelf.read(user_id, subj, scope, topics=hint.topics, asked=asked, words=words)
        if not read.facts:
            continue
        loaded = _load([f.id for f in read.facts], user_id)
        hits = [Hit(memory_id=f.id, score=0.0, memory=loaded[f.id], topic=f.topic, section=f.section,
                    section_name=f.section_name) for f in read.facts if f.id in loaded]
        groups.append(Group(label=label, person_id=subj.id if subj.kind == "person" else None,
                            cat_id=subj.id if subj.kind == "cat" else None, hits=hits, truncated=read.truncated))
    return groups


def also_hits(user_id: str, scope, words, hint, only: Optional[str] = None) -> List[Hit]:
    """«Ещё нашлось» (#477) как попадания с темой и разделом: общий код для MCP и всего, что читает полку."""
    from core import memory_shelf as shelf
    found = shelf.also_found(user_id, scope, words, hint, only=only)
    loaded = _load([f.id for f in found], user_id)
    return [Hit(memory_id=f.id, score=0.0, memory=loaded[f.id], topic=f.topic, section=f.section, section_name=f.section_name)
            for f in found if f.id in loaded]


async def _shelf_result(plan, user_id: str, scope, query: str) -> Optional[Result]:
    """Тема и субъект известны → полка по разделам (#467); иначе None, и поиск идёт как раньше.
    Владелец: нужна тема (без темы — гибрид внутри моих фактов). Человек и кот: вся карточка, если вопрос не про тип без темы
    («что любит X» — прямой запрос по типу, как раньше). День рождения — как раньше."""
    hint = plan.hint
    if plan.intent == "birthday":
        return None
    own = plan.subject == "self" or (plan.subject == "unclear" and not plan.people and not plan.cats)
    if own:
        if not hint.topics:
            return None
    elif plan.subject in ("person", "ambiguous", "cat"):
        if plan.types and not hint:
            return None
    else:
        return None
    groups = await asyncio.to_thread(_shelf_groups, user_id, plan, scope, query)
    if not groups:
        return None
    also: List[Hit] = []
    if own:                                              # чужая карточка читается целиком: «другой полки» у неё нет
        also = await asyncio.to_thread(also_hits, user_id, scope, query_parse.tokens(query), hint)
    return Result(route="shelf", kind="facts", subject="self" if own else plan.subject, types=plan.types, groups=groups,
                  shelf=True, also=also)


async def answer(query: str, user_id: str = "", scope: str = "", k: int = DEFAULT_K,
                 do_rerank: bool = True, trace: Optional[Trace] = None, topics=None, shelves: bool = False) -> Result:
    """Обёртка над `_answer`: после ответа отдаёт трассе событие «result» (маршрут, субъект, итоговые id) — только id.
    `shelves=True` (MCP, #467): субъект и тема известны → чтение полкой по разделам; остальным вызовам всё как раньше."""
    res = await _answer(query, user_id=user_id, scope=scope, k=k, do_rerank=do_rerank, trace=trace, topics=topics,
                        shelves=shelves)
    if trace:
        try:
            trace("result", {"route": res.route, "kind": res.kind, "subject": res.subject, "types": list(res.types),
                             "ids": [int(h.memory.id) for h in res.hits]})
        except Exception:
            pass
    return res


async def _answer(query: str, user_id: str = "", scope: str = "", k: int = DEFAULT_K,
                  do_rerank: bool = True, trace: Optional[Trace] = None, topics=None, shelves: bool = False) -> Result:
    """Единая точка входа информационного поиска: понять вопрос → прямой запрос ИЛИ гибрид.

    Прямой путь (субъект-человек + тип, либо ДР): без Voyage и Haiku; пусто → kind='none'
    («не знаю»), а НЕ похожие факты. «Я» → гибрид внутри моих фактов со строгим реранком.
    Неясно → обычный гибрид этапа 1."""
    query = (query or "").strip()
    if not query:
        return Result(route="none", kind="none", subject="unclear")

    def _t(step: str, data: dict) -> None:
        if trace:
            try:
                trace(step, data)
            except Exception:
                pass

    async def _hybrid(route: str, subject: str, types=(), **kw) -> Result:
        hits = await hybrid_search(query, user_id=user_id, scope=scope, k=k, do_rerank=do_rerank,
                                   trace=trace, topics=topics, **kw)
        kind = "facts" if hits else "none"
        return Result(route=route, kind=kind, subject=subject, types=tuple(types),
                      groups=[Group(hits=hits)] if hits else [])

    if not understanding_enabled():
        return await _hybrid("hybrid", "unclear")

    plan = await asyncio.to_thread(
        query_parse.parse, query,
        lambda cand: _resolve_people(user_id, cand),
        lambda w: _word_in_facts(user_id, w, topics),
        lambda cand: _resolve_cats(user_id, cand, topics is not None),
    )
    _t("parse", {"subject": plan.subject, "types": list(plan.types), "intent": plan.intent,
                 "people": [p["id"] for p in plan.people], "cats": [c["id"] for c in plan.cats]})
    hint = _hint_for(plan)

    if cats_gate.elsewhere(user_id) and (plan.cats or cat_blocks.about_cats(query)):   # asked of the cat app (ADR-0080)
        return await _cats_elsewhere(plan, user_id, scope, topics, hint, _hybrid)

    if plan.subject == "unknown_person":
        return Result(route="unknown_person", kind="unknown_person", subject=plan.subject,
                      types=plan.types, unknown_name=plan.unknown_name)

    if shelves and topics is not None:
        shelved = await _shelf_result(plan, user_id, topics, query)
        if shelved is not None:
            _t("shelf", {"ids": [h.memory.id for h in shelved.hits], "truncated": sum(len(g.truncated) for g in shelved.groups)})
            return shelved

    if plan.subject in ("person", "ambiguous", "cat"):
        labels = await asyncio.to_thread(_people_labels, [p["id"] for p in plan.people], user_id)
        if plan.intent == "birthday" and plan.people and topics is not None and not topics.allows_people:
            return Result(route="none", kind="none", subject=plan.subject)   # тема «Люди» закрыта и для ДР
        if plan.intent == "birthday" and plan.people:        # у кота ДР не хранится: только блоки людей
            from core.people import birthday_context
            groups = [Group(label=labels.get(p["id"], p["name"]), person_id=p["id"],
                            birthday=birthday_context(p["birthday"], p["birthday_year_known"]))
                      for p in plan.people]
            has = any(g.birthday for g in groups)
            return Result(route="birthday", kind="birthday" if has else "none", subject=plan.subject,
                          groups=groups)
        if plan.types:
            groups = []
            for p in plan.people:
                mems = await asyncio.to_thread(_direct_facts, p["id"], plan.types, user_id, topics)
                groups.append(Group(label=labels.get(p["id"], p["name"]), person_id=p["id"],
                                    hits=[Hit(memory_id=int(m.id), score=0.0, memory=m) for m in mems]))
            for c in plan.cats:                                  # блоки котов — после блоков людей
                mems = await asyncio.to_thread(_direct_cat_facts, c["id"], plan.types, user_id, topics)
                groups.append(Group(label=c["name"], cat_id=c["id"],
                                    hits=[Hit(memory_id=int(m.id), score=0.0, memory=m) for m in mems]))
            _t("direct", {"ids": [h.memory.id for g in groups for h in g.hits]})
            any_hits = any(g.hits for g in groups)
            return Result(route="direct", kind="facts" if any_hits else "none", subject=plan.subject,
                          types=plan.types, groups=groups)
        # субъект ясен, тип нет → гибрид только внутри фактов этого человека / кота (или обоих при совпадении имён)
        return await _hybrid("hybrid_person" if plan.people else "hybrid_cat", plan.subject, plan.types,
                             person_ids=[p["id"] for p in plan.people] or None,
                             cat_ids=[c["id"] for c in plan.cats] or None, hint=hint)

    if plan.subject == "self":
        return await _hybrid("hybrid_self", "self", plan.types, subject_self=True, hint=hint)

    return await _hybrid("hybrid", "unclear", plan.types, hint=hint)
