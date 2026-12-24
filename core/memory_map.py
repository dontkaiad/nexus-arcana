"""The places of Memory on the map (core/module_map): facts, people, cats, allergies and bans, how to talk to her. Read
with the scope of an outside agent; for a person the client side is not here (see arcana/map_piece.client_side)."""
from __future__ import annotations

from typing import Any

from core import memory_bootstrap, memory_look, memory_shelf
from core.config import config
from core.memory_mcp_scope import TrustedScope
from core.module_map import Place

SELF = ("", "я", "меня", "мне")


def scope() -> TrustedScope:
    return TrustedScope.from_setting(config.mcp_memory_read_topics)


async def _search(user_id: str, **kwargs: Any) -> Any:
    _res, blocks, also = await memory_look.search(user_id, scope(), **kwargs)
    if not blocks and not also:
        return "ничего не записано"
    return {"blocks": blocks, "also_found": also} if also else {"blocks": blocks}


async def _memory(user_id: str, shelf: str, about: str, query: str) -> Any:
    if not (shelf or query or about):                                   # level 1: the shelves
        counts = {t["topic"]: t["count"] for t in memory_shelf.count_map(user_id, scope())["topics"]}
        return "полки (shelf — код): " + ", ".join(
            f"{c} {counts.get(c, 0)}" for c in memory_shelf.all_topic_codes()
            if c != memory_shelf.PERSON_TOPIC and not c.startswith(memory_shelf.CAT_TOPIC_PREFIXES))
    if shelf:
        return await _search(user_id, about=about or "я", topic=shelf, query=query or None)
    return await _search(user_id, about=about or None, query=query or None)


async def _people(user_id: str, shelf: str, about: str, query: str) -> Any:
    name = about or query
    if not name:
        return [f"{p['name']} ({p['role']})" if p["role"] else p["name"]
                for p in memory_shelf.count_map(user_id, scope())["people"]] or "никого не записано"
    got = await _search(user_id, about=name, topic=shelf or None)
    from core.repos import pg_client_links, pg_people_repo
    people, _offered = pg_people_repo.resolve_mention(user_id, name)
    linked = pg_client_links.clients_by_person(user_id, [p["id"] for p in people])
    if linked:                                   # a mark only: what is there is opened by look_client
        marked = [p["name"] for p in people if p["id"] in linked]
        got = {"found": got, "есть сторона клиента (look_client)": marked}
    return got


async def _cats(user_id: str, shelf: str, about: str, query: str) -> Any:
    name = about or query
    if not name:
        from core.repos import pg_cats_repo
        return [c["name"] for c in pg_cats_repo.list_cats(user_id)] or "котов не записано"
    return await _search(user_id, about=name, topic=shelf or None)


async def _limits(user_id: str, shelf: str, about: str, query: str) -> Any:
    """Allergies and bans: hers, or of the person or cat named."""
    if about.lower() in SELF:
        data = memory_bootstrap.build(user_id, scope())
        return [f["text"] for b in data["restrictions"] for f in b["facts"]] or "запретов не записано"
    out = {}
    for topic in ("food", "health"):
        try:
            out[topic] = await _search(user_id, about=about, topic=topic)
        except memory_look.SearchRefused:
            out[topic] = "такой полки нет"
    return out


async def _talk(user_id: str, shelf: str, about: str, query: str) -> Any:
    data = memory_bootstrap.build(user_id, scope())
    return [f["text"] for b in data["communication"] for f in b["facts"]] or "правил не записано"


PLACES = [
    Place("memory", "core", "факты о ней (remember)", _memory),
    Place("people", "core", "люди и подарки; about — кто", _people),
    Place("cats", "cats", "коты: еда, здоровье; about — кто", _cats),
    Place("limits", "core", "аллергии и запреты; открой до ответа о еде, подарке, здоровье", _limits),
    Place("talk", "core", "как с ней говорить; открой перед answer", _talk),
]
