"""Memory and the Atelier (ADR-0059, #480): bootstrap, search and remember reach the domain through the gateway, on both
executors; a silent Atelier is a note, not an error. Made-up facts only; no model, no network."""
from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import text

from core import atelier, mcp_memory, memory_domains
from core.atelier import appearance
from core.atelier.api import ApiAtelier
from core.atelier.local import LocalAtelier
from core.db import get_engine
from core.memory_mcp_scope import TrustedScope
from core.repos import pg_obraz_repo as repo
from tests._atelier_fake import OWNER, READ, WRITE, FakeAtelier

OPEN = TrustedScope.from_setting("")
CLOSED = TrustedScope.from_setting("Хобби")


@pytest.fixture(autouse=True)
def _clean(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))

    def wipe():
        with get_engine().begin() as c:
            for t in ("obraz_mcp_writes", "obraz_profile", "obraz_items"):
                c.execute(text(f"DELETE FROM {t} WHERE user_id = :u"), {"u": OWNER})
    wipe()
    yield
    atelier.set_gateway(None)
    wipe()


@pytest.fixture
def fake():
    return FakeAtelier()


def _api(fake):
    value = ApiAtelier("http://atelier.test", READ, WRITE, OWNER, transport=fake.transport)
    atelier.set_gateway(value)
    return value


@pytest.fixture(params=["local", "api"])
def gate(request, fake):
    if request.param == "api":
        return _api(fake)
    atelier.set_gateway(LocalAtelier())
    return atelier.gateway()


async def test_bootstrap_gets_the_summary(gate):
    repo.extend_profile_section(OWNER, "figure", entries=["тестовая строка о росте"], trust="stated")
    domains, skipped = await memory_domains.summary(OWNER, OPEN)
    assert not skipped and domains[0]["code"] == "atelier" and any("тестовая строка" in line for line in domains[0]["lines"])


async def test_search_gets_the_profile_in_the_shape_of_facts(gate):
    repo.extend_profile_section(OWNER, "figure", entries=["тестовый шрам на колене"], trust="stated")
    for asked in ({"query": "какие у меня шрамы?", "topic": None}, {"query": None, "topic": "appearance"}):
        found, skipped = await memory_domains.facts(OWNER, OPEN, about=None, **asked)
        assert not skipped and found == [{"id": "atelier:figure:1", "text": "тестовый шрам на колене",
                                          "category": "🪞 Внешность", "date": "", "topic": "appearance",
                                          "section": "figure", "section_name": "Фигура"}]


@pytest.mark.parametrize("query,about,topic", [("что я люблю есть", None, None), (None, "Тучка", "appearance"),
                                               ("волосы", None, "food")])
async def test_another_question_does_not_reach_the_atelier(fake, query, about, topic):
    _api(fake)
    assert await memory_domains.facts(OWNER, OPEN, query=query, about=about, topic=topic) == ([], [])
    assert fake.calls == []


async def test_a_narrowed_token_never_reaches_the_atelier(fake):
    _api(fake)
    assert await memory_domains.summary(OWNER, CLOSED) == ([], [])
    assert await memory_domains.facts(OWNER, CLOSED, query="мои волосы", about=None, topic=None) == ([], [])
    assert fake.calls == []


@pytest.mark.parametrize("down", ["refused", "slow", "503"])
async def test_a_silent_atelier_is_named_not_raised(fake, down):
    _api(fake)
    fake.down = down
    assert await memory_domains.summary(OWNER, OPEN) == ([], ["atelier"])
    assert await memory_domains.facts(OWNER, OPEN, query="мои волосы", about=None, topic=None) == ([], ["atelier"])


async def test_remember_sends_her_looks_to_the_atelier_and_takes_them_back(gate, self_card):
    res = await mcp_memory.remember(OWNER, fact="у меня тестовая тату на руке", about="я", category="Внешность")
    assert res["status"] == "saved" and res["domain"] == "atelier" and res["undo_id"] > memory_domains.ID_BASE
    assert [e for r in repo.list_profile(OWNER) for e in r["entries"]] == ["у меня тестовая тату на руке"]
    assert (await mcp_memory.undo_write(OWNER, res["undo_id"]))["outcome"] == "undone"
    assert not [e for r in repo.list_profile(OWNER) for e in r["entries"]]


def _lines():
    return [e for r in repo.list_profile(OWNER) for e in r["entries"]]


async def _say(fact):
    return await mcp_memory.remember(OWNER, fact=fact, about="я", category="Внешность")


async def test_an_undo_takes_one_line_and_leaves_what_came_later(gate, self_card):
    first = await _say("у меня тестовая тату на руке")
    await _say("у меня тестовый шрам на колене")
    repo.extend_profile_section(OWNER, "figure", entries=["дописано на экране"], trust="stated")
    assert (await mcp_memory.undo_write(OWNER, first["undo_id"]))["outcome"] == "undone"
    assert _lines() == ["у меня тестовый шрам на колене", "дописано на экране"]
    assert (await mcp_memory.undo_write(OWNER, first["undo_id"]))["outcome"] == "already_undone"


async def test_a_line_changed_since_is_not_touched_and_a_repeat_is_not_taken_back(gate, self_card):
    first = await _say("у меня тестовая тату на руке")
    again = await _say("у меня тестовая тату на руке")
    assert again["duplicate"] and again["undo_id"] is None and _lines() == ["у меня тестовая тату на руке"]
    repo.put_profile_section(OWNER, "figure", "", ["тату переписана на экране"])
    assert (await mcp_memory.undo_write(OWNER, first["undo_id"]))["outcome"] == "changed_since"
    assert _lines() == ["тату переписана на экране"]


async def test_an_unknown_id_and_a_narrowed_token_take_nothing_back(gate, self_card):
    first = await _say("у меня тестовая тату на руке")
    for res in (await mcp_memory.undo_write(OWNER, memory_domains.ID_BASE + 999),
                await mcp_memory.undo_write(OWNER, first["undo_id"], CLOSED),
                await mcp_memory.undo_write("someone-else", first["undo_id"])):
        assert res["outcome"] == "not_found"
    assert _lines() == ["у меня тестовая тату на руке"]


async def test_another_persons_health_waits_for_review_in_memory(fake, self_card, monkeypatch):
    _api(fake)
    monkeypatch.setattr(mcp_memory, "choose_status", lambda *a: "pending")
    with patch("core.memory_write.decide", AsyncMock(side_effect=RuntimeError("reached memory"))):
        with pytest.raises(RuntimeError, match="reached memory"):
            await _say("у мамы после болезни выпали волосы")
    assert fake.calls == []


async def test_a_retry_after_an_unknown_outcome_does_not_make_a_second_home(fake, self_card, monkeypatch):
    _api(fake)
    real = memory_domains._has_line
    with patch("core.memory_write.decide", AsyncMock()) as to_memory:
        monkeypatch.setattr(memory_domains, "_has_line", lambda *a: False)    # the read answers, the write does not
        fake.down = "503"
        assert (await _say("у меня тестовая тату на руке"))["status"] == "unknown"
        monkeypatch.setattr(memory_domains, "_has_line", real)
        fake.down = "refused"
        assert (await _say("у меня тестовая тату на руке"))["status"] == "unknown"
    to_memory.assert_not_awaited()


async def test_the_bot_agent_does_not_say_saved_when_it_does_not_know():
    from nexus.agent import act
    res = {"status": "unknown", "undo_id": None, "fact": "тестовая тату", "about": "я"}
    with patch.object(act.mcp_memory, "remember", AsyncMock(return_value=res)), patch.object(act, "_wrote", AsyncMock()) as wrote:
        line = await act.remember(type("Ctx", (), {"user_id": OWNER})(), {"fact": "тестовая тату"})
    assert "не знаю" in line and "Запомнил" not in line
    wrote.assert_not_awaited()


@pytest.fixture
def self_card(monkeypatch):
    target = mcp_memory.Target("self", 1, "Тест", [])
    monkeypatch.setattr(mcp_memory, "resolve_target", lambda *a, **k: target)
    monkeypatch.setattr(mcp_memory, "_refuse_client_data", AsyncMock())


async def test_an_unknown_outcome_writes_nothing_twice(fake, self_card, monkeypatch):
    _api(fake)
    monkeypatch.setattr(memory_domains, "_has_line", lambda *a: False)        # the read answers, the write does not
    fake.down = "slow"
    with patch("core.memory_write.decide", AsyncMock()) as to_memory:
        res = await mcp_memory.remember(OWNER, fact="у меня тестовая тату на руке", about="я", category="Внешность")
    assert res["status"] == "unknown" and res["undo_id"] is None and res["skipped"] == ["atelier"]
    to_memory.assert_not_awaited()


async def test_an_unreachable_atelier_leaves_the_fact_to_memory(fake, self_card):
    _api(fake)
    fake.down = "refused"
    with patch("core.memory_write.decide", AsyncMock(side_effect=RuntimeError("reached memory"))):
        with pytest.raises(RuntimeError, match="reached memory"):
            await mcp_memory.remember(OWNER, fact="у меня тестовая тату на руке", about="я", category="Внешность")


def test_questions_about_looks():
    assert appearance.asked_about("какой у меня цветотип") and appearance.asked_about("что у меня с внешностью")
    assert not appearance.asked_about("где я работаю") and not appearance.asked_about("")
