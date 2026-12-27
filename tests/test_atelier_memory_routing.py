"""tests/test_atelier_memory_routing.py — «🪞 Внешность» о Кай уходит в профиль стиля ателье, а не в Память (#352, ADR-0055).

LLM замокан на границе ask_claude, база настоящая (memories, people), Ателье поддельное. Имена и факты вымышленные.
"""
from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import delete, text

from core import atelier
from core import memory as mem
from core.atelier import appearance as om
from core.atelier.api import ApiAtelier
from core.db import get_engine
from core.repos.memories_table import memories
from core.repos.people_tables import people
from tests._atelier_fake import OWNER, READ, WRITE, FakeAtelier
from tests._people_helpers import insert_person

MARK = OWNER
APP = "🪞 Внешность"
FAKE = {}


@pytest.fixture(autouse=True)
def _cleanup(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    FAKE["it"] = FakeAtelier()
    atelier.set_gateway(ApiAtelier("http://atelier.test", READ, WRITE, OWNER, transport=FAKE["it"].transport))
    yield
    atelier.set_gateway(None)
    with get_engine().begin() as c:
        c.execute(delete(memories).where(memories.c.user_id == MARK))
        c.execute(delete(people).where(people.c.user_id == MARK))


def _reply(fact, category="💡 Инсайт", link="", key="внешность_x"):
    """Парсер бота «🪞 Внешность» не выдаёт (её нет в его списке): внешность приходит Инсайтом или Предпочтениями."""
    return json.dumps({"fact": fact, "category": category, "связь": link, "ключ": key}, ensure_ascii=False)


async def _store(text_, reply, bot="☀️ Nexus"):
    with patch.object(mem, "ask_claude", AsyncMock(return_value=reply)), \
         patch.object(mem, "_resolve_alias", AsyncMock(return_value=None)), \
         patch("core.repos.pg_memory_repo._spawn_index"):
        return await mem.parse_and_store(text_, MARK, bot)


def _memories():
    with get_engine().connect() as c:
        return c.execute(text("SELECT count(*) FROM memories WHERE user_id = :u"), {"u": MARK}).scalar()


def _profile():
    return {k: v for k, v in FAKE["it"].profile.items() if v}


# ── раздел по словам ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("fact,section", [
    ("цветотип холодная зима", "color_type"),
    ("не носит шляпы", "wear_rules"),
    ("носит брюки со стрелками", "wear_rules"),
    ("круглый год носит шарф", "wear_rules"),
    ("идут синий и серый цвета", "palette"),
    ("зелёный цвет волос", "figure"),
    ("рост 181 см", "figure"),
    ("тату на лодыжке", "figure"),
])
def test_section_for(fact, section):
    assert om.section_for(fact) == section


@pytest.mark.parametrize("fact,category,expected", [
    ("не носит шляпы", "🛒 Предпочтения", True),
    ("зелёные волосы", "💡 Инсайт", True),
    ("рост 181 см", "🗂 Прочее", True),
    ("что угодно", APP, True),
    ("не ест сахар", "🛒 Предпочтения", False),
    ("шрам после операции болит", "🏥 Здоровье", False),
    ("носит рабочий ноутбук в офис", "💼 Работа", False),
])
def test_is_appearance(fact, category, expected):
    assert om.is_appearance(fact, category) is expected


# ── маршрут из бота ──────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_first_person_appearance_goes_to_the_profile_not_to_memory():
    insert_person(MARK, "Кай", is_self=True, status="confirmed", aliases=["Кай"])
    r = await _store("я не ношу шляпы", _reply("не носит шляпы", category="🛒 Предпочтения"))
    assert r["kind"] == "obraz" and r["memory_id"] is None
    assert r["obraz"] == {"section": "wear_rules", "label": "Правила ношения"}
    assert _memories() == 0
    assert _profile()["wear_rules"] == ["не носит шляпы"]


@pytest.mark.asyncio
async def test_a_repeat_is_not_duplicated_and_a_self_link_counts():
    await _store("у меня рост 181 см", _reply("рост 181 см"))
    await _store("запомни: рост 181 см", _reply("рост 181 см", link="я"))
    assert _profile()["figure"] == ["рост 181 см"]
    assert _memories() == 0


@pytest.mark.asyncio
async def test_appearance_without_a_subject_stays_in_memory():
    r = await _store("у клиентки зелёные волосы", _reply("у клиентки зелёные волосы"))
    assert r["kind"] == "memory" and _profile() == {}


@pytest.mark.asyncio
async def test_existing_section_text_and_entries_are_kept():
    FAKE["it"].profile["figure"] = ["узкие запястья"]
    await _store("сделала тату на лодыжке", _reply("сделала тату на лодыжке"))
    assert _profile()["figure"] == ["узкие запястья", "сделала тату на лодыжке"]


@pytest.mark.asyncio
async def test_someone_elses_appearance_stays_in_memory():
    r = await _store("у Тучки синие волосы", _reply("у Тучки синие волосы", link="Тучка"))
    assert r["kind"] == "memory" and _memories() == 1
    assert _profile() == {}


@pytest.mark.asyncio
async def test_we_is_not_the_owner():
    r = await _store("мы покрасили волосы", _reply("покрасили волосы"))
    assert r["kind"] == "memory" and _profile() == {}


@pytest.mark.asyncio
async def test_other_categories_are_untouched():
    r = await _store("люблю чай", _reply("любит чай", category="🛒 Предпочтения"))
    assert r["kind"] == "memory" and _profile() == {}
    r = await _store("у меня болит шрам", _reply("болит шрам", category="🏥 Здоровье"))
    assert r["kind"] == "memory" and _profile() == {}


@pytest.mark.asyncio
async def test_a_failed_atelier_write_falls_back_to_memory():
    FAKE["it"].down = "refused"
    r = await _store("у меня рост 181 см", _reply("рост 181 см"))
    assert r["kind"] == "memory" and r["memory_id"] and _memories() == 1


@pytest.mark.parametrize("bot,said", [("☀️ Nexus", "<b>зелёные &lt;волосы&gt;</b>\nателье · Фигура"),
                                      ("🌒 Arcana", "🪞 Записала в ателье, раздел «Фигура»: зелёные &lt;волосы&gt;")])
@pytest.mark.asyncio
async def test_bot_reply_names_the_atelier_section(bot, said):
    msg = SimpleNamespace(answer=AsyncMock(), from_user=None)
    with patch.object(mem, "ask_claude", AsyncMock(return_value=_reply("зелёные <волосы>"))), \
         patch.object(mem, "_resolve_alias", AsyncMock(return_value=None)), \
         patch("core.repos.pg_memory_repo._spawn_index"):
        await mem.save_memory(msg, "у меня зелёные волосы", MARK, bot)
    assert msg.answer.await_args.args[0] == said
