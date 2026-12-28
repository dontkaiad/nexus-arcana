"""tests/test_mcp_memory_trusted.py — the kai-mcp token is the owner's trusted agent (#388, ADR-0048 / ADR-0049).

Open: every category, money and health included, for reading and writing. Closed: service keys and the data of other
clients of Arcana. Every search answer carries where the owner is (`owner`). All names and texts are fictional."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import delete, insert, text

from core import memory_search as ms
from core import mcp_memory as rules
from core.config import config
from core.db import get_engine
from core.memory_mcp_scope import TrustedScope
from core.repos.memories_table import memories
from core.repos.people_tables import people
from miniapp.backend import (care_period_auth, care_write_auth, cats_read_auth, cats_write_auth, mcp_memory_auth,
                             mcp_memory_write_auth, mcp_notes_auth, mcp_practice_auth, mcp_read_auth, mcp_write_auth,
                             sitter_lists_auth)
from miniapp.backend.app import app
from miniapp.backend.routes import mcp_memory as search_route
from miniapp.backend.routes import mcp_memory_write as route
from tests._people_helpers import insert_person
from tests._legacy_rows import guard_off

from fastapi.testclient import TestClient

TOKEN = "test-only-mcp-trusted-write-" + "a1" * 8
TOKEN_READ = "test-only-mcp-trusted-read-" + "f2" * 8
OWNER = 700000791
MARK = "test-mcp-trusted-user"
H = {"Authorization": f"Bearer {TOKEN}"}
HR = {"Authorization": f"Bearer {TOKEN_READ}"}
W = "зюзябрикс"


def _clean():
    with get_engine().begin() as c:
        c.execute(delete(memories).where(memories.c.user_id == MARK))
        c.exec_driver_sql("DELETE FROM clients WHERE user_id = %s", (MARK,))
        c.execute(delete(people).where(people.c.user_id == MARK))
        c.execute(text("DELETE FROM user_settings WHERE user_id = :u"), {"u": MARK})


@pytest.fixture(autouse=True)
def env(monkeypatch):
    for name, value in (("mcp_memory_write_token", TOKEN), ("mcp_memory_write_owner_tg_id", OWNER),
                        ("mcp_memory_write_topics", ""), ("mcp_memory_read_token", TOKEN_READ),
                        ("mcp_memory_read_owner_tg_id", OWNER), ("mcp_memory_read_topics", ""), ("allowed_ids", [OWNER])):
        monkeypatch.setattr(config, name, value)
    for mod in (mcp_memory_write_auth, mcp_memory_auth, mcp_read_auth, mcp_write_auth, mcp_practice_auth, mcp_notes_auth, cats_read_auth,
                sitter_lists_auth, care_write_auth, care_period_auth, cats_write_auth):
        monkeypatch.setattr(mod, "_limiter", cats_read_auth.FailureLimiter())
    monkeypatch.setattr(route, "_remember_limiter", route.DailyLimiter(rules.REMEMBER_LIMIT_PER_DAY))
    monkeypatch.setattr(route, "_propose_limiter", route.DailyLimiter(rules.PROPOSE_LIMIT_PER_DAY))
    monkeypatch.setattr(search_route, "_limiter", search_route.DailyLimiter(search_route.DAILY_LIMIT))

    async def user_id(tg_id):
        return MARK if tg_id == OWNER else None

    monkeypatch.setattr(route, "get_user_id", user_id)
    monkeypatch.setattr(search_route, "get_user_id", user_id)
    import core.claude_client as cc
    boom = AsyncMock(side_effect=AssertionError("MCP must not call an LLM"))
    monkeypatch.setattr(cc, "_create_message", boom)
    monkeypatch.setattr(ms, "ask_claude", boom)
    monkeypatch.setattr(ms, "_embed", lambda *a, **k: [])
    import core.memory_rag as rag
    monkeypatch.setattr(rag, "_embed", lambda *a, **k: [])
    from core.location import invalidate_tz_cache
    invalidate_tz_cache(OWNER)
    monkeypatch.setattr(route, "notify_user", AsyncMock(return_value=True))
    import core.bot_notify as bn
    monkeypatch.setattr(bn, "notify_log_group", AsyncMock(return_value=True))
    _clean()
    yield
    _clean()
    invalidate_tz_cache(OWNER)


def ins(fact, category="🛒 Предпочтения", *, person_id=None, key="", scope="global", status="confirmed", **kw):
    with get_engine().begin() as c, guard_off(c):             # a read test needs rows the guard would refuse
        return c.execute(insert(memories).values(
            fact_text=fact, key_name=key, category=category, user_id=MARK, review_status=status, person_id=person_id,
            scope=scope, **kw).returning(memories.c.id)).scalar_one()


def person(name, **kw):
    from core.repos import pg_people_repo as prepo
    kw.setdefault("status", "confirmed")
    pid = insert_person(MARK, name, **kw)
    with get_engine().begin() as c:
        prepo.sync_norm(c, MARK, pid)
    return pid


def me():
    return person("Кай", is_self=True)


def client(name, code="paid", person_id=None):
    with get_engine().begin() as c:
        return c.execute(text(
            "INSERT INTO clients (user_id, name, type_id, person_id) "
            "VALUES (:u, :n, (SELECT id FROM client_type WHERE code = :c), :p) RETURNING id"),
            {"u": MARK, "n": name, "c": code, "p": person_id}).scalar_one()


def ask(q=W):
    r = TestClient(app).post("/api/mcp/memory/search", json={"query": q}, headers=HR)
    assert r.status_code == 200, r.text
    return r.json()


def found(q=W):
    return {f["id"] for b in ask(q)["blocks"] for f in b["facts"]}


def rem(fact, about="я", **kw):
    return TestClient(app).post("/api/mcp/memory/remember", json={"fact": fact, "about": about, **kw}, headers=H)


def prop(fact, **kw):
    return TestClient(app).post("/api/mcp/memory/propose", json={"fact": fact, "about": "я", **kw}, headers=H)


# ── open ─────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("category", [
    "🔮 Практика", "🎭 Фигуранты", "💰 Лимит", "🔒 Постоянные", "📥 Доход", "📋 Долги", "🎯 Цели", "🪞 Внешность",
    "💞 Отношения", "🎮 Хобби", "🗂 Прочее", "❓ Проверить автора", "🏥 Здоровье", "", "Что-то новое"])
def test_every_category_is_returned(category):
    i = ins(f"{W} факт", category)
    assert found() == {i}


@pytest.mark.parametrize("key", ["income_аванс", "лимит_еда", "долг_игорь", "цель_море", "постоянно_интернет"])
def test_money_rows_are_open(key):
    i = ins(f"{W} {key}", "💰 Лимит", key=key)
    assert found() == {i}


def test_health_of_other_people_is_open():
    me()
    masha = person("Маша", relation="friend")
    ids = {ins(f"{W} аллергия на орехи", "🏥 Здоровье", person_id=masha),
           ins(f"{W} у мамы давление", "👥 Люди"),
           ins(f"{W} не ест рыбу, диагноз", "🛒 Предпочтения", person_id=masha)}
    assert found() == ids


def test_own_practice_and_self_as_client_are_open():
    own = me()
    client("Кай", code="self", person_id=own)
    client("Игорь")
    ids = {ins(f"{W} моя колода таро для утренних раскладов", "🔮 Практика"),
           ins(f"{W} расклад для Кай по таро", "🔮 Практика", person_id=own),
           ins(f"{W} ритуал на новолуние делает Кай", "🔮 Практика", scope="arcana")}
    assert found() == ids


def test_a_friend_who_is_also_a_client_is_open_outside_the_practice():
    me()
    masha = person("Маша", relation="friend")
    client("Маша", person_id=masha)
    plain = ins(f"{W} любит чай с мятой", "👥 Люди", person_id=masha)
    ins(f"{W} расклад на работу", "👥 Люди", person_id=masha)
    assert found() == {plain}


# ── writing about «я» that names somebody else's health ──────────────────────

@pytest.mark.parametrize("fact,category", [
    (f"{W} у Маши аллергия на орехи", None),                    # a name in a case form
    (f"{W} Мышка лечится, лечение затянулось", None),           # another name of the card
    (f"{W} у мамы диагноз", None),                              # a kinship word, no card needed
    (f"{W} друг попал в стационар", "Быт"),
    (f"{W} Маша советует другое средство", "Здоровье"),         # health by the category
])
def test_own_fact_about_somebody_elses_health_waits_for_review(fact, category):
    me()
    person("Маша", aliases=["Мышка"])
    r = rem(fact, **({"category": category} if category else {}))
    assert r.status_code == 200, r.text
    assert (r.json()["about"], r.json()["status"]) == ("я", "pending")
    assert found() == set()


@pytest.mark.parametrize("fact", [
    f"{W} аллергия на орехи",                                   # my health, nobody else
    f"{W} Маша подарила чай",                                   # somebody else, no health
    f"{W} у Кай аллергия",                                      # the owner's own name is not «somebody else»
])
def test_own_fact_without_both_signs_is_saved_at_once(fact):
    me()
    person("Маша")
    r = rem(fact)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "saved"


def test_an_observation_about_somebody_elses_health_is_pending_too():
    me()
    person("Маша")
    r = prop(f"{W} переживает за диагноз у Маши")
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "pending" and found() == set()


# ── closed: other clients ────────────────────────────────────────────────────

def test_practice_data_of_other_clients_is_hidden():
    me()
    igor = person("Игорь")
    client("Игорь", person_id=igor)
    client("Ромашка Светлова", code="free")                        # a client without a card
    ins(f"{W} что-то по практике", "🔮 Практика", person_id=igor)     # linked card + practice category
    ins(f"{W} расклад для Игоря на переезд", "💼 Работа")            # name in a case form + a practice word
    ins(f"{W} Ромашка просила повторить", "🔮 Практика")             # name of a client without a card
    ins(f"{W} Игорь перенёс встречу", "👥 Люди", scope="arcana")     # arcana scope
    ins(f"{W} кодовое слово значит Игорь", "🎭 Фигуранты")
    ins(f"{W} клиентка спрашивала про расклад", "🗂 Прочее")          # no name, but says client
    assert found() == set()


def test_a_client_is_hidden_through_an_alias_of_the_card():
    pid = person("Пётр Лисов", aliases=["Петруша"])
    client("Пётр Лисов", person_id=pid)
    ins(f"{W} гадание для Петруши", "🗂 Прочее")
    assert found() == set()


def test_what_stays_indistinguishable():
    """Pinned on purpose (ADR-0048): a client mentioned with no link, no card name and no word «клиент», or a fact
    without any sign of the practice, cannot be told apart from the owner's own notes."""
    me()
    client("Игорь")
    a = ins(f"{W} расклад для той девушки из чата", "🔮 Практика")
    b = ins(f"{W} Игорь любит крепкий кофе", "👥 Люди")
    assert found() == {a, b}


# ── closed: service rows and everything not confirmed ────────────────────────

@pytest.mark.parametrize("key", [f"tz_{OWNER}", f"city_{OWNER}", f"location_{OWNER}", "impulse_windfall_бонус_1"])
def test_service_keys_are_hidden(key):
    ins(f"{W} служебное", "🏠 Быт", key=key)
    assert found() == set()


def test_pending_rejected_and_archived_are_hidden():
    ins(f"{W} на проверке", status="pending")
    ins(f"{W} отклонено", status="rejected")
    ins(f"{W} в архиве", is_archived=True)
    assert found() == set()


def test_the_setting_only_narrows(monkeypatch):
    work = ins(f"{W} работа", "💼 Работа")
    ins(f"{W} деньги", "💰 Лимит")
    monkeypatch.setattr(config, "mcp_memory_read_topics", "Работа")
    assert found() == {work}
    monkeypatch.setattr(config, "mcp_memory_read_topics", "чепуха")
    assert found() == set()
    assert TrustedScope.from_setting("").only is None
    assert TrustedScope.from_setting("Работа, чепуха").open_categories == ["💼 Работа"]


# ── where the owner is ───────────────────────────────────────────────────────

def test_every_answer_carries_city_zone_and_local_time():
    with get_engine().begin() as c:                            # the zone and the city live in the settings table (#421)
        c.execute(text("INSERT INTO user_settings (tg_id, user_id, utc_offset, city) VALUES (:t, :u, 5, 'Городок')"),
                  {"t": OWNER, "u": MARK})
    body = ask("совсем ничего такого")
    assert body["blocks"] == []
    owner = body["owner"]
    assert (owner["city"], owner["utc_offset"], owner["timezone"]) == ("Городок", 5, "UTC+5")
    local = datetime.fromisoformat(owner["local_time"])
    now = datetime.now(timezone(timedelta(hours=5))).replace(tzinfo=None)
    assert abs((now - local).total_seconds()) < 120
    assert found("Городок") == set()                           # a field of the answer, never a found fact


def test_no_city_is_an_empty_string():
    assert ask()["owner"]["city"] == ""


# ── writing ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("raw,stored", [
    ("Практика", "🔮 Практика"), ("Долги", "🗂 Прочее"), ("Лимит", "🗂 Прочее"), ("Отношения", "💞 Отношения"),
    ("Цели", "🗂 Прочее"), ("Доход", "🗂 Прочее"), ("Постоянные", "🏠 Быт"), ("Фигуранты", "👥 Люди"),
    ("Хобби", "🎮 Хобби"), ("Прочее", "🗂 Прочее")])
def test_every_topic_is_writable(raw, stored):
    me()
    r = rem(f"{W} факт", category=raw)
    assert r.status_code == 200, r.text
    assert (r.json()["category"], r.json()["status"]) == (stored, "saved")
    assert found() == {r.json()["id"]}


def test_her_looks_are_writable_and_live_in_the_atelier(tmp_path, monkeypatch):
    from core import atelier
    from core.atelier.api import ApiAtelier
    from tests._atelier_fake import READ, WRITE, FakeAtelier
    me()
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    atelier.set_gateway(ApiAtelier("http://atelier.test", READ, WRITE, MARK, transport=FakeAtelier().transport))
    try:
        r = rem(f"{W} факт", category="Внешность")
    finally:
        atelier.set_gateway(None)
    assert r.status_code == 200, r.text
    assert (r.json()["category"], r.json()["status"], r.json()["domain"]) == ("🪞 Внешность", "saved", "atelier")
    assert found() == set()


@pytest.mark.parametrize("category", ["Нет такой темы", "Проверить автора"])
def test_an_unknown_category_is_still_refused(category):
    me()
    r = rem(f"{W} факт", category=category)
    assert r.status_code == 422 and r.json()["detail"]["code"] == "closed_topic"


@pytest.mark.parametrize("fact,category", [
    (f"{W} у Маши аллергия на орехи", None),              # by the words
    (f"{W} Маша болеет, лечение затянулось", "Люди"),
    (f"{W} обычный факт", "Здоровье"),                    # by the category
    (f"{W} обычный факт", "СДВГ"),
])
def test_health_of_another_person_waits_for_review(fact, category):
    me()
    person("Маша")
    r = rem(fact, about="Маша", **({"category": category} if category else {}))
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "pending"
    with get_engine().connect() as c:
        assert c.execute(text("SELECT review_status FROM memories WHERE id = :i"), {"i": r.json()["id"]}).scalar() == "pending"
    assert found() == set()


def test_only_health_and_only_of_another_person_waits():
    me()
    person("Маша")
    assert rem(f"{W} любит чай", about="Маша").json()["status"] == "saved"
    assert rem(f"{W} аллергия на орехи", category="Здоровье").json()["status"] == "saved"      # about the owner


@pytest.mark.parametrize("fact,about,category", [
    (f"{W} расклад для Игоря", "я", None),
    (f"{W} спрашивал про расклад", "Игорь", None),
    (f"{W} обычный текст", "Игорь", "Практика"),
    (f"{W} клиентка хочет ритуал", "я", None),
])
def test_practice_data_of_a_client_is_not_written(fact, about, category):
    me()
    client("Игорь", person_id=person("Игорь"))
    extra = {"category": category} if category else {}
    calls = [rem(fact, about=about, **extra)]
    if about == "я":                                                # observations are only about the owner
        calls.append(prop(fact, **extra))
    for call in calls:
        assert call.status_code == 422, call.text
        assert call.json()["detail"]["code"] == "client_data"
    with get_engine().connect() as c:
        assert c.execute(text("SELECT count(*) FROM memories WHERE user_id = :u"), {"u": MARK}).scalar() == 0


def test_an_ordinary_fact_about_a_client_card_is_written():
    me()
    client("Игорь", person_id=person("Игорь"))
    assert rem(f"{W} любит крепкий кофе", about="Игорь").status_code == 200


def test_a_health_observation_about_the_owner_waits_for_the_button():
    me()
    r = prop(f"{W} аллергия на орехи", category="Здоровье")
    assert r.status_code == 200, r.text
    assert found() == set()                                          # pending until the owner says yes


@pytest.mark.asyncio
async def test_a_money_note_does_not_change_the_budget():
    from core import budget_lines
    from core.budget import get_limits
    me()
    await budget_lines.save(MARK, "limit", "кафе", 500, category="🍱 Кафе")
    assert rem("лимит: такси 9000₽/мес", category="Лимит").status_code == 200       # an agent's note: an ordinary fact
    assert await get_limits(MARK) == {"кафе": 500.0}
