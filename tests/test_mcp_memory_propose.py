"""tests/test_mcp_memory_propose.py — наблюдения для kai-mcp: POST /api/mcp/memory/propose и кнопки «Да» / «Нет» (ADR-0050).

Путь авторизации настоящий, база настоящая (memories, people), LLM не вызывается вообще, Telegram подменён. Все данные вымышленные:
Кай (владелец), Маша (другой человек), кот Рыжик; слово «зюзябрикс» — маркер поиска.
"""
from __future__ import annotations

import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import delete, text

from core import mcp_memory as rules
from core import memory_search as ms
from core.config import config
from core.db import get_engine
from core.memory_mcp_scope import TopicScope
from core.repos.memories_table import memories
from core.repos.people_tables import people
from miniapp.backend import (care_period_auth, care_write_auth, cats_read_auth, cats_write_auth, mcp_memory_auth,
                             mcp_memory_write_auth as gate, mcp_notes_auth, mcp_practice_auth, mcp_read_auth, mcp_write_auth,
                             sitter_lists_auth)
from miniapp.backend.app import app
from miniapp.backend.routes import mcp_memory as search_route
from miniapp.backend.routes import mcp_memory_write as route
from tests._people_helpers import insert_person

from fastapi.testclient import TestClient

TOKEN = "test-only-mcp-memory-write-" + "c4" * 8              # вымышленные, > 32 символов, разные
TOKEN_READ = "test-only-mcp-memory-read-" + "d7" * 8
OWNER = 700000781
MARK, OTHER_MARK = "test-mcp-propose-user", "test-mcp-propose-other"
H = {"Authorization": f"Bearer {TOKEN}"}
HR = {"Authorization": f"Bearer {TOKEN_READ}"}
PROPOSE, REMEMBER, SEARCH = "/api/mcp/memory/propose", "/api/mcp/memory/remember", "/api/mcp/memory/search"
W = "зюзябрикс"


def _clean():
    with get_engine().begin() as c:
        c.execute(delete(memories).where(memories.c.user_id.in_([MARK, OTHER_MARK])))
        c.execute(delete(people).where(people.c.user_id.in_([MARK, OTHER_MARK])))
        c.exec_driver_sql("DELETE FROM cats WHERE user_id IN (%s, %s)", (MARK, OTHER_MARK))


@pytest.fixture(autouse=True)
def env(monkeypatch):
    monkeypatch.setattr(config, "mcp_memory_write_token", TOKEN)
    monkeypatch.setattr(config, "mcp_memory_write_owner_tg_id", OWNER)
    monkeypatch.setattr(config, "mcp_memory_write_topics", "")
    monkeypatch.setattr(config, "mcp_memory_read_token", TOKEN_READ)
    monkeypatch.setattr(config, "mcp_memory_read_owner_tg_id", OWNER)
    monkeypatch.setattr(config, "mcp_memory_read_topics", "")
    monkeypatch.setattr(config, "allowed_ids", [OWNER])
    # Словарные фильтры и узкий список тем — профиль для будущих агентов (`TopicScope`); токен kai-mcp его не использует
    # (tests/test_mcp_memory_trusted.py). Здесь роут получает узкий профиль, чтобы тот оставался под проверкой.
    monkeypatch.setattr(route, "TrustedScope", TopicScope)
    monkeypatch.setattr(search_route, "TrustedScope", TopicScope)
    for mod in (gate, mcp_memory_auth, mcp_read_auth, mcp_write_auth, mcp_practice_auth, mcp_notes_auth, cats_read_auth,
                sitter_lists_auth, care_write_auth, care_period_auth, cats_write_auth):
        monkeypatch.setattr(mod, "_limiter", cats_read_auth.FailureLimiter())
    monkeypatch.setattr(route, "_remember_limiter", route.DailyLimiter(rules.REMEMBER_LIMIT_PER_DAY))
    monkeypatch.setattr(route, "_undo_limiter", route.DailyLimiter(rules.UNDO_LIMIT_PER_DAY))
    monkeypatch.setattr(route, "_propose_limiter", route.DailyLimiter(rules.PROPOSE_LIMIT_PER_DAY))
    monkeypatch.setattr(search_route, "_limiter", search_route.DailyLimiter(search_route.DAILY_LIMIT))

    async def user_id(tg_id):
        return MARK if tg_id == OWNER else None

    monkeypatch.setattr(route, "get_user_id", user_id)
    monkeypatch.setattr(search_route, "get_user_id", user_id)
    import core.user_manager as um
    monkeypatch.setattr(um, "get_user_id", user_id)
    import core.claude_client as cc
    boom = AsyncMock(side_effect=AssertionError("наблюдение из MCP не должно звать LLM"))
    monkeypatch.setattr(cc, "_create_message", boom)
    monkeypatch.setattr(ms, "ask_claude", boom)
    monkeypatch.setattr(ms, "_embed", lambda *a, **k: [])                  # Voyage недоступен: только FTS
    import core.memory_rag as rag
    monkeypatch.setattr(rag, "_embed", lambda *a, **k: [])
    tg, alerts = AsyncMock(return_value=True), AsyncMock(return_value=True)
    monkeypatch.setattr(route, "notify_user", tg)
    import core.bot_notify as bn
    monkeypatch.setattr(bn, "notify_log_group", alerts)
    _clean()
    yield SimpleNamespace(llm=boom, tg=tg, alerts=alerts)
    _clean()


def _me():
    return insert_person(MARK, "Кай", is_self=True, status="confirmed")


def _other(name="Маша", user=MARK, **kw):
    from core.repos import pg_people_repo as prepo
    kw.setdefault("status", "confirmed")
    pid = insert_person(user, name, **kw)
    with get_engine().begin() as c:
        prepo.sync_norm(c, user, pid)
    return pid


def prop(fact=f"{W} вечером пьёт чай", headers=None, **kw):
    return TestClient(app).post(PROPOSE, json={"fact": fact, **kw}, headers=headers or H)


def rem(fact, headers=None, **kw):
    return TestClient(app).post(REMEMBER, json={"fact": fact, "about": "я", **kw}, headers=headers or H)


def search(q=W):
    r = TestClient(app).post(SEARCH, json={"query": q}, headers=HR)
    assert r.status_code == 200
    return [f["text"].split(": ", 1)[-1] for b in r.json()["blocks"] for f in b["facts"]]


def row(memory_id):
    with get_engine().connect() as c:
        return c.execute(text("SELECT * FROM memories WHERE id = :i"), {"i": memory_id}).mappings().first()


def count(user=MARK):
    with get_engine().connect() as c:
        return c.execute(text("SELECT count(*) FROM memories WHERE user_id = :u"), {"u": user}).scalar()


def journal(user=MARK):
    with get_engine().connect() as c:
        return c.execute(text("SELECT count(*) FROM mcp_memory_writes WHERE user_id = :u"), {"u": user}).scalar()


def _call(data, tg_id=OWNER):
    msg = SimpleNamespace(html_text="🔎 Claude заметил: текст. Верно?", edit_text=AsyncMock())
    return SimpleNamespace(data=data, from_user=SimpleNamespace(id=tg_id), answer=AsyncMock(), message=msg)


# ── предложение ──────────────────────────────────────────────────────────────

def test_propose_creates_a_pending_row_and_search_does_not_see_it():
    _me()
    r = prop()
    assert r.status_code == 200, r.text
    b = r.json()
    assert set(b) == {"id", "status"} and b["status"] == "pending"                 # только id и статус, без текста и без undo_id
    m = row(b["id"])
    assert (m["source"], m["review_status"], m["is_archived"], m["scope"]) == ("mcp_observation", "pending", False, "global")
    assert m["person_id"] is not None and m["key_name"].startswith("person_")
    assert search() == []                                                           # pending и rejected не видны поиску
    assert journal() == 0                                                           # журнала и undo у наблюдения нет


def test_answer_never_carries_the_fact_text():
    _me()
    r = prop(f"{W} секретная формулировка")
    assert "секретная" not in r.text and W not in r.text


def test_propose_calls_no_llm(env):
    _me()
    assert prop().status_code == 200
    env.llm.assert_not_awaited()


def test_propose_without_the_owner_card_writes_nothing():
    r = prop()
    assert r.status_code == 409 and r.json()["detail"]["code"] == "no_self_card" and count() == 0


def test_owner_gets_the_question_with_two_buttons_and_the_log_group_only_the_id(env):
    _me()
    b = prop(f"{W} вечером пьёт чай").json()
    args, kw = env.tg.await_args.args, env.tg.await_args.kwargs
    assert args[0] == OWNER and args[1] == f"🔎 Claude заметил: {W} вечером пьёт чай. Верно?"
    btns = kw["reply_markup"]["inline_keyboard"][0]
    assert [x["text"] for x in btns] == ["✅ Да", "❌ Нет"]
    assert [x["callback_data"] for x in btns] == [f"mcp_obs:y:{b['id']}", f"mcp_obs:n:{b['id']}"]
    assert all(len(x["callback_data"].encode()) <= 64 for x in btns)
    sent = env.alerts.await_args.args[0]
    assert str(b["id"]) in sent and W not in sent and "пьёт" not in sent


def test_the_text_is_escaped_in_the_message_and_angle_brackets_are_refused(env):
    _me()
    assert prop(f"{W} <b>жирно</b>").status_code == 422
    assert prop(f"{W} чай & кофе").status_code == 200
    assert "&amp;" in env.tg.await_args.args[1]


@pytest.mark.parametrize("bad", ["", "   ", "x" * 301, f"{W}\nвторая строка", f"{W}\x00"])
def test_bad_fact_is_refused_and_nothing_is_written(bad):
    _me()
    r = prop(bad)
    assert r.status_code == 422 and count() == 0


def test_a_default_category_and_a_named_one():
    _me()
    assert row(prop(f"{W} что-то совсем нейтральное").json()["id"])["category"] == "🛒 Предпочтения"
    assert row(prop(f"{W} любит ходить пешком", category="Работа").json()["id"])["category"].endswith("Работа")


# ── что отклоняется кодом ──────────────────────────────────────────────────────

def test_health_is_refused_even_about_the_owner():
    _me()
    r = prop(f"{W} аллергия на орехи")
    assert r.status_code == 422 and r.json()["detail"]["code"] == "health_not_allowed"
    r = prop(f"{W} нейтральный текст", category="Здоровье")
    assert r.status_code == 422 and r.json()["detail"]["code"] == "health_not_allowed"
    r = prop(f"{W} нейтральный текст", category="🦋 СДВГ")
    assert r.status_code == 422 and r.json()["detail"]["code"] == "health_not_allowed"
    assert count() == 0


@pytest.mark.parametrize("about", ["Маша", "Рыжик", "кот Рыжик", "Нет такого"])
def test_another_person_or_a_cat_is_refused_by_code(about):
    _me()
    _other("Маша")
    r = prop(about=about)
    assert r.status_code == 422 and r.json()["detail"]["code"] == "others_not_allowed" and count() == 0


def test_the_owner_may_be_named_with_a_self_word():
    _me()
    assert prop(about="Кай").status_code == 200


def test_person_id_and_cat_id_are_not_fields_of_propose():
    _me()
    pid = _other("Маша")
    assert prop(person_id=pid).status_code == 422
    assert prop(cat_id=1).status_code == 422
    assert prop(extra="x").status_code == 422
    assert count() == 0


@pytest.mark.parametrize("cat", ["Практика", "🔮 Практика", "Долги", "Бюджет", "Цели", "Фигуранты", "Нет такой темы"])
def test_closed_topics_are_refused(cat):
    _me()
    r = prop(category=cat)
    assert r.status_code == 422 and r.json()["detail"]["code"] == "closed_topic" and count() == 0


def test_the_cats_category_is_refused_for_the_owner():
    _me()
    assert prop(category="Коты").status_code == 422 and count() == 0


def test_the_narrowed_topic_setting_of_the_token_applies(monkeypatch):
    _me()
    monkeypatch.setattr(config, "mcp_memory_write_topics", "Работа")
    assert prop(category="Предпочтения").status_code == 422
    assert prop(category="Работа").status_code == 200


# ── повтор ───────────────────────────────────────────────────────────────────

def test_a_rejected_fact_is_not_proposed_again_and_nothing_is_sent(env):
    _me()
    first = prop().json()
    with get_engine().begin() as c:
        c.execute(text("UPDATE memories SET review_status = 'rejected' WHERE id = :i"), {"i": first["id"]})
    env.tg.reset_mock(), env.alerts.reset_mock()
    r = prop()
    assert r.status_code == 409 and r.json()["detail"]["code"] == "already_rejected"
    assert count() == 1
    env.tg.assert_not_awaited(), env.alerts.assert_not_awaited()


def test_a_tombstone_of_an_erased_rejected_fact_also_blocks():
    _me()
    first = prop().json()
    with get_engine().begin() as c:                      # как «Стереть» в карточке: текст очищен, ключ и rejected остались
        c.execute(text("UPDATE memories SET review_status = 'rejected', fact_text = '' WHERE id = :i"), {"i": first["id"]})
    assert prop().json()["detail"]["code"] == "already_rejected"


def test_a_pending_fact_is_not_sent_twice(env):
    _me()
    prop()
    env.tg.reset_mock()
    r = prop()
    assert r.status_code == 409 and r.json()["detail"]["code"] == "already_pending" and count() == 1
    env.tg.assert_not_awaited()


def test_a_confirmed_fact_is_known():
    _me()
    assert rem(f"{W} вечером пьёт чай").status_code == 200
    r = prop()
    assert r.status_code == 409 and r.json()["detail"]["code"] == "already_known" and count() == 1


def test_a_reworded_rejected_fact_is_not_caught():
    """Граница, записанная в ADR-0050: ключ — хеш нормализованного текста, перефразировка — другой ключ."""
    _me()
    first = prop(f"{W} вечером пьёт чай").json()
    with get_engine().begin() as c:
        c.execute(text("UPDATE memories SET review_status = 'rejected' WHERE id = :i"), {"i": first["id"]})
    assert prop(f"{W} по вечерам любит чай").status_code == 200


def test_the_same_fact_in_other_case_and_spaces_is_the_same_key():
    _me()
    prop(f"{W} вечером пьёт чай")
    r = prop(f"  {W.upper()}   вечером  пьёт чай ")
    assert r.status_code == 409


def test_an_archived_row_does_not_block():
    _me()
    first = prop().json()
    with get_engine().begin() as c:
        c.execute(text("UPDATE memories SET is_archived = true WHERE id = :i"), {"i": first["id"]})
    assert prop().status_code == 200 and count() == 2


def test_an_explicit_remember_after_a_no_makes_the_fact_confirmed():
    """Слова владелицы весомее прежнего «нет» на догадку: remember обновляет строку."""
    _me()
    first = prop().json()
    with get_engine().begin() as c:
        c.execute(text("UPDATE memories SET review_status = 'rejected' WHERE id = :i"), {"i": first["id"]})
    r = rem(f"{W} вечером пьёт чай")
    assert r.status_code == 200 and r.json()["id"] == first["id"] and r.json()["updated"] is True
    assert row(first["id"])["review_status"] == "confirmed" and search() == [f"{W} вечером пьёт чай"]


def test_parallel_proposals_of_one_fact_write_one_row():
    import threading
    _me()
    out = []

    def go():
        out.append(prop().status_code)

    ts = [threading.Thread(target=go) for _ in range(4)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert sorted(out) == [200, 409, 409, 409] and count() == 1


# ── лимит ────────────────────────────────────────────────────────────────────

def test_the_limit_is_ten_a_day_and_separate_from_remember():
    assert rules.PROPOSE_LIMIT_PER_DAY == 10 and rules.PROPOSE_LIMIT_PER_DAY != rules.REMEMBER_LIMIT_PER_DAY
    _me()
    codes = [prop(f"{W} факт номер {i}").status_code for i in range(11)]
    assert codes == [200] * 10 + [429]
    assert rem(f"{W} обычная запись").status_code == 200                          # лимит remember не тронут


def test_refusals_do_not_use_up_the_limit(monkeypatch):
    _me()
    monkeypatch.setattr(route, "_propose_limiter", route.DailyLimiter(2))
    assert prop(category="Практика").status_code == 422 and prop(about="Маша").status_code == 422
    assert prop(f"{W} аллергия на орехи").status_code == 422
    assert prop(f"{W} один").status_code == 200
    assert prop(f"{W} один").status_code == 409                                    # already_pending тоже не считается
    assert prop(f"{W} два").status_code == 200
    assert prop(f"{W} три").status_code == 429


# ── кнопки «Да» и «Нет» ────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_yes_confirms_and_search_finds_the_fact(env):
    from nexus.handlers.memory import cb_mcp_obs
    _me()
    b = prop().json()
    assert search() == []
    call = _call(f"mcp_obs:y:{b['id']}")
    await cb_mcp_obs(call)
    call.answer.assert_awaited_with(rules.OBS_WORDS["confirmed"])
    assert call.message.edit_text.await_args.kwargs["reply_markup"] is None
    m = row(b["id"])
    assert (m["review_status"], m["source"]) == ("confirmed", "mcp_observation")
    assert search() == [f"{W} вечером пьёт чай"]
    assert str(b["id"]) in env.alerts.await_args.args[0] and W not in env.alerts.await_args.args[0]


@pytest.mark.asyncio
async def test_no_rejects_and_search_never_sees_it():
    from nexus.handlers.memory import cb_mcp_obs
    _me()
    b = prop().json()
    call = _call(f"mcp_obs:n:{b['id']}")
    await cb_mcp_obs(call)
    call.answer.assert_awaited_with(rules.OBS_WORDS["rejected"])
    assert row(b["id"])["review_status"] == "rejected" and search() == []


@pytest.mark.asyncio
@pytest.mark.parametrize("first,second", [("y", "y"), ("n", "n"), ("y", "n"), ("n", "y")])
async def test_a_second_press_changes_nothing(first, second, env):
    from nexus.handlers.memory import cb_mcp_obs
    _me()
    b = prop().json()
    await cb_mcp_obs(_call(f"mcp_obs:{first}:{b['id']}"))
    state = dict(row(b["id"]))
    env.alerts.reset_mock()
    again = _call(f"mcp_obs:{second}:{b['id']}")
    await cb_mcp_obs(again)
    word = rules.OBS_WORDS["already_confirmed" if first == "y" else "already_rejected"]
    again.answer.assert_awaited_with(word)
    assert dict(row(b["id"])) == state                                              # даже updated_at не сдвинулся
    env.alerts.assert_not_awaited()


@pytest.mark.asyncio
async def test_after_no_the_fact_is_not_proposed_again(env):
    from nexus.handlers.memory import cb_mcp_obs
    _me()
    b = prop().json()
    await cb_mcp_obs(_call(f"mcp_obs:n:{b['id']}"))
    env.tg.reset_mock()
    r = prop()
    assert r.status_code == 409 and r.json()["detail"]["code"] == "already_rejected"
    env.tg.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_button_of_someone_else_does_nothing(monkeypatch):
    from nexus.handlers.memory import cb_mcp_obs
    import core.user_manager as um

    async def uid(tg):
        return OTHER_MARK if tg == 111 else (MARK if tg == OWNER else None)

    monkeypatch.setattr(um, "get_user_id", uid)
    _me()
    b = prop().json()
    call = _call(f"mcp_obs:y:{b['id']}", tg_id=111)
    await cb_mcp_obs(call)
    call.answer.assert_awaited_with(rules.OBS_WORDS["not_found"])
    assert row(b["id"])["review_status"] == "pending"


@pytest.mark.asyncio
async def test_the_button_touches_only_rows_of_observations(monkeypatch):
    """Подделанный callback с id чужого типа строки (обычный факт, ожидающий проверки) ничего не меняет."""
    from nexus.handlers.memory import cb_mcp_obs
    _me()
    pid = _other("Маша")
    with get_engine().begin() as c:
        mid = c.execute(text(
            "INSERT INTO memories (fact_text, key_name, category, user_id, person_id, source, review_status, scope) "
            "VALUES ('чужой ожидающий', 'k-test-propose', '👥 Люди', :u, :p, 'mcp', 'pending', 'global') RETURNING id"),
            {"u": MARK, "p": pid}).scalar_one()
    call = _call(f"mcp_obs:y:{mid}")
    await cb_mcp_obs(call)
    call.answer.assert_awaited_with(rules.OBS_WORDS["not_found"])
    assert row(mid)["review_status"] == "pending"


@pytest.mark.asyncio
@pytest.mark.parametrize("data", ["mcp_obs:y:abc", "mcp_obs:x:5", "mcp_obs:5", "mcp_obs:"])
async def test_a_broken_callback_is_ignored(data):
    from nexus.handlers.memory import cb_mcp_obs
    call = _call(data)
    await cb_mcp_obs(call)
    call.answer.assert_awaited_once_with()


@pytest.mark.asyncio
async def test_a_missing_row_answers_not_found():
    from nexus.handlers.memory import cb_mcp_obs
    call = _call("mcp_obs:y:999999999")
    await cb_mcp_obs(call)
    call.answer.assert_awaited_with(rules.OBS_WORDS["not_found"])
    call.message.edit_text.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_database_failure_in_the_button_is_logged_by_type_only(caplog, monkeypatch):
    from nexus.handlers.memory import cb_mcp_obs
    caplog.set_level(logging.DEBUG)

    async def boom(*a, **k):
        raise RuntimeError("секрет-наблюдение-в-тексте-ошибки")

    monkeypatch.setattr(rules, "decide_observation", boom)
    call = _call("mcp_obs:y:5")
    await cb_mcp_obs(call)
    assert "секрет-наблюдение" not in caplog.text and "RuntimeError" in caplog.text


# ── журналы ──────────────────────────────────────────────────────────────────

def test_fact_text_never_reaches_the_logs(caplog, monkeypatch):
    caplog.set_level(logging.DEBUG)
    _me()
    secret = f"{W} совсем-личная-формулировка"
    assert prop(secret).status_code == 200
    assert prop(secret).status_code == 409
    assert prop(secret + " аллергия").status_code == 422

    from core.repos import pg_mcp_memory_repo as repo

    def explode(**kw):
        raise RuntimeError("INSERT INTO memories ... " + kw["fact"])

    monkeypatch.setattr(repo, "propose_fact", explode)
    assert prop(secret + " иначе").status_code == 503
    assert "совсем-личная-формулировка" not in caplog.text and W not in caplog.text


# ── токены ───────────────────────────────────────────────────────────────────

def test_the_read_token_does_not_open_propose_and_a_wrong_one_neither():
    _me()
    assert prop(headers=HR).status_code == 401
    assert prop(headers={"Authorization": "Bearer " + "0" * 40}).status_code == 401
    assert TestClient(app).post(PROPOSE, json={"fact": "x"}).status_code == 401
    assert count() == 0


def test_the_write_token_does_not_open_the_search_route():
    assert TestClient(app).post(SEARCH, json={"query": W}, headers=H).status_code == 401


def test_propose_is_a_post_only_route_and_reads_nothing_from_the_url():
    c = TestClient(app)
    for method in ("GET", "PUT", "PATCH", "DELETE"):
        assert c.request(method, PROPOSE, headers=H).status_code in (404, 405)
    assert c.post(PROPOSE + "?fact=x", headers=H).status_code == 422


def test_the_gate_is_off_when_the_token_equals_the_notes_token(monkeypatch):
    _me()
    monkeypatch.setattr(config, "mcp_notes_token", TOKEN)
    assert prop().status_code == 401
