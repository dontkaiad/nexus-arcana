"""Consolidation of old facts (#424, ADR-0058 §12): chunks, the check, cards, accept and undo. The model is faked;
names and facts are fictional."""
import json
from datetime import date

import pytest
from sqlalchemy import text

from core import memory_consolidate as cons
from core.db import get_engine
from core.repos import pg_memory_cleanup_repo as cleanup
from core.repos import pg_memory_consolidate_repo as repo
from core.repos import pg_people_repo
from core.repos import pg_memory_taxonomy_repo
from scripts import memory_consolidate as script
from tests._people_helpers import insert_person

USER = "u-consolidate"
TODAY = date(2030, 1, 10)


def run_sql(sql, **params):
    with get_engine().begin() as c:
        result = c.execute(text(sql), {"u": USER, **params})
        return result.all() if result.returns_rows else None


def clean():
    for table in ("memory_cleanup_groups", "memory_proposals", "memories", "people", "subjects", "obraz_items", "obraz_routines",
                  "obraz_profile"):
        run_sql(f"DELETE FROM {table} WHERE user_id = :u")


@pytest.fixture(autouse=True)
def env():
    clean()
    yield
    clean()


@pytest.fixture
def cards():
    me = insert_person(USER, "Кай", is_self=True, status="confirmed")
    friend = insert_person(USER, "Пончик", status="confirmed", aliases=["Пончик"])
    with get_engine().begin() as c:
        pg_people_repo.sync_norm(c, friend)                      # the name index the resolver looks in
    return me, friend


def add(value, person_id, *, day=None, status="confirmed", category="👥 Люди", **cols):
    cols = {"fact_text": value, "key_name": value, "category": category, "user_id": USER, "person_id": person_id,
            "review_status": status, "source_message_date": day, **cols}
    names = ", ".join(cols)
    return run_sql(f"INSERT INTO memories ({names}) VALUES ({', '.join(':' + n for n in cols)}) RETURNING id", **cols)[0].id


def row(fact_id):
    return run_sql("SELECT * FROM memories WHERE id = :i", i=fact_id)[0]


def sections():
    return pg_memory_taxonomy_repo.sections()


def chunk_of(person_id=None):
    found = cons.chunks(cons.load_facts(USER))
    return next(c for c in found if c.person_id == person_id)


def reply(*facts):
    return json.dumps({"facts": [{"was": [], **f} for f in facts]}, ensure_ascii=False)


def answers(chunk, answer):
    return {chunk.key: {"kind": chunk.kind, "name": chunk.name, "person_id": chunk.person_id,
                        "marks": {str(f.id): f.mark for f in chunk.facts}, "answer": answer, "model": "m"}}


def propose(chunk, answer):
    made, stats = script.cards(USER, answers(chunk, answer), sections())
    repo.save(USER, made, "m")
    # the period code adds to a state is not part of the key the tests look a card up by
    return stats, {g["summary"].split(" (на ")[0]: g for g in cleanup.live(USER)}


def accept(group_id, **kwargs):
    return cleanup.accept(USER, group_id, **kwargs)


def test_chunks_gather_food_from_any_category_and_keep_a_card_whole(cards):
    me, friend = cards
    a = add("аллергия на орехи", me, category="🏥 Здоровье")
    b = add("не ест лук", me, category="🛒 Предпочтения")
    c = add("любит кофе", friend)
    add("отклонённое", friend, status="rejected")
    found = {chunk.key: [f.id for f in chunk.facts] for chunk in cons.chunks(cons.load_facts(USER))}
    assert found == {"self:food:1": [a, b], f"person:{friend}": [c]}
    picked = cons.pilot(cons.chunks(cons.load_facts(USER)), friend)
    assert [p.key for p in picked] == [f"person:{friend}", "self:food:1"]


# the kinds of additions and losses the trial found, on made-up texts
@pytest.mark.parametrize("sources, result, why", [
    (["не тянет на сок"], "не пьёт сок", "добавлено: не пьет; потеряно: не тянет"),
    (["не может без супа"], "не может без супа, скорее пропустит обед", "добавлено: скорее, пропустит, обед"),
    (["бутерброды с вареньем"], "бутерброды с вареньем (обычным, в тостере)", "добавлено: обычным, тостере"),
    (["ест творог"], "любит творог", "добавлено: любит; потеряно: ест"),
    (["хочет, чтобы Саша вернулся"], "хочет, чтобы Саша вернулся, и знать, что выбрали", "добавлено: знать, выбрали"),
    (["ест белый хлеб, груши и сливы"], "ест груши", "потеряно: белый, хлеб, сливы"),
    (["ходит в походы 3 раза в год"], "ходит в походы 5 раз в год", "добавлено: 5; потеряно: 3"),
    (["не ест лук", "ест чеснок"], "не ест лук, чеснок", "потеряно: ест"),
])
def test_a_result_that_adds_or_loses_a_word_is_rejected(cards, sources, result, why):
    _, friend = cards
    ids = [add(value, friend) for value in sources]
    items = cons.parse_answer(reply({"fact": result, "section": "person.general", "ids": ids}), chunk_of(friend), sections())
    good, bad = cons.check(items, chunk_of(friend))
    assert good == [] and bad[0][1] == why


@pytest.mark.parametrize("sources, result", [
    (["не ест лук", "не ест чеснок"], "не ест: лук, чеснок"),
    (["Кай говорит, что Пончик любит груши", "Пончик любит сливу"], "говорит, что любит: груши, сливы"),
    (["я люблю гулять по паркам"], "любит гулять по парку"),
])
def test_rewording_and_joining_pass(cards, sources, result):
    _, friend = cards
    ids = [add(value, friend) for value in sources]
    items = cons.parse_answer(reply({"fact": result, "section": "person.general", "ids": ids}), chunk_of(friend), sections())
    assert cons.check(items, chunk_of(friend))[1] == []


@pytest.mark.parametrize("days, text_", [
    ([date(2030, 5, 3), date(2030, 5, 20)], "на май 2030"),
    ([date(2030, 1, 3), date(2030, 5, 20)], "на янв–май 2030"),
    ([date(2029, 12, 3), date(2030, 1, 20)], "на дек 2029 – янв 2030"),
    ([None], ""),
])
def test_period(days, text_):
    assert cons.period(days) == text_


def test_a_state_carries_the_period_of_its_sources_and_keeps_history(cards):
    _, friend = cards
    old = add("работает в пекарне", friend, day=date(2029, 1, 1))
    new = add("работает в библиотеке", friend, day=date(2029, 6, 1))
    stats, live = propose(chunk_of(friend), reply({
        "fact": "работает в библиотеке", "section": "person.work", "ids": [new],
        "was": [{"fact": "работает в пекарне", "ids": [old]}]}))
    group = live["работает в библиотеке"]
    assert group["summary"] == "работает в библиотеке (на июн 2029)"
    assert group["was"] == ["работает в пекарне (на янв 2029)"]
    result, _ = accept(group["id"])
    assert (row(result).fact_text, row(row(result).replaces_id).is_current) == ("работает в библиотеке (на июн 2029)", False)
    cleanup.undo(USER, group["id"])
    assert [row(i).is_current for i in (old, new)] == [True, True]


def test_an_imported_fact_without_a_date_gets_no_period(cards):
    _, friend = cards
    add("злится", friend, source="import_claude")
    assert chunk_of(friend).facts[0].day is None


def test_a_fact_about_the_person_moves_to_his_card_and_a_fact_about_her_stays(cards):
    me, friend = cards
    own = add("Пончик печёт пироги", me)
    mine = add("Кай печёт пироги для Пончика", me)
    chunk = chunk_of()
    stats, live = propose(chunk, reply(
        {"fact": "печёт пироги", "section": "person.general", "ids": [own], "whose": "Пончик"},
        {"fact": "печёт пироги для Пончика", "section": "home.general", "ids": [mine]}))
    moved, stayed = live["печёт пироги"], live["печёт пироги для Пончика"]
    assert (moved["move_to"], stayed["move_to"], stayed["related"]) == ("Пончик", "", "Пончик")
    first, _ = accept(moved["id"])
    second, _ = accept(stayed["id"])
    assert (row(first).person_id, row(second).person_id, row(second).related_person_id) == (friend, me, friend)


def test_cat_food_and_venues_go_where_they_belong(cards):
    me, _ = cards
    feed = add("корм для Тучки с индейкой", me, category="🛒 Предпочтения")
    cafe = add("ходит в кафе у парка", me, category="🛒 Предпочтения")
    chunk = cons.Chunk("self:food:1", cons.SELF, "Кай", [cons._fact(r) for r in cons.load_facts(USER)])
    items = cons.parse_answer(reply(
        {"fact": "корм для Тучки с индейкой", "section": "food.general", "ids": [feed]},
        {"fact": "ходит в кафе у парка", "section": "appearance.general", "ids": [cafe]}), chunk, sections())
    assert [(i.section, i.action) for i in items] == [("cats_general.general", "keep"), ("interests.general", "keep")]


def test_a_big_card_is_cut_by_theme(cards):
    _, friend = cards
    facts = [cons.Fact(n, "работает тут" if n % 2 else "скучает", "", None, friend, None, "") for n in range(100)]
    parts = cons.split_card(facts)
    assert [len(p) for p in parts] == [50, 50]
    assert [{f.text for f in p} for p in parts] == [{"скучает"}, {"работает тут"}]


def test_a_changed_value_goes_to_history_and_undo_puts_everything_back(cards):
    _, friend = cards
    old = add("работал в пекарне", friend)
    new = add("теперь работает в библиотеке", friend, status="pending")
    before = [dict(row(i)._mapping) for i in (old, new)]
    stats, live = propose(chunk_of(friend), reply({
        "fact": "теперь работает в библиотеке", "section": "person.work", "ids": [new],
        "was": [{"fact": "работал в пекарне", "ids": [old]}]}))
    assert stats["cards"] == 1
    group = live["теперь работает в библиотеке"]
    assert group["was"][0].startswith("работал в пекарне (на ") and group["section"] == "Человек → работа и учёба"

    result, embed = accept(group["id"])
    assert len(embed) == 2 and [row(i).is_archived for i in (old, new)] == [True, True]
    earlier = row(row(result).replaces_id)
    assert (row(result).review_status, earlier.is_current, earlier.valid_to is not None) == ("confirmed", False, True)
    assert earlier.fact_text.startswith("работал в пекарне (на ")

    cleanup.undo(USER, group["id"])
    after = [dict(row(i)._mapping) for i in (old, new)]
    for was, now in zip(before, after):
        was.pop("updated_at"), now.pop("updated_at")
        assert was == now
    assert cleanup.count(USER) == 1


def test_merging_makes_one_confirmed_fact_and_keeps_the_sources(cards):
    _, friend = cards
    ids = [add("любит кофе по утрам", friend), add("любит кофе с корицей", friend, status="pending")]
    _, live = propose(chunk_of(friend), reply({"fact": "любит кофе по утрам с корицей", "section": "person.likes",
                                               "ids": ids}))
    group = live["любит кофе по утрам с корицей"]
    result, embed = accept(group["id"])
    assert [i for i, _ in embed] == [result]
    new = row(result)
    assert (new.review_status, new.person_id, new.section_id is not None) == ("confirmed", friend, True)
    assert new.subject_id == row(ids[0]).subject_id
    assert [(row(i).is_archived, row(i).merged_into) for i in ids] == [(True, result)] * 2
    cleanup.undo(USER, group["id"])
    assert not run_sql("SELECT id FROM memories WHERE id = :i", i=result)
    assert [row(i).is_archived for i in ids] == [False, False]


def test_a_fact_changed_after_the_run_is_left_alone(cards):
    _, friend = cards
    fid = add("любит кофе", friend)
    chunk = chunk_of(friend)
    answer = reply({"fact": "любит кофе", "section": "person.likes", "ids": [fid]})
    run_sql("UPDATE memories SET fact_text = 'любит чай' WHERE id = :i", i=fid)
    made, stats = script.cards(USER, answers(chunk, answer), sections())
    assert made == [] and stats["changed_since"] == 1


def test_a_card_drops_when_its_fact_changes_later(cards):
    _, friend = cards
    fid = add("любит кофе", friend)
    _, live = propose(chunk_of(friend), reply({"fact": "любит кофе", "section": "person.likes", "ids": [fid]}))
    run_sql("UPDATE memories SET fact_text = 'любит чай' WHERE id = :i", i=fid)
    assert cleanup.live(USER) == []
    with pytest.raises(cleanup.Outdated):
        accept(live["любит кофе"]["id"])


def test_feelings_move_to_the_owner_and_remember_who(cards):
    me, friend = cards
    fid = add("Кай скучает по Пончику", friend)
    _, live = propose(chunk_of(friend), reply({"fact": "Кай скучает по Пончику", "section": "relationships.feelings",
                                               "ids": [fid]}))
    result, _ = accept(live["Кай скучает по Пончику"]["id"])
    assert (row(result).person_id, row(result).related_person_id) == (me, friend)


def test_other_domains_are_filed_one_by_one_and_go_to_the_atelier(cards):
    me, _ = cards
    work = [add("пишет код", me, category="💼 Работа"), add("пишет тесты", me, category="💼 Работа")]
    look = add("рыжие волосы", me, category="🛒 Предпочтения")
    cream = add("крем с ромашкой на ночь", me, category="🛒 Предпочтения")
    app = add("Рыжик — это CRM для пекарни", me, category="💡 Инсайт")
    everything = cons.load_facts(USER)
    chunk = cons.Chunk("self:about:1", cons.SELF, "Кай", [cons._fact(r) for r in everything])
    stats, live = propose(chunk, reply(
        {"fact": "пишет код и тесты", "section": "work.skills", "ids": work},
        {"fact": "рыжие волосы", "section": "appearance.general", "ids": [look]},
        {"fact": "крем", "section": "atelier.care_item", "ids": [cream], "name": "крем с ромашкой"},
        {"fact": "CRM", "section": "drop.app", "ids": [app]}))
    assert stats["cards"] == 5                       # работа не склеена: по карточке на факт

    accept(live["пишет код"]["id"])
    assert (row(work[0]).fact_text, row(work[0]).section_id is not None) == ("пишет код", True)

    accept(live["рыжие волосы"]["id"])
    assert row(look).is_archived
    assert run_sql("SELECT entries FROM obraz_profile WHERE user_id = :u")[0].entries == ["рыжие волосы"]
    cleanup.undo(USER, live["рыжие волосы"]["id"])
    assert not row(look).is_archived
    assert run_sql("SELECT entries FROM obraz_profile WHERE user_id = :u")[0].entries == []

    item = live["крем с ромашкой на ночь"]
    accept(item["id"])
    made = run_sql("SELECT name, type, care_notes FROM obraz_items WHERE user_id = :u")
    assert [(m.name, m.type, m.care_notes) for m in made] == [("крем с ромашкой", "care", "крем с ромашкой на ночь")]
    cleanup.undo(USER, item["id"])
    assert run_sql("SELECT id FROM obraz_items WHERE user_id = :u") == []

    accept(live["Рыжик — это CRM для пекарни"]["id"])
    assert row(app).review_status == "rejected"


def test_a_routine_goes_to_the_atelier(cards):
    me, _ = cards
    fid = add("вечером умывание, потом крем", me, category="🛒 Предпочтения")
    chunk = cons.Chunk("self:about:1", cons.SELF, "Кай", [cons._fact(r) for r in cons.load_facts(USER)])
    _, live = propose(chunk, reply({"fact": "вечер", "section": "atelier.care_routine", "ids": [fid], "name": "вечер",
                                    "steps": ["умывание", "крем"]}))
    accept(live["вечером умывание, потом крем"]["id"])
    made = run_sql("SELECT name, steps FROM obraz_routines WHERE user_id = :u")[0]
    assert (made.name, made.steps) == ("вечер", ["умывание", "крем"])


def test_old_cards_are_closed_without_touching_facts(cards):
    _, friend = cards
    fid = add("любит кофе", friend, status="pending")
    run_sql("INSERT INTO memory_cleanup_groups (user_id, fact_ids, summary, category) VALUES (:u, ARRAY[:i], 'x', 'y')",
            i=fid)
    assert cleanup.count(USER) == 1
    assert repo.close_old(USER) == 1
    assert cleanup.count(USER) == 0 and row(fid).review_status == "pending"


@pytest.mark.parametrize("merged", [False, True])
def test_an_accepted_replacement_on_a_summary_card_retires_the_old_fact(cards, merged):
    _, friend = cards
    old = add("работает в пекарне", friend)
    ids = [add("работает в библиотеке", friend, status="pending", replaces_id=old)]
    if merged:
        ids.append(add("работает в библиотеке у парка", friend, status="pending"))
    summary = "работает в библиотеке у парка" if merged else "работает в библиотеке"
    group = run_sql("INSERT INTO memory_cleanup_groups (user_id, fact_ids, summary, category) "
                    "VALUES (:u, :i, :s, '👥 Люди') RETURNING id", i=ids, s=summary)[0].id
    result, _ = cleanup.accept(USER, group)
    assert (row(old).is_current, row(old).valid_to is not None, row(result).is_current) == (False, True, True)
    cleanup.undo(USER, group)
    assert (row(old).is_current, row(old).valid_to) == (True, None)


def test_the_estimate_and_the_run_never_touch_the_database(cards, monkeypatch, tmp_path):
    _, friend = cards
    fid = add("любит кофе", friend)
    found = cons.chunks(cons.load_facts(USER))
    counted = []

    async def count(system, user, model):
        counted.append(model)
        return 1000

    async def ask(*args, **kwargs):
        kwargs["usage_out"].update(input_tokens=10, output_tokens=20)
        return reply({"fact": "любит кофе", "section": "person.likes", "ids": [fid]})

    monkeypatch.setattr(script, "count_input_tokens", count)
    monkeypatch.setattr(script, "ask_claude", ask)
    import asyncio
    estimate = asyncio.run(script.estimate(found, sections(), "claude-haiku-5-5"))
    assert "вход (точно): 1000" in estimate and len(counted) == 2
    asyncio.run(script.run_model(found, sections(), "claude-haiku-5-5", str(tmp_path / "out")))
    assert "стало: любит кофе" in (tmp_path / "out" / "before-after.md").read_text()
    assert (tmp_path / "out" / "answers.json").stat().st_mode & 0o777 == 0o600
    assert cleanup.count(USER) == 0 and row(fid).section_id is None


def test_a_confirmed_filed_and_unchanged_fact_gets_no_card(cards):
    _, friend = cards
    fid = add("любит кофе", friend, section_id=sections()["person.likes"].id)
    stats, live = propose(chunk_of(friend), reply({"fact": "любит кофе", "section": "person.likes", "ids": [fid]}))
    assert (stats["cards"], stats["nothing_to_do"], live) == (0, 1, {})


def test_a_repeat_across_chunks_is_asked_not_merged(cards):
    import asyncio
    from core import memory_write
    _, friend = cards
    old = add("любит крепкий кофе", friend)
    new = add("Любит крепкий кофе.", friend)

    async def no_model(system, user):
        raise AssertionError("an exact repeat needs no model")

    found = asyncio.run(memory_write.ask_repeat(USER, new, exclude=[], ask=no_model))
    assert (found["similar_to"], found["ask_merge"]) == (old, True)
    assert asyncio.run(memory_write.ask_repeat(USER, new, exclude=[old], ask=no_model)) is None
    assert row(old).fact_text == "любит крепкий кофе" and row(new).is_current
    run_sql("DELETE FROM memory_proposals WHERE user_id = :u")


def test_the_screen_gets_the_cards_and_accepts_them(cards, monkeypatch):
    from fastapi.testclient import TestClient

    from miniapp.backend.app import app
    from miniapp.backend.auth import current_user_id
    from miniapp.backend.routes import memory_import as route
    _, friend = cards
    ids = [add("любит кофе по утрам", friend), add("любит кофе с корицей", friend)]
    propose(chunk_of(friend), reply({"fact": "любит кофе по утрам с корицей", "section": "person.likes", "ids": ids}))
    asked = []

    async def owner(tg_id):
        return USER

    async def repeats_(tg_id, user_id, made):
        asked.extend(made)

    monkeypatch.setattr(route, "_owner", owner)
    monkeypatch.setattr(route, "_embed", lambda texts, **kw: [])
    monkeypatch.setattr(route, "_ask_repeats", repeats_)
    app.dependency_overrides[current_user_id] = lambda: 1
    try:
        client = TestClient(app)
        group = client.get("/api/memory/import/cleanup").json()["groups"][0]
        assert (group["kind"], group["section"], group["was"]) == ("consolidate", "Человек → любит", [])
        result = client.post(f"/api/memory/import/cleanup/{group['id']}", json={"action": "accept"}).json()["result_id"]
    finally:
        app.dependency_overrides.clear()
    assert asked == [result] and row(result).fact_text == "любит кофе по утрам с корицей"


def test_merging_keeps_whom_a_fact_is_about(cards):
    me, friend = cards
    ids = [add("Кай скучает по Пончику", me, related_person_id=friend),
           add("Кай очень скучает по Пончику", me, related_person_id=friend)]
    _, live = propose(chunk_of(), reply({"fact": "Кай очень скучает по Пончику", "section": "relationships.feelings",
                                         "ids": ids}))
    result, _ = accept(live["Кай очень скучает по Пончику"]["id"])
    assert row(result).related_person_id == friend


def test_a_cut_off_answer_fails_its_chunk(cards, monkeypatch, tmp_path):
    import asyncio
    _, friend = cards
    fid = add("любит кофе", friend)
    found = cons.chunks(cons.load_facts(USER))
    limits = []
    answer = reply({"fact": "любит кофе", "section": "person.likes", "ids": [fid]})      # readable, but cut

    async def ask(*args, **kwargs):
        limits.append(kwargs["max_tokens"])
        kwargs["usage_out"].update(input_tokens=10, output_tokens=kwargs["max_tokens"], truncated=1)
        return answer

    monkeypatch.setattr(script, "ask_claude", ask)
    out = tmp_path / "out"
    assert "обрывов: 1" in asyncio.run(script.run_model(found, sections(), "claude-haiku-5-5", str(out)))
    assert limits == [script.MAX_OUTPUT]
    assert "ПРОВАЛЕН (обрыв по лимиту токенов)" in (out / "before-after.md").read_text()
    made, stats = script.cards(USER, json.loads((out / "answers.json").read_text()), sections())
    assert (made, stats["truncated"]) == ([], 1)
    with pytest.raises(SystemExit):                                          # paid answers are not overwritten
        asyncio.run(script.run_model(found, sections(), "claude-haiku-5-5", str(out)))


@pytest.mark.parametrize("stop_reason, flag", [("max_tokens", {"truncated": 1}), ("end_turn", {})])
def test_the_model_call_tells_when_it_was_cut_off(monkeypatch, stop_reason, flag):
    import asyncio
    from types import SimpleNamespace

    from core import claude_client

    async def create(**kwargs):
        return SimpleNamespace(content=[SimpleNamespace(type="text", text="x")], stop_reason=stop_reason,
                               usage=SimpleNamespace(input_tokens=1, output_tokens=2))

    monkeypatch.setattr(claude_client, "_create_message", create)
    monkeypatch.setattr(claude_client.llm_usage, "record", lambda *a, **k: None)
    usage: dict = {}
    asyncio.run(claude_client.ask_claude("p", model="claude-haiku-5-5", usage_out=usage))
    assert usage.get("truncated") == flag.get("truncated")


def test_the_same_facts_can_be_taken_again(cards, tmp_path):
    _, friend = cards
    ids = [add("любит кофе", friend), add("любит чай", friend)]
    path = tmp_path / "answers.json"
    path.write_text(json.dumps(answers(chunk_of(friend), "")))
    add("новый факт после прогона", friend)
    assert [(c.key, [f.id for f in c.facts]) for c in script.same_as(USER, str(path))] == [(f"person:{friend}", ids)]


def test_the_relationship_theme_is_never_cut(cards):
    _, friend = cards
    facts = [cons.Fact(n, "скучает" if n < 100 else "работает тут", "", None, friend, None, "") for n in range(140)]
    parts = cons.split_card(facts)
    assert [len(p) for p in parts] == [100, 40]
    assert [script.max_output(cons.Chunk("k", cons.PERSON, "n", p)) for p in parts] == [32000, 16000]
