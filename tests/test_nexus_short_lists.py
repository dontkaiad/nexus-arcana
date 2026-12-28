"""#693, second part: lists, purchases, inventory and money answer with one record card."""
from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from freezegun import freeze_time

import nexus.handlers.finance  # noqa: F401 — first: it imports its parts
import nexus.handlers.lists as lists
from core import classifier
from core.record_card import Aside
from core.repos.lists_repo import pending_del, pending_get, pending_set

UID = 700000071


@pytest.fixture(autouse=True)
def _kv(tmp_path):
    import core.pending_kv as kv
    with patch.object(kv, "_DB_PATH", str(tmp_path / "pk.db")):
        yield
    pending_del(UID)


def _msg(text: str = ""):
    msg = AsyncMock()
    msg.from_user = MagicMock(id=UID)
    msg.text = text
    return msg


def _query(data: str):
    q = AsyncMock()
    q.data = data
    q.from_user = MagicMock(id=UID)
    q.message = AsyncMock()
    q.message.message_id = 40
    return q


def _buy_patches(items, created, existing=()):
    return (patch("core.lists_parser.parse_buy_text", AsyncMock(return_value=items)),
            patch.object(lists, "parse_buy_text", AsyncMock(return_value=items)),
            patch.object(lists._repo, "get", AsyncMock(return_value=list(existing))),
            patch.object(lists._repo, "add", AsyncMock(return_value=created)),
            patch.object(lists, "react", AsyncMock()))


async def test_a_purchase_is_one_card_with_undo():
    items = [{"name": "корм", "category": "🐾 Коты", "quantity": 2, "price_plan": 500}]
    a, b, c, d, e = _buy_patches(items, [{"id": "11", "name": "корм", "category": "🐾 Коты"}])
    msg = _msg("купить корм 2 за 500")
    with a, b, c, d, e:
        await lists.handle_list_buy(msg, {"text": msg.text}, user_id="u1")
    msg.answer.assert_awaited_once()
    assert msg.answer.await_args.args[0] == "<b>корм × 2</b>\nв покупки · Коты · план 500₽"
    kb = msg.answer.await_args.kwargs["reply_markup"].inline_keyboard
    assert [b.callback_data for row in kb for b in row] == ["lu:11"]


async def test_undo_takes_back_only_the_owners_record():
    lists._buttons(UID, ["11", "12"], "u1")
    with patch.object(lists._repo, "archive", AsyncMock()) as archive:
        stranger = _query("lu:11")
        await lists.on_record_button(stranger, user_id="u2")
        archive.assert_not_awaited()
        assert "Не нашёл" in stranger.answer.await_args.args[0]
        own = _query("lu:11")
        await lists.on_record_button(own, user_id="u1")
    archive.assert_awaited_once_with(["11", "12"], "u1")
    own.message.edit_text.assert_awaited_once_with("Убрал.")


async def test_the_price_question_takes_the_place_of_the_list_and_the_record_takes_its_place():
    pending_set(UID, {"action": "list_select", "selected": ["1"], "list_type": None, "user_id": "u1"})
    item = {"id": "1", "name": "корм", "type": "🛒 Покупки", "category": "🐾 Коты", "status": "Not started"}
    q = _query("lt_checkout")
    with patch.object(lists, "_fetch_all_display_items", AsyncMock(return_value=[item])):
        await lists.on_checkout(q, user_id="u1")
    q.message.answer.assert_not_awaited()
    assert "Сколько" in q.message.edit_text.await_args.args[0] and pending_get(UID)["ask_id"] == 40

    msg = _msg("500 картой")
    question = AsyncMock()
    msg.model_copy = MagicMock(return_value=question)

    async def limit(category, message, user_id="", amount=0, **kw):
        await message.answer("⚠️ Коты: 90% лимита")

    with patch.object(lists, "_haiku_parse", AsyncMock(return_value={"total": 500, "source": "💳 Карта", "breakdown": []})), \
         patch.object(lists._repo, "record_purchase", AsyncMock(return_value=("9", "🐾 Коты"))), \
         patch.object(lists._repo, "mark_done", autospec=True), \
         patch("nexus.handlers.finance._check_budget_limit", limit), \
         patch.object(lists, "react", AsyncMock()):
        assert await lists.handle_list_pending(msg, user_id="u1")
    msg.model_copy.assert_called_once_with(update={"message_id": 40})
    msg.answer.assert_not_awaited()
    card = question.edit_text.await_args.args[0]
    assert card.startswith("<b>корм</b>\n−500₽ · Коты · ") and card.endswith("\n⚠️ Коты: 90% лимита")


async def test_a_remark_goes_under_the_card_and_a_question_with_buttons_stays():
    msg = _msg()
    aside = Aside(msg)
    await aside.answer("заметка", parse_mode="HTML")
    await aside.answer("куда деть доход?", reply_markup=object())
    assert aside.under("<b>x</b>") == "<b>x</b>\nзаметка"
    msg.answer.assert_awaited_once()


async def test_money_crosses_off_only_what_it_named_and_asks_nothing():
    matches = [{"id": "1", "name": "корм"}, {"id": "2", "name": "ко"}]
    msg = _msg()
    with patch("core.list_manager.find_matching_items", AsyncMock(return_value=matches)), \
         patch.object(lists._repo.__class__, "mark_item_done", AsyncMock()) as done, \
         patch("nexus.handlers.finance._check_budget_limit", AsyncMock()):
        under, gone = await classifier.finance_post_save("expense", "🐾 Коты", "корм для кота", 500, msg, "u1")
    assert under == ["вычеркнул из покупок: корм"] and gone == ["1"]
    done.assert_awaited_once_with("1", "u1")
    msg.answer.assert_not_awaited()


@pytest.mark.parametrize("data", ["list_remind_1", "list_to_inv_no", "list_skip_expiry", "list_complete_task_1",
                                  "list_keep_task", "lt_remain_keep"])
async def test_a_button_of_a_removed_dialog_is_answered(data):
    assert data.startswith(lists._GONE)
    q = _query(data)
    await lists.on_gone_button(q)
    q.answer.assert_awaited_once()
    q.message.edit_reply_markup.assert_awaited_once()


async def test_the_expense_card_carries_what_it_crossed_off():
    msg = _msg()
    with patch("core.list_manager.find_matching_items", AsyncMock(return_value=[{"id": "1", "name": "корм"}])), \
         patch.object(lists._repo.__class__, "mark_item_done", AsyncMock()), \
         patch("nexus.handlers.finance._check_budget_limit", AsyncMock()), \
         patch("core.repos.finance_repo._repo.add", AsyncMock(return_value="9")), \
         patch("nexus.handlers.tasks._get_user_tz", AsyncMock(return_value=3)):
        card = await classifier.process_item(
            {"type": "expense", "amount": 500, "title": "корм", "category": "🐾 Коты", "source": "💳 Карта",
             "confidence": "high"}, "корм 500", msg, {}, user_id="u1")
    assert card == "<b>корм</b>\n−500₽ · Коты · Карта\nвычеркнул из покупок: корм" and card.crossed == ["1"]


async def test_put_back_returns_only_the_owners_purchase():
    kb = lists.restore_kb(UID, ["1", "2"], "u1")
    assert [(b.text, b.callback_data) for b in kb.inline_keyboard[0]] == [("↩️ Вернуть в покупки", "lr:1")]
    assert lists.restore_kb(UID, [], "u1") is None
    with patch.object(lists._repo, "reopen_item", AsyncMock()) as reopen:
        stranger = _query("lr:1")
        await lists.on_restore_crossed(stranger, user_id="u2")
        reopen.assert_not_awaited()
        assert "Не нашёл" in stranger.answer.await_args.args[0]
        own = _query("lr:1")
        own.message.html_text = "<b>корм</b>\nвычеркнул из покупок: корм"
        await lists.on_restore_crossed(own, user_id="u1")
    assert [c.args[0] for c in reopen.await_args_list] == ["1", "2"]
    own.message.edit_text.assert_awaited_once_with("<b>корм</b>\nвернул в покупки: корм", parse_mode="HTML")


async def test_an_unreadable_message_gets_one_line_without_the_models_answer():
    """The branch used to read a name that was gone, and every message that was not understood fell with NameError."""
    with patch.object(classifier, "log_error", AsyncMock()), \
         patch.object(classifier, "_classify_last_raw", '[{"type": "ta', create=True):
        reply = await classifier.process_item({"type": "parse_error"}, "абв", _msg(), {}, user_id="u1")
    assert reply == "Не понял. Напиши иначе, одной короткой фразой."


@pytest.mark.parametrize("tz,word", [(14, "сегодня"), (-11, "завтра")])
async def test_the_expiry_day_is_counted_in_the_owners_zone(tz, word):
    with freeze_time("2027-03-01 11:00:00"):
        msg = _msg("дома есть крем до 02.03.2027")
        with patch.object(lists, "_haiku_parse", AsyncMock(return_value={"items": [{"name": "крем", "expires": "2027-03-02"}]})), \
             patch.object(lists._repo, "add", AsyncMock(return_value=[{"id": "5", "name": "крем", "category": ""}])), \
             patch.object(lists, "get_user_tz", AsyncMock(return_value=tz)), patch.object(lists, "react", AsyncMock()):
            await lists.handle_list_inv_add(msg, {"text": msg.text}, user_id="u1")
    assert msg.answer.await_args.args[0].endswith(f"до {word}")


async def _done(parsed, result):
    msg = _msg("купила молоко")
    with patch.object(lists, "_haiku_parse", AsyncMock(return_value=parsed)), \
         patch.object(lists._repo, "check", AsyncMock(return_value=result)), \
         patch.object(lists._repo, "check_bulk", AsyncMock(return_value=result)), \
         patch.object(lists, "react", AsyncMock()):
        await lists.handle_list_done(msg, {"text": msg.text}, user_id="u1")
    msg.answer.assert_awaited_once()
    return msg.answer.await_args.args[0]


async def test_a_card_never_claims_what_was_not_written():
    nothing = {"checked": [], "finance_results": []}
    said = await _done({"type": "list_done_bulk", "total": 5000, "breakdown": []}, nothing)
    assert said.startswith("Не записал чек") and "<b>" not in said
    unlisted = {"checked": [{"id": None, "name": "молоко", "price": 0, "not_found": True}], "finance_results": []}
    said = await _done({"type": "list_done", "items": [{"name": "молоко"}]}, unlisted)
    assert said.startswith("Не записал: «молоко» нет в списке") and "<b>" not in said


@pytest.mark.parametrize("qty,shown", [("2", "крем × 2"), ("1,5", "крем × 1.5"), ("пара", "крем"), (None, "крем")])
def test_a_quantity_said_as_text_does_not_break_the_card(qty, shown):
    assert lists._named("крем", qty) == shown


async def test_the_checklist_confirmation_stays_over_the_expense():
    msg = _msg("500 картой")
    with patch.object(lists._repo, "record_purchase", AsyncMock(return_value=("9", "🐾 Коты"))), \
         patch.object(lists._repo, "mark_done", autospec=True), \
         patch("nexus.handlers.finance._check_budget_limit", AsyncMock()):
        await lists._finalize_checkout(msg, {"🐾 Коты": 500}, "💳 Карта", {"1": {"name": "корм"}},
                                       {"🐾 Коты": ["корм"]}, "u1", done="<b>паспорт</b>\nготово")
    assert msg.answer.await_args.args[0].startswith("<b>паспорт</b>\nготово\n\n<b>корм</b>\n−500₽")


async def test_a_record_is_told_when_the_next_item_needs_a_question():
    """One message with an expense and something unclear: the expense card, its remarks and «put back» are not lost."""
    from nexus import nexus_bot
    card = classifier.Card("<b>корм</b>\n−500₽\nвычеркнул из покупок: корм")
    card.crossed = ["1"]
    msg = _msg("корм 500, абв")
    msg.reply_to_message = None
    items = [{"type": "expense"}, {"type": "unknown"}]
    with patch.object(nexus_bot, "classify", AsyncMock(return_value=items)), \
         patch.object(nexus_bot, "process_item", AsyncMock(side_effect=[card, "unknown_clarify:абв"])), \
         patch("core.preprocess.normalize_text", AsyncMock(return_value=msg.text), create=True), \
         patch("nexus.handlers.utils.react", AsyncMock()), patch.object(nexus_bot, "react", AsyncMock(), create=True):
        await nexus_bot.process_text(msg, msg.text, user_id="u1", agent=False)
    said = [c.args[0] for c in msg.answer.await_args_list]
    assert said[0] == card and "Не понял" in said[1]
    assert msg.answer.await_args_list[0].kwargs["reply_markup"].inline_keyboard[0][0].callback_data == "lr:1"
