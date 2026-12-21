"""Steps 2 and 3 of the consolidation (#424): groups from the model, texts and history by code. The model is faked;
names and facts are fictional."""
import asyncio
import json
from datetime import date

import pytest
from sqlalchemy import text

from core import memory_consolidate as cons
from core import memory_merge as merge
from core.db import get_engine
from core.repos import pg_memory_taxonomy_repo
from scripts import memory_merge as script
from tests._people_helpers import insert_person

USER = "u-merge"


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


def sections():
    return pg_memory_taxonomy_repo.sections()


def add(person, fact, day=None, source="bot"):
    return run_sql("INSERT INTO memories (fact_text, key_name, category, user_id, person_id, review_status, source_message_date, "
                   "source) VALUES (:t, :t, '👥 Люди', :u, :p, 'confirmed', :d, :s) RETURNING id",
                   t=fact, p=person, d=day, s=source)[0].id


def chunk_of(person, ids):
    rows = {r.id: r for r in cons.load_facts(USER, ids=ids)}
    return script.chunks_of(rows)[0]


def placed_as(codes):
    return {str(i): {"section": code, "about": "", "whose": "", "new_section": "", "name": "", "steps": []}
            for i, code in codes.items()}


def statuses(*ids):
    return {i: ("status", "", 0) for i in ids}


@pytest.fixture
def card():
    return insert_person(USER, "Пончик", status="confirmed")


def test_facts_without_a_section_or_held_for_the_owner_stay_as_they_are(card):
    a, b, c = add(card, "любит груши"), add(card, "любит сливы"), add(card, "скучает")
    chunk = chunk_of(card, [a, b, c])
    placed = placed_as({a: "person.likes"})
    placed[str(b)] = {"section": "", "check": "подлежащее не Кай"}
    done, blocks, left = merge.plan(chunk, placed, sections())
    assert [blk.key for blk in blocks] == [("person.likes", "")] and len(blocks[0].entries) == 1
    assert sorted(left) == sorted([b, c]) and done == []


def cut_fact(card):
    fact = run_sql("INSERT INTO memories (fact_text, key_name, category, user_id, person_id, review_status, source_message_date, "
                   "source, source_quote, import_sources) VALUES (:t, :t, '👥 Люди', :u, :p, 'confirmed', :d, 'bot', :q, :s) "
                   "RETURNING id", t="Марк работает в пекарне, живёт в Казани", p=card, d=date(2026, 3, 1), q="цитата", s=["проект"])[0].id
    placed = placed_as({fact: "person.general"})
    placed[str(fact)]["parts"] = [{"text": "Марк работает в пекарне", "section": "person.work"},
                                  {"text": "Марк живёт в Пскове", "section": "person.lives"}]
    return fact, placed


def test_a_cut_fact_is_planned_as_one_split_item_and_falls_back_to_its_whole_placement(card):
    fact, placed = cut_fact(card)
    chunk = chunk_of(card, [fact])
    done, blocks, left = merge.plan(chunk, placed, sections())
    assert blocks == [] and left == [] and len(done) == 1
    item = done[0]
    assert (item.action, item.ids, [(p.section, p.text) for p in item.parts]) == (
        "split", [fact], [("person.work", "Марк работает в пекарне"), ("person.lives", "Марк живёт в Пскове")])
    placed[str(fact)]["parts"][1]["section"] = ""                      # a part with no section: not applied
    done, blocks, left = merge.plan(chunk, placed, sections())
    assert done == [] and [(b.key, len(b.entries)) for b in blocks] == [(("person.general", ""), 1)]
    placed[str(fact)]["check"], placed[str(fact)]["section"] = "x", ""
    assert merge.plan(chunk, placed, sections())[2] == [fact], "no usable part and no usable whole: the fact stays as it is"


def test_a_cut_fact_becomes_its_parts_with_the_date_and_the_source_and_undo_restores_it(card):
    from core.repos import pg_memory_cleanup_repo as cleanup
    from core.repos import pg_memory_consolidate_repo as repo
    fact, placed = cut_fact(card)
    before = dict(run_sql("SELECT * FROM memories WHERE id = :i", i=fact)[0]._mapping)
    chunk = chunk_of(card, [fact])
    done, blocks, _ = merge.plan(chunk, placed, sections())
    results = [(chunk, merge.build(chunk, done, blocks, {}, sections()))]
    made, stats, _ = script.to_cards(USER, results, sections())
    assert stats["cards"] == 1 and made[0]["action"] == "split" and len(made[0]["parts"]) == 2
    repo.save(USER, made, "m")
    live = cleanup.live(USER)
    assert len(live) == 1 and live[0]["action"] == "split"
    assert [p["section"] for p in live[0]["parts"]] == ["Человек → работа и учёба", "Человек → где живёт"]

    result, embed = cleanup.accept(USER, live[0]["id"])
    parts = run_sql("SELECT * FROM memories WHERE source = 'memory_cleanup' AND user_id = :u ORDER BY id")
    assert len(parts) == 2 and [i for i, _ in embed] == [p.id for p in parts] and result == parts[0].id
    assert [p.fact_text.split(" (на ")[0] for p in parts] == ["Марк работает в пекарне", "Марк живёт в Пскове"]
    for part in parts:
        assert (part.person_id, part.review_status, part.is_current, part.is_archived) == (card, "confirmed", True, False)
        assert (part.source_message_date, part.source_quote, part.import_sources) == (date(2026, 3, 1), "цитата", ["проект"])
        assert part.created_at == before["created_at"] and part.section_id is not None
    assert parts[0].section_id != parts[1].section_id
    original = run_sql("SELECT * FROM memories WHERE id = :i", i=fact)[0]
    assert (original.is_archived, original.merged_into) == (True, parts[0].id)

    cleanup.undo(USER, live[0]["id"])
    assert not run_sql("SELECT id FROM memories WHERE source = 'memory_cleanup' AND user_id = :u")
    after = dict(run_sql("SELECT * FROM memories WHERE id = :i", i=fact)[0]._mapping)
    before.pop("updated_at"), after.pop("updated_at")
    assert before == after


def test_a_description_of_the_analysis_document_is_dropped_on_a_persons_card_too(card):
    fact = add(card, "Документ обновлён до конца осени, прежние главы остаются частью контекста")
    chunk = chunk_of(card, [fact])
    done, blocks, left = merge.plan(chunk, placed_as({fact: "drop.app"}), sections())
    assert [(i.action, i.ids) for i in done] == [("drop", [fact])] and blocks == [] and left == []
    made, _, _ = script.to_cards(USER, [(chunk, done)], sections())
    assert made[0]["action"] == "drop"


def test_blocks_are_packed_into_calls_of_forty_and_single_facts_are_not_asked_about(card):
    ids = [add(card, f"любит блюдо {n}") for n in range(45)] + [add(card, "не любит дождь"), add(card, "работает в пекарне")]
    chunk = chunk_of(card, ids)
    placed = placed_as({**{i: "person.likes" for i in ids[:45]}, ids[45]: "person.dislikes", ids[46]: "person.work"})
    _, blocks, _ = merge.plan(chunk, placed, sections())
    calls = merge.packs(blocks)
    assert [sum(len(b.entries) for b in call) for call in calls] == [40, 5, 1], "a block that is too big is cut in the order of its facts"
    assert [merge.mode_of(c) for c in calls] == ["groups", "groups", "status"], "a section with one value is sorted, even a lone fact"
    assert merge.packs([b for b in blocks if b.key[0] == "person.dislikes"]) == [], "one fact has nobody to repeat"
    first = {tuple(b.key) for b in blocks if b.key[0] == "person.likes"}
    done = [{"blocks": [list(k) for k in first], "answer": "{}", "truncated": False}]
    assert [merge.mode_of(c) for c in merge.packs(blocks, answered=merge.answered(blocks, done))] == ["status"], "answered: not asked again"
    old = [{"blocks": [["person.work", ""]], "answer": "{}", "truncated": False}]
    assert merge.answered(blocks, old) == frozenset(), "an old answer that only looked for repeats did not sort the facts"
    system, user = merge.prompt(chunk, calls[0], sections(), date(2026, 1, 1))
    assert user.splitlines()[0] == "Субъект: человек «Пончик». Сегодня 2026-01-01."
    assert "Блок 1: Человек → любит" in user and f"{ids[0]} | любит блюдо 0" in user
    assert "НЕ переписываешь" in system and "Сомневаешься — не объединяй" in system


def test_the_groups_of_the_model_are_checked(card):
    a, b, c, d = (add(card, t) for t in ("любит груши", "любит сливы", "не ест лук", "не ест грибы"))
    chunk = chunk_of(card, [a, b, c, d])
    _, blocks, _ = merge.plan(chunk, placed_as({a: "person.likes", b: "person.likes", c: "person.food", d: "person.food"}), sections())
    call = merge.packs(blocks)[0]
    answer = json.dumps({"groups": [{"ids": [a, b], "text": "любит груши и сливы"}, {"ids": [b, c]}, {"ids": [c, d, c]},
                                    {"ids": [d]}, {"ids": [999, a]}, "x"]})
    got = merge.parse_groups(answer, call)
    assert [(ids, wording) for _, ids, wording in got] == [([a, b], "любит груши и сливы"), ([c, d], "")]
    assert merge.parse_groups("not json", call) is None


def test_the_text_of_a_group_is_built_by_code(card):
    a, b = add(card, "не ест лук"), add(card, "не ест грибы")
    c, d = add(card, "любит груши"), add(card, "груши — любимый фрукт и любит их свежими")
    e, f = add(card, "любит чай"), add(card, "любит ромашковый чай")
    chunk = chunk_of(card, [a, b, c, d, e, f])
    placed = placed_as({a: "person.food", b: "person.food", c: "person.likes", d: "person.likes", e: "person.dislikes", f: "person.dislikes"})
    done, blocks, _ = merge.plan(chunk, placed, sections())
    found = {("person.food", ""): [([a, b], "")], ("person.dislikes", ""): [([e, f], "обожает чай и выдуманную пончиковую")]}
    items = merge.build(chunk, done, blocks, found, sections())
    by_ids = {tuple(sorted(i.ids)): i for i in items}
    listed = by_ids[tuple(sorted([a, b]))]
    assert listed.how == "list" and "лук" in listed.text and "грибы" in listed.text
    covered = by_ids[tuple(sorted([e, f]))]
    assert covered.how in ("cover", "joined") and "выдуманную" not in covered.text, "an added word never gets in"
    assert by_ids[(c,)].how == "one" and by_ids[(d,)].how == "one", "not asked about: they stay apart"


def test_one_current_value_the_latest_and_the_older_go_to_history_by_code(card):
    old = add(card, "Марк — сосед Пончика", date(2025, 1, 10))
    mid = add(card, "Марк — коллега Пончика", date(2025, 8, 3))
    new = add(card, "Марк — друг Пончика", date(2026, 2, 20))
    chunk = chunk_of(card, [old, mid, new])
    done, blocks, _ = merge.plan(chunk, placed_as({old: "person.who", mid: "person.who", new: "person.who"}), sections())
    items = merge.build(chunk, done, blocks, {}, sections(), statuses(old, mid, new))
    assert len(items) == 1
    item = items[0]
    assert (item.text, item.ids, item.how) == ("Марк — друг Пончика", [new], "history")
    assert [(t, ids) for t, ids in item.was] == [("Марк — сосед Пончика", [old]), ("Марк — коллега Пончика", [mid])]
    now, before = cons.written(item, chunk, sections())
    assert now.endswith("(на фев 2026)") and before[0].endswith("(на янв 2025)"), "a status is stamped with its period"


def test_history_is_only_for_sections_with_one_current_value_and_undated_facts_say_so(card):
    a, b = add(card, "любит груши", date(2025, 1, 1)), add(card, "любит сливы", date(2026, 1, 1))
    c, d = add(card, "Марк — друг", source="import:test"), add(card, "Марк — сосед", source="import:test")
    chunk = chunk_of(card, [a, b, c, d])
    done, blocks, _ = merge.plan(chunk, placed_as({a: "person.likes", b: "person.likes", c: "person.who", d: "person.who"}), sections())
    items = merge.build(chunk, done, blocks, {}, sections(), statuses(c, d))
    likes = [i for i in items if i.section == "person.likes"]
    assert len(likes) == 2 and all(not i.was for i in likes), "a list of tastes is not a history"
    who = next(i for i in items if i.section == "person.who")
    assert who.action == "choose" and sorted(who.all_ids) == sorted([c, d]), "no dates at all: she is asked, nothing is guessed"


def test_the_owners_fact_about_a_person_moves_to_his_card_and_feelings_about_two_people_stay_apart():
    owner = insert_person(USER, "Кай", status="confirmed", is_self=True)
    a, b, c = (add(owner, t) for t in ("отца зовут Марк", "скучает по Марку", "скучает по Нике"))
    chunk = chunk_of(owner, [a, b, c])
    assert chunk.kind == cons.SELF
    placed = placed_as({a: "relationships.general", b: "relationships.feelings", c: "relationships.feelings"})
    placed[str(b)]["about"], placed[str(c)]["about"] = "Марк", "Ника"
    _, blocks, left = merge.plan(chunk, placed, sections())
    assert left == []
    assert sorted(blk.key for blk in blocks) == [("person.general", "Марк"), ("relationships.feelings", "Марк"),
                                                  ("relationships.feelings", "Ника")]
    assert merge.packs(blocks) == [], "one fact in each block: nothing to ask"


def test_the_price_the_paid_run_and_a_cut_answer(card, monkeypatch, tmp_path):
    ids = [add(card, f"любит блюдо {n}") for n in range(6)]
    chunk = chunk_of(card, ids)
    plans = script.planned([chunk], placed_as({i: "person.likes" for i in ids}), sections())

    async def count(system, user, model):
        return 1000

    async def ask(prompt, **kwargs):
        kwargs["usage_out"].update(input_tokens=10, output_tokens=5)
        return json.dumps({"groups": [{"ids": ids[:2], "text": ""}]})

    monkeypatch.setattr(script, "count_input_tokens", count)
    monkeypatch.setattr(script, "ask_claude", ask)
    assert "вход (точно): 1000" in asyncio.run(script.price(plans, sections(), "claude-sonnet-5-5"))
    path = tmp_path / "merge.json"
    saved, note = asyncio.run(script.ask(plans, sections(), "claude-sonnet-5-5", str(path)))
    assert "обрывов: 0" in note and path.stat().st_mode & 0o777 == 0o600
    groups, kinds, lost = script.found_groups(plans, saved, sections())
    assert groups == {chunk.key: {("person.likes", ""): [(ids[:2], "")]}} and lost == []
    cut = {chunk.key: [{**saved[chunk.key][0], "truncated": True}]}
    groups, kinds, lost = script.found_groups(plans, cut, sections())
    assert groups == {} and len(lost) == 1, "a cut answer merges nothing"
    cards = script.cards_of(plans, groups, sections())
    assert len(cards[0][1]) == 6
    with pytest.raises(SystemExit):
        asyncio.run(script.ask(plans, sections(), "claude-sonnet-5-5", str(path)))


def test_a_cut_off_run_goes_on_without_asking_the_paid_calls_again(card, tmp_path, monkeypatch):
    import asyncio
    import json as _json
    first = add(card, "любит чай с мятой")
    second = add(card, "любит чай с мятой и лимоном")
    chunk = chunk_of(card, [first, second])
    done, blocks, left = merge.plan(chunk, placed_as({first: "person.likes", second: "person.likes"}), sections())
    calls = []

    async def fake(user, **kwargs):
        calls.append(user)
        kwargs["usage_out"].update(input_tokens=10, output_tokens=5)
        return _json.dumps({"groups": []})
    monkeypatch.setattr(script, "ask_claude", fake)
    path = str(tmp_path / "answers.json")
    plans = [(chunk, done, blocks, left)]
    asyncio.run(script.ask(plans, sections(), script.MODELS["haiku"], path))
    assert len(calls) == 1
    asyncio.run(script.ask(plans, sections(), script.MODELS["haiku"], path, resume=True))
    assert len(calls) == 1, "the saved answer is not paid for twice"
    with pytest.raises(SystemExit):
        asyncio.run(script.ask(plans, sections(), script.MODELS["haiku"], path))


def test_a_fact_that_only_gets_a_section_is_a_batch_entry_not_a_card_and_one_command_undoes_the_batch(card):
    from core.repos import pg_memory_cleanup_repo as cleanup
    from core.repos import pg_memory_placement_repo as placement
    plain = add(card, "любит чай с мятой")
    pending = run_sql("INSERT INTO memories (fact_text, key_name, category, user_id, person_id, review_status) "
                      "VALUES ('любит сыр', 'любит сыр', '👥 Люди', :u, :p, 'pending') RETURNING id", p=card)[0].id
    cut = run_sql("INSERT INTO memories (fact_text, key_name, category, user_id, person_id, review_status) "
                  "VALUES ('Марк работает в пекарне, живёт в Казани', 'k', '👥 Люди', :u, :p, 'confirmed') RETURNING id", p=card)[0].id
    placed = placed_as({plain: "person.likes", pending: "person.likes", cut: "person.general"})
    placed[str(cut)]["parts"] = [{"text": "Марк работает в пекарне", "section": "person.work"},
                                 {"text": "Марк живёт в Пскове", "section": "person.lives"}]
    chunk = chunk_of(card, [plain, pending, cut])
    done, blocks, _ = merge.plan(chunk, placed, sections())
    results = [(chunk, merge.build(chunk, done, blocks, {}, sections()))]
    made, stats, batch = script.to_cards(USER, results, sections())
    assert sorted(b["id"] for b in batch) == sorted([plain, pending]) and stats["batch"] == 2
    assert [c["action"] for c in made] == ["split"], "only a changed content is a card"
    assert script.kind_of(made[0]) == "split" and "пакетом" in script.breakdown(made, batch)

    before = {i: run_sql("SELECT section_id, review_status, fact_text FROM memories WHERE id = :i", i=i)[0] for i in (plain, pending)}
    result = placement.apply(USER, batch, "m")
    assert (result["applied"], result["skipped"]) == (2, 0)
    after = {i: run_sql("SELECT section_id, review_status, fact_text FROM memories WHERE id = :i", i=i)[0] for i in (plain, pending)}
    for i in (plain, pending):
        assert after[i].section_id is not None and after[i][1:] == before[i][1:], "only the section changes, not the status or the text"
    assert placement.apply(USER, batch, "m") == {"batch": None, "applied": 0, "skipped": 2}, "a second apply changes nothing"

    run_sql("UPDATE memories SET section_id = NULL WHERE id = :i", i=pending)           # the owner moved one by hand
    back = placement.undo(USER, result["batch"])
    assert back == {"restored": 1, "left": 1}
    assert [run_sql("SELECT section_id FROM memories WHERE id = :i", i=i)[0].section_id for i in (plain, pending)] == [None, None]
    with pytest.raises(ValueError):
        placement.undo(USER, result["batch"])
    assert [b["status"] for b in placement.batches(USER)] == ["undone"]
    assert cleanup.count(USER) == 0


def test_a_fact_changed_after_the_model_read_it_is_not_put_in_a_batch(card):
    from core.repos import pg_memory_placement_repo as placement
    fact = add(card, "любит чай с мятой")
    chunk = chunk_of(card, [fact])
    done, blocks, _ = merge.plan(chunk, placed_as({fact: "person.likes"}), sections())
    _, _, batch = script.to_cards(USER, [(chunk, merge.build(chunk, done, blocks, {}, sections()))], sections())
    run_sql("UPDATE memories SET fact_text = 'не любит чай' WHERE id = :i", i=fact)
    assert placement.apply(USER, batch, "m")["applied"] == 0


def test_a_held_fact_with_a_section_becomes_a_card_that_says_why(card):
    fact = add(card, "Кай любит его за заботу")
    placed = placed_as({fact: cons.FEELINGS})
    placed[str(fact)]["check"] = "чувства на карточке человека"
    chunk = chunk_of(card, [fact])
    done, blocks, left = merge.plan(chunk, placed, sections())
    assert blocks == [] and left == [] and [(i.check, i.ids) for i in done] == [("чувства на карточке человека", [fact])]
    made, _, batch = script.to_cards(USER, [(chunk, done)], sections())
    assert batch == [] and script.kind_of(made[0]) == "check"


def story(card, texts):
    """facts of one person with their dates; → ids in the order given"""
    return [add(card, t, d) for t, d in texts]


def test_a_correction_joins_its_status_and_events_and_other_things_leave_the_history(card):
    past, now, denial, trip, flat = story(card, [
        ("Марк — коллега Пончика", date(2025, 3, 1)), ("Марк — друг Пончика", date(2026, 1, 1)),
        ("Марк не был родственником Пончика", date(2026, 2, 1)), ("01.10.2026 Марк пригласил Пончика в гости", date(2026, 10, 2)),
        ("У Марка есть квартира в Туле", date(2026, 3, 1))])
    chunk = chunk_of(card, [past, now, denial, trip, flat])
    placed = placed_as({i: "person.who" for i in (past, now, denial, trip, flat)})
    done, blocks, _ = merge.plan(chunk, placed, sections())
    kinds = {past: ("status", "", 0), now: ("status", "", 0), denial: ("correction", "", now), trip: ("event", "", 0),
             flat: ("other", "person.general", 0)}
    items = {tuple(i.ids): i for i in merge.build(chunk, done, blocks, {}, sections(), kinds)}
    current = items[(now, denial)]
    assert (current.section, current.how, current.was) == ("person.who", "history", [("Марк — коллега Пончика", [past])])
    assert "Марк — друг Пончика" in current.text and "не был родственником" in current.text, "the denial is written after the status"
    assert items[(trip,)].section == "person.history" and items[(trip,)].text == "01.10.2026 Марк пригласил Пончика в гости"
    assert items[(flat,)].section == "person.general" and not items[(flat,)].was


def test_a_denial_is_a_correction_even_when_the_model_called_it_a_status(card):
    past, denial = story(card, [("Марк — коллега Пончика", date(2025, 3, 1)),
                                ("Марк не бывший коллега Пончика", date(2026, 2, 1))])
    chunk = chunk_of(card, [past, denial])
    done, blocks, _ = merge.plan(chunk, placed_as({past: "person.who", denial: "person.who"}), sections())
    [item] = merge.build(chunk, done, blocks, {}, sections(), statuses(past, denial))
    assert item.ids == [past, denial] and item.was == [] and item.text.startswith("Марк — коллега Пончика")
    assert "не бывший коллега" in item.text, "the correction never becomes the current value"


def test_several_things_that_are_true_at_once_are_not_a_history_of_where_he_lives(card):
    kazan, turkey, money = story(card, [("Марк живёт в Пскове", date(2025, 5, 1)), ("Марк живёт в Сочи", date(2026, 4, 1)),
                                        ("Марк откладывает деньги на квартиру в Пскове", date(2026, 8, 1))])
    chunk = chunk_of(card, [kazan, turkey, money])
    done, blocks, _ = merge.plan(chunk, placed_as({i: "person.lives" for i in (kazan, turkey, money)}), sections())
    kinds = {kazan: ("status", "", 0), turkey: ("status", "", 0), money: ("other", "person.general", 0)}
    items = {tuple(i.ids): i for i in merge.build(chunk, done, blocks, {}, sections(), kinds)}
    assert items[(turkey,)].text == "Марк живёт в Сочи" and items[(turkey,)].was == [("Марк живёт в Пскове", [kazan])]
    assert items[(money,)].section == "person.general" and not items[(money,)].was, "the money did not push him out of Turkey"


def test_facts_the_model_did_not_sort_are_never_put_into_a_history(card):
    a, b = story(card, [("Марк — сосед", date(2025, 1, 1)), ("Марк — друг", date(2026, 1, 1))])
    chunk = chunk_of(card, [a, b])
    done, blocks, _ = merge.plan(chunk, placed_as({a: "person.who", b: "person.who"}), sections())
    items = merge.build(chunk, done, blocks, {}, sections())
    assert len(items) == 2 and all(not i.was and i.section == "person.who" for i in items)


def test_the_order_follows_the_date_in_the_text_then_the_source_message_and_never_the_row_date(card):
    stated = add(card, "Декабрь 2025: Марк — коллега", date(2026, 6, 1))        # said later, about December
    later = add(card, "Марк — друг", date(2026, 1, 10))
    stored = run_sql("INSERT INTO memories (fact_text, key_name, category, user_id, person_id, review_status, created_at, source) "
                     "VALUES ('Марк — сосед', 'k', '👥 Люди', :u, :p, 'confirmed', '2030-01-01', 'import_claude') RETURNING id",
                     p=card)[0].id
    chunk = chunk_of(card, [stated, later, stored])
    days = {f.id: f.day for f in chunk.facts}
    assert days == {stated: date(2025, 12, 1), later: date(2026, 1, 10), stored: None}, "the day a row was written is no date"
    done, blocks, _ = merge.plan(chunk, placed_as({i: "person.who" for i in (stated, later, stored)}), sections())
    [item] = merge.build(chunk, done, blocks, {}, sections(), statuses(stated, later, stored))
    assert item.action == "choose" and item.ids == [later] and [ids for _, ids in item.choices] == [[stored]]
    assert [ids for _, ids in item.was] == [[stated]], "an import with no date is asked about, never put first or last by a guess"


def test_the_answer_about_kinds_is_checked(card):
    a, b, c = story(card, [("Марк — друг", date(2026, 1, 1)), ("Марк — сосед", date(2025, 1, 1)), ("Марк любит чай", None)])
    chunk = chunk_of(card, [a, b, c])
    _, blocks, _ = merge.plan(chunk, placed_as({i: "person.who" for i in (a, b, c)}), sections())
    call = merge.packs(blocks)[0]
    allowed = set(cons.open_codes(sections(), chunk.kind))
    answer = json.dumps({"facts": [{"id": a, "kind": "status"}, {"id": a, "kind": "event"}, {"id": b, "kind": "correction", "of": a},
                                   {"id": c, "kind": "other", "section": "person.likes"}, {"id": 999, "kind": "status"},
                                   {"id": c, "kind": "status"}, "x"]})
    assert merge.parse_kinds(answer, call, allowed) == {a: ("status", "", 0), b: ("correction", "", a), c: ("other", "person.likes", 0)}
    bad = json.dumps({"facts": [{"id": c, "kind": "other", "section": "no.such"}, {"id": a, "kind": "other", "section": "drop.app"},
                                {"id": b, "kind": "nonsense"}]})
    assert merge.parse_kinds(bad, call, allowed) == {c: ("other", "", 0), a: ("other", "", 0)}
    assert merge.parse_kinds("not json", call, allowed) is None


def test_the_data_of_a_practice_client_is_a_card_for_arcana_and_never_merged(card):
    a, b, c = story(card, [("Ника — клиентка практики", date(2026, 1, 1)), ("Ника должна за расклад", date(2026, 2, 1)),
                           ("Ника любит чай", date(2026, 1, 5))])
    chunk = chunk_of(card, [a, b, c])
    done, blocks, left = merge.plan(chunk, placed_as({a: "person.who", b: "person.who", c: "person.likes"}), sections())
    assert sorted((i.action, i.ids[0]) for i in done) == [("arcana", a), ("arcana", b)]
    assert [bl.key[0] for bl in blocks] == ["person.likes"], "they are not in any block to merge or to put into a history"
    made, _, batch = script.to_cards(USER, [(chunk, merge.build(chunk, done, blocks, {}, sections()))], sections())
    assert sorted(script.kind_of(m) for m in made) == ["arcana", "arcana"] and [b_["id"] for b_ in batch] == [c]


def test_an_arcana_card_keeps_the_fact_as_it_is_when_accepted(card):
    from core.repos import pg_memory_cleanup_repo as cleanup
    from core.repos import pg_memory_consolidate_repo as repo
    fact = add(card, "Ника — клиентка практики", date(2026, 1, 1))
    chunk = chunk_of(card, [fact])
    done, blocks, _ = merge.plan(chunk, placed_as({fact: "person.who"}), sections())
    made, _, _ = script.to_cards(USER, [(chunk, merge.build(chunk, done, blocks, {}, sections()))], sections())
    repo.save(USER, made, "m")
    [live] = cleanup.live(USER)
    assert live["action"] == "arcana"
    result, embed = cleanup.accept(USER, live["id"])
    assert result == fact and not embed
    row_ = run_sql("SELECT fact_text, review_status, is_archived FROM memories WHERE id = :i", i=fact)[0]
    assert (row_.fact_text, row_.review_status, row_.is_archived) == ("Ника — клиентка практики", "confirmed", False)


def test_the_history_file_shows_what_stays_what_is_older_and_what_left(card):
    old, now, trip = story(card, [("Марк — сосед Пончика", date(2025, 1, 1)), ("Марк — друг Пончика", date(2026, 1, 1)),
                                  ("01.10.2026 Марк пригласил Пончика в гости", date(2026, 10, 2))])
    chunk = chunk_of(card, [old, now, trip])
    plans = script.planned([chunk], placed_as({i: "person.who" for i in (old, now, trip)}), sections())
    kinds = {old: ("status", "", 0), now: ("status", "", 0), trip: ("event", "", 0)}
    results = script.cards_of(plans, {}, sections(), {chunk.key: kinds})
    text_ = script.history_file(plans, results, sections(), ["Пончик"])
    assert "**сейчас:** Марк — друг Пончика" in text_ and "раньше: Марк — сосед Пончика" in text_
    assert "→ Человек → наша история: 01.10.2026 Марк пригласил Пончика в гости" in text_


def test_a_group_from_an_old_call_does_not_enter_a_single_value_section_and_a_fact_is_in_one_group_only(card):
    a, b, c = story(card, [("Марк — друг", date(2026, 1, 1)), ("Марк друг", date(2026, 2, 1)), ("Марк — сосед", date(2025, 1, 1))])
    chunk = chunk_of(card, [a, b, c])
    plans = script.planned([chunk], placed_as({i: "person.who" for i in (a, b, c)}), sections())
    both = json.dumps({"groups": [{"ids": [a, b], "text": ""}]})
    saved = {chunk.key: [{"blocks": [["person.who", ""]], "answer": both, "truncated": False}]}      # an old call: no mode
    groups, _, lost = script.found_groups(plans, saved, sections())
    assert groups == {} and lost == []
    saved[chunk.key].append({"blocks": [["person.who", ""]], "mode": "status", "ids": [a, b, c], "truncated": False,
                             "answer": json.dumps({"facts": [{"id": i, "kind": "status"} for i in (a, b, c)],
                                                   "groups": [{"ids": [a, b], "text": ""}, {"ids": [b, c], "text": ""}]})})
    groups, kinds, _ = script.found_groups(plans, saved, sections())
    [item] = script.cards_of(plans, groups, sections(), kinds)[0][1]
    assert sorted(item.all_ids) == [a, b, c] and len(item.was) == 1, "b is in one group only: no item repeats another"


def direct(card, value, written):
    """a fact the owner said herself (her «запомни»): dated by the day it was written"""
    return run_sql("INSERT INTO memories (fact_text, key_name, category, user_id, person_id, review_status, created_at, source) "
                   "VALUES (:t, :t, '👥 Люди', :u, :p, 'confirmed', :c, 'mcp') RETURNING id", t=value, p=card, c=written)[0].id


def one_current(items, section):
    return [i for i in items if i.section == section and not i.check]


def test_the_owners_own_words_win_over_an_import_of_the_same_or_an_earlier_day(card):
    imported = add(card, "Марк — друг Пончика", date(2026, 12, 20), source="import_claude")
    earlier = add(card, "Марк — коллега Пончика", date(2026, 12, 25), source="import_claude")
    said = direct(card, "Марк — приятель Пончика, не родственник", "2026-12-20 10:00")
    chunk = chunk_of(card, [imported, earlier, said])
    assert {f.id: f.direct for f in chunk.facts} == {imported: False, earlier: False, said: True}
    done, blocks, _ = merge.plan(chunk, placed_as({i: "person.who" for i in (imported, earlier, said)}), sections())
    [item] = merge.build(chunk, done, blocks, {}, sections(), statuses(imported, earlier, said))
    assert item.ids == [earlier] and item.how == "history", "a later import still wins: it is a later day"
    on_the_day = add(card, "Марк — сосед Пончика", date(2026, 12, 20), source="import_claude")
    chunk = chunk_of(card, [imported, said, on_the_day])
    done, blocks, _ = merge.plan(chunk, placed_as({i: "person.who" for i in (imported, said, on_the_day)}), sections())
    [item] = merge.build(chunk, done, blocks, {}, sections(), statuses(imported, said, on_the_day))
    assert item.ids == [said] and item.how == "history", "the same day: her own words beat the imports"
    assert {ids[0] for _, ids in item.was} == {imported, on_the_day}


def test_when_the_dates_cannot_tell_the_card_is_a_question_with_the_candidates_and_picking_one_makes_it_current(card):
    from core.repos import pg_memory_cleanup_repo as cleanup
    from core.repos import pg_memory_consolidate_repo as repo
    a, b, c = story(card, [("Марк — друг Пончика", date(2026, 3, 1)), ("Марк — сосед Пончика", date(2026, 3, 1)),
                           ("Марк — коллега Пончика", date(2025, 1, 1))])
    chunk = chunk_of(card, [a, b, c])
    done, blocks, _ = merge.plan(chunk, placed_as({i: "person.who" for i in (a, b, c)}), sections())
    results = [(chunk, merge.build(chunk, done, blocks, {}, sections(), statuses(a, b, c)))]
    made, _, batch = script.to_cards(USER, results, sections())
    assert [m["action"] for m in made] == ["choose"] and batch == [] and script.kind_of(made[0]) == "question"
    assert [o["ids"] for o in made[0]["options"]] == [[a], [b]] and all("(на " in o["text"] for o in made[0]["options"])
    assert [w["ids"] for w in made[0]["was"]] == [[c]], "the older dated value is history whatever she picks"
    repo.save(USER, made, "m")
    [live] = cleanup.live(USER)
    assert live["action"] == "choose" and len(live["options"]) == 2
    with pytest.raises(ValueError):
        cleanup.accept(USER, live["id"])
    with pytest.raises(ValueError):
        cleanup.accept(USER, live["id"], choice=7)
    result, _ = cleanup.accept(USER, live["id"], choice=1)
    row_ = run_sql("SELECT fact_text, is_current FROM memories WHERE id = :i", i=result)[0]
    assert row_.is_current and row_.fact_text.startswith("Марк — сосед Пончика"), "she picked the second candidate: it is current now"
    current = run_sql("SELECT count(*) AS n FROM memories WHERE user_id = :u AND person_id = :p AND is_current AND NOT is_archived", p=card)[0].n
    assert current == 1, "the other two are history"
    cleanup.undo(USER, live["id"])
    assert run_sql("SELECT count(*) AS n FROM memories WHERE user_id = :u AND is_current AND NOT is_archived")[0].n == 3


def test_one_current_value_per_subject_and_section_whatever_the_model_did_with_the_rest():
    owner = insert_person(USER, "Кай", status="confirmed", is_self=True)
    now, sale, bugs, odd, cat = story(owner, [
        ("снимает однокомнатную квартиру уже три года", date(2026, 5, 1)), ("продаёт квартиру в другом городе", date(2026, 6, 1)),
        ("по кухне бегают насекомые", date(2026, 7, 1)), ("что-то непонятное про дом", date(2026, 8, 1)),
        ("кошка орёт по ночам", date(2026, 9, 1))])
    chunk = chunk_of(owner, [now, sale, bugs, odd, cat])
    placed = placed_as({i: "home.where" for i in (now, sale, bugs, odd, cat)})
    done, blocks, _ = merge.plan(chunk, placed, sections())
    kinds = {now: ("status", "", 0), sale: ("other", "", 0), bugs: ("event", "", 0), cat: ("other", "cats_general.general", 0)}
    items = merge.build(chunk, done, blocks, {}, sections(), kinds)
    assert [i.ids for i in one_current(items, "home.where")] == [[now]], "exactly one «now» in the section"
    by_ids = {tuple(i.ids): i for i in items}
    assert by_ids[(sale,)].section == "home.general" and by_ids[(bugs,)].section == "home.general"
    assert by_ids[(cat,)].section == "cats_general.general"
    assert by_ids[(odd,)].check and by_ids[(odd,)].section == "home.where", "a fact nobody sorted is a check card, not a second «now»"
    now_text, _ = cons.written(by_ids[(now,)], chunk, sections())
    assert now_text.endswith("(на май 2026)"), "the period of a single-value section is always visible"


def test_the_period_is_written_for_every_single_value_section_even_of_another_domain():
    owner = insert_person(USER, "Кай", status="confirmed", is_self=True)
    a, b = story(owner, [("работает в студии", date(2025, 2, 1)), ("работает в банке", date(2026, 4, 1))])
    chunk = chunk_of(owner, [a, b])
    done, blocks, _ = merge.plan(chunk, placed_as({a: "work.current", b: "work.current"}), sections())
    items = merge.build(chunk, done, blocks, {}, sections(), statuses(a, b))
    assert blocks == [] and len(items) == 2, "a section of another app is filed one by one, never merged"
    assert sorted(cons.written(i, chunk, sections())[0] for i in items) == ["работает в банке (на апр 2026)", "работает в студии (на фев 2025)"]


def test_a_status_that_denies_something_later_is_a_status_and_the_owners_words_make_it_current(card):
    old = add(card, "Марк — коллега Пончика", date(2026, 3, 1), source="import_claude")
    said = direct(card, "Марк — приятель Пончика, не бывший коллега", "2026-12-20 10:00")
    chunk = chunk_of(card, [old, said])
    done, blocks, _ = merge.plan(chunk, placed_as({old: "person.who", said: "person.who"}), sections())
    [item] = merge.build(chunk, done, blocks, {}, sections(), statuses(old, said))
    assert item.ids == [said] and item.was == [("Марк — коллега Пончика", [old])], "the denial is inside its own status"


def test_the_sorting_of_single_value_sections_can_be_asked_again(card):
    a, b = story(card, [("Марк — друг", date(2026, 1, 1)), ("Марк — сосед", date(2025, 1, 1))])
    chunk = chunk_of(card, [a, b])
    _, blocks, _ = merge.plan(chunk, placed_as({a: "person.who", b: "person.who"}), sections())
    saved = [{"blocks": [["person.who", ""]], "mode": "status", "answer": "{}", "truncated": False}]
    assert merge.answered(blocks, saved) == {("person.who", "")}
    assert merge.answered(blocks, saved, redo_single=True) == frozenset()


def test_an_undated_import_next_to_a_dated_value_is_a_question_but_her_own_words_always_have_a_date(card):
    old = add(card, "Марк — друг Пончика", date(2026, 1, 1), source="import_claude")
    nodate = add(card, "Марк — сосед Пончика", None, source="import_chatgpt")
    said = direct(card, "Марк — коллега Пончика", "2026-12-20 10:00")
    chunk = chunk_of(card, [old, nodate, said])
    assert {f.id: f.day for f in chunk.facts}[said] == date(2026, 12, 20), "a live record is dated by when she said it"
    done, blocks, _ = merge.plan(chunk, placed_as({i: "person.who" for i in (old, nodate, said)}), sections())
    [item] = merge.build(chunk, done, blocks, {}, sections(), statuses(old, nodate, said))
    assert item.action == "choose" and item.ids == [said] and [ids for _, ids in item.choices] == [[nodate]]
    assert [ids for _, ids in item.was] == [[old]]
    done, blocks, _ = merge.plan(chunk_of(card, [old, said]), placed_as({old: "person.who", said: "person.who"}), sections())
    [clear] = merge.build(chunk_of(card, [old, said]), done, blocks, {}, sections(), statuses(old, said))
    assert clear.action == "keep" and clear.ids == [said], "only the dated values: no question"


def test_with_whom_is_a_set_one_fact_for_each_and_repeats_merged():
    s = sections()
    assert not s["home.with_whom"].single_current and s["home.where"].single_current


def test_a_part_of_a_cut_card_can_be_removed_moved_to_another_person_and_brought_back(card):
    from core.repos import pg_memory_cleanup_repo as cleanup
    from core.repos import pg_memory_consolidate_repo as repo
    fact, placed = cut_fact(card)
    placed[str(fact)]["parts"].append({"text": "Ника любит ужастики", "section": "person.likes"})
    chunk = chunk_of(card, [fact])
    done, blocks, _ = merge.plan(chunk, placed, sections())
    made, _, _ = script.to_cards(USER, [(chunk, merge.build(chunk, done, blocks, {}, sections()))], sections())
    repo.save(USER, made, "m")
    [live] = cleanup.live(USER)
    other = insert_person(USER, "Ника", status="confirmed")

    parts = cleanup.edit_part(USER, live["id"], 2, "remove")
    assert [(p["removed"], p["moved"]) for p in parts] == [(False, False), (False, False), (True, False)]
    assert cleanup.live(USER)[0]["summary"].count("\n") == 1, "the summary no longer holds the removed part"
    parts = cleanup.edit_part(USER, live["id"], 1, "move", other)
    assert parts[1]["move_to"] == "Ника" and parts[1]["moved"] and not parts[1]["removed"]
    with pytest.raises(ValueError, match="no_such_person"):
        cleanup.edit_part(USER, live["id"], 0, "move", 999999)
    parts = cleanup.edit_part(USER, live["id"], 2, "restore")
    assert not parts[2]["removed"]
    parts = cleanup.edit_part(USER, live["id"], 1, "restore")
    assert parts[1]["move_to"] == "" and not parts[1]["moved"], "a moved part goes back to the card it came from"

    cleanup.edit_part(USER, live["id"], 2, "remove")
    cleanup.edit_part(USER, live["id"], 1, "move", other)
    cleanup.accept(USER, live["id"])
    made_rows = run_sql("SELECT fact_text, person_id FROM memories WHERE source = 'memory_cleanup' AND user_id = :u ORDER BY id")
    assert sorted(r.person_id for r in made_rows) == sorted([card, other]) and len(made_rows) == 2, "the removed part was never written"
    assert not [r for r in made_rows if "ужастики" in r.fact_text]
    cleanup.undo(USER, live["id"])
    assert not run_sql("SELECT id FROM memories WHERE source = 'memory_cleanup' AND user_id = :u")
    assert len(cleanup.live(USER)[0]["parts"]) == 3, "the card is open again with its edits"


def test_the_last_part_cannot_be_removed(card):
    from core.repos import pg_memory_cleanup_repo as cleanup
    from core.repos import pg_memory_consolidate_repo as repo
    fact, placed = cut_fact(card)
    chunk = chunk_of(card, [fact])
    done, blocks, _ = merge.plan(chunk, placed, sections())
    made, _, _ = script.to_cards(USER, [(chunk, merge.build(chunk, done, blocks, {}, sections()))], sections())
    repo.save(USER, made, "m")
    [live] = cleanup.live(USER)
    cleanup.edit_part(USER, live["id"], 0, "remove")
    with pytest.raises(ValueError, match="last_part"):
        cleanup.edit_part(USER, live["id"], 1, "remove")


def test_a_text_that_already_says_when_gets_no_second_date():
    day = date(2026, 12, 5)
    assert cons.stamped("Хочет снять квартиру (декабрь 2026)", [day]) == "Хочет снять квартиру (декабрь 2026)"
    assert cons.stamped("01.10.2026 она поехала", [day]) == "01.10.2026 она поехала"
    assert cons.stamped("Хочет снять квартиру", [day]) == "Хочет снять квартиру (на дек 2026)"
