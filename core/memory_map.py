"""The places of Memory on the map (core/module_map): facts, people, cats, allergies and bans, how to talk to her. Read
with the scope of an outside agent; for a person the client side is not here (see arcana/map_piece.client_side)."""
from __future__ import annotations

from typing import Any

from core import memory_search, memory_bootstrap, memory_look, memory_shelf
from core.config import config
from core.memory_mcp_scope import TrustedScope
from core.module_map import Listing, Place

SELF = ("", "я", "меня", "мне")
HER = "она (Кай)"            # every fact the model reads says whose it is: another's ban is never told as her own


def _owned(who: str, texts: list) -> list:
    return [f"{who}: {t}" for t in texts]


TASTES = "food_tastes"


def _whose(block: dict) -> dict:
    who = HER if block.get("about") == "я" else block.get("about") or "чей — не записано"
    return {**block, "about": who, "facts": [{**f, "text": f"{who}: {f['text']}"} for f in block.get("facts", [])]}


def scope() -> TrustedScope:
    return TrustedScope.from_setting(config.mcp_memory_read_topics)


async def _search(user_id: str, **kwargs: Any) -> Any:
    _res, blocks, also = await memory_look.search(user_id, scope(), **kwargs)
    if not blocks and not also:
        return "ничего не записано"
    lines, cut = [], 0
    for block in [_whose(b) for b in blocks] + ([_whose({"about": "я", "facts": also})] if also else []):
        cut += bool(block.get("truncated"))
        lines += [f"{f['text']}" + (f" [{f['section_name']}]" if f.get("section_name") else "") for f in block["facts"]]
    return Listing(lines, f"фактов: {len(lines)}" + (", на полках есть ещё" if cut else "") + ":")


def _tastes(user_id: str) -> Any:
    """What she eats and how, without the bans: those are the place «limits»."""
    facts = [f.text for f in memory_shelf.fetch(user_id, memory_shelf.Subject("self"), scope(), ["food"])
             if f"{f.topic}.{f.section}" not in memory_bootstrap.RESTRICTION_SECTIONS and f.offer_unasked]
    return Listing(facts, "что она ест:") if facts else "вкусов в еде не записано"


async def _memory(user_id: str, shelf: str, about: str, query: str) -> Any:
    if shelf == TASTES:                                                 # opened by code for «что приготовить»
        return _tastes(user_id)
    if not (shelf or query or about):                                   # level 1: the shelves
        counts = {t["topic"]: t["count"] for t in memory_shelf.count_map(user_id, scope())["topics"]}
        return "полки (shelf — код): " + ", ".join(
            f"{c} {counts.get(c, 0)}" for c in memory_shelf.all_topic_codes()
            if c != memory_shelf.PERSON_TOPIC and not c.startswith(memory_shelf.CAT_TOPIC_PREFIXES))
    if shelf:
        return await _search(user_id, about=about or "я", topic=shelf, query=query or None)
    return await _search(user_id, about=about or None, query=query or None)


# «не ест» of a cat is a ban on food, though its kind is «dislikes»
ALSO_BANS = {"cat_care.food_dislikes"}


def _texts(user_id: str, subject: memory_shelf.Subject) -> list:
    return [f.text for f in memory_shelf.read(user_id, subject, scope()).facts]


def _bans(user_id: str, subject: memory_shelf.Subject) -> list:
    """Only the allergies and bans of a person or a cat, all of them: no ceiling of a shelf applies."""
    return [f.text for f in memory_shelf.fetch(user_id, subject, scope())
            if f.kind in memory_shelf.HARD_KINDS or f"{f.topic}.{f.section}" in ALSO_BANS]


async def _cat_bans(user_id: str, cat: dict) -> list:
    """The app knows no shelves: what its fact types call important or disliked. A silent app is said, not «none»."""
    group = await memory_search.cat_group(user_id, scope(), cat, ("important", "dislikes"))
    return [h.memory.fact for h in group.hits]


async def _people(user_id: str, shelf: str, about: str, query: str) -> Any:
    """One block per card, each with its number: namesakes stay apart, and the client side is told by the same number."""
    name = about or query
    if not name:
        return [f"{p['name']} ({p['role']})" if p["role"] else p["name"]
                for p in memory_shelf.count_map(user_id, scope())["people"]] or "никого не записано"
    from core.repos import pg_client_links, pg_people_repo
    people, offered = pg_people_repo.resolve_mention(user_id, name)
    people = people or offered
    linked = pg_client_links.clients_by_person(user_id, [p["id"] for p in people])
    out = []
    for p in people:
        block = {"card": p["id"], "person": p["name"], "relation": p.get("relation") or "",
                 "facts": _owned(p["name"], _texts(user_id, memory_shelf.Subject("person", p["id"])))}
        if p["id"] in linked:                    # a mark only: what is there is opened by look_client
            block["есть сторона клиента"] = "look_client"
        out.append(block)
    return out or "такого человека не записано"


async def _cats(user_id: str, shelf: str, about: str, query: str) -> Any:
    name = about or query
    if not name:
        from core import cats_gate
        return [c["name"] for c in cats_gate.gateway().list_cats(user_id)] or "котов не записано"
    return await _search(user_id, about=name, topic=shelf or None)


async def _limits(user_id: str, shelf: str, about: str, query: str) -> Any:
    """Allergies and bans: hers, or of every person or cat of that name. Texts only, so that they are never cut."""
    if about.lower() in SELF:
        data = memory_bootstrap.build(user_id, scope())
        return _owned(HER, [f["text"] for b in data["restrictions"] for f in b["facts"]]) or "запретов не записано"
    from core import cats_gate
    from core.repos import pg_people_repo
    people, offered = pg_people_repo.resolve_mention(user_id, about)
    cats = cats_gate.gateway().resolve_cat(user_id, [about])
    subjects = [("person", p) for p in people or ([] if cats else offered)] + [("cat", c) for c in cats]
    return [{"card": who["id"], "name": who["name"],
             "facts": _owned(who["name"], await _cat_bans(user_id, who) if kind == "cat" and cats_gate.elsewhere(user_id)
                             else _bans(user_id, memory_shelf.Subject(kind, who["id"])))}
            for kind, who in subjects] or "такого имени нет"


async def _talk(user_id: str, shelf: str, about: str, query: str) -> Any:
    data = memory_bootstrap.build(user_id, scope())
    return [f["text"] for b in data["communication"] for f in b["facts"]] or "правил не записано"


PLACES = [
    Place("memory", "core", "факты о ней (remember)", _memory),
    Place("people", "core", "люди и подарки; about — кто", _people),
    Place("cats", "cats", "коты: еда, здоровье; about — кто", _cats),
    Place("limits", "core", "аллергии и запреты; открой с talk перед answer", _limits),
    Place("talk", "core", "как с ней говорить", _talk),
]
