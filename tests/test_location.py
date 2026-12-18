"""tests/test_location.py — единый источник правды для локации (#170).

Гарантии:
- resolve_offset: RU / EN-канон / UTC±X / неизвестный город;
- set_user_location пишет ОБА ключа (tz_ + city_) синхронно; offset=None → только city_;
- get_user_tz читает tz_ + TTL-кеш + инвалидация;
- мини-апп set_weather_city теперь обновляет И tz_ (был главный баг);
- текст-путь (_update_user_tz) пишет оба ключа;
- город вне справочника не ломает запись (graceful).

Репо-методы мокаются на границе PgMemoryRepo (PG Postgres-bound, не SQLite —
как в существующих tests/test_weather_resolver.py / test_shared.py).
"""
from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

import core.location as loc
from core.repos.pg_memory_repo import Memory


# ── resolve_offset ────────────────────────────────────────────────────────────

@pytest.mark.parametrize("text,exp_offset,exp_city", [
    ("я в спб", 3, "спб"),
    ("Питер", 3, "питер"),
    ("Saint Petersburg", 3, "saint petersburg"),   # англоканон из мини-аппа
    ("Moscow", 3, "moscow"),
    ("Екатеринбург", 5, "екатеринбург"),
    ("UTC+5", 5, None),
    ("utc-3", -3, None),
    # Оренбургская область (#184): "гай"/"гае" — оба листингуются явно
    # (substring-матч не покрывает падеж), matched_city канонизируется на
    # "Гай" (#194 follow-up) — раньше отдавался сырой матч ("гае"/"гай")
    # и утекал как есть в fact памяти / geocoding погоды.
    ("я в гае", 5, "Гай"),
    ("Гай", 5, "Гай"),
    # substring-регрессия (#184): «помогаю» не должно ловиться как «гаю»
    ("я в казани, помогаю маме", 3, "казани"),
])
def test_resolve_offset_known(text, exp_offset, exp_city):
    assert loc.resolve_offset(text) == (exp_offset, exp_city)


@pytest.mark.parametrize("text", ["", "я в нарнии", "просто текст без города"])
def test_resolve_offset_unknown(text):
    assert loc.resolve_offset(text) == (None, None)


# ── set_user_location: пишет ОБА поля ─────────────────────────────────────────

@pytest.mark.asyncio
async def test_set_user_location_writes_both_keys():
    loc.invalidate_tz_cache(77)
    upsert = AsyncMock(return_value=("1", True))
    with patch.object(loc.PgMemoryRepo, "upsert", upsert), \
         patch.object(loc, "_invalidate_weather_cache"):
        ret = await loc.set_user_location(77, offset=3, city="спб", user_id="u-1")

    assert ret == 3
    written = {c.kwargs["key"]: c.kwargs["fact"] for c in upsert.call_args_list}
    assert written == {"tz_77": "3", "city_77": "спб"}
    # user_id протянут (нужно weather, который фильтрует по нему)
    assert all(c.kwargs["user_id"] == "u-1" for c in upsert.call_args_list)
    # кеш обновлён в своём процессе
    assert loc._tz_offsets[77] == 3
    # категории — только из core/memory.py:CATEGORIES, не "⭐ Предпочтения"/
    # "Настройки" (#184: обе были невалидны, не совпадали с списком).
    cats = {c.kwargs["key"]: c.kwargs["category"] for c in upsert.call_args_list}
    assert cats == {"tz_77": "🏠 Быт", "city_77": "🛒 Предпочтения"}
    # #148: авто-детект локации — единственный поток записи памяти с
    # source="auto"; поле различимо в чтениях (Memory.source, memory_rag).
    assert all(c.kwargs["source"] == "auto" for c in upsert.call_args_list)


@pytest.mark.asyncio
async def test_set_user_location_offset_none_writes_only_city():
    loc.invalidate_tz_cache(78)
    upsert = AsyncMock(return_value=("1", True))
    with patch.object(loc.PgMemoryRepo, "upsert", upsert), \
         patch.object(loc, "_invalidate_weather_cache"):
        ret = await loc.set_user_location(78, offset=None, city="нарния", user_id="u-2")

    assert ret is None
    written = {c.kwargs["key"]: c.kwargs["fact"] for c in upsert.call_args_list}
    assert written == {"city_78": "нарния"}      # tz_ НЕ трогали
    assert 78 not in loc._tz_offsets             # tz-кеш не тронут


# ── set_user_location инвалидирует кеш погоды у ВСЕХ вызывающих ──────────────

@pytest.mark.asyncio
async def test_set_user_location_invalidates_weather_cache():
    """Регрессия: смена локации из бота ("я в Гае" в чате → _update_user_tz →
    set_user_location) корректно обновляла tz_/city_ в памяти, но кеш погоды
    (10 мин TTL) не трогала — Mini App продолжала показывать погоду старого
    города до истечения TTL, хотя часовой пояс уже поменялся. Раньше кеш
    чистил только miniapp/backend/routes/weather.py:set_weather_city (путь
    из Mini App) — единый writer теперь чистит кеш САМ, для обоих вызывающих."""
    loc.invalidate_tz_cache(555)
    upsert = AsyncMock(return_value=("1", True))
    with patch.object(loc.PgMemoryRepo, "upsert", upsert), \
         patch.object(loc, "_invalidate_weather_cache") as invalidate:
        await loc.set_user_location(555, offset=5, city="Гай", user_id="u-x")

    invalidate.assert_called_once_with(555)


@pytest.mark.asyncio
async def test_set_user_location_offset_none_still_invalidates_cache():
    """city_ без tz_ (город вне справочника) всё равно должен сбросить кеш —
    погода резолвится по city_, а не по offset."""
    loc.invalidate_tz_cache(556)
    upsert = AsyncMock(return_value=("1", True))
    with patch.object(loc.PgMemoryRepo, "upsert", upsert), \
         patch.object(loc, "_invalidate_weather_cache") as invalidate:
        await loc.set_user_location(556, offset=None, city="Нарния", user_id="u-y")

    invalidate.assert_called_once_with(556)


@pytest.mark.asyncio
async def test_invalidate_weather_cache_deletes_row(tmp_path, monkeypatch):
    """Прямая проверка _invalidate_weather_cache: реально удаляет строку
    tg_id из weather_cache (SQLite, изолированный tmp-файл — не прод)."""
    import sqlite3
    from miniapp.backend import cache as _cache
    from miniapp.backend.routes import weather as weather_mod

    db_file = tmp_path / "adhd_cache.db"
    monkeypatch.setattr(_cache, "_DB_PATH", str(db_file))
    weather_mod._init_weather_cache()
    con = sqlite3.connect(str(db_file))
    con.execute(
        "INSERT INTO weather_cache (tg_id, city, temp, code, kind, description, updated_at) "
        "VALUES (777, 'Уфа', 20, 0, 'clear', 'Ясно', 9999999999)"
    )
    con.commit()
    con.close()

    loc._invalidate_weather_cache(777)

    con = sqlite3.connect(str(db_file))
    row = con.execute("SELECT * FROM weather_cache WHERE tg_id = 777").fetchone()
    con.close()
    assert row is None


# ── get_user_tz: чтение + TTL + инвалидация ───────────────────────────────────

@pytest.mark.asyncio
async def test_get_user_tz_reads_and_caches():
    loc.invalidate_tz_cache(91)
    find = AsyncMock(return_value=[Memory(id="1", fact="7", key="tz_91")])
    with patch.object(loc.PgMemoryRepo, "find_by_exact_key", find):
        assert await loc.get_user_tz(91) == 7
        assert await loc.get_user_tz(91) == 7      # второй вызов — из TTL-кеша

    find.assert_awaited_once()                     # PG прочитан ровно раз
    assert find.await_args.args[0] == "tz_91"


@pytest.mark.asyncio
async def test_get_user_tz_default_when_absent():
    loc.invalidate_tz_cache(92)
    find = AsyncMock(return_value=[])
    with patch.object(loc.PgMemoryRepo, "find_by_exact_key", find):
        assert await loc.get_user_tz(92) == 3      # дефолт МСК


@pytest.mark.asyncio
async def test_invalidate_forces_reread():
    loc.invalidate_tz_cache(93)
    find = AsyncMock(return_value=[Memory(id="1", fact="4", key="tz_93")])
    with patch.object(loc.PgMemoryRepo, "find_by_exact_key", find):
        assert await loc.get_user_tz(93) == 4
        loc.invalidate_tz_cache(93)                # сброс → перечитать PG
        assert await loc.get_user_tz(93) == 4

    assert find.await_count == 2


# ── get_effective_tz: per-message override для перелётов (#26x) ──────────────

@pytest.mark.asyncio
async def test_get_effective_tz_uses_stored_when_no_override_in_text():
    loc.invalidate_tz_cache(94)
    find = AsyncMock(return_value=[Memory(id="1", fact="5", key="tz_94")])
    with patch.object(loc.PgMemoryRepo, "find_by_exact_key", find):
        offset, label = await loc.get_effective_tz(94, "забрать воду")
        assert offset == 5
        assert label == "UTC+5"


@pytest.mark.asyncio
async def test_get_effective_tz_explicit_city_in_text_overrides_stored():
    loc.invalidate_tz_cache(95)
    find = AsyncMock(return_value=[Memory(id="1", fact="5", key="tz_95")])
    with patch.object(loc.PgMemoryRepo, "find_by_exact_key", find):
        offset, label = await loc.get_effective_tz(95, "забрать воду с 13 до 18 мск")
        assert offset == 3
        assert label == "мск"


@pytest.mark.asyncio
async def test_get_effective_tz_explicit_utc_pattern_overrides_stored():
    loc.invalidate_tz_cache(96)
    find = AsyncMock(return_value=[Memory(id="1", fact="5", key="tz_96")])
    with patch.object(loc.PgMemoryRepo, "find_by_exact_key", find):
        offset, label = await loc.get_effective_tz(96, "встреча в 10:00 UTC+2")
        assert offset == 2
        assert label == "UTC+2"


@pytest.mark.asyncio
async def test_get_effective_tz_override_does_not_persist_stored_tz():
    loc.invalidate_tz_cache(97)
    find = AsyncMock(return_value=[Memory(id="1", fact="5", key="tz_97")])
    with patch.object(loc.PgMemoryRepo, "find_by_exact_key", find):
        await loc.get_effective_tz(97, "с 13 до 18 мск")
        # Override не должен писать в память/кеш — повторное чтение
        # сохранённого tz всё ещё возвращает старое значение (5), а не 3.
        assert await loc.get_user_tz(97) == 5


# ── Мини-апп set_weather_city: теперь пишет tz_ (главный фикс) ─────────────────

@pytest.mark.asyncio
async def test_set_weather_city_updates_tz_and_city():
    from miniapp.backend.routes import weather

    loc.invalidate_tz_cache(42)
    upsert = AsyncMock(return_value=("1", True))
    with patch.object(loc.PgMemoryRepo, "upsert", upsert), \
         patch.object(loc, "_invalidate_weather_cache"), \
         patch.object(weather, "get_user_id", AsyncMock(return_value="notion-x")), \
         patch.object(weather, "sqlite3", MagicMock()):
        res = await weather.set_weather_city(tg_id=42, payload={"city": "Питер"})

    written = {c.kwargs["key"]: c.kwargs["fact"] for c in upsert.call_args_list}
    assert written == {"tz_42": "3", "city_42": "Питер"}   # ОБА поля
    assert res["tz"] == 3 and res["city"] == "Питер"


@pytest.mark.asyncio
async def test_set_weather_city_unknown_city_keeps_tz():
    from miniapp.backend.routes import weather

    loc.invalidate_tz_cache(43)
    upsert = AsyncMock(return_value=("1", True))
    with patch.object(loc.PgMemoryRepo, "upsert", upsert), \
         patch.object(loc, "_invalidate_weather_cache"), \
         patch.object(weather, "get_user_id", AsyncMock(return_value="notion-y")), \
         patch.object(weather, "sqlite3", MagicMock()):
        res = await weather.set_weather_city(tg_id=43, payload={"city": "Нарния"})

    written = {c.kwargs["key"]: c.kwargs["fact"] for c in upsert.call_args_list}
    assert written == {"city_43": "Нарния"}        # tz_ не тронут (graceful)
    assert res["tz"] is None


# ── Текст-путь боту (_update_user_tz) пишет ОБА поля ──────────────────────────

@pytest.mark.asyncio
async def test_bot_text_path_writes_both():
    from nexus.handlers import tasks as tasks_mod

    loc.invalidate_tz_cache(555)
    msg = MagicMock()
    msg.from_user.id = 555
    msg.answer = AsyncMock()

    upsert = AsyncMock(return_value=("1", True))
    with patch.object(loc.PgMemoryRepo, "upsert", upsert), \
         patch.object(loc.PgMemoryRepo, "find_by_exact_key", AsyncMock(return_value=[])), \
         patch.object(loc, "_invalidate_weather_cache"), \
         patch.object(tasks_mod, "ask_claude",
                      AsyncMock(side_effect=AssertionError("whitelist-город — Claude не нужен"))):
        await tasks_mod._update_user_tz(msg, "я в спб", user_id="u-9")

    written = {c.kwargs["key"]: c.kwargs["fact"] for c in upsert.call_args_list}
    assert written == {"tz_555": "3", "city_555": "спб"}
    assert loc._tz_offsets[555] == 3
    msg.answer.assert_awaited_once()
    assert "Пояс UTC+3" in msg.answer.await_args.args[0]
