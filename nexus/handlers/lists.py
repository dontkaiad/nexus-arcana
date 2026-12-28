"""nexus/handlers/lists.py — хэндлеры 🗒️ Списки для ☀️ Nexus.

Мультиселект → группировка по категориям → свободный текст с ценами → бот считает остаток.
"""
from __future__ import annotations

import json
import logging
import re

from typing import Optional

from aiogram import Router
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton

from core import categories
from core import deeds
from core.claude_client import ask_claude
from core.repos.lists_repo import (
    _repo,
    CATEGORY_TO_FINANCE, LIST_CATEGORIES,
    pending_get, pending_set, pending_del,
)
from core.lists_parser import parse_buy_text, format_rub, format_expiry, match_sum_command
from core.list_classifier import extract_inventory_query
from nexus.handlers.utils import react
from core import pending_kv
from core.follow_up_rules import when_words
from core.location import get_user_tz
from core.record_card import Aside, plain, record_card, record_kb, say_in_place
from datetime import datetime, timedelta, timezone
from html import escape

logger = logging.getLogger("nexus.lists")
router = Router()

BOT_NAME = "☀️ Nexus"
HEADER = "🗒️ Списки · ☀️ Nexus"

# ── Haiku system prompts ─────────────────────────────────────────────────────

# NB: _PARSE_BUY_SYSTEM вынесен в core/lists_parser.py (общий с Arcana).

_PARSE_DONE_SYSTEM = (
    "Пользователь сообщает о совершённой покупке. Извлеки айтемы с ценами. "
    "Исправляй опечатки. Ответь ТОЛЬКО JSON без markdown.\n"
    "\nФормат единичной покупки:\n"
    '{"type":"list_done","items":[{"name":"молоко","price":89}],"category":"🍜 Продукты"}\n'
    "\nФормат пакетного чека (чек 4к привычки 1500 продукты 2500):\n"
    '{"type":"list_done_bulk","total":4000,"breakdown":[{"category":"привычки","amount":1500},{"category":"продукты","amount":2500}]}\n'
    "\nПравила:\n"
    "- 'купила молоко 89р' → list_done, items=[{name:'молоко', price:89}]\n"
    "- 'чек 4к привычки 1500 продукты 2500' → list_done_bulk\n"
    "- 'чек лента 2340 продукты' → list_done, items=[{name:'лента', price:2340}], category='🍜 Продукты'\n"
    "- к/тыс = ×1000: 4к=4000, 1.5к=1500\n"
)

#: слово после «занеси в инвентарь» → ключ категории из core.categories: (как в промпте, ключ, основы слова)
_HINTS = (
    ("лекарства/таблетки/аптечка", "health", ("лекарств", "таблетк", "аптечк")),
    ("еда/продукты/перекус", "food", ("еда", "еду", "продукт", "перекус")),
    ("химия/уборка/бытовая химия", "home", ("химия", "химию", "уборк", "быт")),
    ("косметика/уход", "beauty", ("косметик", "уход")),
    ("одежда", "clothes", ("одежд",)),
    ("инструменты/гаджеты", "tech", ("инструмент", "гаджет")),
    ("канцелярия/книги", "hobby", ("канцеляри", "книг")),
    ("прочее", "other", ()),
)

_PARSE_INV_SYSTEM = (
    "Пользователь добавляет один или несколько предметов в инвентарь (что есть дома). "
    "Извлеки ВСЕ позиции. Ответь ТОЛЬКО JSON без markdown:\n"
    '{"items":[{"name":"парацетамол","quantity":2,"note":"верхний ящик ванной","category":"🏥 Здоровье"}]}\n'
    "\nКатегории: " + ", ".join(LIST_CATEGORIES) + "\n"
    "Правила:\n"
    "- items: массив, всегда. Один предмет = массив из 1 элемента.\n"
    "- quantity: число, по умолчанию 1.\n"
    "- note: место хранения, бренд, детали, дозировка/форма (если есть).\n"
    '- expires: срок годности в ISO (YYYY-MM-DD), если в тексте «годен до …» / '
    '«срок годности …». «годен до 03.2027» → "2027-03-31" (конец месяца). '
    "Если срока нет — не добавляй поле.\n"
    "- Каждая строка многострочного ввода = ОТДЕЛЬНЫЙ item.\n"
    "- Первая строка вида «занеси в инвентарь <слово>», «добавь в инвентарь <слово>», "
    '«в инвентарь <слово>» — это МАРКЕР КАТЕГОРИИ, НЕ item. Применяй категорию ко ВСЕМ items.\n'
    "  Маппинг слов: " + "; ".join(f"{words} → {categories.get(key).stored}" for words, key, _ in _HINTS) + ".\n"
    "- Если первая строка просто «занеси в инвентарь» без категории — определяй категорию по содержимому каждой позиции отдельно.\n"
    "\nПримеры:\n"
    '1) "меновазин 2 шт\\nуголь 250мг 1 пачка 30шт" → '
    '{"items":[{"name":"меновазин","quantity":2,"category":"🏥 Здоровье"},'
    '{"name":"уголь","quantity":1,"note":"250мг, 30шт","category":"🏥 Здоровье"}]}\n'
    '2) "занеси в инвентарь лекарства\\nсироп солодки (немного)\\nрициниол базовый 30мл\\nзубные нити" → '
    '{"items":[{"name":"сироп солодки","quantity":1,"note":"немного","category":"🏥 Здоровье"},'
    '{"name":"рициниол базовый","quantity":1,"note":"30мл","category":"🏥 Здоровье"},'
    '{"name":"зубные нити","quantity":1,"category":"🏥 Здоровье"}]}\n'
    '3) "добавь в инвентарь продукты\\nгречка 1кг\\nмолоко 1л" → '
    '{"items":[{"name":"гречка","quantity":1,"note":"1кг","category":"🍜 Продукты"},'
    '{"name":"молоко","quantity":1,"note":"1л","category":"🍜 Продукты"}]}\n'
)


async def _checklist_task(title: str, user_id: str) -> str:
    """Дело, под которым живёт группа чеклиста; '' если не записалось."""
    return (await deeds.create(user_id=user_id, title=title, priority="Важно", category="💳 Прочее")).task_id


# Категория-хинты для regex-fallback'а (когда Haiku не справился).
_CATEGORY_HINTS: dict[str, str] = {stem: categories.get(key).stored for _, key, stems in _HINTS for stem in stems}

_INV_PREFIX_RE = re.compile(
    r"^\s*(?:занеси|занести|добавь|добавить|закинь|закинуть|положи|положить|"
    r"запиши|записать|внеси|внести)\s+(?:в\s+)?инвентар[ьея]?(?:\s+(?P<cat>[\w\s]+?))?\s*$",
    re.IGNORECASE,
)


def _category_from_hint(word: str) -> str:
    w = (word or "").lower()
    for stem, cat in _CATEGORY_HINTS.items():
        if stem in w:
            return cat
    return ""


# Парсер одной строки инвентаря вынесен в core/inv_line_parser.py
# (без цепочки core.claude_client → ANTHROPIC_API_KEY на импорте).
from core.inv_line_parser import (  # noqa: E402
    parse_inv_line as _parse_inv_line,
    extract_expiry,
)


def _fallback_split_inv_text(text: str) -> list[dict]:
    """Если Haiku не справился — разбиваем построчно.

    Первая строка вида «занеси в инвентарь [категория]» отбрасывается,
    но из неё вытаскиваем категорию-хинт. Каждая последующая непустая
    строка — отдельный item.

    Если префикса нет, но >=2 строк содержат фарм-маркер — дефолт-категория
    становится 🏥 Здоровье (а не 💳 Прочее).
    """
    # Импорт здесь, чтобы избежать циклов на верхнем уровне.
    from core.list_classifier import _PHARM_MARKER_RE

    lines = [l.strip() for l in (text or "").splitlines() if l.strip()]
    if not lines:
        return []
    category = "💳 Прочее"
    body_lines = lines
    m = _INV_PREFIX_RE.match(lines[0])
    if m:
        hint = (m.group("cat") or "").strip()
        if hint:
            category = _category_from_hint(hint) or "💳 Прочее"
        body_lines = lines[1:]
    if not body_lines:
        return []
    # Auto-detect: если префикса не было ИЛИ был но без явной категории,
    # и большинство строк = медицина — ставим 🏥 Здоровье.
    if category == "💳 Прочее":
        pharm_hits = sum(1 for ln in body_lines if _PHARM_MARKER_RE.search(ln))
        if pharm_hits >= 2:
            category = "🏥 Здоровье"
    items: list[dict] = []
    for ln in body_lines:
        parsed = _parse_inv_line(ln)
        if not parsed or not parsed["name"]:
            continue
        items.append({
            "name": parsed["name"],
            "quantity": parsed["quantity"],
            "note": parsed["note"],
            "category": category,
            "expiry": parsed.get("expiry", ""),
        })
    return items

_PARSE_INV_UPDATE_SYSTEM = (
    "Пользователь сообщает об изменении количества предмета. "
    "Извлеки данные. Ответь ТОЛЬКО JSON без markdown:\n"
    '{"item":"парацетамол","quantity":0}\n'
    "- 'закончился парацетамол' → quantity=0\n"
    "- 'осталась 1 пачка парацетамола' → quantity=1\n"
)

_PARSE_CHECK_SYSTEM = (
    "Пользователь создаёт чеклист. Извлеки данные. Ответь ТОЛЬКО JSON без markdown:\n"
    '{"name":"Собраться в поездку","items":["паспорт","зарядка","лекарства"]}\n'
    "- name: название чеклиста (группа)\n"
    "- items: список пунктов\n"
    "- Если пунктов нет — items пустой список\n"
)


def _checkout_parse_system(categories: dict[str, list[str]]) -> str:
    """Haiku prompt для парсинга текста чека с контекстом категорий."""
    cats_desc = ", ".join(f"{c} ({', '.join(items)})" for c, items in categories.items())
    return (
        f"Разбери чек покупок. Контекст категорий: {cats_desc}.\n"
        "Верни ТОЛЬКО JSON без markdown:\n"
        '{"total": 2500, "source": "💳 Карта", "breakdown": [{"category": "🚬 Привычки", "amount": 600}]}\n'
        "\nПравила:\n"
        '- "карта/картой" → "💳 Карта", "наличка/нал/наличные" → "💵 Наличные"\n'
        '- Если не указан источник → "💳 Карта"\n'
        "- НЕ считай остаток — только то что явно указано\n"
        '- "из них X 600" → ищи X среди категорий\n'
        "- Число без категории = total\n"
        "- к/тыс = ×1000: 4к=4000\n"
        '- "остальное/прочее/остаток 4000" → category="остальное" (спец.слово, НЕ категория 💳 Прочее!)\n'
        "- В breakdown записывай ТОЛЬКО явно названные категории из контекста + остальное\n"
    )


async def _haiku_parse(text: str, system: str, max_tokens: int = 500) -> dict | list:
    raw = await ask_claude(text, system=system, max_tokens=max_tokens, role="parse", temperature=0)
    raw = raw.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
    return json.loads(raw)


# ── Build list view with multiselect ─────────────────────────────────────────

def _build_list_text_and_buttons(
    all_items: list[dict],
    selected: set[str],
    header: str,
) -> tuple[str, list[list[InlineKeyboardButton]]]:
    """Построить текст и кнопки для /list. selected = set page_id для ✅."""
    by_type: dict[str, list] = {}
    for it in all_items:
        t = it.get("type", "🛒 Покупки")
        by_type.setdefault(t, []).append(it)

    lines = [f"<b>{header}</b>\n"]
    buttons: list[list[InlineKeyboardButton]] = []

    for lt in ["🛒 Покупки", "📋 Чеклист", "📦 Инвентарь"]:
        group = by_type.get(lt, [])
        if not group:
            continue

        if lt == "📋 Чеклист":
            by_group: dict[str, list] = {}
            for it in group:
                g = it.get("group", "") or "Без группы"
                by_group.setdefault(g, []).append(it)
            for gname, gitems in by_group.items():
                done = sum(1 for i in gitems if i.get("status") == "Done")
                lines.append(f"\n<b>📋 {gname}</b> ({done}/{len(gitems)})")
                for it in gitems:
                    is_done = it.get("status") == "Done"
                    is_sel = it["id"] in selected
                    icon = "✅" if (is_done or is_sel) else "◻️"
                    lines.append(f"  {icon} {it['name']}")
                    if not is_done:
                        btn_text = f"✅ {it['name']}" if is_sel else it['name']
                        buttons.append([InlineKeyboardButton(
                            text=btn_text,
                            callback_data=f"lt_{it['id'][:28]}",
                        )])
        elif lt == "🛒 Покупки":
            not_done = [it for it in group if it.get("status") != "Done"]
            lines.append(f"\n<b>🛒 ПОКУПКИ</b> ({len(not_done)})")
            for it in not_done:
                cat_emoji = (it.get("category", "").split(" ")[0]) if it.get("category") else ""
                is_sel = it["id"] in selected
                icon = "✅" if is_sel else "◻️"
                lines.append(f"  {icon} {it['name']} · {cat_emoji}")
                btn_text = f"✅ {it['name']}" if is_sel else it['name']
                buttons.append([InlineKeyboardButton(
                    text=btn_text,
                    callback_data=f"lt_{it['id'][:28]}",
                )])
        else:
            lines.append(f"\n<b>📦 ИНВЕНТАРЬ</b> ({len(group)})")
            for it in group:
                cat_emoji = (it.get("category", "").split(" ")[0]) if it.get("category") else ""
                qty = it.get("quantity") or 0
                extra = f" × {int(qty)}" if qty else ""
                if it.get("expiry"):
                    extra += f" · до {it['expiry'][:10]}"
                lines.append(f"  📦 {it['name']}{extra} · {cat_emoji}")

    # Кнопка "✅ Чек" если есть выбранные
    if selected:
        buttons.append([InlineKeyboardButton(text="✅ Чек", callback_data="lt_checkout")])

    return "\n".join(lines), buttons


async def _fetch_all_display_items(
    list_type: str | None,
    bot_name: str,
    user_page_id: str,
) -> list[dict]:
    """Получить все айтемы для отображения (active + done checklists)."""
    active = await _repo.get(list_type=list_type, bot_name=bot_name, user_page_id=user_page_id, status="Not started")
    done_checks: list[dict] = []
    if list_type is None or list_type == "📋 Чеклист":
        done_checks = await _repo.get(list_type="📋 Чеклист", bot_name=bot_name, user_page_id=user_page_id, status="Done")
    return active + done_checks


# ── Navigation render functions ───────────────────────────────────────────────

_BACK_BTN = InlineKeyboardButton(text="🔙 Назад", callback_data="list_nav_back")


def _items_by_type(all_items: list[dict]) -> dict[str, list[dict]]:
    by_type: dict[str, list[dict]] = {}
    for it in all_items:
        t = it.get("type", "🛒 Покупки")
        by_type.setdefault(t, []).append(it)
    return by_type


def render_overview(
    all_items: list[dict], header: str = HEADER,
) -> tuple[str, list[list[InlineKeyboardButton]]]:
    """Обзорный экран: превью каждой категории + 3 кнопки навигации."""
    by_type = _items_by_type(all_items)

    lines = [f"<b>{header}</b>\n"]

    # Покупки
    buy = [it for it in by_type.get("🛒 Покупки", []) if it.get("status") != "Done"]
    if buy:
        preview = ", ".join(it["name"] for it in buy[:3])
        if len(buy) > 3:
            preview += " …"
        lines.append(f"🛒 Покупки ({len(buy)}) · {preview}")
    else:
        lines.append("🛒 Покупки (0)")

    # Чеклисты
    checks = by_type.get("📋 Чеклист", [])
    if checks:
        by_group: dict[str, list] = {}
        for it in checks:
            g = it.get("group", "") or "Без группы"
            by_group.setdefault(g, []).append(it)
        parts = []
        for gname, gitems in by_group.items():
            done = sum(1 for i in gitems if i.get("status") == "Done")
            parts.append(f"{gname} ({done}/{len(gitems)})")
        lines.append(f"📋 Чеклисты ({len(by_group)}) · {', '.join(parts)}")
    else:
        lines.append("📋 Чеклисты (0)")

    # Инвентарь
    inv = by_type.get("📦 Инвентарь", [])
    lines.append(f"📦 Инвентарь ({len(inv)})")

    buttons = [[
        InlineKeyboardButton(text="🛒 Покупки", callback_data="list_nav_buy"),
        InlineKeyboardButton(text="📋 Чеклисты", callback_data="list_nav_check"),
        InlineKeyboardButton(text="📦 Инвентарь", callback_data="list_nav_inv"),
    ]]
    return "\n".join(lines), buttons


def render_buy_screen(
    all_items: list[dict], selected: set[str],
) -> tuple[str, list[list[InlineKeyboardButton]]]:
    """Экран покупок с мультиселектом."""
    by_type = _items_by_type(all_items)
    buy = [it for it in by_type.get("🛒 Покупки", []) if it.get("status") != "Done"]

    buttons: list[list[InlineKeyboardButton]] = []

    if not buy:
        text = "<b>🛒 Покупки</b>\n\nПусто. Напиши «купить ...» чтобы добавить."
        buttons.append([_BACK_BTN])
        return text, buttons

    lines = [f"<b>🛒 Покупки ({len(buy)})</b>\n"]
    for it in buy:
        cat_emoji = (it.get("category", "").split(" ")[0]) if it.get("category") else ""
        is_sel = it["id"] in selected
        icon = "✅" if is_sel else "⬜"
        lines.append(f"  {icon} {it['name']} · {cat_emoji}")
        btn_text = f"✅ {it['name']}" if is_sel else it["name"]
        buttons.append([InlineKeyboardButton(
            text=btn_text,
            callback_data=f"lt_{it['id'][:28]}",
        )])

    bottom = []
    if selected:
        bottom.append(InlineKeyboardButton(text="✅ Чек", callback_data="lt_checkout"))
    bottom.append(_BACK_BTN)
    buttons.append(bottom)

    return "\n".join(lines), buttons


def render_check_screen(
    all_items: list[dict], selected: set[str],
) -> tuple[str, list[list[InlineKeyboardButton]]]:
    """Экран чеклистов с мультиселектом."""
    by_type = _items_by_type(all_items)
    checks = by_type.get("📋 Чеклист", [])

    buttons: list[list[InlineKeyboardButton]] = []

    if not checks:
        text = "<b>📋 Чеклисты</b>\n\nПусто. Напиши «список: ...» чтобы создать."
        buttons.append([_BACK_BTN])
        return text, buttons

    by_group: dict[str, list] = {}
    for it in checks:
        g = it.get("group", "") or "Без группы"
        by_group.setdefault(g, []).append(it)

    lines = [f"<b>📋 Чеклисты</b>\n"]
    for gname, gitems in by_group.items():
        done = sum(1 for i in gitems if i.get("status") == "Done")
        lines.append(f"<b>📋 {gname}</b> ({done}/{len(gitems)})")
        for it in gitems:
            is_done = it.get("status") == "Done"
            is_sel = it["id"] in selected
            icon = "✅" if (is_done or is_sel) else "⬜"
            lines.append(f"  {icon} {it['name']}")
            if not is_done:
                btn_text = f"✅ {it['name']}" if is_sel else it["name"]
                buttons.append([InlineKeyboardButton(
                    text=btn_text,
                    callback_data=f"lt_{it['id'][:28]}",
                )])
        lines.append("")

    bottom = []
    if selected:
        bottom.append(InlineKeyboardButton(text="✅ Готово", callback_data="lt_checkout"))
    bottom.append(_BACK_BTN)
    buttons.append(bottom)

    return "\n".join(lines), buttons


def render_inv_screen(
    all_items: list[dict],
) -> tuple[str, list[list[InlineKeyboardButton]]]:
    """Экран инвентаря (только просмотр)."""
    by_type = _items_by_type(all_items)
    inv = by_type.get("📦 Инвентарь", [])

    buttons: list[list[InlineKeyboardButton]] = []

    if not inv:
        text = "<b>📦 Инвентарь</b>\n\nПусто. Напиши «дома есть: ...» чтобы добавить."
        buttons.append([_BACK_BTN])
        return text, buttons

    lines = [f"<b>📦 Инвентарь ({len(inv)})</b>\n"]
    for it in inv:
        cat_emoji = (it.get("category", "").split(" ")[0]) if it.get("category") else ""
        qty = it.get("quantity") or 0
        parts = [it["name"]]
        if qty:
            parts.append(f"{int(qty)}шт")
        if it.get("note"):
            parts.append(it["note"])
        if it.get("expiry"):
            parts.append(f"до {it['expiry'][:10]}")
        lines.append(f"  {cat_emoji} {' · '.join(parts)}")

    buttons.append([_BACK_BTN])
    return "\n".join(lines), buttons


# ── /list command ─────────────────────────────────────────────────────────────

async def handle_list_command(msg: Message, user_id: str = "") -> None:
    args = (msg.text or "").split(maxsplit=1)
    sub = args[1].strip().lower() if len(args) > 1 else ""
    screen_map = {"buy": "buy", "check": "check", "inv": "inv"}
    screen = screen_map.get(sub, "overview")

    all_items = await _fetch_all_display_items(None, BOT_NAME, user_id)

    uid = msg.from_user.id
    pending_del(uid)

    sel: set[str] = set()
    if screen == "buy":
        text, buttons = render_buy_screen(all_items, sel)
    elif screen == "check":
        text, buttons = render_check_screen(all_items, sel)
    elif screen == "inv":
        text, buttons = render_inv_screen(all_items)
    else:
        if not all_items:
            await msg.answer("📭 Списки пусты.")
            return
        text, buttons = render_overview(all_items)

    kb = InlineKeyboardMarkup(inline_keyboard=buttons) if buttons else None
    sent = await msg.answer(text, parse_mode="HTML", reply_markup=kb)

    pending_set(uid, {
        "action": "list_select",
        "selected": [],
        "msg_id": sent.message_id,
        "user_id": user_id,
        "list_type": None,
        "screen": screen,
    })


# ── Callback: navigation (buy/check/inv/back) ─────────────────────────────────

@router.callback_query(lambda c: c.data and c.data.startswith("list_nav_"))
async def on_list_nav(query: CallbackQuery, user_id: str = "") -> None:
    uid = query.from_user.id
    pending = pending_get(uid)
    if not pending or pending.get("action") not in ("list_select",):
        await query.answer("⏰ Сессия истекла. Отправь /list заново.")
        return

    p_user_id = pending.get("user_id", user_id)
    all_items = await _fetch_all_display_items(None, BOT_NAME, p_user_id)

    nav = query.data.replace("list_nav_", "")  # buy / check / inv / back
    screen = nav if nav != "back" else "overview"

    # При навигации сбрасываем выбранное
    if nav == "back":
        pending["selected"] = []

    sel = set(pending.get("selected", []))

    if screen == "buy":
        text, buttons = render_buy_screen(all_items, sel)
    elif screen == "check":
        text, buttons = render_check_screen(all_items, sel)
    elif screen == "inv":
        text, buttons = render_inv_screen(all_items)
    else:
        text, buttons = render_overview(all_items)

    pending["screen"] = screen
    pending_set(uid, pending)

    kb = InlineKeyboardMarkup(inline_keyboard=buttons) if buttons else None
    try:
        await query.message.edit_text(text, parse_mode="HTML", reply_markup=kb)
    except Exception:
        pass
    await query.answer()


# ── Callback: toggle (multiselect) ───────────────────────────────────────────

@router.callback_query(lambda c: c.data and c.data.startswith("lt_") and c.data != "lt_checkout" and not c.data.startswith("lt_remain_"))
async def on_list_toggle(query: CallbackQuery, user_id: str = "") -> None:
    uid = query.from_user.id
    page_id_short = query.data.replace("lt_", "")

    pending = pending_get(uid)
    if not pending or pending.get("action") != "list_select":
        await query.answer("⏰ Сессия истекла. Отправь /list заново.")
        return

    selected: list[str] = pending.get("selected", [])

    # Найти полный page_id по префиксу
    full_id = None
    all_items = await _fetch_all_display_items(
        pending.get("list_type"), BOT_NAME, pending.get("user_id", user_id)
    )
    for it in all_items:
        if it["id"].startswith(page_id_short):
            full_id = it["id"]
            break

    if not full_id:
        await query.answer("❓ Айтем не найден.")
        return

    # Toggle
    if full_id in selected:
        selected.remove(full_id)
    else:
        selected.append(full_id)

    pending["selected"] = selected
    pending_set(uid, pending)

    sel_set = set(selected)

    # Rebuild по экрану
    screen = pending.get("screen", "overview")
    if screen == "buy":
        text, buttons = render_buy_screen(all_items, sel_set)
    elif screen == "check":
        text, buttons = render_check_screen(all_items, sel_set)
    else:
        text, buttons = _build_list_text_and_buttons(all_items, sel_set, HEADER)

    kb = InlineKeyboardMarkup(inline_keyboard=buttons) if buttons else None

    try:
        await query.message.edit_text(text, parse_mode="HTML", reply_markup=kb)
    except Exception:
        pass
    await query.answer()


# ── Callback: ✅ Чек (checkout) ───────────────────────────────────────────────

@router.callback_query(lambda c: c.data == "lt_checkout")
async def on_checkout(query: CallbackQuery, user_id: str = "") -> None:
    uid = query.from_user.id
    pending = pending_get(uid)
    if not pending or pending.get("action") != "list_select":
        await query.answer("⏰ Сессия истекла.")
        return

    selected: list[str] = pending.get("selected", [])
    if not selected:
        await query.answer("Сначала выбери айтемы!")
        return

    p_user_id = pending.get("user_id", user_id)

    # Загружаем данные выбранных айтемов
    all_items = await _fetch_all_display_items(
        pending.get("list_type"), BOT_NAME, p_user_id
    )
    items_map: dict[str, dict] = {it["id"]: it for it in all_items}

    # Разделяем по типу
    buy_items: dict[str, dict] = {}
    check_ids: list[str] = []

    for pid in selected:
        it = items_map.get(pid)
        if not it:
            continue
        if it.get("type") == "📋 Чеклист":
            check_ids.append(pid)
        else:
            buy_items[pid] = it

    # Чеклист — сразу Done, без цены
    done_card = ""
    if check_ids:
        await _repo.mark_done(check_ids, p_user_id)
        groups = {items_map[p].get("group") for p in check_ids if items_map[p].get("group")}
        whole = [g for g in groups if not [i for i in all_items if i.get("type") == "📋 Чеклист" and i.get("group") == g
                                           and i.get("status") != "Done" and i["id"] not in check_ids]]
        done_card = record_card(", ".join(items_map[p]["name"] for p in check_ids), "готово",
                                *[f"все пункты «{g}» готовы" for g in sorted(whole)], shown=_LIST_SHOWN)

    # Покупки — нужна цена: без неё трату не записать
    if buy_items:
        # Группируем по категории
        categories: dict[str, list[str]] = {}
        selected_data: dict[str, dict] = {}
        for pid, it in buy_items.items():
            cat = it.get("category", "💳 Прочее")
            categories.setdefault(cat, []).append(it["name"])
            selected_data[pid] = {"name": it["name"], "category": cat, "recurring": it.get("recurring", False)}

        lines = [done_card] if done_card else []
        lines.append("🛒 <b>Выбрано:</b>")
        for cat, names in categories.items():
            lines.append(f"  {plain(cat)}: {escape(', '.join(names))}")
        lines.append("Сколько потратила? 💳 карта / 💵 наличные?")

        # Обновить pending → checkout
        pending_del(uid)
        pending_set(uid, {
            "action": "list_checkout",
            "selected": selected_data,
            "categories": categories,
            "user_id": p_user_id,
            "ask_id": query.message.message_id,
            "done": done_card,
        })
        await query.message.edit_text("\n".join(lines), parse_mode="HTML")
    elif done_card:
        pending_del(uid)
        await query.message.edit_text(done_card, parse_mode="HTML")
    else:
        await query.answer("Сначала выбери айтемы!")
        return
    await query.answer("✅")


_ARCANA_CATS_SET = {"🕯️ Расходники", "🌿 Травы/Масла", "🃏 Карты/Колоды"}
_UNDO_TTL = 7 * 86400


def _buttons(uid: int, ids: list, user_id: str) -> InlineKeyboardMarkup:
    """«↩️ Вернуть» под записью списков: что убирать, помнится по первому id. «Изменить» нет: ответ на эту карточку
    ничего бы не поправил."""
    key = str(ids[0])
    pending_kv.save(uid, f"list_added:{key}", {"ids": [str(i) for i in ids], "user_id": user_id}, ttl=_UNDO_TTL)
    return record_kb(f"lu:{key}")


#: список показывает, что записано, целиком: заметку можно подрезать, перечень покупок нельзя
_LIST_SHOWN = 1000


def _checklist_card(group: str, kind: str, names: list) -> str:
    return record_card(group, kind, ", ".join(names), shown=_LIST_SHOWN)


def _named(name: str, qty=0) -> str:
    try:
        number = float(str(qty).replace(",", ".")) if qty else 0
    except ValueError:
        number = 0
    return f"{name} × {number:g}" if number and number != 1 else name


def _buy_card(items: list, group: str, *extra: str) -> str:
    """Одна покупка говорит всё, что о ней задано; несколько — названия, общий раздел и план."""
    cats = {plain(i.get("category") or "") for i in items}
    plan = sum(float(i.get("price_plan") or 0) for i in items)
    one = items[0] if len(items) == 1 else {}
    names = ", ".join(_named(i["name"], i.get("qty") or i.get("quantity") or 0) for i in items)
    return record_card(names, f"в «{group}»" if group else "в покупки", cats.pop() if len(cats) == 1 else "",
                       f"план {format_rub(plan)}₽" if plan else "", one.get("source") or "", one.get("note") or "", *extra,
                       shown=_LIST_SHOWN)


async def handle_list_buy(msg: Message, data: dict, user_id: str = "") -> None:
    await react(msg, "👀")
    text = data.get("text", msg.text or "")

    # Hint Памяти: извлечём потенциальные имена из текста чтобы Haiku
    # учёл известные маппинги категорий (бренды/предпочтения Кай).
    clean = re.sub(
        r"^\s*(купить|купи|добавь в (?:покупки|список)|надо купить|нужно купить)\s*",
        "", text, flags=re.IGNORECASE,
    ).strip()
    potential_items = [w.strip() for w in re.split(r"[,\s]+и\s+|,\s*", clean) if w.strip()]
    memory_cats: dict[str, str] = {}
    if potential_items:
        try:
            memory_cats = await _repo.search_memory_categories(potential_items, user_id)
        except Exception as e:
            logger.debug("memory category search: %s", e)

    parsed = await parse_buy_text(text, bot_hint="☀️ Nexus", memory_cats=memory_cats)
    if not parsed:
        await msg.answer("Не разобрал список. Напиши: «купить молоко, яйца».")
        return

    # Дефолт категории если Haiku пропустил
    for it in parsed:
        if not it.get("category"):
            it["category"] = "💳 Прочее"

    nexus_items = [it for it in parsed if it["category"] not in _ARCANA_CATS_SET]
    arcana_items = [it for it in parsed if it["category"] in _ARCANA_CATS_SET]
    elsewhere = f"к Аркане: {', '.join(it['name'] for it in arcana_items)} — @arcana_kailark_bot" if arcana_items else ""

    created: list[dict] = []
    if not nexus_items:
        await msg.answer("🌒 Это к Аркане! Напиши @arcana_kailark_bot")
        return
    existing = await _repo.get(list_type="🛒 Покупки", bot_name=BOT_NAME, user_page_id=user_id, status="Not started")
    existing_names = {it["name"].lower() for it in existing}
    new_items = [it for it in nexus_items if it["name"].lower() not in existing_names]
    dupes = ", ".join(it["name"] for it in nexus_items if it["name"].lower() in existing_names)
    if new_items:
        created = await _repo.add(new_items, "🛒 Покупки", BOT_NAME, user_id)
        if not created:
            await msg.answer("Не записал покупки. Пришли ещё раз.")
            return
        # add_items возвращает только {id,name,type,category}: остальное берём из разбора
        by_name = {it["name"].lower(): it for it in new_items}
        merged = [{**by_name.get(c["name"].lower(), {}), **c} for c in created]
        card = _buy_card(merged, next((it.get("group") for it in new_items if it.get("group")), ""),
                         f"уже в списке: {dupes}" if dupes else "", elsewhere)
        sent = await msg.answer(card, parse_mode="HTML",
                                reply_markup=_buttons(msg.from_user.id, [c["id"] for c in created], user_id))
    else:
        sent = await msg.answer(record_card(dupes, "уже в списке", elsewhere), parse_mode="HTML")

    # Реплай-флоу (#192): мапим плашку на ПОСЛЕДНИЙ созданный item — реплай
    # обычно про то, что только что добавили. Плашка может перечислять
    # несколько позиций разом; вешать её на все сразу нельзя (маппинг
    # msg_id→page_id один-к-одному), а первый созданный обычно уже не то,
    # о чём вспоминают, отвечая на сообщение.
    if created:
        try:
            from core.message_pages import save_message_page
            await save_message_page(
                chat_id=sent.chat.id, message_id=sent.message_id,
                page_id=created[-1]["id"], page_type="list", bot="nexus",
            )
        except Exception as e:
            logger.warning("handle_list_buy: save_message_page failed: %s", e)


# ── v1.2: команда «сумма X» / «сколько по X» ─────────────────────────────────

async def handle_list_sum(msg: Message, data: dict, user_id: str = "") -> None:
    """Сумма по группе/категории. data['text'] = весь текст команды."""
    await react(msg, "🤓")
    text = data.get("text", msg.text or "")
    arg = match_sum_command(text)
    if not arg:
        await msg.answer("Не понял, что посчитать. Напиши: «сумма Apple-стек» или «сколько по продуктам».")
        return

    arg_clean = arg.strip()
    arg_lower = arg_clean.lower()

    # Эвристика: если аргумент совпадает с категорией (по «чистому» имени без
    # эмодзи) → ищем по category, иначе по group.
    matched_cat: Optional[str] = None
    for cat in LIST_CATEGORIES:
        bare = cat.split(" ", 1)[-1].lower() if " " in cat else cat.lower()
        if bare == arg_lower or arg_lower in bare or bare in arg_lower:
            matched_cat = cat
            break

    summary = await _repo.get_summary(
        user_id=user_id,
        bot_name=BOT_NAME,
        type_="🛒 Покупки",
        group=arg_clean if not matched_cat else None,
        category=matched_cat,
    )

    title = matched_cat or arg_clean
    if summary["count_total"] == 0:
        await msg.answer(
            f"📊 <b>{title}</b>\n\nПусто — ни одного пункта не нашлось.",
            parse_mode="HTML",
        )
        return

    lines = [f"📊 <b>{title}</b>", ""]
    lines.append(f"🛒 К покупке: {summary['count_open']} из {summary['count_total']}")
    if summary["plan_total"]:
        lines.append(f"💰 План: {format_rub(summary['plan_total'])}₽")
    if summary["count_done"]:
        lines.append(
            f"✅ Куплено: {summary['count_done']} ({format_rub(summary['actual_total'])}₽)"
        )
    remaining = float(summary["plan_total"]) - float(summary["actual_total"])
    if summary["plan_total"] and remaining > 0:
        lines.append(f"📈 Осталось: {format_rub(remaining)}₽")

    if summary["items"]:
        lines.append("")
        for it in summary["items"][:30]:
            done = it.get("status") == "Done"
            mark = "✅" if done else "☐"
            price = it.get("price") if done else it.get("price_plan")
            row = f"  {mark} {it.get('name', '')}"
            if price:
                row += f" — {format_rub(price)}₽"
            src = it.get("source")
            if src:
                row += f" ({src})"
            if done and not it.get("price"):
                row += " · факт"
            lines.append(row)

    await msg.answer("\n".join(lines), parse_mode="HTML")


# ── list_done handler (text "купила X 89р") ───────────────────────────────────

async def handle_list_done(msg: Message, data: dict, user_id: str = "") -> None:
    await react(msg, "👀")
    text = data.get("text", msg.text or "")
    try:
        parsed = await _haiku_parse(text, _PARSE_DONE_SYSTEM)
    except Exception as e:
        logger.error("handle_list_done parse error: %s", e)
        await msg.answer("Не разобрал чек. Напиши: «купила молоко 89р».")
        return

    done_type = parsed.get("type", "list_done") if isinstance(parsed, dict) else "list_done"

    if done_type == "list_done_bulk":
        result = await _repo.check_bulk(parsed.get("total") or 0, parsed.get("breakdown", []), BOT_NAME, user_id)
        spent = result.get("finance_results", [])
        if not spent:
            await msg.answer("Не записал чек: не понял категории. Напиши: «чек 5000: продукты 3000, коты 2000».")
            return
        card = record_card("Чек", f"−{format_rub(sum(float(fr['amount']) for fr in spent))}₽",
                           *[f"{plain(fr['category'])} {format_rub(float(fr['amount']))}₽" for fr in spent])
    else:
        items_data = parsed.get("items", [])
        category = parsed.get("category")
        if category:
            for it in items_data:
                if not it.get("category"):
                    it["category"] = category
        result = await _repo.check(items_data, BOT_NAME, user_id)
        checked = result.get("checked", [])
        spent = result.get("finance_results", [])
        if not checked:
            await msg.answer("Не разобрал чек. Напиши: «купила молоко 89р».")
            return
        # без суммы и не из списка — не записано ничего: так и сказать
        missed = [ch["name"] for ch in checked if ch.get("not_found") and not ch.get("price")]
        done = [ch for ch in checked if not (ch.get("not_found") and not ch.get("price"))]
        if not done:
            await msg.answer(f"Не записал: «{escape(', '.join(missed))}» нет в списке. Пришли с суммой: «купила молоко 89р».")
            return
        total = sum(ch.get("price") or 0 for ch in done)
        card = record_card(", ".join(ch["name"] for ch in done), f"−{format_rub(total)}₽" if total else "куплено",
                           *dict.fromkeys(plain(fr["category"]) for fr in spent),
                           f"не записал, нет в списке: {', '.join(missed)}" if missed else "", shown=_LIST_SHOWN)
    await msg.answer(await _with_limits(card, msg, spent, user_id), parse_mode="HTML")


async def _with_limits(card: str, msg: Message, spent: list, user_id: str) -> str:
    """Замечания о лимитах — строками под той же карточкой, а не сообщениями вдогонку."""
    aside = Aside(msg)
    for fr in spent:
        try:
            from nexus.handlers.finance import _check_budget_limit
            await _check_budget_limit(fr["category"], aside, user_id, amount=fr["amount"])
        except Exception as e:
            logger.error("list budget check: %s", e)
    return aside.under(card)


# ── list_check handler ────────────────────────────────────────────────────────

async def handle_list_check(msg: Message, data: dict, user_id: str = "") -> None:
    await react(msg, "👀")
    text = data.get("text", msg.text or "")
    try:
        parsed = await _haiku_parse(text, _PARSE_CHECK_SYSTEM)
    except Exception as e:
        logger.error("handle_list_check parse error: %s", e)
        await msg.answer("Не разобрал чеклист. Напиши пункты через запятую.")
        return

    name = parsed.get("name", "Чеклист")
    items_raw = parsed.get("items", [])
    if not items_raw:
        asked = await msg.answer(f"📋 <b>{name}</b>\n\nОтправь пункты чеклиста — каждый на новой строке или через запятую.", parse_mode="HTML")
        pending_set(msg.from_user.id, {
            "action": "checklist_items",
            "group": name,
            "user_id": user_id,
            "ask_id": asked.message_id,
        })
        return

    parent_task_id = await _checklist_task(name, user_id)
    items = [{"name": it, "group": name} for it in items_raw if it]
    if parent_task_id:
        for it in items:
            it["task_rel"] = parent_task_id
    created = await _repo.add(items, "📋 Чеклист", BOT_NAME, user_id)
    if not created:
        await msg.answer("Не записал чеклист. Пришли ещё раз.")
        return
    await msg.answer(_checklist_card(name, "чеклист", [c["name"] for c in created]), parse_mode="HTML",
                     reply_markup=_buttons(msg.from_user.id, [c["id"] for c in created], user_id))


# ── Subtask: разбивка задачи на чеклист с привязкой ─────────────────────────

_PARSE_SUBTASK_SYSTEM = (
    "Пользователь хочет разбить задачу на подзадачи. "
    "Извлеки название задачи. Ответь ТОЛЬКО JSON без markdown:\n"
    '{"task_name": "ремонт в ванной"}\n'
    "- Убери служебные слова (разбей задачу, на подзадачи, и т.д.)\n"
    "- Оставь только суть задачи"
)


async def handle_list_subtask(msg: Message, data: dict, user_id: str = "") -> None:
    """Разбить задачу на подзадачи (чеклист с Relation к задаче)."""
    await react(msg, "👀")
    text = data.get("text", msg.text or "")

    # Извлечь название задачи
    try:
        parsed = await _haiku_parse(text, _PARSE_SUBTASK_SYSTEM)
        task_query = parsed.get("task_name", "").strip()
    except Exception:
        task_query = re.sub(
            r"разб(?:ей|ить)\s+(?:задачу|работу)\s*|\s*на\s+подзадачи\s*",
            "", text, flags=re.IGNORECASE
        ).strip()

    if not task_query:
        await msg.answer("Не понял, какое дело разбить. Напиши: «разбей задачу X на подзадачи».")
        return

    # Поиск задачи
    tasks = await _repo.find_task(task_query, user_id)
    uid = msg.from_user.id

    if len(tasks) <= 1:
        t = tasks[0] if tasks else {"id": "", "name": task_query}
        note = "" if tasks else "\nДело не нашёл, соберу отдельный чеклист."
        asked = await msg.answer(
            f"📋 Разбиваю «{escape(t['name'])}» на подзадачи{note}\n"
            f"Напиши пункты (каждый с новой строки или через запятую):",
            parse_mode="HTML",
        )
        pending_set(uid, {
            "action": "subtask_items",
            "task_id": t["id"],
            "task_name": t["name"],
            "user_id": user_id,
            "ask_id": asked.message_id,
        })
        return

    # Несколько результатов → кнопки выбора
    buttons = []
    for t in tasks[:5]:
        short = t["name"][:30] + ("…" if len(t["name"]) > 30 else "")
        buttons.append([InlineKeyboardButton(
            text=f"📋 {short}",
            callback_data=f"subtask_pick_{t['id'][:28]}",
        )])
    from core.utils import cancel_button
    buttons.append([cancel_button("❌ Отмена", "subtask_cancel")])
    kb = InlineKeyboardMarkup(inline_keyboard=buttons)
    # Сохраняем все задачи для lookup по id-prefix
    pending_set(uid, {
        "action": "subtask_pick",
        "tasks": [{"id": t["id"], "name": t["name"]} for t in tasks[:5]],
        "user_id": user_id,
    })
    await msg.answer("Нашёл несколько задач. Какую разбить?", reply_markup=kb)


@router.callback_query(lambda c: c.data and c.data.startswith("subtask_pick_"))
async def on_subtask_pick(query: CallbackQuery, user_id: str = "") -> None:
    uid = query.from_user.id
    pending = pending_get(uid)
    if not pending or pending.get("action") != "subtask_pick":
        await query.answer("⏰ Сессия истекла.")
        return

    id_prefix = query.data.replace("subtask_pick_", "")
    tasks = pending.get("tasks", [])
    matched = None
    for t in tasks:
        if t["id"].startswith(id_prefix):
            matched = t
            break
    if not matched:
        await query.answer("❓ Задача не найдена.")
        return

    p_user_id = pending.get("user_id", user_id)
    pending_del(uid)
    pending_set(uid, {
        "action": "subtask_items",
        "task_id": matched["id"],
        "task_name": matched["name"],
        "user_id": p_user_id,
        "ask_id": query.message.message_id,
    })
    await query.message.edit_text(
        f"📋 Разбиваю «{matched['name']}» на подзадачи\n"
        f"Напиши пункты (каждый с новой строки или через запятую):",
        parse_mode="HTML",
    )
    await query.answer()


@router.callback_query(lambda c: c.data == "subtask_cancel")
async def on_subtask_cancel(query: CallbackQuery, user_id: str = "") -> None:
    pending_del(query.from_user.id)
    try:
        await query.message.edit_text("❌ Отменено.")
    except Exception:
        pass
    await query.answer()


# ── Unchanged text handlers ──────────────────────────────────────────────────


def _normalize_inv_items(parsed) -> list[dict]:
    """Haiku может вернуть {items:[...]}, одиночный {item:...} или сразу [...]."""
    if isinstance(parsed, list):
        raw_items = parsed
    elif isinstance(parsed, dict) and isinstance(parsed.get("items"), list):
        raw_items = parsed["items"]
    elif isinstance(parsed, dict):
        raw_items = [parsed]
    else:
        return []
    out: list[dict] = []
    for it in raw_items:
        if not isinstance(it, dict):
            continue
        name = it.get("name") or it.get("item") or ""
        if not name:
            continue
        note = it.get("note", "") or ""
        expiry = it.get("expiry") or it.get("expires") or ""
        # Haiku мог не выделить срок годности — дочищаем из note и name.
        if not expiry:
            exp2, note = extract_expiry(note)
            if exp2:
                expiry = exp2
        if not expiry:
            exp3, name = extract_expiry(name)
            if exp3:
                expiry = exp3
        out.append({
            "name": name,
            "quantity": it.get("quantity") or 1,
            "note": note,
            "category": it.get("category", "💳 Прочее"),
            "expiry": expiry,
        })
    return out


async def handle_list_inv_add(msg: Message, data: dict, user_id: str = "") -> None:
    await react(msg, "👀")
    text = data.get("text", msg.text or "")
    parsed = None
    try:
        # max_tokens=4000: batch ввод 60+ позиций не помещается в дефолтные 500.
        parsed = await _haiku_parse(text, _PARSE_INV_SYSTEM, max_tokens=4000)
    except Exception as e:
        logger.warning("handle_list_inv_add: Haiku parse failed (%s) — trying regex fallback", e)
    items = _normalize_inv_items(parsed) if parsed is not None else []
    if not items:
        logger.warning(
            "handle_list_inv_add: empty/garbage Haiku result, raw=%r — trying regex fallback",
            parsed,
        )
        items = _fallback_split_inv_text(text)
    if not items:
        await msg.answer(
            "Не разобрал. Напиши: «дома есть парацетамол 2 пачки»."
        )
        return
    created = await _repo.add(items, "📦 Инвентарь", BOT_NAME, user_id)
    if not created:
        await msg.answer("Не записал в инвентарь. Пришли ещё раз.")
        return
    cats = {plain(c.get("category") or "") for c in created}
    one = items[0] if len(created) == 1 else {}
    expiry = one.get("expiry") or one.get("expires") or ""
    qtys = {i["name"]: i.get("quantity") or 1 for i in items}
    until = f"до {_day(expiry, await get_user_tz(msg.from_user.id))}" if expiry else ""
    card = record_card(", ".join(_named(c["name"], qtys.get(c["name"], 1)) for c in created), "в инвентарь",
                       cats.pop() if len(cats) == 1 else "", until, shown=_LIST_SHOWN)
    await msg.answer(card, parse_mode="HTML",
                     reply_markup=_buttons(msg.from_user.id, [c["id"] for c in created], user_id))


def _day(iso: str, tz_offset: int) -> str:
    """Срок словами: «15 июня»; не дата — как есть."""
    try:
        return when_words(iso[:10], datetime.now(timezone(timedelta(hours=tz_offset))).date())
    except ValueError:
        return iso


async def handle_list_inv_search(msg: Message, data: dict, user_id: str = "") -> None:
    text = data.get("text", msg.text or "")
    query = extract_inventory_query(text)
    results = await _repo.inventory_search(query, BOT_NAME, user_id)
    if not results:
        # Проверить: уже в покупках?
        existing_buy = await _repo.get(list_type="🛒 Покупки", bot_name=BOT_NAME,
                                      user_page_id=user_id, status="Not started")
        already = any(query.lower() in it["name"].lower() for it in existing_buy)
        if already:
            await msg.answer(f"📦 «{query}» нет в инвентаре. Уже в списке покупок ✅")
        else:
            kb = InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text="🛒 Добавить в покупки", callback_data=f"list_to_buy_{query[:30]}"),
            ]])
            await msg.answer(f"Не нашёл «{query}» в инвентаре.", reply_markup=kb)
        return
    lines = [f"📦 <b>Инвентарь: {query}</b>"]
    for r in results:
        qty = f" × {int(r['quantity'])}" if r.get("quantity") else ""
        note = f" — {r['why']}" if r.get("why") else (f" — {r['note']}" if r.get("note") else "")
        lines.append(f"  ✓ {r['name']}{qty}{note}{format_expiry(r.get('expiry'))}")
    await msg.answer("\n".join(lines), parse_mode="HTML")


async def handle_list_inv_update(msg: Message, data: dict, user_id: str = "") -> None:
    await react(msg, "👀")
    text = data.get("text", msg.text or "")
    try:
        parsed = await _haiku_parse(text, _PARSE_INV_UPDATE_SYSTEM)
    except Exception as e:
        logger.error("handle_list_inv_update parse error: %s", e)
        await msg.answer("Не разобрал. Напиши: «парацетамол закончился».")
        return
    result = await _repo.inventory_update(parsed.get("item", ""), parsed.get("quantity") or 0, BOT_NAME, user_id)
    if result.get("error") == "not_found":
        await msg.answer(f"Не нашёл «{parsed.get('item', '')}» в инвентаре. Напиши название точнее.")
        return
    if result.get("suggest_buy"):
        kb = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="🛒 Добавить в покупки", callback_data=f"list_to_buy_{result['updated'][:30]}"),
        ]])
        await msg.answer(record_card(result["updated"], "инвентарь", "закончился"), reply_markup=kb, parse_mode="HTML")
    else:
        await msg.answer(record_card(result["updated"], "инвентарь", f"осталось {parsed.get('quantity', 0)}"),
                         parse_mode="HTML")


# ── Pending state handler ─────────────────────────────────────────────────────

async def handle_list_pending(msg: Message, user_id: str = "") -> bool:
    """Обработать pending state. Вызывается из handle_text ПЕРЕД classify()."""
    uid = msg.from_user.id
    pending = pending_get(uid)
    if not pending:
        return False

    action = pending.get("action")
    text = (msg.text or "").strip()

    # Мультиселект — игнорируем текст (работает через callbacks)
    if action == "list_select":
        return False

    if action == "checklist_items":
        await react(msg, "👀")
        pending_del(uid)
        raw_items = []
        lines = text.split("\n")
        # wave8.49: если ввод многострочный — режем только по строкам (запятая внутри пункта валидна),
        # одностроку всё ещё дробим по запятым для удобства.
        parts_iter = lines if len(lines) > 1 else lines[0].split(",")
        for part in parts_iter:
            part = part.strip().lstrip("•·-–— ").strip()
            if part:
                raw_items.append(part)
        group = pending.get("group", "Чеклист")
        p_user_id = pending.get("user_id", user_id)
        parent_task_id = await _checklist_task(group, p_user_id)
        items = [{"name": it, "group": group} for it in raw_items]
        if parent_task_id:
            for it in items:
                it["task_rel"] = parent_task_id
        created = await _repo.add(items, "📋 Чеклист", BOT_NAME, p_user_id)
        if not created:
            await msg.answer("Не записал чеклист. Пришли ещё раз.")
            return True
        sent = await say_in_place(msg, _checklist_card(group, "чеклист", [c["name"] for c in created]),
                                  _buttons(uid, [c["id"] for c in created], p_user_id), pending.get("ask_id", 0))
        # #256: реплай на эту плашку («добавь ещё пункты») раньше падал в
        # обычный classify() как новое сообщение — маппим на чеклист-группу,
        # чтобы reply дописывал сюда же (core.reply_update._apply_checklist).
        if parent_task_id:
            try:
                from core.message_pages import save_message_page
                await save_message_page(
                    chat_id=sent.chat.id, message_id=sent.message_id,
                    page_id=f"task:{parent_task_id}", page_type="checklist", bot="nexus",
                )
            except Exception as e:
                logger.warning("checklist_items: save_message_page failed: %s", e)
        return True

    if action == "subtask_items":
        await react(msg, "🫡")
        pending_del(uid)
        raw_items = []
        lines = text.split("\n")
        parts_iter = lines if len(lines) > 1 else lines[0].split(",")
        for part in parts_iter:
            part = part.strip().lstrip("•·-–— ").strip()
            if part:
                raw_items.append(part)
        task_id = pending.get("task_id", "")
        task_name = pending.get("task_name", "Подзадачи")
        rel_type = pending.get("rel_type", "task")
        p_user_id = pending.get("user_id") or user_id
        if task_id:
            rel_key = "work_rel" if rel_type == "work" else "task_rel"
            items = [{"name": it, "group": task_name, rel_key: task_id} for it in raw_items]
        else:
            items = [{"name": it, "group": task_name} for it in raw_items]
        created = await _repo.add(items, "📋 Чеклист", BOT_NAME, p_user_id)
        if not created:
            await msg.answer("Не записал подзадачи. Пришли ещё раз.")
            return True
        sent = await say_in_place(msg, _checklist_card(task_name, "подзадачи", [c["name"] for c in created]),
                                  _buttons(uid, [c["id"] for c in created], p_user_id), pending.get("ask_id", 0))
        # #256: "написала подзадачи -> реплаем 'добавь ещё пункты'" раньше
        # спавнило отдельные новые задачи вместо дописывания в тот же чеклист
        # (не было message_pages-маппинга вообще) — теперь reply уходит в
        # core.reply_update._apply_checklist.
        if task_id and rel_type == "task":
            try:
                from core.message_pages import save_message_page
                await save_message_page(
                    chat_id=sent.chat.id, message_id=sent.message_id,
                    page_id=f"task:{task_id}", page_type="checklist", bot="nexus",
                )
            except Exception as e:
                logger.warning("subtask_items: save_message_page failed: %s", e)
        return True

    if action == "list_checkout":
        # Если в тексте нет цифр — это не ответ на чек, сбросить pending
        if not re.search(r"\d", text):
            pending_del(uid)
            return False
        await react(msg, "🏆")
        # Парсим текст чека через Haiku
        categories = pending.get("categories", {})
        selected_data = pending.get("selected", {})
        p_user_id = pending.get("user_id", user_id)

        try:
            parsed = await _haiku_parse(text, _checkout_parse_system(categories))
        except Exception as e:
            logger.error("list_checkout parse error: %s", e)
            await msg.answer("Не разобрал сумму. Напиши, например: «2500 картой».")
            return True

        total = parsed.get("total") or 0
        source = parsed.get("source", "💳 Карта")
        breakdown = parsed.get("breakdown", [])

        # Если total не указан — сумма named
        named_sum = sum(b.get("amount") or 0 for b in breakdown)
        if not total:
            total = named_sum

        # Маппинг named категорий к полным именам
        # "остальное/прочее/остаток" — спец.слова, не реальная категория
        _REST_WORDS = {"остальное", "прочее", "остаток", "rest", "другое"}
        named_cats: dict[str, float] = {}
        rest_amount: float = 0
        for b in breakdown:
            raw_cat = b.get("category", "")
            amount = b.get("amount") or 0
            # Проверяем: это слово "остальное"?
            if raw_cat.lower().strip() in _REST_WORDS:
                rest_amount += amount
                continue
            # Найти полное имя категории
            matched = None
            for full_cat in categories:
                clean = full_cat.split(" ", 1)[-1].lower() if " " in full_cat else full_cat.lower()
                if clean in raw_cat.lower() or raw_cat.lower() in clean:
                    matched = full_cat
                    break
            if matched:
                named_cats[matched] = amount
            else:
                named_cats[raw_cat] = amount

        # Считаем остаток (явный total минус названные + "остальное" как нераспределённое)
        remaining_cats = [c for c in categories if c not in named_cats]
        named_total = sum(named_cats.values())
        # rest_amount = то что Haiku вернул как "остальное/прочее"
        # remainder = total - named_total - уже включает rest_amount если total указан
        if total:
            remainder = total - named_total
        else:
            remainder = rest_amount

        if len(remaining_cats) == 1 and remainder > 0:
            # Одна оставшаяся → получает остаток
            named_cats[remaining_cats[0]] = remainder
        elif len(remaining_cats) == 0 and rest_amount > 0:
            # Все категории уже названы, но есть "остальное" — не сходится, спросить
            pending_del(uid)
            await say_in_place(msg, f"Не записал: {int(rest_amount)}₽ без категории. Открой /list и нажми «Чек» ещё раз.",
                               in_place=pending.get("ask_id", 0))
            return True
        elif len(remaining_cats) == 0 and abs(named_total - total) > 1:
            # Не сходится
            diff = total - named_total
            pending_del(uid)
            await say_in_place(msg, f"Не записал: не сходится на {int(abs(diff))}₽. Открой /list и нажми «Чек» ещё раз.",
                               in_place=pending.get("ask_id", 0))
            return True
        elif len(remaining_cats) > 1 and remainder > 0:
            # Несколько неназванных — спрашиваем по первой
            pending_del(uid)
            first_cat = remaining_cats[0]
            rest_cats = remaining_cats[1:]
            pending_set(uid, {
                "action": "list_checkout_split",
                "named_cats": named_cats,
                "remaining_cats": rest_cats,
                "remainder": remainder,
                "total": total,
                "source": source,
                "selected": selected_data,
                "categories": categories,
                "user_id": p_user_id,
                "asking_cat": first_cat,
                "ask_id": pending.get("ask_id", 0),
                "done": pending.get("done", ""),
            })
            await say_in_place(msg, f"Осталось {int(remainder)}₽ на {', '.join(remaining_cats)}.\nСколько на {first_cat}?",
                               in_place=pending.get("ask_id", 0))
            return True
        elif not remaining_cats and not named_cats and total > 0:
            # Только total, одна категория
            if len(categories) == 1:
                cat = list(categories.keys())[0]
                named_cats[cat] = total

        # Всё посчитано — записываем
        pending_del(uid)
        await _finalize_checkout(msg, named_cats, source, selected_data, categories, p_user_id,
                                 ask_id=pending.get("ask_id", 0), done=pending.get("done", ""))
        return True

    if action == "list_checkout_split":
        if not re.search(r"\d", text):
            pending_del(uid)
            return False
        await react(msg, "🏆")
        # Ответ на "сколько на X?"
        price_match = re.search(r"(\d+(?:[.,]\d+)?)\s*[кk]?", text)
        if not price_match:
            await msg.answer("Не понял сумму. Напиши число, например: 800.")
            return True
        amount = float(price_match.group(1).replace(",", "."))
        if "к" in text.lower() or "k" in text.lower():
            amount *= 1000

        asking_cat = pending.get("asking_cat", "")
        named_cats: dict[str, float] = pending.get("named_cats", {})
        named_cats[asking_cat] = amount

        remaining_cats: list[str] = pending.get("remaining_cats", [])
        remainder = pending.get("remainder") or 0 - amount

        if len(remaining_cats) == 1 and remainder > 0:
            # Последняя — получает остаток
            named_cats[remaining_cats[0]] = remainder
            pending_del(uid)
            await _finalize_checkout(
                msg, named_cats,
                pending.get("source", "💳 Карта"),
                pending.get("selected", {}),
                pending.get("categories", {}),
                pending.get("user_id", user_id),
                ask_id=pending.get("ask_id", 0), done=pending.get("done", ""),
            )
        elif remaining_cats:
            # Ещё остались — спрашиваем следующую
            next_cat = remaining_cats[0]
            rest = remaining_cats[1:]
            pending["named_cats"] = named_cats
            pending["remaining_cats"] = rest
            pending["remainder"] = remainder
            pending["asking_cat"] = next_cat
            pending_set(uid, pending)
            await say_in_place(msg, f"Сколько на {next_cat}? (осталось {int(remainder)}₽)", in_place=pending.get("ask_id", 0))
        else:
            pending_del(uid)
            await _finalize_checkout(
                msg, named_cats,
                pending.get("source", "💳 Карта"),
                pending.get("selected", {}),
                pending.get("categories", {}),
                pending.get("user_id", user_id),
                ask_id=pending.get("ask_id", 0), done=pending.get("done", ""),
            )
        return True

    return False


# ── Finalize checkout ─────────────────────────────────────────────────────────

async def _finalize_checkout(
    msg: Message,
    named_cats: dict[str, float],
    source: str,
    selected_data: dict[str, dict],
    categories: dict[str, list[str]],
    user_page_id: str,
    ask_id: int = 0,
    done: str = "",
) -> None:
    """Записать в Финансы, отметить Done; вопрос о сумме превращается в карточку траты."""
    # 1. Записать в финансы по каждой категории
    finance_cats: list[dict] = []
    parts: list[str] = []
    for cat, amount in named_cats.items():
        if amount <= 0:
            continue
        item_names = categories.get(cat, [])
        title = ", ".join(item_names) if item_names else cat
        _fin_id, finance_cat = await _repo.record_purchase(
            float(amount), cat, source, title, BOT_NAME, user_page_id
        )
        parts.append(f"{plain(cat)} {format_rub(amount)}₽")
        finance_cats.append({"category": finance_cat, "amount": amount})

    # 2. Все выбранные → Done
    page_ids = list(selected_data.keys())
    if page_ids:
        await _repo.mark_done(page_ids, user_page_id)

    names = ", ".join(it["name"] for it in selected_data.values()) or "Чек"
    card = record_card(names, f"−{format_rub(sum(named_cats.values()))}₽", *(parts if len(parts) > 1 else
                       [plain(c) for c in named_cats]), plain(source), shown=_LIST_SHOWN)
    if done:
        card = f"{done}\n\n{card}"
    await say_in_place(msg, await _with_limits(card, msg, finance_cats, user_page_id), in_place=ask_id)


def restore_kb(uid: int, ids: list, user_id: str) -> Optional[InlineKeyboardMarkup]:
    """«↩️ Вернуть в покупки» под тратой, которая вычеркнула пункты сама."""
    if not ids:
        return None
    key = str(ids[0])
    pending_kv.save(uid, f"list_crossed:{key}", {"ids": [str(i) for i in ids], "user_id": user_id}, ttl=_UNDO_TTL)
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="↩️ Вернуть в покупки", callback_data=f"lr:{key}")]])


@router.callback_query(lambda c: c.data and c.data.startswith("lr:"))
async def on_restore_crossed(query: CallbackQuery, user_id: str = "") -> None:
    key = query.data.split(":", 1)[1]
    saved = pending_kv.get(query.from_user.id, f"list_crossed:{key}", ttl=_UNDO_TTL)
    if not saved or not user_id or saved.get("user_id") != user_id:
        await query.answer("Не нашёл эту запись. Открой /list.", show_alert=True)
        return
    for item_id in saved["ids"]:
        await _repo.reopen_item(item_id, user_id)
    pending_kv.delete(query.from_user.id, f"list_crossed:{key}")
    await query.answer("Вернул в покупки.")
    text = (query.message.html_text or "").replace("вычеркнул из покупок:", "вернул в покупки:")
    await query.message.edit_text(text, parse_mode="HTML")


# Кнопки убранных диалогов на старых сообщениях: ответить, а не молчать
_GONE = ("list_remind_", "list_to_inv_", "list_skip_expiry", "list_complete_task_", "list_keep_task", "lt_remain_")


@router.callback_query(lambda c: c.data and c.data.startswith(_GONE))
async def on_gone_button(query: CallbackQuery) -> None:
    await query.answer("Эта кнопка из старого диалога.")
    try:
        await query.message.edit_reply_markup()
    except Exception:
        pass


@router.callback_query(lambda c: c.data and c.data.startswith("lu:"))
async def on_record_button(query: CallbackQuery, user_id: str = "") -> None:
    """«Вернуть» под записью списков: только своя запись."""
    key = query.data.split(":", 1)[1]
    saved = pending_kv.get(query.from_user.id, f"list_added:{key}", ttl=_UNDO_TTL)
    if not saved or not user_id or saved.get("user_id") != user_id:
        await query.answer("Не нашёл эту запись. Открой /list.", show_alert=True)
        return
    await _repo.archive(saved["ids"], user_id)
    pending_kv.delete(query.from_user.id, f"list_added:{key}")
    await query.message.edit_text("Убрал.")
    await query.answer()


@router.callback_query(lambda c: c.data and c.data.startswith("list_to_buy_"))
async def on_list_to_buy(query: CallbackQuery, user_id: str = "") -> None:
    item_name = query.data.replace("list_to_buy_", "")
    # Попробовать взять категорию из инвентаря
    category = "💳 Прочее"
    try:
        inv_results = await _repo.inventory_search(item_name, BOT_NAME, user_id)
        if inv_results and inv_results[0].get("category"):
            category = inv_results[0]["category"]
    except Exception:
        pass
    created = await _repo.add([{"name": item_name, "category": category}], "🛒 Покупки", BOT_NAME, user_id)
    if created:
        await query.message.edit_text(record_card(item_name, "в покупки", plain(category)), parse_mode="HTML",
                                      reply_markup=_buttons(query.from_user.id, [created[0]["id"]], user_id))
    else:
        await query.answer("Не добавил. Нажми ещё раз.", show_alert=True)


# ── Callback: вычеркнуть из списка после записи расхода ──────────────────────

@router.callback_query(lambda c: c.data and c.data.startswith("list_cross_") and c.data != "list_cross_no")
async def on_list_cross(query: CallbackQuery, user_id: str = "") -> None:
    page_id_short = query.data.replace("list_cross_", "")
    # Найти полный page_id
    items = await _repo.get("🛒 Покупки", BOT_NAME, user_id, status="Not started")
    full_id = None
    item_name = ""
    for it in items:
        if it["id"].startswith(page_id_short):
            full_id = it["id"]
            item_name = it.get("name", "")
            break

    if not full_id:
        await query.answer("❓ Уже вычеркнуто или не найдено.")
        try:
            await query.message.edit_reply_markup(reply_markup=None)
        except Exception:
            pass
        return

    # Только статус → Done, БЕЗ записи в финансы (уже записан)
    await _repo.mark_item_done(full_id, user_id)
    await query.answer(f"✅ {item_name} вычеркнуто")
    try:
        await query.message.edit_text(f"🛒 ✅ {item_name} — вычеркнуто из списка", parse_mode="HTML")
    except Exception:
        pass


@router.callback_query(lambda c: c.data == "list_cross_no")
async def on_list_cross_no(query: CallbackQuery, user_id: str = "") -> None:
    await query.answer("👌")
    try:
        await query.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass


# ── «↩️ Отменить» under «📦 Claude добавил в инвентарь …» made over MCP (ADR-0061) ──────────────────────────────────────

@router.callback_query(lambda c: c.data and c.data.startswith("mcp_lists_undo:"))
async def on_mcp_lists_undo(cb: CallbackQuery) -> None:
    """The same function as `POST /api/mcp/lists/undo`: `core.mcp_lists.undo`. The owner is who pressed it."""
    import asyncio
    import html

    from core import mcp_lists
    from core.user_manager import get_user_id
    try:
        write_id = int(cb.data.split(":", 1)[1])
    except (ValueError, IndexError):
        await cb.answer()
        return
    user_id = await get_user_id(cb.from_user.id)
    if not user_id:
        await cb.answer("Не нашёл владельца", show_alert=True)
        return
    try:
        res = await asyncio.to_thread(mcp_lists.undo, user_id, write_id)
    except Exception as e:  # noqa: BLE001 — only the type: a database error carries the values
        logger.warning("mcp lists undo button failed: %s", type(e).__name__)
        await cb.answer("Не вышло отменить, попробуй позже", show_alert=True)
        return
    word = mcp_lists.undo_words(res)
    await cb.answer(word)
    if res["outcome"] == "undone":
        await mcp_lists.send_alert(mcp_lists.alert_undone(res["ref_id"], res["removed"], res["action"]))
    if res["outcome"] != "not_found":
        try:
            await cb.message.edit_text((cb.message.html_text or "") + f"\n\n{html.escape(word)}", parse_mode="HTML",
                                       reply_markup=None)
        except Exception as e:  # noqa: BLE001 — the message may be old; the undo is done
            logger.debug("mcp lists undo button: edit failed (%s)", type(e).__name__)
