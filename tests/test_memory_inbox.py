"""#422: «На решении» — every item that waits for the owner has a card in `memory_proposals`; a decision goes to the flow that owns the item
and the cards follow; the transfer script mirrors the open items and brings nothing decided back. The model is never called (embeddings are
patched out). Fictional owner `test-inbox`, cats Тучка, Пончик, Рыжик."""
from __future__ import annotations

from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from core import memory_inbox as svc
from core.db import get_engine
from core.repos import pg_memory_inbox_repo as inbox
from scripts import memory_inbox_move as move

MARK = "test-inbox"
OTHER = "test-inbox-other"


@pytest.fixture(autouse=True)
def clean(monkeypatch, tmp_path):
    monkeypatch.setattr(move, "_manifest_dir", lambda: str(tmp_path))
    monkeypatch.setattr(svc, "_embed", lambda texts, input_type="document": [])
    monkeypatch.setattr("core.repos.pg_memory_repo._spawn_index", lambda *a, **k: None)
    monkeypatch.setattr("core.mcp_memory._reindex", AsyncMock())
    monkeypatch.setattr("core.memory_write.reindex", AsyncMock())

    def wipe():
        with get_engine().begin() as c:
            for u in (MARK, OTHER):
                c.execute(text("DELETE FROM memory_proposals WHERE user_id = :u"), {"u": u})
                c.execute(text("DELETE FROM memory_cleanup_groups WHERE user_id = :u"), {"u": u})
                c.execute(text("DELETE FROM memory_clusters WHERE user_id = :u"), {"u": u})
                c.execute(text("DELETE FROM memories WHERE user_id = :u"), {"u": u})
    wipe()
    yield
    wipe()


def fact(text_, *, source="import_claude", status="pending", user=MARK, **cols):
    cols = {"fact_text": text_, "key_name": text_, "category": "🐾 Коты", "user_id": user, "source": source, "review_status": status, **cols}
    names = ", ".join(cols)
    with get_engine().begin() as c:
        return c.execute(text(f"INSERT INTO memories ({names}) VALUES ({', '.join(':' + n for n in cols)}) RETURNING id"), cols).scalar_one()


def status_of(fid):
    with get_engine().connect() as c:
        return c.execute(text("SELECT review_status FROM memories WHERE id = :i"), {"i": fid}).scalar()


def card_of(ref, user=MARK):
    with get_engine().connect() as c:
        return c.execute(text("SELECT p.id, k.code AS kind, s.code AS status, p.payload, p.fact_ids FROM memory_proposals p "
                              "JOIN memory_proposal_kinds k ON k.id = p.kind_id JOIN memory_proposal_statuses s ON s.id = p.status_id "
                              "WHERE p.user_id = :u AND p.ref = :r"), {"u": user, "r": ref}).first()


def group(ids, summary="сводка", **cols):
    with get_engine().begin() as c:
        return c.execute(text("INSERT INTO memory_cleanup_groups (user_id, fact_ids, summary, category) VALUES (:u, :i, :s, '🐾 Коты') RETURNING id"),
                         {"u": MARK, "i": ids, "s": summary}).scalar_one()


def cluster(ids):
    """A cluster over the facts: one statement per fact, as the run of repeats cuts them."""
    with get_engine().begin() as c:
        sids = [c.execute(text(
            "INSERT INTO memory_statements (user_id, fact_id, pos, text, original, base_text) SELECT :u, id, 0, fact_text, fact_text, fact_text "
            "FROM memories WHERE id = :i ON CONFLICT (fact_id, pos) DO UPDATE SET pos = 0 RETURNING id"), {"u": MARK, "i": i}).scalar_one()
            for i in ids]
        return c.execute(text("INSERT INTO memory_clusters (user_id, topic, canonical, keeper_id, statement_ids) "
                              "VALUES (:u, 'еда', 'канон', :k, :s) RETURNING id"), {"u": MARK, "k": sids[0], "s": sids}).scalar_one()


def world():
    """One open item of every kind and one already decided of each sort."""
    w = {}
    w["imp"] = fact("Тучка спит на шкафу", import_sources=["alpha"])
    w["imp_done"] = fact("Пончик ест рыбу", status="confirmed", import_sources=["alpha"])
    w["imp_no"] = fact("Рыжик боится пылесоса", status="rejected", import_sources=["alpha"])
    w["guess"] = fact("Кай любит чай", source="mcp_observation")
    w["old"] = fact("Тучка любит лежанку", source="manual", status="confirmed")
    w["sim"] = fact("Тучка любит лежать на лежанке", source="auto", similar_to=w["old"])
    w["c1"], w["c2"] = fact("Пончик любит играть", import_sources=["beta"]), fact("Пончик любит игры", import_sources=["beta"])
    w["group"] = group([w["c1"], w["c2"]])
    w["s1"], w["s2"] = fact("Рыжик ест корм", source="manual", status="confirmed"), fact("Рыжик ест сухой корм", source="manual", status="confirmed")
    w["cluster"] = cluster([w["s1"], w["s2"]])
    w["ext"] = fact("Пончик боится грома", source="auto")                       # the bot took it out of a dialogue
    return w


# ── the cards follow the items ───────────────────────────────────────────────

def test_every_kind_gets_a_card_and_what_is_decided_gets_none():
    w = world()
    assert inbox.expected_open(MARK) == {"import": 1, "cleanup": 1, "inference": 1, "similar": 1, "extracted": 1, "repeat": 1}
    assert inbox.reconcile(MARK) == {"created": 6, "reopened": 0, "closed": 0}
    assert inbox.open_cards(MARK) == inbox.expected_open(MARK)
    assert card_of(f"fact:{w['imp']}").kind == "import" and card_of(f"fact:{w['guess']}").kind == "inference"
    assert card_of(f"fact:{w['sim']}").kind == "similar" and card_of(f"cleanup:{w['group']}").kind == "cleanup"
    assert card_of(f"cluster:{w['cluster']}").kind == "repeat" and card_of(f"fact:{w['ext']}").kind == "extracted"
    assert card_of(f"fact:{w['imp_done']}") is None and card_of(f"fact:{w['imp_no']}") is None     # decided: no card, nothing comes back
    assert card_of(f"fact:{w['c1']}") is None                                                      # on a cleanup card: decided there
    assert inbox.reconcile(MARK) == {"created": 0, "reopened": 0, "closed": 0}                    # twice: nothing new


def test_a_card_holds_ids_and_no_text():
    world()
    inbox.reconcile(MARK)
    with get_engine().connect() as c:
        blob = " ".join(str(r[0]) for r in c.execute(text("SELECT payload FROM memory_proposals WHERE user_id = :u AND ref IS NOT NULL"), {"u": MARK}))
    for word in ("Тучка", "Пончик", "Рыжик", "сводка", "канон"):
        assert word not in blob


def test_an_item_decided_elsewhere_closes_its_card_and_an_open_one_reopens_it():
    w = world()
    inbox.reconcile(MARK)
    with get_engine().begin() as c:                                  # decided by an older screen, not by the inbox
        c.execute(text("UPDATE memories SET review_status = 'confirmed' WHERE id = :i"), {"i": w["imp"]})
        c.execute(text("UPDATE memories SET review_status = 'rejected' WHERE id = :i"), {"i": w["guess"]})
    assert inbox.reconcile(MARK) == {"created": 0, "reopened": 0, "closed": 2}
    assert (card_of(f"fact:{w['imp']}").status, card_of(f"fact:{w['guess']}").status) == ("accepted", "rejected")
    with get_engine().begin() as c:
        c.execute(text("UPDATE memories SET review_status = 'pending' WHERE id = :i"), {"i": w["imp"]})
    assert inbox.reconcile(MARK)["reopened"] == 1 and card_of(f"fact:{w['imp']}").status == "pending"


def test_another_owner_has_his_own_cards():
    world()
    fact("чужой факт", user=OTHER, import_sources=["alpha"])
    inbox.reconcile(MARK)
    inbox.reconcile(OTHER)
    assert sum(inbox.open_cards(MARK).values()) == 6 and sum(inbox.open_cards(OTHER).values()) == 1


# ── decisions ────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_import_accept_reject_and_undo():
    w = world()
    inbox.reconcile(MARK)
    pid = card_of(f"fact:{w['imp']}").id
    res = await svc.decide(MARK, pid, "accept")
    assert (res["outcome"], res["kind"]) == ("done", "import") and status_of(w["imp"]) == "confirmed"
    assert card_of(f"fact:{w['imp']}").status == "accepted"
    with pytest.raises(svc.Refused) as e:
        await svc.decide(MARK, pid, "accept")                                    # decided already: undo is all it offers
    assert e.value.code == "already"
    await svc.decide(MARK, pid, "undo")
    assert status_of(w["imp"]) == "pending" and card_of(f"fact:{w['imp']}").status == "pending"
    await svc.decide(MARK, pid, "reject")
    assert status_of(w["imp"]) == "rejected" and card_of(f"fact:{w['imp']}").status == "rejected"


@pytest.mark.asyncio
async def test_a_guess_of_an_agent_is_accepted_or_rejected_and_has_no_undo():
    w = world()
    inbox.reconcile(MARK)
    pid = card_of(f"fact:{w['guess']}").id
    with pytest.raises(svc.Refused) as e:
        await svc.decide(MARK, pid, "undo")
    assert e.value.code == "bad_action"
    await svc.decide(MARK, pid, "accept")
    assert status_of(w["guess"]) == "confirmed" and card_of(f"fact:{w['guess']}").status == "accepted"


@pytest.mark.asyncio
async def test_looks_like_accept_means_a_different_thing_and_undo_brings_the_link_back():
    w = world()
    inbox.reconcile(MARK)
    pid = card_of(f"fact:{w['sim']}").id
    await svc.decide(MARK, pid, "accept")
    with get_engine().connect() as c:
        assert tuple(c.execute(text("SELECT review_status, similar_to FROM memories WHERE id = :i"), {"i": w["sim"]}).first()) == ("confirmed", None)
    await svc.decide(MARK, pid, "undo")
    with get_engine().connect() as c:
        assert tuple(c.execute(text("SELECT review_status, similar_to FROM memories WHERE id = :i"), {"i": w["sim"]}).first()) == ("pending", w["old"])
    assert card_of(f"fact:{w['sim']}").status == "pending"
    await svc.decide(MARK, pid, "reject")
    assert status_of(w["sim"]) == "rejected"


@pytest.mark.asyncio
async def test_a_cleanup_card_accept_makes_one_fact_and_undo_takes_it_back():
    w = world()
    inbox.reconcile(MARK)
    pid = card_of(f"cleanup:{w['group']}").id
    res = await svc.decide(MARK, pid, "accept", text="Пончик любит играть")
    assert res["kind"] == "cleanup"
    with get_engine().connect() as c:
        made = c.execute(text("SELECT id, review_status FROM memories WHERE user_id = :u AND source = 'memory_cleanup'"), {"u": MARK}).all()
    assert len(made) == 1 and made[0].review_status == "confirmed"
    assert card_of(f"cleanup:{w['group']}").status == "accepted"
    await svc.decide(MARK, pid, "undo")
    assert status_of(w["c1"]) == "pending" and card_of(f"cleanup:{w['group']}").status == "pending"
    with get_engine().connect() as c:
        assert c.execute(text("SELECT count(*) FROM memories WHERE user_id = :u AND source = 'memory_cleanup'"), {"u": MARK}).scalar() == 0


@pytest.mark.asyncio
async def test_a_cleanup_card_reject_leaves_the_facts_to_the_per_fact_list():
    w = world()
    inbox.reconcile(MARK)
    pid = card_of(f"cleanup:{w['group']}").id
    await svc.decide(MARK, pid, "reject")
    assert status_of(w["c1"]) == "pending" and card_of(f"cleanup:{w['group']}").status == "rejected"
    assert card_of(f"fact:{w['c1']}").kind == "import" and card_of(f"fact:{w['c1']}").status == "pending"    # now each waits as an import card


@pytest.mark.asyncio
async def test_a_decision_on_a_missing_or_foreign_card_is_refused():
    w = world()
    inbox.reconcile(MARK)
    pid = card_of(f"fact:{w['imp']}").id
    with pytest.raises(svc.Refused) as e:
        await svc.decide(OTHER, pid, "accept")
    assert e.value.code == "not_found" and status_of(w["imp"]) == "pending"
    with pytest.raises(svc.Refused):
        await svc.decide(MARK, 999999999, "accept")


@pytest.mark.asyncio
async def test_an_item_changed_since_the_card_was_made_is_refused_not_overwritten():
    w = world()
    inbox.reconcile(MARK)
    pid = card_of(f"fact:{w['imp']}").id
    with get_engine().begin() as c:
        c.execute(text("UPDATE memories SET review_status = 'rejected' WHERE id = :i"), {"i": w["imp"]})
    with pytest.raises(svc.Refused) as e:
        await svc.decide(MARK, pid, "accept")
    assert e.value.code == "changed_since" and status_of(w["imp"]) == "rejected"


# ── the list and the routes ──────────────────────────────────────────────────

def test_the_list_has_every_kind_with_what_a_card_shows_and_a_filter():
    w = world()
    out = svc.cards(MARK)
    assert out["counts"]["total"] == 6 and out["counts"]["by_kind"] == {"import": 1, "cleanup": 1, "inference": 1, "similar": 1, "extracted": 1, "repeat": 1}
    by = {c["kind"]: c for c in out["cards"]}
    assert by["import"]["fact"]["text"] == "Тучка спит на шкафу" and by["import"]["projects"] == ["alpha"]
    assert by["import"]["actions"] == ["accept", "reject"] and by["cleanup"]["actions"] == ["accept", "reject", "reject_facts"]
    assert by["similar"]["similar"] == {"id": w["old"], "text": "Тучка любит лежанку"}
    assert by["cleanup"]["card"]["summary"] == "сводка" and len(by["cleanup"]["card"]["sources"]) == 2
    assert by["repeat"]["cluster"]["canonical"] == "канон"
    assert [c["kind"] for c in svc.cards(MARK, kind="inference")["cards"]] == ["inference"]
    assert svc.cards(OTHER)["cards"] == []


def test_a_source_of_a_fact_is_shown_from_fact_sources_and_else_from_the_old_columns():
    w = world()
    from core.repos import pg_fact_sources_repo as src
    src.add(MARK, w["imp"], quote="из таблицы", import_batch="alpha")
    with get_engine().begin() as c:
        c.execute(text("UPDATE memories SET source_quote = 'из колонки' WHERE id IN (:a, :b)"), {"a": w["imp"], "b": w["guess"]})
    by = {c["kind"]: c for c in svc.cards(MARK)["cards"]}
    assert by["import"]["fact"]["quote"] == "из таблицы" and by["inference"]["fact"]["quote"] == "из колонки"


def test_the_routes(monkeypatch):
    from miniapp.backend import app as app_module
    from miniapp.backend.auth import current_user_id
    from miniapp.backend.routes import memory_inbox as routes
    w = world()

    async def owner(tg_id):
        return MARK

    monkeypatch.setattr(routes, "get_user_id", owner)
    app_module.app.dependency_overrides[current_user_id] = lambda: 1
    try:
        http = TestClient(app_module.app)
        assert http.get("/api/memory/inbox/count").json()["total"] == 6
        got = http.get("/api/memory/inbox", params={"kind": "import"}).json()
        [card] = got["cards"]
        assert card["kind"] == "import" and got["counts"]["total"] == 6
        assert http.get("/api/memory/inbox", params={"kind": "nonsense"}).status_code == 422
        r = http.post(f"/api/memory/inbox/{card['id']}", json={"action": "accept"})
        assert r.status_code == 200 and r.json()["counts"]["total"] == 5 and status_of(w["imp"]) == "confirmed"
        assert http.post(f"/api/memory/inbox/{card['id']}", json={"action": "accept"}).status_code == 409
        assert http.post(f"/api/memory/inbox/{card['id']}", json={"action": "bogus"}).status_code == 422
        assert http.post("/api/memory/inbox/999999999", json={"action": "accept"}).status_code == 404
        decided = http.get("/api/memory/inbox", params={"status": "decided"}).json()["cards"]
        assert [(c["kind"], c["actions"]) for c in decided] == [("import", ["undo"])]
        assert http.post(f"/api/memory/inbox/{card['id']}", json={"action": "undo"}).json()["counts"]["total"] == 6
    finally:
        app_module.app.dependency_overrides.clear()


# ── the writers make the card at once ────────────────────────────────────────

def test_a_guess_of_an_agent_has_its_card_the_moment_it_is_written():
    from core.repos import pg_mcp_memory_repo as repo
    from tests._people_helpers import insert_person
    pid = insert_person(MARK, "Кай", is_self=True, status="confirmed")
    res = repo.propose_fact(user_id=MARK, fact="Кай любит чай", key="observation_tea", category="🛒 Предпочтения", related_to="Кай", person_id=pid)
    c = card_of(f"fact:{res['memory_id']}")
    assert c is not None and c.kind == "inference" and c.status == "pending"


# ── the transfer script ──────────────────────────────────────────────────────

def test_dry_run_counts_and_writes_nothing():
    world()
    p = move.apply(False)
    assert p["manifest"] is None and p["stats"]["cards to create"] >= 5
    with get_engine().connect() as c:
        assert c.execute(text("SELECT count(*) FROM memory_proposals WHERE user_id = :u AND ref IS NOT NULL"), {"u": MARK}).scalar() == 0


def test_apply_makes_the_cards_the_numbers_match_and_undo_deletes_only_them():
    w = world()
    other = fact("чужой факт", user=OTHER, import_sources=["alpha"])
    p = move.apply(True)
    mine = [u for u in p["users"] if u in (MARK, OTHER)]
    assert set(mine) == {MARK, OTHER}
    assert all(move.verify(mine, {k: sum(inbox.expected_open(u)[k] for u in mine) for k in inbox.KINDS}).values())
    assert card_of(f"fact:{w['imp']}").status == "pending" and card_of(f"fact:{other}", OTHER).status == "pending"
    assert card_of(f"fact:{w['imp_done']}") is None                                 # nothing decided comes back
    assert inbox.reconcile(MARK)["created"] == 0 and inbox.reconcile(OTHER)["created"] == 0   # twice: no new cards
    with get_engine().begin() as c:                                                 # a card of the write path stays untouched by undo
        keep = c.execute(text("INSERT INTO memory_proposals (user_id, kind_id, payload, status_id) VALUES (:u, "
                              "(SELECT id FROM memory_proposal_kinds WHERE code = 'merge'), '{}', "
                              "(SELECT id FROM memory_proposal_statuses WHERE code = 'pending')) RETURNING id"), {"u": MARK}).scalar_one()
    move.undo()
    assert card_of(f"fact:{w['imp']}") is None
    with get_engine().connect() as c:
        assert c.execute(text("SELECT count(*) FROM memory_proposals WHERE id = :i"), {"i": keep}).scalar() == 1


# ── #422 follow-up: the merge cards, the bot's own facts, the stale clusters ──

def merge_card(old, new, status="pending"):
    from core.repos import pg_memory_proposals_repo as proposals
    pid = proposals.ask_merge(MARK, old, new, "Тучка любит лежанку у окна")
    if status != "pending":
        with get_engine().begin() as c:
            c.execute(text("UPDATE memory_proposals SET status_id = (SELECT id FROM memory_proposal_statuses WHERE code = :s) WHERE id = :i"),
                      {"s": status, "i": pid})
    return pid


@pytest.mark.asyncio
async def test_a_decided_merge_card_is_in_the_decided_list_and_can_be_undone():
    a = fact("Тучка любит лежанку", source="manual", status="confirmed")
    b = fact("Тучка любит лежанку у окна", source="manual", status="confirmed")
    pid = merge_card(a, b)
    assert [c["kind"] for c in svc.cards(MARK, kind="merge")["cards"]] == ["merge"]
    await svc.decide(MARK, pid, "accept")
    [done] = svc.cards(MARK, status="decided")["cards"]
    assert (done["id"], done["kind"], done["status"], done["actions"]) == (pid, "merge", "accepted", ["undo"])
    await svc.decide(MARK, pid, "undo")
    with get_engine().connect() as c:
        assert c.execute(text("SELECT is_archived FROM memories WHERE id = :i"), {"i": b}).scalar() is False
    assert svc.cards(MARK, status="decided")["cards"] == []                       # undone: waits again as a pending one
    assert svc.cards(MARK, kind="merge", status="pending")["cards"] == []         # undone is neither waiting nor decided


@pytest.mark.asyncio
async def test_a_merge_kept_apart_is_listed_but_offers_no_undo():
    a = fact("Рыжик любит окно", source="manual", status="confirmed")
    b = fact("Рыжик любит смотреть в окно", source="manual", status="confirmed")
    pid = merge_card(a, b)
    await svc.decide(MARK, pid, "reject")
    [done] = svc.cards(MARK, status="decided")["cards"]
    assert (done["status"], done["actions"]) == ("rejected", [])
    with pytest.raises(svc.Refused) as e:
        await svc.decide(MARK, pid, "undo")
    assert e.value.code == "already"


@pytest.mark.asyncio
async def test_a_fact_the_bot_took_out_of_a_dialogue_gets_a_card_accept_reject_undo():
    ext = fact("Пончик боится грома", source="auto")
    [c] = svc.cards(MARK, kind="extracted")["cards"]
    assert (c["fact"]["text"], c["actions"]) == ("Пончик боится грома", ["accept", "reject"])
    pid = c["id"]
    await svc.decide(MARK, pid, "accept")
    assert status_of(ext) == "confirmed" and card_of(f"fact:{ext}").status == "accepted"
    await svc.decide(MARK, pid, "undo")
    assert status_of(ext) == "pending" and card_of(f"fact:{ext}").status == "pending"
    await svc.decide(MARK, pid, "reject")
    assert status_of(ext) == "rejected" and [x["status"] for x in svc.cards(MARK, status="decided")["cards"]] == ["rejected"]


def test_only_the_bots_own_pending_facts_are_extracted():
    fact("Тучка спит днём", source="auto", status="confirmed")                      # decided
    fact("Пончик ест рыбу", source="import_claude")                                 # an import card
    fact("Кай любит чай", source="mcp_observation")                                 # an inference card
    fact("Рыжик играет", source="auto", similar_to=fact("Рыжик бегает", source="manual", status="confirmed"))   # a «looks like» card
    gone = fact("Тучка линяет", source="auto", is_archived=True)                    # archived: nothing to check
    assert inbox.expected_open(MARK)["extracted"] == 0
    assert card_of(f"fact:{gone}") is None or card_of(f"fact:{gone}").status != "pending"


def test_a_stale_cluster_gets_no_card_and_the_dry_run_counts_it_apart():
    w = world()
    with get_engine().begin() as c:                                                 # its facts were merged away in #424
        c.execute(text("UPDATE memories SET is_archived = true, merged_into = :k WHERE id = :i"), {"k": w["s1"], "i": w["s2"]})
    stale = cluster([w["s2"], w["s1"]])
    assert inbox.stale_clusters(MARK) >= 1
    inbox.reconcile(MARK)
    assert card_of(f"cluster:{stale}") is None
    p = move.apply(False)
    assert p["stats"]["stale open clusters of repeats (their facts are archived or merged): no card"] >= 1
    assert inbox.open_cards(MARK)["repeat"] == inbox.expected_open(MARK)["repeat"]
