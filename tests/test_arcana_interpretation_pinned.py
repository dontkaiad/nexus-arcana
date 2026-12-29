"""What goes to the model for a card interpretation, what is written and what is answered, as it is today.

The kept file (tests/arcana_interpretation_kept.json) was written from the code before the move into arcana/deeds and is
not rewritten by the move. A deliberate change of behaviour rewrites it: ARCANA_PIN_UPDATE=1. Invented names only."""
import json
import os
from contextlib import ExitStack
from datetime import timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from arcana.handlers import sessions as handlers
from arcana.repos.sessions_repo import PrevSessionSnippet, SessionsRepo, TripletEntry

KEPT = Path(__file__).parent / "arcana_interpretation_kept.json"
TZ = timezone(timedelta(hours=3))
OWNER = "u-pin-interp"


def _plain(value):
    """What can be kept: keyboards as their buttons, objects as their fields."""
    if isinstance(value, dict):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    if hasattr(value, "inline_keyboard"):
        return [[[b.text, b.callback_data.split(":")[0]] for b in row] for row in value.inline_keyboard]
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return type(value).__name__


class _World:
    """Everything outside the code under the move, each call written down."""

    def __init__(self, answers: list):
        self.events, self.answers = [], list(answers)

    def note(self, what, args=(), kwargs=None):
        self.events.append([what, _plain(list(args)), _plain(kwargs or {})])

    def fake(self, what, result=None):
        async def call(*args, **kwargs):
            self.note(what, args, kwargs)
            return result
        return call

    async def model(self, prompt, **kwargs):
        self.note("model", [prompt], kwargs)
        return self.answers.pop(0)

    async def vision(self, prompt, image, **kwargs):
        self.note("vision", [prompt], kwargs)
        return self.answers.pop(0)

    def message(self):
        message = MagicMock()
        message.from_user.id = 7001
        message.chat.id = 7001
        message.text = "расклад для Тестаны"
        message.caption = None
        message.photo = None
        message.reply_to_message = None

        async def answer(*args, **kwargs):
            self.note("answer", args, kwargs)
            return MagicMock(chat=MagicMock(id=7001), message_id=1)
        message.answer = answer
        return message

    def patches(self):
        save = handlers.sessions_gate.Saved(handlers.sessions_gate.SAVED, "41", 5)
        prev = [PrevSessionSnippet(date="2026-01-02", question="прошлый вопрос", cards="The Fool",
                                   interpretation_excerpt="прошлый итог")]
        out = [
            patch.object(handlers, "ask_claude", self.model),
            patch.object(handlers, "ask_claude_vision", self.vision),
            patch.object(handlers, "log_error", self.fake("log_error")),
            patch.object(handlers, "_now_iso", lambda tz, at=None: "2026-01-03T12:00:00+03:00"),
            patch.object(handlers, "get_user_tz", AsyncMock(return_value=3)),
            patch.object(handlers.sessions_gate, "save", self.fake("save", save)),
            patch.object(handlers.sessions_gate, "link_work", self.fake("link_work", ("9", False))),
            patch.object(handlers.sessions_gate, "batch", self.fake("batch", 6)),
            patch.object(SessionsRepo, "prev_for_client", self.fake("prev_for_client", prev)),
            patch.object(SessionsRepo, "session_group_exists", self.fake("group_exists", True)),
            patch.object(SessionsRepo, "group_subject_id", self.fake("group_subject_id", 3)),
            patch.object(SessionsRepo, "recent_areas_for_subject", self.fake("recent_areas", ["Отношения"])),
            patch.object(SessionsRepo, "get_mode_category_for_client", self.fake("mode_category", (None, None))),
            patch.object(SessionsRepo, "resolve_category_code", self.fake("category_code", 2)),
            patch.object(SessionsRepo, "set_session_summary", self.fake("set_session_summary")),
            patch.object(SessionsRepo, "clear_theme_summary", self.fake("clear_theme_summary")),
            patch.object(SessionsRepo, "clear_session_summary", self.fake("clear_session_summary")),
            patch.object(SessionsRepo, "update_interpretation", self.fake("update_interpretation")),
            patch.object(SessionsRepo, "update_cards", self.fake("update_cards")),
            patch("core.memory.get_memories_for_context", self.fake("memories", "заметка из памяти")),
            patch("core.repos.pg_client_links.person_context", lambda u, c: "сторона клиента"),
            patch("core.repos.pg_client_links.is_self_client", lambda u, c: False),
            patch("core.client_resolve.client_get_type", self.fake("client_type", "🤝 Платный")),
            patch("core.client_resolve.resolve_self_client", self.fake("self_client", "1")),
            patch("core.message_pages.save_message_page", self.fake("message_page")),
            patch("core.session_cache.cache_set", lambda *a: self.note("cache_set", a)),
            patch("core.session_cache.cache_delete", lambda *a: self.note("cache_delete", a)),
            patch("core.rag.search_triplets", lambda *a: [{"triplet_id": "3", "cards": "Маг", "interp_excerpt": "старый голос"}]),
            patch("core.rag.index_triplet", lambda *a: self.note("rag_index", a)),
            patch("core.rag.index_triplets_batch", lambda *a: self.note("rag_batch", a)),
        ]
        stack = ExitStack()
        for p in out:
            stack.enter_context(p)
        return stack


def _data(**more):
    return {"deck": "Уэйт", "cards": "Шут, Маг, Жрица", "bottom_card": "Башня", "question": "что дальше",
            "area": "Отношения", "spread_type": "Триплет", "amount": 0, "paid": 0, **more}


async def _single(world, **more):
    await handlers._finish_reading(world.message(), _data(**more), TZ, OWNER, "8", "Тестана",
                                   figurant_facts=["корабль — Тестана"])


async def _multi(world):
    items = [{"question": "первый", "cards": ["Шут", "Маг", "Жрица"], "bottom_card": "Башня", "area": None},
             {"question": "", "cards": "Туз Кубков", "interpretation": "тезис", "area": "Финансы"}]
    data = {"session_name": "Тема", "deck": "Уэйт", "triplets": items, "subject_name": ""}
    await handlers._handle_multi_session(world.message(), data, items, TZ, 3, OWNER, forced_client_id="8",
                                         forced_client_name="Тестана", figurant_facts=["корабль — Тестана"])


async def _photo(world):
    message = world.message()
    message.photo = [MagicMock(file_id="f")]
    message.bot.get_file = AsyncMock(return_value=MagicMock(file_path="p"))
    message.bot.download_file = AsyncMock(return_value=MagicMock(read=lambda: b"x"))
    await handlers.handle_tarot_photo(message, OWNER)


async def _quick(world):
    await handlers.handle_tarot_interpret(world.message(), "Шут, Маг")


async def _correct(world):
    entry = TripletEntry(**{**_ENTRY})
    await handlers._apply_triplet_correction(world.message(), "это не Маг, а Жрица", entry, OWNER)


_ENTRY = dict(id="41", question="что дальше", cards="The Fool, The Magician", interpretation="было", deck="Уэйт",
              session_name="Тема", client_id="8", bottom_card="The Tower", date="2026-01-02", user_id=OWNER)

PHOTO_JSON = json.dumps({"cards": [{"position": "1", "card": "Шут"}], "spread_type": "Триплет", "deck": "Уэйт",
                         "bottom_card": "Башня"}, ensure_ascii=False)

CASES = {
    "single": (lambda w: _single(w, session_category="сфера жизни"), ["<p>трактовка</p>", "коротко"]),
    "single_authored": (lambda w: _single(w, interpretation="мои тезисы", cards="Шут, Нетакой"),
                        ["<p>развёрнуто</p>", "коротко"]),
    "multi": (_multi, ['{"area": "Отношения"}', "<p>т1</p>", "кратко1", "<p>т2</p>", "кратко2", "общий вывод"]),
    "photo": (_photo, [PHOTO_JSON, "<p>по фото</p>", "коротко"]),
    "quick": (_quick, ["быстрая трактовка"]),
    "correct": (_correct, ['{"card_edit": true, "cards": "Шут, Жрица"}', "<p>новая</p>", "новое кратко"]),
}


@pytest.mark.parametrize("name", list(CASES))
@pytest.mark.asyncio
async def test_interpretation_is_as_kept(name):
    run, answers = CASES[name]
    world = _World(answers)
    with world.patches():
        await run(world)
    got = json.loads(json.dumps(world.events, ensure_ascii=False))
    assert not world.answers, "not every prepared answer of the model was asked for"
    kept = json.loads(KEPT.read_text(encoding="utf-8")) if KEPT.exists() else {}
    if os.environ.get("ARCANA_PIN_UPDATE"):
        kept[name] = got
        KEPT.write_text(json.dumps(kept, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    assert got == kept[name]
