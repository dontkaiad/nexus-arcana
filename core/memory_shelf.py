"""core/memory_shelf.py — чтение Памяти ПОЛКОЙ: субъект и тема известны → прямой SQL по разделам (ADR-0058, разд. 10, #467).

Ни вектора, ни модели. Порядок разделов задан здесь, в коде, для каждой темы:
  • факты разделов видов `restriction` и `important` спрошенной темы, а также разделы из `NEVER_CUT`, отдаются ВСЕГДА и
    первыми: потолок на них не действует;
  • затем разделы, о которых спросили; затем остальные в порядке темы;
  • остальные режутся по потолку `CEILING` (символов текста фактов); что не влезло, попадает в `truncated` (раздел и сколько
    фактов не вошло). Слова вопроса сортируют факты внутри раздела, но ничего не выбрасывают.

Фильтры чтения (`memory_search.filters_sql`) и условие области (`scope.sql`) подмешаны в КАЖДЫЙ запрос, поэтому закрытые
темы не выходят ни одним путём: ни полкой, ни картой, ни счётчиком. Тексты и запросы в журнал не пишутся.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

import sqlalchemy as sa

from core import cats_gate
from core.db import get_engine
from core.memory_mcp_scope import exc_name

logger = logging.getLogger("core.memory_shelf")

CEILING = 8000                       # символов текста фактов на один блок сверх того, что не режется
HARD_KINDS = ("restriction", "important")

# Темы владельца (остальные — карточки людей и котов)
PERSON_TOPIC = "person"
CAT_TOPIC_PREFIXES = ("cat_", "cats_")

# Порядок разделов внутри темы; разделы, которых тут нет, идут следом в порядке справочника.
SECTION_ORDER: Dict[str, Tuple[str, ...]] = {
    "food": ("allergies", "dislikes", "habits", "likes", "general"),
    "health": ("allergies", "conditions", "medication", "doctors", "sleep", "general"),
    "communication": ("talk", "work_with", "never", "routing", "general"),
    "work": ("current", "plans", "skills", "likes", "dislikes", "general"),
    "home": ("where", "with_whom", "habits", "things", "general"),
    PERSON_TOPIC: ("who", "important", "health", "food", "work", "lives", "likes", "dislikes", "character", "history",
                   "general"),
}
# Не режутся, кроме видов restriction / important: «не ест» (вид dislikes) — это запрет в еде; «кто это» — первое, что нужно знать
NEVER_CUT_EXTRA = {"food.dislikes", f"{PERSON_TOPIC}.who"}
NEVER_CUT_TOPICS = {"communication"}           # тема «Общение» отдаётся целиком

# Что значит тема владельца для карточки человека / кота: какие разделы спрошенные
PERSON_SECTIONS_BY_TOPIC = {"food": ("food",), "health": ("health",), "work": ("work",), "home": ("lives",)}
CAT_TOPICS_BY_TOPIC = {"food": ("cat_care",), "health": ("cat_health",)}


@dataclass
class ShelfFact:
    id: int
    text: str
    topic: Optional[str]
    section: Optional[str]
    section_name: str
    kind: str
    never_cut: bool                 # не режется потолком
    order: tuple
    lead: bool = False              # идёт первой: запреты, «кто это», тема «Общение»
    offer_unasked: bool = True      # false: только прямому вопросу, в первый вызов агента (bootstrap) не идёт


@dataclass
class Shelf:
    facts: List[ShelfFact] = field(default_factory=list)
    truncated: List[dict] = field(default_factory=list)       # [{topic, section, name, omitted}]


@dataclass(frozen=True)
class Subject:
    kind: str                       # self | person | cat
    id: Optional[int] = None


def _subject_sql(subject: Subject, params: dict) -> str:
    if subject.kind == "self":
        return (" AND memories.cat_id IS NULL AND (memories.person_id IS NULL OR EXISTS "
                "(SELECT 1 FROM people sp WHERE sp.id = memories.person_id AND sp.user_id = memories.user_id AND sp.is_self))")
    if subject.kind == "person":
        params["sid"] = int(subject.id)
        return " AND memories.person_id = :sid"
    params["sid"] = int(subject.id)
    return " AND memories.cat_id = :sid"


def fetch(user_id: str, subject: Subject, scope, topics: Optional[Sequence[str]] = None) -> List[ShelfFact]:
    """Все видимые факты субъекта (для владельца — только названных тем) с разделом, темой и видом раздела. Порядок не задан."""
    from core import memory_search as ms
    params: dict = {"uid": user_id}
    cond = _subject_sql(subject, params) + scope.sql(params, user_id)
    if subject.kind == "self":
        params["tops"] = list(topics or [])
        cond += " AND t.code = ANY(CAST(:tops AS text[]))"          # без раздела (t IS NULL) полке владельца не принадлежит
    sql = sa.text(f"""
        SELECT memories.id, memories.fact_text, t.code AS tcode, t.sort AS tsort, s.code AS scode, s.name AS sname,
               s.sort AS ssort, s.single_current AS single, k.code AS kind, memories.offer_unasked AS offer
        FROM memories
        LEFT JOIN memory_sections s ON s.id = memories.section_id
        LEFT JOIN memory_topics t ON t.id = s.topic_id
        LEFT JOIN memory_section_kinds k ON k.id = s.kind_id
        WHERE memories.user_id = :uid AND {ms.filters_sql(params, user_id)} {cond}
        ORDER BY memories.id
    """)
    try:
        with get_engine().connect() as conn:
            rows = conn.execute(sql, params).all()
    except Exception as e:  # noqa: BLE001 — только тип: текст ошибки SQLAlchemy несёт параметры
        logger.warning("memory shelf failed: %s", exc_name(e, True))
        return []
    out = []
    for r in rows:
        tcode, scode = r.tcode, r.scode
        kind = r.kind or "fact"
        qual = f"{tcode}.{scode}" if tcode else ""
        lead = kind in HARD_KINDS or qual in NEVER_CUT_EXTRA or tcode in NEVER_CUT_TOPICS
        out.append(ShelfFact(id=int(r.id), text=r.fact_text, topic=tcode, section=scode, section_name=r.sname or "без раздела",
                             kind=kind, never_cut=lead or bool(r.single),          # «где живёт», «работа» — крошечные, но тоже целиком
                             order=(r.tsort if r.tsort is not None else 10 ** 6, r.ssort if r.ssort is not None else 10 ** 6),
                             lead=lead, offer_unasked=bool(r.offer)))
    return out


ALSO_LIMIT = 10                      # «ещё нашлось»: не больше десяти фактов вне прочитанной полки


def also_found(user_id: str, scope, words: Sequence[str], hint, *, only: Optional[str] = None,
               limit: int = ALSO_LIMIT) -> List[ShelfFact]:
    """Факты владельца с ДРУГИХ полок, подходящие под предмет вопроса (#477): «переезд в Европу» читает полку «Быт», а факт про
    Европу лежит в «Работа → планы». Только полнотекстовый поиск (FTS): вектор на этом пути не считается, модель не вызывается.
    Слова темы («переезд», «ужин») совпадением не считаются — ищутся остальные слова вопроса; нет остальных слов → пусто.
    Прочитанная полка (темы вопроса, а при структурном запросе — один раздел) не повторяется. Права те же, что у полки:
    фильтры чтения и условие области подмешаны в запрос, закрытое не выходит."""
    from core import memory_search as ms
    from core import query_parse
    extra = query_parse.subject_words(words, hint)
    tsq = ms.fts_query(" ".join(extra))
    if not tsq or not (hint.topics or only):
        return []
    params: dict = {"uid": user_id, "tsq": tsq, "n": int(limit)}
    cond = _subject_sql(Subject("self"), params) + scope.sql(params, user_id)
    if only:                                                  # прочитан один раздел: остальное той же темы — другая полка
        params["only"] = only
        cond += " AND COALESCE(t.code, '') || '.' || COALESCE(s.code, '') <> :only"
    else:
        params["tops"] = list(hint.topics)
        cond += " AND (t.code IS NULL OR t.code <> ALL(CAST(:tops AS text[])))"
    sql = sa.text(f"""
        SELECT memories.id, memories.fact_text, t.code AS tcode, t.sort AS tsort, s.code AS scode, s.name AS sname,
               s.sort AS ssort, k.code AS kind, memories.offer_unasked AS offer
        FROM memories CROSS JOIN to_tsquery('russian', :tsq) q
        LEFT JOIN memory_sections s ON s.id = memories.section_id
        LEFT JOIN memory_topics t ON t.id = s.topic_id
        LEFT JOIN memory_section_kinds k ON k.id = s.kind_id
        WHERE memories.user_id = :uid AND memories.fts @@ q AND {ms.filters_sql(params, user_id)} {cond}
        ORDER BY ts_rank(memories.fts, q) DESC, memories.id DESC
        LIMIT :n
    """)
    try:
        with get_engine().connect() as conn:
            rows = conn.execute(sql, params).all()
    except Exception as e:  # noqa: BLE001 — только тип: текст ошибки SQLAlchemy несёт параметры
        logger.warning("memory also_found failed: %s", exc_name(e, True))
        return []
    return [ShelfFact(id=int(r.id), text=r.fact_text, topic=r.tcode, section=r.scode, section_name=r.sname or "без раздела",
                      kind=r.kind or "fact", never_cut=False,
                      order=(r.tsort if r.tsort is not None else 10 ** 6, r.ssort if r.ssort is not None else 10 ** 6),
                      offer_unasked=bool(r.offer)) for r in rows]


def asked_sections(subject: Subject, hint, types: Sequence[str] = ()) -> List[str]:
    """Спрошенные разделы в виде «тема.раздел» (для человека тема — «person», для кота — код темы кота)."""
    asked: List[str] = []
    if subject.kind == "person":
        if hint.who:
            asked.append(f"{PERSON_TOPIC}.who")
        if hint.cook:
            asked += [f"{PERSON_TOPIC}.food", f"{PERSON_TOPIC}.likes"]
        if hint.gift:
            asked += [f"{PERSON_TOPIC}.likes", f"{PERSON_TOPIC}.dislikes"]
        for t in hint.topics:
            asked += [f"{PERSON_TOPIC}.{c}" for c in PERSON_SECTIONS_BY_TOPIC.get(t, ())]
        for ty in types:
            if ty in ("likes", "dislikes"):
                asked.append(f"{PERSON_TOPIC}.{ty}")
    elif subject.kind == "cat":
        for t in hint.topics:
            asked += [f"{c}." for c in CAT_TOPICS_BY_TOPIC.get(t, ())]          # «тема.» — вся тема кота
        for ty in types:
            asked.append(f"kind:{ty}")
    else:
        asked += list(hint.sections)
        for ty in types:
            asked.append(f"kind:{ty}")
    return list(dict.fromkeys(asked))


_WORD = re.compile(r"\w+", re.UNICODE)


def _stems(words: Sequence[str]) -> List[str]:
    return [w[:5] for w in words if len(w) >= 3]


def _relevance(text: str, stems: Sequence[str]) -> int:
    t = (text or "").lower().replace("ё", "е")
    return sum(1 for s in stems if s in t)


def _is_asked(f: ShelfFact, asked: Sequence[str]) -> bool:
    q = f"{f.topic}.{f.section}"
    return any(a == q or a == f"kind:{f.kind}" or (a.endswith(".") and q.startswith(a)) for a in asked)


def _section_rank(f: ShelfFact) -> tuple:
    order = SECTION_ORDER.get(f.topic or "", ())
    idx = order.index(f.section) if f.section in order else len(order)
    return (f.order[0], idx, f.order[1])


def arrange(facts: Sequence[ShelfFact], asked: Sequence[str] = (), words: Sequence[str] = (),
            ceiling: Optional[int] = None) -> Shelf:
    """Порядок и потолок. Не режущиеся факты — первыми (в порядке тем и разделов), затем спрошенные, затем остальные."""
    ceiling = CEILING if ceiling is None else ceiling
    stems = _stems(words)
    sections: Dict[Tuple[Optional[str], Optional[str]], List[ShelfFact]] = {}
    for f in facts:
        sections.setdefault((f.topic, f.section), []).append(f)

    def key(item):
        (tcode, scode), fs = item
        f0 = fs[0]
        if f0.lead:
            group = 0
        elif _is_asked(f0, asked):
            group = 1
        else:
            group = 2 if tcode else 3                       # без раздела — в самый конец
        order = SECTION_ORDER.get(tcode or "", ())
        idx = order.index(scode) if scode in order else len(order)
        if group == 0 and tcode == PERSON_TOPIC:             # у человека: кто это → важное → здоровье → еда
            sub = (idx, 0)
        elif group == 0:                                     # у темы владельца: запреты, затем спрошенный раздел, затем остальное
            sub = (0 if f0.kind == "restriction" else 1 if _is_asked(f0, asked) else 2, idx)
        else:
            sub = (0, 0)
        return (group, sub, _section_rank(f0))

    shelf = Shelf()
    used = 0
    exhausted = False
    for (tcode, scode), fs in sorted(sections.items(), key=key):
        fs = sorted(fs, key=lambda f: (-_relevance(f.text, stems), f.id))
        if fs[0].never_cut:                                  # целиком, потолок не считается
            shelf.facts.extend(fs)
            continue
        omitted = 0
        for f in fs:
            if not exhausted and used + len(f.text) <= ceiling:
                shelf.facts.append(f)
                used += len(f.text)
            else:
                exhausted = True
                omitted += 1
        if omitted:
            shelf.truncated.append({"topic": tcode, "section": scode, "name": fs[0].section_name, "omitted": omitted})
    return shelf


def read(user_id: str, subject: Subject, scope, *, topics: Sequence[str] = (), asked: Sequence[str] = (),
         words: Sequence[str] = (), ceiling: Optional[int] = None, only: Optional[str] = None) -> Shelf:
    """Полка субъекта. Владелец — по темам (пусто → ничего); человек и кот — вся карточка. `only` = «тема.раздел» или «тема.»
    (вся тема кота) — структурный запрос читает ровно это."""
    if subject.kind == "self" and not topics:
        return Shelf()
    facts = fetch(user_id, subject, scope, topics)
    if only:                                              # «тема.раздел» — один раздел; «тема.» — вся тема кота
        facts = [f for f in facts if (f"{f.topic}.{f.section}" == only) or (only.endswith(".") and f"{f.topic}.".startswith(only))]
    return arrange(facts, asked, words, ceiling)       # карточка целиком, спрошенное первым


# ── темы и разделы справочника, карта памяти ────────────────────────────────────

def sections_of(topic: str) -> List[str]:
    with get_engine().connect() as conn:
        return [r[0] for r in conn.execute(sa.text(
            "SELECT s.code FROM memory_sections s JOIN memory_topics t ON t.id = s.topic_id WHERE t.code = :t "
            "ORDER BY s.sort, s.id"), {"t": topic}).all()]


def all_topic_codes() -> List[str]:
    with get_engine().connect() as conn:
        return [r[0] for r in conn.execute(sa.text("SELECT code FROM memory_topics ORDER BY sort, id")).all()]


def count_map(user_id: str, scope) -> dict:
    """Карта памяти: темы и разделы владельца с числом фактов, люди и коты с ролью и числом фактов. Только числа и названия
    справочника; считаются те же видимые факты, что и в чтении (закрытое не считается)."""
    from core import memory_search as ms
    from core.people import RELATIONS
    params: dict = {"uid": user_id}
    scope_cond = scope.sql(params, user_id)
    base = f"memories.user_id = :uid AND {ms.filters_sql(params, user_id)} {scope_cond}"
    own = _subject_sql(Subject("self"), params)
    out: dict = {"topics": [], "people": [], "cats": []}
    with get_engine().connect() as conn:
        rows = conn.execute(sa.text(f"""
            SELECT t.code AS tcode, t.name AS tname, s.code AS scode, s.name AS sname, count(*) AS n
            FROM memories JOIN memory_sections s ON s.id = memories.section_id JOIN memory_topics t ON t.id = s.topic_id
            WHERE {base} {own} AND t.code <> '{PERSON_TOPIC}' AND t.code NOT LIKE 'cat%'
            GROUP BY t.code, t.name, t.sort, t.id, s.code, s.name, s.sort, s.id ORDER BY t.sort, t.id, s.sort, s.id"""), params).all()
        by_topic: Dict[str, dict] = {}
        for r in rows:
            t = by_topic.setdefault(r.tcode, {"topic": r.tcode, "name": r.tname, "count": 0, "sections": []})
            t["sections"].append({"section": r.scode, "name": r.sname, "count": int(r.n)})
            t["count"] += int(r.n)
        out["topics"] = list(by_topic.values())
        pr = conn.execute(sa.text(f"""
            SELECT p.id, p.name, p.relation, count(*) AS n FROM memories JOIN people p ON p.id = memories.person_id
            WHERE {base} AND NOT p.is_self AND p.user_id = :uid GROUP BY p.id, p.name, p.relation ORDER BY n DESC, p.id"""),
            params).all()
        out["people"] = [{"name": r.name, "role": RELATIONS.get(r.relation or "", ""), "facts": int(r.n)} for r in pr]
        cards = cats_gate.cards_sql("c", user_id, params)
        cr = conn.execute(sa.text(f"""
            SELECT c.id, c.name, count(*) AS n FROM memories JOIN {cards} ON c.id = memories.cat_id
            WHERE {base} GROUP BY c.id, c.name ORDER BY c.id"""), params).all()
        out["cats"] = [{"name": r.name, "role": "кот", "facts": int(r.n)} for r in cr]
    return out
