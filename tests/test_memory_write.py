"""tests/test_memory_write.py — the one write path (ADR-0058 §9): repeat, merged detail, changed value, a question to the
owner, and their buttons. All names and facts are fictional; embeddings and the model are faked, no network."""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import delete, text

from core import memory as mem
from core import memory_proposal_ui as ui
from core import memory_repeats as repeats
from core import memory_write
from core.db import get_engine
from core.rag import _vec_literal
from core.repos import pg_memory_proposals_repo as proposals
from core.repos import pg_memory_taxonomy_repo as taxonomy_repo
from core.repos.memories_table import memories
from core.repos.people_tables import people
from tests._people_helpers import insert_person

MARK = "test-write-user"
TEA, VACUUM, SEA = "ча", "пылесос", "мор"


def _clean():
    with get_engine().begin() as c:
        for table in ("memory_proposals", "mcp_memory_writes"):
            c.exec_driver_sql(f"DELETE FROM {table} WHERE user_id = %s", (MARK,))
        c.execute(delete(memories).where(memories.c.user_id == MARK))
        c.execute(delete(people).where(people.c.user_id == MARK))


def vec(value: str):
    v = [0.0] * 1024
    v[next((i for i, w in enumerate((TEA, VACUUM, SEA), 1) if w in value.lower()), 0)] = 1.0
    return v


@pytest.fixture(autouse=True)
def env(monkeypatch):
    _clean()
    monkeypatch.setattr(repeats, "_embed", lambda texts, input_type="document": [vec(t) for t in texts])
    monkeypatch.setattr("core.repos.pg_memory_repo._spawn_index", lambda *a, **k: None)
    monkeypatch.setattr(memory_write, "reindex", AsyncMock())
    monkeypatch.setattr(mem, "_resolve_alias", AsyncMock(return_value=None))
    yield
    _clean()


def person(name="Саша Пончик", **kw):
    from core.repos import pg_people_repo as prepo
    kw.setdefault("status", "confirmed")
    pid = insert_person(MARK, name, **kw)
    with get_engine().begin() as c:
        prepo.sync_norm(c, pid)
    return pid


def section(code):
    return taxonomy_repo.sections()[code].id


def fact(pid, value, code=None, status="confirmed", key=""):
    with get_engine().begin() as c:
        fid = c.execute(memories.insert().values(
            fact_text=value, key_name=key, category="👥 Люди", user_id=MARK, person_id=pid, related_to="Саша Пончик",
            review_status=status, source="manual", section_id=section(code) if code else None,
        ).returning(memories.c.id)).scalar_one()
        c.execute(text("UPDATE memories SET embedding = CAST(:e AS vector) WHERE id = :i"),
                  {"e": _vec_literal(vec(value)), "i": fid})
    return fid


def row(fid):
    with get_engine().connect() as c:
        return c.execute(text("SELECT * FROM memories WHERE id = :i"), {"i": int(fid)}).one()


def rows():
    with get_engine().connect() as c:
        return c.execute(text("SELECT count(*) FROM memories WHERE user_id = :u AND NOT is_archived"),
                         {"u": MARK}).scalar_one()


def model(monkeypatch, verdict, merged="", seen=None):
    """A model that gives `verdict` for the first old record shown under each new statement."""
    async def ask(system, user):
        if seen is not None:
            seen.append(user)
        out = []
        for n, block in enumerate(user.split("\n\n"), 1):
            ids = [line.split()[1].rstrip(":") for line in block.splitlines() if line.strip().startswith("id ")]
            if ids and verdict != "new":
                out.append({"n": n, "verdict": verdict, "id": int(ids[0]), "merged": merged})
        return json.dumps(out)
    monkeypatch.setattr(repeats, "ask_model", ask)


def say(monkeypatch, value, *, link="Саша Пончик", category="👥 Люди", sect="", text_=None):
    async def parsed(_text, cat_names=None, **kw):
        return mem._with_health((value, category, link, "ключ"), None, None, sect)
    monkeypatch.setattr(mem, "_parse_fact", parsed)
    return asyncio.run(mem.parse_and_store(text_ or f"запомни: {value}", MARK, "☀️ Nexus"))


def answer(proposal_id, action):
    return asyncio.run(memory_write.answer(MARK, proposal_id, action))


# ── sections ─────────────────────────────────────────────────────────────────

def test_a_new_fact_gets_its_section(monkeypatch):
    person()
    out = say(monkeypatch, "Саша Пончик любит настолки")
    assert out["outcome"] == "new" and row(out["memory_id"]).section_id == section("person.likes")
    assert out["proposal_id"] is None and ui.note(out) == ""


def test_only_the_same_section_or_no_section_is_compared(monkeypatch):
    pid = person()
    fact(pid, "пьёт чай", "person.likes")
    loose = fact(pid, "заваривает чай в термосе")
    seen = []
    model(monkeypatch, "new", seen=seen)
    say(monkeypatch, "Саша Пончик работает в чайной", sect="person.work")
    assert "термосе" in seen[0] and "пьёт чай" not in seen[0]
    model(monkeypatch, "same")
    say(monkeypatch, "носит чай в термосе", sect="person.work")
    assert row(loose).section_id == section("person.work")              # a matched fact without a section gets one


# ── a detail goes into the old fact ──────────────────────────────────────────

def test_a_detail_is_merged_and_can_be_undone(monkeypatch):
    from core.people import fact_hash
    pid = person()
    key = f"person_{pid}_likes_{fact_hash('любит чай')}"
    old = fact(pid, "любит чай", "person.likes", key=key)
    model(monkeypatch, "detail", "любит чай, только зелёный")
    out = say(monkeypatch, "любит чай только зелёный")
    assert out["outcome"] == "detail" and out["memory_id"] == str(old) and rows() == 1
    new = row(old)
    assert new.fact_text == "любит чай, только зелёный" and new.mention_count == 2
    assert new.key_name == f"person_{pid}_likes_{fact_hash(new.fact_text)}"
    assert "было: любит чай" in ui.note(out) and ui.keyboard(out)["inline_keyboard"][0][0]["callback_data"].startswith("mp:u:")
    assert proposals.get(MARK, out["proposal_id"])["status"] == "accepted"

    assert answer(out["proposal_id"], "undo") == "done"
    back = row(old)
    assert (back.fact_text, back.key_name, back.mention_count) == ("любит чай", key, 1)
    assert answer(out["proposal_id"], "undo") == "already"


def test_undo_never_overwrites_a_later_edit(monkeypatch):
    pid = person()
    old = fact(pid, "любит чай", "person.likes")
    model(monkeypatch, "detail", "любит чай, только зелёный")
    out = say(monkeypatch, "любит чай только зелёный")
    with get_engine().begin() as c:
        c.execute(text("UPDATE memories SET fact_text = 'любит какао' WHERE id = :i"), {"i": old})
    assert answer(out["proposal_id"], "undo") == "changed_since" and row(old).fact_text == "любит какао"


def test_a_merge_that_invents_words_waits_for_the_owner(monkeypatch):
    pid = person()
    old = fact(pid, "любит чай", "person.likes")
    model(monkeypatch, "detail", "любит чай с лимоном по утрам")
    out = say(monkeypatch, "любит чай с лимоном")
    assert out["ask_merge"] and row(old).fact_text == "любит чай" and rows() == 2
    assert row(out["memory_id"]).similar_to == old
    assert [b["callback_data"][:4] for b in ui.keyboard(out)["inline_keyboard"][0]] == ["mp:m", "mp:s"]

    assert answer(out["proposal_id"], "merge") == "done"
    assert row(old).fact_text == "любит чай с лимоном по утрам" and rows() == 1
    assert row(out["memory_id"]).merged_into == old
    assert answer(out["proposal_id"], "undo") == "done"
    assert row(old).fact_text == "любит чай" and rows() == 2


def test_kept_separate(monkeypatch):
    pid = person()
    old = fact(pid, "любит чай", "person.likes")
    model(monkeypatch, "detail", "любит чай с лимоном по утрам")
    out = say(monkeypatch, "любит чай с лимоном")
    assert answer(out["proposal_id"], "separate") == "done"
    assert row(out["memory_id"]).similar_to is None and row(old).fact_text == "любит чай"
    assert answer(out["proposal_id"], "merge") == "already"


# ── a changed value: the old one goes to history ─────────────────────────────

def test_a_changed_value_replaces_the_old_one_and_undo_brings_it_back(monkeypatch):
    pid = person()
    old = fact(pid, "живёт у моря", "person.lives")
    model(monkeypatch, "changed")
    out = say(monkeypatch, "переехала с моря в горы", sect="person.lives")
    assert out["outcome"] == "replace" and out["old_fact"] == "живёт у моря"
    assert row(old).is_current is False and row(old).valid_to is not None
    new = row(out["memory_id"])
    assert new.replaces_id == old and new.valid_from is not None and new.is_current
    assert "ушло в историю" in ui.note(out)

    assert answer(out["proposal_id"], "undo") == "done"
    assert row(old).is_current is True and row(old).valid_to is None and row(out["memory_id"]).is_archived


def test_both_facts_can_be_kept_after_a_replacement(monkeypatch):
    pid = person()
    old = fact(pid, "живёт у моря", "person.lives")
    model(monkeypatch, "changed")
    out = say(monkeypatch, "живёт в горах у моря летом", sect="person.lives")
    assert answer(out["proposal_id"], "keep") == "done"
    new = row(out["memory_id"])
    assert row(old).is_current and new.is_current and not new.is_archived and new.replaces_id is None


def test_one_current_value_per_section_even_when_the_model_says_new(monkeypatch):
    pid = person()
    old = fact(pid, "коллега по пекарне", "person.who")
    model(monkeypatch, "new")
    out = say(monkeypatch, "Саша Пончик теперь соседка", sect="person.who")
    assert out["outcome"] == "replace" and row(old).is_current is False and row(out["memory_id"]).replaces_id == old


def test_a_restriction_never_goes_to_history_by_the_models_word(monkeypatch):
    pid = person()
    old = fact(pid, "не ест морепродукты", "person.food")
    model(monkeypatch, "changed")
    out = say(monkeypatch, "не ест морковь и морепродукты", sect="person.food")
    assert out["outcome"] == "new" and row(old).is_current and out["similar_to"] == old


# ── whose fact it is ─────────────────────────────────────────────────────────

def test_a_fact_in_general_is_still_seen_by_a_specific_section(monkeypatch):
    pid = person()
    old = fact(pid, "пьёт чай", "person.general")
    model(monkeypatch, "same")
    out = say(monkeypatch, "Саша Пончик: пьёт чай с удовольствием", sect="person.likes")
    assert out["memory_id"] == str(old) and rows() == 1


def test_an_unsure_section_compares_with_every_section_and_takes_the_old_ones(monkeypatch):
    pid = person()
    old = fact(pid, "пьёт чай", "person.likes")
    model(monkeypatch, "same")
    out = say(monkeypatch, "Саша Пончик: пьёт чай")
    assert out["memory_id"] == str(old) and rows() == 1 and row(old).section_id == section("person.likes")


def test_feelings_are_about_the_owner_with_the_person_named(monkeypatch):
    me = person("Кай", is_self=True)
    other = person()
    out = say(monkeypatch, "Саша Пончик: тёплые чувства", sect="relationships.feelings",
              text_="запомни: мне нравится Саша Пончик")
    got = row(out["memory_id"])
    assert got.person_id == me and got.related_person_id == other and got.section_id == section("relationships.feelings")


# ── MCP: the journal undoes it ───────────────────────────────────────────────

def _remember(value):
    from core import mcp_memory
    return asyncio.run(mcp_memory.remember(MARK, fact=value, about="Саша Пончик"))


def _undo(write_id):
    from core import mcp_memory
    return asyncio.run(mcp_memory.undo_write(MARK, write_id))


def test_mcp_merges_a_detail_and_its_undo_restores_the_text(monkeypatch):
    from core import mcp_memory
    pid = person()
    old = fact(pid, "любит чай", "person.likes")
    model(monkeypatch, "detail", "любит чай, только зелёный")
    res = _remember("любит чай только зелёный")
    assert res["merged"] and res["id"] == old and row(old).fact_text == "любит чай, только зелёный"
    assert not {"fact", "old_fact", "proposal_id"} & set(mcp_memory.public(res))
    assert _undo(res["undo_id"])["outcome"] == "undone" and row(old).fact_text == "любит чай"


def test_mcp_replacement_is_undone_together_with_the_history(monkeypatch):
    pid = person()
    old = fact(pid, "живёт у моря", "person.lives")
    model(monkeypatch, "changed")
    res = _remember("переехала с моря в горы")
    assert res["replaced"] and row(old).is_current is False
    assert _undo(res["undo_id"])["outcome"] == "undone"
    assert row(old).is_current is True and row(res["id"]).is_archived


# ── an import and a guess of an agent change nothing by themselves ────────────

def test_an_import_waits_for_the_owner(monkeypatch):
    from core import memory_import as imp
    pid = person()
    old = fact(pid, "живёт у моря", "person.lives")
    item = {"n": 1, "about": "Саша Пончик", "fact": "переехала с моря в горы", "category": "👥 Люди", "original": "",
            "sources": ["claude:проект-один"], "stated_at": ""}
    model(monkeypatch, "changed")
    plan = imp.build_plan(MARK, [item], embed=lambda texts: [vec(t) for t in texts], judge=repeats.ask_model)
    imp.apply_plan(MARK, plan)
    assert row(old).is_current and row(old).fact_text == "живёт у моря"
    with get_engine().connect() as c:
        new = c.execute(text("SELECT id, review_status, replaces_id FROM memories WHERE user_id = :u AND id <> :o"),
                        {"u": MARK, "o": old}).one()
    assert new.review_status == "pending" and new.replaces_id == old

    from core.repos import pg_memory_import_repo as review
    review.review(MARK, "approve", ids=[new.id])
    assert row(old).is_current is False                                  # her «да» sends the old one to history


# ── what goes away with a fact ───────────────────────────────────────────────

def test_deleting_a_fact_deletes_the_proposals_that_hold_its_text(monkeypatch):
    from core.repos.pg_memory_repo import PgMemoryRepo
    pid = person()
    old = fact(pid, "любит чай", "person.likes")
    model(monkeypatch, "detail", "любит чай, только зелёный")
    out = say(monkeypatch, "любит чай только зелёный")
    assert asyncio.run(PgMemoryRepo().delete(str(old)))
    assert proposals.get(MARK, out["proposal_id"]) is None


# ── the buttons of the bots ──────────────────────────────────────────────────

def test_the_button_answers_and_removes_its_keyboard(monkeypatch):
    pid = person()
    fact(pid, "любит чай", "person.likes")
    model(monkeypatch, "detail", "любит чай, только зелёный")
    out = say(monkeypatch, "любит чай только зелёный")
    monkeypatch.setattr("core.user_manager.get_user_id", AsyncMock(return_value=MARK))
    mine = [SimpleNamespace(callback_data=f"mp:u:{out['proposal_id']}", text="↩️ Отменить")]
    message = SimpleNamespace(reply_markup=SimpleNamespace(inline_keyboard=[mine]), html_text="было", edit_text=AsyncMock())
    call = SimpleNamespace(data=f"mp:u:{out['proposal_id']}", from_user=SimpleNamespace(id=1), answer=AsyncMock(),
                           message=message)
    asyncio.run(ui.on_callback(call))
    call.answer.assert_awaited_with("↩️ Отменено")
    assert message.edit_text.await_args.args[0] == "было\n\n↩️ Отменено"
    assert message.edit_text.await_args.kwargs["reply_markup"] is None


# ── old facts and the screen ─────────────────────────────────────────────────

def test_only_obvious_old_facts_are_filed_and_the_filing_is_undone(tmp_path):
    from scripts import memory_file_obvious as script
    pid = person()
    likes = fact(pid, "любит настолки", key=f"person_{pid}_likes_0123abcd")
    food = fact(pid, "не любит молоко", key=f"person_{pid}_likes_1123abcd")          # the text overrides the key
    other = fact(pid, "играет на укулеле", key=f"person_{pid}_other_2123abcd")
    found = script.plan(MARK)
    assert found == {"person.likes": [likes], "person.dislikes": [food], "": [other]}
    assert row(likes).section_id is None                                             # a plan changes nothing

    rollback = tmp_path / "rollback.json"
    assert script.apply(MARK, found, str(rollback)) == 2
    assert row(food).section_id == section("person.dislikes") and row(other).section_id is None
    with pytest.raises(FileExistsError):
        script.apply(MARK, found, str(rollback))
    assert taxonomy_repo.unfile(MARK, json.loads(rollback.read_text())) == 2 and row(likes).section_id is None


def test_the_section_answers_the_type_where_the_key_does_not(monkeypatch):
    from core import memory_search
    pid = person()
    by_section = fact(pid, "настолки по пятницам", "person.likes")
    by_key = fact(pid, "настолки по субботам", key=f"person_{pid}_likes_0123abcd")
    neither = fact(pid, "настолки по средам", "person.general")
    got = [int(m.id) for m in memory_search._direct_facts(pid, ("likes",), MARK)]
    assert got == [by_section, by_key] and neither not in got


def test_the_screen_picks_a_section_only_of_the_facts_subject():
    pid = person()
    fid = fact(pid, "настолки по пятницам")
    assert asyncio.run(memory_write.set_section(MARK, fid, "person.likes")) == "ok"
    assert row(fid).section_id == section("person.likes")
    assert asyncio.run(memory_write.set_section(MARK, fid, "food.likes")) == "bad_section"
    assert asyncio.run(memory_write.set_section(MARK, -1, "person.likes")) == "not_found"


def test_without_a_neighbour_the_model_is_not_asked(monkeypatch):
    pid = person()
    fact(pid, "боится пылесоса", "person.likes")                              # another thought: not a neighbour
    seen = []
    model(monkeypatch, "same", seen=seen)
    out = say(monkeypatch, "Саша Пончик любит море", sect="person.likes")
    assert out["outcome"] == "new" and seen == []
