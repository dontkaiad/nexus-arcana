"""Cosmetics and hygiene said to a list of Nexus go to the Atelier (a fake server); «Бьюти» stays in the money only.
Made-up things; no network, no model."""
from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

import nexus.handlers.finance  # noqa: F401 — first: it imports its parts
import nexus.handlers.lists as lists
from core import atelier, categories, list_manager, mcp_lists
from core.atelier import care_list
from core.atelier.api import ApiAtelier
from core.db import get_engine
from miniapp.backend.app import app
from miniapp.backend.auth import current_user_id
from miniapp.backend.routes import assistants, writes
from nexus.agent import act
from tests._atelier_fake import OWNER, READ, WRITE, FakeAtelier

UID = 700000087
BUY, INV, NEXUS = "🛒 Покупки", "📦 Инвентарь", "☀️ Nexus"


def _sql(query, **params):
    with get_engine().begin() as c:
        got = c.execute(text(query), params)
        return got.all() if got.returns_rows else []


def _open():
    return [tuple(r) for r in _sql("SELECT name, category FROM nexus_lists WHERE user_id = :u AND status = 'not_started' "
                                   "ORDER BY id", u=OWNER)]


@pytest.fixture(autouse=True)
def fake(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setattr("core.pending_kv._DB_PATH", str(tmp_path / "pk.db"))
    monkeypatch.setattr(list_manager, "_search_memory_for_prefs", AsyncMock(return_value=""))
    monkeypatch.setattr(lists, "react", AsyncMock())
    value = FakeAtelier()
    atelier.set_gateway(ApiAtelier("http://atelier.test", READ, WRITE, OWNER, transport=value.transport))
    _sql("DELETE FROM nexus_lists WHERE user_id = :u", u=OWNER)
    yield value
    _sql("DELETE FROM nexus_lists WHERE user_id = :u", u=OWNER)
    atelier.set_gateway(None)


def _msg(words: str = ""):
    msg = AsyncMock()
    msg.from_user = MagicMock(id=UID)
    msg.text = words
    return msg


def _query(data: str):
    q = AsyncMock()
    q.data = data
    q.from_user = MagicMock(id=UID)
    return q


async def _say_buy(items):
    msg = _msg("купить")
    with patch.object(lists, "parse_buy_text", AsyncMock(return_value=items)), \
         patch.object(lists._repo.__class__, "search_memory_categories", AsyncMock(return_value={})), \
         patch("core.message_pages.save_message_page", AsyncMock()) as page:
        await lists.handle_list_buy(msg, {"text": "купить"}, user_id=OWNER)
    return msg.answer.await_args, page


# ── the category ─────────────────────────────────────────────────────────────

def test_beauty_is_no_section_of_the_lists_and_money_keeps_it():
    from core.config import EXPENSE_CATEGORIES
    assert "💅 Бьюти" not in categories.list_values() and "🧴 Уход" not in categories.list_values()
    assert "💅 Бьюти" not in mcp_lists.CATEGORIES
    assert "💅 Бьюти" in EXPENSE_CATEGORIES and categories.resolve("Бьюти", "finance") == "💅 Бьюти"
    # what was bought as «Бьюти» before, or is named so in a receipt, is still paid as «Бьюти»
    assert list_manager.CATEGORY_TO_FINANCE["💅 Бьюти"] == list_manager.CATEGORY_TO_FINANCE["🧴 Уход"] == "💅 Бьюти"


@pytest.mark.parametrize("said", ["🧴 Уход", "💅 Бьюти", "уход"])
def test_the_parser_answers_care_whatever_name_the_model_used(said):
    from core.lists_parser import build_buy_system, normalize_buy_item
    assert normalize_buy_item({"name": "шампунь", "category": said})["category"] == categories.CARE
    assert normalize_buy_item({"name": "кола", "category": said})["category"] == "🚬 Привычки"
    assert "🧴 Уход" in build_buy_system() and "Бьюти" not in build_buy_system()


# ── the bot ──────────────────────────────────────────────────────────────────

async def test_a_purchase_goes_to_the_wishlist_and_comes_back(fake):
    said, page = await _say_buy([{"name": "шампунь", "category": "🧴 Уход", "price_plan": 500, "qty": 2,
                                  "source": "аптека", "priority": "🔴 Срочно"}])
    assert said.args[0] == "<b>шампунь</b>\nв вишлист Ателье" and _open() == []
    page.assert_not_awaited()                           # there is no row of the lists to reply to
    wish = fake.items[0]
    assert (wish["state"], wish["type"], wish["priority"], wish["price"]) == ("wishlist", "care", 1, 500)
    assert wish["why_this"] == "2 шт. · магазин: аптека"

    button = said.kwargs["reply_markup"].inline_keyboard[0][0].callback_data
    q = _query(button)
    await lists.on_record_button(q, user_id=OWNER)
    assert fake.items == [] and q.message.edit_text.await_args.args[0] == "Убрал."


async def test_a_mixed_purchase_is_one_card_and_one_undo(fake):
    said, page = await _say_buy([{"name": "крем", "category": "🧴 Уход"}, {"name": "хлеб", "category": "🍜 Продукты"}])
    assert said.args[0] == "<b>хлеб</b>\nв покупки · Продукты · в вишлист Ателье: крем"
    assert _open() == [("хлеб", "🍜 Продукты")] and page.await_count == 1
    await lists.on_record_button(_query(said.kwargs["reply_markup"].inline_keyboard[0][0].callback_data), user_id=OWNER)
    assert fake.items == [] and _open() == []


async def test_what_is_wished_already_is_not_doubled(fake):
    fake.add_thing("Крем", state="wishlist", type="care")
    said, _ = await _say_buy([{"name": "крем", "category": "🧴 Уход"}])
    assert said.args[0] == "<b>крем</b>\nуже в вишлисте Ателье" and said.kwargs["reply_markup"] is None
    assert len(fake.items) == 1


@pytest.mark.parametrize("down", ["refused", "slow", "503"])
async def test_a_silent_atelier_loses_nothing(fake, down):
    fake.down = down
    said, _ = await _say_buy([{"name": "крем", "category": "🧴 Уход"}, {"name": "маска", "category": "🧴 Уход"}])
    assert _open() == [("крем", "💳 Прочее"), ("маска", "💳 Прочее")]
    assert "Ателье не записало, осталось здесь: крем, маска" in said.args[0]


def test_one_refused_thing_does_not_stop_the_rest_and_silence_does(fake):
    gate = MagicMock()
    gate.find_things.return_value = []
    gate.add_care.side_effect = [atelier.AtelierRejected("bad_name"), 7]
    atelier.set_gateway(gate)
    placed, left = care_list.place(OWNER, [{"name": "а"}, {"name": "б"}], have=False)
    assert [(p.name, p.undo_id) for p in placed] == [("б", 7)] and [i["name"] for i in left] == ["а"]
    gate.add_care.side_effect = [atelier.AtelierUnavailable(sent=True)]
    placed, left = care_list.place(OWNER, [{"name": "а"}, {"name": "б"}], have=False)
    assert placed == [] and len(left) == 2


async def test_an_undo_the_atelier_did_not_hear_is_not_called_done(fake):
    said, _ = await _say_buy([{"name": "крем", "category": "🧴 Уход"}])
    button = said.kwargs["reply_markup"].inline_keyboard[0][0].callback_data
    fake.down = "refused"
    q = _query(button)
    await lists.on_record_button(q, user_id=OWNER)
    q.message.edit_text.assert_not_awaited()
    assert "не всё" in q.answer.await_args.args[0]
    fake.down = None
    await lists.on_record_button(_query(button), user_id=OWNER)          # the button still works
    assert fake.items == []


async def test_the_inventory_goes_to_her_things(fake):
    msg = _msg("дома есть")
    parsed = {"items": [{"name": "крем", "category": "🧴 Уход", "note": "ванная", "expires": "2027-03-31"},
                        {"name": "фонарик", "category": "💻 Техника"}]}
    with patch.object(lists, "_haiku_parse", AsyncMock(return_value=parsed)), \
         patch.object(lists, "get_user_tz", AsyncMock(return_value=3)):
        await lists.handle_list_inv_add(msg, {"text": "дома есть"}, user_id=OWNER)
    assert msg.answer.await_args.args[0] == "<b>фонарик</b>\nв инвентарь · Техника · в вещи Ателье: крем"
    assert [(i["name"], i["state"]) for i in fake.items] == [("крем", "owned")]
    assert _open() == [("фонарик", "💻 Техника")]


async def test_what_was_paid_for_care_stays_in_the_money_of_beauty(monkeypatch):
    paid = AsyncMock(return_value="1")
    monkeypatch.setattr(list_manager._fin_repo, "add", paid)
    monkeypatch.setattr(lists, "_with_limits", AsyncMock(side_effect=lambda card, *a: card))
    asked = AsyncMock(return_value={"type": "list_done", "items": [{"name": "шампунь", "price": 500, "category": "🧴 Уход"}]})
    with patch.object(lists, "_haiku_parse", asked):
        await lists.handle_list_done(_msg("купила шампунь 500р"), {"text": "купила шампунь 500р"}, user_id=OWNER)
    assert paid.await_args.kwargs["category"] == "💅 Бьюти" and categories.CARE in asked.await_args.args[1]


async def test_a_checklist_never_reaches_the_atelier(fake):
    await list_manager.add_items([{"name": "крем", "category": "🧴 Уход"}], "📋 Чеклист", NEXUS, OWNER)
    assert fake.calls == [] and _open() == [("крем", "💳 Прочее")]


# ── the agent ────────────────────────────────────────────────────────────────

async def test_the_agent_puts_care_to_the_atelier_and_takes_it_back(fake, monkeypatch):
    wrote = AsyncMock()
    monkeypatch.setattr(act.agent_repo, "add_write", wrote)
    _sql("INSERT INTO nexus_lists (user_id, list_type, status, name, category) "
         "VALUES (:u, 'покупки', 'done', 'шампунь', '💅 Бьюти')", u=OWNER)          # bought when the section was there
    ctx = act.Ctx(OWNER, 1, 1, 1, "купить шампунь, крем и хлеб", [], 3)
    ctx.categories = {"крем": categories.CARE, "хлеб": "🍜 Продукты"}
    said = await act.add_to_list(ctx, {"list": "buy", "items": [{"name": "шампунь"}, {"name": "крем"}, {"name": "хлеб"}]})
    assert said == "<b>хлеб</b>\nв покупки\n<b>шампунь, крем</b>\nв вишлист Ателье"
    assert _open() == [("хлеб", "🍜 Продукты")] and [i["name"] for i in fake.items] == ["шампунь", "крем"]
    kept = [c.args for c in wrote.await_args_list if c.args[2] == "care"]
    for _, _, kind, ref, _ in kept:
        await act._take_back(OWNER, kind, ref, None)
    assert len(kept) == 2 and fake.items == []


async def test_the_agent_keeps_what_the_atelier_did_not_take(fake, monkeypatch):
    monkeypatch.setattr(act.agent_repo, "add_write", AsyncMock())
    fake.down = "refused"
    ctx = act.Ctx(OWNER, 1, 1, 1, "купить крем", [], 3)
    ctx.categories = {"крем": categories.CARE}
    said = await act.add_to_list(ctx, {"list": "buy", "items": [{"name": "крем"}]})
    assert _open() == [("крем", "💳 Прочее")] and "Ателье не записало, осталось здесь: крем" in said


async def test_what_is_at_home_goes_to_her_things_and_one_silence_is_not_remembered(fake, monkeypatch):
    monkeypatch.setattr(act.agent_repo, "add_write", AsyncMock())
    monkeypatch.setattr(act.llm_budget, "agent_may_run", lambda: True)
    monkeypatch.setattr(list_manager, "search_memory_categories", AsyncMock(return_value={}))
    asked = AsyncMock(return_value=[{"name": "крем", "category": categories.CARE}])
    monkeypatch.setattr(act, "parse_buy_text", asked)
    _sql("INSERT INTO nexus_lists (user_id, list_type, status, name, category) "
         "VALUES (:u, 'покупки', 'done', 'крем', '💳 Прочее')", u=OWNER)            # the Atelier was silent that day
    ctx = act.Ctx(OWNER, 1, 1, 1, "дома есть крем", [], 3)
    args = {"list": "have", "items": [{"name": "крем"}]}
    await act.new_categories(ctx, [{"tool": "add_to_list", "input": args}])
    assert await act.add_to_list(ctx, args) == "<b>крем</b>\nв вещи Ателье"
    assert asked.await_count == 1 and _open() == [] and fake.items[0]["state"] == "owned"


def test_an_agent_over_mcp_is_told_where_care_goes():
    from core.mcp_memory import McpMemoryError
    with pytest.raises(McpMemoryError) as e:
        mcp_lists.add_shopping(OWNER, [{"name": "крем", "category": "💅 Бьюти"}])
    assert e.value.code == "bad_category" and "Atelier" in str(e.value.message)


# ── the app ──────────────────────────────────────────────────────────────────

@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(writes, "get_user_id", AsyncMock(return_value=OWNER))
    monkeypatch.setattr(assistants, "get_user_id", AsyncMock(return_value=OWNER))
    app.dependency_overrides[current_user_id] = lambda: UID
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_the_form_offers_care_apart_from_the_sections(client):
    got = client.get("/api/categories?type=list").json()
    assert got["care"] == "🧴 Уход" and not {"🧴 Уход", "💅 Бьюти"} & set(got["categories"])


@pytest.mark.parametrize("cat", ["🧴 Уход", "💅 Бьюти"])            # the second: a screen opened before the deploy
def test_the_form_writes_care_to_the_atelier(client, fake, cat):
    first = client.post("/api/lists", json={"type": "buy", "name": "крем", "cat": cat}).json()
    assert first["kind"] == "atelier" and not first["there"] and _open() == []
    back = client.post("/api/assistants/undo", json={"keys": [f"atelier:{first['undo_id']}"]}).json()["results"]      # «Вернуть»
    assert back[0]["done"] and fake.items == []
    client.post("/api/lists", json={"type": "buy", "name": "крем", "cat": cat})
    assert client.post("/api/lists", json={"type": "buy", "name": "крем", "cat": cat}).json()["there"]
    fake.down = "refused"
    kept = client.post("/api/lists", json={"type": "inv", "name": "маска", "cat": cat}).json()
    assert kept["kind"] == "kept" and kept["id"] and _open() == [("маска", "💳 Прочее")]


# ── the two old rows ─────────────────────────────────────────────────────────

def test_the_migration_archives_only_open_purchases_of_that_category(monkeypatch):
    import sqlalchemy as sa
    move = _migration()
    engine = sa.create_engine("sqlite://")
    rows = {1: ("покупки", "💅 Бьюти", "not_started"), 101: ("покупки", "👗 Гардероб", "not_started"),
            7: ("покупки", "💅 Бьюти", "not_started")}
    with engine.connect() as c:
        c.connection.driver_connection.create_function("now", 0, lambda: "now")
        c.execute(sa.text("CREATE TABLE nexus_lists (id int, list_type text, category text, status text, updated_at text)"))
        for n, (kind, cat, status) in rows.items():
            c.execute(sa.text("INSERT INTO nexus_lists VALUES (:i, :k, :c, :s, '')"), {"i": n, "k": kind, "c": cat, "s": status})
        monkeypatch.setattr(move.op, "execute", lambda q: c.execute(sa.text(q)), raising=False)
        states = lambda: dict(tuple(r) for r in c.execute(sa.text("SELECT id, status FROM nexus_lists")))      # noqa: E731
        move.upgrade()
        assert states() == {1: "archived", 101: "not_started", 7: "not_started"}      # her change and a new row stay
        move.downgrade()
        assert set(states().values()) == {"not_started"}


def _migration():
    import importlib.util
    from pathlib import Path
    path = next((Path(__file__).parents[1] / "alembic/versions").glob("b3d5f7a9c1e6_*.py"))
    spec = importlib.util.spec_from_file_location("beauty_leaves_the_lists", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def test_the_agent_says_the_price_and_the_group_of_a_care_thing(fake, monkeypatch):
    monkeypatch.setattr(act.agent_repo, "add_write", AsyncMock())
    ctx = act.Ctx(OWNER, 1, 1, 1, "купить в косметичку крем 800", [], 3)
    ctx.categories = {"крем": categories.CARE}
    said = await act.add_to_list(ctx, {"list": "buy", "items": [{"name": "крем", "group": "косметичка", "price": 800}]})
    assert said == "<b>крем (800₽, косметичка)</b>\nв вишлист Ателье" and _open() == []
