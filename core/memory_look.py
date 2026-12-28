"""core/memory_look.py — reading Memory for an agent: facts in blocks «about whom», by shelf or by words.

One reader for the MCP search (outside agents, miniapp/backend/routes/mcp_memory.py) and the agent of the bot (nexus/agent,
ADR-0075). Read only, no model. The scope (core/memory_mcp_scope) says what is open and stands in every query.
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Tuple

import sqlalchemy as sa

from core import cats_gate, memory_search, memory_shelf, query_parse
from core.db import get_engine
from core.memory_mcp_scope import TrustedScope
from core.owner import require_owner
from core.people import RELATIONS, owner_fact

MAX_FACTS = 10


def _labels(user_id: str, person_ids: List[int], cat_ids: List[int]) -> Tuple[Dict[int, str], Dict[int, str], set]:
    """(люди, коты, ids карточки «Я»). Подпись человека — имя и роль («друг»), без заметок и «о человеке»: эти поля свободный текст."""
    people: Dict[int, str] = {}
    selves: set = set()
    cats: Dict[int, str] = {}
    with get_engine().connect() as conn:
        if person_ids:
            for r in conn.execute(sa.text("SELECT id, name, relation, is_self FROM people WHERE user_id = :u AND id = ANY(:i)"),
                                  {"u": user_id, "i": person_ids}).all():
                if r.is_self:
                    selves.add(int(r.id))
                rel = RELATIONS.get(r.relation or "", "")
                people[int(r.id)] = f"{r.name} ({rel})" if rel else str(r.name)
    if cat_ids:
        cats = {int(r["id"]): f"кот {r['name']}" for r in cats_gate.gateway().cards(user_id) if r["id"] in set(cat_ids)}
    return people, cats, selves


def _fact(m) -> Dict[str, Any]:
    return {"id": int(m.id), "text": owner_fact(m.fact, m.related_to, m.person_id),
            "category": m.category, "date": m.date or ""}


def _placement(ids: List[int], user_id: str) -> Dict[int, Tuple[str, str, str]]:
    """id факта → (код темы, код раздела, название раздела): где факт лежит в справочнике. Факт без раздела не в словаре."""
    if not ids:
        return {}
    with get_engine().connect() as conn:
        rows = conn.execute(sa.text(
            "SELECT m.id, t.code AS tcode, s.code AS scode, s.name AS sname FROM memories m "
            "JOIN memory_sections s ON s.id = m.section_id JOIN memory_topics t ON t.id = s.topic_id WHERE m.id = ANY(:i) AND m.user_id = :u"),
            {"i": ids, "u": require_owner(user_id)}).all()
    return {int(r.id): (r.tcode, r.scode, r.sname) for r in rows}


def _number_namesakes(out: List[Dict[str, Any]]) -> None:
    seen: Dict[str, int] = {}
    for b in out:                              # тёзки: одинаковые подписи у разных карточек различаются номером
        seen[b["about"]] = seen.get(b["about"], 0) + 1
    counter: Dict[str, int] = {}
    for b in out:
        if seen[b["about"]] > 1:
            counter[b["about"]] = counter.get(b["about"], 0) + 1
            b["about"] = f'{b["about"]} №{counter[b["about"]]}'


def _shelf_blocks(user_id: str, res, scope: TrustedScope) -> List[Dict[str, Any]]:
    """Полка → по блоку на человека / кота / владельца, в порядке полки; лимита в 10 фактов нет. Страховка поверх SQL:
    факт, чья категория вне открытого списка, не выходит."""
    pids = sorted({g.person_id for g in res.groups if g.person_id})
    cids = sorted({g.cat_id for g in res.groups if g.cat_id})
    people, cats, _selves = _labels(user_id, pids, cids)
    out: List[Dict[str, Any]] = []
    for g in res.groups:
        label = people.get(g.person_id, "человек") if g.person_id else cats.get(g.cat_id, "кот") if g.cat_id else "я"
        facts = []
        for h in g.hits:
            m = h.memory
            if m is None or not scope.category_open(m.category):
                continue
            f = _fact(m)
            f.update(topic=h.topic, section=h.section, section_name=h.section_name)
            facts.append(f)
        if not facts:
            continue
        block: Dict[str, Any] = {"about": label, "facts": facts}
        if g.truncated:
            block["truncated"] = g.truncated
        out.append(block)
    _number_namesakes(out)
    return out


def build_also(res, scope: TrustedScope) -> List[Dict[str, Any]]:
    """«Ещё нашлось» (#477): факты владельца с других полок, подходящие под предмет вопроса; с темой и разделом. Пусто — ключа в
    ответе нет, ответ тот же, что раньше. Страховка поверх SQL: закрытая категория не выходит."""
    out: List[Dict[str, Any]] = []
    for h in getattr(res, "also", None) or []:
        m = h.memory
        if m is None or not scope.category_open(m.category):
            continue
        f = _fact(m)
        f.update(topic=h.topic, section=h.section, section_name=h.section_name)
        out.append(f)
    return out[:memory_shelf.ALSO_LIMIT]


def build_blocks(user_id: str, res, scope: TrustedScope, limit: int = MAX_FACTS) -> List[Dict[str, Any]]:
    """Результат поиска → блоки «о ком». Не более `limit` фактов суммарно (полка — без лимита, см. `_shelf_blocks`). Страховка
    поверх SQL-фильтра: факт, чья категория вне открытого списка, не выходит в любом случае."""
    if res.shelf:
        return _shelf_blocks(user_id, res, scope)
    entries: List[Tuple[Optional[int], Optional[int], Dict[str, Any]]] = []
    if res.route == "birthday":
        for g in res.groups:
            if g.birthday and scope.allows_people:
                entries.append((g.person_id, None, {"id": None, "text": g.birthday, "category": "👥 Люди", "date": ""}))
    else:
        for h in res.hits:
            m = h.memory
            if m is not None and scope.category_open(m.category):
                entries.append((m.person_id, m.cat_id, _fact(m)))
    entries = entries[:limit]
    where = _placement([e[2]["id"] for e in entries if e[2].get("id")], user_id)
    for _p, _c, f in entries:
        t, sc, sn = where.get(f.get("id"), (None, None, ""))
        f.update(topic=t, section=sc, section_name=sn)
    people, cats, selves = _labels(user_id, sorted({p for p, _, _ in entries if p}), sorted({c for _, c, _ in entries if c}))
    blocks: Dict[Tuple[Optional[int], Optional[int]], Dict[str, Any]] = {}
    for pid, cid, fact in entries:
        key = (pid, cid if not pid else None)
        if key not in blocks:
            if pid:
                label = "я" if pid in selves else people.get(pid, "человек")
            elif cid:
                label = cats.get(cid, "кот")
            else:
                label = "без привязки к человеку"
            blocks[key] = {"about": label, "facts": []}
        blocks[key]["facts"].append(fact)
    out = list(blocks.values())
    _number_namesakes(out)
    return out


# ── структурный запрос: about / topic / section ────────────────────────────────

class SearchRefused(Exception):
    """The question does not fit the directory of topics. `detail` is what an asker is told, the allowed values included."""

    def __init__(self, status: int, code: str, message: str, **extra: Any):
        super().__init__(code)
        self.status, self.detail = status, {"code": code, "message": message, **extra}


def _bad(status: int, code: str, message: str, **extra: Any) -> SearchRefused:
    return SearchRefused(status, code, message, **extra)


def _visible_topics(user_id: str, scope: TrustedScope, codes: List[str]) -> List[str]:
    """Темы, которые вообще можно назвать. Полный доверенный профиль видит все темы справочника; суженный — только те, где у владельца
    есть видимый факт (закрытая тема не называется и в списке допустимых)."""
    if getattr(scope, "only", False) is None:
        return codes
    live = {t["topic"] for t in memory_shelf.count_map(user_id, scope)["topics"]}
    return [c for c in codes if c in live or c == memory_shelf.PERSON_TOPIC or c.startswith(memory_shelf.CAT_TOPIC_PREFIXES)]


def _subject_for(user_id: str, about: Optional[str]) -> Tuple[List[memory_shelf.Subject], bool]:
    """Кого спросили. → (субъекты, нашлись ли). Пусто или «я» — владелец. Тёзки — несколько субъектов (отдельные блоки)."""
    from core.memory_routing import _SELF_WORDS
    if not about or about.lower() in _SELF_WORDS:
        return [memory_shelf.Subject("self")], True
    from core.repos import pg_people_repo as prepo
    people, offered = prepo.resolve_mention(user_id, about)
    cats = memory_search._resolve_cats(user_id, [about], True)
    if not people and not cats and offered:
        people = offered                               # никто не назван целиком: покажем кандидатов блоками, не выбирая за неё
    subs = [memory_shelf.Subject("person", int(p["id"])) for p in people] + [memory_shelf.Subject("cat", int(c["id"])) for c in cats]
    return subs, bool(subs)


def _check_topic(user_id: str, scope: TrustedScope, subject: memory_shelf.Subject, topic: Optional[str],
                 section: Optional[str]) -> Optional[str]:
    """Проверка темы и раздела по справочнику; 422 со списком допустимых. → «тема.раздел» или None."""
    if not topic:
        if section:
            if subject.kind == "person":
                topic = memory_shelf.PERSON_TOPIC
            else:
                raise _bad(422, "section_needs_topic", "give topic together with section")
        else:
            return None
    known = memory_shelf.all_topic_codes()
    allowed = _visible_topics(user_id, scope, known)
    if topic not in known or topic not in allowed:
        raise _bad(422, "unknown_topic", "unknown topic", allowed=allowed)
    kind_ok = {"self": [c for c in known if c != memory_shelf.PERSON_TOPIC and not c.startswith(memory_shelf.CAT_TOPIC_PREFIXES)],
               "person": [memory_shelf.PERSON_TOPIC, *memory_shelf.PERSON_SECTIONS_BY_TOPIC],
               "cat": [c for c in known if c.startswith("cat")] + list(memory_shelf.CAT_TOPICS_BY_TOPIC)}[subject.kind]
    if topic not in kind_ok:
        raise _bad(422, "topic_not_for_subject", "this topic does not belong to this kind of subject", allowed=kind_ok)
    if section:
        real = memory_shelf.PERSON_TOPIC if subject.kind == "person" and topic in memory_shelf.PERSON_SECTIONS_BY_TOPIC else topic
        have = memory_shelf.sections_of(real)
        if section not in have:
            raise _bad(422, "unknown_section", "unknown section of this topic", allowed=have)
        return f"{real}.{section}"
    if subject.kind == "person" and topic in memory_shelf.PERSON_SECTIONS_BY_TOPIC:       # «еда» у человека — его раздел «еда и аллергии»
        return f"{memory_shelf.PERSON_TOPIC}.{memory_shelf.PERSON_SECTIONS_BY_TOPIC[topic][0]}"
    if subject.kind == "cat":                                                              # «еда» у кота — тема ухода
        return f"{memory_shelf.CAT_TOPICS_BY_TOPIC.get(topic, (topic,))[0]}."
    return None


async def _structured(user_id: str, scope: TrustedScope, body: Any) -> memory_search.Result:
    subjects, found = await asyncio.to_thread(_subject_for, user_id, body.about)
    if not found:
        return memory_search.Result(route="unknown_person", kind="unknown_person", subject="unknown_person",
                                    unknown_name=body.about or "")
    words = query_parse.tokens(body.query or "")
    if subjects[0].kind == "self" and not body.topic and not body.section:
        hint = query_parse.detect_topic(body.query or "", words)
        if not hint.topics:                              # тема не названа и не разобрана: обычный поиск по вопросу
            if not body.query:
                raise _bad(422, "topic_needed", "give topic or query when about is the owner")
            return await memory_search.answer(body.query, user_id=user_id, k=MAX_FACTS, do_rerank=False, topics=scope, shelves=True)
    groups: List[memory_search.Group] = []
    for sub in subjects:
        only = await asyncio.to_thread(_check_topic, user_id, scope, sub, body.topic, body.section)
        hint = query_parse.TopicHint(topics=(body.topic,) if body.topic else ())
        if sub.kind == "self" and not hint.topics:
            hint = query_parse.detect_topic(body.query or "", words)
        asked = memory_shelf.asked_sections(sub, hint)
        if only:
            asked = [only]
        topics = hint.topics
        if sub.kind == "cat" and cats_gate.elsewhere(user_id):
            groups.append(await memory_search.cat_group(user_id, scope, cats_gate.gateway().get_cat(user_id, sub.id)))
            continue
        read = await asyncio.to_thread(lambda: memory_shelf.read(user_id, sub, scope, topics=topics, asked=asked, words=words,
                                                                 only=only))
        loaded = await asyncio.to_thread(memory_search._load, [f.id for f in read.facts], user_id)
        hits = [memory_search.Hit(memory_id=f.id, score=0.0, memory=loaded[f.id], topic=f.topic, section=f.section,
                                  section_name=f.section_name) for f in read.facts if f.id in loaded]
        groups.append(memory_search.Group(person_id=sub.id if sub.kind == "person" else None,
                                          cat_id=sub.id if sub.kind == "cat" else None, hits=hits, truncated=read.truncated))
    kind = "facts" if any(g.hits for g in groups) else "none"
    also: List[memory_search.Hit] = []
    if len(subjects) == 1 and subjects[0].kind == "self" and body.query:        # другая полка есть только у владельца
        hint = query_parse.TopicHint(topics=(body.topic,) if body.topic else ())
        if not hint.topics:
            hint = query_parse.detect_topic(body.query, words)
        also = await asyncio.to_thread(memory_search.also_hits, user_id, scope, words, hint, only)
    return memory_search.Result(route="shelf", kind=kind, subject="self" if subjects[0].kind == "self" else "person",
                                groups=groups, shelf=True, also=also)


async def search(user_id: str, scope: TrustedScope, *, query: Optional[str] = None, about: Optional[str] = None,
                 topic: Optional[str] = None, section: Optional[str] = None) -> Tuple[memory_search.Result, List[dict], List[dict]]:
    """→ (result, blocks, also found). Raises SearchRefused for a topic or section that does not exist."""
    if about or topic or section or not query:
        res = await _structured(user_id, scope, SimpleNamespace(query=query, about=about, topic=topic, section=section))
    else:
        res = await memory_search.answer(query, user_id=user_id, k=MAX_FACTS, do_rerank=False, topics=scope, shelves=True)
    blocks = await asyncio.to_thread(build_blocks, user_id, res, scope)
    also = await asyncio.to_thread(build_also, res, scope)
    return res, blocks, also
