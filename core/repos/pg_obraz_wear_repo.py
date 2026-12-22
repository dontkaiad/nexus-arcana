"""core/repos/pg_obraz_wear_repo.py — the wear log («Надела») and a random look by filters (Atelier).

Sync SQLAlchemy Core like pg_obraz_repo; async callers wrap calls in asyncio.to_thread.
Every function takes the owner `user_id` first and never reads or marks another owner's rows.
Raises ValueError on bad input and pg_obraz_repo.NotFound when a referenced row is not the owner's. No LLM here.
"""
from __future__ import annotations

import random
import re
from datetime import date, timedelta
from decimal import Decimal
from typing import Any, Dict, Iterable, List, Optional

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from core.db import get_engine
from core.repos import pg_obraz_repo as repo
from core.repos.obraz_tables import SEASONS, obraz_items as items_t, obraz_looks as looks_t, obraz_wears as wears_t

REPEAT_GAP_DEFAULT = 7          # days a thing rests after it was worn, unless the caller says otherwise
REPEAT_GAP_MAX = 365
RECENT_ROWS = 10                # wear dates shown on a card

# weather code → word stems a look's text is matched against; the words stay free text in the look
WEATHER = {
    "cold": ("холод", "мороз", "зим"),
    "cool": ("прохлад", "межсезон", "ветр", "ветер"),
    "warm": ("тепл",),
    "hot": ("жар", "зной", "пекл"),
    "rain": ("дожд", "ливн", "сыро", "слякот"),
}

_DEGREES = re.compile(r"([+-]?)\s*(\d{1,2})(?!\d)")
TEMP_SLACK = 1                  # a degree either side of a look's range still fits it


def temp_range(text: Any) -> Optional[tuple]:
    """A look's temperatures from its own words: «от 0 до -5» → (-5, 0), «-10 и ниже» → (-99, -10), «+20 и выше» →
    (20, 99), one figure alone → three degrees around it. None when the text names no degrees."""
    t = _fold(text).replace("−", "-").replace("–", "-")
    nums = [int(sign + n) for sign, n in _DEGREES.findall(t)]
    if not nums:
        return None
    if len(nums) >= 2:
        return min(nums[:2]), max(nums[:2])
    if "ниже" in t or "меньше" in t:
        return -99, nums[0]
    if "выше" in t or "больше" in t:
        return nums[0], 99
    return nums[0] - 3, nums[0] + 3


def fits_temp(look: Dict[str, Any], temp: Optional[float]) -> bool:
    found = temp_range(look.get("weather"))
    return temp is not None and found is not None and found[0] - TEMP_SLACK <= temp <= found[1] + TEMP_SLACK


_ENDING = re.compile(r"(ами|ями|ого|его|ому|ему|ыми|ими|ов|ев|ей|ой|ий|ый|ая|яя|ое|ее|ые|ие|ам|ям|ах|ях|ом|ем|ую|юю|"
                     r"ы|и|а|я|у|ю|е|о|ь|й)$")


def _fold(value: Any) -> str:
    return str(value or "").casefold().replace("ё", "е")


def stem(word: str) -> str:
    """A crude Russian stem, enough for «лес» / «лесу» / «лесной» to meet: a short word is kept whole."""
    word = _fold(word)
    if len(word) < 4:
        return word
    cut = _ENDING.sub("", word)
    return cut if len(cut) >= 3 else word


def stems(text: str) -> List[str]:
    return [stem(w) for w in re.findall(r"[\w-]+", _fold(text)) if len(w) >= 2]


def _gap(value: Optional[int]) -> int:
    gap = REPEAT_GAP_DEFAULT if value is None else int(value)
    if gap < 0 or gap > REPEAT_GAP_MAX:
        raise ValueError("bad repeat gap")
    return gap


# ── the wear log ─────────────────────────────────────────────────────────────

def _wear_row(conn, user_id: str, item_id: int, worn_on: date) -> Dict[str, Any]:
    return repo._row(conn.execute(select(wears_t).where(
        wears_t.c.user_id == user_id, wears_t.c.item_id == item_id, wears_t.c.worn_on == worn_on)).one())


def _mark(conn, user_id: str, item_id: int, worn_on: date, look_id: Optional[int]) -> Dict[str, Any]:
    conn.execute(pg_insert(wears_t).values(user_id=user_id, item_id=item_id, worn_on=worn_on, look_id=look_id)
                 .on_conflict_do_nothing(constraint="uq_obraz_wears_item_day"))
    return _wear_row(conn, user_id, item_id, worn_on)


def _check_day(worn_on: date, today: date) -> date:
    if not isinstance(worn_on, date):
        raise ValueError("bad date")
    if worn_on > today:
        raise ValueError("cannot be worn in the future")
    return worn_on


def mark_worn(user_id: str, item_id: int, worn_on: date, today: date) -> Dict[str, Any]:
    """The owner wore a thing on `worn_on`. A second mark on the same day returns the first one."""
    _check_day(worn_on, today)
    with get_engine().begin() as c:
        item = c.execute(select(items_t.c.state).where(items_t.c.id == item_id, items_t.c.user_id == user_id)).first()
        if item is None:
            raise repo.NotFound("item")
        if item.state != "owned":
            raise ValueError("only an owned thing can be worn")
        return _mark(c, user_id, item_id, worn_on, None)


def unmark(user_id: str, wear_id: int) -> bool:
    with get_engine().begin() as c:
        return bool(c.execute(delete(wears_t).where(wears_t.c.id == wear_id, wears_t.c.user_id == user_id)).rowcount)


def mark_look_worn(user_id: str, look_id: int, worn_on: date, today: date) -> Dict[str, Any]:
    """Every owned thing of a look is marked worn; things to buy and free-text lines are skipped and counted."""
    _check_day(worn_on, today)
    look = next((row for row in repo.list_looks(user_id) if row["id"] == look_id), None)
    if look is None:
        raise repo.NotFound("look")
    ids = list(dict.fromkeys(e["item"]["id"] for e in look["entries"] if e["item"] and e["item"]["state"] == "owned"))
    if not ids:
        raise ValueError("nothing in the look to wear")
    with get_engine().begin() as c:
        for item_id in ids:
            _mark(c, user_id, item_id, worn_on, look_id)
    return {"look_id": look_id, "worn_on": worn_on.isoformat(), "marked": ids, "skipped": len(look["entries"]) - len(ids)}


def last_worn(user_id: str, item_ids: Optional[Iterable[int]] = None) -> Dict[int, date]:
    """item id → the last day it was worn."""
    q = (select(wears_t.c.item_id, func.max(wears_t.c.worn_on).label("last"))
         .where(wears_t.c.user_id == user_id).group_by(wears_t.c.item_id))
    if item_ids is not None:
        q = q.where(wears_t.c.item_id.in_(list(item_ids)))
    with get_engine().connect() as c:
        return {r.item_id: r.last for r in c.execute(q)}


def wear_counts(user_id: str) -> Dict[int, Dict[str, Any]]:
    """item id → {count, last}: how many days it was worn and the last of them; things never worn are absent."""
    q = (select(wears_t.c.item_id, func.count().label("count"), func.max(wears_t.c.worn_on).label("last"))
         .where(wears_t.c.user_id == user_id).group_by(wears_t.c.item_id))
    with get_engine().connect() as c:
        return {r.item_id: {"count": r.count, "last": r.last} for r in c.execute(q)}


def wears_of(user_id: str, item: Dict[str, Any], today: date) -> Dict[str, Any]:
    """The wear block of a card. `item` is a card from pg_obraz_repo.item_card (its `cost` is used).

    `per_wear` is the paid price in rubles divided by the number of wears, only for an owned thing with a paid
    price that converts to rubles; `per_wear_approx` says the price was in another currency."""
    own = (wears_t.c.user_id == user_id, wears_t.c.item_id == item["id"])
    with get_engine().connect() as c:
        count, last = c.execute(select(func.count(), func.max(wears_t.c.worn_on)).where(*own)).one()
        recent = [{"id": r.id, "worn_on": r.worn_on.isoformat(), "look_id": r.look_id} for r in c.execute(
            select(wears_t).where(*own).order_by(wears_t.c.worn_on.desc()).limit(RECENT_ROWS))]
    cost = item.get("cost") or {}
    per_wear = None
    if count and item.get("state") == "owned" and item.get("purchase_price") is not None and cost.get("rub") is not None:
        per_wear = (Decimal(cost["rub"]) / count).quantize(Decimal("1"))
    return {
        "count": count,
        "last_worn_on": last.isoformat() if last else None,
        "days_since": (today - last).days if last else None,
        "recent": recent,
        "per_wear": per_wear,
        "per_wear_approx": bool(per_wear is not None and cost.get("currency") != repo.HOME_CURRENCY),
    }


# ── a random look by filters ─────────────────────────────────────────────────

def _wearable(look: Dict[str, Any]) -> bool:
    """Every thing the look names is at hand: no line points to something to buy, archived or decided against."""
    for entry in look["entries"]:
        if entry["item"] is not None:
            if entry["item"]["state"] != "owned":
                return False
        elif entry["purchase_no"] is not None:
            return False
    return any(entry["item"] is not None for entry in look["entries"])


def _mentions(look: Dict[str, Any], wanted: List[str], fields: Iterable[str]) -> bool:
    words = stems(" ".join(str(look.get(f) or "") for f in fields))
    return all(any(w.startswith(s) or (len(w) >= 4 and s.startswith(w)) for w in words) for s in wanted)


def _matches(look: Dict[str, Any], scenario: List[str], season: Optional[str], weather: Optional[str],
             temp: Optional[float] = None) -> bool:
    # a look without seasons is not tied to one; an occasion or weather is matched only where the look names it
    if season and look["seasons"] and season not in look["seasons"]:
        return False
    if scenario and not _mentions(look, scenario, ("scenario", "title", "notes")):
        return False
    if weather:
        # «от 0 до -5» in the look's weather is read as degrees; words («мороз», «тепло») still count
        text = " ".join(stems(" ".join(str(look.get(f) or "") for f in ("weather", "scenario", "notes"))))
        if not any(word in text for word in WEATHER[weather]) and not fits_temp(look, temp):
            return False
    elif temp is not None and not fits_temp(look, temp):
        return False
    return True


def random_look(user_id: str, today: date, *, scenario: Optional[str] = None, season: Optional[str] = None,
                weather: Optional[str] = None, gap: Optional[int] = None,
                rng: Optional[random.Random] = None, temp: Optional[float] = None) -> Dict[str, Any]:
    """A look to wear, chosen at random among those that fit the filters and can be worn now.

    A look whose things were worn within `gap` days rests; when every fitting look rests, the one rested longest
    is offered and `rested` is False. `look` is None when nothing fits: `matching` and `to_buy` say why."""
    if season is not None and season not in SEASONS:
        raise ValueError("bad season")
    if weather is not None and weather not in WEATHER:
        raise ValueError("bad weather")
    days = _gap(gap)
    wanted = stems(scenario or "")[:6]
    rng = rng or random.Random()
    if temp is not None and not -60 <= temp <= 60:
        raise ValueError("bad temp")
    fitting = [look for look in repo.list_looks(user_id) if _matches(look, wanted, season, weather, temp)]
    wearable = [look for look in fitting if _wearable(look)]
    worn = last_worn(user_id, {e["item"]["id"] for look in wearable for e in look["entries"] if e["item"]})
    since = today - timedelta(days=days)

    def last_of(look):
        dates = [worn[e["item"]["id"]] for e in look["entries"] if e["item"] and e["item"]["id"] in worn]
        return max(dates) if dates else None

    fresh = [look for look in wearable if (last_of(look) or date.min) <= since]
    if fresh:
        chosen, rested = rng.choice(fresh), True
    elif wearable:
        oldest = min(last_of(look) for look in wearable)
        chosen, rested = rng.choice([look for look in wearable if last_of(look) == oldest]), False
    else:
        chosen, rested = None, False
    recent = []
    if chosen is not None:
        recent = [{"item_id": e["item"]["id"], "name": e["item"]["name"], "worn_on": worn[e["item"]["id"]].isoformat()}
                  for e in chosen["entries"] if e["item"] and worn.get(e["item"]["id"], date.min) > since]
    return {"look": chosen, "rested": rested, "recent": recent, "gap": days,
            "matching": len(fitting), "wearable": len(wearable), "fresh": len(fresh), "to_buy": len(fitting) - len(wearable)}
