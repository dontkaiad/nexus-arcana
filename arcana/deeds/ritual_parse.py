"""Reading a message about a ritual, and the card of what would be written (ADR-0083). Writes nothing."""
from __future__ import annotations

import json
from typing import Callable, List, Optional

from arcana.repos.rituals_repo import goal_label, place_label
from core import claude_client

PAYMENT_SOURCE_MAP = {
    "карта": "💳 Карта",
    "наличные": "💵 Наличные",
    "бартер": "🔄 Бартер",
}

PARSE_RITUAL_SYSTEM = (
    "Извлеки данные ритуала. Ответь ТОЛЬКО JSON без markdown:\n"
    '{"client_name": "имя ЗАКАЗЧИКА ритуала или null", '
    '"subject_name": "имя человека, НА которого направлен ритуал (цель '
    'приворота/защиты/чистки), в именительном падеже, или null — НЕ путай '
    'с client_name (кто заказал)", '
    '"name": "название", '
    '"goal": "привлечение|защита|очищение|любовь|финансы|деструктив|развязка|приворот|другое или null", '
    '"place": "дома|лес|погост|перекрёсток|церковь|водоём|поле|другое или null", '
    '"consumables": "расходники строкой", "consumables_cost": число, '
    '"duration_min": число, "offerings": "подношения", "offerings_cost": число, '
    '"forces": "силы", "structure": "последовательность", '
    '"notes": "заметки или null", '
    '"amount": число, "paid": число, '
    '"payment_source": "карта|наличные|бартер или null", '
    '"needs_clarification": true|false}\n\n'
    "Толерантно к опечаткам в типах ритуалов:\n"
    "- 'финансковый', 'финансовое' → 'финансы'\n"
    "- 'люберый', 'любовное' → 'любовь'\n"
    "- 'очистка', 'чистка', 'почистить' → 'очищение'\n"
    "- 'развязать', 'разрыв' → 'развязка'\n"
    "- 'приворот', 'приворожить' → 'приворот'\n"
    "- 'защитить', 'оберег' → 'защита'\n"
    "- 'привлечь' → 'привлечение'\n"
    "- 'порча', 'наведение' → 'деструктив'\n\n"
    "Если ввод слишком короткий или неясный (нет описания структуры/сил/"
    "подробностей, только тема) — установи needs_clarification=true. "
    "name и goal попробуй извлечь даже из короткого ввода. "
    "Иначе needs_clarification=false."
)


async def parse(text: str, *, ask_claude: Optional[Callable] = None) -> Optional[dict]:
    """What the model read in a message about a ritual. None: no JSON came. Nothing is written."""
    ask_claude = ask_claude or claude_client.ask_claude
    raw = await ask_claude(text, system=PARSE_RITUAL_SYSTEM, max_tokens=600, role="parse", temperature=0)
    try:
        raw = raw.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
        return json.loads(raw)
    except Exception:
        return None


def fields(data: dict) -> dict:
    """The parsed message as the fields of `save`, without the date, the client and the owner."""
    source = data.get("payment_source") or None
    offerings_cost = float(data.get("offerings_cost") or 0)
    return {
        "name": data.get("name", "Ритуал"),
        "consumables": data.get("consumables") or "",
        "consumables_cost": float(data.get("consumables_cost") or 0),
        "duration_min": float(data.get("duration_min") or 0),
        "offerings": data.get("offerings") or "",
        "forces": data.get("forces") or "",
        "structure": data.get("structure") or "",
        "amount": float(data.get("amount") or 0),
        "paid": float(data.get("paid") or 0),
        "goal": data.get("goal") or None,
        "place": data.get("place") or None,
        "notes": data.get("notes") or None,
        "payment_source": PAYMENT_SOURCE_MAP.get((source or "").lower(), source) if source else None,
        "offerings_cost": offerings_cost if offerings_cost > 0 else None,
    }


def card(got: dict, *, client_name: Optional[str], day: str, head: str = "🕯️ Ритуал записан!") -> List[str]:
    """The lines of a ritual's card, from `fields`."""
    lines = [head, f"🔮 {got['name']}"]
    parts = [x for x in (goal_label(got["goal"]) if got["goal"] else "",
                         place_label(got["place"]) if got["place"] else "") if x]
    if parts:
        lines.append(" · ".join(parts))
    lines.append(f"📅 {day}")
    lines.append(f"👥 {'Клиентский · ' + client_name if client_name else 'Личный'}")
    if got["amount"]:
        money = f"💰 {int(got['amount'])}₽"
        debt = max(0, got["amount"] - got["paid"])
        if debt > 0:
            money += f" · ⚠️ долг {int(debt)}₽"
        lines.append(money)
    return lines
