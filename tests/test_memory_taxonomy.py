"""tests/test_memory_taxonomy.py — the section of a fact (ADR-0058): the seeded topics and the choice by code. Fictional."""
from __future__ import annotations

import pytest

from core import memory_taxonomy as taxonomy
from core import memory_write
from core.repos import pg_memory_taxonomy_repo as repo


@pytest.fixture(scope="module")
def sections():
    return repo.sections()


def test_every_topic_has_a_general_section_and_a_domain(sections):
    topics = {s.topic for s in sections.values()}
    assert all(f"{t}.general" in sections for t in topics)
    domains = {s.topic: s.domain for s in sections.values()}
    assert domains["appearance"] == "atelier" and domains["work"] == "jobhunter" and domains["practice"] == "arcana"
    assert {domains[t] for t in domains if t.startswith("cat_")} == {"cats"}
    assert domains["person"] == domains["food"] == "core"
    assert {s.subject for s in sections.values()} == {"self", "person", "cat"}


def test_one_current_value_only_where_a_value_replaces_the_old_one(sections):
    assert {c for c, s in sections.items() if s.single_current} == {
        "person.who", "person.work", "person.lives", "home.where", "work.current"}


@pytest.mark.parametrize("kind,fact,kw,code", [
    ("self", "у меня аллергия на орехи", {}, "food.allergies"),
    ("self", "аллергия на пыль", {}, "health.allergies"),
    ("self", "не ем мясо", {"proposed": "about.general"}, "food.dislikes"),
    ("self", "люблю зелёный чай", {}, "food.likes"),
    ("self", "рисует акварелью по вечерам", {"proposed": "interests.now"}, "interests.now"),
    ("self", "что-то непонятное", {"proposed": "money.nowhere"}, "money.general"),
    ("self", "дедлайны выбивают из колеи", {"category": "🦋 СДВГ"}, "adhd.general"),
    ("person", "не пьёт молоко", {}, "person.food"),
    ("person", "болит спина, ходит к врачу", {}, "person.health"),
    ("person", "любит настолки", {}, "person.likes"),
    ("person", "работает пекарем", {"proposed": "person.work"}, "person.work"),
    ("person", "играет на укулеле", {"proposed": "food.likes"}, "person.general"),
    ("cat", "не ест курицу", {"cat_block": "care"}, "cat_care.food_dislikes"),
    ("cat", "боится пылесоса", {"cat_block": "profile"}, "cat_profile.dislikes"),
    ("cat", "спит на шкафу", {"cat_block": "unsorted"}, "cat_profile.general"),
    ("cat", "чихает по утрам", {"cat_block": "health"}, "cat_health.general"),
    (None, "кофейня на углу закрыта", {}, ""),
])
def test_the_section_of_a_fact(sections, kind, fact, kw, code):
    assert taxonomy.choose(kind, fact, taxonomy.open_to(sections, kind), **kw) == code


@pytest.mark.parametrize("fact,code", [
    ("как разговаривать со мной в работе: сначала вывод, потом подробности", "communication.work_with"),
    ("не отвлекать меня по мелочам", "communication.never"),
    ("не перебивай меня на середине фразы", "communication.never"),
    ("опечатки чини сама", "communication.work_with"),
    ("отвечай коротко и по делу", "communication.work_with"),
    ("агенты должны писать по-русски", "communication.work_with"),
    ("не надо меня торопить", "communication.never"),
    ("как со мной общаться: прямо и без предисловий", "communication.work_with"),
    ("не называй меня полным именем", "communication.never"),
    ("никогда не говори мне «успокойся»", "communication.never"),
    ("не пиши длинными простынями", "communication.never"),
    ("не хвали меня за каждую мелочь", "communication.never"),
    ("отвечать мне коротко", "communication.work_with"),
    ("найденные баги чинить самой, не спрашивая", "communication.work_with"),
])
def test_a_rule_about_how_to_treat_her_goes_to_talking(sections, fact, code):
    assert taxonomy.choose("self", fact, taxonomy.open_to(sections, "self"), category="💼 Работа",
                           proposed="work.skills") == code


@pytest.mark.parametrize("fact", [
    "умею писать запросы к базе", "мне нравится писать код по ночам", "на работе отвечает за выкатки",
    "мама говорит, что пора отдыхать", "не работаю по выходным", "коллеги зовут меня на обед",
    "писать стихи люблю", "Тучка не любит, когда её перебивают",
    "мама не умеет разговаривать со мной спокойно", "страховой агент должен приехать в среду",
    "бывший просил меня: отвечай сразу или не пиши вовсе", "сосед просил не беспокоить меня", "перебивать людей моя привычка",
])
def test_an_ordinary_fact_is_not_a_rule(fact):
    assert taxonomy.behaviour_rule(fact) == ""


def test_the_prompt_lists_every_section_the_model_may_name(sections):
    block = taxonomy.prompt_block(sections)
    assert all(code in block for code in sections if not code.endswith(".general"))
    assert taxonomy.prompt_block({}) == ""


@pytest.mark.parametrize("old,new,merged,kept", [
    ("пьёт чай", "пьёт чай с мятой", "пьёт чай с мятой", True),
    ("любит чай", "чай только зелёный", "любит чай, только зелёный", True),
    ("любит чай", "чай только зелёный", "любит зелёный чай, только по утрам", False),   # «утрам» из ниоткуда
    ("пьёт 2 чашки чая", "чай зелёный", "пьёт чай, зелёный", False),                   # число потеряно
    ("не пьёт кофе", "кофе горький", "пьёт кофе, горький", False),                     # отрицание потеряно
    ("пьёт кофе", "кофе горький", "не пьёт кофе, горький", False),                     # отрицание добавлено
    ("любит чай", "любит чай", "любит чай", False),                                    # ничего нового
])
def test_a_merge_loses_and_invents_nothing(old, new, merged, kept):
    assert memory_write.merge_keeps(old, new, merged) is kept
