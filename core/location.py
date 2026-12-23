"""core/location.py — единый источник правды для локации пользователя (#170).

Локация = (tz offset, город). Раньше хранилась в ДВУХ несвязанных местах:
задачи читали `tz_{tg_id}` (писал только бот через `_update_user_tz`), погода —
`city_{tg_id}` / скан текста заметок (писал мини-апп `POST /weather/city`,
МИНУЯ tz). Общего writer'а не было → город и offset разъезжались (поставила
город через мини-апп — погода обновилась, tz задач остался старым).

Теперь:
- ОДИН writer  — `set_user_location()`: пишет ОБА поля синхронно + чистит кеш;
- ОДИН reader  — `get_user_tz()`: TTL-кеш + таблица `owner_settings` (#468);
- ОДИН справочник город→offset — `CITY_TZ` (+ `resolve_offset`).

Пояс и город живут в `owner_settings`, не в Памяти (#421, ADR-0058 раздел 7): одна строка на ВЛАДЕЛЬЦА (`user_id`), а не на
аккаунт Telegram (#468) — смена с любого аккаунта видна всем аккаунтам владельца. Аккаунт без `user_id` работает как раньше
(по своей строке `user_settings`, иначе значение по умолчанию). Пока `scripts/settings_owner_move.py` не перенёс строки
`user_settings`, читатели берут их как запасной путь (только чтение, по полям); писатель пишет только в `owner_settings`.

Все ЯВНЫЕ пути ввода локации (текст боту, /tz, мини-апп set city) идут через
них. Инцидентное упоминание города в заметке tz НЕ меняет — это остаётся
weather-only fallback (full-scan в routes/weather.py).
"""
from __future__ import annotations

import logging
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Dict, Optional, Tuple

from core.repos import pg_settings_repo

logger = logging.getLogger("core.location")

# ── Справочник город→offset ───────────────────────────────────────────────────
# Substring-матч по нижнему регистру (падежи РФ-городов ловятся префиксом —
# работает ТОЛЬКО для городов на согласную, где падежные окончания
# ДОБАВЛЯЮТСЯ к форме именительного падежа, напр. "минск"→"минске"). Для
# городов на -а/-я/-ь (москва, уфа, тула, пермь, тюмень, казань, ...)
# падежное окончание ЗАМЕНЯЕТ последнюю букву, а не добавляется к ней —
# "уфа" НЕ substring "уфе" — так что именительный падеж как единственный ключ
# ломает самую естественную фразу "я в X". Добавляй явно словоформу(ы), в
# которых юзер реально это пишет ("в X-е"/"в X-и"), как уже сделано для
# турецких городов ниже — не полагайся на префиксное совпадение для таких
# городов (issue: "я в уфе" в 1:00 не резолвился, offset уезжал на Haiku-
# фоллбэк, а matched_city оставался None — город в память не попадал).
# Порядок вставки = порядок матча (первый матч побеждает): РФ/СНГ блок идёт
# первым, англоканон-алиасы — в самом конце (срабатывают, только если ничего
# раньше не совпало, напр. мини-апп отдал нормализованное "Saint Petersburg").
CITY_TZ: Dict[str, int] = {
    # Россия
    "москва": 3, "москве": 3, "мск": 3, "московск": 3,
    "спб": 3, "санкт-петербург": 3, "питер": 3, "петербург": 3,
    "калининград": 2,
    # Гай (Оренбургская обл., #184). ТОЛЬКО "гай"/"гае": формы "гая"/"гаю"
    # нельзя — substring-матч ловит их внутри «помогаю/полагаю/помогая/пугая».
    "гай": 5, "гае": 5,
    "самара": 4, "самаре": 4,
    "удмуртия": 5, "удмуртии": 5, "ижевск": 5,
    "екатеринбург": 5, "екб": 5, "ебург": 5, "свердловск": 5,
    "уфа": 5, "уфе": 5, "уфы": 5, "уфу": 5,
    "челябинск": 5, "тюмень": 5, "тюмени": 5,
    "башкирия": 5, "башкирии": 5, "пермь": 5, "перми": 5,
    "омск": 6,
    "новосибирск": 7, "новосиб": 7, "красноярск": 7, "томск": 7, "барнаул": 7,
    "иркутск": 8, "улан-удэ": 8,
    "якутск": 9, "хабаровск": 10, "владивосток": 10, "магадан": 11,
    "сахалин": 11, "камчатка": 12, "камчатке": 12,
    # Россия — европейская часть (UTC+3) и Урал, расширение #170
    "краснодар": 3, "сочи": 3, "ростов": 3, "воронеж": 3, "волгоград": 3,
    "казань": 3, "казани": 3, "нижний новгород": 3, "новгород": 3,
    "ярославль": 3, "ярославле": 3,
    "тула": 3, "туле": 3, "мурманск": 3, "архангельск": 3, "сургут": 5, "ноябрьск": 5,
    # Другие
    "дубай": 4, "абу-даби": 4,
    "берлин": 1, "варшава": 1, "варшаве": 1, "рим": 1, "париж": 1,
    "амстердам": 1, "мадрид": 1,
    "лондон": 0,
    "бангкок": 7, "токио": 9, "сеул": 9, "пекин": 8, "шанхай": 8,
    "нью-йорк": -5, "нью йорк": -5, "лос-анджелес": -8,
    # Турция (UTC+3 круглый год с 2016)
    "турци": 3, "стамбул": 3, "анкара": 3, "анкаре": 3,
    "анталь": 3, "алани": 3, "аланьи": 3, "аланью": 3, "аланье": 3,
    "измир": 3, "бодрум": 3, "кемер": 3, "фетхие": 3, "мерсин": 3,
    # Грузия / Армения
    "тбилис": 4, "батум": 4, "ереван": 4,
    # Кипр / Израиль
    "кипр": 2, "ларнак": 2, "лимасол": 2, "никос": 2,
    "израил": 2, "тель-авив": 2, "иерусалим": 2,
    # Англоканон-алиасы (мини-апп может отдать нормализованное англ. имя из
    # weather: "Saint Petersburg", "Moscow", ...). Только в самом конце.
    "saint petersburg": 3, "st petersburg": 3, "moscow": 3,
    "kaliningrad": 2, "yekaterinburg": 5, "novosibirsk": 7,
    "krasnodar": 3, "sochi": 3, "kazan": 3,
    "london": 0, "istanbul": 3, "ankara": 3, "antalya": 3, "alanya": 3,
    "izmir": 3, "bodrum": 3, "kemer": 3, "fethiye": 3, "mersin": 3,
    "tbilisi": 4, "batumi": 4, "yerevan": 4,
    "larnaca": 2, "limassol": 2, "nicosia": 2, "tel aviv": 2, "jerusalem": 2,
    "dubai": 4, "abu dhabi": 4, "bangkok": 7, "tokyo": 9, "seoul": 9,
    "beijing": 8, "shanghai": 8, "berlin": 1, "paris": 1, "amsterdam": 1,
    "rome": 1, "madrid": 1, "warsaw": 1,
    "new york": -5, "los angeles": -8,
}

_UTC_RE = re.compile(r"utc\s*([+-]?\d+)", re.IGNORECASE)

# Города с несколькими явными словоформами-ключами в CITY_TZ (см. коммент у
# "гай"/"гае" выше) отдают сырой матч КАК ЕСТЬ — substring-совпадение это
# часто склонённая форма, не каноничное имя. matched_city идёт прямиком в
# fact памяти (`set_user_location`) и дальше может утечь в geocoding погоды,
# так что для таких городов нужна явная канонизация. Заполняется по мере
# обнаружения (сейчас — только Гай, #194 follow-up); у большинства
# однословных городов в CITY_TZ такой проблемы нет, substring там и есть
# канон.
_CANONICAL_CITY = {
    "гай": "Гай", "гае": "Гай",
}


def resolve_offset(text: str) -> Tuple[Optional[int], Optional[str]]:
    """text → (offset, matched_city). Справочник `CITY_TZ` (substring, первый
    матч) → паттерн `UTC±X`. (None, None) если не распознали — caller сам решает
    fallback (бот — Haiku; мини-апп — оставить tz прежним)."""
    if not text:
        return None, None
    low = text.lower()
    for city, tz in CITY_TZ.items():
        if city in low:
            return tz, _CANONICAL_CITY.get(city, city)
    m = _UTC_RE.search(low)
    if m:
        try:
            return int(m.group(1)), None
        except ValueError:
            pass
    return None, None


# ── Кеш tz (общий для sync-читателей: tasks._now, time_manager) ───────────────
# TTL бьёт КРОСС-ПРОЦЕССНУЮ рассинхронизацию: мини-апп (uvicorn) пишет tz в PG в
# другом процессе, поэтому бот перечитывает PG после _TZ_TTL секунд. В своём
# процессе `set_user_location` обновляет кеш мгновенно.
_TZ_TTL = 60.0
_tz_offsets: Dict[int, int] = {}      # uid -> offset (int); читают и sync-хелперы
_tz_cached_at: Dict[int, float] = {}  # uid -> monotonic ts последнего чтения PG


def invalidate_tz_cache(uid: Optional[int] = None) -> None:
    """Сбросить кеш tz для uid (или весь, если uid=None)."""
    if uid is None:
        _tz_offsets.clear()
        _tz_cached_at.clear()
    else:
        _tz_offsets.pop(uid, None)
        _tz_cached_at.pop(uid, None)


def _cache_offset(uid: int, offset: int) -> None:
    _tz_offsets[uid] = offset
    _tz_cached_at[uid] = time.monotonic()


async def _owner_of(tg_id: int, user_id: str = "") -> str:
    """The owner key of the account: the one given, else the account's `core_identity` row; empty when unknown."""
    if user_id:
        return user_id
    try:
        from core.user_manager import get_user_id
        return (await get_user_id(tg_id)) or ""
    except Exception:
        return ""


async def _stored(tg_id: int, user_id: str = "") -> Tuple[Optional[int], str]:
    """(offset, city) as stored for the owner of this account (#468). A field the owner row does not have yet is taken from the
    account's old `user_settings` row (read only, until `scripts/settings_owner_move.py` has moved it)."""
    uid = await _owner_of(tg_id, user_id)
    owner = await pg_settings_repo.get_owner(uid) if uid else None
    offset = owner.utc_offset if owner is not None else None
    city = (owner.city or "").strip() if owner is not None else ""
    if offset is None or not city:
        old = await pg_settings_repo.get(tg_id)
        if old is not None:
            if offset is None:
                offset = old.utc_offset
            if not city:
                city = (old.city or "").strip()
    return offset, city


async def get_user_tz(tg_id: int) -> int:
    """ЕДИНСТВЕННЫЙ reader tz. TTL-кеш + таблица `owner_settings` (#468): пояс один на владельца, любой его аккаунт видит один и тот же.
    Дефолт 3 (МСК), если ничего не сохранено / не парсится."""
    ts = _tz_cached_at.get(tg_id)
    if ts is not None and tg_id in _tz_offsets and (time.monotonic() - ts) < _TZ_TTL:
        return _tz_offsets[tg_id]
    stored = await get_stored_tz(tg_id)
    if stored:
        try:
            offset = int(stored)
            _cache_offset(tg_id, offset)
            return offset
        except (ValueError, TypeError):
            pass
    return 3


async def get_stored_tz(tg_id: int, user_id: str = "") -> str:
    """The stored offset as text (`"5"`), empty when none: for a reader that wants the raw value (the weather debug screen)."""
    offset, _ = await _stored(tg_id, user_id)
    return "" if offset is None else str(offset)


async def get_user_city(tg_id: int, user_id: str) -> str:
    """The city the owner set (bot text, /tz, Mini App): the settings row. No scan over facts (the weather widget does that as
    a fallback): a guess here would be read as «where she is»."""
    if not user_id:
        return ""
    _, city = await _stored(tg_id, user_id)
    return city


async def get_whereabouts(tg_id: int, user_id: str) -> Dict[str, object]:
    """Where the owner is right now, for a trusted agent (#388): city, zone and local time. Not facts of Memory."""
    offset = await get_user_tz(tg_id)
    local = datetime.now(timezone(timedelta(hours=offset)))
    return {"city": await get_user_city(tg_id, user_id), "utc_offset": offset, "timezone": f"UTC{offset:+d}",
            "local_time": local.strftime("%Y-%m-%dT%H:%M")}


async def get_effective_tz(tg_id: int, text: str = "") -> Tuple[int, str]:
    """tz для ОДНОГО парсинга времени из `text` — если в самом сообщении явно
    названа зона/город (`resolve_offset`), используем её вместо сохранённой,
    БЕЗ побочной записи в `tz_{tg_id}` (её делает только `set_user_location`,
    отдельный явный путь — "я в Питере"/`/tz`). Нужно для юзеров в перелётах:
    сообщение написано ДО прилёта в сохранённом (старом) поясе, но время в
    нём указано в поясе места назначения ("с 13 до 18 мск", пока сама ещё
    физически в другом часовом поясе) — раньше это ошибочно парсилось по
    старому сохранённому offset (#26x).

    Возвращает (offset, label) — label подставляется в Haiku-промпты
    вместо ранее захардкоженного "МСК" (было верно только для UTC+3).
    """
    override, city = resolve_offset(text)
    if override is not None:
        return override, (city or f"UTC{override:+d}")
    stored = await get_user_tz(tg_id)
    return stored, f"UTC{stored:+d}"


async def set_user_location(
    tg_id: int,
    *,
    offset: Optional[int] = None,
    city: Optional[str] = None,
    user_id: str = "",
) -> Optional[int]:
    """ЕДИНСТВЕННЫЙ writer локации. Пишет пояс и/или город в `owner_settings` СИНХРОННО (одна строка на владельца, #468) +
    обновляет кеш ВСЕХ аккаунтов владельца. `offset=None` → tz_ НЕ трогаем (город вне справочника —
    graceful, погода всё равно получит город). Аккаунт без `user_id` пишет в свою строку `user_settings`, как раньше.
    Возвращает записанный offset."""
    if offset is not None or city:
        uid = await _owner_of(tg_id, user_id)
        if uid:
            await pg_settings_repo.set_owner_fields(uid, offset=offset, city=city)
        else:
            await pg_settings_repo.set_fields(tg_id, user_id="", offset=offset, city=city)
        accounts = {tg_id}
        if uid:
            try:
                from core.user_manager import get_tg_ids_for_user
                accounts.update(await get_tg_ids_for_user(uid))
            except Exception as e:
                logger.warning("set_user_location: accounts of the owner not read: %s", type(e).__name__)
        for a in accounts:
            if offset is not None:
                _cache_offset(a, offset)  # свой процесс — обновляем кеш сразу, всем аккаунтам владельца
            _invalidate_weather_cache(a)
    return offset


def _invalidate_weather_cache(tg_id: int) -> None:
    """miniapp/backend/routes/weather.py:set_weather_city уже чистит свой
    10-минутный кеш САМ, но это единственный из двух вызывающих —
    `_update_user_tz` (бот, "я в Гае" в чате) идёт через этот же
    `set_user_location`, но кеш не трогал: смена локации из бота обновляла
    tz/city в памяти корректно, а Mini App продолжала показывать погоду
    старого города до истечения TTL. Единый writer — единая точка инвалидации,
    вместо дублирования DELETE у каждого вызывающего отдельно. Локальный
    import и graceful no-op: core/ не должен падать, если miniapp backend
    ещё не поднят в этом процессе (напр. скрипты/тесты)."""
    try:
        import sqlite3
        from miniapp.backend import cache as _cache
        from miniapp.backend.routes.weather import _init_weather_cache
        _init_weather_cache()
        con = sqlite3.connect(_cache._DB_PATH)
        try:
            con.execute("DELETE FROM weather_cache WHERE tg_id = ?", (tg_id,))
            con.commit()
        finally:
            con.close()
    except Exception as e:
        logger.warning("_invalidate_weather_cache(%s) failed: %s", tg_id, e)
