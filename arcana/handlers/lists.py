"""arcana/handlers/lists.py — хэндлеры 🗒️ Списки для 🌒 Arcana.

Мультиселект + умный чек (без бюджетных лимитов).
"""
from __future__ import annotations

import json
import logging
import re

from aiogram import Router
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton

from core.categories import label as category_label
from core.claude_client import ask_claude
from core.repos.lists_repo import (
    _repo,
    CATEGORY_TO_FINANCE,
    pending_get, pending_set, pending_del,
)
from core.lists_parser import parse_buy_text, format_rub
from core.list_classifier import extract_inventory_query

logger = logging.getLogger("arcana.lists")
router = Router()

BOT_NAME = "🌒 Arcana"
HEADER = "🗒️ Списки · 🌒 Arcana"

_ARCANA_CATS = ["🕯️ Расходники", "🌿 Травы/Масла", "🃏 Карты/Колоды", "💳 Прочее"]

# NB: _PARSE_BUY_SYSTEM вынесен в core/lists_parser.py (общий с Nexus).

_PARSE_DONE_SYSTEM = (
    "Пользователь сообщает о совершённой покупке. Извлеки айтемы с ценами. "
    "Ответь ТОЛЬКО JSON без markdown.\n"
    '{"type":"list_done","items":[{"name":"ладан","price":120}],"category":"🕯️ Расходники"}\n'
    "- к/тыс = ×1000: 4к=4000\n"
)

_PARSE_INV_SYSTEM = (
    "Пользователь добавляет предмет в инвентарь. "
    "Извлеки данные. Ответь ТОЛЬКО JSON без markdown:\n"
    '{"item":"свечи красные","quantity":5,"note":"шкаф алтарной","category":"🕯️ Расходники"}\n'
    "\nКатегории: " + ", ".join(_ARCANA_CATS) + "\n"
)

_PARSE_INV_UPDATE_SYSTEM = (
    "Пользователь сообщает об изменении количества. "
    "Ответь ТОЛЬКО JSON без markdown:\n"
    '{"item":"свечи красные","quantity":2}\n'
    "- 'закончились красные свечи' → quantity=0\n"
)

_PARSE_CHECK_SYSTEM = (
    "Пользователь создаёт чеклист для работы/ритуала. "
    "Ответь ТОЛЬКО JSON без markdown:\n"
    '{"name":"Ритуал защиты","items":["свечи","ладан","масло"]}\n'
)


def _checkout_parse_system(categories: dict[str, list[str]]) -> str:
    cats_desc = ", ".join(f"{c} ({', '.join(items)})" for c, items in categories.items())
    return (
        f"Разбери чек покупок. Контекст категорий: {cats_desc}.\n"
        "Верни ТОЛЬКО JSON без markdown:\n"
        '{"total": 2500, "source": "💳 Карта", "breakdown": [{"category": "🕯️ Расходники", "amount": 600}]}\n'
        '- "карта/картой" → "💳 Карта", "наличка/нал/наличные" → "💵 Наличные"\n'
        "- к/тыс = ×1000\n"
        '- "остальное/прочее/остаток 4000" → category="остальное" (спец.слово, НЕ реальная категория)\n'
    )


async def _haiku_parse(text: str, system: str) -> dict | list:
    raw = await ask_claude(text, system=system, max_tokens=500, role="parse", temperature=0)
    raw = raw.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
    return json.loads(raw)


# ── Shared view builder (same as Nexus but with HEADER) ──────────────────────

def _build_list_text_and_buttons(
    all_items: list[dict],
    selected: set[str],
    header: str,
) -> tuple[str, list[list[InlineKeyboardButton]]]:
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

    if selected:
        buttons.append([InlineKeyboardButton(text="✅ Чек", callback_data="lt_checkout")])

    return "\n".join(lines), buttons


async def _fetch_all_display_items(list_type, bot_name, user_page_id):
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
    by_type = _items_by_type(all_items)
    lines = [f"<b>{header}</b>\n"]

    buy = [it for it in by_type.get("🛒 Покупки", []) if it.get("status") != "Done"]
    if buy:
        preview = ", ".join(it["name"] for it in buy[:3])
        if len(buy) > 3:
            preview += " …"
        lines.append(f"🛒 Покупки ({len(buy)}) · {preview}")
    else:
        lines.append("🛒 Покупки (0)")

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
        buttons.append([InlineKeyboardButton(text=btn_text, callback_data=f"lt_{it['id'][:28]}")])
    bottom = []
    if selected:
        bottom.append(InlineKeyboardButton(text="✅ Чек", callback_data="lt_checkout"))
    bottom.append(_BACK_BTN)
    buttons.append(bottom)
    return "\n".join(lines), buttons


def render_check_screen(
    all_items: list[dict], selected: set[str],
) -> tuple[str, list[list[InlineKeyboardButton]]]:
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
                buttons.append([InlineKeyboardButton(text=btn_text, callback_data=f"lt_{it['id'][:28]}")])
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
        "bot": "arcana",
        "screen": screen,
    })


# ── Callback: navigation ──────────────────────────────────────────────────────

@router.callback_query(lambda c: c.data and c.data.startswith("list_nav_"))
async def on_list_nav(query: CallbackQuery, user_id: str = "") -> None:
    uid = query.from_user.id
    pending = pending_get(uid)
    if not pending or pending.get("action") not in ("list_select",):
        await query.answer("⏰ Сессия истекла. Отправь /list заново.")
        return
    p_user_id = pending.get("user_id", user_id)
    all_items = await _fetch_all_display_items(None, BOT_NAME, p_user_id)
    nav = query.data.replace("list_nav_", "")
    screen = nav if nav != "back" else "overview"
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


# ── Callback: toggle ─────────────────────────────────────────────────────────

@router.callback_query(lambda c: c.data and c.data.startswith("lt_") and c.data != "lt_checkout" and not c.data.startswith("lt_remain_"))
async def on_list_toggle(query: CallbackQuery, user_id: str = "") -> None:
    uid = query.from_user.id
    page_id_short = query.data.replace("lt_", "")

    if page_id_short.startswith("remain_"):
        await _handle_remain(query, user_id)
        return

    pending = pending_get(uid)
    if not pending or pending.get("action") not in ("list_select", "list_remain_select"):
        await query.answer("⏰ Сессия истекла. Отправь /list заново.")
        return

    selected: list[str] = pending.get("selected", [])
    all_items = await _fetch_all_display_items(pending.get("list_type"), BOT_NAME, pending.get("user_id", user_id))

    full_id = None
    for it in all_items:
        if it["id"].startswith(page_id_short):
            full_id = it["id"]
            break
    if not full_id:
        await query.answer("❓ Айтем не найден.")
        return

    if full_id in selected:
        selected.remove(full_id)
    else:
        selected.append(full_id)
    pending["selected"] = selected
    pending_set(uid, pending)

    is_remain = pending.get("action") == "list_remain_select"
    sel_set = set(selected)

    if is_remain:
        text, buttons = _build_list_text_and_buttons(all_items, sel_set, HEADER)
        buttons = [b for b in buttons if b[0].callback_data != "lt_checkout"]
        bottom = []
        if selected:
            bottom.append([InlineKeyboardButton(text="🗑️ Архивировать выбранное", callback_data="lt_remain_archive")])
        bottom.append([
            InlineKeyboardButton(text="✅ Оставить всё", callback_data="lt_remain_keep"),
            InlineKeyboardButton(text="🗑️ Архивировать всё", callback_data="lt_remain_archive_all"),
        ])
        buttons.extend(bottom)
    else:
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


async def _handle_remain(query: CallbackQuery, user_id: str) -> None:
    uid = query.from_user.id
    action = query.data

    if action == "lt_remain_keep":
        pending_del(uid)
        await query.answer("✅ Оставлено")
        try:
            await query.message.edit_reply_markup(reply_markup=None)
        except Exception:
            pass
        return

    pending = pending_get(uid)
    p_user_id = pending.get("user_id", user_id) if pending else user_id

    if action == "lt_remain_archive_all":
        pending_del(uid)
        remaining = await _repo.get("🛒 Покупки", BOT_NAME, p_user_id, status="Not started")
        ids = [it["id"] for it in remaining]
        names = [it["name"] for it in remaining]
        if ids:
            await _repo.archive(ids)
            await query.message.edit_text(f"🗑️ Архивировано: {', '.join(names)}\n🗒️ Список чист!", parse_mode="HTML")
        return

    if action == "lt_remain_archive":
        if not pending:
            await query.answer("⏰ Сессия истекла.")
            return
        selected = pending.get("selected", [])
        pending_del(uid)
        if not selected:
            await query.answer("Сначала выбери айтемы.")
            return
        all_items = await _fetch_all_display_items(None, BOT_NAME, p_user_id)
        items_map = {it["id"]: it for it in all_items}
        names = [items_map[p]["name"] for p in selected if p in items_map]
        await _repo.archive(selected)
        remaining = await _repo.get("🛒 Покупки", BOT_NAME, p_user_id, status="Not started")
        if remaining:
            text = f"🗑️ Архивировано: {', '.join(names)}\n🗒️ В списке: {', '.join(it['name'] for it in remaining)}"
        else:
            text = f"🗑️ Архивировано: {', '.join(names)}\n🗒️ Список чист!"
        await query.message.edit_text(text, parse_mode="HTML")


# ── Callback: checkout ────────────────────────────────────────────────────────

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
    all_items = await _fetch_all_display_items(pending.get("list_type"), BOT_NAME, p_user_id)
    items_map = {it["id"]: it for it in all_items}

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

    if check_ids:
        await _repo.mark_done(check_ids)
        names = [items_map[p]["name"] for p in check_ids if p in items_map]

        # Автозавершение группы подзадач → предложить закрыть родительскую
        # Работу (паритет с nexus/handlers/lists.py on_checkout; #АУДИТ
        # works_vs_tasks: раньше здесь не было group_complete вообще —
        # чеклист чекался, но работа никогда не предлагалась/не закрывалась).
        groups_done = set()
        for pid in check_ids:
            it = items_map.get(pid)
            if it and it.get("group"):
                remaining = [i for i in all_items
                             if i.get("type") == "📋 Чеклист"
                             and i.get("group") == it["group"]
                             and i.get("status") != "Done"
                             and i["id"] not in check_ids]
                if not remaining:
                    groups_done.add(it["group"])

        lines = [f"✅ Чеклист: {', '.join(names)}"]
        for g in groups_done:
            lines.append(f"🎉 Все подзадачи «{g}» готовы!")
        await query.message.answer("\n".join(lines), parse_mode="HTML")

        for g in groups_done:
            work_rel = ""
            for pid in check_ids:
                it = items_map.get(pid)
                if it and it.get("group") == g and it.get("work_rel"):
                    work_rel = it["work_rel"]
                    break
            if work_rel:
                kb = InlineKeyboardMarkup(inline_keyboard=[[
                    InlineKeyboardButton(text="✅ Завершить работу", callback_data=f"list_complete_work_{work_rel[:28]}"),
                    InlineKeyboardButton(text="Оставить открытой", callback_data="list_keep_work"),
                ]])
                await query.message.answer(
                    f"🎯 Завершить работу «{g}»?",
                    reply_markup=kb,
                )

    if buy_items:
        categories: dict[str, list[str]] = {}
        selected_data: dict[str, dict] = {}
        for pid, it in buy_items.items():
            cat = it.get("category", "💳 Прочее")
            categories.setdefault(cat, []).append(it["name"])
            selected_data[pid] = {"name": it["name"], "category": cat}

        pending_del(uid)
        pending_set(uid, {
            "action": "list_checkout",
            "selected": selected_data,
            "categories": categories,
            "user_id": p_user_id,
            "bot": "arcana",
        })

        lines = ["🛒 <b>Выбрано:</b>"]
        for cat, names in categories.items():
            lines.append(f"  {category_label(cat)}: {', '.join(names)}")
        lines.append("\nСколько потратила? 💳 карта / 💵 наличные?")
        await query.message.answer("\n".join(lines), parse_mode="HTML")

    try:
        await query.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass
    await query.answer("✅")


# ── Text handlers (buy/done/check/inv — same as before) ──────────────────────

_ARCANA_CATS_SET = {"🕯️ Расходники", "🌿 Травы/Масла", "🃏 Карты/Колоды", "💳 Прочее"}


def _format_buy_line(item: dict) -> str:
    name = item.get("name", "")
    cat_emoji = (item.get("category") or "").split(" ")[0] if item.get("category") else ""
    bits = [f"⬜ {name}"]
    price = item.get("price_plan")
    src = item.get("source")
    if price:
        s = f"{format_rub(price)}₽"
        if src:
            s += f" ({src})"
        bits.append("— " + s)
    elif src:
        bits.append(f"({src})")
    if cat_emoji:
        bits.append(f"· {cat_emoji}")
    return "  " + " ".join(bits)


async def handle_list_buy(msg: Message, data: dict, user_id: str = "") -> None:
    text = data.get("text", msg.text or "")

    clean = re.sub(
        r"^\s*(купить|купи|добавь в (?:покупки|список)|надо купить|нужно купить)\s*",
        "", text, flags=re.IGNORECASE,
    ).strip()
    potential_items = [w.strip() for w in re.split(r"[,\s]+и\s+|,\s*", clean) if w.strip()]
    memory_cats: dict[str, str] = {}
    if potential_items:
        try:
            memory_cats = await _repo.search_memory_categories(potential_items)
        except Exception:
            pass

    parsed = await parse_buy_text(text, bot_hint="🌒 Arcana", memory_cats=memory_cats)
    if not parsed:
        await msg.answer("⚠️ Не смог разобрать список.")
        return

    for it in parsed:
        if not it.get("category"):
            it["category"] = "🕯️ Расходники"

    arcana_items = [it for it in parsed if it["category"] in _ARCANA_CATS_SET]
    nexus_items = [it for it in parsed if it["category"] not in _ARCANA_CATS_SET]

    lines: list[str] = []
    if arcana_items:
        existing = await _repo.get(list_type="🛒 Покупки", bot_name=BOT_NAME,
                                  user_page_id=user_id, status="Not started")
        existing_names = {it["name"].lower() for it in existing}
        new_items = [it for it in arcana_items if it["name"].lower() not in existing_names]
        dupes = [it for it in arcana_items if it["name"].lower() in existing_names]

        if new_items:
            created = await _repo.add(new_items, "🛒 Покупки", BOT_NAME, user_id)
            by_name = {it["name"].lower(): it for it in new_items}
            heading = "🛒 <b>Добавлено (Arcana)</b>"
            grp = next((it.get("group") for it in new_items if it.get("group")), None)
            if grp:
                heading = f"🛒 <b>Добавлено в «{grp}»</b>"
            lines.append(heading + ":")
            plan_sum = 0.0
            for c in created:
                src = by_name.get(c["name"].lower(), {})
                merged = {**c, **{k: src.get(k) for k in (
                    "price_plan", "source", "stage", "note", "priority", "qty",
                )}}
                lines.append(_format_buy_line(merged))
                plan_sum += float(merged.get("price_plan") or 0)
            if plan_sum:
                lines.append(f"\n💰 План: {format_rub(plan_sum)}₽")
        if dupes:
            dupe_names = ", ".join(it["name"] for it in dupes)
            lines.append(f"ℹ️ Уже в списке: {dupe_names}")
    if nexus_items:
        names = ", ".join(it["name"] for it in nexus_items)
        lines.append(f"\n☀️ {names} — это к Nexus! Напиши @nexus_kailark_bot")
    if not arcana_items and nexus_items:
        lines = ["☀️ Это к Nexus! Напиши @nexus_kailark_bot"]
    await msg.answer("\n".join(lines), parse_mode="HTML")


async def handle_list_done(msg: Message, data: dict, user_id: str = "") -> None:
    text = data.get("text", msg.text or "")
    try:
        parsed = await _haiku_parse(text, _PARSE_DONE_SYSTEM)
    except Exception as e:
        logger.error("handle_list_done parse error: %s", e)
        await msg.answer("⚠️ Не смог разобрать чек.")
        return
    done_type = parsed.get("type", "list_done") if isinstance(parsed, dict) else "list_done"
    if done_type == "list_done_bulk":
        result = await _repo.check_bulk(parsed.get("total") or 0, parsed.get("breakdown", []), BOT_NAME, user_id)
        lines = [f"🧾 <b>Чек: {parsed.get('total', 0)}₽</b>"]
        for fr in result.get("finance_results", []):
            lines.append(f"  💸 {category_label(fr['category'])}: {int(fr['amount'])}₽")
        await msg.answer("\n".join(lines), parse_mode="HTML")
    else:
        items_data = parsed.get("items", [])
        category = parsed.get("category")
        if category:
            for it in items_data:
                if not it.get("category"):
                    it["category"] = category
        result = await _repo.check(items_data, BOT_NAME, user_id)
        lines = ["✅ <b>Чек записан:</b>"]
        total = 0
        for ch in result.get("checked", []):
            price = ch.get("price") or 0
            total += price
            lines.append(f"  ✓ {ch['name']}: {int(price)}₽")
        if total:
            lines.append(f"\n💰 Итого: {int(total)}₽")
        await msg.answer("\n".join(lines), parse_mode="HTML")


async def handle_list_check(msg: Message, data: dict, user_id: str = "") -> None:
    text = data.get("text", msg.text or "")
    try:
        parsed = await _haiku_parse(text, _PARSE_CHECK_SYSTEM)
    except Exception as e:
        logger.error("handle_list_check parse error: %s", e)
        await msg.answer("⚠️ Не смог разобрать чеклист.")
        return
    name = parsed.get("name", "Чеклист")
    items_raw = parsed.get("items", [])
    if not items_raw:
        pending_set(msg.from_user.id, {"action": "checklist_items", "group": name, "user_id": user_id, "bot": "arcana"})
        await msg.answer(f"📋 <b>{name}</b>\n\nОтправь пункты чеклиста.", parse_mode="HTML")
        return
    items = [{"name": it, "group": name} for it in items_raw if it]
    created = await _repo.add(items, "📋 Чеклист", BOT_NAME, user_id)
    lines = [f"📋 <b>{name}</b> ({len(created)} пунктов)"]
    for c in created:
        lines.append(f"  ◻️ {c['name']}")
    await msg.answer("\n".join(lines), parse_mode="HTML")


# ── Subtask: разбивка задачи на чеклист ────────────────────────────────────

_PARSE_SUBTASK_SYSTEM = (
    "Пользователь хочет разбить задачу/работу на подзадачи. "
    "Извлеки название задачи. Ответь ТОЛЬКО JSON без markdown:\n"
    '{"task_name": "подготовка к ритуалу"}\n'
    "- Убери служебные слова (разбей задачу, на подзадачи, и т.д.)\n"
    "- Оставь только суть"
)


async def _haiku_parse_subtask(text: str) -> str:
    try:
        parsed = await _haiku_parse(text, _PARSE_SUBTASK_SYSTEM)
        return parsed.get("task_name", "").strip()
    except Exception:
        return re.sub(
            r"разб(?:ей|ить)\s+(?:задачу|работу)\s*|\s*на\s+подзадачи\s*",
            "", text, flags=re.IGNORECASE
        ).strip()


async def handle_list_subtask(msg: Message, data: dict, user_id: str = "") -> None:
    """Разбить задачу на подзадачи (чеклист с Relation к задаче)."""
    text = data.get("text", msg.text or "")
    task_query = await _haiku_parse_subtask(text)
    if not task_query:
        await msg.answer("⚠️ Не понял какую задачу разбить.")
        return

    from core.config import config as app_config
    db_works = app_config.arcana.db_works
    tasks = await _repo.find_task(
        task_query, user_id,
        db_id=db_works or app_config.arcana.db_tasks,
        title_prop="Работа" if db_works else "Задача",
    )
    uid = msg.from_user.id

    if not tasks:
        pending_set(uid, {
            "action": "subtask_items",
            "task_id": "",
            "task_name": task_query,
            "rel_type": "work" if db_works else "task",
            "user_id": user_id,
            "bot": "arcana",
        })
        await msg.answer(
            f"❓ Работа «{task_query}» не найдена.\nСоздам чеклист без привязки.\n\n"
            f"📋 <b>{task_query}</b>\nНапиши пункты:",
            parse_mode="HTML",
        )
        return

    _rel_type = "work" if db_works else "task"

    if len(tasks) == 1:
        t = tasks[0]
        pending_set(uid, {
            "action": "subtask_items",
            "task_id": t["id"],
            "task_name": t["name"],
            "rel_type": _rel_type,
            "user_id": user_id,
            "bot": "arcana",
        })
        await msg.answer(
            f"📋 Разбиваю «{t['name']}» на подзадачи\nНапиши пункты:",
            parse_mode="HTML",
        )
        return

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
    pending_set(uid, {
        "action": "subtask_pick",
        "tasks": [{"id": t["id"], "name": t["name"]} for t in tasks[:5]],
        "rel_type": _rel_type,
        "user_id": user_id,
        "bot": "arcana",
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
    matched = None
    for t in pending.get("tasks", []):
        if t["id"].startswith(id_prefix):
            matched = t
            break
    if not matched:
        await query.answer("❓ Не найдена.")
        return
    p_user_id = pending.get("user_id", user_id)
    _rel_type = pending.get("rel_type", "task")
    pending_del(uid)
    pending_set(uid, {
        "action": "subtask_items",
        "task_id": matched["id"],
        "task_name": matched["name"],
        "rel_type": _rel_type,
        "user_id": p_user_id,
        "bot": "arcana",
    })
    await query.message.edit_text(
        f"📋 Разбиваю «{matched['name']}» на подзадачи\nНапиши пункты:",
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


async def handle_list_inv_add(msg: Message, data: dict, user_id: str = "") -> None:
    text = data.get("text", msg.text or "")
    try:
        parsed = await _haiku_parse(text, _PARSE_INV_SYSTEM)
    except Exception:
        await msg.answer("⚠️ Не смог разобрать.")
        return
    items = [{"name": parsed.get("item", ""), "quantity": parsed.get("quantity") or 1, "note": parsed.get("note", ""), "category": parsed.get("category", "🕯️ Расходники")}]
    created = await _repo.add(items, "📦 Инвентарь", BOT_NAME, user_id)
    if created:
        c = created[0]
        await msg.answer(f"📦 <b>Инвентарь:</b> {c['name']} добавлен · {category_label(c.get('category', ''))}", parse_mode="HTML")
        uid = msg.from_user.id
        pending_set(uid, {
            "action": "inv_expiry",
            "item_id": c["id"],
            "item_name": c["name"],
            "user_id": user_id,
            "bot": "arcana",
        })
        kb = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="⏭️ Пропустить", callback_data="list_skip_expiry"),
        ]])
        await msg.answer(
            "📅 Срок годности? (напиши дату, например <code>2026-06-15</code>)",
            parse_mode="HTML", reply_markup=kb,
        )


async def handle_list_inv_search(msg: Message, data: dict, user_id: str = "") -> None:
    text = data.get("text", msg.text or "")
    query = extract_inventory_query(text)
    results = await _repo.inventory_search(query, BOT_NAME, user_id)
    if not results:
        existing_buy = await _repo.get(list_type="🛒 Покупки", bot_name=BOT_NAME,
                                      user_page_id=user_id, status="Not started")
        already = any(query.lower() in it["name"].lower() for it in existing_buy)
        if already:
            await msg.answer(f"📦 «{query}» нет в инвентаре. Уже в списке покупок ✅")
        else:
            await msg.answer(f"❌ «{query}» не найден в инвентаре.")
        return
    lines = [f"📦 <b>Инвентарь: {query}</b>"]
    for r in results:
        qty = f" × {int(r['quantity'])}" if r.get("quantity") else ""
        note = f" — {r['why']}" if r.get("why") else (f" — {r['note']}" if r.get("note") else "")
        lines.append(f"  ✓ {r['name']}{qty}{note}")
    await msg.answer("\n".join(lines), parse_mode="HTML")


async def handle_list_inv_update(msg: Message, data: dict, user_id: str = "") -> None:
    text = data.get("text", msg.text or "")
    try:
        parsed = await _haiku_parse(text, _PARSE_INV_UPDATE_SYSTEM)
    except Exception:
        await msg.answer("⚠️ Не смог разобрать.")
        return
    result = await _repo.inventory_update(parsed.get("item", ""), parsed.get("quantity") or 0, BOT_NAME, user_id)
    if result.get("error") == "not_found":
        await msg.answer(f"❓ «{parsed.get('item', '')}» не найден в инвентаре.")
        return
    if result.get("suggest_buy"):
        await msg.answer(f"📦 {result['updated']} — закончился, архивирован.")
    else:
        await msg.answer(f"📦 {result['updated']}: осталось {result.get('quantity', 0)}")


# ── Pending handler ───────────────────────────────────────────────────────────

async def handle_list_pending(msg: Message, user_id: str = "") -> bool:
    uid = msg.from_user.id
    pending = pending_get(uid)
    if not pending or pending.get("bot") != "arcana":
        return False

    action = pending.get("action")
    text = (msg.text or "").strip()

    if action in ("list_select", "list_remain_select"):
        return False

    if action == "checklist_items":
        pending_del(uid)
        raw_items = []
        lines = text.split("\n")
        # wave8.49: многострочный ввод — режем по строкам, чтобы запятая внутри пункта не дробила его.
        parts_iter = lines if len(lines) > 1 else lines[0].split(",")
        for part in parts_iter:
            part = part.strip().lstrip("•·-–— ").strip()
            if part:
                raw_items.append(part)
        group = pending.get("group", "Чеклист")
        items = [{"name": it, "group": group} for it in raw_items]
        created = await _repo.add(items, "📋 Чеклист", BOT_NAME, pending.get("user_id", user_id))
        lines = [f"📋 <b>{group}</b> ({len(created)} пунктов)"]
        for c in created:
            lines.append(f"  ◻️ {c['name']}")
        await msg.answer("\n".join(lines), parse_mode="HTML")
        return True

    if action == "subtask_items":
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
        lines = [f"📋 <b>{task_name}</b> — {len(created)} подзадач:"]
        for c in created:
            lines.append(f"  ⬜ {c['name']}")
        await msg.answer("\n".join(lines), parse_mode="HTML")
        return True

    if action == "list_checkout":
        if not re.search(r"\d", text):
            pending_del(uid)
            return False
        categories = pending.get("categories", {})
        selected_data = pending.get("selected", {})
        p_user_id = pending.get("user_id", user_id)

        try:
            parsed = await _haiku_parse(text, _checkout_parse_system(categories))
        except Exception:
            await msg.answer("⚠️ Не смог разобрать. Попробуй: «2500 картой»")
            return True

        total = parsed.get("total") or 0
        source = parsed.get("source", "💳 Карта")
        breakdown = parsed.get("breakdown", [])
        named_sum = sum(b.get("amount") or 0 for b in breakdown)
        if not total:
            total = named_sum

        _REST_WORDS = {"остальное", "прочее", "остаток", "rest", "другое"}
        named_cats: dict[str, float] = {}
        rest_amount: float = 0
        for b in breakdown:
            raw_cat = b.get("category", "")
            amount = b.get("amount") or 0
            if raw_cat.lower().strip() in _REST_WORDS:
                rest_amount += amount
                continue
            matched = None
            for full_cat in categories:
                clean = full_cat.split(" ", 1)[-1].lower() if " " in full_cat else full_cat.lower()
                if clean in raw_cat.lower() or raw_cat.lower() in clean:
                    matched = full_cat
                    break
            named_cats[matched or raw_cat] = amount

        remaining_cats = [c for c in categories if c not in named_cats]
        named_total = sum(named_cats.values())
        if total:
            remainder = total - named_total
        else:
            remainder = rest_amount

        if len(remaining_cats) == 1 and remainder > 0:
            named_cats[remaining_cats[0]] = remainder
        elif len(remaining_cats) > 1 and remainder > 0:
            first_cat = remaining_cats[0]
            rest = remaining_cats[1:]
            pending_del(uid)
            pending_set(uid, {
                "action": "list_checkout_split",
                "named_cats": named_cats, "remaining_cats": rest,
                "remainder": remainder, "total": total, "source": source,
                "selected": selected_data, "categories": categories,
                "user_id": p_user_id, "asking_cat": first_cat, "bot": "arcana",
            })
            await msg.answer(f"Осталось {int(remainder)}₽ на {', '.join(remaining_cats)}.\nСколько на {first_cat}?")
            return True
        elif not remaining_cats and not named_cats and total > 0 and len(categories) == 1:
            named_cats[list(categories.keys())[0]] = total

        pending_del(uid)
        await _finalize_checkout(msg, named_cats, source, selected_data, categories, p_user_id)
        return True

    if action == "list_checkout_split":
        if not re.search(r"\d", text):
            pending_del(uid)
            return False
        price_match = re.search(r"(\d+(?:[.,]\d+)?)\s*[кk]?", text)
        if not price_match:
            await msg.answer("⚠️ Напиши число, например: 800")
            return True
        amount = float(price_match.group(1).replace(",", "."))
        if "к" in text.lower() or "k" in text.lower():
            amount *= 1000

        asking_cat = pending.get("asking_cat", "")
        named_cats = pending.get("named_cats", {})
        named_cats[asking_cat] = amount
        remaining_cats = pending.get("remaining_cats", [])
        remainder = pending.get("remainder") or 0 - amount

        if len(remaining_cats) == 1 and remainder > 0:
            named_cats[remaining_cats[0]] = remainder
            pending_del(uid)
            await _finalize_checkout(msg, named_cats, pending.get("source", "💳 Карта"),
                                     pending.get("selected", {}), pending.get("categories", {}),
                                     pending.get("user_id", user_id))
        elif remaining_cats:
            next_cat = remaining_cats[0]
            pending["named_cats"] = named_cats
            pending["remaining_cats"] = remaining_cats[1:]
            pending["remainder"] = remainder
            pending["asking_cat"] = next_cat
            pending_set(uid, pending)
            await msg.answer(f"Сколько на {next_cat}? (осталось {int(remainder)}₽)")
        else:
            pending_del(uid)
            await _finalize_checkout(msg, named_cats, pending.get("source", "💳 Карта"),
                                     pending.get("selected", {}), pending.get("categories", {}),
                                     pending.get("user_id", user_id))
        return True

    if action == "inv_expiry":
        skip_words = {"пропустить", "пропусти", "нет", "—", "-", "skip", "не надо", "без"}
        if text.lower().strip() in skip_words:
            pending_del(uid)
            await msg.answer("📦 Ок, без срока годности.")
            return True
        date_match = re.search(r"\d{4}-\d{2}-\d{2}", text)
        if date_match:
            pending_del(uid)
            item_id = pending.get("item_id", "")
            if item_id:
                await _repo.set_expiry(item_id, date_match.group())
                item_name = pending.get("item_name", "")
                await msg.answer(f"📦 {item_name} — срок годности: {date_match.group()}")
            return True
        pending_del(uid)
        await msg.answer("⚠️ Не распознал дату. Формат: <code>YYYY-MM-DD</code>. Пропускаю.", parse_mode="HTML")
        return True

    return False


async def _finalize_checkout(msg, named_cats, source, selected_data, categories, user_page_id):
    lines = ["✅ <b>Чек записан:</b>"]
    for cat, amount in named_cats.items():
        if amount <= 0:
            continue
        item_names = categories.get(cat, [])
        title = ", ".join(item_names) if item_names else cat
        await _repo.record_purchase(float(amount), cat, source, title, BOT_NAME, user_page_id)
        lines.append(f"  {category_label(cat)}: {int(amount)}₽ ({title})")

    page_ids = list(selected_data.keys())
    if page_ids:
        await _repo.mark_done(page_ids)

    total = sum(named_cats.values())
    lines.append(f"\n💰 Итого: {int(total)}₽ · {source}")
    await msg.answer("\n".join(lines), parse_mode="HTML")


# ── Callback: пропустить срок годности ────────────────────────────────────────

@router.callback_query(lambda c: c.data == "list_skip_expiry")
async def on_skip_expiry(query: CallbackQuery, user_id: str = "") -> None:
    uid = query.from_user.id
    pending_del(uid)
    try:
        await query.message.edit_text("📦 Готово, без срока годности.")
    except Exception:
        pass
    await query.answer()


# ── Callback: вычеркнуть из списка после записи расхода ──────────────────────

@router.callback_query(lambda c: c.data and c.data.startswith("list_cross_") and c.data != "list_cross_no")
async def on_list_cross(query: CallbackQuery, user_id: str = "") -> None:
    page_id_short = query.data.replace("list_cross_", "")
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
    await _repo.mark_item_done(full_id)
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


# ── Callback: завершить Работу после автозавершения группы подзадач ─────────
# (паритет с nexus/handlers/lists.py on_complete_task; work_rel — уже полный
# PG id (короткая цифровая строка), обрезка [:28] в кнопке выше — no-op на
# практике, но держим тот же формат, что и у Nexus.)

@router.callback_query(lambda c: c.data and c.data.startswith("list_complete_work_"))
async def on_complete_work(query: CallbackQuery, user_id: str = "") -> None:
    """Завершить работу после автозавершения всех подзадач."""
    work_id = query.data.replace("list_complete_work_", "")
    # Повторяющаяся работа: чеклист закрыт = «Готово» за сегодня, серия идёт дальше (#375),
    # тот же complete_recurring_work, что у кнопки напоминания и Mini App.
    from arcana.repos.pg_works_repo import PgWorksRepo
    _work = await PgWorksRepo().find_by_id(work_id)
    if _work and _work.repeat and _work.repeat != "Нет":
        from arcana.work_cycle import complete_recurring_work
        from core.shared_handlers import get_user_tz
        tz_offset = int(await get_user_tz(query.from_user.id))
        _, nxt = await complete_recurring_work(
            work_id, _work, _work.title, tz_offset=tz_offset,
            chat_id=query.message.chat.id, tg_id=query.from_user.id)
        try:
            await query.message.edit_reply_markup()
        except Exception:
            pass
        await query.answer("✅ Отмечено!")
        tail = f" Следующий раз: {nxt}" if nxt else ""
        await query.message.reply(f"🔄 Повторяющаяся работа отмечена.{tail}")
        return
    from arcana.work_cycle import finish_work
    result = await finish_work(work_id)
    if result:
        try:
            await query.message.edit_reply_markup()
        except Exception:
            pass
        await query.answer("✅ Работа завершена!")
        await query.message.reply("✅ Работа отмечена как выполненная!")
    else:
        await query.answer("⚠️ Не удалось обновить.", show_alert=True)


@router.callback_query(lambda c: c.data == "list_keep_work")
async def on_keep_work(query: CallbackQuery, user_id: str = "") -> None:
    try:
        await query.message.edit_reply_markup()
    except Exception:
        pass
    await query.answer("👌 Работа остаётся открытой")
