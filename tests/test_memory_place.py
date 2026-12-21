"""Step 1 of the consolidation (#424): the section of every fact, compared across saved runs. The model is faked;
names and facts are fictional."""
import asyncio
import json

import pytest
from sqlalchemy import text

from core import memory_consolidate as cons
from core import memory_place as place
from core.db import get_engine
from core.repos import pg_memory_taxonomy_repo
from scripts import memory_place as script
from tests._people_helpers import insert_person

USER = "u-place"


def run_sql(sql, **params):
    with get_engine().begin() as c:
        result = c.execute(text(sql), {"u": USER, **params})
        return result.all() if result.returns_rows else None


@pytest.fixture(autouse=True)
def env():
    for table in ("memories", "people", "subjects"):
        run_sql(f"DELETE FROM {table} WHERE user_id = :u")
    yield
    for table in ("memories", "people", "subjects"):
        run_sql(f"DELETE FROM {table} WHERE user_id = :u")


@pytest.fixture
def facts():
    friend = insert_person(USER, "Пончик", status="confirmed")
    ids = [run_sql("INSERT INTO memories (fact_text, key_name, category, user_id, person_id, review_status) "
                   "VALUES (:t, :t, '👥 Люди', :u, :p, 'confirmed') RETURNING id", t=t, p=friend)[0].id
           for t in ("любит груши", "не ест лук", "работает в пекарне", "скучает")]
    return friend, ids


def sections():
    return pg_memory_taxonomy_repo.sections()


def old(*entries):
    return json.dumps({"facts": [{"was": [], **e} for e in entries]})


def new(*entries):
    return json.dumps({"groups": list(entries)})


def saved(ids, answer, key="person:1", **more):
    return {key: {"marks": {str(i): "m" for i in ids}, "answer": answer, **more}}


def test_both_shapes_of_an_answer_give_sections_and_history_ids_too():
    assert place.placements(old({"ids": [1], "section": "Person.Likes", "was": [{"ids": [2], "fact": "x"}]})) == {
        1: "person.likes", 2: "person.likes"}
    assert place.placements(new({"ids": [3, 4], "section": "person.work"})) == {3: "person.work", 4: "person.work"}
    assert place.placements("not json") == {}


def test_a_cut_off_run_says_nothing_and_a_subject_is_the_same_whatever_the_cut():
    said, subjects = place.votes({
        "a": saved([1, 2], old({"ids": [1, 2], "section": "person.likes"}), key="person:7"),
        "b": saved([1, 2], new({"ids": [1], "section": "person.likes"}), key="person:7:2", truncated=True)})
    assert said == {1: {"a": "person.likes"}, 2: {"a": "person.likes"}}
    assert subjects == {1: "person:7", 2: "person:7"}


def test_the_comparison_counts_agreement_dispute_and_what_nobody_placed(facts):
    friend, (likes, food, work, feel) = facts
    runs = {
        "a": saved([likes, food, work], old({"ids": [likes], "section": "person.likes"},
                                           {"ids": [food], "section": "person.food"},
                                           {"ids": [work], "section": "person.work"})),
        "b": saved([likes, food, work], new({"ids": [likes], "section": "person.likes"},
                                            {"ids": [food], "section": "person.dislikes"},
                                            {"ids": [work], "section": "relationships.feelings"}))}
    said, subjects = place.votes(runs)
    subjects[feel] = "person:1"
    rows = {r.id: r for r in cons.load_facts(USER, ids=[likes, food, work, feel])}
    report, stats, groups = place.compare(said, subjects, rows, sections(), ["a", "b"])
    assert (stats["agree"], stats["same_topic"], stats["different_topic"]) == (1, 1, 1)
    assert groups["uncovered"] == {cons.PERSON: [feel]}
    assert sorted(groups["disputed"][cons.PERSON]) == sorted([food, work])
    assert sorted(groups["all"][cons.PERSON]) == sorted([likes, food, work, feel])
    assert "## Ответы расходятся: 2" in report and "## Не разложил никто: 1" in report
    assert f"#{feel}: скучает" in report


def test_a_section_the_subject_does_not_have_counts_as_no_answer(facts):
    _, (likes, *_rest) = facts
    said, subjects = place.votes({"a": saved([likes], old({"ids": [likes], "section": "food.allergies"}))})
    rows = {r.id: r for r in cons.load_facts(USER, ids=[likes])}
    _, stats, groups = place.compare(said, subjects, rows, sections(), ["a"])
    assert groups["uncovered"] == {cons.PERSON: [likes]}


def test_the_answer_of_the_model_is_read_once_per_fact_and_a_section_outside_the_reference_is_not_a_placement():
    good = json.dumps({"placed": [{"id": 1, "section": "person.likes"}, {"id": 1, "section": "person.work"},
                                  {"id": 2, "section": "person.nonsense"}, {"id": 9, "section": "person.likes"},
                                  {"id": 3, "section": "atelier.care_item"}, {"id": 4, "section": "food.likes"},
                                  {"id": 5, "section": "drop.app"}]})
    texts = {1: "любит груши", 2: "работает в пекарне", 3: "это бот", 4: "любит чай", 5: "документ обновлён"}
    got = place.parse_placed(good, texts, cons.PERSON, sections())
    assert got[1]["section"] == "person.likes" and "check" not in got[1]
    assert got[2]["section"] == "" and "такого раздела нет" in got[2]["check"]
    assert got[3]["section"] == "" and "не раздел памяти" in got[3]["check"]
    assert got[4]["section"] == "" and "food.likes" in got[4]["check"], "a person's card has no owner's sections"
    assert got[5]["section"] == "drop.app" and "check" not in got[5], "notes about the analysis document are dropped, not held"
    assert 9 not in got
    assert place.parse_placed("no", texts, cons.PERSON, sections()) is None


def test_feelings_placed_on_a_text_that_is_about_him_are_held_for_the_owner():
    feel = cons.FEELINGS
    # on a person's card a text with no owner in front is about the person
    assert place.suspect(cons.PERSON, "любит, когда Кай обнимает его", feel)
    assert place.suspect(cons.PERSON, "ему важно быть главным", feel)
    assert place.suspect(cons.PERSON, "говорит, что всё ещё любит его", feel), "a bare verb in the present has no owner"
    assert not place.suspect(cons.PERSON, "Кай скучает по нему", feel)
    assert not place.suspect(cons.PERSON, "она хочет с ним встретиться", feel)
    assert not place.suspect(cons.PERSON, "Её тянет больше тёплый климат, чем встреча", feel), "её / ей / ею are the owner"
    assert not place.suspect(cons.PERSON, "ей кажется, что он отдаляется", feel)
    # a date at the start and a «не» are put aside; a verb in the feminine past is the owner
    assert not place.suspect(cons.PERSON, "На конец ноября 2026: приняла, что её чувства к нему не уходят", feel)
    assert not place.suspect(cons.PERSON, "01.10.2026 не ответила на его сообщение", feel)
    assert place.suspect(cons.PERSON, "На 25.10.2026 он не писал ей почти месяц", feel)
    assert place.suspect(cons.PERSON, "на октябрь 2026 не виделись около полугода", feel), "a plural past has no owner either"
    # on the owner's card: his pronoun or his name in front of the verb
    assert place.suspect(cons.SELF, "ему важно быть главным", feel)
    assert place.suspect(cons.SELF, "Марк не любит заканчивать отношения", feel, ["Марк"])
    assert place.suspect(cons.SELF, "Марка раздражает шум", feel, ["Марк"]), "a name in any case"
    assert place.suspect(cons.SELF, "В октябре 2026 он написал первым", feel)
    assert not place.suspect(cons.SELF, "скучает по нему", feel, ["Марк"])
    assert not place.suspect(cons.SELF, "ей важно, чтобы он писал первым", feel, ["Марк"])
    assert not place.suspect(cons.SELF, "Кай хочет встретиться с Марком", feel, ["Марк"])
    assert not place.suspect(cons.PERSON, "ему важно быть главным", "person.important"), "only feelings are doubted"
    got = place.parse_placed(json.dumps({"placed": [{"id": 1, "section": feel, "about": "Марк"}]}),
                             {1: "ему важно быть главным"}, cons.SELF, sections(), ["Марк"])
    assert got[1]["section"] == "" and got[1]["proposed"] == feel and "факт о нём самом" in got[1]["check"]


def test_batches_and_calls_keep_one_subject_per_call(facts):
    friend, ids = facts
    rows = {r.id: r for r in cons.load_facts(USER, ids=ids)}
    subjects = {i: "person:1" for i in ids}
    todo = script.calls({cons.PERSON: ids}, rows, subjects)
    assert [(k, name, len(f)) for k, name, f in todo] == [(cons.PERSON, "Пончик", 4)]
    assert [len(b) for b in place.batches(list(range(90)))] == [40, 40, 10]


def test_pricing_and_placing_the_rest(facts, monkeypatch, tmp_path):
    friend, ids = facts
    rows = {r.id: r for r in cons.load_facts(USER, ids=ids)}
    todo = script.calls({cons.PERSON: ids}, rows, {i: "person:1" for i in ids})

    async def count(system, user, model):
        return 1000

    async def ask(*args, **kwargs):
        kwargs["usage_out"].update(input_tokens=10, output_tokens=20)
        return json.dumps({"placed": [{"id": i, "section": "person.general"} for i in ids]})

    monkeypatch.setattr(script, "count_input_tokens", count)
    monkeypatch.setattr(script, "ask_claude", ask)
    assert "вход (точно): 1000" in asyncio.run(script.price(todo, sections(), "claude-haiku-5-5"))
    path = tmp_path / "placed.json"
    assert "обрывов: 0" in asyncio.run(script.place_rest(todo, sections(), "claude-haiku-5-5", str(path)))
    assert sorted(json.loads(path.read_text())["placed"]) == sorted(str(i) for i in ids)
    assert path.stat().st_mode & 0o777 == 0o600
    with pytest.raises(SystemExit):
        asyncio.run(script.place_rest(todo, sections(), "claude-haiku-5-5", str(path)))


def test_every_section_has_a_definition_and_an_invented_example():
    from core import memory_place_guide as guide
    every = {code for kind in (cons.SELF, cons.PERSON, cons.CAT) for code in cons.open_codes(sections(), kind)}
    assert not every - set(guide.GUIDE), sorted(every - set(guide.GUIDE))
    assert not set(guide.GUIDE) - every - set(place.PSEUDO), sorted(set(guide.GUIDE) - every - set(place.PSEUDO))
    for code, (what, example) in guide.GUIDE.items():
        assert what and example and "\n" not in what + example, code


def test_the_prompt_lists_definitions_examples_and_the_borders(facts):
    friend, ids = facts
    rows = cons.load_facts(USER, ids=ids)
    system, user = place.prompt(cons.PERSON, "Пончик", rows, sections(), __import__("datetime").date(2026, 1, 1))
    assert "person.who — Человек → кто это: кем человек приходится Кай сейчас" in system
    assert "Пример: «Марк — коллега Кай по проекту»" in system
    assert "relationships.feelings" in system and "«общее» ставь только если" in system
    assert "«Еда → любит» — конкретная еда или напиток" in system
    assert "food.likes" not in system, "a person's card is not offered the owner's sections"
    own, _ = place.prompt(cons.SELF, "", rows, sections(), __import__("datetime").date(2026, 1, 1))
    assert "food.likes — Еда → любит: конкретная еда или напиток" in own and "drop.app — описание" in own
    assert user.splitlines()[0].startswith("Субъект: человек «Пончик»") and f"{ids[0]} | любит груши" in user


def test_the_new_placement_is_compared_with_what_the_runs_agreed_on(facts):
    friend, (likes, food, work, feel) = facts
    runs = {r: saved([likes, food, work], old({"ids": [likes], "section": "person.likes"},
                                             {"ids": [food], "section": "person.food"},
                                             {"ids": [work], "section": "person.work"})) for r in ("a", "b")}
    runs["b"] = saved([likes, food, work], new({"ids": [likes], "section": "person.likes"},
                                               {"ids": [food], "section": "person.food"},
                                               {"ids": [work], "section": "person.general"}))
    said, subjects = place.votes(runs)
    rows = {r.id: r for r in cons.load_facts(USER, ids=[likes, food, work])}
    _, _, groups = place.compare(said, subjects, rows, sections(), ["a", "b"])
    placed = {str(likes): {"section": "person.likes"}, str(food): {"section": "person.dislikes"},
              str(work): {"section": "person.who"}}
    report, numbers = place.against(placed, groups, rows, sections())
    assert (numbers["agreed"], numbers["same"], numbers["differs"], numbers["held"]) == (2, 1, 1, 0)
    assert (numbers["disputed"], numbers["joined_a_run"], numbers["joined_none"]) == (1, 0, 1)
    assert f"#{food}: не ест лук" in report and "пробы сошлись: Человек → еда и аллергии" in report
    assert "теперь: Человек → не любит" in report


def test_the_cost_counts_cache_writes_and_reads_and_the_price_shows_both_ways(facts, monkeypatch):
    used = {"input_tokens": 1_000_000, "cache_creation_input_tokens": 1_000_000, "cache_read_input_tokens": 1_000_000,
            "output_tokens": 1_000_000}
    assert script.cost("claude-sonnet-5-5", used) == pytest.approx(2.0 + 2.5 + 0.2 + 10.0)
    friend, ids = facts
    rows = {r.id: r for r in cons.load_facts(USER, ids=ids)}
    todo = script.calls({cons.PERSON: ids}, rows, {i: "person:1" for i in ids})

    async def count(system, user, model):
        return 5000 if user == "." else 6000

    monkeypatch.setattr(script, "count_input_tokens", count)
    said = asyncio.run(script.price(todo, sections(), "claude-sonnet-5-5"))
    assert "без кеша" in said and "с кешем" in said and "потолок" in said


def cut_answer(fact_id, whole, *parts, **more):
    return json.dumps({"placed": [{"id": fact_id, "section": whole, "parts": [
        {"text": text, "section": section} for text, section in parts], **more}]})


SOURCE = "Марк работает в пекарне, живёт в Казани, Кай скучает по нему"


def test_parts_must_say_the_words_of_the_fact_and_all_of_them():
    assert place.split_fault(SOURCE, ["Марк работает в пекарне", "Марк живёт в Казани", "Кай скучает по нему"], ["Марк"]) == ""
    assert "добавлено: любит" in place.split_fault(SOURCE, ["Марк работает в пекарне", "Марк живёт в Казани", "Кай любит его"], ["Марк"])
    assert "казани" in place.split_fault(SOURCE, ["Марк работает в пекарне", "Кай скучает по нему"], ["Марк"]).lower()
    assert "добавлено" in place.split_fault(SOURCE, ["Марк работает в пекарне", "Марк живёт в Казани", "Кай скучает по нему",
                                                     "Марк не ест лук"], ["Марк"])
    assert place.split_fault("Марк живёт в Казани", ["живёт в Казани"], ["Марк"]) == "", "a name may be left out"


def test_a_fact_is_cut_when_the_parts_pass_and_stays_whole_when_they_do_not():
    texts = {1: SOURCE}
    good = cut_answer(1, "person.general", ("Марк работает в пекарне", "person.work"), ("Марк живёт в Казани", "person.lives"),
                      ("Кай скучает по нему", "relationships.feelings"))
    got = place.parse_placed(good, texts, cons.SELF, sections(), ignore=["Марк"])[1]
    assert [p["section"] for p in got["parts"]] == ["person.work", "person.lives", "relationships.feelings"], got.get("split_failed")
    assert "split_failed" not in got and got["section"] == "person.general"
    lost = place.parse_placed(cut_answer(1, "person.general", ("Марк работает в пекарне", "person.work"),
                                         ("Кай скучает по нему", "relationships.feelings")), texts, cons.SELF, sections(), ignore=["Марк"])[1]
    assert "parts" not in lost and "потеряно" in lost["split_failed"] and lost["section"] == "person.general"
    added = place.parse_placed(cut_answer(1, "person.general", ("Марк работает в пекарне", "person.work"),
                                          ("Марк живёт в Казани и не ест лук", "person.lives")), texts, cons.SELF, sections(),
                               ignore=["Марк"])[1]
    assert "добавлено" in added["split_failed"] and "parts" not in added
    one = place.parse_placed(cut_answer(1, "person.general", (SOURCE, "person.general")), texts, cons.SELF, sections())[1]
    assert "частей 1" in one["split_failed"]
    nowhere = place.parse_placed(cut_answer(1, "person.general", ("Марк работает в пекарне", "person.work"),
                                            ("Марк живёт в Казани, Кай скучает по нему", "person.nonsense")), texts, cons.SELF,
                                 sections(), ignore=["Марк"])[1]
    assert "часть в разделе, которого нет" in nowhere["split_failed"]
    simple = place.parse_placed(json.dumps({"placed": [{"id": 1, "section": "person.general"}]}), texts, cons.SELF, sections())[1]
    assert "parts" not in simple and "split_failed" not in simple


def test_a_part_about_him_placed_as_my_feelings_is_held_but_the_cut_stays():
    texts = {1: "Он любит быть главным, а Кай скучает по нему"}
    got = place.parse_placed(cut_answer(1, "person.general", ("Он любит быть главным", "relationships.feelings"),
                                        ("Кай скучает по нему", "relationships.feelings")), texts, cons.SELF, sections())[1]
    held, fine = got["parts"]
    assert held["section"] == "" and "факт о нём самом" in held["check"] and fine["section"] == "relationships.feelings"


def test_the_report_shows_which_facts_were_cut_and_how(facts):
    friend, (likes, food, work, feel) = facts
    rows = {r.id: r for r in cons.load_facts(USER, ids=[likes, food])}
    runs = {"a": saved([likes, food], old({"ids": [likes], "section": "person.likes"}, {"ids": [food], "section": "person.food"}))}
    said, subjects = place.votes(runs)
    _, _, groups = place.compare(said, subjects, rows, sections(), ["a"])
    placed = {str(likes): {"section": "person.likes", "parts": [{"text": "любит", "section": "person.likes"},
                                                              {"text": "груши", "section": "person.general"}]},
              str(food): {"section": "person.food", "split_failed": "потеряно: лук"}}
    report, numbers = place.against(placed, groups, rows, sections())
    assert (numbers["cut"], numbers["cut_parts"], numbers["cut_failed"]) == (1, 2, 1)
    assert f"#{likes}: любит груши" in report and "→ [Человек → любит] любит" in report and "→ [Человек → общее] груши" in report
    assert "почему: потеряно: лук" in report and "раздел целиком: Человек → еда и аллергии" in report


def test_the_prompt_teaches_cutting_but_not_for_the_sake_of_it(facts):
    friend, ids = facts
    system, _ = place.prompt(cons.PERSON, "Пончик", cons.load_facts(USER, ids=ids), sections(), __import__("datetime").date(2026, 1, 1))
    assert "Составная запись" in system and "Не режь ради нарезки" in system and '"parts"' in system


def test_a_part_is_a_whole_sentence_with_a_subject():
    from core import memory_words
    assert memory_words.has_subject("Кай описывает Марка как панка") and memory_words.has_subject("он отказывается")
    assert memory_words.has_subject("Тучка прячется") and memory_words.has_subject("она ответила")
    assert not memory_words.has_subject("которого описывает как панка") and not memory_words.has_subject("живёт в Казани")
    assert not memory_words.has_subject("не виделись около полугода")
    texts = {1: "которого она описывает как панка, живёт в Казани"}
    stump = place.parse_placed(cut_answer(1, "person.general", ("которого она описывает как панка", "person.character"),
                                          ("живёт в Казани", "person.lives")), texts, cons.PERSON, sections(), ignore=["Марк"])[1]
    assert "parts" not in stump and "без подлежащего" in stump["split_failed"]
    whole = place.parse_placed(cut_answer(1, "person.general", ("Кай описывает Марка как панка", "person.character"),
                                          ("Марк живёт в Казани", "person.lives")), texts, cons.PERSON, sections(), ignore=["Марк", "Кай"])[1]
    assert [p["section"] for p in whole["parts"]] == ["person.character", "person.lives"], whole.get("split_failed")


def test_a_person_has_history_and_character_sections_and_the_status_is_not_pushed_out_by_events():
    s = sections()
    assert (s["person.history"].name, s["person.history"].kind, s["person.history"].single_current) == ("наша история", "fact", False)
    assert (s["person.character"].name, s["person.character"].kind, s["person.character"].single_current) == (
        "характер и привычки", "pattern", False)
    order = {r.code: r.sort for r in run_sql("SELECT s.code, s.sort FROM memory_sections s JOIN memory_topics t ON t.id = s.topic_id "
                                             "WHERE t.code = 'person'")}
    assert s["person.who"].single_current and order["general"] > order["character"] > order["history"] > order["health"]
    from core import memory_place_guide as guide
    assert "наша история" in guide.BORDERS and "только сегодняшнее состояние, не события" in guide.BORDERS


def test_the_saved_answers_are_read_again_and_only_general_and_held_are_asked_again(facts):
    friend, (likes, food, work, feel) = facts
    rows = {r.id: r for r in cons.load_facts(USER, ids=[likes, food, work, feel])}
    answer = json.dumps({"placed": [{"id": likes, "section": "person.likes"}, {"id": food, "section": "person.general"},
                                    {"id": work, "section": "atelier.care_item"}, {"id": feel, "section": "relationships.feelings"}]})
    saved = {"raw": [{"ids": [likes, food, work, feel], "truncated": False, "answer": answer},
                     {"ids": [likes], "truncated": True, "answer": "x"}]}
    placed = script.reparse(saved, rows, sections(), ())
    assert placed[str(likes)]["section"] == "person.likes" and placed[str(work)]["check"]
    assert "check" in placed[str(feel)], "«скучает» on a person's card has no owner in front"
    assert script.to_redo(placed, rows) == {cons.PERSON: sorted([food, work, feel])}
    placed[str(food)]["parts"] = [{"text": "a", "section": "person.likes"}]
    assert script.to_redo(placed, rows) == {cons.PERSON: sorted([work, feel])}, "a cut fact is not asked again"


def test_the_prompt_says_where_cooking_goes_and_what_to_do_with_notes_about_the_document(facts):
    friend, ids = facts
    day = __import__("datetime").date(2026, 1, 1)
    system, _ = place.prompt(cons.SELF, "Кай", cons.load_facts(USER, ids=ids), sections(), day)
    assert "Готовка и кулинарные навыки — «Еда → общее», не «Работа → опыт и навыки»" in system
    assert "Заметки о самом документе-разборе" in system and "drop.app — описание" in system
    on_a_card, _ = place.prompt(cons.PERSON, "Пончик", cons.load_facts(USER, ids=ids), sections(), day)
    assert "drop.app — описание" in on_a_card, "a person's card can drop a document note too"
    assert "atelier.care_item — средство" not in on_a_card, "but the Atelier lines are the owner's only"


def test_the_spending_stop_keeps_what_is_done_and_asks_no_more(tmp_path, monkeypatch):
    import asyncio
    from scripts import memory_place as script
    calls = []

    async def fake(user, **kwargs):
        calls.append(user)
        kwargs["usage_out"].update(input_tokens=1_000_000, output_tokens=0)
        return json.dumps({"placed": []})
    monkeypatch.setattr(script, "ask_claude", fake)
    todo = [(cons.SELF, "Кай", []), (cons.SELF, "Кай", []), (cons.SELF, "Кай", [])]
    out = tmp_path / "placed.json"
    text = asyncio.run(script.place_rest(todo, {}, script.MODELS["haiku"], str(out), stop_at=0.05))
    assert len(calls) == 1 and "СТОП" in text and out.exists(), "the first call costs $0.10: the next one is never made"
