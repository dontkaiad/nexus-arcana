"""#423: audiences (owner < agents < sitter), the status lookup, the marks set at write, the move script.

The main test is «before and after»: the rights of the kai-mcp token and of the sitter on a fictional Memory are the same before the move, after it
in the legacy mode and after it in the strict mode. The model is never called. Fictional owner, cats Тучка, Пончик, Рыжик."""
from __future__ import annotations

import pytest
from sqlalchemy import text

from core import cat_blocks, memory_audience as aud, memory_marks as marks
from core.config import config
from core.db import get_engine
from core.memory_mcp_scope import TrustedScope
from core.repos import pg_cats_repo as crepo
from scripts import memory_audience_move as move

MARK = "test-audience"
OTHER = "test-audience-other"


@pytest.fixture(autouse=True)
def env(monkeypatch, tmp_path):
    monkeypatch.setattr(move, "_manifest_dir", lambda: str(tmp_path))
    monkeypatch.setattr(config, "memory_audience_strict", False)
    monkeypatch.setattr(config, "mcp_memory_read_audience", "")
    monkeypatch.setattr(config, "mcp_memory_read_topics", "")
    monkeypatch.setattr(aud, "CLOSED_FROM_AGENTS", aud.ClosedRules())
    wipe()
    yield
    wipe()


def wipe():
    with get_engine().begin() as c:
        c.execute(text("DELETE FROM memories WHERE user_id = ANY(:u)"), {"u": [MARK, OTHER]})
        c.execute(text("DELETE FROM cats WHERE user_id = ANY(:u)"), {"u": [MARK, OTHER]})
        c.execute(text("DELETE FROM people WHERE user_id = ANY(:u)"), {"u": [MARK, OTHER]})


def cat(name="Тучка", user=MARK):
    with get_engine().begin() as c:
        return c.execute(text("INSERT INTO cats (user_id, name) VALUES (:u, :n) RETURNING id"), {"u": user, "n": name}).scalar_one()


def fact(fact_text, *, category="🐾 Коты", user=MARK, status="confirmed", **cols):
    cols = {"fact_text": fact_text, "key_name": f"k_{abs(hash((fact_text, user))) % 10**9}", "category": category, "user_id": user,
            "review_status": status, "source": "manual", **cols}
    with get_engine().begin() as c:
        return c.execute(text(f"INSERT INTO memories ({', '.join(cols)}) VALUES ({', '.join(':' + n for n in cols)}) RETURNING id"), cols).scalar_one()


def world():
    """Cat facts of every block, general ones, facts about the owner, a private one, a pending and an archived one."""
    t = cat("Тучка")
    w = {}
    w["profile"] = fact("Тучка рыжая", cat_id=t, cat_block="profile")
    w["care"] = fact("Тучка ест влажный корм", cat_id=t, cat_block="care")
    w["rel"] = fact("Тучка шипит на Пончика", cat_id=t, cat_block="relations")
    w["health"] = fact("Тучка принимает таблетки", cat_id=t, cat_block="health")
    w["crit"] = fact("Тучке нельзя курицу", cat_id=t, cat_block="health", key_name="cat_%d_important_0123abcd" % t)
    w["owner_block"] = fact("Тучка обошлась дорого", cat_id=t, cat_block="owner")
    w["unsorted"] = fact("Тучка милая", cat_id=t, cat_block="unsorted")
    w["no_block"] = fact("Тучка спит", cat_id=t)
    w["general"] = fact("Коты не любят закрытые двери", cat_block="care")
    w["pref"] = fact("Кай любит чай", category="🛒 Предпочтения")
    w["practice"] = fact("Расклад для клиента", category="🔮 Практика")
    w["pending"] = fact("Пончик боится грома", cat_id=t, cat_block="care", status="pending")
    w["archived"] = fact("Тучка линяла", cat_id=t, cat_block="care", is_archived=True)
    w["other"] = fact("чужой факт", user=OTHER, cat_block="care")
    return w


def ids(sql_cond, user=MARK, strict=None):
    with get_engine().connect() as c:
        return {r.id for r in c.execute(text(f"SELECT id FROM memories WHERE user_id = :u {sql_cond}"), {"u": user})}


def agents_see(user=MARK):
    params: dict = {"u": user}
    cond = TrustedScope.from_setting("").sql(params, user)
    with get_engine().connect() as c:
        return {r.id for r in c.execute(text(f"SELECT id FROM memories WHERE user_id = :u {cond}"), params)}


def sitter_sees(user=MARK):
    return ids("AND " + cat_blocks.sitter_sql())


def old_agents(user=MARK):
    params: dict = {"u": user}
    cond = TrustedScope.from_setting("").sql(params, user, with_audience=False)
    with get_engine().connect() as c:
        return {r.id for r in c.execute(text(f"SELECT id FROM memories WHERE user_id = :u {cond}"), params)}


def old_sitter():
    return ids("AND " + cat_blocks.sitter_sql(with_audience=False))


def sitter_facts():
    """What the sitter's reader function returns (text only)."""
    return sorted(f["text"] for f in crepo.list_general_facts_for_sitter(MARK))


# ── the main test: rights before and after ───────────────────────────────────

def test_the_rights_of_the_token_and_the_sitter_are_the_same_before_and_after_the_move(monkeypatch):
    w = world()
    before_agents, before_sitter, before_general = old_agents(), old_sitter(), sitter_facts()
    assert before_agents and before_sitter and w["owner_block"] not in before_sitter and w["crit"] in before_sitter   # the world is not trivial
    assert (agents_see(), sitter_sees()) == (before_agents, before_sitter)           # no audience yet: the old rule decides

    p = move.apply(True)
    assert p["blocked"] == 0
    assert (agents_see(), sitter_sees(), sitter_facts()) == (before_agents, before_sitter, before_general)    # after, legacy mode

    monkeypatch.setattr(config, "memory_audience_strict", True)
    assert (agents_see(), sitter_sees(), sitter_facts()) == (before_agents, before_sitter, before_general)    # after, strict mode
    assert all(move.verify(p["users"]).values())


def test_no_audience_means_the_owner_only_in_the_strict_mode(monkeypatch):
    w = world()
    monkeypatch.setattr(config, "memory_audience_strict", True)
    assert agents_see() == set() and sitter_sees() == set()                          # nothing is moved yet: only the owner sees
    monkeypatch.setattr(config, "memory_audience_strict", False)
    assert agents_see() == old_agents() and w["care"] in sitter_sees()               # the legacy mode: as before


def test_the_ladder_a_sitter_fact_is_seen_by_agents_too_and_an_owner_fact_by_nobody_else():
    w = world()
    move.apply(True)
    with get_engine().connect() as c:
        got = {r.id: r.code for r in c.execute(text("SELECT m.id, a.code FROM memories m JOIN memory_audiences a ON a.id = m.audience_id "
                                                     "WHERE m.user_id = :u"), {"u": MARK})}
    assert got[w["care"]] == "sitter" and got[w["crit"]] == "sitter"
    assert got[w["pref"]] == "agents" and got[w["health"]] == "agents"               # the token sees cat health, the sitter does not
    assert got[w["owner_block"]] == "agents"                                          # the token sees what the sitter's block hides
    assert got[w["practice"]] == "owner"                                              # the practice of a client is closed to the token already
    assert got[w["unsorted"]] == "agents"                                             # closed to the sitter by the block, open to the token
    assert w["other"] not in got                                                      # another owner is not touched


def test_a_hand_set_audience_narrows_the_legacy_reader_and_is_never_overwritten_by_the_move():
    w = world()
    aud.set_one(MARK, w["care"], "owner")                                             # the owner closes one fact by hand
    assert w["care"] not in sitter_sees() and w["care"] not in agents_see() and w["profile"] in sitter_sees()
    move.apply(True)
    with get_engine().connect() as c:
        code = c.execute(text("SELECT a.code FROM memories m JOIN memory_audiences a ON a.id = m.audience_id WHERE m.id = :i"),
                         {"i": w["care"]}).scalar_one()
    assert code == "owner"
    assert aud.set_one(MARK, w["care"], "nobody") is False and aud.set_one(MARK, 999999999, "agents") is False


def test_a_reader_audience_of_the_token_can_be_narrowed_to_the_sitter_level(monkeypatch):
    w = world()
    move.apply(True)
    monkeypatch.setattr(config, "mcp_memory_read_audience", "sitter")
    assert agents_see() == sitter_sees() & old_agents() and w["pref"] not in agents_see()
    monkeypatch.setattr(config, "mcp_memory_read_audience", "owner")
    assert agents_see() == old_agents()
    monkeypatch.setattr(config, "mcp_memory_read_audience", "nonsense")             # unknown: never wider than agents
    assert aud.consumer_of("nonsense") == "agents"


# ── the closing mechanism: empty by default, works when filled ───────────────

def test_the_closing_rules_are_empty_by_default_and_change_nothing():
    assert aud.CLOSED_FROM_AGENTS.empty and aud.CLOSED_FROM_AGENTS.closes("relationships.feelings", "любое слово") is False


def test_a_filled_rule_closes_a_topic_a_section_or_a_word_from_agents_and_the_sitter(monkeypatch):
    w = world()
    sec = fact("Кай боится темноты", category="🛒 Предпочтения")
    with get_engine().begin() as c:                                                  # the fact sits in a section of a real topic
        c.execute(text("UPDATE memories SET section_id = (SELECT s.id FROM memory_sections s JOIN memory_topics t ON t.id = s.topic_id "
                       "WHERE t.code = 'relationships' AND s.code = 'feelings') WHERE id = :i"), {"i": sec})
    word = fact("Кай вспоминает аварию", category="🛒 Предпочтения")
    monkeypatch.setattr(aud, "CLOSED_FROM_AGENTS", aud.ClosedRules(topics=frozenset({"relationships"}), words=("авари",)))
    p = move.apply(True)
    assert sec not in agents_see() and word not in agents_see()
    assert w["pref"] in agents_see() and w["care"] in sitter_sees()                  # what no rule names stays open
    monkeypatch.setattr(config, "memory_audience_strict", True)
    assert sec not in agents_see() and w["pref"] in agents_see()
    assert all(move.verify(p["users"]).values())                                      # the facts the rule closed are not counted as a mismatch


# ── the move script ──────────────────────────────────────────────────────────

def test_dry_run_writes_nothing_and_only_counts():
    world()
    p = move.apply(False)
    assert p["manifest"] is None and p["stats"]["facts that get audience sitter"] >= 1
    with get_engine().connect() as c:
        assert c.execute(text("SELECT count(*) FROM memories WHERE user_id = :u AND audience_id IS NOT NULL"), {"u": MARK}).scalar() == 0


def test_apply_checks_undo_clears_only_what_it_wrote_and_a_second_run_changes_nothing():
    w = world()
    aud.set_one(MARK, w["pref"], "sitter")                                            # a value from before: not ours
    p = move.apply(True)
    assert all(move.verify([MARK], move.moved_ids(p)).values())                       # the hand-set one is not compared
    assert not all(move.verify([MARK]).values())                                      # compared, it differs from the old rule: that is its point
    again = move.plan()
    assert again["stats"]["facts that get audience agents"] == 0 and again["stats"]["facts that get a status"] == 0
    assert move.undo()["audiences cleared"] > 0
    with get_engine().connect() as c:
        left = {r.id for r in c.execute(text("SELECT id FROM memories WHERE user_id = :u AND audience_id IS NOT NULL"), {"u": MARK})}
    assert left == {w["pref"]}                                                        # the hand-set one stays


def test_apply_refuses_when_the_sitter_would_see_what_the_token_does_not(monkeypatch):
    w = world()
    monkeypatch.setattr(config, "mcp_memory_read_topics", "Люди")                     # a token narrowed to one topic: cat facts closed to it
    p = move.plan()
    assert p["blocked"] >= 1
    with pytest.raises(SystemExit):
        move.apply(True)
    with get_engine().connect() as c:
        assert c.execute(text("SELECT count(*) FROM memories WHERE user_id = :u AND audience_id IS NOT NULL"), {"u": MARK}).scalar() == 0


# ── the status lookup and the current-facts fragment ─────────────────────────────

def test_the_status_follows_the_flags_by_a_trigger_and_the_move_fills_the_old_rows():
    a = fact("Рыжик играет", status="pending")
    with get_engine().connect() as c:
        code = lambda i: c.execute(text("SELECT s.code FROM memories m JOIN memory_statuses s ON s.id = m.status_id WHERE m.id = :i"), {"i": i}).scalar()  # noqa: E731
        assert code(a) == "pending"
    with get_engine().begin() as c:
        c.execute(text("UPDATE memories SET review_status = 'confirmed' WHERE id = :i"), {"i": a})
    with get_engine().connect() as c:
        assert c.execute(text("SELECT s.code FROM memories m JOIN memory_statuses s ON s.id = m.status_id WHERE m.id = :i"), {"i": a}).scalar() == "confirmed"
    with get_engine().begin() as c:
        c.execute(text("UPDATE memories SET is_archived = true WHERE id = :i"), {"i": a})
        c.execute(text("UPDATE memories SET status_id = NULL WHERE id = :i"), {"i": a})          # an old row, before the trigger
    move.apply(True)
    with get_engine().connect() as c:
        assert c.execute(text("SELECT s.code FROM memories m JOIN memory_statuses s ON s.id = m.status_id WHERE m.id = :i"), {"i": a}).scalar() == "archived"


def test_the_current_facts_fragment_is_the_rule_of_adr_0058_section_2():
    from core.memory_current import current_sql
    old = fact("Рыжик живёт у окна", category="🏠 Быт")
    new = fact("Рыжик живёт у двери", category="🏠 Быт", replaces_id=old)
    pend = fact("Пончик любит рыбу", status="pending")
    arch = fact("Тучка линяла", is_archived=True)
    ended = fact("Тучка весила три", valid_to="2020-01-01")
    not_cur = fact("Рыжик худой", is_current=False)
    with get_engine().connect() as c:
        got = {r.id for r in c.execute(text(f"SELECT id FROM memories WHERE user_id = :u AND {current_sql('memories')}"), {"u": MARK})}
        sql_alias = {r.id for r in c.execute(text(f"SELECT m.id FROM memories m WHERE m.user_id = :u AND {current_sql('m')}"), {"u": MARK})}
    assert got == sql_alias
    assert new in got and not ({old, pend, arch, ended, not_cur} & got)


# ── the marks set at write ───────────────────────────────────────────────────

@pytest.mark.parametrize("fact_text", ["Купила корм за 3 000 руб", "кот обошёлся в 12к", "аренда 45 тыс в месяц", "потратила $20", "1,5 млн долга",
                                       "заплатила 500 ₽", "зарплата 100 usd"])
def test_a_sum_of_money_is_found(fact_text):
    assert marks.has_money(fact_text) and marks.hide_unasked(fact_text, "")


@pytest.mark.parametrize("fact_text", ["Тучка весит 4 кг", "родилась в 2019 году", "три кота живут дома", "любит чай", "в 10 утра кормит котов",
                                       "купила корм", "к вечеру устаёт"])
def test_a_plain_number_or_a_word_is_not_money(fact_text):
    assert not marks.has_money(fact_text)


def test_an_intimate_topic_or_section_is_found_and_others_are_not():
    assert marks.is_intimate("relationships.feelings") and marks.is_intimate("relationships.behaviour")
    assert marks.is_intimate("health.conditions") and marks.is_intimate("health.medication")
    assert not marks.is_intimate("health.sleep") and not marks.is_intimate("food.likes") and not marks.is_intimate("") and not marks.is_intimate(None)


def test_the_write_sets_the_mark_and_the_audience_and_never_turns_a_hand_set_mark_back():
    from core import memory_write
    a = fact("Купила корм за 3 000 руб", category="🛒 Предпочтения")
    b = fact("Кай любит чай", category="🛒 Предпочтения")
    kept = fact("Кай пьёт кофе", category="🛒 Предпочтения", offer_unasked=False)
    for i in (a, b, kept):
        memory_write._mark_and_open(MARK, i, "")
    with get_engine().connect() as c:
        got = {r.id: r.offer_unasked for r in c.execute(text("SELECT id, offer_unasked FROM memories WHERE id = ANY(:i)"), {"i": [a, b, kept]})}
        assert got == {a: False, b: True, kept: False}
        assert c.execute(text("SELECT count(*) FROM memories WHERE id = ANY(:i) AND audience_id IS NOT NULL"), {"i": [a, b, kept]}).scalar() == 3
    memory_write._mark_and_open(MARK, fact("Тучка — это про чувства", category="🛒 Предпочтения"), "relationships.feelings")
    with get_engine().connect() as c:
        assert c.execute(text("SELECT offer_unasked FROM memories WHERE user_id = :u AND fact_text LIKE 'Тучка — это%'"), {"u": MARK}).scalar() is False


def test_a_failure_of_the_marks_never_fails_the_write(monkeypatch):
    from core import memory_write
    monkeypatch.setattr(marks, "apply", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    monkeypatch.setattr(aud, "assign", lambda *a, **k: 0)
    memory_write._mark_and_open(MARK, 1, "")                                          # no exception


# ── the owner's hand: API ────────────────────────────────────────────────────

def test_the_marks_routes(monkeypatch):
    from fastapi.testclient import TestClient

    from miniapp.backend import app as app_module
    from miniapp.backend.auth import current_user_id
    from miniapp.backend.routes import memory_marks as routes

    mine, theirs = fact("Кай любит чай", category="🛒 Предпочтения"), fact("чужой", user=OTHER)

    async def owner(tg_id):
        return MARK

    monkeypatch.setattr(routes, "get_user_id", owner)
    app_module.app.dependency_overrides[current_user_id] = lambda: 1
    try:
        http = TestClient(app_module.app)
        assert http.get(f"/api/memory/{mine}/marks").json() == {"id": mine, "audience": None, "offer_unasked": True}
        got = http.patch(f"/api/memory/{mine}/marks", json={"audience": "owner", "offer_unasked": False})
        assert got.status_code == 200 and got.json() == {"id": mine, "audience": "owner", "offer_unasked": False}
        assert http.patch(f"/api/memory/{mine}/marks", json={"offer_unasked": True}).json()["audience"] == "owner"       # only what is given changes
        assert http.patch(f"/api/memory/{mine}/marks", json={}).status_code == 422
        assert http.patch(f"/api/memory/{mine}/marks", json={"audience": "everyone"}).status_code == 422
        assert http.patch(f"/api/memory/{theirs}/marks", json={"audience": "agents"}).status_code == 404            # another owner's fact
        assert http.get("/api/memory/999999999/marks").status_code == 404
    finally:
        app_module.app.dependency_overrides.clear()
