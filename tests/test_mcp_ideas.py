"""tests/test_mcp_ideas.py — идеи для kai-mcp: POST /api/mcp/notes/idea, /ideas, /idea/undo под отдельным токеном (ADR-0050).

Путь авторизации настоящий, база настоящая (notes, note_tags, note_tag_map, mcp_note_writes), LLM не вызывается вообще, Telegram
подменён. Все данные вымышленные; слово «зюзябрикс» — маркер.
"""
from __future__ import annotations

import logging
import re
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import text

from core import mcp_ideas as ideas
from core.config import config
from core.db import get_engine
from nexus.repos import pg_notes_repo
from miniapp.backend import (care_period_auth, care_write_auth, cats_read_auth, cats_write_auth, mcp_memory_auth,
                             mcp_memory_write_auth, mcp_notes_auth as gate, mcp_practice_auth, mcp_read_auth, mcp_write_auth,
                             sitter_lists_auth)
from miniapp.backend.app import app
from miniapp.backend.routes import mcp_notes as route
from fastapi.testclient import TestClient

TOKEN = "test-only-mcp-notes-token-" + "e5" * 8                # вымышленные, > 32 символов, разные
TOKEN_MEMORY = "test-only-mcp-memory-write-" + "c4" * 8
OWNER = 700000782
MARK, OTHER_MARK = "test-mcp-ideas-user", "test-mcp-ideas-other"
H = {"Authorization": f"Bearer {TOKEN}"}
HM = {"Authorization": f"Bearer {TOKEN_MEMORY}"}
IDEA, IDEAS, UNDO = "/api/mcp/notes/idea", "/api/mcp/notes/ideas", "/api/mcp/notes/idea/undo"
W = "зюзябрикс"
THREE = [("POST", IDEA), ("POST", IDEAS), ("POST", UNDO)]


def _sql(query, **params):
    with get_engine().begin() as c:
        c.execute(text(query), params)


def _clean():
    with get_engine().begin() as c:
        c.exec_driver_sql("DELETE FROM notes WHERE user_id IN (%s, %s)", (MARK, OTHER_MARK))      # журнал и теги — каскадом


def _tags():
    with get_engine().begin() as c:                                   # справочник общий: нужные теги есть, лишних не трогаем
        for code in ("💡 Идея", "📌 Важное"):
            c.execute(text("INSERT INTO note_tags (code) SELECT :c WHERE NOT EXISTS (SELECT 1 FROM note_tags WHERE code = :c)"),
                      {"c": code})


def n_tags():
    with get_engine().connect() as c:
        return c.execute(text("SELECT count(*) FROM note_tags")).scalar()


@pytest.fixture(autouse=True)
def env(monkeypatch):
    monkeypatch.setattr(config, "mcp_notes_token", TOKEN)
    monkeypatch.setattr(config, "mcp_notes_owner_tg_id", OWNER)
    monkeypatch.setattr(config, "mcp_memory_write_token", TOKEN_MEMORY)
    monkeypatch.setattr(config, "mcp_memory_write_owner_tg_id", OWNER)
    monkeypatch.setattr(config, "allowed_ids", [OWNER])
    for mod in (gate, mcp_memory_write_auth, mcp_memory_auth, mcp_read_auth, mcp_write_auth, mcp_practice_auth, cats_read_auth,
                sitter_lists_auth, care_write_auth, care_period_auth, cats_write_auth):
        monkeypatch.setattr(mod, "_limiter", cats_read_auth.FailureLimiter())
    monkeypatch.setattr(route, "_add_limiter", route.DailyLimiter(ideas.IDEA_LIMIT_PER_DAY))
    monkeypatch.setattr(route, "_undo_limiter", route.DailyLimiter(ideas.IDEA_UNDO_LIMIT_PER_DAY))
    monkeypatch.setattr(route, "_list_limiter", route.DailyLimiter(ideas.IDEA_LIST_LIMIT_PER_DAY))

    async def user_id(tg_id):
        return MARK if tg_id == OWNER else None

    monkeypatch.setattr(route, "get_user_id", user_id)
    import core.user_manager as um
    monkeypatch.setattr(um, "get_user_id", user_id)
    import core.claude_client as cc
    boom = AsyncMock(side_effect=AssertionError("идея из MCP не должна звать LLM"))
    monkeypatch.setattr(cc, "_create_message", boom)
    tg, alerts = AsyncMock(return_value=True), AsyncMock(return_value=True)
    monkeypatch.setattr(route, "notify_user", tg)
    import core.bot_notify as bn
    monkeypatch.setattr(bn, "notify_log_group", alerts)
    _tags()
    _clean()
    yield SimpleNamespace(llm=boom, tg=tg, alerts=alerts)
    _clean()


def add(t=f"{W} подкаст про карты", headers=None, **kw):
    return TestClient(app).post(IDEA, json={"text": t, **kw}, headers=headers or H)


def lst(headers=None, **kw):
    return TestClient(app).post(IDEAS, json=kw, headers=headers or H)


def undo(undo_id, headers=None):
    return TestClient(app).post(UNDO, json={"undo_id": undo_id}, headers=headers or H)


def note(note_id):
    with get_engine().connect() as c:
        return c.execute(text("SELECT * FROM notes WHERE id = :i"), {"i": note_id}).mappings().first()


def note_tags_of(note_id):
    with get_engine().connect() as c:
        return sorted(r[0] for r in c.execute(text(
            "SELECT t.code FROM note_tag_map m JOIN note_tags t ON t.id = m.tag_id WHERE m.note_id = :i"), {"i": note_id}))


def count(user=MARK):
    with get_engine().connect() as c:
        return c.execute(text("SELECT count(*) FROM notes WHERE user_id = :u"), {"u": user}).scalar()


def plain_note(title, user=MARK, tags=(), archived=False, date="2026-01-05"):
    with get_engine().begin() as c:
        nid = c.execute(text("INSERT INTO notes (title, user_id, is_archived, date) VALUES (:t, :u, :a, :d) RETURNING id"),
                        {"t": title, "u": user, "a": archived, "d": date}).scalar_one()
        for code in tags:
            c.execute(text("INSERT INTO note_tag_map (note_id, tag_id) SELECT :n, id FROM note_tags WHERE code = :c"),
                      {"n": nid, "c": code})
    return nid


def _call(data, tg_id=OWNER):
    msg = SimpleNamespace(html_text="💡 Claude записал идею: текст", edit_text=AsyncMock())
    return SimpleNamespace(data=data, from_user=SimpleNamespace(id=tg_id), answer=AsyncMock(), message=msg)


# ── запись ───────────────────────────────────────────────────────────────────

def test_an_idea_is_saved_without_an_llm_and_found_in_the_list(env):
    r = add()
    assert r.status_code == 200, r.text
    b = r.json()
    assert set(b) == {"id", "undo_id", "date", "tags"} and b["tags"] == ["💡 Идея"]
    n = note(b["id"])
    assert (n["title"], n["user_id"], n["is_archived"]) == (f"{W} подкаст про карты", MARK, False)
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", n["date"].isoformat()) and n["date"].isoformat() == b["date"]
    assert note_tags_of(b["id"]) == ["💡 Идея"]
    got = lst().json()["ideas"]
    assert got == [{"id": b["id"], "text": f"{W} подкаст про карты", "date": b["date"], "tags": ["💡 Идея"]}]
    env.llm.assert_not_awaited()


def test_the_answer_never_carries_the_idea_text():
    r = add(f"{W} секретная формулировка")
    assert "секретная" not in r.text and W not in r.text


def test_optional_tags_only_from_the_existing_ones():
    r = add(tags=["Важное"])                                             # без эмодзи и в другом регистре
    assert r.status_code == 200 and r.json()["tags"] == ["💡 Идея", "📌 Важное"]
    assert note_tags_of(r.json()["id"]) == ["💡 Идея", "📌 Важное"]
    r2 = add(f"{W} вторая", tags=["идея", "ВАЖНОЕ", "важное"])           # идея и повторы схлопываются
    assert r2.json()["tags"] == ["💡 Идея", "📌 Важное"]


def test_an_unknown_tag_is_refused_and_no_tag_is_created():
    before, notes_before = n_tags(), count()
    r = add(tags=["Важное", "тег-которого-нет-зюзя"])
    assert r.status_code == 422 and r.json()["detail"]["code"] == "unknown_tag"
    assert "Existing tags" in r.json()["detail"]["message"] and "тег-которого-нет-зюзя" not in r.json()["detail"]["message"]
    assert n_tags() == before and count() == notes_before                   # ни тега, ни заметки, ни половины записи


def test_tags_are_matched_exactly_not_by_substring():
    for bad in ("а", "вая", "Идея-ну-почти", "💡"):
        assert add(tags=[bad]).status_code == 422, bad
    assert count() == 0


def test_a_missing_idea_tag_is_a_409_and_writes_nothing():
    with get_engine().begin() as c:
        c.execute(text("UPDATE note_tags SET code = '🧊 Заморожено-зюзя' WHERE code = '💡 Идея'"))
    try:
        r = add()
        assert r.status_code == 409 and r.json()["detail"]["code"] == "no_idea_tag" and count() == 0
    finally:
        with get_engine().begin() as c:
            c.execute(text("UPDATE note_tags SET code = '💡 Идея' WHERE code = '🧊 Заморожено-зюзя'"))


@pytest.mark.parametrize("bad", ["", "   ", "x" * 501, f"{W}\nвторая строка", f"{W}\x00", f"{W} <b>жирно</b>", f"{W} a > b"])
def test_bad_text_is_refused_and_nothing_is_written(bad):
    r = add(bad)
    assert r.status_code == 422 and count() == 0


def test_the_limits_of_the_text_and_the_tag_list():
    assert add("x" * 500).status_code == 200
    assert add(f"{W} ещё", tags=[f"тег{i}" for i in range(6)]).status_code == 422     # больше 5 тегов; повторы схлопываются раньше счёта
    assert add(f"{W} ещё", tags=["Важное"] * 6).status_code == 200
    assert add(f"{W} ещё", tags=["x" * 41]).status_code == 422


def test_unknown_fields_are_refused():
    assert add(due="2026-12-31").status_code == 422
    assert add(remind=True).status_code == 422
    assert add(user_id="x").status_code == 422
    assert count() == 0


def test_no_deadline_and_no_reminder_are_stored():
    b = add().json()
    with get_engine().connect() as c:
        cols = {r[0] for r in c.execute(text("SELECT column_name FROM information_schema.columns WHERE table_name = 'notes'"))}
    assert not ({"deadline", "reminder", "due", "remind_at"} & cols) and note(b["id"])["title"]


# ── сообщение и лог-группа ─────────────────────────────────────────────────────

def test_the_bot_writes_nothing_about_an_idea(env):
    b = add(f"{W} подкаст про карты").json()
    args, kw = env.tg.await_args.args, env.tg.await_args.kwargs
    assert args[0] == OWNER and args[1] == ""       # пустой текст не отправляется (#492)
    btn = kw["reply_markup"]["inline_keyboard"][0][0]
    assert btn == {"text": "↩️ Отменить", "callback_data": f"mcp_idea_undo:{b['undo_id']}"}
    assert len(btn["callback_data"].encode()) <= 64


def test_the_log_group_gets_the_type_and_the_id_only(env):
    b = add(f"{W} чай & кофе").json()
    sent = env.alerts.await_args.args[0]
    assert str(b["id"]) in sent and W not in sent and "кофе" not in sent


def test_a_failed_message_does_not_fail_the_write(env):
    env.tg.side_effect = RuntimeError("telegram down")
    assert add().status_code == 200 and count() == 1


# ── список ───────────────────────────────────────────────────────────────────

def test_the_list_returns_the_last_twenty_by_default_newest_first_with_a_limit():
    ids = [add(f"{W} идея {i}").json()["id"] for i in range(25)]
    got = lst().json()["ideas"]
    assert len(got) == 20 and [g["id"] for g in got] == ids[::-1][:20]
    assert [g["id"] for g in lst(limit=3).json()["ideas"]] == ids[::-1][:3]
    assert len(lst(limit=50).json()["ideas"]) == 25


@pytest.mark.parametrize("limit", [0, -1, 51])
def test_a_bad_limit_is_refused(limit):
    assert lst(limit=limit).status_code == 422


def test_archived_ideas_other_notes_and_other_owners_are_not_listed():
    a = add(f"{W} живая").json()["id"]
    plain_note(f"{W} архивная идея", tags=["💡 Идея"], archived=True)
    plain_note(f"{W} просто заметка", tags=["📌 Важное"])
    plain_note(f"{W} чужая идея", user=OTHER_MARK, tags=["💡 Идея"])
    got = lst().json()["ideas"]
    assert [g["id"] for g in got] == [a]


def test_an_idea_from_the_bot_is_in_the_list_too_with_its_tags():
    nid = plain_note(f"{W} из бота", tags=["💡 Идея", "📌 Важное"])
    got = lst().json()["ideas"]
    assert got == [{"id": nid, "text": f"{W} из бота", "date": "2026-01-05", "tags": ["💡 Идея", "📌 Важное"]}]


def test_the_list_does_not_log_texts_or_ask_an_llm(env, caplog):
    caplog.set_level(logging.DEBUG)
    add(f"{W} личная-идея-в-тексте")
    lst()
    assert "личная-идея" not in caplog.text
    env.llm.assert_not_awaited()


# ── отмена ───────────────────────────────────────────────────────────────────

def test_undo_archives_the_idea_and_the_list_stops_showing_it(env):
    b = add().json()
    r = undo(b["undo_id"])
    assert r.status_code == 200 and r.json() == {"status": "undone", "id": b["id"]}
    assert note(b["id"])["is_archived"] is True and lst().json()["ideas"] == []
    assert env.tg.await_args.args[1] == ""
    assert str(b["id"]) in env.alerts.await_args.args[0] and W not in env.alerts.await_args.args[0]


def test_a_second_undo_changes_nothing(env):
    b = add().json()
    undo(b["undo_id"])
    env.tg.reset_mock()
    state = dict(note(b["id"]))
    r = undo(b["undo_id"])
    assert r.status_code == 200 and r.json()["status"] == "already_undone"
    assert dict(note(b["id"])) == state
    env.tg.assert_not_awaited()


def test_someone_elses_or_an_unknown_undo_id_is_a_404():
    with get_engine().begin() as c:
        nid = c.execute(text("INSERT INTO notes (title, user_id) VALUES ('чужая', :u) RETURNING id"), {"u": OTHER_MARK}).scalar_one()
        wid = c.execute(text("INSERT INTO mcp_note_writes (user_id, note_id) VALUES (:u, :n) RETURNING id"),
                        {"u": OTHER_MARK, "n": nid}).scalar_one()
    assert undo(wid).status_code == 404 and undo(999999999).status_code == 404
    assert note(nid)["is_archived"] is False


def test_an_idea_older_than_seven_days_cannot_be_undone():
    b = add().json()
    with get_engine().begin() as c:
        c.execute(text("UPDATE mcp_note_writes SET created_at = now() - interval '8 days' WHERE id = :i"), {"i": b["undo_id"]})
    r = undo(b["undo_id"])
    assert r.status_code == 410 and r.json()["detail"]["code"] == "expired"
    assert note(b["id"])["is_archived"] is False


def test_an_idea_archived_by_the_owner_meanwhile_is_still_undone_without_harm():
    b = add().json()
    with get_engine().begin() as c:
        c.execute(text("UPDATE notes SET is_archived = true WHERE id = :i"), {"i": b["id"]})
    assert undo(b["undo_id"]).json()["status"] == "undone"


def test_only_notes_written_through_mcp_can_be_undone():
    """Журнал — единственный путь: заметка из бота отмене через токен не поддаётся, подобрать её id нельзя."""
    nid = plain_note(f"{W} из бота", tags=["💡 Идея"])
    assert undo(nid).status_code == 404 and note(nid)["is_archived"] is False


@pytest.mark.asyncio
async def test_the_button_and_the_route_give_the_same_result():
    from nexus.handlers.notes import cb_mcp_idea_undo
    a, b = add(f"{W} раз").json(), add(f"{W} два").json()
    assert undo(a["undo_id"]).json()["status"] == "undone"
    call = _call(ideas.UNDO_CALLBACK + str(b["undo_id"]))
    await cb_mcp_idea_undo(call)
    call.answer.assert_awaited_with(ideas.UNDO_WORDS["undone"])
    assert call.message.edit_text.await_args.kwargs["reply_markup"] is None
    assert note(a["id"])["is_archived"] is True and note(b["id"])["is_archived"] is True
    again = _call(ideas.UNDO_CALLBACK + str(b["undo_id"]))
    await cb_mcp_idea_undo(again)
    again.answer.assert_awaited_with(ideas.UNDO_WORDS["already_undone"])


@pytest.mark.asyncio
async def test_a_button_of_someone_else_does_nothing(monkeypatch):
    from nexus.handlers.notes import cb_mcp_idea_undo
    import core.user_manager as um

    async def uid(tg):
        return OTHER_MARK if tg == 111 else (MARK if tg == OWNER else None)

    monkeypatch.setattr(um, "get_user_id", uid)
    b = add().json()
    call = _call(ideas.UNDO_CALLBACK + str(b["undo_id"]), tg_id=111)
    await cb_mcp_idea_undo(call)
    call.answer.assert_awaited_with(ideas.UNDO_WORDS["not_found"])
    assert note(b["id"])["is_archived"] is False


@pytest.mark.asyncio
@pytest.mark.parametrize("data", ["mcp_idea_undo:abc", "mcp_idea_undo:"])
async def test_a_broken_callback_is_ignored(data):
    from nexus.handlers.notes import cb_mcp_idea_undo
    call = _call(data)
    await cb_mcp_idea_undo(call)
    call.answer.assert_awaited_once_with()


@pytest.mark.parametrize("body", [{}, {"undo_id": 0}, {"undo_id": "x"}, {"undo_id": 1, "x": 2}])
def test_undo_body_is_validated(body):
    assert TestClient(app).post(UNDO, json=body, headers=H).status_code == 422


# ── лимиты ───────────────────────────────────────────────────────────────────

def test_limits_are_fifty_fifty_and_three_hundred_and_refusals_do_not_count(monkeypatch):
    assert (ideas.IDEA_LIMIT_PER_DAY, ideas.IDEA_UNDO_LIMIT_PER_DAY, ideas.IDEA_LIST_LIMIT_PER_DAY) == (50, 50, 300)
    monkeypatch.setattr(route, "_add_limiter", route.DailyLimiter(2))
    monkeypatch.setattr(route, "_undo_limiter", route.DailyLimiter(1))
    assert add("").status_code == 422 and add(tags=["нет-зюзя"]).status_code == 422             # отказы не считаются
    a, b = add(f"{W} раз").json(), add(f"{W} два").json()
    assert add(f"{W} три").status_code == 429
    assert undo(999999).status_code == 404 and undo(a["undo_id"]).status_code == 200
    assert undo(b["undo_id"]).status_code == 429
    monkeypatch.setattr(route, "_list_limiter", route.DailyLimiter(1))
    assert lst().status_code == 200 and lst().status_code == 429


def test_owner_without_user_id_gets_409(monkeypatch):
    async def none(tg):
        return None

    monkeypatch.setattr(route, "get_user_id", none)
    r = add()
    assert r.status_code == 409 and r.json()["detail"]["code"] == "no_owner"


# ── логи ─────────────────────────────────────────────────────────────────────

def test_idea_text_never_reaches_the_logs(caplog, monkeypatch):
    caplog.set_level(logging.DEBUG)
    secret = f"{W} совсем-личная-идея"
    assert add(secret).status_code == 200
    assert add(secret + " <").status_code == 422
    from nexus.repos import pg_notes_repo as repo

    def explode(*a, **k):
        raise RuntimeError("INSERT INTO notes ... " + a[1])

    monkeypatch.setattr(repo, "_idea_add_sync", explode)
    assert add(secret + " иначе").status_code == 503
    assert "совсем-личная-идея" not in caplog.text and W not in caplog.text


# ── токены и маршруты ──────────────────────────────────────────────────────────

def _gated():
    from fastapi.routing import APIRoute

    def has_gate(dep):
        return any(d.call is gate.mcp_notes_gate or has_gate(d) for d in dep.dependencies)

    return sorted((m, r.path) for r in app.routes if isinstance(r, APIRoute) and has_gate(r.dependant) for m in sorted(r.methods))


def _walk(headers) -> dict:
    from tests.test_mcp_memory_write import ALL_METHODS
    paths: dict = {}
    for r in app.routes:
        p, ms = getattr(r, "path", None), getattr(r, "methods", None)
        if p:
            paths.setdefault(p, set()).update(ms or [])
    c = TestClient(app, raise_server_exceptions=False)
    out = {}
    for path, declared in sorted(paths.items()):
        url = re.sub(r"\{[^}]*\}", "1", path)
        for method in sorted((set(declared) | set(ALL_METHODS)) - {"HEAD", "OPTIONS"}):
            kw = {"json": {}} if method in ("POST", "PUT", "PATCH") else {}
            with_t = c.request(method, url, headers=headers, **kw).status_code
            without = c.request(method, url, **kw).status_code
            norm = lambda code: 401 if code == 429 else code                   # noqa: E731
            out[(method, path)] = (norm(with_t), norm(without), with_t)
    return out


def test_the_notes_gate_is_attached_to_exactly_the_three_routes():
    assert _gated() == sorted(THREE)
    c = TestClient(app)
    for url in (IDEA, IDEAS, UNDO):
        for method in ("GET", "PUT", "PATCH", "DELETE"):
            assert c.request(method, url, headers=H).status_code in (404, 405)
        assert c.post(url + "?text=x&limit=1", headers=H).status_code in (422, 200)       # из адреса ничего не читается
    assert c.post(IDEA + "?text=x", headers=H).status_code == 422


def test_the_notes_token_opens_exactly_the_three_posts_across_all_routes(monkeypatch):
    """ГЛАВНЫЙ тест: все маршруты приложения (app.routes) всеми методами с токеном заметок."""
    walk = _walk(H)
    assert len(walk) > 500
    opened = {k for k, (w, wo, _) in walk.items() if w != wo}
    assert opened == set(THREE), sorted(opened ^ set(THREE))
    bad = [f"{m} {p} -> {raw}" for (m, p), (w, wo, raw) in walk.items() if (m, p) not in set(THREE) and w not in (401, 403, 404, 405, 422)
           and w != wo]
    assert not bad, "\n".join(bad)
    assert all(raw < 500 for _, _, raw in walk.values())
    for key in (("POST", "/api/mcp/memory/search"), ("POST", "/api/mcp/memory/remember"), ("POST", "/api/mcp/memory/propose"),
                ("POST", "/api/mcp/memory/undo"), ("POST", "/api/mcp/tasks"), ("POST", "/api/mcp/practice"), ("GET", "/api/memory")):
        assert walk[key][0] in (401, 403, 404), key


def test_the_memory_write_token_opens_no_note_route_and_the_notes_token_no_memory_route():
    for url in (IDEA, IDEAS, UNDO):
        assert TestClient(app).post(url, json={"text": "x", "undo_id": 1}, headers=HM).status_code == 401
    for url in ("/api/mcp/memory/remember", "/api/mcp/memory/propose", "/api/mcp/memory/undo", "/api/mcp/memory/search"):
        assert TestClient(app).post(url, json={"fact": "x", "about": "я"}, headers=H).status_code == 401


def test_a_wrong_or_missing_token_is_a_401():
    for h in ({}, {"Authorization": "Bearer " + "0" * 40}, {"Authorization": "Basic " + TOKEN}, {"Authorization": TOKEN}):
        assert TestClient(app).post(IDEA, json={"text": W}, headers=h).status_code == 401
    assert count() == 0


def test_ten_bad_attempts_close_the_door_for_the_right_token_too():
    c = TestClient(app)
    for _ in range(11):
        c.post(IDEA, json={"text": W}, headers={"Authorization": "Bearer " + "1" * 40})
    assert c.post(IDEA, json={"text": W}, headers=H).status_code == 429


@pytest.mark.parametrize("attr,value", [("mcp_notes_token", "x" * 31), ("mcp_notes_owner_tg_id", 0), ("mcp_notes_owner_tg_id", 111)])
def test_the_gate_is_off_when_the_token_is_short_or_the_owner_is_unset_or_not_allowed(monkeypatch, attr, value):
    monkeypatch.setattr(config, attr, value)
    assert add().status_code == 401


@pytest.mark.parametrize("other", ["mcp_memory_write_token", "mcp_memory_read_token", "mcp_write_token", "mcp_read_token",
                                   "mcp_practice_token", "cats_read_token", "booking_service_token"])
def test_the_gate_is_off_when_the_token_equals_another_service_token(monkeypatch, other):
    monkeypatch.setattr(config, other, TOKEN)
    assert add().status_code == 401


@pytest.mark.parametrize("gate_mod,tok_attr,owner_attr", [
    (mcp_read_auth, "mcp_read_token", "mcp_read_owner_tg_id"), (mcp_write_auth, "mcp_write_token", "mcp_write_owner_tg_id"),
    (mcp_practice_auth, "mcp_practice_token", "mcp_practice_owner_tg_id"),
    (mcp_memory_auth, "mcp_memory_read_token", "mcp_memory_read_owner_tg_id"),
    (mcp_memory_write_auth, "mcp_memory_write_token", "mcp_memory_write_owner_tg_id")])
def test_every_other_mcp_gate_switches_off_when_it_shares_the_notes_token(monkeypatch, gate_mod, tok_attr, owner_attr):
    monkeypatch.setattr(config, tok_attr, "z" * 40)
    monkeypatch.setattr(config, owner_attr, OWNER)
    assert gate_mod._enabled() is True
    monkeypatch.setattr(config, tok_attr, TOKEN)
    assert gate_mod._enabled() is False


# ── недельный пинг заметок и идеи (issue #385) ──────────────────────────────────────────

def _old(note_id):
    with get_engine().begin() as c:
        c.execute(text("UPDATE notes SET date = '2026-01-05' WHERE id = :i"), {"i": note_id})      # часы тестов заморожены


def _plain_note(title, tags=()):
    from nexus.repos.notes_tables import note_tag_map, note_tags, notes
    with get_engine().begin() as c:
        nid = c.execute(notes.insert().values(title=title, date="2026-01-05", user_id=MARK, is_archived=False).returning(notes.c.id)).scalar()
        for code in tags:
            tid = c.execute(text("SELECT id FROM note_tags WHERE code = :c"), {"c": code}).scalar()
            c.execute(note_tag_map.insert().values(note_id=nid, tag_id=tid))
    return nid


@pytest.mark.asyncio
async def test_the_weekly_digest_does_not_count_ideas():
    from nexus.repos.pg_notes_repo import PgNotesRepo
    b = add().json()
    _old(b["id"])
    assert await PgNotesRepo().find_older_than_days(user_id=MARK, days=7) == []


@pytest.mark.asyncio
async def test_the_digest_counts_plain_notes_and_skips_an_idea_with_other_tags():
    from nexus.repos.pg_notes_repo import PgNotesRepo
    idea_id = _plain_note(f"{MARK} идея с тегами", ("💡 Идея", "📌 Важное"))
    plain = _plain_note(f"{MARK} обычная заметка", ("📌 Важное",))
    bare = _plain_note(f"{MARK} без тегов")
    found = {n.id for n in await PgNotesRepo().find_older_than_days(user_id=MARK, days=7)}
    assert found == {str(plain), str(bare)} and str(idea_id) not in found


@pytest.mark.asyncio
async def test_ideas_still_show_in_the_list_and_the_search():
    from nexus.repos.pg_notes_repo import PgNotesRepo
    b = add().json()
    _old(b["id"])
    assert [i["id"] for i in await PgNotesRepo().list_ideas(MARK, 20)] == [b["id"]]
    assert str(b["id"]) in {n.id for n in await PgNotesRepo().list_recent(user_id=MARK, limit=50)}


@pytest.mark.parametrize("touch", [
    lambda i: pg_notes_repo._update_tags_sync(str(i), ["💡 Идея", "работа"], MARK),
    lambda i: _sql("UPDATE notes SET title = title || ' правка', updated_at = now() WHERE id = :i", i=i),
])
def test_an_idea_she_changed_since_is_not_archived(touch):
    b = add().json()
    touch(b["id"])
    r = undo(b["undo_id"])
    assert r.status_code == 409 and r.json()["detail"]["code"] == "changed"
    assert note(b["id"])["is_archived"] is False


def test_another_owner_changes_neither_the_tags_nor_the_time():
    b = add().json()
    before = dict(note(b["id"]))
    pg_notes_repo._update_tags_sync(str(b["id"]), ["работа"], OTHER_MARK)
    assert dict(note(b["id"])) == before
    assert undo(b["undo_id"]).json()["status"] == "undone"
