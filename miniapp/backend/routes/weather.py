"""miniapp/backend/routes/weather.py — GET /api/weather."""
from __future__ import annotations

import logging
import re
import sqlite3
import time
from typing import Any, List, Optional

import httpx
from fastapi import APIRouter, Body, Depends

from core.claude_client import ask_claude
from core.config import config
from core.repos.pg_memory_repo import PgMemoryRepo
from core.user_manager import get_user_id

from miniapp.backend import cache as _cache
from miniapp.backend.auth import current_user_id

logger = logging.getLogger("miniapp.weather")

router = APIRouter()

_memory_repo = PgMemoryRepo()


TZ_TO_CITY = {
    "Europe/Moscow": "Moscow",
    "Europe/Saint_Petersburg": "Saint Petersburg",
    "Europe/London": "London",
    "Asia/Istanbul": "Istanbul",
    "Asia/Tbilisi": "Tbilisi",
    "Asia/Yerevan": "Yerevan",
    "Asia/Bangkok": "Bangkok",
    "Asia/Dubai": "Dubai",
    "Europe/Berlin": "Berlin",
    "Europe/Paris": "Paris",
    "Europe/Amsterdam": "Amsterdam",
    "Europe/Rome": "Rome",
    "Europe/Madrid": "Madrid",
    "America/New_York": "New York",
    "America/Los_Angeles": "Los Angeles",
    "Asia/Tokyo": "Tokyo",
    "Asia/Shanghai": "Shanghai",
}


WMO_CODES = {
    0: ("clear", "Ясно"),
    1: ("clear", "В основном ясно"),
    2: ("cloudy", "Переменная облачность"),
    3: ("cloudy", "Пасмурно"),
    45: ("fog", "Туман"),
    48: ("fog", "Иней"),
    51: ("rain", "Морось"),
    53: ("rain", "Морось"),
    55: ("rain", "Сильная морось"),
    61: ("rain", "Дождь"),
    63: ("rain", "Дождь"),
    65: ("rain", "Сильный дождь"),
    71: ("snow", "Снег"),
    73: ("snow", "Снег"),
    75: ("snow", "Сильный снег"),
    77: ("snow", "Снежные зёрна"),
    80: ("rain", "Ливень"),
    81: ("rain", "Ливень"),
    82: ("rain", "Сильный ливень"),
    85: ("snow", "Снегопад"),
    86: ("snow", "Снегопад"),
    95: ("rain", "Гроза"),
    96: ("rain", "Гроза с градом"),
    99: ("rain", "Сильная гроза"),
}


_CACHE_TTL = 10 * 60  # 10 минут (issue #70: чтобы смена локации подхватывалась быстро)


def _init_weather_cache() -> None:
    con = sqlite3.connect(_cache._DB_PATH)
    try:
        con.execute(
            "CREATE TABLE IF NOT EXISTS weather_cache ("
            "tg_id INTEGER PRIMARY KEY, "
            "city TEXT, temp INTEGER, code INTEGER, "
            "kind TEXT, description TEXT, tip TEXT, "
            "updated_at INTEGER)"
        )
        # миграция: добавить tip если таблица уже существует без него
        try:
            con.execute("ALTER TABLE weather_cache ADD COLUMN tip TEXT")
        except sqlite3.OperationalError:
            pass
        con.commit()
    finally:
        con.close()


def _cached(tg_id: int) -> Optional[dict]:
    _init_weather_cache()
    con = sqlite3.connect(_cache._DB_PATH)
    try:
        row = con.execute(
            "SELECT city, temp, code, kind, description, tip, updated_at "
            "FROM weather_cache WHERE tg_id = ?",
            (tg_id,),
        ).fetchone()
    finally:
        con.close()
    if not row:
        return None
    updated = row[6] or 0
    if time.time() - updated > _CACHE_TTL:
        return None
    return {
        "city": row[0], "temp": row[1], "code": row[2],
        "kind": row[3], "description": row[4], "tip": row[5],
    }


def _store(tg_id: int, data: dict) -> None:
    _init_weather_cache()
    con = sqlite3.connect(_cache._DB_PATH)
    try:
        con.execute(
            "INSERT OR REPLACE INTO weather_cache "
            "(tg_id, city, temp, code, kind, description, tip, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (tg_id, data["city"], data["temp"], data["code"],
             data["kind"], data["description"], data.get("tip"), int(time.time())),
        )
        con.commit()
    finally:
        con.close()


async def _generate_tip(kind: str, temp: int, description: str) -> str:
    prompt = (
        f"Погода сейчас: {description}, {temp}°C.\n"
        "Напиши один короткий совет на день (5–8 слов, строчными буквами, без точки в конце, без смайлов). "
        "Совет — практический: что надеть, взять с собой или учесть. Только сам совет, без вводных слов."
    )
    tip = await ask_claude(prompt, role="wellbeing", max_tokens=60, temperature=0.5)
    return tip.strip().rstrip(".!").lower() if tip else ""


async def _llm_normalize_city(raw_city: str) -> Optional[str]:
    """Резервная канонизация имени города, когда открытый геокодинг не нашёл
    `raw_city` как есть (частая причина — сырой русский падеж или город вне
    хардкод-списков _CITY_PREFIXES/CITY_TZ). Возвращает англ. имя для
    Open-Meteo или None если Haiku сам не уверен — не выдумываем город."""
    system = (
        "Тебе дают возможно склонённое/русское название города или региона. "
        "Ответь ТОЛЬКО каноничным названием этого города на английском (как для "
        "геокодинга погоды), без пояснений. Если это не похоже на реальный "
        "город или ты не уверен — ответь ровно 'unknown'."
    )
    try:
        raw = await ask_claude(raw_city, system=system, max_tokens=20,
                                role="parse", temperature=0)
        name = raw.strip().strip(".,!?\"'")
        if not name or name.lower() == "unknown":
            return None
        return name
    except Exception as e:
        logger.warning("_llm_normalize_city(%r) failed: %s", raw_city, e)
        return None


# Явные координаты для городов, чьё имя геокодингу открывает лотерею — либо
# склонённая форма промахивается мимо базы («Гае» → геокодинг матчит "Гаери"
# в Буркина-Фасо, «Гая» → пусто → Haiku-фоллбэк угадывает "Gaya", Индия),
# либо само название неоднозначно даже в именительном (5 сёл «Гай» в РФ —
# open-meteo возвращает первым нужное только по счастливой сортировке по
# населению). core/location.py:CITY_TZ ограничивает ключи "гай"/"гае" — там
# substring-матч идёт по СЫРОМУ тексту сообщения, где "гая"/"гаю" ловят
# "помогаю"/"пугая" и т.п. Здесь input — уже вычлененное
# _extract_city_from_text одно слово (startswith), не сырой текст, так что
# "гая"/"гаю" безопасны и добавлены тоже. Пропускаем геокодинг совсем — идём
# прямиком в forecast по координатам.
_KNOWN_COORDS = {
    "гай": (51.47274, 58.45155, "Гай"),
    "гае": (51.47274, 58.45155, "Гай"),
    "гая": (51.47274, 58.45155, "Гай"),
    "гаю": (51.47274, 58.45155, "Гай"),
}


def _known_coords(city: str) -> Optional[tuple]:
    key = (city or "").strip().lower()
    for prefix, coords in _KNOWN_COORDS.items():
        if key.startswith(prefix):
            return coords
    return None


async def _fetch_by_coords(client: httpx.AsyncClient, lat: float, lon: float, display_name: str) -> dict:
    fc_r = await client.get(
        "https://api.open-meteo.com/v1/forecast",
        params={
            "latitude": lat, "longitude": lon,
            "current": "temperature_2m,weather_code",
        },
    )
    cur = (fc_r.json() or {}).get("current") or {}
    code = int(cur.get("weather_code", 0))
    kind, desc = WMO_CODES.get(code, ("clear", "—"))
    return {
        "city": display_name,
        "temp": round(float(cur.get("temperature_2m", 0))),
        "code": code,
        "kind": kind,
        "description": desc,
    }


async def _fetch_openmeteo(city: str) -> Optional[dict]:
    try:
        async with httpx.AsyncClient(timeout=5) as client:
            known = _known_coords(city)
            if known:
                lat, lon, display_name = known
                return await _fetch_by_coords(client, lat, lon, display_name)

            geo_r = await client.get(
                "https://geocoding-api.open-meteo.com/v1/search",
                params={"name": city, "count": 1, "language": "ru"},
            )
            results = (geo_r.json() or {}).get("results") or []
            if not results:
                return None
            loc = results[0]
            lat, lon = loc["latitude"], loc["longitude"]

            data = await _fetch_by_coords(client, lat, lon,
                                           # Показываем каноничное имя из геокодинга, не то что
                                           # передали на вход — иначе склонённая/сырая строка
                                           # ("Уфе") утекает в UI даже когда геокодинг отработал.
                                           loc.get("name") or city)
            return data
    except Exception as e:
        logger.warning("openmeteo fetch failed for %s: %s", city, e)
        return None


# Префиксы для матча русских падежей: "питер", "питере", "питера"...
_CITY_PREFIXES = [
    ("санкт-петербург", "Saint Petersburg"),
    ("санкт петербург", "Saint Petersburg"),
    ("петербург",       "Saint Petersburg"),
    ("питер",           "Saint Petersburg"),
    ("спб",             "Saint Petersburg"),
    ("москв",           "Moscow"),
    ("мск",             "Moscow"),
    ("уф",              "Ufa"),
    ("екатеринбург",    "Yekaterinburg"),
    ("екб",             "Yekaterinburg"),
    ("новосибирск",     "Novosibirsk"),
    ("казан",           "Kazan"),
    ("самар",           "Samara"),
    ("сочи",            "Sochi"),
    ("краснодар",       "Krasnodar"),
    ("тул",             "Tula"),
    ("тбилис",          "Tbilisi"),
    ("батум",           "Batumi"),
    ("ереван",          "Yerevan"),
    # Турция (issue #70: «в Алании» / «в Турции» отдавали сырое склонение)
    ("стамбул",         "Istanbul"),
    ("анталь",          "Antalya"),
    ("аланьи",          "Alanya"),
    ("аланью",          "Alanya"),
    ("аланье",          "Alanya"),
    ("алани",           "Alanya"),
    ("измир",           "Izmir"),
    ("бодрум",          "Bodrum"),
    ("кемер",           "Kemer"),
    ("фетхие",          "Fethiye"),
    ("мерсин",          "Mersin"),
    ("анкара",          "Ankara"),
    ("турци",           "Istanbul"),  # fallback страна→крупнейший город
    # Кипр / Израиль
    ("ларнак",          "Larnaca"),
    ("лимасол",         "Limassol"),
    ("никос",           "Nicosia"),
    ("кипр",            "Nicosia"),
    ("тель-авив",       "Tel Aviv"),
    ("иерусалим",       "Jerusalem"),
    ("израил",          "Tel Aviv"),
    ("бангкок",         "Bangkok"),
    ("дубай",           "Dubai"),
    ("берлин",          "Berlin"),
    ("париж",           "Paris"),
    ("амстердам",       "Amsterdam"),
    ("рим",             "Rome"),
    ("мадрид",          "Madrid"),
    ("нью-йорк",        "New York"),
    ("нью йорк",        "New York"),
    ("лос-анджелес",    "Los Angeles"),
    ("токио",           "Tokyo"),
    ("шанхай",          "Shanghai"),
    ("лондон",          "London"),
]

# стоп-слова, которые иногда остаются после парсинга — не города
_STOPWORDS = {"в", "во", "из", "на", "и", "я", "мы", "живу", "живём", "сейчас", "сегодня"}


def _normalize_city(raw: str) -> Optional[str]:
    """Нормализация города: падежи РФ-городов → канон для Open-Meteo."""
    if not raw:
        return None
    cleaned = raw.strip().strip(".,!?;:\"'()[]").strip()
    if not cleaned:
        return None
    key = cleaned.lower()
    if key in _STOPWORDS:
        return None
    for prefix, canonical in _CITY_PREFIXES:
        if key.startswith(prefix):
            return canonical
    return cleaned


def _extract_city_from_text(text: str) -> Optional[str]:
    """Достаём название города из произвольного текста."""
    if not text:
        return None
    t = text.strip()
    # «город: СПб» / «локация: Питер» — берём хвост после двоеточия
    if ":" in t:
        tail = t.split(":", 1)[1].strip()
        if tail:
            # «город: СПб» is the city itself; «Кай: живёт в Санкт-Петербурге» is a sentence to read on
            known = _city_in_text(tail)
            if known:
                return known
            if len(tail.split()) <= 2:
                return _normalize_city(tail)
            t = tail
    # «живу в СПб» / «сейчас в Питере»
    words = t.split()
    for i, w in enumerate(words[:-1]):
        if w.lower() in {"в", "во", "из", "на"}:
            candidate = words[i + 1]
            norm = _normalize_city(candidate)
            if norm:
                return norm
    # сам текст — короткое название («СПб», «Moscow»)
    if len(words) <= 3:
        return _normalize_city(t)
    return None


async def _resolve_city_from_memory(tg_id: int, user_id: str) -> Optional[str]:
    """Ищем город в Памяти (PG): exact-key override → fuzzy-скан find_recent.

    issue #70: сначала проверяем явные ключи city_{tg_id} / location_{tg_id}
    (override от POST /api/weather/city), потом — full scan с сортировкой по
    updated_at DESC, чтобы свежая запись побеждала старую.
    """
    # 1) Явный override (точный матч, не ilike)
    for key in (f"city_{tg_id}", f"location_{tg_id}"):
        mems = await _memory_repo.find_by_exact_key(key, user_id)
        if mems:
            raw = mems[0].fact
            city = _extract_city_from_text(raw) or _normalize_city(raw)
            if city:
                logger.info("resolve_city[%s]: override key=%s → %s", tg_id, key, city)
                return city

    # 2) Full scan актуальных записей юзера
    memories_list = await _memory_repo.find_recent(
        is_current=True, user_id=user_id, page_size=200
    )

    # «живу в Питере» / «Кай живёт в Санкт-Петербурге» — the newest such fact names where she lives; a city she only
    # likes or visits («любит Казань», «часто бывает в Москве») never wins over it
    lives = _lives_in(memories_list)
    if lives:
        logger.info("resolve_city[%s]: lives in → %s", tg_id, lives)
        return lives

    logger.info("resolve_city[%s]: scanning %d memory records", tg_id, len(memories_list))

    city_keys = ("город", "city", "локация", "location", "живу")
    city_text_markers = ("город", "живу", "Питер", "СПб", "Москва", "Мск")

    # (priority, updated_at, key_text, fact_text)
    candidates: List = []
    for mem in memories_list:
        text = mem.fact
        key_text = mem.key
        if not text:
            continue
        key_lower = key_text.lower()
        text_lower = text.lower()
        if any(m in key_lower for m in city_keys):
            candidates.append((0, mem.updated_at or "", key_text, text))
        elif any(m.lower() in text_lower for m in city_text_markers):
            candidates.append((1, mem.updated_at or "", key_text, text))

    # Two-stable-sort: updated_at DESC внутри каждого приоритета
    candidates.sort(key=lambda x: x[1], reverse=True)  # updated_at DESC
    candidates.sort(key=lambda x: x[0])                 # priority ASC (stable)

    for prio, _updated, key_text, text in candidates[:10]:
        logger.info("resolve_city[%s]: candidate prio=%d key=%r text=%r",
                    tg_id, prio, key_text, text)
        city = _extract_city_from_text(text)
        if city:
            logger.info("resolve_city[%s]: resolved → %s", tg_id, city)
            return city

    logger.info("resolve_city[%s]: no city found in %d records", tg_id, len(memories_list))
    return None


async def weather_without_tip(tg_id: int) -> Optional[dict]:
    """The weather where the owner is, for the Atelier: the widget's cache when fresh, else Open-Meteo directly.
    No advice line, so no model call; nothing is stored, the widget's own cache keeps its tip. None when unknown."""
    keep = ("city", "temp", "code", "kind", "description")
    cached = _cached(tg_id)
    if cached and not cached.get("error"):
        return {k: cached[k] for k in keep if k in cached}
    user_id = (await get_user_id(tg_id)) or ""
    found = await _resolve_city_from_memory(tg_id, user_id)
    tz_mems = await _memory_repo.find_by_exact_key(f"tz_{tg_id}", user_id)
    tz_raw = tz_mems[0].fact if tz_mems else ""
    by_tz = TZ_TO_CITY.get((tz_raw or "Europe/Moscow").strip(), "Moscow")
    # a memory fact often comes whole («Кай: живёт в Санкт-Петербурге»): a known city inside it is the city; when
    # nothing geocodes, the time zone's city stands in, so the screen gets the weather without a model call
    for city in dict.fromkeys(c for c in (_city_in_text(found), found, by_tz) if c):
        data = await _fetch_openmeteo(city)
        if data:
            return {k: data[k] for k in keep if k in data}
    logger.warning("atelier weather[%s]: no city geocoded", tg_id)
    return None


_LIVES = re.compile(r"(^|\W)(живу|живёт|живет|живём|живем|проживает|проживаю)(\W|$)", re.IGNORECASE)


def _lives_in(memories: List[Any]) -> Optional[str]:
    """The known city of the newest current fact about the owner herself (not a person or a cat of hers) that says
    where she lives."""
    own = (m for m in memories if m.fact and getattr(m, "person_id", None) is None and getattr(m, "cat_id", None) is None
           and getattr(m, "review_status", "confirmed") != "rejected")
    facts = sorted((m for m in own if _LIVES.search(m.fact)),
                   key=lambda m: str(m.updated_at or ""), reverse=True)
    for mem in facts:
        city = _city_in_text(mem.fact.split(":", 1)[-1])
        if city:
            return city
    return None


def _city_in_text(text: Optional[str]) -> Optional[str]:
    """The first known Russian city named anywhere in a text («…живёт в Санкт-Петербурге» → «Санкт-Петербург»)."""
    for word in re.findall(r"[\w-]+", (text or "").lower()):
        for prefix, canonical in _CITY_PREFIXES:
            if word.startswith(prefix):
                return canonical
    return None


@router.get("/weather/debug")
async def weather_debug(tg_id: int = Depends(current_user_id)) -> dict:
    """wave8.11: диагностика — показывает откуда резолвится город."""
    user_id = (await get_user_id(tg_id)) or ""
    resolved = await _resolve_city_from_memory(tg_id, user_id)
    tz_mems = await _memory_repo.find_by_exact_key(f"tz_{tg_id}", user_id)
    tz_raw = tz_mems[0].fact if tz_mems else ""
    return {
        "tg_id": tg_id,
        "user_id": user_id,
        "resolved_city": resolved,
        "tz_memory": tz_raw,
        "fallback_city": TZ_TO_CITY.get((tz_raw or "Europe/Moscow").strip(), "Moscow"),
    }


@router.get("/weather")
async def get_weather(tg_id: int = Depends(current_user_id)) -> dict:
    try:
        cached = _cached(tg_id)
        if cached:
            return cached

        user_id = (await get_user_id(tg_id)) or ""
        city = await _resolve_city_from_memory(tg_id, user_id)
        source = "memory"
        if not city:
            tz_mems = await _memory_repo.find_by_exact_key(f"tz_{tg_id}", user_id)
            tz_raw = tz_mems[0].fact if tz_mems else ""
            tz = (tz_raw or "Europe/Moscow").strip()
            city = TZ_TO_CITY.get(tz, "Moscow")
            source = f"tz_fallback({tz})"
        logger.info("weather[%s]: city=%s source=%s", tg_id, city, source)

        data = await _fetch_openmeteo(city)
        if not data:
            # Геокодинг не нашёл `city` как есть — частая причина: сырой
            # склонённый текст ("Уфе") или город вне _CITY_PREFIXES.
            # Просим Haiku канонизировать имя (англ., как для weather API)
            # и пробуем ещё раз, вместо того чтобы сразу молча падать в
            # 0°/clear — это и есть "нишевый город" из жалобы: справочник
            # не всеобъемлющий, LLM обычно знает город даже без него.
            normalized = await _llm_normalize_city(city)
            if normalized and normalized.lower() != city.lower():
                logger.info("weather[%s]: geocoding miss for %r, retrying as %r", tg_id, city, normalized)
                data = await _fetch_openmeteo(normalized)
            if not data:
                return {"city": city, "temp": 0, "code": 0, "kind": "clear",
                        "description": "—", "tip": "", "error": "fetch_failed"}

        data["tip"] = await _generate_tip(data["kind"], data["temp"], data["description"])
        _store(tg_id, data)
        return data
    except Exception:
        logger.exception("weather[%s] failed", tg_id)
        return {"city": "—", "temp": 0, "code": 0, "kind": "clear",
                "description": "—", "error": "internal"}


@router.post("/weather/refresh")
async def refresh_weather(tg_id: int = Depends(current_user_id)) -> dict:
    """wave8.11: сброс кэша погоды без указания города."""
    _init_weather_cache()
    con = sqlite3.connect(_cache._DB_PATH)
    try:
        con.execute("DELETE FROM weather_cache WHERE tg_id = ?", (tg_id,))
        con.commit()
    finally:
        con.close()
    return {"ok": True}


@router.post("/weather/city")
async def set_weather_city(
    tg_id: int = Depends(current_user_id),
    payload: dict = Body(...),
) -> dict:
    """wave8.9 / #170: пользователь задаёт свой город.

    Пишем ОБА поля локации (city_ + tz_) через единый writer core.location, чтобы
    часовой пояс задач не отставал от погоды. Если город вне справочника —
    graceful: сохраняем city_ (погода найдёт), tz не трогаем, логируем.
    """
    from core.location import resolve_offset, set_user_location
    from core.tz_change import change_user_tz, tz_change_reply

    city = (payload.get("city") or "").strip()
    if not city:
        return {"ok": False, "error": "city_empty"}
    user_id = (await get_user_id(tg_id)) or ""

    offset, _matched = resolve_offset(city)
    moved = 0
    message = ""
    if offset is None:
        # Город вне справочника: пишем только city_ (погода найдёт), пояс не трогаем и данные не двигаем.
        await set_user_location(tg_id, offset=None, city=city, user_id=user_id)
        logger.info("set_weather_city[%s]: город %r вне справочника CITY_TZ — tz не изменён", tg_id, city)
    else:
        # ТОТ ЖЕ путь, что у бота и /tz: пояс + город + перенос данных (core/tz_change.py).
        res = await change_user_tz(tg_id, offset=offset, city=city, user_id=user_id)
        moved, message = res.recurring_moved, tz_change_reply(res)

    con = sqlite3.connect(_cache._DB_PATH)
    try:
        con.execute("DELETE FROM weather_cache WHERE tg_id = ?", (tg_id,))
        con.commit()
    finally:
        con.close()
    return {"ok": True, "city": city, "tz": offset, "moved_recurring": moved, "message": message}
