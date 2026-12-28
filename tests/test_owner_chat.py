"""#633: what a bot sends on its own goes to one account of the owner; other people are left alone."""
import ast
import subprocess
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from core import owner_chat
from core.config import config

MAIN, WORK, OTHER, FRIEND = 700000001, 700000002, 700000003, 700000004
ACCOUNTS = {MAIN: "u-owner", WORK: "u-owner", OTHER: "u-other", FRIEND: "u-friend"}
ROOT = Path(__file__).resolve().parents[1]


def _setting(value, allowed=(MAIN, WORK, OTHER), accounts=ACCOUNTS):
    async def user_id(tg_id):
        return accounts.get(tg_id)
    return (patch.object(config, "owner_notify_tg_id", value), patch.object(config, "allowed_ids", list(allowed)),
            patch.object(owner_chat, "get_user_id", user_id))


async def _chats(ids, value=MAIN, **kw):
    a, b, c = _setting(value, **kw)
    with a, b, c:
        return await owner_chat.owner_chats(ids)


@pytest.mark.parametrize("given,expected", [
    ([MAIN, WORK], [MAIN]),
    ([WORK], [MAIN]),
    ([MAIN], [MAIN]),
    ([WORK, OTHER], [MAIN, OTHER]),          # another owner keeps their own chat
    ([FRIEND], [FRIEND]),
    ([], []),
    ([0, WORK], [MAIN]),
])
async def test_recipients(given, expected):
    assert await _chats(given) == expected


async def test_empty_setting_changes_nothing():
    assert await _chats([MAIN, WORK], value=0) == [MAIN, WORK]


async def test_a_setting_outside_the_list_changes_nothing():
    assert await _chats([MAIN, WORK], value=FRIEND) == [MAIN, WORK]


async def test_accounts_that_cannot_be_read_keep_both():
    a, b, _ = _setting(MAIN)
    with a, b, patch.object(owner_chat, "get_user_id", AsyncMock(side_effect=RuntimeError("down"))):
        assert await owner_chat.owner_chats([MAIN, WORK]) == [MAIN, WORK]


async def test_a_reminder_rings_once_in_the_chosen_chat():
    from core import follow_up
    sent = []

    class Bot:
        async def send_message(self, chat_id, text, **kw):
            sent.append(chat_id)

    class Flow:
        bot = Bot()

    a, b, c = _setting(MAIN)
    card = {"card_id": "x", "entries": [{"id": "1", "title": "полить цветок", "state": "open", "head": "🔔",
                                          "line": "", "ask": "", "recurring": False}]}
    with a, b, c:
        await follow_up._send(Flow(), [WORK, MAIN], card)
    assert sent == [MAIN] and list(card["chats"]) == [str(MAIN)]


async def test_a_message_of_the_backend_goes_to_the_chosen_chat():
    from core import bot_notify
    posted = []

    class Client:
        def __init__(self, **kw): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def post(self, url, json):
            posted.append(json["chat_id"])
            return type("R", (), {"status_code": 200})()

    a, b, c = _setting(MAIN)
    with a, b, c, patch.object(bot_notify.httpx, "AsyncClient", Client), \
            patch.object(bot_notify, "_token_for", lambda bot: "t"):
        for bot in ("nexus", "arcana", "zarya"):
            await bot_notify.notify_user(WORK, "x", bot=bot)
        await bot_notify.notify_user(FRIEND, "x", bot="zarya")
    assert posted == [MAIN, MAIN, MAIN, FRIEND]


# ── guard: nothing new writes to the owner past owner_chats ──────────────────

SENDS = {"send_message", "send_photo", "send_document", "send_voice", "send_media_group", "send_animation",
         "send_video", "send_audio", "send_sticker", "copy_message", "forward_message"}
# Functions that send and need no rule: they answer the chat that wrote, or write to another person.
ELSEWHERE = {
    ("core/faces/__init__.py", "show"): "a sticker under an answer, in the chat that wrote or pressed",
    ("nexus/agent/live.py", "sweep"): "tells the chat of a thought that it was left unsorted",
    ("core/booking/owner_cancel.py", "notify_friend"): "a friend whose booking the owner cancelled",
    ("zarya/handlers.py", "on_membership_changed"): "answers the group Zarya was added to",
}
# Functions that send what their caller addressed: the caller takes the recipients from owner_chats.
CARRIERS = {("zarya/handlers.py", "_dm"), ("zarya/scheduler.py", "_send")}


def _sources():
    out = subprocess.run(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard", "*.py"],
                         cwd=ROOT, capture_output=True, check=True, text=True).stdout
    return [p for p in out.split("\0") if p and not p.startswith(("tests/", "evals/")) and (ROOT / p).exists()]


def _calls(node):
    return {n.func.attr if isinstance(n.func, ast.Attribute) else getattr(n.func, "id", "")
            for n in ast.walk(node) if isinstance(n, ast.Call)}


def _functions(tree):
    """Top-level functions and methods, each with everything nested in it."""
    for node in tree.body:
        for inner in (node.body if isinstance(node, ast.ClassDef) else [node]):
            if isinstance(inner, (ast.FunctionDef, ast.AsyncFunctionDef)):
                yield inner


def test_every_sender_goes_through_the_rule():
    bad = []
    for path in _sources():
        tree = ast.parse((ROOT / path).read_text(encoding="utf-8"))
        covered = 0
        for fn in _functions(tree):
            calls = _calls(fn)
            covered += sum(1 for n in ast.walk(fn) if isinstance(n, ast.Call)
                           and isinstance(n.func, ast.Attribute) and n.func.attr in SENDS)
            if calls & SENDS and not calls & {"owner_chat", "owner_chats"} \
                    and (path, fn.name) not in ELSEWHERE and (path, fn.name) not in CARRIERS:
                bad.append(f"{path}::{fn.name}")
        total = sum(1 for n in ast.walk(tree) if isinstance(n, ast.Call)
                    and isinstance(n.func, ast.Attribute) and n.func.attr in SENDS)
        if total != covered:
            bad.append(f"{path}: a send outside a function")
    assert not bad, "take the recipients from core.owner_chat: " + ", ".join(bad)


def test_owner_messages_of_the_carriers_go_through_the_rule():
    """`_dm`, `_send` and `notify_user` called in a loop over the accounts: the loop must be over owner_chats."""
    bad = []
    for path in _sources():
        for node in ast.walk(ast.parse((ROOT / path).read_text(encoding="utf-8"))):
            if not isinstance(node, (ast.For, ast.AsyncFor)):
                continue
            loop = ast.unparse(node.iter)
            body = set().union(*(_calls(s) for s in node.body))
            if "allowed_ids" in loop and "owner_chats" not in loop and body & (SENDS | {"notify_user", "_dm", "_send", "_zarya_dm"}):
                bad.append(f"{path}:{node.lineno}")
    assert not bad, "loop over owner_chats(config.allowed_ids): " + ", ".join(bad)


def test_only_one_module_talks_to_the_bot_api():
    allowed = {"core/bot_notify.py"}
    found = {p for p in _sources() if "/sendMessage\"" in (ROOT / p).read_text(encoding="utf-8")}
    assert found <= allowed, found - allowed
