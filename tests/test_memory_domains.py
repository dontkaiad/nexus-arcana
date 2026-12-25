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


async def test_memory_takes_back_only_its_own_atelier_writes(gate):
    from core import obraz_write
    other = obraz_write.change_profile(OWNER, "figure", add=["чужая запись гардероба"])
    res = await mcp_memory.undo_write(OWNER, memory_domains.ID_BASE + other["undo_id"])
    assert res["outcome"] == "not_found" and repo.list_profile(OWNER)[0]["entries"] == ["чужая запись гардероба"]


@pytest.fixture
def self_card(monkeypatch):
    target = mcp_memory.Target("self", 1, "Тест", [])
    monkeypatch.setattr(mcp_memory, "resolve_target", lambda *a, **k: target)
    monkeypatch.setattr(mcp_memory, "_refuse_client_data", AsyncMock())


async def test_an_unknown_outcome_writes_nothing_twice(fake, self_card):
    _api(fake)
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
