"""tests/test_atelier_ops.py — алерты и старт-пинг дашборда Atelier. Сеть подменена, данные вымышленные."""
from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from core import bot_notify, ops_alert
from core.config import config
from miniapp.backend import atelier_ops, atelier_page

SECRET = "личный-текст-из-запроса"


@pytest.fixture(autouse=True)
def _fresh_debounce():
    atelier_ops._last_alert.clear()
    yield
    atelier_ops._last_alert.clear()


@pytest.fixture
def front(tmp_path):
    """The built page as a real file: a test deletes or restores it. Independent of a local frontend build."""
    page = tmp_path / "atelier.html"
    page.write_text("<!doctype html>", encoding="utf-8")
    with patch.object(atelier_page, "ATELIER_PAGE", page):
        yield page


def _app() -> FastAPI:
    app = FastAPI()
    app.add_middleware(atelier_ops.AtelierErrorAlerts)

    @app.get("/api/obraz/boom/{name}")
    async def boom(name: str, q: str = ""):
        raise RuntimeError(f"{name} {q}")

    @app.get("/api/obraz/gateway")
    async def gateway():
        raise HTTPException(status_code=502, detail="x")

    @app.get("/api/obraz/missing")
    async def missing():
        raise HTTPException(status_code=404, detail="x")

    @app.get("/api/other/boom")
    async def other():
        raise RuntimeError("other")

    return app


@pytest.fixture
def sent():
    with patch.object(atelier_ops, "notify_atelier_log", AsyncMock(return_value=True)) as mock:
        yield mock


def _client() -> TestClient:
    return TestClient(_app(), raise_server_exceptions=False)


def test_unhandled_exception_alerts_without_request_data(sent):
    assert _client().get(f"/api/obraz/boom/{SECRET}", params={"q": SECRET}).status_code == 500
    sent.assert_called_once()
    text = sent.call_args.args[0]
    assert "atelier" in text and "GET /api/obraz/boom/{name} · RuntimeError" in text
    assert "test_atelier_ops.py:" in text and " boom" in text
    assert SECRET not in text


def test_5xx_response_alerts_and_4xx_does_not(sent):
    client = _client()
    assert client.get("/api/obraz/missing").status_code == 404
    sent.assert_not_called()
    assert client.get("/api/obraz/gateway").status_code == 502
    assert "HTTP 502" in sent.call_args.args[0]


def test_other_paths_are_not_ours(sent):
    assert _client().get("/api/other/boom").status_code == 500
    sent.assert_not_called()


def test_debounce_five_minutes_per_route_and_error(sent):
    client = _client()
    clock = [1.0]                                    # свежие часы: первый алерт обязан пройти
    with patch.object(atelier_ops.time, "monotonic", lambda: clock[0]):
        client.get("/api/obraz/boom/a")
        client.get("/api/obraz/boom/b")              # тот же роут и класс → тишина
        client.get("/api/obraz/gateway")             # другой роут → свой алерт
        assert sent.call_count == 2
        clock[0] += atelier_ops.DEBOUNCE_SECONDS + 1
        client.get("/api/obraz/boom/a")
    assert sent.call_count == 3


def test_broken_alert_does_not_break_the_response():
    with patch.object(atelier_ops, "_spawn", side_effect=RuntimeError("no loop")), \
         patch.object(atelier_ops, "notify_atelier_log", AsyncMock()):
        assert _client().get("/api/obraz/gateway").status_code == 502


def test_middleware_is_installed_in_the_real_app():
    from miniapp.backend.app import app
    assert any(m.cls is atelier_ops.AtelierErrorAlerts for m in app.user_middleware)


@pytest.mark.asyncio
@pytest.mark.parametrize("value", ["", "  ", "not-a-number"])
async def test_route_without_topic_is_a_noop_with_warning(value, caplog):
    with patch.object(config, "log_thread_atelier", value), \
         patch.object(bot_notify, "_send_log", AsyncMock()) as send:
        assert await bot_notify.notify_atelier_log("x") is False
    send.assert_not_called()
    assert "TG_LOG_THREAD_ATELIER" in caplog.text


@pytest.mark.asyncio
async def test_route_sends_into_the_atelier_topic():
    with patch.object(config, "log_thread_atelier", "42"), \
         patch.object(bot_notify, "_send_log", AsyncMock(return_value=1)) as send:
        assert await bot_notify.notify_atelier_log("x") is True
        assert ops_alert.thread_for("atelier") == "42"
    assert send.call_args.args[:2] == ("x", "42")


@pytest.mark.asyncio
async def test_ready_ping_once_per_commit(tmp_path, front):
    marker = tmp_path / "data" / "sha"
    with patch.object(atelier_ops, "notify_atelier_log", AsyncMock(return_value=True)) as send:
        with patch.object(atelier_ops, "git_sha", lambda: "aaa1111"):
            assert await atelier_ops.ping_ready(marker) is True
            assert await atelier_ops.ping_ready(marker) is False          # перезапуск того же образа
        with patch.object(atelier_ops, "git_sha", lambda: "bbb2222"):
            assert await atelier_ops.ping_ready(marker) is True
        with patch.object(atelier_ops, "git_sha", lambda: "unknown"):
            assert await atelier_ops.ping_ready(marker) is False          # локальный запуск
    assert send.call_count == 2
    assert send.call_args_list[0].args[0].startswith("✅ <b>👗 atelier</b> deployed\n")


@pytest.mark.asyncio
async def test_ready_ping_is_retried_if_not_delivered(tmp_path, front):
    marker = tmp_path / "sha"
    with patch.object(atelier_ops, "git_sha", lambda: "aaa1111"), \
         patch.object(atelier_ops, "notify_atelier_log", AsyncMock(return_value=False)):
        assert await atelier_ops.ping_ready(marker) is False
    assert not marker.exists()


@pytest.mark.asyncio
async def test_unbuilt_front_is_a_red_alert_not_a_ready_ping(tmp_path, front):
    front.unlink()
    marker = tmp_path / "sha"
    with patch.object(atelier_ops, "git_sha", lambda: "aaa1111"), \
         patch.object(atelier_ops, "notify_atelier_log", AsyncMock(return_value=True)) as send:
        assert await atelier_ops.ping_ready(marker) is True
        assert await atelier_ops.ping_ready(marker) is False              # перезапуск того же образа не спамит
    message = send.call_args.args[0]
    assert send.call_count == 1
    assert "🔴" in message and "atelier" in message and "фронт не собран" in message and "aaa1111" in message
    assert "✅" not in message and "deployed" not in message
    assert not send.call_args.kwargs.get("silent")                        # красный алерт остаётся со звуком


@pytest.mark.asyncio
async def test_same_commit_rebuilt_is_reported_again(tmp_path, front):
    marker = tmp_path / "sha"
    sent = []
    with patch.object(atelier_ops, "git_sha", lambda: "aaa1111"), \
         patch.object(atelier_ops, "notify_atelier_log", AsyncMock(side_effect=lambda text, **_: sent.append(text) or True)):
        await atelier_ops.ping_ready(marker)                              # собран
        front.unlink()
        await atelier_ops.ping_ready(marker)                              # тот же коммит, фронт пропал
        front.write_text("<!doctype html>", encoding="utf-8")
        await atelier_ops.ping_ready(marker)                              # и вернулся
    assert ["✅" in text for text in sent] == [True, False, True]


@pytest.mark.asyncio
async def test_undelivered_red_alert_is_retried(tmp_path, front):
    front.unlink()
    marker = tmp_path / "sha"
    with patch.object(atelier_ops, "git_sha", lambda: "aaa1111"), \
         patch.object(atelier_ops, "notify_atelier_log", AsyncMock(return_value=False)):
        assert await atelier_ops.ping_ready(marker) is False
    assert not marker.exists()


async def _ready_message(tmp_path, monkeypatch, subject) -> str:
    if subject is None:
        monkeypatch.delenv("GIT_SUBJECT", raising=False)
    else:
        monkeypatch.setenv("GIT_SUBJECT", subject)
    monkeypatch.setenv("GIT_SHA", "abc1234")
    with patch.object(atelier_ops, "notify_atelier_log", AsyncMock(return_value=True)) as send:
        assert await atelier_ops.ping_ready(tmp_path / "sha") is True
    assert send.call_args.kwargs == {"silent": True}
    return send.call_args.args[0]


@pytest.mark.asyncio
async def test_ready_message_matches_deploy_ok_layout(tmp_path, front, monkeypatch):
    text = await _ready_message(tmp_path, monkeypatch, "feat(obraz): new shelf")
    assert text == "✅ <b>👗 atelier</b> deployed\nfeat(obraz): new shelf\n<code>abc1234</code>"


@pytest.mark.asyncio
@pytest.mark.parametrize("subject", [None, "", "   "])
async def test_ready_message_without_subject_has_no_empty_line(tmp_path, front, monkeypatch, subject):
    text = await _ready_message(tmp_path, monkeypatch, subject)
    assert text == "✅ <b>👗 atelier</b> deployed\n<code>abc1234</code>"


@pytest.mark.asyncio
async def test_ready_message_escapes_the_subject(tmp_path, front, monkeypatch):
    text = await _ready_message(tmp_path, monkeypatch, 'fix: <b> & "quotes" > $HOME')
    assert text.split("\n")[1] == 'fix: &lt;b&gt; &amp; "quotes" &gt; $HOME'


def test_long_subject_is_cut_like_ops_notify_without_half_an_entity():
    limit = ops_alert.DEPLOY_TITLE_MAX
    assert ops_alert.format_deploy_ok("atelier", "x" * limit, "abc1234").split("\n")[1] == "x" * limit
    cut = ops_alert.format_deploy_ok("atelier", "x" * (limit - 2) + "&&&", "abc1234").split("\n")[1]
    assert cut == "x" * (limit - 2) + "…"


@pytest.mark.asyncio
@pytest.mark.parametrize("silent", [True, False])
async def test_silent_reaches_the_sender(silent):
    with patch.object(config, "log_thread_atelier", "42"), \
         patch.object(bot_notify, "_send_log", AsyncMock(return_value=1)) as send:
        await bot_notify.notify_atelier_log("x", silent=silent)
    assert send.call_args.kwargs["silent"] is silent


def test_deploy_passes_the_subject_into_the_image():
    root = Path(__file__).resolve().parents[1]
    script = (root / "scripts" / "deploy.sh").read_text(encoding="utf-8")
    assert "GIT_SUBJECT=$(git log -1 --format=%s)" in script and '--build-arg GIT_SUBJECT="$GIT_SUBJECT"' in script
    dockerfile = (root / "Dockerfile").read_text(encoding="utf-8")
    assert 'ARG GIT_SUBJECT=\nENV GIT_SUBJECT="${GIT_SUBJECT}"' in dockerfile
    assert (root / "docker-compose.yml").read_text(encoding="utf-8").count("GIT_SUBJECT: ${GIT_SUBJECT:-}") == 2
