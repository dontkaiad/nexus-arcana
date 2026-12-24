"""Consolidation of old facts (#424, ADR-0058 §12): chunks, the check, cards, accept and undo. The model is faked;
names and facts are fictional."""
import json
from datetime import date

import pytest
from sqlalchemy import text

from core.db import get_engine
from core.memory_cleanup import MARK_SQL
from core.repos import pg_memory_cleanup_repo as cleanup
from core.repos import pg_memory_consolidate_repo as repo
from core.repos import pg_people_repo
from core.repos import pg_memory_taxonomy_repo
from tests._people_helpers import insert_person

USER = "u-consolidate"
TODAY = date(2030, 1, 10)


def run_sql(sql, **params):
    with get_engine().begin() as c:
        result = c.execute(text(sql), {"u": USER, **params})
        return result.all() if result.returns_rows else None


def clean():
    for table in ("memory_cleanup_groups", "memory_proposals", "memories", "people", "subjects", "obraz_items", "obraz_routines",
                  "obraz_profile"):
        run_sql(f"DELETE FROM {table} WHERE user_id = :u")


@pytest.fixture(autouse=True)
def env():
    clean()
    yield
    clean()


@pytest.fixture
def cards():
    me = insert_person(USER, "Кай", is_self=True, status="confirmed")
    friend = insert_person(USER, "Пончик", status="confirmed", aliases=["Пончик"])
    with get_engine().begin() as c:
        pg_people_repo.sync_norm(c, friend)                      # the name index the resolver looks in
    return me, friend


def add(value, person_id, *, day=None, status="confirmed", category="👥 Люди", **cols):
    cols = {"fact_text": value, "key_name": value, "category": category, "user_id": USER, "person_id": person_id,
            "review_status": status, "source_message_date": day, **cols}
    names = ", ".join(cols)
    return run_sql(f"INSERT INTO memories ({names}) VALUES ({', '.join(':' + n for n in cols)}) RETURNING id", **cols)[0].id


def row(fact_id):
    return run_sql("SELECT * FROM memories WHERE id = :i", i=fact_id)[0]


def sections():
    return pg_memory_taxonomy_repo.sections()


def reply(*groups):
    return json.dumps({"groups": list(groups)}, ensure_ascii=False)


def answers(chunk, answer):
    return {chunk.key: {"kind": chunk.kind, "name": chunk.name, "person_id": chunk.person_id,
                        "marks": {str(f.id): f.mark for f in chunk.facts}, "answer": answer, "model": "m"}}


def accept(group_id, **kwargs):
    return cleanup.accept(USER, group_id, **kwargs)


def test_old_cards_are_closed_without_touching_facts(cards):
    _, friend = cards
    fid = add("любит кофе", friend, status="pending")
    run_sql("INSERT INTO memory_cleanup_groups (user_id, fact_ids, summary, category) VALUES (:u, ARRAY[:i], 'x', 'y')",
            i=fid)
    assert cleanup.count(USER) == 1
    assert repo.close_old(USER) == 1
    assert cleanup.count(USER) == 0 and row(fid).review_status == "pending"


@pytest.mark.parametrize("merged", [False, True])
def test_an_accepted_replacement_on_a_summary_card_retires_the_old_fact(cards, merged):
    _, friend = cards
    old = add("работает в пекарне", friend)
    ids = [add("работает в библиотеке", friend, status="pending", replaces_id=old)]
    if merged:
        ids.append(add("работает в библиотеке у парка", friend, status="pending"))
    summary = "работает в библиотеке у парка" if merged else "работает в библиотеке"
    group = run_sql("INSERT INTO memory_cleanup_groups (user_id, fact_ids, summary, category) "
                    "VALUES (:u, :i, :s, '👥 Люди') RETURNING id", i=ids, s=summary)[0].id
    result, _ = cleanup.accept(USER, group)
    assert (row(old).is_current, row(old).valid_to is not None, row(result).is_current) == (False, True, True)
    cleanup.undo(USER, group)
    assert (row(old).is_current, row(old).valid_to) == (True, None)


def test_a_repeat_across_chunks_is_asked_not_merged(cards):
    import asyncio
    from core import memory_write
    _, friend = cards
    old = add("любит крепкий кофе", friend)
    new = add("Любит крепкий кофе.", friend)

    async def no_model(system, user):
        raise AssertionError("an exact repeat needs no model")

    found = asyncio.run(memory_write.ask_repeat(USER, new, exclude=[], ask=no_model))
    assert (found["similar_to"], found["ask_merge"]) == (old, True)
    assert asyncio.run(memory_write.ask_repeat(USER, new, exclude=[old], ask=no_model)) is None
    assert row(old).fact_text == "любит крепкий кофе" and row(new).is_current
    run_sql("DELETE FROM memory_proposals WHERE user_id = :u")


@pytest.mark.parametrize("stop_reason, flag", [("max_tokens", {"truncated": 1}), ("end_turn", {})])
def test_the_model_call_tells_when_it_was_cut_off(monkeypatch, stop_reason, flag):
    import asyncio
    from types import SimpleNamespace

    from core import claude_client

    async def create(**kwargs):
        return SimpleNamespace(content=[SimpleNamespace(type="text", text="x")], stop_reason=stop_reason,
                               usage=SimpleNamespace(input_tokens=1, output_tokens=2))

    monkeypatch.setattr(claude_client, "_create_message", create)
    monkeypatch.setattr(claude_client.llm_usage, "record", lambda *a, **k: None)
    usage: dict = {}
    asyncio.run(claude_client.ask_claude("p", model="claude-haiku-5-5", usage_out=usage))
    assert usage.get("truncated") == flag.get("truncated")




def test_a_consolidated_fact_keeps_the_author_of_the_quote_it_takes(cards):
    _, friend = cards
    a = add("любит чай", friend, day=date(2029, 1, 1), source_quote="чай люблю", quote_author="kai")
    b = add("пьёт зелёный чай", friend, day=date(2029, 5, 1), source_quote="пью зелёный", quote_author="partner",
            source_platform="tg", source_chat_id=2)
    marks = {str(i): run_sql(f"SELECT {MARK_SQL} AS mark FROM memories m WHERE m.id = :i", i=i)[0].mark for i in (a, b)}
    repo.save(USER, [{"ids": [a, b], "was": [], "text": "любит зелёный чай", "category": "👥 Люди", "section_id": None,
                      "subject": "tea", "action": "keep", "marks": marks, "related": None, "person": None,
                      "to_self": False, "new_section": "", "name": "", "steps": []}], "test-model")
    result, _ = accept(run_sql("SELECT id FROM memory_cleanup_groups WHERE user_id = :u")[0].id)
    new = row(result)
    assert (new.source_quote, new.quote_author, new.source_platform, new.source_chat_id) == ("пью зелёный", "partner", "tg", 2)
