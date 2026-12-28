"""Memory never holds a secret, whatever the way in (#554). Every value here is invented."""
from unittest.mock import AsyncMock, MagicMock

import re
import time
import pytest

from core import memory_secrets as s

FAKE = "ghp_" + "a1B2" * 8          # built at run time: the shape of a token, not a token


@pytest.mark.parametrize("text, kind", [
    (f"токен гитхаба {FAKE}", s.TOKEN),
    ("бот: 1234567890:" + "AbC1" * 9, s.TOKEN),
    ("ключ " + "sk-" + "test0" * 5, s.TOKEN),
    ("запомни " + "Zx9q" * 9, s.TOKEN),
    ("-----BEGIN OPENSSH PRIVATE KEY-----", s.KEY),
    ("пароль от роутера: Tuchka2030", s.PASSWORD),
    ("пароль от почты Ryzhik2030!", s.PASSWORD),
    ("password = s3cr3t", s.PASSWORD),
    ("пин-код карты 4821", s.PASSWORD),
    ("коды восстановления: a1b2-c3d4 e5f6-g7h8", s.CODE),
    ("созвон https://zoom.example/j/1?pwd=abcDEF123", s.LINK),
    ("чат t.me/+AbCdEf123456", s.LINK),
    ("код от карты 4821", s.PASSWORD),
    ("код карты 4821", s.PASSWORD),
    ("логин kai пароль Aa12345", s.PASSWORD),
    ("пароль от wifi на даче: Tuchka2030", s.PASSWORD),
    ("пароль роутера TP-Link: Tuchka2030", s.PASSWORD),
    ("пароль (роутер): Tuchka2030", s.PASSWORD),
    ("пароль от почты Яндекс Tuchka2030", s.PASSWORD),
    ("пароль для входа в банк Tuchka2030", s.PASSWORD),
    ("пароль у роутера Tuchka2030", s.PASSWORD),
    ('password: "Tuchka2030"', s.PASSWORD),
    ("пароль: `Tuchka2030`", s.PASSWORD),
    ("пароль «Tuchka2030»", s.PASSWORD),
    ("password is Tuchka2030", s.PASSWORD),
    ("SECRET_KEY=abc123def456", s.TOKEN),
    ("резервные коды гугла: 1234 5678", s.CODE),
    ("секретный ключ " + "0a1b2c3d" * 4, s.TOKEN),
    ("postgres://admin:Tuchka2030@db.example/app", s.LINK),
    ("https://hooks.slack.com/services/T000/B000/" + "a1" * 12, s.LINK),
    ("пароль 12345678", s.PASSWORD),
    ("пароль от вайфая 87654321", s.PASSWORD),
    ("pass: Qwerty123", s.PASSWORD),
    ("пасс Tuchka2030", s.PASSWORD),
    ("пароль —\nTuchka2030", s.PASSWORD),
    ("пароль: qwerty", s.PASSWORD),
    ("Authorization: Bearer " + "ab12" * 6, s.TOKEN),
    ("Тучка: чип в сервисе учёта, пароль Tuchka2030", s.PASSWORD),
    ("токен теперь " + "gho_" + "a1B2" * 8, s.TOKEN),
])
def test_a_secret_is_named_and_not_repeated(text, kind):
    assert s.find(text) == kind
    assert text not in s.reply(kind)


@pytest.mark.parametrize("text", [
    "репозиторий публичный, pull request сливается локальным squash",
    "пароли лежат в менеджере паролей",
    "пароль: в менеджере паролей",
    "токены хранятся в .env на сервере, сверяться по .env.example",
    "секреты CI: настройки репозитория",
    "коммит 2efb886d0b8c3272eeb29e41ac246b9a78e727b2 с переездом",
    "https://github.com/example/repo/pull/621",
    "сайт https://example.org/docs/agents/deploy",
    "модель для разбора Haiku 5.5, лимит 8 долларов в месяц",
    "код домофона 1234",
    "спинка кресла 45 см",
    "Тучка не ест курицу",
    "код домофона 45К1234",
    "поменять пароль на iPhone15 и MacBook2023",
    "номер заказа 12345678",
    "https://shop.example/search?key=suncream&page=2",
    "https://example.org/p?code=SUMMER2025",
    "https://example.org/a?session=morning",
    "пароли: Bitwarden, синхронизация",
    "пароль храню: Bitwarden",
    "пароли меняю раз в месяц, сайт: example.org",
    "переменная TELEGRAM_BOT_TOKEN лежит в .env",
    "токен бота лежит в переменной TELEGRAM_BOT_TOKEN_V2",
    "пароль от почты лежит в Bitwarden2FA",
    "у модели max tokens: 8000",
    "token limit: 8000 в день",
    "пина колада в баре по 450",
    "pin на карте мира из 2024",
    "секретный ингредиент борща: свекла+уксус",
    "восстановление после операции: кодовый замок 2024",
    "https://github.com/example/repo/blob/main/docs/auth.md",
    "https://example.org/login",
    "https://habr.example/ru/post/reset-password-flow-guide/",
    "https://shop.example/item/550e8400-e29b-41d4-a716-446655440000",
    "https://youtu.be/x?list=PLrAXtmErZgOeiKm4sgNOknGvNjby9efdf",
])
def test_an_ordinary_fact_passes(text):
    assert s.find(text) is None


def test_the_repo_refuses_every_write(monkeypatch):
    from core.repos import pg_mcp_memory_repo as mcp_repo, pg_memory_repo as repo
    monkeypatch.setattr(repo, "get_engine", MagicMock(side_effect=AssertionError("reached the database")))
    monkeypatch.setattr(mcp_repo, "get_engine", MagicMock(side_effect=AssertionError("reached the database")))
    text = f"токен {FAKE}"
    for write in (
        lambda: repo._add_sync(text, "", "", "global", "", "manual", "u"),
        lambda: repo._upsert_sync(text, "k", "c", "global", "", "manual", "u"),
        lambda: repo._update_fields_sync("1", fact=text, user_id="u"),
        lambda: mcp_repo.write_fact(user_id="u", fact=text, key="k", category="c", related_to="", person_id=None,
                                    cat_id=None, cat_block=None, status="confirmed"),
        lambda: mcp_repo.propose_fact(user_id="u", fact=text, key="k", category="c", related_to="", person_id=None),
        lambda: mcp_repo.merge_write("u", 1, "old", text),
    ):
        with pytest.raises(s.SecretRefused):
            write()


@pytest.mark.asyncio
async def test_the_bot_and_the_app_refuse_before_the_model_and_the_log(monkeypatch, caplog):
    from core import memory
    parse = AsyncMock(side_effect=AssertionError("sent to the model"))
    monkeypatch.setattr(memory, "_parse_fact", parse)
    result = await memory.parse_and_store(f"запомни токен {FAKE}", "u", "☀️ Nexus")
    assert result["kind"] == "secret" and result["secret"] == s.TOKEN and result["fact"] == ""
    message = MagicMock()
    message.answer = AsyncMock()
    with caplog.at_level("DEBUG"):
        await memory.save_memory(message, f"запомни токен {FAKE}", "u", "☀️ Nexus")
    assert FAKE not in caplog.text
    assert FAKE not in message.answer.await_args.args[0]
    parse.assert_not_awaited()


@pytest.mark.asyncio
async def test_an_outside_agent_is_refused_without_the_value():
    from core import mcp_memory
    for call in (mcp_memory.remember("u", fact=f"токен {FAKE}", about="я"),
                 mcp_memory.propose("u", fact=f"токен {FAKE}")):
        with pytest.raises(mcp_memory.McpMemoryError) as refused:
            await call
        assert refused.value.status == 422 and refused.value.code == "secret" and FAKE not in str(refused.value.message)


def test_a_question_about_the_mood_is_not_about_settings():
    from core.query_parse import detect_topic
    assert "tools" not in detect_topic("какое у меня настроение зимой", ["какое", "настроение", "зимой"]).topics
    assert "tools" in detect_topic("как настроен репозиторий", ["настроен", "репозиторий"]).topics


@pytest.mark.asyncio
async def test_no_log_line_of_the_way_to_memory_carries_the_secret(caplog, monkeypatch):
    from core import classifier
    monkeypatch.setattr(classifier, "ask_claude", AsyncMock(side_effect=AssertionError("no model for «запомни»")))
    with caplog.at_level("DEBUG"):
        items = await classifier.classify(f"запомни токен {FAKE}")
        assert items[0]["type"] == "memory_save"
        message = MagicMock()
        message.answer = AsyncMock()
        monkeypatch.setattr("nexus.handlers.memory.handle_memory_save", AsyncMock())
        await classifier.process_item(items[0], f"запомни токен {FAKE}", message, {}, user_id="u")
    assert FAKE not in caplog.text


@pytest.mark.asyncio
async def test_a_card_write_is_refused_before_the_model(monkeypatch):
    from core import memory_write
    monkeypatch.setattr(memory_write, "decide", AsyncMock(side_effect=AssertionError("sent to the model")))
    with pytest.raises(s.SecretRefused):
        await memory_write.store("u", "Тучка: чип в сервисе, пароль Tuchka2030", AsyncMock(), kind="cat")


def test_a_detail_cannot_carry_a_secret_into_an_old_fact():
    from core.repos import pg_memory_proposals_repo as proposals
    with pytest.raises(s.SecretRefused):
        proposals.rewrite(MagicMock(), "u-test", MagicMock(), "чип в сервисе, пароль Tuchka2030")


def test_the_app_tells_a_refusal_instead_of_failing():
    from fastapi.testclient import TestClient

    from miniapp.backend.app import app

    async def refused():
        s.refuse(f"токен {FAKE}")

    app.add_api_route("/api/test-secret-refused", refused)
    app.router.routes.insert(0, app.router.routes.pop())      # before the catch-all of the pages
    try:
        answer = TestClient(app, raise_server_exceptions=False).get("/api/test-secret-refused")
    finally:
        app.router.routes = [r for r in app.router.routes if getattr(r, "path", "") != "/api/test-secret-refused"]
    assert answer.status_code == 422 and FAKE not in answer.text and s.TOKEN in answer.json()["detail"]


@pytest.mark.asyncio
async def test_the_error_log_and_the_group_of_logs_never_get_a_secret(caplog, monkeypatch):
    from core import bot_notify, error_log
    group = AsyncMock()
    monkeypatch.setattr(bot_notify, "notify_log_group", group)
    with caplog.at_level("DEBUG"):
        await error_log.log_error(f"токен гитхаба {FAKE}", "parse", claude_response=f"мусор {FAKE}", context=FAKE)
    assert FAKE not in caplog.text and FAKE not in str(group.await_args)


# Speed: a long message must not hold the process. Every word a pattern starts from, with what may stand between, 20 000 long.
_WORDS = ["aB", "a", "1", "SECRET", "TOKEN", "API_KEY", "пароль", "пасс", "password", "pwd", "pass", "pin", "пин", "cvv",
          "токен", "secret", "ключ api", "код карты", "код от", "резервн", "секретн", "recovery code", "Bearer", "eyJ", "sk-",
          "http://", "https://a?key=", "x://", "t.me/", "-----BEGIN ", "12345678:"]
_BETWEEN = ["", " ", "!", "=", ":", "-", ".", "_", "(", '"', "\n", "?"]


# The limit follows the machine: a shared CI runner is several times slower than a laptop. A text is slow when it costs more
# than BUDGET and more than SLOWNESS reference runs of the same regex engine, measured at that very moment (#654). The
# worst text today costs about two reference runs; a pattern that turned quadratic costs more than a hundred.
BUDGET, SLOWNESS = 0.05, 8
_REFERENCE_TEXT, _REFERENCE = "слово word " * 20000, re.compile(r"\d=")


def _cpu(work) -> float:
    started = time.process_time()            # processor time: other tests on the machine are not our slowness
    work()
    return time.process_time() - started


def _reference() -> float:
    return min(_cpu(lambda: [_REFERENCE.search(_REFERENCE_TEXT) for _ in range(10)]) for _ in range(3))


def _too_slow(text: str) -> bool:
    limit = BUDGET
    for attempt in range(3):                 # the best of three
        spent = _cpu(lambda: s.find(text))
        if spent < limit:
            return False
        if attempt == 0:
            limit = max(BUDGET, SLOWNESS * _reference())
            if spent < limit:
                return False
    return True


@pytest.mark.parametrize("text", ["aB" * 10000, "пароль" + " " * 20000, "SECRET" * 3000 + " " * 2000])
def test_the_three_long_texts_are_read_at_once(text):
    assert not _too_slow(text)


def test_no_long_text_is_slow():
    slow = []
    for word in _WORDS:
        for between in _BETWEEN:
            for unit, text in ((word + between, (word + between) * 20000), (word + between + "…", word + between * 20000),
                               # with a digit or a whole value nearby, so no shortcut of the rules hides their cost
                               (word + between + "1", (word + between + "1 ") * 20000),
                               (word + between + "value", (word + between + "Aa123456 хранит ") * 20000)):
                if _too_slow(text[:20000]):
                    slow.append(unit)
    assert slow == []


def test_a_pattern_that_turns_quadratic_is_still_caught(monkeypatch):
    monkeypatch.setattr(s, "_RANDOM", re.compile(r"[a-z]+\d"))        # starts anew at every letter of a long word
    assert _too_slow("a" * 20000)


def test_a_long_text_is_read_to_its_end():
    assert s.find("слово " * 4000 + "пароль Aa12345") == s.PASSWORD
