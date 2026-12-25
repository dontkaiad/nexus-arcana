"""Memory never holds a secret, whatever the way in (#554). Every value here is invented."""
from unittest.mock import AsyncMock, MagicMock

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
        lambda: repo._update_fields_sync("1", fact=text),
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
