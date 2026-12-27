"""Money commands: debts, goals, the cushion, what is owed to her, limits, one-time expenses.

Moved out of nexus/handlers/finance.py (#475)."""
from __future__ import annotations

import json
import re
from aiogram import F
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from core.deeds.money import note_amount
from core.budget import cat_link as _cat_link, parse_deadline as _parse_deadline
from core.claude_client import ask_claude
from core.config import FINANCE_CATEGORIES as CATEGORIES
from datetime import date as _date
from nexus.handlers.finance_windfall import _STALE_BUTTON, _asker, _offer_to_cushion
from typing import Optional, Tuple
from nexus.handlers import finance

router = finance.router
logger = finance.logger


def _parse_k_amount(s: str) -> int:
    """Parse amount with к/k suffix: '10к' -> 10000."""
    s = s.strip().lower().replace(" ", "")
    if s.endswith("к") or s.endswith("k"):
        return int(float(s[:-1]) * 1000)
    return int(float(s))


def _recalc_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="🔄 Пересчитать бюджет", callback_data="budget_recalc_full"),
        InlineKeyboardButton(text="❌ Не надо", callback_data="msg_hide"),
    ]])


# ── Переплата при закрытии долга (reduce_amount overpaid) ────────────────────


async def _notify_overpaid(message: Message, overpaid: float, user_id: str = "") -> None:
    """Долг закрыт с излишком — не молчим, предлагаем кнопку."""
    await _offer_to_cushion(message, overpaid, _asker(message), user_id,
                            "debt_overpaid", "переплата по долгу", "Долг закрыт, переплату")


@router.callback_query(F.data.startswith(("windfall_", "overpaid_", "cushion_")))
async def on_stale_money_button(call: CallbackQuery) -> None:
    """Кнопки сообщений до этой версии (без токена): ничего не двигаем."""
    await call.answer(_STALE_BUTTON, show_alert=True)


async def _deactivate_debt(name: str, user_id: str = "") -> bool:
    """Deactivate a debt. Returns True if found."""
    from core.repos.pg_debts_repo import _repo as _debt_repo
    return await _debt_repo.deactivate(user_id, "i_owe", name)


async def _partial_debt_payment(name: str, payment: int, user_id: str = "") -> Optional[Tuple[int, float]]:
    """Reduce debt by payment. Returns (new_amount, overpaid) or None if not found.

    overpaid > 0 — платёж больше остатка долга: долг закрыт (new_amount=0),
    излишек не потерян, caller решает что с ним делать (см. вызывающие места)."""
    from core.repos.pg_debts_repo import _repo as _debt_repo
    result = await _debt_repo.reduce_amount(user_id, "i_owe", name, float(payment))
    if result is None:
        return None
    new_amount, _closed, overpaid = result
    return int(new_amount), overpaid


async def _deactivate_goal(name: str, user_id: str = "", achieved: bool = False) -> bool:
    """Close a goal in the goals table (#205). Returns True if found."""
    if not user_id:
        return False
    from core.repos.pg_goals_repo import _repo as _goals_repo
    return await _goals_repo.set_status(
        user_id, name, "achieved" if achieved else "dropped"
    )


async def _save_debt(name: str, amount: int, deadline: str, user_id: str = "") -> None:
    """Create or update a debt in the debts table."""
    from core.repos.pg_debts_repo import _repo as _debt_repo
    await _debt_repo.upsert(
        user_id, name, "i_owe",
        amount=float(amount),
        deadline=deadline or None,
    )


async def _save_goal(name: str, amount: int, user_id: str = "", monthly: int = 0) -> None:
    """Create / update a goal in the goals table (#205)."""
    from core.repos.pg_goals_repo import _repo as _goals_repo
    await _goals_repo.upsert(user_id, name, target=float(amount), monthly=float(monthly))


async def handle_debt_command(message: Message, user_id: str = "") -> None:
    """Handle debt operations: close, new, partial payment."""
    text = (message.text or "").strip()

    # "закрыла долг ***" / "погасила долг Нюше"
    close_m = re.search(r'(?:закрыла?|погасила?)\s+долг\s+(\S+)', text, re.I)
    if close_m:
        name = close_m.group(1)
        found = await _deactivate_debt(name, user_id)
        if found:
            await message.answer(
                f"🎉 <b>Долг {name} закрыт!</b> Молодец, Кай!",
                reply_markup=_recalc_keyboard(), parse_mode="HTML",
            )
        else:
            await message.answer(f"🤔 Не нашла долг «{name}» в памяти.", parse_mode="HTML")
        return

    # "новый долг Нюша 10к до июня"
    new_m = re.search(r'новый\s+долг\s+(\S+)\s+(\d+[кk]?\d*)\s*(?:до\s+(.+))?', text, re.I)
    if new_m:
        name = new_m.group(1)
        amount = _parse_k_amount(new_m.group(2))
        deadline = (new_m.group(3) or "").strip()
        await _save_debt(name, amount, deadline, user_id)
        dl_str = f" до {deadline}" if deadline else ""
        await message.answer(
            f"📋 Записала долг: <b>{name} — {amount:,.0f}₽</b>{dl_str}",
            reply_markup=_recalc_keyboard(), parse_mode="HTML",
        )
        return

    # "отдала Ане 10к" / "погасила Саше 8к"
    partial_m = re.search(r'(?:отдала?|погасила?)\s+(\S+)\s+(\d+[кk]?\d*)', text, re.I)
    if partial_m:
        name = partial_m.group(1)
        amount = _parse_k_amount(partial_m.group(2))
        result = await _partial_debt_payment(name, amount, user_id)
        if result is None:
            await message.answer(f"🤔 Не нашла долг «{name}» в памяти.", parse_mode="HTML")
        else:
            remaining, overpaid = result
            if remaining == 0:
                await message.answer(
                    f"🎉 <b>Долг {name} полностью закрыт!</b> Ты молодец!",
                    reply_markup=_recalc_keyboard(), parse_mode="HTML",
                )
                if overpaid > 0:
                    await _notify_overpaid(message, overpaid, user_id)
            else:
                await message.answer(
                    f"💰 Внесла {amount:,.0f}₽ за долг {name}\n📋 Осталось: <b>{remaining:,.0f}₽</b>",
                    reply_markup=_recalc_keyboard(), parse_mode="HTML",
                )
        return

    await message.answer("🤔 Не поняла команду. Примеры:\n<i>новый долг Нюша 10к до июня\nзакрыла долг ***\nотдала *** 25к</i>", parse_mode="HTML")


# ── Подушка — отдельный трекер накоплений ────────────────────────────────────

_CUSHION_DEPOSIT_RE = re.compile(
    r"(?:положил|отложил|закинул|кинул|добав\w*|перевел\w*|скинул|внесл)\w*", re.IGNORECASE,
)
_CUSHION_AMOUNT_RE = re.compile(r"(\d[\d\s]*(?:[.,]\d+)?\s*[кk]?)", re.IGNORECASE)


async def handle_cushion_command(message: Message, text: str = "", user_id: str = "") -> None:
    """Подушка: пополнение баланса или установка цели-ориентира.

    "положила в подушку 5000" / "добавь в подушку 5к" → +5000 к балансу.
    "подушка 300000" / "измени подушку на 300к" / "подушка цель 300к" → цель.
    """
    from core.repos.pg_cushion_repo import _repo as _cushion_repo

    text = (text or message.text or "").strip()
    amt_m = _CUSHION_AMOUNT_RE.search(re.sub(r"подушк\w*", " ", text, flags=re.IGNORECASE))
    if not amt_m:
        await message.answer(
            "🤔 Не поняла сумму. Примеры:\n"
            "<i>положила в подушку 5000\nподушка цель 300000</i>",
            parse_mode="HTML",
        )
        return
    amount = _parse_k_amount(amt_m.group(1).replace(" ", "").replace(",", "."))
    if amount <= 0:
        await message.answer("🤔 Сумма должна быть больше нуля.", parse_mode="HTML")
        return

    is_deposit = bool(_CUSHION_DEPOSIT_RE.search(text))
    try:
        await message.react([{"type": "emoji", "emoji": "🫡"}])
    except Exception:
        pass

    if is_deposit:
        new_balance = await _cushion_repo.add_to_balance(
            user_id, amount, source="manual", note="",
        )
        c = await _cushion_repo.get(user_id)
        target = c.target if c else None
        tail = ""
        if target:
            pct = int(round(100 * new_balance / target)) if target else 0
            tail = " / {:,.0f}₽ ({}%)".format(target, pct)
        await message.answer(
            "🛡️ Положила <b>{:,.0f}₽</b> в подушку.\nТеперь в ней: <b>{:,.0f}₽</b>{}".format(
                amount, new_balance, tail),
            parse_mode="HTML",
        )
    else:
        await _cushion_repo.set_target(user_id, float(amount))
        c = await _cushion_repo.get(user_id)
        balance = c.balance if c else 0
        await message.answer(
            "🛡️ Цель подушки: <b>{:,.0f}₽</b>\nСейчас накоплено: {:,.0f}₽".format(amount, balance),
            parse_mode="HTML",
        )


def _first_burning_debt_name(debts: list) -> str:
    """Имя первого горящего долга (по дедлайну, monthly_payment > 0). '' если нет."""
    dated = []
    for d in debts or []:
        mp = d.get("monthly_payment") or d.get("monthly") or 0
        try:
            mp = float(mp or 0)
        except (TypeError, ValueError):
            mp = 0.0
        if mp <= 0:
            continue
        dl = _parse_deadline(str(d.get("deadline") or ""))
        dated.append((dl or _date.max, d.get("name", "")))
    if not dated:
        return ""
    dated.sort(key=lambda t: t[0])
    return dated[0][1]


def _nearest_goal(goals: list) -> dict:
    """Ближайшая цель: по распознанной дате unlock, иначе — по наименьшей сумме."""
    def _key(g):
        d = _parse_deadline(str(g.get("deadline") or g.get("starts_after") or ""))
        return (0, d) if d else (1, float(g.get("target", 0) or 0))
    return sorted(goals, key=_key)[0]


# ── they_owe: мне должны ──────────────────────────────────────────────────────

_THEY_OWE_PRONOUNS: frozenset = frozenset({
    "я", "мне", "меня", "он", "она", "они", "нам", "нас", "его", "её", "их", "вы", "вам",
})

_THEY_OWE_CREATE_RE = re.compile(
    r'\b(?:дала?(?:\s+в\s+долг)?|одолжила?)\s+(\S+)\s+(\d+[кk]?\d*)(?:\s+до\s+(.+))?',
    re.IGNORECASE,
)
_THEY_OWE_RETURN_RE = re.compile(
    r'^(\S+)\s+вернул[аи]?\s+(?:долг\b|(\d+[кk]?\d*))',
    re.IGNORECASE,
)


async def _save_they_owe(name: str, amount: int, deadline: str, user_id: str = "") -> None:
    """Create or update a they_owe debt (someone owes Кай)."""
    from core.repos.pg_debts_repo import _repo as _debt_repo
    await _debt_repo.upsert(
        user_id, name, "they_owe",
        amount=float(amount),
        deadline=deadline or None,
    )


async def _deactivate_they_owe(name: str, user_id: str = "") -> bool:
    """Close a they_owe debt. Returns True if found."""
    from core.repos.pg_debts_repo import _repo as _debt_repo
    return await _debt_repo.deactivate(user_id, "they_owe", name)


async def _partial_they_owe_payment(name: str, payment: int, user_id: str = "") -> Optional[Tuple[int, float]]:
    """Record partial return of a they_owe debt. Returns (new_amount, overpaid) or None if not found.

    overpaid > 0 — вернули больше, чем был должен: долг закрыт (new_amount=0),
    излишек не потерян, caller решает что с ним делать (см. вызывающее место)."""
    from core.repos.pg_debts_repo import _repo as _debt_repo
    result = await _debt_repo.reduce_amount(user_id, "they_owe", name, float(payment))
    if result is None:
        return None
    new_amount, _closed, overpaid = result
    return int(new_amount), overpaid


async def handle_they_owe_command(message: Message, user_id: str = "") -> None:
    """Handle they_owe operations: record a loan given, partial/full return, view list."""
    text = (message.text or "").strip()

    # "мне должны" / "мои должники" → список
    if re.search(r'мне\s+должны\b|мои\s+должник', text, re.I):
        from core.repos.pg_debts_repo import _repo as _debt_repo
        debts = await _debt_repo.list_active(user_id, kind="they_owe")
        if not debts:
            await message.answer("👀 Никто тебе ничего не должен.", parse_mode="HTML")
        else:
            lines = ["<b>👥 Мне должны:</b>"]
            total = 0.0
            for d in debts:
                dl_part = f" · до {d.deadline}" if d.deadline else ""
                lines.append(f"  <i>{d.name} — {int(d.amount):,}₽{dl_part}</i>")
                total += d.amount
            lines.append(f"<b>Итого: {int(total):,}₽</b>")
            await message.answer("\n".join(lines), parse_mode="HTML")
        return

    # "[Имя] вернул[а] [сумму|долг]"
    ret_m = _THEY_OWE_RETURN_RE.search(text)
    if ret_m:
        name = ret_m.group(1)
        if name.lower() not in _THEY_OWE_PRONOUNS:
            amount_str = ret_m.group(2)
            if amount_str:
                payment = _parse_k_amount(amount_str)
                result = await _partial_they_owe_payment(name, payment, user_id)
                if result is None:
                    await message.answer(f"🤔 Не нашла долг «{name}».", parse_mode="HTML")
                else:
                    remaining, overpaid = result
                    if remaining == 0:
                        await message.answer(
                            f"🎉 <b>{name} вернул(а) долг полностью!</b>",
                            parse_mode="HTML",
                        )
                        if overpaid > 0:
                            await _notify_overpaid(message, overpaid, user_id)
                    else:
                        await message.answer(
                            f"💰 {name} вернул(а) {payment:,.0f}₽\n📋 Остаток: <b>{remaining:,.0f}₽</b>",
                            parse_mode="HTML",
                        )
            else:
                found = await _deactivate_they_owe(name, user_id)
                if found:
                    await message.answer(f"🎉 <b>{name} вернул(а) долг!</b>", parse_mode="HTML")
                else:
                    await message.answer(f"🤔 Не нашла долг от «{name}».", parse_mode="HTML")
            return

    # "дала Нюше 5к [до июня]" / "одолжила Пете 10к" / "дала в долг Саше 3к до мая"
    create_m = _THEY_OWE_CREATE_RE.search(text)
    if create_m:
        name = create_m.group(1)
        amount = _parse_k_amount(create_m.group(2))
        deadline = (create_m.group(3) or "").strip()
        await _save_they_owe(name, amount, deadline, user_id)
        dl_str = f" до {deadline}" if deadline else ""
        await message.answer(
            f"👥 Записала: <b>{name} должен(на) тебе {amount:,.0f}₽</b>{dl_str}",
            parse_mode="HTML",
        )
        return

    await message.answer(
        "🤔 Не поняла команду. Примеры:\n"
        "<i>дала Нюше 5к до июня\nНюша вернула 2к\nмне должны</i>",
        parse_mode="HTML",
    )


async def handle_goal_command(message: Message, user_id: str = "") -> None:
    """Handle goal operations: new, remove, achieved."""
    text = (message.text or "").strip()

    # "новая цель ноутбук 200к"
    new_m = re.search(r'новая\s+цель\s+(.+?)\s+(\d+[кk]?\d*)', text, re.I)
    if new_m:
        name = new_m.group(1).strip()
        amount = _parse_k_amount(new_m.group(2))
        await _save_goal(name, amount, user_id)
        await message.answer(
            f"🎯 Цель: <b>{name} — {amount:,.0f}₽</b>",
            reply_markup=_recalc_keyboard(), parse_mode="HTML",
        )
        return

    # "убери цель ноутбук" / "достигла цель телефон" / "купила цель телефон"
    remove_m = re.search(r'(?:убери|достигла?|купила?)\s+цель\s+(\S+)', text, re.I)
    if remove_m:
        name = remove_m.group(1)
        is_achieved = bool(re.search(r'(?:достигла?|купила?)', text, re.I))
        found = await _deactivate_goal(name, user_id, achieved=is_achieved)
        if found:
            if is_achieved:
                await message.answer(
                    f"🎉 <b>Цель «{name}» достигнута!</b> Молодец!",
                    reply_markup=_recalc_keyboard(), parse_mode="HTML",
                )
            else:
                await message.answer(
                    f"✅ Цель «{name}» убрана.",
                    reply_markup=_recalc_keyboard(), parse_mode="HTML",
                )
        else:
            await message.answer(f"🤔 Не нашла активную цель «{name}».", parse_mode="HTML")
        return

    await message.answer("🤔 Не поняла команду. Примеры:\n<i>новая цель ноутбук 200к\nубери цель ноутбук\nдостигла цель телефон</i>", parse_mode="HTML")


async def handle_limit_override(message: Message, category: str, amount_str: str, user_id: str = "") -> None:
    """User manually sets a limit: 'лимит привычки 12к'."""
    amount = _parse_k_amount(amount_str)
    # Канонизация категории лимита локально (PG/Memory, без Notion).
    from core.budget import display_limit_name
    real_cat = display_limit_name(category)
    if real_cat == category:
        real_cat = category.capitalize()
    link = _cat_link(real_cat)
    await finance._save_memory_entry(
        f"лимит_{link}",
        f"лимит: {real_cat} — {amount}₽/мес [ручной]",
        user_id,
    )
    await message.answer(
        f"✅ Лимит <b>{real_cat}: {amount:,.0f}₽/мес</b> [ручной]",
        reply_markup=_recalc_keyboard(), parse_mode="HTML",
    )


# ── Разовые расходы ──────────────────────────────────────────────────────────

_ONE_TIME_PARSE_SYSTEM = (
    "Извлеки разовые расходы из текста. Разовый расход — трата в этом месяце, "
    "которая НЕ повторяется (билет, госпошлина, налог, справка, доверенность).\n"
    "Ответь ТОЛЬКО JSON без markdown:\n"
    '{"items": [{"description": "кратко", "amount": число, "category": "категория"}]}\n'
    f"Категории: {', '.join(CATEGORIES)}\n"
    "Категория неясна → '💳 Прочее'. Сумма — число в рублях без ₽ и пробелов.\n"
    "Поддержи несколько позиций через запятую или перенос строки.\n"
    "Примеры:\n"
    '  "разовый расход билет в казань 15000" → {"items":[{"description":"билет в казань","amount":15000,"category":"🚕 Транспорт"}]}\n'
    '  "разовые: доверенность 3500, налоги 8500" → {"items":[{"description":"доверенность","amount":3500,"category":"💳 Прочее"},{"description":"налоги","amount":8500,"category":"💳 Прочее"}]}\n'
)


async def _write_one_time_expense(desc: str, amount: float, category: str = "💳 Прочее",
                                  user_id: str = "", bot_label: str = "☀️ Nexus",
                                  uid: int = 0) -> "Optional[str]":
    """Единый писатель разовой траты → обычная finance-транзакция (💸 Расход).

    Используется И командой «разовый расход X Y» (handle_one_time_expense), И
    one_time-позициями из composite-дампа /budget (_save_budget_plan) — логика
    записи в ОДНОМ месте, чтобы не разъезжались (см. #191-класс дрейфа).
    """
    from core.config import config
    cat = category if category in CATEGORIES else "💳 Прочее"
    return await finance._save_finance(
        {"amount": float(amount or 0), "category": cat, "type_": "💸 Расход",
         "source": "💳 Карта", "description": (desc or "разовый расход").strip()},
        config.nexus.db_finance, bot_label, user_id, uid=uid,
    )


async def handle_one_time_expense(message: Message, text: str, bot_label: str = "☀️ Nexus",
                                  user_id: str = "") -> None:
    """Разовый расход(ы) → обычные finance-транзакции (💸 Расход), НЕ в память.

    Так трата не пересчитывается в бюджете следующего периода, но попадает в
    spending_by_category → already_spent (Шаг 1.5) и вычитается из
    распределяемых только в этом периоде.
    Составной ввод («разовые: X 3500, Y 8500») — Haiku-парсер на N позиций.
    """
    from core.config import config as _cfg
    uid = message.from_user.id
    raw = await ask_claude(text, system=_ONE_TIME_PARSE_SYSTEM, role="parse",
                           max_tokens=400, temperature=0)
    try:
        raw = raw.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
        items = json.loads(raw).get("items", [])
    except Exception as e:
        logger.error("handle_one_time_expense parse: %s / raw=%r", e, raw[:200])
        items = []

    parsed = []
    for it in items:
        try:
            amount = float(it.get("amount") or 0)
        except (TypeError, ValueError):
            amount = 0.0
        if amount <= 0:
            continue
        cat = it.get("category") or "💳 Прочее"
        if cat not in CATEGORIES:
            cat = "💳 Прочее"
        desc = (it.get("description") or "разовый расход").strip()
        parsed.append((desc, amount, cat))

    if not parsed:
        await message.answer("🤔 Не понял сумму разового расхода. Пример: «разовый расход билет 15000».")
        return

    for desc, amount, cat in parsed:
        page_id = await _write_one_time_expense(desc, amount, cat, user_id, bot_label, uid)
        if page_id:
            finance._last_page_id[uid] = page_id

    if len(parsed) == 1:
        desc, amount, _ = parsed[0]
        await message.answer(
            f"📤 Разовые: {desc} — {amount:,.0f}₽ (учтётся только в этом периоде)"
        )
    else:
        total = sum(a for _, a, _ in parsed)
        body = "\n".join(f"  · {d} — {a:,.0f}₽" for d, a, _ in parsed)
        await message.answer(
            f"📤 Разовые — {total:,.0f}₽ (учтутся только в этом периоде):\n{body}"
        )


async def expense_from_task_note(note: str, user_id: str = "", uid: int = 0,
                                 bot_label: str = "☀️ Nexus",
                                 amount: float = 0) -> "Optional[Tuple[str, float, str, str]]":
    """Заметка к задаче с денежной деталью → finance-транзакция при выполнении.

    Задача с будущим дедлайном («прийти к нотариусу в среду, оплата 1250») не
    должна порождать расход в момент создания — упоминание денег кладётся в
    tasks.note, а списывается реально только когда задача закрыта.

    Сумму определяет только код (core/deeds/money.py: число с валютой). Модель
    (тот же _ONE_TIME_PARSE_SYSTEM) выбирает лишь категорию, её число не берётся.
    Если денег в заметке нет — None, вызывающий закрывает задачу как обычно.
    ``amount`` — сумма, которую Кай подтвердила кнопкой «Да»: пишется как есть, модель не зовётся.
    Возвращает (описание, сумма, категория, id записи) записанной траты или None.
    """
    from core.config import config as _cfg
    note = (note or "").strip()
    confirmed = amount > 0
    amount = amount or note_amount(note)   # a number without a currency is not money: an order, a flat, a year
    if amount <= 0:
        return None

    cat = "💳 Прочее"
    if confirmed:
        page_id = await _write_one_time_expense(note, amount, cat, user_id, bot_label, uid)
        return (note, amount, cat, str(page_id)) if page_id else None
    try:
        raw = await ask_claude(note, system=_ONE_TIME_PARSE_SYSTEM, role="parse",
                               max_tokens=200, temperature=0)
        raw = raw.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
        items = json.loads(raw).get("items", [])
        if items:
            c = items[0].get("category")
            if c in CATEGORIES:
                cat = c
    except Exception as e:
        logger.error("expense_from_task_note category parse: %s", e)

    page_id = await _write_one_time_expense(note, amount, cat, user_id, bot_label, uid)
    if not page_id:
        return None
    return (note, amount, cat, str(page_id))
