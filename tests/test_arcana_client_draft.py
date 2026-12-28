"""A draft of a client and its preview: checked, shown, never written (ADR-0083)."""
import pytest

from core.arcana_gate import clients

OWNER, OTHER = "u-draft", "u-draft-other"


@pytest.mark.asyncio
async def test_a_new_name_is_a_draft_and_nothing_is_written():
    drafted, shown = await clients.preview(OWNER, name="  Тестана  Черновая ", request="<вопрос>")
    assert drafted.outcome == "recorded" and drafted.fields["name"] == "Тестана Черновая" and not drafted.client_id
    assert "Новый клиент: <b>Тестана Черновая</b>" in shown and "&lt;вопрос&gt;" in shown
    assert await clients.find(OWNER, "Тестана Черновая") is None


@pytest.mark.asyncio
async def test_a_card_of_the_name_and_a_close_one():
    _, client_id, write_id = await clients.create(OWNER, name="Пробий Черновой")
    try:
        same, shown = await clients.preview(OWNER, name="пробий черновой")
        assert (same.outcome, same.client_id) == ("already", client_id) and "уже есть" in shown
        close, shown = await clients.preview(OWNER, name="Пробий")
        assert close.outcome == "recorded" and [c.id for c in close.similar] == [client_id]
        assert "Похожие уже есть: Пробий Черновой" in shown
        foreign, _ = await clients.preview(OTHER, name="Пробий Черновой")            # another owner's card is not seen
        assert foreign.outcome == "recorded" and not foreign.similar
    finally:
        await clients.undo(OWNER, write_id)


@pytest.mark.asyncio
async def test_no_owner_and_no_name():
    assert (await clients.preview("", name="Тестана"))[0].outcome == "no_owner"
    drafted, shown = await clients.preview(OWNER, name="не могу извлечь имя")
    assert drafted.outcome == "empty" and shown == ""
