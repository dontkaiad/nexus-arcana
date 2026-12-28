"""What a reading and a ritual write and say for a fixed answer of the model. Taken before the parsing moved into
arcana/deeds: the move must not change a letter."""
import json
from contextlib import ExitStack
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from arcana.handlers import rituals, sessions

OWNER = "u-pinned"


def _msg(text: str):
    m = MagicMock()
    m.from_user.id = 42
    m.chat.id = 1
    m.text = text
    m.photo = None
    m.answer = AsyncMock(return_value=MagicMock(message_id=5, chat=MagicMock(id=1)))
    return m


def _texts(m) -> list:
    return [c.args[0] for c in m.answer.await_args_list]


async def _reading(parsed: dict, text: str):
    saved = AsyncMock(return_value=sessions.sessions_gate.Saved("saved", "11", 3))

    async def model(prompt, system="", **kw):
        return json.dumps(parsed) if system.startswith(sessions.PARSE_SESSION_SYSTEM) else "<p>трактовка</p>"

    msg = _msg(text)
    with ExitStack() as st:
        for p in (
            patch.object(sessions, "ask_claude", side_effect=model),
            patch.object(sessions, "get_user_tz", AsyncMock(return_value=3)),
            patch.object(sessions, "_rag_voice_block", AsyncMock(return_value="")),
            patch.object(sessions, "_make_triplet_summary", AsyncMock(return_value="кратко")),
            patch.object(sessions, "_resolve_category", AsyncMock(return_value=(None, ""))),
            patch.object(sessions, "log_error", AsyncMock()),
            patch.object(sessions._repo, "prev_for_client", AsyncMock(return_value=[])),
            patch.object(sessions.sessions_gate, "save", saved),
            patch.object(sessions.sessions_gate, "link_work", AsyncMock(return_value=(None, False))),
            patch("core.memory.get_figurant_facts", AsyncMock(return_value=[])),
            patch("core.memory.get_memories_for_context", AsyncMock(return_value="")),
            patch("core.bot_notify.notify_log_group", AsyncMock()),
            patch("core.client_resolve.resolve_self_client", AsyncMock(return_value="1")),
            patch("core.client_resolve.client_get_type", AsyncMock(return_value="🤝 Платный")),
            patch("core.repos.pg_client_links.person_context", MagicMock(return_value="")),
            patch("core.message_pages.save_message_page", AsyncMock()),
            patch("arcana.handlers.new_client.known_or_ask", AsyncMock(return_value="7")),
        ):
            st.enter_context(p)
        await sessions.handle_add_session(msg, text, user_id=OWNER)
    fields = dict(saved.await_args.kwargs)
    fields.pop("date")
    return fields, _texts(msg)


async def _ritual(parsed: dict, text: str):
    saved = AsyncMock(return_value=rituals.rituals_gate.Saved("saved", MagicMock(id="21"), 4))
    msg = _msg(text)
    with ExitStack() as st:
        for p in (
            patch.object(rituals, "ask_claude", AsyncMock(return_value="```json\n" + json.dumps(parsed) + "\n```")),
            patch.object(rituals, "get_user_tz", AsyncMock(return_value=3)),
            patch.object(rituals, "log_error", AsyncMock()),
            patch.object(rituals._finance_repo, "add", AsyncMock()),
            patch.object(rituals.rituals_gate, "save", saved),
            patch.object(rituals.rituals_gate, "link_work", AsyncMock(return_value=("w", True))),
            patch("arcana.pending_tarot.get_pending", AsyncMock(return_value=None)),
            patch("core.client_resolve.client_get_type", AsyncMock(return_value="🤝 Платный")),
            patch("core.message_pages.save_message_page", AsyncMock()),
            patch("arcana.handlers.new_client.known_or_ask", AsyncMock(return_value="7")),
            patch("arcana.handlers.ritual_writeoff.propose_writeoff", AsyncMock()),
        ):
            st.enter_context(p)
        written = await rituals.handle_add_ritual(msg, text, OWNER)
    assert written is True
    fields = dict(saved.await_args.kwargs)
    fields.pop("date")
    day = [line for line in _texts(msg)[0].splitlines() if line.startswith("📅")]
    return fields, [t.replace(day[0], "📅 <день>") for t in _texts(msg)]


READING_WAITE = {
    "client_name": "Тестана", "spread_type": "триплет", "question": "что с проектом",
    "cards": ["шут", "королева мечей", "туз кубков"], "bottom_card": "маг", "area": "финансы",
    "deck": "уэйта", "amount": "500", "paid": 200, "payment_source": "Наличные", "interpretation": None,
}
READING_OWN = {
    "client_name": None, "spread_type": None, "question": None,
    "cards": "всадник, клевер, корабль", "bottom_card": None, "area": "отношение",
    "deck": "ленорман", "amount": None, "paid": None, "payment_source": None, "interpretation": None,
}
RITUAL = {
    "client_name": "Тестана", "subject_name": None, "name": "Чистка", "goal": "очищение", "place": "дома",
    "consumables": "свеча 1 шт", "consumables_cost": "50", "duration_min": 30, "offerings": "хлеб",
    "offerings_cost": 10, "forces": "вода", "structure": "свеча, слова", "notes": None,
    "amount": 900, "paid": 400, "payment_source": "карта", "needs_clarification": False,
}


async def current():
    return {
        "waite": await _reading(READING_WAITE, "расклад Тестане: шут, королева мечей, туз кубков, дно маг"),
        "own": await _reading(READING_OWN, "расклад себе: всадник, клевер, корабль"),
        "ritual": await _ritual(RITUAL, "сделала чистку Тестане"),
    }


EXPECTED = {'own': ({'amount': 0.0,
          'area': 'Общая ситуация',
          'bottom_card': None,
          'cards': 'Rider, Clover, Ship',
          'category_id': None,
          'client_id': '1',
          'deck': 'Ленорман',
          'interpretation': '<p>трактовка</p>',
          'paid': 0.0,
          'payment_source': None,
          'question': 'Общая ситуация',
          'session': None,
          'session_type': 'Личный',
          'title': 'Общая ситуация',
          'triplet_summary': 'кратко',
          'user_id': 'u-pinned'},
         ['<b>Общая ситуация</b>\n🃏 Ленорман\n🔮 Личный\n📍 всадник, клевер, корабль\n\nтрактовка',
          '💰 Как оплатил(а) клиент(а)?']),
 'ritual': ({'amount': 900.0,
             'client_id': '7',
             'consumables': 'свеча 1 шт',
             'consumables_cost': 50.0,
             'duration_min': 30.0,
             'forces': 'вода',
             'goal': 'очищение',
             'name': 'Чистка',
             'notes': None,
             'offerings': 'хлеб',
             'offerings_cost': 10.0,
             'paid': 400.0,
             'payment_source': '💳 Карта',
             'place': 'дома',
             'ritual_type': 'Клиентский',
             'structure': 'свеча, слова',
             'user_id': 'u-pinned'},
            ['🕯️ Ритуал записан!\n'
             '🔮 Чистка\n'
             '🌊 Очищение · 🏠 Дома\n'
             '📅 <день>\n'
             '👥 Клиентский · Тестана\n'
             '💰 900₽ · ⚠️ долг 500₽\n'
             '🔮 Работа заведена и закрыта\n'
             '\n'
             '<i>↩️ Реплай чтобы дополнить</i>\n'
             '\n'
             '💰 Как оплатил(а) Тестана?']),
 'waite': ({'amount': 500.0,
            'area': 'Финансы',
            'bottom_card': 'The Magician',
            'cards': 'The Fool, Queen of Swords, Ace of Cups',
            'category_id': None,
            'client_id': '7',
            'deck': 'Уэйт',
            'interpretation': '<p>трактовка</p><h3>🂠 The Magician · фон</h3><p>Скрытый фон расклада.</p>',
            'paid': 200.0,
            'payment_source': '💵 Наличные',
            'question': 'что с проектом',
            'session': None,
            'session_type': 'Клиентский',
            'title': 'что с проектом',
            'triplet_summary': 'кратко',
            'user_id': 'u-pinned'},
           ['<b>что с проектом</b>\n'
            '🃏 Уэйт\n'
            '👤 Тестана\n'
            '📍 The Fool, Queen of Swords, Ace of Cups\n'
            '🂠 The Magician\n'
            '\n'
            'трактовка\n'
            '\n'
            '<b>🂠 The Magician · фон</b>\n'
            'Скрытый фон расклада.',
            '💰 Как оплатил(а) Тестана?'])}


@pytest.mark.asyncio
async def test_nothing_changed_in_what_is_written_and_said():
    got = await current()
    for case in EXPECTED:
        assert got[case] == EXPECTED[case], case


@pytest.mark.asyncio
async def test_the_preview_shows_the_card_and_writes_nothing():
    from core.arcana_gate import rituals as ritual_door, sessions as reading_door
    with patch.object(sessions.sessions_gate, "save", AsyncMock()) as save, \
         patch.object(reading_door.draft.__globals__["_clients"], "find_by_id", AsyncMock(return_value=object())):
        drafted, shown = await reading_door.preview(OWNER, READING_WAITE, client_id="7", client_name="Тестана")
    assert drafted.outcome == reading_door.SAVED and drafted.fields["deck"] == "Уэйт" and drafted.fields["amount"] == 500.0
    assert shown.splitlines()[:3] == ["<b>что с проектом</b>", "🃏 Уэйт", "👤 Тестана"]
    with patch.object(ritual_door.draft.__globals__["_clients"], "find_by_id", AsyncMock(return_value=None)):
        refused, shown = await ritual_door.preview(OWNER, RITUAL, client_id="99", client_name="Тестана", day="2026-12-28")
    assert refused.outcome == ritual_door.NO_CLIENT and shown == ""
    save.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_session_of_several_questions_is_not_previewed_as_one():
    from core.arcana_gate import sessions as reading_door
    drafted, shown = await reading_door.preview(OWNER, {"triplets": [{"cards": ["шут"]}, {"cards": ["маг"]}]}, client_id="7")
    assert drafted.outcome == reading_door.SEVERAL and shown == ""
