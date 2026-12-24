"""Общие фикстуры для тестов."""
import pytest
from unittest.mock import AsyncMock, MagicMock, patch
from datetime import datetime, timezone
import os
import sys

# Генерация ответа по памяти (этап 4) в обычных тестах выключена: без сети и без реальных вызовов LLM.
# Тесты генерации включают её явно (monkeypatch.setenv) и мокают ask_claude.
os.environ.setdefault("MEMORY_GENERATE_ANSWER", "0")
os.environ.setdefault("LLM_USAGE_LOG", "0")          # журнал вызовов LLM в БД — не в обычных тестах

# Добавить корень проекта в path
_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)

# ── Изоляция прогона от рабочего .env и dev-базы ─────────────────────────────
# Тесты миграций делают downgrade/upgrade с коммитом (колонки пересоздаются пустыми), другие удаляют строки и таблицы.
# Поэтому .env не читается вовсе, а база берётся ТОЛЬКО из TEST_DATABASE_URL: локальная и с именем *_test.
import dotenv
from urllib.parse import urlsplit

_real_dotenv_values = dotenv.dotenv_values


def _dotenv_values_without_repo_env(dotenv_path=None, stream=None, **kwargs):
    if stream is None and (dotenv_path is None or os.path.abspath(dotenv_path) == os.path.join(_ROOT, ".env")):
        return {}
    return _real_dotenv_values(dotenv_path, stream, **kwargs)


dotenv.load_dotenv = lambda *args, **kwargs: False
dotenv.dotenv_values = _dotenv_values_without_repo_env

_NO_DB = "postgresql+psycopg2://test:test@127.0.0.1:1/no_database_test"      # порт 1: подключиться некуда
_db = os.environ.get("TEST_DATABASE_URL") or _NO_DB
if urlsplit(_db).hostname not in ("127.0.0.1", "localhost") or not urlsplit(_db).path.endswith("_test"):
    raise RuntimeError("TEST_DATABASE_URL: только локальная база с именем *_test (dev и прод называются иначе)")

# ── Параллельный прогон (pytest-xdist, #484) ─────────────────────────────────
# Каждый воркер работает в СВОЕЙ базе и в СВОЕЙ папке data/: тесты стирают строки, пересоздают колонки и пишут sqlite-файлы, так что общее
# состояние между процессами дало бы случайные падения. База воркера — копия подготовленной (миграции уже накатаны) базы *_test:
# `CREATE DATABASE … TEMPLATE …`, её делает управляющий процесс до старта воркеров (pytest_configure ниже). В обычном прогоне (без -n)
# воркера нет, база одна, как раньше.
_WORKER = os.environ.get("PYTEST_XDIST_WORKER")          # "gw0", "gw1", … внутри воркера; None в управляющем процессе и без xdist


def worker_db_url(url: str, worker: str) -> str:
    parts = urlsplit(url)
    stem = parts.path.lstrip("/")
    stem = stem[: -len("_test")] if stem.endswith("_test") else stem
    return parts._replace(path=f"/{stem}_{worker}_test").geturl()


if _WORKER and _db != _NO_DB:
    # conftest can be imported twice in one process (`conftest` and `tests.conftest`): the template name is kept in the env, so the worker
    # suffix is added once.
    os.environ.setdefault("TEST_DATABASE_URL_TEMPLATE", _db)
    _db = worker_db_url(os.environ["TEST_DATABASE_URL_TEMPLATE"], _WORKER)
    os.environ["TEST_DATABASE_URL"] = _db               # тесты, которые читают её напрямую (круг выгрузки), идут в базу воркера
os.environ["DATABASE_URL"] = _db

# Папка data/ (sqlite-файлы диалогов и кэшей): своя на процесс и временная, репозиторий не пачкается и воркеры не делят файлы.
import atexit
import shutil
import tempfile

# This module is executed twice in one process (as `conftest`, and as `tests.conftest` for the tests that import from it: `tests/` has no
# __init__.py), so the folder is made once per process: the second run finds its own mark and keeps the same folder.
_DATA_KEY = f"_TEST_DATA_DIR_OF_{os.getpid()}"
if _DATA_KEY not in os.environ:
    os.environ[_DATA_KEY] = tempfile.mkdtemp(prefix=f"pytest-data-{_WORKER or 'main'}-")
    atexit.register(shutil.rmtree, os.environ[_DATA_KEY], ignore_errors=True)
_DATA_DIR = os.environ[_DATA_KEY]
os.environ["DATA_DIR"] = _DATA_DIR

# Пустая строка, а не удаление: load_dotenv() в дочернем процессе не перезапишет уже заданную переменную.
for _k in ("AUTH_DATABASE_URL", "ANTHROPIC_API_KEY_TOOLS", "CLOUDINARY_URL", "CLOUDINARY_CLOUD_NAME",
           "CLOUDINARY_API_KEY", "CLOUDINARY_API_SECRET", "VK_TOKEN", "VOYAGE_API_KEY",
           "TG_LOG_BOT_TOKEN", "TG_LOG_CHAT_ID"):
    os.environ[_k] = ""

# Мок .env до импорта config — ПРИНУДИТЕЛЬНО перезаписываем чтобы не зависеть от .env файла
_TEST_ENV = {
    "NEXUS_BOT_TOKEN": "123456789:ABCdefGHIjklMNOpqrsTUVwxyz012345678",
    "ARCANA_BOT_TOKEN": "987654321:ABCdefGHIjklMNOpqrsTUVwxyz012345678",
    "ALLOWED_TELEGRAM_IDS": "700000001",
    "ANTHROPIC_API_KEY": "fake-key",
    "CLAUDE_HAIKU": "claude-haiku-4-5-20251001",
    "CLAUDE_SONNET": "claude-sonnet-4-20250514",
    "NOTION_DB_TASKS": "fake-db-id",
    "NOTION_DB_FINANCE": "fake-db-id",
    "NOTION_DB_MEMORY": "fake-db-id",
    "NOTION_DB_NOTES": "fake-db-id",
    "NOTION_DB_LISTS": "fake-db-id",
    "NOTION_DB_ERRORS": "fake-db-id",
    "NOTION_DB_USERS": "fake-db-id",
    "NOTION_DB_CLIENTS": "fake-db-id",
    "NOTION_DB_SESSIONS": "fake-db-id",
    "NOTION_DB_RITUALS": "fake-db-id",
    "NOTION_DB_WORKS": "fake-db-id",
    "NOTION_DB_GRIMOIRE": "fake-db-id",
    "OPENAI_API_KEY": "fake-key",
    "LOG_LEVEL": "WARNING",
    "LOG_FILE": "/dev/null",
}
os.environ.update(_TEST_ENV)           # настоящие значения из shell тоже не должны доезжать до тестов


# ── Исключить E2E-раннеры (Telethon, живые боты) из pytest collection ────────
collect_ignore = ["e2e"]


# Приложение (pydantic-модели с полями date/datetime) импортируем ДО любой заморозки: иначе модель, впервые
# собранная под freezegun, видит подменённый datetime.date и падает «Unable to generate pydantic-core schema».
try:  # noqa: SIM105
    import miniapp.backend.app  # noqa: F401
    from pydantic import BaseModel as _BM

    # Модели с отложенными аннотациями (`from __future__ import annotations`) достраиваются лениво — достроим сейчас,
    # пока `date`/`datetime` в модулях настоящие (под freezegun имя `date` в модуле — это FakeDate).
    _seen, _stack = set(), [_BM]
    while _stack:
        for _sub in _stack.pop().__subclasses__():
            if _sub not in _seen:
                _seen.add(_sub)
                _stack.append(_sub)
                try:
                    _sub.model_rebuild()
                except Exception:
                    pass
    # FastAPI строит TypeAdapter поля тела/параметров лениво, при ПЕРВОМ запросе. Под freezegun `datetime.date`
    # подменён, и pydantic не узнаёт свой же тип date. Поэтому «прогреваем» адаптеры заранее, на настоящих часах.
    from miniapp.backend.app import app as _app

    def _warm(field):
        try:
            if field is not None:
                field._type_adapter  # noqa: B018  (cached_property)
        except Exception:
            pass

    try:
        # кеш FastAPI на 128 моделей: тест, обходящий все маршруты, вытесняет прогретые, и они пересобираются под freezegun.
        # Делаем его безразмерным (имя связано в двух модулях).
        from functools import lru_cache as _lru

        import fastapi._compat as _compat
        import fastapi.dependencies.utils as _deps
        _gcmf = _lru(maxsize=None)(_compat.get_cached_model_fields.__wrapped__)
        _compat.get_cached_model_fields = _deps.get_cached_model_fields = _gcmf
    except Exception:  # pragma: no cover
        _gcmf = None

    for _r in getattr(_app, "routes", []):
        _dep = getattr(_r, "dependant", None)
        _bf = getattr(_r, "body_field", None)
        _bt = getattr(_bf, "type_", None)
        if _gcmf and isinstance(_bt, type) and issubclass(_bt, _BM):
            try:
                _gcmf(_bt)          # поля модели тела строятся лениво при первом запросе (кеш lru) — греем заранее
            except Exception:
                pass
        _warm(_bf)
        _warm(getattr(_r, "response_field", None))
        if _dep is not None:
            for _group in (_dep.path_params, _dep.query_params, _dep.header_params, _dep.cookie_params, _dep.body_params):
                for _f in _group:
                    _warm(_f)
except Exception:  # pragma: no cover — отдельные наборы тестов могут жить без зависимостей Mini App
    pass


# ── Часы тестов ──────────────────────────────────────────────────────────────
# Тесты не должны зависеть от даты запуска (раньше CI краснел 1-го числа: периоды бюджета, «сегодня», календарь).
# Все тесты идут на ЗАМОРОЖЕННЫХ часах (freezegun, tick=True: время идёт вперёд от точки старта, так что таймауты,
# TTL и сортировки по времени работают). Дата по умолчанию — середина месяца, будний день, 12:00 МСК.
# TEST_NOW="2026-12-31 09:00:00" — прогнать набор на другой дате (UTC); TEST_REAL_CLOCK=1 — настоящие часы;
# @pytest.mark.real_clock — настоящие часы для конкретного теста.
DEFAULT_TEST_NOW = "2026-11-18 09:00:00"          # среда, 12:00 МСК


def clock_base():
    """Точка старта тестовых часов (aware UTC): TEST_NOW / дата по умолчанию, либо настоящее время при TEST_REAL_CLOCK=1.
    Для констант уровня модуля, которые считаются при импорте теста (до заморозки)."""
    from datetime import datetime, timezone
    if os.environ.get("TEST_REAL_CLOCK") == "1":
        return datetime.now(timezone.utc).replace(microsecond=0)
    return datetime.fromisoformat(os.environ.get("TEST_NOW", DEFAULT_TEST_NOW)).replace(tzinfo=timezone.utc)


def pytest_unconfigure(config):
    urls = getattr(config, "_worker_dbs", None)
    if not urls:
        return
    from sqlalchemy import text
    admin = _admin_engine(urls[0])
    with admin.connect() as c:
        for u in urls:
            c.execute(text(f'DROP DATABASE IF EXISTS "{urlsplit(u).path.lstrip("/")}" WITH (FORCE)'))
    admin.dispose()


def pytest_report_header(config):
    if os.environ["DATABASE_URL"] == _NO_DB:
        return "тестовая БД не задана: тесты с БД упадут. Прогон с БД: scripts/test.sh"


def _admin_engine(url: str):
    from sqlalchemy import create_engine
    return create_engine(urlsplit(url)._replace(path="/postgres").geturl(), isolation_level="AUTOCOMMIT")


def _worker_names(config) -> list:
    n = getattr(config.option, "numprocesses", None)
    return [f"gw{i}" for i in range(int(n))] if isinstance(n, int) and n > 0 else []


def pytest_configure(config):
    # The controller of an xdist run makes one copy of the migrated test database per worker before the workers start.
    base = os.environ.get("TEST_DATABASE_URL")
    names = _worker_names(config)
    if names and base and not hasattr(config, "workerinput") and not _WORKER:
        from sqlalchemy import text
        template = urlsplit(base).path.lstrip("/")
        admin = _admin_engine(base)
        with admin.connect() as c:
            c.execute(text("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = :d AND pid <> pg_backend_pid()"), {"d": template})
            for w in names:
                target = urlsplit(worker_db_url(base, w)).path.lstrip("/")
                c.execute(text(f'DROP DATABASE IF EXISTS "{target}" WITH (FORCE)'))
                c.execute(text(f'CREATE DATABASE "{target}" TEMPLATE "{template}"'))
        admin.dispose()
        config._worker_dbs = [worker_db_url(base, w) for w in names]
    config.addinivalue_line("markers", "real_clock: тест идёт на настоящих часах (без freezegun)")
    config.addinivalue_line("markers", "real_anthropic_client: тест проверяет сам get_anthropic(), без подмены клиента на офлайн-клиент")


# pytest measures a test with its own clock (`_pytest.timing`). A frozen clock must not reach it: under freezegun the reported duration of a
# test was the distance between the real and the frozen time (billions of seconds), so `--durations` said nothing (#484).
try:
    import freezegun
    freezegun.configure(extend_ignore_list=["_pytest.timing", "_pytest.runner", "_pytest.reports", "_pytest.terminal"])
except Exception:  # pragma: no cover
    pass


# Entering `freeze_time` walks every loaded module (2000+ here), about 15 ms in and out; done for each of 7000 tests that was a fifth of the whole
# run (#484). The clock is frozen ONCE per process instead and moved back to the default instant before each test (`move_to` is O(1)), so a test
# still starts at the same instant on a clock that ticks. A test that freezes time itself nests inside it, as it did before.
# The ignore list is NOT a place for speed: freezegun also looks at the call stack, and code called from an ignored package (starlette, fastapi,
# pydantic …) reads the REAL time while the test reads the frozen one (a signed initData then looks 'from the future' and is refused with 401).
# Only the xdist transport is left out: its threads must keep the real clock.
_CLOCK = {"freezer": None, "factory": None}
try:
    freezegun.configure(extend_ignore_list=["execnet", "xdist"])
except Exception:  # pragma: no cover
    pass


def _clock_start():
    from freezegun import freeze_time
    _CLOCK["freezer"] = _CLOCK["freezer"] or freeze_time(os.environ.get("TEST_NOW", DEFAULT_TEST_NOW), tick=True)
    _CLOCK["factory"] = _CLOCK["freezer"].start()


def _clock_stop():
    if _CLOCK["factory"] is not None:
        _CLOCK["freezer"].stop()
        _CLOCK["factory"] = None


@pytest.fixture(autouse=True)
def _frozen_clock(request):
    if os.environ.get("TEST_REAL_CLOCK") == "1" or request.node.get_closest_marker("real_clock"):
        _clock_stop()                                   # a real-clock test: the process-wide freeze is lifted for it and put back after
        yield None
        return
    if _CLOCK["factory"] is None:
        _clock_start()
    else:
        _CLOCK["factory"].move_to(os.environ.get("TEST_NOW", DEFAULT_TEST_NOW))
    yield _CLOCK["factory"]


def pytest_sessionfinish(session, exitstatus):
    _clock_stop()


@pytest.fixture(autouse=True)
def _clean_follow_up():
    """Unanswered reminders live in SQLite (core/follow_up.py): a thread of one test must not ring in the next one."""
    yield
    import sys
    module = sys.modules.get("core.follow_up")
    if module:
        module.reset()


@pytest.fixture(autouse=True)
def _clean_budget_tables():
    """The budget plan and the codeword dictionary live in tables (#421): a test that wrote a line must not leak it into the next test, which reads the plan
    of every owner when it asks with an empty user_id. Only when the test imported the repo (so the DB is in play)."""
    yield
    import sys
    if os.environ["DATABASE_URL"] == _NO_DB:
        return
    tables = [t for mod, ts in (("core.repos.pg_budget_repo", ("budget_lines", "budget_windfall")),
                                ("core.codewords", ("arcana_codewords",))) if mod in sys.modules for t in ts]
    if not tables:
        return
    try:
        from sqlalchemy import text
        from arcana.repos.pg_sessions_repo import get_engine
        with get_engine().begin() as conn:
            for t in tables:
                conn.execute(text(f"DELETE FROM {t}"))
    except Exception:
        pass


@pytest.fixture(scope="session")
def _offline_anthropic():
    """An Anthropic client whose transport answers 401 at once, with no network: what a fake key gets from the real API (graceful fallback
    in the code under test), without the round trip. Over a dead network the same call used to be a connection error, which
    `retry_transient` retries with a 1-2 s pause: about two seconds per test that reached the model by accident (#484)."""
    import anthropic
    import httpx
    body = {"type": "error", "error": {"type": "authentication_error", "message": "no model in tests"}}
    transport = httpx.MockTransport(lambda request: httpx.Response(401, json=body))
    return anthropic.AsyncAnthropic(api_key="fake-key", max_retries=0, http_client=httpx.AsyncClient(transport=transport))


@pytest.fixture(autouse=True)
def _no_llm_network(request, monkeypatch, _offline_anthropic):
    """No test asks the model: a call that was not mocked by the test is a 401 (see above). A test that patches `get_anthropic` itself wins;
    a test of `get_anthropic` itself carries `@pytest.mark.real_anthropic_client`."""
    if request.node.get_closest_marker("real_anthropic_client"):
        return
    import core.claude_client as cc
    monkeypatch.setattr(cc, "get_anthropic", lambda: _offline_anthropic)


@pytest.fixture(autouse=True)
def _no_calendar_network():
    """No test asks the production-calendar site: an unmocked download is a failed one, and the code takes its fallback year at once. Against
    the real host every calendar test of CI waited the full 10 s timeout (14 tests, over two minutes of worker time, #484). A test that
    checks the download patches `_fetch_remote` itself."""
    from unittest.mock import AsyncMock, patch
    with patch("core.ru_calendar._fetch_remote", new=AsyncMock(return_value=None)):
        yield


@pytest.fixture(autouse=True)
def _no_rates_network():
    """No test asks cbr.ru: a download is a network failure unless the test says otherwise."""
    import httpx
    from unittest.mock import patch
    with patch("core.obraz_rates._download", side_effect=httpx.ConnectError("no network in tests")):
        yield


@pytest.fixture(autouse=True)
def _mute_bot_notify():
    """Заглушить notify_user во всех роут-модулях Mini App.

    Иначе любой тест write-роута дёрнул бы реальный Telegram sendMessage
    на FAKE_TG_ID (= реальный tg Кай). notify_user импортирован по имени
    в каждый модуль, поэтому патчим каждую ссылку.
    """
    targets = [
        "miniapp.backend.routes.writes.notify_user",
        "miniapp.backend.routes.writes.clear_task_reminder",
    ]
    patchers = []
    for t in targets:
        try:
            p = patch(t, AsyncMock(return_value=True))
            p.start()
            patchers.append(p)
        except (ImportError, AttributeError, ModuleNotFoundError):
            pass
    try:
        yield
    finally:
        for p in patchers:
            p.stop()


@pytest.fixture
def mock_message():
    """Создать мок aiogram Message."""
    def _make(text="", from_id=700000001, first_name="Кай", chat_id=700000001):
        msg = AsyncMock()
        msg.text = text
        msg.from_user = MagicMock()
        msg.from_user.id = from_id
        msg.from_user.first_name = first_name
        msg.from_user.language_code = "ru"
        msg.chat = MagicMock()
        msg.chat.id = chat_id
        msg.chat.type = "private"
        msg.message_id = 12345
        msg.date = datetime.now(timezone.utc)
        msg.answer = AsyncMock(return_value=MagicMock(message_id=12346))
        msg.reply = AsyncMock(return_value=MagicMock(message_id=12347))
        msg.bot = AsyncMock()
        msg.bot.set_message_reaction = AsyncMock()
        msg.bot.send_message = AsyncMock()
        msg.photo = None
        msg.voice = None
        msg.document = None
        msg.content_type = "text"
        return msg
    return _make


@pytest.fixture
def mock_callback():
    """Создать мок CallbackQuery."""
    def _make(data="", from_id=700000001, message_text=""):
        cb = AsyncMock()
        cb.data = data
        cb.from_user = MagicMock()
        cb.from_user.id = from_id
        cb.message = MagicMock()
        cb.message.text = message_text
        cb.message.message_id = 12345
        cb.message.chat = MagicMock()
        cb.message.chat.id = from_id
        cb.message.edit_text = AsyncMock()
        cb.message.edit_reply_markup = AsyncMock()
        cb.message.answer = AsyncMock()
        cb.message.bot = AsyncMock()
        cb.answer = AsyncMock()
        return cb
    return _make


@pytest.fixture
def mock_claude():
    """Мок Claude API ответов."""
    async def fake_classify(text, *args, **kwargs):
        """Предсказуемая классификация."""
        text_lower = text.lower()

        if any(w in text_lower for w in ["задача", "задач", "напомни"]):
            return {
                "type": "task",
                "title": text,
                "category": "💳 Прочее",
                "priority": "⚪ Можно потом",
                "deadline": None,
                "reminder": None,
                "repeat": "Нет"
            }
        elif any(w in text_lower for w in ["потратила", "расход", "₽", "р "]):
            return {
                "type": "expense",
                "amount": 100,
                "category": "🍜 Продукты",
                "description": "тест",
                "source": "💳 Карта"
            }
        elif any(w in text_lower for w in ["доход", "получила", "заработала"]):
            return {
                "type": "income",
                "amount": 1000,
                "category": "💰 Зарплата",
                "description": "тест"
            }
        elif any(w in text_lower for w in ["заметка", "заметк"]):
            return {"type": "note", "text": text, "tags": ["тест"]}
        elif any(w in text_lower for w in ["купить", "покупк"]):
            return {
                "type": "list_buy",
                "items": [{"name": "тест", "category": "🍜 Продукты"}]
            }
        else:
            return {"type": "unknown"}

    return fake_classify


@pytest.fixture
def user_id():
    """Фейковый user_id владельца."""
    return "fake-user-id"


@pytest.fixture(autouse=True)
def _known_account(request, monkeypatch):
    """The app stops an account without a user record at the door. Tests sign in with made-up accounts, so by default every
    one of them has a record; a test of the door itself takes the mark `real_accounts`."""
    if request.node.get_closest_marker("real_accounts"):
        return

    async def known(tg_id):
        return True

    monkeypatch.setattr("miniapp.backend.auth.has_account", known)


@pytest.fixture(autouse=True)
def _no_tools_key_scope(monkeypatch):
    """evals/scripts при импорте ставят LLM_KEY_SCOPE=tools (ключ только ANTHROPIC_API_KEY_TOOLS). Остальным тестам это
    не нужно: тесты, проверяющие изоляцию ключа, выставляют переменную сами."""
    monkeypatch.delenv("LLM_KEY_SCOPE", raising=False)
