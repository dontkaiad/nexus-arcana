"""tests/test_mcp_memory_search.py — поиск по Памяти для kai-mcp: POST /api/mcp/memory/search (ADR-0048).

Путь авторизации настоящий, база настоящая (memories, people, cats), вектор-нога выключена (нет сети), LLM не вызывается вообще.
Все данные вымышленные: Кай (владелец), Маша и Игорь (другие люди), кот Рыжик; слово «зюзябрикс» — маркер поиска.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import date
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import delete, insert

from core import memory_search as ms
from core.config import config
from core.db import get_engine
from core.memory_mcp_scope import SENSITIVE_RX_PY, TopicScope
from core.memory_subjects import keyword_category
from core.repos.memories_table import memories
from core.repos.people_tables import people
from miniapp.backend import (care_period_auth, care_write_auth, cats_read_auth, cats_write_auth, mcp_memory_auth as gate,
                             mcp_practice_auth, mcp_read_auth, mcp_write_auth, sitter_lists_auth)
from miniapp.backend.app import app
from miniapp.backend.routes import mcp_memory as route
from tests._people_helpers import insert_person
from tests._legacy_rows import guard_off

from fastapi.testclient import TestClient

TOKEN = "test-only-mcp-memory-" + "b9" * 11                 # вымышленный, > 32 символов
TOKEN_R = "test-only-mcp-read-" + "e5" * 10
OWNER = 700000777
MARK, OTHER_MARK = "test-mcp-memory-user", "test-mcp-memory-other"
H = {"Authorization": f"Bearer {TOKEN}"}
URL = "/api/mcp/memory/search"
W = "зюзябрикс"


def _clean():
    with get_engine().begin() as c:
        c.execute(delete(memories).where(memories.c.user_id.in_([MARK, OTHER_MARK])))
        c.execute(delete(people).where(people.c.user_id.in_([MARK, OTHER_MARK])))
        c.exec_driver_sql("DELETE FROM cats WHERE user_id IN (%s, %s)", (MARK, OTHER_MARK))


@pytest.fixture(autouse=True)
def env(monkeypatch):
    monkeypatch.setattr(config, "mcp_memory_read_token", TOKEN)
    monkeypatch.setattr(config, "mcp_memory_read_owner_tg_id", OWNER)
    monkeypatch.setattr(config, "mcp_memory_read_topics", "")
    monkeypatch.setattr(config, "allowed_ids", [OWNER])
    # Словарные фильтры и узкий список тем — профиль для будущих агентов (`TopicScope`); токен kai-mcp его не использует
    # (tests/test_mcp_memory_trusted.py). Здесь роут получает узкий профиль, чтобы тот оставался под проверкой.
    monkeypatch.setattr(route, "TrustedScope", TopicScope)
    for mod in (gate, mcp_read_auth, mcp_write_auth, mcp_practice_auth, cats_read_auth, sitter_lists_auth, care_write_auth,
                care_period_auth, cats_write_auth):
        monkeypatch.setattr(mod, "_limiter", cats_read_auth.FailureLimiter())
    monkeypatch.setattr(route, "_limiter", route.DailyLimiter(route.DAILY_LIMIT))

    async def user_id(tg_id):
        return MARK if tg_id == OWNER else None

    monkeypatch.setattr(route, "get_user_id", user_id)
    boom = AsyncMock(side_effect=AssertionError("поиск MCP не должен звать LLM"))
    monkeypatch.setattr(ms, "ask_claude", boom)
    monkeypatch.setattr(ms, "_embed", lambda *a, **k: [])      # Voyage недоступен: только FTS
    _clean()
    yield boom
    _clean()


def _ins(fact, category="🛒 Предпочтения", user=MARK, person_id=None, related="", key="", cat_id=None, status="confirmed"):
    with get_engine().begin() as c, guard_off(c):             # a read test needs rows the guard would refuse
        return c.execute(insert(memories).values(
            fact_text=fact, key_name=key, category=category, related_to=related, user_id=user, review_status=status,
            person_id=person_id, cat_id=cat_id, scope="global").returning(memories.c.id)).scalar_one()


def _me():
    return insert_person(MARK, "Кай", is_self=True, status="confirmed")


def _other(name="Маша", **kw):
    from core.repos import pg_people_repo as prepo
    pid = insert_person(MARK, name, status="confirmed", **kw)
    with get_engine().begin() as c:
        prepo.sync_norm(c, MARK, pid)
    return pid


def post(q=W, headers=None, **kw):
    return TestClient(app).post(URL, json={"query": q}, headers=headers or H, **kw)


def texts(r):
    return [f["text"] for b in r.json()["blocks"] for f in b["facts"]]


# ── что открыто ────────────────────────────────────────────────────────────────

def test_own_health_and_adhd_are_found():
    me = _me()
    a = _ins(f"{W} аллергия на орехи", "🏥 Здоровье", person_id=me)
    b = _ins(f"{W} гиперфокус по вечерам", "🦋 СДВГ", person_id=me)
    c = _ins(f"{W} принимаю витамины", "🏥 Здоровье")            # без person_id, без чужих имён: мой
    r = post()
    assert r.status_code == 200
    assert {f["id"] for bl in r.json()["blocks"] for f in bl["facts"]} == {a, b, c}
    assert {bl["about"] for bl in r.json()["blocks"]} == {"я", "без привязки к человеку"}


@pytest.mark.parametrize("category", ["👥 Люди", "🛒 Предпочтения", "💼 Работа", "🏠 Быт", "🔄 Паттерн", "💡 Инсайт", "🐾 Коты"])
def test_open_categories_are_returned(category):
    i = _ins(f"{W} факт", category)
    assert [f["id"] for b in post().json()["blocks"] for f in b["facts"]] == [i]


def test_cat_health_is_open():
    from sqlalchemy import text
    with get_engine().begin() as c:
        cid = c.execute(text("INSERT INTO cats (user_id, name) VALUES (:u, 'Рыжик') RETURNING id"), {"u": MARK}).scalar_one()
    i = _ins(f"{W} аллергия на курицу, лечение у ветеринара", "🐾 Коты", cat_id=cid)
    r = post()
    assert [f["id"] for b in r.json()["blocks"] for f in b["facts"]] == [i]
    assert r.json()["blocks"][0]["about"] == "кот Рыжик"


@pytest.mark.parametrize("category", ["🔮 Практика", "🎭 Фигуранты", "💰 Лимит", "🔒 Постоянные", "📥 Доход", "📋 Долги",
                                      "🎯 Цели", "", "🗂 Прочее", "❓ Проверить автора", "Что-то новое"])
def test_closed_and_unknown_categories_are_hidden(category):
    _ins(f"{W} факт", category)
    assert post().json()["blocks"] == []


def test_service_keys_are_hidden_even_in_an_open_category():
    for key in ("tz_700000777", "city_700000777", "income_1", "лимит_еда"):
        _ins(f"{W} {key}", "🏠 Быт", key=key)
    ok = _ins(f"{W} обычный", "🏠 Быт", key="person_1_likes_abcdef12")
    assert [f["id"] for b in post().json()["blocks"] for f in b["facts"]] == [ok]


def test_pending_and_other_owner_are_hidden():
    _ins(f"{W} ожидает", status="pending")
    _ins(f"{W} чужой владелец", user=OTHER_MARK)
    assert post().json()["blocks"] == []


# ── чужое здоровье ─────────────────────────────────────────────────────────────

def test_other_persons_health_is_hidden_in_any_category():
    _me()
    masha = _other("Маша")
    _ins(f"{W} аллергия на орехи", "🏥 Здоровье", person_id=masha)
    _ins(f"{W} принимает лекарства", "👥 Люди", person_id=masha)
    _ins(f"{W} диагноз поставили в прошлом году", "💼 Работа", person_id=masha)
    _ins(f"{W} дерганая из-за сдвг", "🔄 Паттерн", person_id=masha)
    assert post().json()["blocks"] == []


def test_health_without_person_id_is_hidden_when_it_names_someone():
    _me()
    _other("Маша")
    _ins(f"{W} аллергия на орехи", "🏥 Здоровье", related="Маша")                      # связь в related_to
    _ins(f"у Маши {W} болит голова", "🏥 Здоровье")                                    # имя в тексте (форма «Маши»)
    _ins(f"{W} гиперфокус у Игоря", "🦋 СДВГ", related="Игорь | Гоша")
    assert post().json()["blocks"] == []


def test_health_of_an_unlinked_person_card_is_hidden_through_an_alias():
    _me()
    _other("Мария", aliases=["Машуня"])
    _ins(f"Машуня {W} лечение зубов", "🏥 Здоровье")
    assert post().json()["blocks"] == []


def test_unlinked_people_category_health_is_hidden_but_plain_facts_stay():
    _ins(f"{W} аллергия на цитрусы", "👥 Люди")                  # непонятно чья — здоровье закрыто
    ok = _ins(f"{W} любит чай", "👥 Люди")
    assert [f["id"] for b in post().json()["blocks"] for f in b["facts"]] == [ok]


def test_other_persons_non_health_facts_are_open():
    _me()
    masha = _other("Маша")
    i = _ins(f"{W} любит чай с мятой", "🛒 Предпочтения", person_id=masha)
    r = post()
    assert [f["id"] for b in r.json()["blocks"] for f in b["facts"]] == [i]
    assert r.json()["blocks"][0]["about"] == "Маша"


def test_direct_path_is_filtered_too():
    _me()
    masha = _other("Маша")
    ok = _ins("не любит громкую музыку", "🛒 Предпочтения", person_id=masha)
    _ins("не любит принимать таблетки и лекарства", "🛒 Предпочтения", person_id=masha)
    _ins("не любит сдвг-терапию", "🛒 Предпочтения", person_id=masha)
    r = post("что не любит Маша")
    assert [f["id"] for b in r.json()["blocks"] for f in b["facts"]] == [ok]


def test_birthdays_follow_the_people_topic(monkeypatch):
    _me()
    _other("Маша", birthday=date(1990, 3, 5), birthday_year_known=False)
    r = post("когда у Маши др")
    assert r.status_code == 200 and any("05.03" in t for t in texts(r))
    monkeypatch.setattr(config, "mcp_memory_read_topics", "Работа")
    assert post("когда у Маши др").json()["blocks"] == []


# ── токен, список тем, владелец ───────────────────────────────────────────────

def test_token_without_health_topics_does_not_see_them(monkeypatch):
    me = _me()
    _ins(f"{W} аллергия на орехи", "🏥 Здоровье", person_id=me)
    _ins(f"{W} гиперфокус", "🦋 СДВГ", person_id=me)
    ok = _ins(f"{W} любит чай", "🛒 Предпочтения")
    monkeypatch.setattr(config, "mcp_memory_read_topics", "Предпочтения, Работа")
    assert [f["id"] for b in post().json()["blocks"] for f in b["facts"]] == [ok]


def test_topic_setting_can_only_narrow():
    assert TopicScope.from_setting("Практика, Деньги, Доход").open_categories == []
    assert TopicScope.from_setting("").open_categories != []
    assert "🔮 Практика" not in TopicScope.from_setting("Практика, Люди").open_categories


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer nope-" + "x" * 40}, {"Authorization": "Basic abc"},
                                     {"Authorization": f"Bearer {TOKEN_R}"}, {"Authorization": f"tma {TOKEN}"}])
def test_wrong_or_missing_token_is_401(headers):
    r = TestClient(app).post(URL, json={"query": W}, headers=headers)
    assert r.status_code == 401


def test_brute_force_gets_429_even_for_the_right_token():
    for _ in range(11):
        TestClient(app).post(URL, json={"query": W}, headers={"Authorization": "Bearer bad" + "z" * 40})
    assert post().status_code == 429


@pytest.mark.parametrize("field", ["mcp_read_token", "mcp_write_token", "mcp_practice_token", "cats_read_token", "booking_service_token"])
def test_token_equal_to_another_service_token_switches_the_gate_off(monkeypatch, field):
    monkeypatch.setattr(config, field, TOKEN)
    assert post().status_code == 401


def test_other_gates_reject_the_memory_token(monkeypatch):
    for f, owner in (("mcp_read_token", "mcp_read_owner_tg_id"), ("mcp_write_token", "mcp_write_owner_tg_id"),
                     ("mcp_practice_token", "mcp_practice_owner_tg_id")):
        monkeypatch.setattr(config, f, TOKEN)
        monkeypatch.setattr(config, owner, OWNER)
    assert mcp_read_auth._enabled() is False and mcp_write_auth._enabled() is False and mcp_practice_auth._enabled() is False


def test_token_opens_nothing_else():
    c = TestClient(app)
    for path in ("/api/tasks", "/api/memory", "/api/cats", "/api/people"):
        assert c.get(path, headers=H).status_code in (401, 403, 404)
    assert c.get(URL, headers=H).status_code in (404, 405)         # запрос только в теле, GET не отвечает
    assert c.post(URL + "?q=" + W, headers=H).status_code == 422    # из адреса запрос не читается


def test_other_owner_gets_nothing_of_the_first():
    _ins(f"{W} факт владельца")
    _ins(f"{W} факт чужого", user=OTHER_MARK)
    assert texts(post()) == [f"{W} факт владельца"]


# ── форма ответа, тёзки, негация, сбои ────────────────────────────────────────

def test_shape_note_and_no_sources():
    _me()
    _ins(f"{W} любит чай", key="person_1_likes_abcdef12")
    r = post()
    body = r.json()
    assert set(body) == {"note", "owner", "blocks"} and body["note"] == route.NOTE
    fact = body["blocks"][0]["facts"][0]
    assert set(fact) == {"id", "text", "category", "date", "topic", "section", "section_name"}
    assert "закрыт" in body["note"] and "для этого запроса" not in body["note"]
    assert post("совсем ничего такого").json()["note"] == route.NOTE      # пустой ответ несёт ту же заметку


def test_at_most_ten_facts():
    for i in range(15):
        _ins(f"{W} факт номер {i}")
    assert len(texts(post())) == 10


def test_namesakes_are_separate_blocks():
    _me()
    a, b = _other("Маша"), _other("Маша", relation="friend")
    _ins(f"{W} любит чай", person_id=a)
    _ins(f"{W} любит кофе", person_id=b)
    abouts = [bl["about"] for bl in post().json()["blocks"]]
    assert len(abouts) == 2 and len(set(abouts)) == 2 and all("Маша" in x for x in abouts)


def test_negation_queries_keep_the_filter():
    me = _me()
    ok = _ins(f"{W} не ем рыбу", "🛒 Предпочтения", person_id=me)
    _ins(f"{W} не ем орехи, аллергия", "🛒 Предпочтения", person_id=_other("Маша"))
    r = post(f"что я не ем {W}")
    assert [f["id"] for b in r.json()["blocks"] for f in b["facts"]] == [ok]


def test_vector_search_unavailable_still_answers_from_fts(monkeypatch):
    monkeypatch.setattr(ms, "_embed", lambda *a, **k: None)
    i = _ins(f"{W} любит чай")
    r = post()
    assert r.status_code == 200 and [f["id"] for b in r.json()["blocks"] for f in b["facts"]] == [i]


def test_no_llm_is_called(env):
    _ins(f"{W} любит чай")
    assert post().status_code == 200
    env.assert_not_called()


def test_query_and_fact_texts_never_reach_the_logs(caplog, monkeypatch):
    caplog.set_level(logging.DEBUG)
    secret_q, secret_fact = "уникальныйзапросксплуатация", "секретныйфакттеста"
    _ins(f"{secret_q} {secret_fact}")
    assert post(secret_q).status_code == 200
    # сбой БД в ноге FTS: текст исключения не должен нести слова запроса
    def broken(*a, **k):
        raise RuntimeError(f"boom {secret_q}")
    monkeypatch.setattr(route.memory_look.memory_search, "answer", AsyncMock(side_effect=broken))
    assert post(secret_q).status_code == 503
    assert secret_q not in caplog.text and secret_fact not in caplog.text


def test_empty_or_oversized_query_is_422():
    assert TestClient(app).post(URL, json={"query": "  "}, headers=H).status_code == 422
    assert TestClient(app).post(URL, json={"query": "я" * 301}, headers=H).status_code == 422
    assert TestClient(app).post(URL, json={"query": W, "extra": 1}, headers=H).status_code == 422


def test_daily_limit(monkeypatch):
    monkeypatch.setattr(route, "_limiter", route.DailyLimiter(2))
    assert [post().status_code for _ in range(3)] == [200, 200, 429]


# ── регэксп чувствительных слов согласован с разметкой фактов ─────────────────────

@pytest.mark.parametrize("fact", ["аллергия на орехи", "принимает таблетки", "сдвг и гиперфокус", "панические атаки",
                                  "диагноз биполярное расстройство"])
def test_sensitive_regex_covers_the_health_and_adhd_categories(fact):
    import re
    assert keyword_category(fact) in ("🏥 Здоровье", "🦋 СДВГ")
    assert re.search(SENSITIVE_RX_PY, fact.lower())


@pytest.mark.parametrize("fact", ["болеет уже неделю", "лежал в госпитале", "перенёс инсульт", "сломала ногу, перелом"])
def test_wider_health_vocabulary_of_other_people_is_hidden(fact):
    _me()
    _ins(f"{W} {fact}", "👥 Люди", person_id=_other("Игорь"))
    assert post().json()["blocks"] == []


# ── факт на моей карточке: чужое имя и слова родства (#379, второй коммит) ─────────────────────────────────

def _mine(text, category="🏥 Здоровье", me=None):
    return _ins(f"{W} {text}", category, person_id=me)


def _ids(r):
    return {f["id"] for b in r.json()["blocks"] for f in b["facts"]}


def test_my_health_fact_naming_a_friend_is_hidden_on_my_own_card():
    me = _me()
    _other("Маша")
    _mine("переживаю из-за болезни Маши", me=me)
    _mine("переживаю из-за болезни Маши", "🛒 Предпочтения", me=me)       # здоровье в открытой категории — то же
    assert post().json()["blocks"] == []


@pytest.mark.parametrize("fact", ["лечение у мамы затянулось", "переживаю из-за болезни подруги", "ездила с братом к врачу",
                                  "у отца обострение, лечение дорогое", "бывший звонил про лечение", "сосед болеет, помогаю",
                                  "лечение у знакомого врача"])
def test_my_health_fact_with_a_kinship_word_in_any_case_is_hidden(fact):
    me = _me()
    _mine(fact, me=me)
    assert post().json()["blocks"] == []


def test_my_health_fact_without_other_people_stays_visible():
    me = _me()
    _other("Маша")
    ok = [_mine("аллергия на орехи", me=me), _mine("другое лечение подобрали", me=me),     # «другое» — не «друг»
          _mine("гиперфокус по вечерам", "🦋 СДВГ", me=me), _mine("принимаю витамины по утрам", me=me)]
    assert _ids(post()) == set(ok)


def test_cat_facts_are_not_touched_by_the_people_rule():
    from sqlalchemy import text
    _me()
    _other("Маша")
    with get_engine().begin() as c:
        cid = c.execute(text("INSERT INTO cats (user_id, name) VALUES (:u, 'Рыжик') RETURNING id"), {"u": MARK}).scalar_one()
    i = _ins(f"{W} лечение у ветеринара, Маша возила", "🐾 Коты", cat_id=cid)
    assert _ids(post()) == {i}


def test_ordinary_fact_about_a_friend_is_visible_and_a_practice_fact_in_people_is_not():
    me = _me()
    masha = _other("Маша")
    ok = _ins(f"{W} любит чай с мятой", "👥 Люди", person_id=masha)
    _ins(f"{W} клиентка, заказала расклад таро", "👥 Люди", person_id=masha)
    _ins(f"{W} клиент записан на ритуал", "👥 Люди", person_id=masha)
    _ins(f"{W} ритуал для клиентки на новолуние", "👥 Люди")                      # без person_id тоже
    assert _ids(post()) == {ok}


def test_a_work_client_without_practice_words_is_not_touched():
    _me()
    masha = _other("Маша")
    ok = _ins(f"{W} клиент по проекту задерживает оплату", "💼 Работа", person_id=masha)
    assert _ids(post()) == {ok}


def test_my_own_fact_with_practice_words_stays():
    me = _me()
    i = _ins(f"{W} люблю читать про таро", "🛒 Предпочтения", person_id=me)
    assert _ids(post()) == {i}


# падежи имён: на -а/-я, на -й, на -ь, на согласную, короткое из трёх букв, алиас, «ё»
@pytest.mark.parametrize("name,aliases,form", [
    ("Маша", [], "Маши"), ("Маша", [], "Машу"), ("Маша", [], "Машей"),
    ("Аня", [], "Ани"), ("Аня", [], "Ане"), ("Аня", [], "Аней"), ("Мария", [], "Марии"), ("Мария", [], "Марией"),
    ("Ира", [], "Ира"), ("Ира", [], "Иры"), ("Ира", [], "Ире"), ("Ира", [], "Иру"), ("Ира", [], "Ирой"),
    ("Андрей", [], "Андрея"), ("Андрей", [], "Андреем"), ("Андрей", [], "Андрее"), ("Андрей", [], "Андрей"),
    ("Игорь", [], "Игоря"), ("Игорь", [], "Игорем"), ("Игорь", [], "Игорю"),
    ("Олег", [], "Олега"), ("Олег", [], "Олегом"), ("Олег", [], "Олеге"), ("Олег", [], "Олегова"),
    ("Сёма", [], "Семы"), ("Сёма", [], "Сёму"), ("Сёма", [], "Семой"),
    ("Мария", ["Машуня"], "Машуне"), ("Мария", ["Машуня"], "Машуню"),
    ("Иван Лисов", [], "Лисова"), ("Иван Лисов", [], "Иваном"),
])
def test_name_forms_are_recognised_in_my_health_fact(name, aliases, form):
    me = _me()
    _other(name, aliases=aliases)
    _mine(f"лечение, был у {form}", me=me)
    assert post().json()["blocks"] == [], form


# корень имени внутри обычного слова и в его начале факт не скрывает
@pytest.mark.parametrize("name,word", [
    ("Ира", "ирис"), ("Ира", "иранский"), ("Ира", "ирония"), ("Ира", "кирпич"), ("Ира", "мира"),
    ("Маша", "машина"), ("Маша", "машинально"), ("Мила", "милая"), ("Мила", "милость"), ("Лена", "ленивый"), ("Лена", "лента"),
    ("Олег", "олеговатый"), ("Аня", "анализ"), ("Аня", "анекдот"), ("Андрей", "андреевский"), ("Игорь", "игорный"),
    ("Тина", "тинейджер"), ("Дима", "димедрол"),
])
def test_a_name_root_inside_or_at_the_start_of_an_ordinary_word_does_not_hide(name, word):
    me = _me()
    _other(name)
    i = _mine(f"лечение, {word} рядом", me=me)
    assert _ids(post()) == {i}, word


def test_the_rules_run_in_postgres_not_only_in_python():
    from sqlalchemy import text
    from core.memory_mcp_scope import KINSHIP_RX_PG, SENSITIVE_RX_PG, PRACTICE_RX_PG
    with get_engine().connect() as c:
        q = lambda rx, s: c.execute(text("SELECT lower(:s) ~ :rx"), {"s": s, "rx": rx}).scalar()
        assert q(KINSHIP_RX_PG, "Пришла Мама домой") and q(KINSHIP_RX_PG, "с братом") and q(KINSHIP_RX_PG, "у ребёнка")
        assert not q(KINSHIP_RX_PG, "мамонт") and not q(KINSHIP_RX_PG, "другое") and not q(KINSHIP_RX_PG, "другой день")
        assert q(SENSITIVE_RX_PG, "Аллергия на орехи") and q(PRACTICE_RX_PG, "Клиентка заказала РАСКЛАД")
        assert not q(PRACTICE_RX_PG, "клиент по проекту")
