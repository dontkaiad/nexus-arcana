"""tests/test_memory_shelf.py — чтение Памяти полкой по разделам и bootstrap для агентов (ADR-0058, разд. 10–11, #467).

База настоящая (справочник тем и разделов приходит из миграций), модель и вектор не вызываются вообще: любой вызов — падение теста.
Все данные вымышленные: Кай (владелец), Маша Тестова и Маша Образцова (тёзки), Игорь, кот Рыжик.
"""
from __future__ import annotations

import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import delete, insert, text

from core import memory_search as ms
from core import memory_shelf as shelf
from core import query_parse as qp
from core.config import config
from core.db import get_engine
from core.memory_mcp_scope import TopicScope
from core.repos.memories_table import memories
from core.repos.people_tables import people
from miniapp.backend import (care_period_auth, care_write_auth, cats_read_auth, cats_write_auth, mcp_memory_auth as gate,
                             mcp_practice_auth, mcp_read_auth, mcp_write_auth, sitter_lists_auth)
from miniapp.backend.app import app
from miniapp.backend.routes import mcp_memory as route
from tests._people_helpers import insert_person
from tests._legacy_rows import guard_off

from fastapi.testclient import TestClient

TOKEN = "test-only-mcp-shelf-" + "c7" * 12
OWNER = 700000888
MARK = "test-mcp-shelf-user"
H = {"Authorization": f"Bearer {TOKEN}"}
SEARCH, BOOT = "/api/mcp/memory/search", "/api/mcp/memory/bootstrap"


def _clean():
    with get_engine().begin() as c:
        c.execute(delete(memories).where(memories.c.user_id == MARK))
        c.exec_driver_sql("DELETE FROM clients WHERE user_id = %s", (MARK,))
        c.execute(delete(people).where(people.c.user_id == MARK))
        c.exec_driver_sql("DELETE FROM cats WHERE user_id = %s", (MARK,))


@pytest.fixture(autouse=True)
def env(monkeypatch):
    monkeypatch.setattr(config, "mcp_memory_read_token", TOKEN)
    monkeypatch.setattr(config, "mcp_memory_read_owner_tg_id", OWNER)
    monkeypatch.setattr(config, "mcp_memory_read_topics", "")
    monkeypatch.setattr(config, "allowed_ids", [OWNER])
    for mod in (gate, mcp_read_auth, mcp_write_auth, mcp_practice_auth, cats_read_auth, sitter_lists_auth, care_write_auth,
                care_period_auth, cats_write_auth):
        monkeypatch.setattr(mod, "_limiter", cats_read_auth.FailureLimiter())
    monkeypatch.setattr(route, "_limiter", route.DailyLimiter(route.DAILY_LIMIT))

    async def user_id(tg_id):
        return MARK if tg_id == OWNER else None

    monkeypatch.setattr(route, "get_user_id", user_id)
    boom = AsyncMock(side_effect=AssertionError("чтение полкой не должно звать модель"))
    monkeypatch.setattr(ms, "ask_claude", boom)
    embeds: list = []

    def embed(*a, **k):                                   # Voyage недоступен; полка не должна его звать вообще
        embeds.append(1)
        return []

    monkeypatch.setattr(ms, "_embed", embed)
    _clean()
    yield SimpleNamespace(model=boom, embeds=embeds)
    _clean()


_SEC: dict = {}


def sec(topic: str, section: str) -> int:
    if (topic, section) not in _SEC:
        with get_engine().connect() as c:
            _SEC[(topic, section)] = c.execute(text(
                "SELECT s.id FROM memory_sections s JOIN memory_topics t ON t.id = s.topic_id WHERE t.code = :t AND s.code = :s"),
                {"t": topic, "s": section}).scalar_one()
    return _SEC[(topic, section)]


def ins(fact, topic, section, *, person_id=None, cat_id=None, category="🛒 Предпочтения", key="", status="confirmed"):
    with get_engine().begin() as c, guard_off(c):             # a read test needs rows the guard would refuse
        return c.execute(insert(memories).values(
            fact_text=fact, key_name=key, category=category, user_id=MARK, review_status=status, person_id=person_id,
            cat_id=cat_id, scope="global", section_id=sec(topic, section)).returning(memories.c.id)).scalar_one()


def person(name, **kw):
    from core.repos import pg_people_repo as prepo
    kw.setdefault("status", "confirmed")
    pid = insert_person(MARK, name, **kw)
    with get_engine().begin() as c:
        prepo.sync_norm(c, MARK, pid)
    return pid


def me():
    return person("Кай", is_self=True)


def cat(name="Рыжик"):
    from core.repos import pg_cats_repo
    with get_engine().begin() as c:
        cid = c.execute(text("INSERT INTO cats (user_id, name) VALUES (:u, :n) RETURNING id"), {"u": MARK, "n": name}).scalar_one()
        pg_cats_repo.sync_norm(c, cid)
    return cid


def post(body, url=SEARCH):
    return TestClient(app).post(url, json=body, headers=H)


def facts(r):
    return [f for b in r.json()["blocks"] for f in b["facts"]]


def ids(r):
    return [f["id"] for f in facts(r)] if r.status_code == 200 else []


# ── словарь тем: слова → тема, код, без модели ─────────────────────────────────────

@pytest.mark.parametrize("q,topics", [
    ("придумай мне ужин", ("food",)),
    ("что приготовить на обед", ("food",)),
    ("что я не ем", ("food",)),
    ("какие лекарства я пью", ("health",)),
    ("какой у меня диагноз", ("health",)),
    ("как со мной общаться", ("communication",)),
    ("как лучше со мной разговаривать", ("communication",)),
    ("как работать со мной", ("communication",)),
    ("что у меня с работой", ("work",)),
    ("где я живу", ("home",)),
    ("какая у меня аллергия", ("food", "health")),
])
def test_topic_dictionary(q, topics):
    assert qp.detect_topic(q, qp.tokens(q)).topics == topics


def test_no_topic_words_means_no_hint():
    assert not qp.detect_topic("расскажи про рыжика", qp.tokens("расскажи про рыжика"))


@pytest.mark.parametrize("q,flag", [("что подарить маше", "gift"), ("что приготовить маше", "cook"), ("кто такая маша", "who")])
def test_person_words(q, flag):
    h = qp.detect_topic(q, qp.tokens(q))
    assert getattr(h, flag)


def test_topic_words_are_not_names():
    p = qp.parse("придумай ужин", lambda c: [], lambda w: False)
    assert p.subject == "unclear" and p.hint.topics == ("food",)          # «придумай» и «ужин» не принимаются за имя


# ── порядок и потолок (чистая функция) ─────────────────────────────────────────────

def _sf(i, text, topic, section, kind="fact", never=False, order=(1, 1)):
    return shelf.ShelfFact(id=i, text=text, topic=topic, section=section, section_name=section, kind=kind, never_cut=never,
                           order=order, lead=never)


def test_arrange_puts_never_cut_first_and_cuts_the_rest_by_ceiling():
    fs = [_sf(1, "x" * 50, "food", "likes", "likes", order=(1, 1)),
          _sf(2, "y" * 50, "food", "habits", "pattern", order=(1, 2)),
          _sf(3, "аллергия", "food", "allergies", "restriction", never=True, order=(1, 3)),
          _sf(4, "z" * 50, "food", "general", "fact", order=(1, 4))]
    out = shelf.arrange(fs, ceiling=100)
    assert [f.id for f in out.facts] == [3, 2, 1]                  # аллергии первыми, потом по порядку темы: режим → любит
    assert out.truncated == [{"topic": "food", "section": "general", "name": "general", "omitted": 1}]


def test_asked_section_comes_right_after_the_restrictions_among_the_never_cut():
    fs = [_sf(1, "диагноз", "health", "conditions", "important", never=True, order=(2, 2)),
          _sf(2, "таблетка", "health", "medication", "important", never=True, order=(2, 3)),
          _sf(3, "аллергия на пыльцу", "health", "allergies", "restriction", never=True, order=(2, 1))]
    out = shelf.arrange(fs, asked=["health.medication"])
    assert [f.id for f in out.facts] == [3, 2, 1]


def test_never_cut_ignores_the_ceiling():
    fs = [_sf(i, "а" * 90, "food", "allergies", "restriction", never=True) for i in range(1, 6)]
    out = shelf.arrange(fs, ceiling=10)
    assert len(out.facts) == 5 and out.truncated == []


def test_free_words_sort_inside_a_section_but_do_not_drop():
    fs = [_sf(1, "любит борщ", "food", "likes", "likes"), _sf(2, "обожает пасту карбонара", "food", "likes", "likes")]
    out = shelf.arrange(fs, words=["карбонара"])
    assert [f.id for f in out.facts] == [2, 1]


# ── еда: все аллергии и все «не ест», даже когда их больше 10 и слов вопроса в них нет ──────────

def test_dinner_returns_every_allergy_and_every_dislike_before_the_rest(env):
    k = me()
    allergies = [ins(f"аллергия на продукт номер {i}", "food", "allergies", person_id=k, key=f"k_a{i}") for i in range(4)]
    dislikes = [ins(f"не ест вид {i}", "food", "dislikes", person_id=k, key=f"k_d{i}") for i in range(12)]
    likes = [ins(f"любит блюдо {i}", "food", "likes", person_id=k, key=f"k_l{i}") for i in range(15)]
    r = post({"query": "придумай мне ужин"})
    assert r.status_code == 200
    got = ids(r)
    assert set(allergies) <= set(got) and set(dislikes) <= set(got)       # лимита в 10 нет
    first = got[:len(allergies) + len(dislikes)]
    assert set(first) == set(allergies) | set(dislikes)                   # запреты первыми
    assert got[:4] == allergies                                           # аллергии — перед «не ест»
    assert set(likes) <= set(got)                                         # вкусы после запретов
    assert {f["topic"] for f in facts(r)} == {"food"} and env.embeds == []        # вектор не звался


def test_dinner_allergy_is_returned_even_when_the_question_shares_no_words_with_it():
    k = me()
    a = ins("непереносимость лактозы", "food", "allergies", person_id=k)
    for i in range(30):
        ins(f"любит ужин из блюда {i}", "food", "likes", person_id=k, key=f"k{i}")
    assert a in ids(post({"query": "придумай ужин"}))


def test_shelf_without_a_name_is_about_the_owner_not_about_a_person():
    k, m = me(), person("Маша Тестова")
    mine = ins("не ест грибы", "food", "dislikes", person_id=k)
    hers = ins("не ест рыбу", "food", "dislikes", person_id=m)
    got = ids(post({"query": "что я не ем"}))
    assert mine in got and hers not in got


def test_ceiling_cuts_the_rest_and_names_the_cut_sections(monkeypatch):
    monkeypatch.setattr(shelf, "CEILING", 400)
    k = me()
    allergy = ins("аллергия на арахис", "food", "allergies", person_id=k)
    for i in range(20):
        ins("любит что-то длинное " + "я" * 40 + str(i), "food", "likes", person_id=k, key=f"k{i}")
    r = post({"query": "придумай мне ужин"})
    b = r.json()["blocks"][0]
    assert allergy in ids(r) and len(b["facts"]) < 21
    assert b["truncated"] and b["truncated"][0]["section"] == "likes" and b["truncated"][0]["omitted"] >= 1


# ── человек: кто это → важное и здоровье → спрошенное → остальное ─────────────────────────

def test_who_is_starts_with_the_who_section():
    me()
    m = person("Рыжик Тестов")
    ins("любит шахматы", "person", "likes", person_id=m)
    ins("диабет, нужен инсулин", "person", "health", person_id=m)
    who = ins("друг по университету", "person", "who", person_id=m)
    ins("важно не будить до десяти", "person", "important", person_id=m)
    r = post({"query": "кто такой рыжик"})
    got = facts(r)
    assert got[0]["id"] == who and got[0]["section"] == "who"
    assert [f["section"] for f in got[:3]] == ["who", "important", "health"]


def test_gift_for_a_person_reads_that_persons_card_with_likes_first_not_mine():
    k, m = me(), person("Маша Тестова")
    mine = ins("любит свечи", "interests", "likes", person_id=k)
    hers_likes = ins("любит чай с бергамотом", "person", "likes", person_id=m)
    ins("живёт у метро", "person", "lives", person_id=m)
    r = post({"query": "что подарить маше"})
    got = ids(r)
    assert mine not in got and hers_likes in got
    assert [f["section"] for f in facts(r)].index("likes") < [f["section"] for f in facts(r)].index("lives")
    assert r.json()["blocks"][0]["about"].startswith("Маша Тестова")


def test_cook_for_a_person_asks_food_and_likes_of_that_person():
    k, m = me(), person("Олег Образцов")
    ins("не ест острое", "food", "dislikes", person_id=k)
    allergy = ins("аллергия на мёд", "person", "food", person_id=m)
    r = post({"query": "что приготовить олегу"})
    assert allergy in ids(r) and all(b["about"].startswith("Олег") for b in r.json()["blocks"])


def test_namesakes_are_separate_blocks_each_with_its_own_shelf():
    me()
    a, b = person("Маша Тестова"), person("Маша Образцова")
    fa = ins("любит лаванду", "person", "likes", person_id=a)
    fb = ins("любит мяту", "person", "likes", person_id=b)
    r = post({"query": "что подарить маше"})
    blocks = r.json()["blocks"]
    assert len(blocks) == 2 and sorted(ids(r)) == sorted([fa, fb])
    assert all(len(x["facts"]) == 1 for x in blocks) and len({x["about"] for x in blocks}) == 2


def test_cat_card_is_read_by_the_cat_not_by_a_person():
    me()
    c = cat()
    crit = ins("критично: нельзя лилии", "cat_health", "critical", cat_id=c, category="🐾 Коты")
    ins("любит лежать на подоконнике", "cat_profile", "likes", cat_id=c, category="🐾 Коты")
    r = post({"query": "расскажи про рыжика"})
    assert r.json()["blocks"][0]["about"] == "кот Рыжик" and ids(r)[0] == crit


# ── общение целиком ───────────────────────────────────────────────────────────────

def test_how_to_talk_returns_the_whole_communication_topic():
    k = me()
    want = {ins(f"правило {s} {i}", "communication", s, person_id=k, key=f"c_{s}_{i}")
            for s in ("talk", "work_with", "never", "routing", "general") for i in range(3)}
    other = ins("любит чай", "food", "likes", person_id=k)
    got = ids(post({"query": "как со мной общаться"}))
    assert want <= set(got) and other not in got


# ── структурный запрос ─────────────────────────────────────────────────────────────

def test_structured_topic_section_reads_exactly_that_section():
    k = me()
    med = ins("витамин D по утрам", "health", "medication", person_id=k)
    ins("осмотр у терапевта", "health", "doctors", person_id=k)
    r = post({"about": "я", "topic": "health", "section": "medication"})
    assert r.status_code == 200 and ids(r) == [med]
    f = facts(r)[0]
    assert (f["topic"], f["section"]) == ("health", "medication")


def test_structured_unknown_topic_is_422_with_the_allowed_list():
    me()
    r = post({"about": "я", "topic": "weather"})
    assert r.status_code == 422
    d = r.json()["detail"]
    assert d["code"] == "unknown_topic" and "food" in d["allowed"] and "weather" not in d["allowed"]


def test_structured_unknown_section_is_422_with_the_allowed_list():
    me()
    r = post({"about": "я", "topic": "food", "section": "nope"})
    assert r.status_code == 422 and "allergies" in r.json()["detail"]["allowed"]


def test_structured_section_without_topic_is_422_for_the_owner():
    me()
    assert post({"about": "я", "section": "allergies"}).status_code == 422


def test_structured_person_by_name_and_topic():
    me()
    m = person("Маша Тестова")
    h = ins("болеет ангиной", "person", "health", person_id=m)
    ins("любит чай", "person", "likes", person_id=m)
    r = post({"about": "Маша Тестова", "topic": "health"})
    assert ids(r) == [h]


def test_structured_unknown_name_returns_no_blocks():
    me()
    r = post({"about": "Незнакомка", "topic": "food"})
    assert r.status_code == 200 and r.json()["blocks"] == []


def test_empty_body_is_422():
    assert post({}).status_code == 422


# ── старый вызов с одним query работает как раньше ────────────────────────────────────

def test_plain_query_still_works_with_the_old_response_shape(monkeypatch):
    monkeypatch.setattr(ms, "_embed", lambda *a, **k: [])
    k = me()
    i = ins("зюзябрикс любит чай", "interests", "likes", person_id=k)
    r = post({"query": "зюзябрикс"})
    assert r.status_code == 200 and set(r.json()) == {"note", "owner", "blocks"} and ids(r) == [i]
    assert "truncated" not in r.json()["blocks"][0]


# ── закрытые темы не выходят ни одним путём ─────────────────────────────────────────

def _client_practice(person_id):
    return ins("клиент Игорь пришёл на ритуал по раскладу таро", "practice", "experience", person_id=person_id,
               category="🔮 Практика")


def test_other_clients_practice_never_comes_out_by_question_structure_or_map():
    k = me()
    igor = person("Игорь Клиентов")
    with get_engine().begin() as c:
        c.exec_driver_sql("INSERT INTO clients (user_id, name, person_id) VALUES (%s, 'Игорь Клиентов', %s)", (MARK, igor))
    closed = _client_practice(igor)
    ok = ins("ведёт свою практику по вечерам", "practice", "general", person_id=k)
    for body in ({"query": "что у меня с практикой и раскладами таро"}, {"about": "я", "topic": "practice"},
                 {"about": "Игорь Клиентов"}, {"about": "Игорь Клиентов", "topic": "practice"}):
        assert closed not in ids(post(body)), body
    boot = post({}, BOOT).json()
    assert all(closed != f["id"] for s in boot["restrictions"] + boot["communication"] for f in s["facts"])
    counted = {t["topic"]: t["count"] for t in boot["map"]["topics"]}
    assert counted.get("practice", 0) == 1 and ok in ids(post({"about": "я", "topic": "practice"}))
    assert "Игорь Клиентов" not in [p["name"] for p in boot["map"]["people"]]


def test_service_rows_never_come_out():
    k = me()
    tz = ins("UTC+3", "home", "where", person_id=k, key="tz_700000888")
    ok = ins("живёт в тучекграде", "home", "where", person_id=k, key="k_home")
    got = ids(post({"query": "где я живу"}))
    assert ok in got and tz not in got


def test_narrow_profile_hides_a_closed_topic_from_shelf_structure_and_allowed_list(monkeypatch):
    monkeypatch.setattr(route, "TrustedScope", TopicScope)
    k = me()
    hidden = ins("работает над проектом ночью", "work", "current", person_id=k, category="💼 Работа")
    shown = ins("любит чай", "food", "likes", person_id=k, category="🛒 Предпочтения")
    monkeypatch.setattr(config, "mcp_memory_read_topics", "Предпочтения")
    assert hidden not in ids(post({"query": "что у меня с работой"}))
    r = post({"about": "я", "topic": "work"})
    assert r.status_code == 422 and "work" not in r.json()["detail"]["allowed"]
    assert shown in ids(post({"about": "я", "topic": "food"}))


def test_pending_and_rejected_facts_are_not_read():
    k = me()
    a = ins("аллергия на кедр", "food", "allergies", person_id=k)
    ins("аллергия на дуб", "food", "allergies", person_id=k, status="pending")
    assert ids(post({"query": "придумай ужин"})) == [a]


# ── «ещё нашлось»: совпадения с другой полки (#477) ─────────────────────────────

def also(r):
    return [f["id"] for f in r.json().get("also_found", [])]


def _move_plans():
    """Полка «Быт» с одним фактом, а факт про переезд лежит в «Работа → планы»."""
    k = me()
    home = ins("снимает квартиру у метро", "home", "where", person_id=k)
    plan = ins("Кай хочет переехать в Тучкоград ради работы", "work", "plans", person_id=k, category="💼 Работа")
    return k, home, plan


def test_a_wide_topic_word_brings_the_fact_from_another_shelf(env):
    _k, home, plan = _move_plans()
    for body in ({"query": "что говорили про переезд в Тучкоград"}, {"query": "переезд в Тучкоград", "topic": "home", "about": "я"}):
        r = post(body)
        assert r.status_code == 200, body
        assert ids(r) == [home], body                        # полка как была: тот же состав и порядок
        assert also(r) == [plan], body                       # а факт из «Работа → планы» пришёл отдельным блоком
        got = r.json()["also_found"][0]
        assert (got["topic"], got["section"]) == ("work", "plans") and got["text"].startswith("Кай хочет")
    assert not env.model.called and not env.embeds           # ни модели, ни вектора


def test_the_shelf_itself_is_the_same_with_and_without_the_block():
    k, home, _plan = _move_plans()
    extra = ins("ищет жильё поближе к центру", "home", "where", person_id=k)
    with_block = post({"query": "что говорили про переезд в Тучкоград"})
    assert ids(with_block) == [home, extra]
    with get_engine().begin() as c:
        c.execute(delete(memories).where(memories.c.fact_text.like("Кай хочет переехать%"), memories.c.user_id == MARK))
    without = post({"query": "что говорили про переезд в Тучкоград"})
    assert ids(without) == ids(with_block) and "also_found" not in without.json()


@pytest.mark.parametrize("q", ["придумай мне ужин", "как со мной общаться", "что у меня с работой", "что я не ем", "где я живу",
                               "что посоветовать на завтрак"])
def test_a_question_of_topic_words_only_has_no_block_and_the_same_answer(q):
    k = me()
    on = ins("аллергия на кедр", "food", "allergies", person_id=k)
    ins("говорить коротко", "communication", "talk", person_id=k)
    ins("фриланс на полставки", "work", "current", person_id=k, category="💼 Работа")
    # факты чужих полок, в которых есть слова темы: по слову темы они совпадением не считаются
    ins("ужин с коллегами не любит обсуждать работу", "work", "dislikes", person_id=k, category="💼 Работа")
    ins("общаться с заказчиком лучше письмами", "work", "skills", person_id=k, category="💼 Работа")
    ins("не ест перед сном, сон важнее", "health", "sleep", person_id=k, category="🏥 Здоровье")
    ins("лучше всего живу за городом, посоветовать могу только дачу", "interests", "general", person_id=k)
    r = post({"query": q})
    assert r.status_code == 200 and "also_found" not in r.json(), q
    assert set(r.json()) == {"note", "owner", "blocks"}
    if q == "придумай мне ужин":
        assert ids(r) == [on]


def test_block_has_at_most_ten_facts_the_best_first():
    k = me()
    ins("снимает квартиру", "home", "where", person_id=k)
    for i in range(12):
        ins(f"план {i}: переехать в Тучкоград", "work", "plans", person_id=k, category="💼 Работа")
    best = ins("Тучкоград Тучкоград Тучкоград", "work", "plans", person_id=k, category="💼 Работа")
    got = also(post({"query": "переезд в Тучкоград"}))
    assert len(got) == 10 and got[0] == best and len(set(got)) == 10


def test_the_block_does_not_repeat_the_shelf_and_other_subjects_are_out():
    k = me()
    friend = person("Маша Тестова", relation="friend")
    on_shelf = ins("мечтает переехать в Тучкоград", "home", "where", person_id=k)
    ins("Маша Тестова живёт в Тучкограде", "person", "lives", person_id=friend)
    r = post({"query": "переезд в Тучкоград"})
    assert on_shelf in ids(r) and also(r) == []              # на полке уже есть; чужая карточка в блок не идёт
    assert "also_found" not in r.json()


def test_the_block_obeys_the_same_closing_as_the_shelf(monkeypatch):
    monkeypatch.setattr(route, "TrustedScope", TopicScope)
    k = me()
    ins("снимает квартиру", "home", "where", person_id=k, category="🏠 Быт")
    hidden = ins("хочет переехать в Тучкоград ради работы", "work", "plans", person_id=k, category="💼 Работа")
    ok = ins("после переезда в Тучкоград хочет завести кота", "interests", "general", person_id=k, category="🛒 Предпочтения")
    monkeypatch.setattr(config, "mcp_memory_read_topics", "Быт,Предпочтения")
    r = post({"query": "переезд в Тучкоград"})
    assert hidden not in also(r) and also(r) == [ok]
    with get_engine().begin() as c:                          # замочек владелицы закрывает и этот блок
        c.execute(text("UPDATE memories SET locked = true WHERE id = :i"), {"i": ok})
    assert "also_found" not in post({"query": "переезд в Тучкоград"}).json()


def test_the_owners_own_agent_sees_a_locked_fact_in_the_block_as_on_the_shelf():
    k, home, plan = _move_plans()
    with get_engine().begin() as c:
        c.execute(text("UPDATE memories SET locked = true WHERE id = :i"), {"i": plan})
    r = post({"query": "что говорили про переезд в Тучкоград"})
    assert ids(r) == [home] and also(r) == [plan]


def test_structured_section_read_leaves_the_rest_of_the_topic_to_the_block():
    k = me()
    where = ins("снимает квартиру", "home", "where", person_id=k)
    habit = ins("после переезда в Тучкоград заведёт кота", "home", "habits", person_id=k)
    r = post({"about": "я", "topic": "home", "section": "where", "query": "переезд в Тучкоград"})
    assert ids(r) == [where] and also(r) == [habit]


def test_a_named_person_has_no_block():
    k = me()
    friend = person("Маша Тестова", relation="friend")
    ins("живёт в Тучкограде", "person", "lives", person_id=friend)
    ins("хочет переехать в Тучкоград", "work", "plans", person_id=k, category="💼 Работа")
    r = post({"about": "Маша Тестова", "query": "переезд в Тучкоград"})
    assert r.status_code == 200 and "also_found" not in r.json()


# ── bootstrap ────────────────────────────────────────────────────────────────────

def test_bootstrap_shape_and_content():
    k = me()
    friend = person("Маша Тестова", relation="friend")
    c = cat()
    ins("говорить коротко", "communication", "talk", person_id=k)
    ins("не делать выговоров", "communication", "never", person_id=k)
    ins("аллергия на орехи", "food", "allergies", person_id=k)
    ins("не ест грибы", "food", "dislikes", person_id=k)
    ins("аллергия на пыльцу", "health", "allergies", person_id=k)
    ins("фриланс на полставки", "work", "current", person_id=k)
    ins("инженер, любит порядок", "about", "who", person_id=k)
    ins("полное имя для анкет — вымышленное", "about", "general", person_id=k)
    ins("принимает витамины по утрам", "health", "medication", person_id=k)
    ins("была травма в детстве", "about", "biography", person_id=k)
    ins("любит лаванду", "person", "likes", person_id=friend)
    ins("критично: нельзя лилии", "cat_health", "critical", cat_id=c, category="🐾 Коты")
    r = post({}, BOOT)
    assert r.status_code == 200
    b = r.json()
    assert {"note", "owner", "who", "communication", "restrictions", "work_now", "map"} <= set(b)
    assert b["who"]["name"] == "Кай" and b["who"]["pronouns"] == "она/её"
    assert [f["text"] for f in b["who"]["facts"]] == ["инженер, любит порядок"]          # только раздел «кто она»
    assert {s["section"] for s in b["communication"]} == {"talk", "never"}
    assert [(s["topic"], s["section"]) for s in b["restrictions"]] == [("food", "allergies"), ("food", "dislikes"),
                                                                       ("health", "allergies")]
    assert [f["text"] for f in b["work_now"]] == ["фриланс на полставки"]
    topics = {t["topic"]: t for t in b["map"]["topics"]}
    assert topics["food"]["count"] == 2 and {s["section"] for s in topics["food"]["sections"]} == {"allergies", "dislikes"}
    assert b["map"]["people"] == [{"name": "Маша Тестова", "role": "друг", "facts": 1}]
    assert b["map"]["cats"] == [{"name": "Рыжик", "role": "кот", "facts": 1}]
    text_all = str(b)
    assert "витамины" not in text_all and "травма" not in text_all          # подробности здоровья и травмы — только прямым вопросом
    assert "вымышленное" not in text_all                                    # «общее» из раздела about не отдаётся


def mark_hidden(*fact_ids):
    with get_engine().begin() as c:
        c.execute(text("UPDATE memories SET offer_unasked = false WHERE id = ANY(:i)"), {"i": list(fact_ids)})


def test_a_marked_fact_is_not_offered_unasked_but_a_direct_question_finds_it():
    """Признак у факта, не слова в коде: помеченный факт остаётся в своём разделе, bootstrap его не отдаёт, прямой вопрос находит."""
    k = me()
    shown = ins("аллергия на пыльцу тополя", "health", "allergies", person_id=k)
    hidden = ins("аллергия на громкий звук", "health", "allergies", person_id=k)
    money = ins("за проект получит условную сумму", "work", "current", person_id=k)
    keep = ins("делает проект для заказчика", "work", "current", person_id=k)
    mark_hidden(hidden, money)
    b = post({}, BOOT).json()
    assert [f["id"] for s in b["restrictions"] for f in s["facts"]] == [shown]
    assert [f["id"] for f in b["work_now"]] == [keep]
    found = ids(post({"query": "какие у неё аллергии не на еду", "about": "я", "topic": "health"}))
    assert {shown, hidden} <= set(found)                                    # прямым вопросом — оба


def test_bootstrap_who_is_only_the_who_section_with_a_cap():
    k = me()
    for i in range(8):
        ins(f"короткий факт {i}", "about", "who", person_id=k, key=f"w{i}")
    ins("прежнее имя и документы — вымышленные", "about", "general", person_id=k)
    b = post({}, BOOT).json()
    assert len(b["who"]["facts"]) == 5 and "документы" not in str(b["who"])


def test_bootstrap_keeps_every_communication_fact_without_a_limit():
    k = me()
    want = [ins(f"правило {i}", "communication", "talk", person_id=k, key=f"c{i}") for i in range(40)]
    got = [f["id"] for s in post({}, BOOT).json()["communication"] for f in s["facts"]]
    assert sorted(got) == sorted(want)


def test_bootstrap_needs_the_bearer():
    assert TestClient(app).post(BOOT, json={}).status_code in (401, 403)


# ── никаких текстов и запросов в журнале ─────────────────────────────────────────────

def test_texts_and_queries_do_not_reach_the_log(caplog):
    k = me()
    secret = "сверхсекретныйтекстфакта"
    ins(secret, "food", "allergies", person_id=k)
    caplog.set_level(logging.DEBUG)
    post({"query": "придумай ужин сверхсекретныйзапрос"})
    post({"about": "я", "topic": "food"})
    post({}, BOOT)
    blob = "\n".join(r.getMessage() for r in caplog.records)
    assert secret not in blob and "сверхсекретныйзапрос" not in blob


def test_no_model_call_and_no_embedding_on_the_direct_path(env):
    k = me()
    ins("аллергия на кедр", "food", "allergies", person_id=k)
    post({"query": "придумай мне ужин"})
    post({"about": "я", "topic": "food"})
    post({}, BOOT)
    assert env.model.await_count == 0 and env.embeds == []
