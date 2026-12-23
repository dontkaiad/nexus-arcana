"""#423: the owner's lock on a fact, the status lookup, the current-fact fragment, the marks set at write, the status move script.

Access is decided by the reader's key; a fact has only the owner's hand lock for exceptions (ADR-0058 section 4):
  her own agent (the trusted token of kai-mcp) reads everything about her, the lock does not apply to it (other clients' data stays closed);
  the sitter reads the cats by the `cat_block` rule, minus the locked facts;
  a foreign agent sees nothing by default; topics are opened on its token, and it never sees a locked fact.
The model is never called. Fictional owner, cats Тучка, Пончик, Рыжик."""
from __future__ import annotations

import pathlib
import re

import pytest
from sqlalchemy import text

from core import cat_blocks, memory_marks as marks
from core.db import get_engine
from core.memory_mcp_scope import TopicScope, TrustedScope
from core.repos import pg_cats_repo as crepo
from scripts import memory_status_move as move

MARK = "test-lock"
OTHER = "test-lock-other"


@pytest.fixture(autouse=True)
def env(monkeypatch, tmp_path):
    monkeypatch.setattr(move, "_manifest_dir", lambda: str(tmp_path))
    wipe()
    yield
    wipe()


def wipe():
    with get_engine().begin() as c:
        c.execute(text("DELETE FROM memory_proposals WHERE user_id = ANY(:u)"), {"u": [MARK, OTHER]})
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


def row(fact_id):
    with get_engine().connect() as c:
        return c.execute(text("SELECT * FROM memories WHERE id = :i"), {"i": fact_id}).first()


def world():
    """Cat facts of every block, general ones, facts about the owner, a private one, a pending and an archived one. No lock anywhere."""
    t = cat("Тучка")
    w = {"cat": t}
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


def lock(*fact_ids):
    with get_engine().begin() as c:
        c.execute(text("UPDATE memories SET locked = true WHERE id = ANY(:i)"), {"i": list(fact_ids)})


def agent_sees(user=MARK):
    """The trusted token of kai-mcp."""
    params: dict = {"u": user}
    cond = TrustedScope.from_setting("").sql(params, user)
    with get_engine().connect() as c:
        return {r.id for r in c.execute(text(f"SELECT id FROM memories WHERE user_id = :u {cond}"), params)}


def sitter_sees(user=MARK):
    with get_engine().connect() as c:
        return {r.id for r in c.execute(text(f"SELECT id FROM memories WHERE user_id = :u AND {cat_blocks.sitter_sql()}"), {"u": user})}


def foreign_sees(opened="", user=MARK):
    params: dict = {"u": user}
    cond = TopicScope.foreign(opened).sql(params, user)
    with get_engine().connect() as c:
        return {r.id for r in c.execute(text(f"SELECT id FROM memories WHERE user_id = :u {cond}"), params)}


# ── without a lock nothing changes ───────────────────────────────────────────

def test_without_a_lock_the_sitter_and_the_token_see_exactly_what_they_saw_before_the_branch():
    """The expected sets are written out by hand from the rules as they were (cat_block / key for the sitter; service keys and the data of other
    clients for the token). The same facts and the same two functions give the same sets on the code before this branch."""
    w = world()
    assert sitter_sees() == {w[k] for k in ("profile", "care", "rel", "crit", "general", "pending", "archived")}
    assert agent_sees() == {v for k, v in w.items() if k not in ("cat", "other", "practice")}
    assert w["practice"] not in agent_sees()                                           # the data of a client of the practice stays closed
    with get_engine().connect() as c:
        assert c.execute(text("SELECT count(*) FROM memories WHERE user_id = :u AND locked"), {"u": MARK}).scalar() == 0


def test_a_new_fact_is_not_locked_whatever_it_is_about():
    from core import memory_write
    a = fact("Купила корм за 3 000 руб", category="🛒 Предпочтения")
    b = fact("Кай боится темноты", category="🛒 Предпочтения")
    for i, code in ((a, ""), (b, "relationships.feelings")):
        memory_write._mark(MARK, i, code)
    assert row(a).locked is False and row(b).locked is False
    assert row(a).offer_unasked is False and row(b).offer_unasked is False            # the marks «only to a direct question» are set, the lock never


# ── with a lock ──────────────────────────────────────────────────────────────

def test_a_locked_fact_is_seen_by_the_owner_and_her_agent_and_not_by_the_sitter_and_a_foreign_agent():
    w = world()
    lock(w["care"], w["pref"])
    # Kai herself: her own screens do not filter by the lock
    assert {f["id"] for f in crepo.list_facts(MARK, w["cat"])} >= {w["care"]}
    assert w["care"] not in {f["id"] for f in crepo.list_facts(MARK, w["cat"], for_sitter=True)}
    assert w["profile"] in {f["id"] for f in crepo.list_facts(MARK, w["cat"], for_sitter=True)}
    # her agent: the lock does not apply to it
    assert {w["care"], w["pref"]} <= agent_sees()
    # the sitter: the cat rule minus the locked ones
    assert w["care"] not in sitter_sees() and w["profile"] in sitter_sees() and w["crit"] in sitter_sees()
    assert w["care"] not in {f["id"] for f in crepo.list_facts_many(MARK, [w["cat"]], for_sitter=True)[w["cat"]]}
    # a foreign agent with the topic open: the unlocked fact of the topic, never the locked one
    unlocked = fact("Кай пьёт кофе", category="🛒 Предпочтения")
    assert unlocked in foreign_sees("Предпочтения") and w["pref"] not in foreign_sees("Предпочтения")


def test_the_sitter_count_and_general_facts_skip_a_locked_fact():
    w = world()
    before = crepo.facts_count(MARK, [w["cat"]], for_sitter=True)[w["cat"]]
    general_before = {f["id"] for f in crepo.list_general_facts_for_sitter(MARK)}
    assert w["general"] in general_before
    lock(w["care"], w["general"])
    assert crepo.facts_count(MARK, [w["cat"]], for_sitter=True)[w["cat"]] == before - 1
    assert {f["id"] for f in crepo.list_general_facts_for_sitter(MARK)} == general_before - {w["general"]}


def test_a_cat_fact_moved_from_health_to_care_is_seen_by_the_sitter_at_once_and_back_at_once_not():
    t = cat("Рыжик")
    f = fact("Рыжик боится пылесоса", cat_id=t, cat_block="health")
    assert f not in sitter_sees()
    assert crepo.set_fact_block(MARK, f, "care")
    assert f in sitter_sees() and f in {x["id"] for x in crepo.list_facts(MARK, t, for_sitter=True)}      # no transfer, no wait
    assert crepo.set_fact_block(MARK, f, "health")
    assert f not in sitter_sees() and f not in {x["id"] for x in crepo.list_facts(MARK, t, for_sitter=True)}


def test_a_locked_fact_moved_to_care_stays_closed_to_the_sitter():
    t = cat("Рыжик")
    f = fact("Рыжик боится пылесоса", cat_id=t, cat_block="health", locked=True)
    crepo.set_fact_block(MARK, f, "care")
    assert f not in sitter_sees()


def test_a_foreign_agent_sees_nothing_until_a_topic_is_opened_on_its_token():
    w = world()
    assert foreign_sees("") == set() and foreign_sees(" , ") == set() and foreign_sees("Несуществующая тема") == set()
    assert foreign_sees("Предпочтения") == {w["pref"]}                                  # only that topic, and only what is not another's or private
    assert w["care"] not in foreign_sees("Предпочтения") and w["practice"] not in foreign_sees("Предпочтения")
    assert TopicScope.foreign("").open_categories == [] and TopicScope.foreign("Предпочтения").open_categories == ["🛒 Предпочтения"]


def test_a_foreign_agent_never_sees_another_owners_facts():
    world()
    other = fact("чужая запись", category="🛒 Предпочтения", user=OTHER)
    assert other not in foreign_sees("Предпочтения") and other not in agent_sees() and other not in sitter_sees()


# ── only the owner's hand sets the lock ──────────────────────────────────────

def test_no_module_outside_the_allowed_ones_writes_the_lock():
    """`locked` is set by the owner's hand (`pg_memory_marks_repo`, from the route) and passed on a merge or a replacement (the repos below). A new file that touches
    it is a new way to set a lock without the owner: this test makes the author stop and ask."""
    root = pathlib.Path(__file__).resolve().parent.parent
    allowed = {"core/repos/memories_table.py", "core/repos/pg_memory_marks_repo.py", "core/repos/pg_memory_proposals_repo.py",
               "core/repos/pg_memory_cleanup_repo.py", "core/repos/pg_memory_consolidate_repo.py", "core/repos/pg_memory_final_repo.py",
               "core/cat_blocks.py", "core/memory_mcp_scope.py", "core/memory_marks.py", "core/memory_write.py",
               "miniapp/backend/routes/memory_marks.py",
               "core/memory_import.py",             # an imported wording that replaces a locked fact (inherit_lock)
               "core/repos/pg_people_repo.py"}      # here `locked` is a local variable of the merge of two people (row locks), not the column
    word = re.compile(r"\blocked\b")
    found = set()
    for folder in ("core", "miniapp/backend", "arcana", "nexus", "zarya", "scripts"):
        for path in (root / folder).rglob("*.py"):
            if word.search(path.read_text(encoding="utf-8")):
                found.add(str(path.relative_to(root)))
    unexpected = found - allowed
    assert not unexpected, f"files that mention `locked` and are not allowed to: {sorted(unexpected)}"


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
        assert http.get(f"/api/memory/{mine}/marks").json() == {"id": mine, "locked": False, "offer_unasked": True}
        got = http.patch(f"/api/memory/{mine}/marks", json={"locked": True, "offer_unasked": False})
        assert got.status_code == 200 and got.json() == {"id": mine, "locked": True, "offer_unasked": False}
        assert mine not in foreign_sees("Предпочтения") and mine in agent_sees()
        assert http.patch(f"/api/memory/{mine}/marks", json={"offer_unasked": True}).json()["locked"] is True           # only what is given changes
        assert http.patch(f"/api/memory/{mine}/marks", json={"locked": False}).json() == {"id": mine, "locked": False, "offer_unasked": True}
        assert mine in foreign_sees("Предпочтения")                                    # taken off by the same hand
        assert http.patch(f"/api/memory/{mine}/marks", json={}).status_code == 422
        assert http.patch(f"/api/memory/{mine}/marks", json={"audience": "agents"}).status_code == 422
        assert http.patch(f"/api/memory/{theirs}/marks", json={"locked": True}).status_code == 404            # another owner's fact
        assert row(theirs).locked is False
        assert http.get("/api/memory/999999999/marks").status_code == 404
    finally:
        app_module.app.dependency_overrides.clear()


# ── a merge keeps the lock ───────────────────────────────────────────────────

def merged_pair(old_locked: bool, new_locked: bool, tag: str = ""):
    from core.repos import pg_memory_proposals_repo as proposals
    old = fact(f"Кай любит чай{tag}", category="🛒 Предпочтения", locked=old_locked)
    new = fact(f"Кай любит зелёный чай{tag}", category="🛒 Предпочтения", locked=new_locked, similar_to=old)
    pid = proposals.ask_merge(MARK, old, new, f"Кай любит зелёный чай{tag}")
    assert proposals.decide(MARK, pid, "merge")["outcome"] == "done"
    return proposals, pid, old, new


@pytest.mark.parametrize("old_locked, new_locked, kept", [(False, False, False), (True, False, True), (False, True, True), (True, True, True)])
def test_a_merge_keeps_the_lock_of_either_source_and_undo_puts_it_back(old_locked, new_locked, kept):
    proposals, pid, old, new = merged_pair(old_locked, new_locked)
    assert row(old).locked is kept and row(old).fact_text == "Кай любит зелёный чай" and row(new).is_archived
    assert proposals.decide(MARK, pid, "undo")["outcome"] == "done"
    assert (row(old).locked, row(new).locked) == (old_locked, new_locked)               # as it was
    assert row(old).fact_text == "Кай любит чай" and row(new).is_archived is False


def test_the_lock_the_owner_changed_by_hand_after_a_merge_is_not_overwritten_by_its_undo():
    from core.repos import pg_memory_marks_repo as hand
    proposals, pid, old, _ = merged_pair(False, True)
    assert row(old).locked is True
    hand.set_marks(MARK, old, locked=False)                                              # she took the lock off the merged fact
    proposals.decide(MARK, pid, "undo")
    assert row(old).locked is False
    proposals2, pid2, old2, _ = merged_pair(False, False, " 2")
    hand.set_marks(MARK, old2, locked=True)                                              # she locked the merged fact
    proposals2.decide(MARK, pid2, "undo")
    assert row(old2).locked is True


def test_a_merge_of_two_unlocked_facts_locks_nothing_and_another_owners_fact_is_not_touched():
    other = fact("чужая запись", category="🛒 Предпочтения", user=OTHER, locked=True)
    merged_pair(False, False)
    assert row(other).locked is True
    with get_engine().connect() as c:
        assert c.execute(text("SELECT count(*) FROM memories WHERE user_id = :u AND locked"), {"u": MARK}).scalar() == 0


# ── a replacement keeps the lock ─────────────────────────────────────────────

def replaced_pair(old_locked: bool = True, tag: str = "", *, status: str = "confirmed", retire: bool = True):
    """The write path: a new wording of a fact is written and settled as a replacement of the old one."""
    from core.repos import pg_memory_proposals_repo as proposals
    old = fact(f"Кай пьёт чай{tag}", category="🛒 Предпочтения", locked=old_locked)
    new = fact(f"Кай пьёт кофе{tag}", category="🛒 Предпочтения", status=status)
    proposals.settle(MARK, new, section_id=None, related_person_id=None, similar_to=None, replaces=old, retire=retire)
    return proposals, old, new


def test_a_fact_that_replaces_a_locked_fact_is_locked_and_undoing_the_replacement_takes_the_lock_back():
    proposals, old, new = replaced_pair()
    assert row(new).locked is True and row(new).locked_from == old and row(old).is_current is False
    assert new not in foreign_sees("Предпочтения") and new in agent_sees()
    pid = proposals.log_replace(MARK, old, new)
    assert proposals.decide(MARK, pid, "undo")["outcome"] == "done"
    assert row(new).locked is False and row(new).locked_from is None and row(old).locked is True and row(old).is_current is True


def test_keeping_both_facts_takes_the_inherited_lock_off_the_new_one():
    proposals, old, new = replaced_pair(tag=" k")
    pid = proposals.log_replace(MARK, old, new)
    assert proposals.decide(MARK, pid, "keep")["outcome"] == "done"
    assert row(new).replaces_id is None and row(new).locked is False and row(old).locked is True


def test_a_replacement_of_an_unlocked_fact_is_not_locked():
    _, old, new = replaced_pair(old_locked=False, tag=" u")
    assert row(new).locked is False and row(new).locked_from is None


def test_a_replacement_that_waits_is_locked_at_once():
    _, old, new = replaced_pair(tag=" w", status="pending", retire=False)
    assert row(new).review_status == "pending" and row(new).locked is True
    assert new not in foreign_sees("Предпочтения")


def test_accepting_a_replacement_in_the_inbox_keeps_the_lock_and_undoing_the_accept_keeps_it_too():
    from core.repos import pg_memory_inbox_repo as inbox
    _, old, new = replaced_pair(tag=" i", status="pending", retire=False)
    assert inbox.decide_extracted(MARK, new, "accept") == {"changed": [new]}
    assert row(new).locked is True and row(old).is_current is False
    assert inbox.decide_extracted(MARK, new, "undo") == {"changed": [new]}
    assert row(new).review_status == "pending" and row(new).locked is True and row(old).is_current is True      # still the same waiting replacement


def test_an_old_fact_locked_while_its_replacement_waits_passes_the_lock_on_when_the_replacement_is_accepted():
    from core.repos import pg_memory_inbox_repo as inbox
    _, old, new = replaced_pair(old_locked=False, tag=" l", status="pending", retire=False)
    assert row(new).locked is False
    with get_engine().begin() as c:
        c.execute(text("UPDATE memories SET locked = true WHERE id = :i"), {"i": old})
    inbox.decide_extracted(MARK, new, "accept")
    assert row(new).locked is True and row(new).locked_from == old


def test_the_lock_the_owner_changed_by_hand_is_not_touched_by_undo_nor_inherited_over_again():
    from core.repos import pg_memory_inbox_repo as inbox
    from core.repos import pg_memory_marks_repo as hand
    proposals, old, new = replaced_pair(tag=" h")
    hand.set_marks(MARK, new, locked=False)                                              # she opened it by hand
    assert row(new).locked is False and row(new).locked_from == 0
    assert row(new).review_status == "confirmed"
    inbox.decide_extracted(MARK, new, "undo")
    inbox.decide_extracted(MARK, new, "accept")                                           # accepted again: not locked over her decision
    assert row(new).locked is False
    pid = proposals.log_replace(MARK, old, new)
    proposals.decide(MARK, pid, "undo")
    assert row(new).locked is False
    # and the other way: she locked the replacement by hand, an undo does not unlock it
    proposals2, old2, new2 = replaced_pair(old_locked=False, tag=" h2")
    hand.set_marks(MARK, new2, locked=True)
    pid2 = proposals2.log_replace(MARK, old2, new2)
    proposals2.decide(MARK, pid2, "undo")
    assert row(new2).locked is True


def test_a_fact_said_again_after_being_replaced_releases_the_lock_of_its_successor():
    from core.repos import pg_memory_proposals_repo as proposals
    _, old, new = replaced_pair(tag=" s")
    assert row(new).locked is True
    again = fact("Кай снова пьёт чай s", category="🛒 Предпочтения")
    proposals.settle(MARK, old, section_id=None, related_person_id=None, similar_to=None, replaces=again, retire=False)      # old is said again
    assert row(new).replaces_id is None and row(new).locked is False


# ── the status lookup and the current-facts fragment ─────────────────────────────

def test_the_status_follows_the_flags_by_a_trigger_and_the_move_fills_the_old_rows():
    a = fact("Рыжик играет", status="pending")
    code = lambda i: get_engine().connect().execute(text("SELECT s.code FROM memories m JOIN memory_statuses s ON s.id = m.status_id WHERE m.id = :i"), {"i": i}).scalar()  # noqa: E731
    assert code(a) == "pending"
    with get_engine().begin() as c:
        c.execute(text("UPDATE memories SET review_status = 'confirmed' WHERE id = :i"), {"i": a})
    assert code(a) == "confirmed"
    with get_engine().begin() as c:
        c.execute(text("UPDATE memories SET is_archived = true WHERE id = :i"), {"i": a})
        c.execute(text("UPDATE memories SET status_id = NULL WHERE id = :i"), {"i": a})          # an old row, before the trigger
    assert code(a) is None
    move.apply(True)
    assert code(a) == "archived"


def test_the_status_move_dry_run_writes_nothing_apply_checks_undo_clears_and_a_second_run_changes_nothing():
    a, b = fact("Рыжик играет"), fact("Тучка спит", status="pending")
    with get_engine().begin() as c:
        c.execute(text("UPDATE memories SET status_id = NULL WHERE id = ANY(:i)"), {"i": [a, b]})
    dry = move.apply(False)
    assert dry["manifest"] is None and dry["stats"]["facts that get a status"] >= 2
    assert row(a).status_id is None
    p = move.apply(True)
    assert p["manifest"] and row(a).status_id is not None and row(b).status_id is not None
    assert all(move.verify().values())
    assert move.apply(True)["stats"]["facts that get a status"] == 0 and move.apply(True)["manifest"] is None     # a second run changes nothing
    assert move.undo() == {"statuses cleared": len(p["ids"])}
    assert row(a).status_id is None and row(b).status_id is None
    with pytest.raises(SystemExit):
        move.undo()                                                                      # the manifest was used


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


def test_the_write_sets_the_mark_and_never_turns_a_hand_set_mark_back():
    from core import memory_write
    a = fact("Купила корм за 3 000 руб", category="🛒 Предпочтения")
    b = fact("Кай любит чай", category="🛒 Предпочтения")
    kept = fact("Кай пьёт кофе", category="🛒 Предпочтения", offer_unasked=False)
    for i in (a, b, kept):
        memory_write._mark(MARK, i, "")
    with get_engine().connect() as c:
        got = {r.id: r.offer_unasked for r in c.execute(text("SELECT id, offer_unasked FROM memories WHERE id = ANY(:i)"), {"i": [a, b, kept]})}
    assert got == {a: False, b: True, kept: False}
    memory_write._mark(MARK, fact("Тучка — это про чувства", category="🛒 Предпочтения"), "relationships.feelings")
    with get_engine().connect() as c:
        assert c.execute(text("SELECT offer_unasked FROM memories WHERE user_id = :u AND fact_text LIKE 'Тучка — это%'"), {"u": MARK}).scalar() is False


def test_a_failure_of_the_marks_never_fails_the_write(monkeypatch):
    from core import memory_write
    monkeypatch.setattr(marks, "apply", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    memory_write._mark(MARK, 1, "")                                                      # no exception
