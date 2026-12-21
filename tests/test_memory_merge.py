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
                                  {"text": "Марк живёт в Казани", "section": "person.lives"}]
    return fact, placed


def test_a_cut_fact_is_planned_as_one_split_item_and_falls_back_to_its_whole_placement(card):
    fact, placed = cut_fact(card)
    chunk = chunk_of(card, [fact])
    done, blocks, left = merge.plan(chunk, placed, sections())
    assert blocks == [] and left == [] and len(done) == 1
    item = done[0]
    assert (item.action, item.ids, [(p.section, p.text) for p in item.parts]) == (
        "split", [fact], [("person.work", "Марк работает в пекарне"), ("person.lives", "Марк живёт в Казани")])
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
    assert [p.fact_text.split(" (на ")[0] for p in parts] == ["Марк работает в пекарне", "Марк живёт в Казани"]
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
    ids = [add(card, f"любит блюдо {n}") for n in range(45)] + [add(card, "работает в пекарне")]
    chunk = chunk_of(card, ids)
    placed = placed_as({**{i: "person.likes" for i in ids[:45]}, ids[45]: "person.work"})
    _, blocks, _ = merge.plan(chunk, placed, sections())
    calls = merge.packs(blocks)
    assert [sum(len(b.entries) for b in call) for call in calls] == [40, 5], "a block that is too big is cut in the order of its facts"
    assert merge.packs([blocks[1]]) == [], "one fact has nobody to repeat"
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
    items = merge.build(chunk, done, blocks, {}, sections())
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
    items = merge.build(chunk, done, blocks, {}, sections())
    likes = [i for i in items if i.section == "person.likes"]
    assert len(likes) == 2 and all(not i.was for i in likes), "a list of tastes is not a history"
    who = next(i for i in items if i.section == "person.who")
    assert who.ids == [d] and "дат нет" in who.why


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
    groups, lost = script.found_groups(plans, saved)
    assert groups == {chunk.key: {("person.likes", ""): [(ids[:2], "")]}} and lost == []
    cut = {chunk.key: [{**saved[chunk.key][0], "truncated": True}]}
    groups, lost = script.found_groups(plans, cut)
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
                                 {"text": "Марк живёт в Казани", "section": "person.lives"}]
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
