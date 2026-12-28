"""arcana/handlers/ritual_writeoff.py — списание расходников после ритуала.

После сохранения ритуала с непустым полем «Расходники» бот:
 1. Парсит строку через Haiku → [{name, qty, unit}].
 2. Ищет в инвентаре (Тип=📦 Инвентарь, Бот=🌒 Arcana, name LIKE).
 3. Кидает inline-сообщение с превью списания + кнопками
    [✅ Списать] [✏️ Поправить] [❌ Не списывать].
 4. На ✅ — обновляет Количество. Если новое <= 0 → Archived.
 5. На ✏️ — pending_state, ждём правок текстом «соль 100г», пересчитывает.
 6. На ❌ — ничего не делает.
"""
from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
import time
from typing import List, Optional

from aiogram import Router, F
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from core.claude_client import ask_claude
from core.list_manager import inventory_search
from core.arcana_gate import rituals as rituals_gate
from arcana.handlers import practice_undo

logger = logging.getLogger("arcana.ritual_writeoff")

router = Router()

BOT_NAME = "🌒 Arcana"

# ── Pending state (sqlite) ───────────────────────────────────────────────────

from core.data_paths import data_db_path as _data_db_path  # volume /app/data, не корень
_DB = _data_db_path("pending_writeoff.db")
_TTL = 1800  # 30 min


def _con() -> sqlite3.Connection:
    con = sqlite3.connect(_DB)
    con.execute(
        "CREATE TABLE IF NOT EXISTS pending_writeoff "
        "(uid INTEGER PRIMARY KEY, data TEXT, ts REAL)"
    )
    con.commit()
    return con


def _save(uid: int, data: dict) -> None:
    with _con() as c:
        c.execute(
            "INSERT OR REPLACE INTO pending_writeoff (uid, data, ts) VALUES (?,?,?)",
            (uid, json.dumps(data, ensure_ascii=False), time.time()),
        )


def _load(uid: int) -> Optional[dict]:
    with _con() as c:
        row = c.execute("SELECT data, ts FROM pending_writeoff WHERE uid=?", (uid,)).fetchone()
    if not row:
        return None
    if time.time() - row[1] > _TTL:
        _drop(uid)
        return None
    return json.loads(row[0])


def _drop(uid: int) -> None:
    with _con() as c:
        c.execute("DELETE FROM pending_writeoff WHERE uid=?", (uid,))


# ── Parser ───────────────────────────────────────────────────────────────────

PARSE_SUPPLIES_SYSTEM = (
    "Извлеки список расходников из текста. Ответь ТОЛЬКО JSON без markdown:\n"
    '{"items": [{"name": "соль", "qty": 50, "unit": "г"}]}\n'
    "qty — число, unit — «г», «мл», «шт», «капл» или null."
)


def _heuristic_parse(text: str) -> List[dict]:
    """Резервный парсер если Haiku не отвечает."""
    items: List[dict] = []
    for chunk in re.split(r"[,;\n]+", text or ""):
        chunk = chunk.strip()
        if not chunk:
            continue
        m = re.match(r"^(.+?)\s+(\d+(?:\.\d+)?)\s*(г|мл|шт|капл|кап)?$", chunk, re.IGNORECASE)
        if m:
            items.append({"name": m.group(1).strip(), "qty": float(m.group(2)),
                           "unit": (m.group(3) or "").lower()})
        else:
            items.append({"name": chunk, "qty": None, "unit": ""})
    return items


async def parse_supplies(text: str) -> List[dict]:
    if not text or not text.strip():
        return []
    try:
        raw = await ask_claude(
            f"Текст: {text}",
            system=PARSE_SUPPLIES_SYSTEM,
            max_tokens=300,
            role="parse",
            temperature=0,
        )
        # Снимаем ```json ... ``` если есть
        s = (raw or "").strip()
        s = re.sub(r"```(?:json)?\s*|\s*```", "", s, flags=re.IGNORECASE)
        m = re.search(r"\{.*\}", s, flags=re.DOTALL)
        if m:
            data = json.loads(m.group(0))
            items = data.get("items") or []
            if items:
                return items
    except Exception as e:
        logger.warning("parse_supplies haiku failed: %s", e)
    return _heuristic_parse(text)


# ── Match against inventory ──────────────────────────────────────────────────

async def _match_inventory(items: List[dict], user_id: str) -> List[dict]:
    """Для каждого айтема — ищем в инвентаре, считаем превью списания."""
    out: List[dict] = []
    for it in items:
        name = (it.get("name") or "").strip()
        qty = it.get("qty")
        unit = it.get("unit") or ""
        if not name:
            continue
        matches = await inventory_search(name, BOT_NAME, user_id)
        if matches:
            inv = matches[0]
            current = float(inv.get("quantity") or 0)
            new_qty = current - float(qty or 0)
            out.append({
                "name": inv.get("name") or name,
                "needed": qty,
                "unit": unit,
                "current": current,
                "after": new_qty,
                "found": True,
                "inventory_name": inv.get("name") or name,
            })
        else:
            out.append({
                "name": name, "needed": qty, "unit": unit,
                "current": None, "after": None, "found": False,
            })
    return out


def _format_preview(rows: List[dict]) -> str:
    lines = ["🕯️ Списать из инвентаря?"]
    for r in rows:
        unit = r.get("unit") or ""
        if r["found"]:
            lines.append(
                f"• {r['name']} (есть {_fmt_num(r['current'])}{unit}) "
                f"→ −{_fmt_num(r['needed'])}{unit} = {_fmt_num(r['after'])}{unit}"
            )
        else:
            lines.append(f"• {r['name']} (НЕТ В ИНВЕНТАРЕ) — добавить?")
    return "\n".join(lines)


def _fmt_num(x) -> str:
    if x is None:
        return "?"
    if isinstance(x, float) and x.is_integer():
        return str(int(x))
    return str(x)


def _kb(uid: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="✅ Списать", callback_data=f"wo_apply:{uid}"),
        InlineKeyboardButton(text="✏️ Поправить", callback_data=f"wo_edit:{uid}"),
        InlineKeyboardButton(text="❌ Не списывать", callback_data=f"wo_cancel:{uid}"),
    ]])


# ── Public API: вызывается из handle_add_ritual ──────────────────────────────

async def propose_writeoff(
    message: Message,
    supplies_text: str,
    user_id: str = "",
    ritual_id: str = "",
) -> None:
    """Распарсить расходники + показать сообщение с превью + сохранить pending."""
    if not supplies_text or not supplies_text.strip():
        return
    items = await parse_supplies(supplies_text)
    if not items:
        return
    rows = await _match_inventory(items, user_id)
    if not rows:
        return
    uid = message.from_user.id
    _save(uid, {"rows": rows, "user_id": user_id, "ritual_id": ritual_id or ""})
    await message.answer(_format_preview(rows), reply_markup=_kb(uid))


# ── Callbacks ────────────────────────────────────────────────────────────────

@router.callback_query(F.data.startswith("wo_apply:"))
async def cb_apply(cb: CallbackQuery, user_id: str = "") -> None:
    uid = int(cb.data.split(":", 1)[1])
    if cb.from_user.id != uid:
        return
    pending = _load(uid)
    if not pending:
        await cb.answer("Запрос устарел.")
        return
    done = await rituals_gate.write_off(pending.get("user_id") or user_id, pending["rows"],
                                        pending.get("ritual_id") or "")
    if done.outcome != rituals_gate.SAVED:
        _drop(uid)
        await cb.answer("Расходники этого ритуала уже списаны.", show_alert=True)
        return
    notes = done.notes
    _drop(uid)
    await cb.answer("Списано.")
    text = "🕯️ Списано:\n" + "\n".join(f"• {n}" for n in notes)
    undo = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(
        text="↩️ Вернуть", callback_data=f"writeoff_undo:{min(done.writes)}:{max(done.writes)}")]]) if done.writes else None
    try:
        await cb.message.edit_text(text, reply_markup=undo)
    except Exception:
        await cb.message.answer(text, reply_markup=undo)


@router.callback_query(F.data.startswith("writeoff_undo:"))
async def cb_writeoff_undo(cb: CallbackQuery, user_id: str = "") -> None:
    ids = cb.data.split(":")[1:]
    ok = len(ids) == 2 and all(i.isdigit() for i in ids)
    outcome = await rituals_gate.undo_write_off(user_id, int(ids[0]), int(ids[1])) if ok else "not_found"
    words = practice_undo.WORDS.get(outcome, "Вернула не всё: что с тех пор меняли, оставила")
    await cb.answer(words, show_alert=outcome != "undone")
    if outcome in ("undone", "already_undone"):
        try:
            await cb.message.edit_text(practice_undo.WORDS["undone"])
        except Exception:
            pass


@router.callback_query(F.data.startswith("ritual_undo:"))
async def cb_ritual_undo(cb: CallbackQuery, user_id: str = "") -> None:
    await practice_undo.press(cb, user_id, rituals_gate.undo_save)


@router.callback_query(F.data.startswith("rit_verdict_undo:"))
async def cb_ritual_verdict_undo(cb: CallbackQuery, user_id: str = "") -> None:
    await practice_undo.press(cb, user_id, rituals_gate.undo_verdict)


@router.callback_query(F.data.startswith("wo_cancel:"))
async def cb_cancel(cb: CallbackQuery, user_id: str = "") -> None:
    uid = int(cb.data.split(":", 1)[1])
    if cb.from_user.id != uid:
        return
    _drop(uid)
    await cb.answer("Не списываем.")
    try:
        await cb.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass


@router.callback_query(F.data.startswith("wo_edit:"))
async def cb_edit(cb: CallbackQuery, user_id: str = "") -> None:
    uid = int(cb.data.split(":", 1)[1])
    if cb.from_user.id != uid:
        return
    pending = _load(uid)
    if not pending:
        await cb.answer("Запрос устарел.")
        return
    pending["awaiting_edit"] = True
    _save(uid, pending)
    await cb.answer()
    await cb.message.answer(
        "✏️ Пришли исправленный список одной строкой, например:\n"
        "<code>соль 100г, свеча 1шт</code>",
        parse_mode="HTML",
    )


# ── Text intercept (called from base.py) ─────────────────────────────────────

async def handle_pending_edit(message: Message, text: str, user_id: str = "") -> bool:
    """Если у юзера есть pending writeoff в режиме awaiting_edit — обновить
    список и показать новое превью. Возвращает True если перехватили."""
    uid = message.from_user.id
    pending = _load(uid)
    if not pending or not pending.get("awaiting_edit"):
        return False
    items = await parse_supplies(text)
    if not items:
        await message.answer("Не понял список — попробуй ещё раз.")
        return True
    rows = await _match_inventory(items, pending.get("user_id") or user_id)
    pending["rows"] = rows
    pending["awaiting_edit"] = False
    _save(uid, pending)
    await message.answer(_format_preview(rows), reply_markup=_kb(uid))
    return True
