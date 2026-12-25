"""A windfall: an income out of the usual, its split and the buttons of the offer.

Moved out of nexus/handlers/finance.py (#475)."""
from __future__ import annotations

import asyncio
import re
import secrets
from aiogram import F
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from core import pending_kv as _pkv
from core.budget import (
    BUDGET_TIGHT_THRESHOLD,
    CAT_IMPULSE as _CAT_IMPULSE,
    cat_link as _cat_link,
    get_limits as _get_limits,
    load_budget_data as _load_budget_data,
    pick_debt_payment as _pick_debt_payment,
)
from core.location import get_user_tz as _get_user_tz
from typing import Optional, Tuple
from nexus.handlers import finance

router = finance.router
logger = finance.logger


# Потолок бонуса в 🎲 Импульсивные из windfall-доходов ЗА ПЕРИОД (не за раз).
_IMPULSE_WINDFALL_CAP = 3000.0


async def _get_impulse_windfall_bonus(user_id: str, period_start: str) -> float:
    """Сколько уже добавлено в 🎲 Импульсивные из windfall-доходов ЗА ТЕКУЩИЙ
    период (таблица budget_windfall, #421). Строка привязана к period_start —
    новый период (после payday) → новая строка → 0, отдельного сброса на
    ✅ Принять не требуется."""
    if not user_id:
        return 0.0
    try:
        from core import budget_lines
        return await budget_lines.windfall_get(user_id, period_start)
    except Exception as e:
        logger.error("_get_impulse_windfall_bonus: %s", type(e).__name__)
    return 0.0


async def _add_impulse_windfall_bonus(user_id: str, period_start: str, amount: float) -> float:
    """Прибавить к накопленному windfall-бонусу этого периода. Возвращает новую сумму.

    Внутренний счётчик, не факт Памяти: живёт в budget_windfall (#421)."""
    if not user_id:
        return float(amount or 0)
    from core import budget_lines
    return await budget_lines.windfall_add(user_id, period_start, amount)


# Предложения с кнопками: деньги двигаются только по нажатию. У каждого свой токен в callback_data: старая кнопка
# не применит чужую сумму, а второе нажатие ничего не находит (pop — синхронный).
_PK_OFFER = "nexus_money_offer"        # kind = "<_PK_OFFER>:<token>"
_OFFER_TTL = 86400
# после кнопки «⚖️ Разделить» ждём текст: {"amount", "user_id", "mode": "split"}
_PK_WINDFALL = "nexus_windfall_manual"
_STALE_BUTTON = "Кнопка уже нажата или устарела."
# «Распределить так»: проверка потолка импульсивных и запись идут одним куском, два предложения не проскочат вместе
_windfall_apply_lock = asyncio.Lock()


def _new_offer(uid: int, value: dict) -> str:
    token = secrets.token_hex(4)
    _pkv.save(uid, f"{_PK_OFFER}:{token}", value, ttl=_OFFER_TTL)
    return token


def _take_offer(call: CallbackQuery) -> Tuple[Optional[dict], str]:
    """(предложение, токен) по нажатой кнопке; второй раз — (None, token)."""
    token = (call.data or "").partition(":")[2]
    if not token:
        return None, ""
    return _pkv.pop(call.from_user.id, f"{_PK_OFFER}:{token}", ttl=_OFFER_TTL), token


def _asker(message: Message) -> int:
    """tg_id человека: у сообщения под кнопкой автор — сам бот, тогда это id лички."""
    user = message.from_user
    return message.chat.id if getattr(user, "is_bot", False) is True else user.id


async def _offer_to_cushion(message: Message, amount: float, uid: int, user_id: str,
                            source: str, note: str, lead: str) -> None:
    """Остаток сам в подушку не уходит: кнопка с суммой."""
    token = _new_offer(uid, {"amount": float(amount), "user_id": user_id, "source": source, "note": note})
    await message.answer(
        "{} {:,.0f}₽ сам никуда не кладу.".format(lead, amount),
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="🛡️ {:,.0f}₽ в подушку".format(amount), callback_data=f"cushion_put:{token}"),
            InlineKeyboardButton(text="Оставить так", callback_data=f"cushion_keep:{token}"),
        ]]),
        parse_mode="HTML",
    )


@router.callback_query(F.data.startswith("cushion_put:"))
async def on_cushion_put(call: CallbackQuery, user_id: str = "") -> None:
    offer, token = _take_offer(call)
    if not offer:
        await call.answer(_STALE_BUTTON)
        return
    from core.repos.pg_cushion_repo import _repo as _cushion_repo
    try:
        new_balance = await _cushion_repo.add_to_balance(
            offer.get("user_id") or user_id, offer["amount"], source=offer["source"], note=offer["note"],
        )
    except Exception as e:
        logger.error("cushion put failed: %s", type(e).__name__)
        _pkv.save(call.from_user.id, f"{_PK_OFFER}:{token}", offer, ttl=_OFFER_TTL)   # не записано — кнопка жива
        await call.answer("Не записала, нажми ещё раз.", show_alert=True)
        return
    await call.message.edit_text(
        "🛡️ {:,.0f}₽ в подушке. Баланс: {:,.0f}₽".format(offer["amount"], new_balance), parse_mode="HTML",
    )
    await call.answer()


@router.callback_query(F.data.startswith("cushion_keep:"))
async def on_cushion_keep(call: CallbackQuery) -> None:
    offer, _token = _take_offer(call)
    if not offer:
        await call.answer(_STALE_BUTTON)
        return
    await call.message.edit_text("✅ Ок, оставляю как есть.", parse_mode="HTML")
    await call.answer()


# Доход этих категорий НЕ считается «непредвиденным»: зарплата (свой триггер),
# практика (уходит в кассу Арканы), жильё/аренда (регулярный доход).
_WINDFALL_SKIP_CATEGORIES = ("Зарплата", "Практика", "Жильё")
_WINDFALL_SKIP_DESC = ("аренда", "зарплата", "зп")


async def _compute_windfall_plan(amount: float, user_id: str, tz_offset: int) -> dict:
    """Чистый расчёт (без записи в БД) — что случилось бы с этой суммой.

    Тяжёлый месяц (BUDGET_TIGHT_THRESHOLD, core.budget — та же граница что
    comfortable в compute_limits(), от персистентных фактов Памяти, не от
    Sonnet-плана сессии): сперва докидываем 🎲 Импульсивные, с потолком
    _IMPULSE_WINDFALL_CAP за период; остаток — как в обычном месяце: активный
    долг с monthly_payment > 0, иначе подушка.
    """
    payday = await finance._get_payday(user_id)
    period_start, _period_end = finance._period_bounds(payday, tz_offset=tz_offset)
    budget_data = await _load_budget_data(user_id)

    income_total = sum(float(i.get("amount", 0) or 0) for i in budget_data.get("доходы", []))
    fixed_total = sum(float(f.get("amount", 0) or 0) for f in budget_data.get("постоянные", []))
    debts = budget_data.get("долги", [])
    debt_payment = _pick_debt_payment(debts)
    free_after = income_total - fixed_total - debt_payment
    is_tight = free_after < BUDGET_TIGHT_THRESHOLD

    to_impulse = 0.0
    remainder = amount
    if is_tight:
        accumulated = await _get_impulse_windfall_bonus(user_id, period_start)
        headroom = max(0.0, _IMPULSE_WINDFALL_CAP - accumulated)
        to_impulse = min(amount, headroom)
        remainder = amount - to_impulse

    debt_name = finance._first_burning_debt_name(debts) if debt_payment > 0 else ""
    return {
        "period_start": period_start,
        "is_tight": is_tight,
        "to_impulse": to_impulse,
        "remainder": remainder,
        "debt_name": debt_name,
        "debts": debts,
    }


async def _apply_windfall_plan(amount: float, user_id: str, plan: dict) -> Tuple[str, float]:
    """Записывает показанный план (только по кнопке). Возвращает (сообщение, остаток).

    Остаток — переплата по долгу или доля долга, которого не нашлось: в плане его подушке не обещали, поэтому он
    не уходит туда сам, вызывающий предлагает кнопку."""
    to_impulse = plan["to_impulse"]
    remainder = plan["remainder"]
    period_start = plan["period_start"]
    debt_name = plan["debt_name"]

    used_after = 0.0
    if to_impulse > 0:
        used_after = await _add_impulse_windfall_bonus(user_id, period_start, to_impulse)
        limits = await _get_limits(user_id)
        current_impulse = limits.get(_cat_link(_CAT_IMPULSE), 0)
        new_impulse = current_impulse + to_impulse
        await finance._save_memory_entry(
            "лимит_импульсивный",
            "лимит: {} — {}₽/мес".format(_CAT_IMPULSE, int(round(new_impulse))),
            user_id,
        )

    parts = ["💰 Непредвиденный доход {:,.0f}₽ распределён:".format(amount)]
    if to_impulse > 0:
        parts.append("→ 🎲 Импульсивные +{:,.0f}₽ (потолок {:,.0f}/{:,.0f}₽ за месяц)".format(
            to_impulse, used_after, _IMPULSE_WINDFALL_CAP,
        ))

    leftover = 0.0
    if remainder > 0:
        if debt_name:
            result = await finance._partial_debt_payment(debt_name, int(round(remainder)), user_id)
            if result is None:
                leftover = remainder
                parts.append("→ 📋 Долг {} не нашла".format(debt_name))
            else:
                new_debt_amount, leftover = result
                parts.append("→ 📋 Долг {} +{:,.0f}₽ (осталось {:,}₽)".format(
                    debt_name, remainder - leftover, new_debt_amount,
                ))
        else:
            from core.repos.pg_cushion_repo import _repo as _cushion_repo
            new_balance = await _cushion_repo.add_to_balance(
                user_id, remainder, source="windfall_income",
                note="непредвиденный доход",
            )
            parts.append("→ 🛡️ Подушка +{:,.0f}₽ (баланс {:,.0f}₽)".format(remainder, new_balance))

    return "\n".join(parts), leftover


def _format_windfall_preview(plan: dict) -> str:
    """Что сделает «Распределить так», БЕЗ записи. Сумма долга — из уже загруженных budget_data."""
    to_impulse = plan["to_impulse"]
    remainder = plan["remainder"]
    debt_name = plan["debt_name"]
    parts = []
    if to_impulse > 0:
        parts.append("→ 🎲 Импульсивные +{:,.0f}₽".format(to_impulse))
    if remainder > 0:
        if debt_name:
            debt = next((d for d in plan["debts"] if d.get("name") == debt_name), None)
            debt_amt = float(debt.get("amount", 0) or 0) if debt else 0.0
            pay = min(remainder, debt_amt) if debt else remainder
            parts.append("→ 📋 Долг {} +{:,.0f}₽ (осталось {:,.0f}₽)".format(debt_name, pay, max(0.0, debt_amt - pay)))
            if remainder > pay:
                parts.append("→ остаток {:,.0f}₽ спрошу отдельной кнопкой".format(remainder - pay))
        else:
            parts.append("→ 🛡️ Подушка +{:,.0f}₽".format(remainder))
    return "\n".join(parts)


def _windfall_keyboard(token: str, has_debts: bool) -> InlineKeyboardMarkup:
    def row(text: str, action: str) -> list:
        return [InlineKeyboardButton(text=text, callback_data=f"windfall_{action}:{token}")]

    rows = [row("✅ Распределить так", "asis"), row("🛡️ Вся сумма в подушку", "all_cushion")]
    if has_debts:
        rows.append(row("📋 Закрыть долги", "close_debts"))
    rows += [row("⚖️ Разделить между подушкой и целями", "split"), row("Не распределять", "skip")]
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def _send_windfall_prompt(message: Message, amount: float, uid: int, user_id: str) -> None:
    """Доход уже записан; распределение только предлагаем."""
    text, keyboard = await _windfall_prompt(amount, uid, user_id)
    await message.answer(text, reply_markup=keyboard, parse_mode="HTML")


async def _windfall_prompt(amount: float, uid: int, user_id: str) -> Tuple[str, InlineKeyboardMarkup]:
    """Текст и кнопки предложения по тому, что известно СЕЙЧАС."""
    tz_offset = await _get_user_tz(uid)
    plan = await _compute_windfall_plan(amount, user_id, tz_offset)
    token = _new_offer(uid, {"amount": amount, "plan": plan, "user_id": user_id})
    preview = _format_windfall_preview(plan)
    text = (
        "💰 <b>Непредвиденный доход {:,.0f}₽</b>\n\nПредлагаю так:\n{}\n\n"
        "Пока не нажмёшь кнопку, ничего не распределяю."
    ).format(amount, preview)
    has_debts = any(float(d.get("amount", 0) or 0) > 0 for d in plan["debts"])
    return text, _windfall_keyboard(token, has_debts)


@router.callback_query(F.data.startswith("windfall_all_cushion:"))
async def on_windfall_all_cushion(call: CallbackQuery, user_id: str = "") -> None:
    pending, _token = _take_offer(call)
    if not pending:
        await call.answer(_STALE_BUTTON)
        return
    amount = pending["amount"]
    unid = pending.get("user_id") or user_id
    from core.repos.pg_cushion_repo import _repo as _cushion_repo
    new_balance = await _cushion_repo.add_to_balance(
        unid, amount, source="windfall_income", note="крупное поступление — вся сумма в подушку",
    )
    await call.message.edit_text(
        "🛡️ Вся сумма {:,.0f}₽ ушла в подушку. Баланс: {:,.0f}₽".format(amount, new_balance),
        parse_mode="HTML",
    )
    await call.answer()


@router.callback_query(F.data.startswith("windfall_close_debts:"))
async def on_windfall_close_debts(call: CallbackQuery, user_id: str = "") -> None:
    pending, _token = _take_offer(call)
    if not pending:
        await call.answer(_STALE_BUTTON)
        return
    unid = pending.get("user_id") or user_id
    remaining = pending["amount"]
    closed_names = []
    for d in pending["plan"].get("debts", []):
        if remaining <= 0:
            break
        name = d.get("name", "?")
        debt_amt = float(d.get("amount", 0) or 0)
        if debt_amt <= 0:
            continue
        payment = min(remaining, debt_amt)
        result = await finance._partial_debt_payment(name, int(round(payment)), unid)
        if result is not None:
            closed_names.append(name)
            remaining -= payment - result[1]      # долг мог уже стать меньше: переплата остаётся в остатке

    await call.message.edit_text(
        "📋 Долги погашены: {}".format(", ".join(closed_names) if closed_names else "—"), parse_mode="HTML")
    if remaining >= 1:
        await _offer_to_cushion(call.message, remaining, call.from_user.id, unid,
                                "windfall_income", "остаток после закрытия долгов", "Остаток")
    await call.answer()


@router.callback_query(F.data.startswith("windfall_split:"))
async def on_windfall_split(call: CallbackQuery) -> None:
    """Кай пишет разбивку свободным текстом; ответ ловит handle_finance_pending
    (gate в nexus_bot.handle_text) по флагу mode='split' в pending."""
    pending, _token = _take_offer(call)
    if not pending:
        await call.answer(_STALE_BUTTON)
        return
    pending["mode"] = "split"
    _pkv.save(call.from_user.id, _PK_WINDFALL, pending, ttl=1800)
    amount = pending["amount"]
    half = amount / 2
    await call.message.edit_text(
        "⚖️ Раздели {:,.0f}₽ текстом, например:\n"
        "«{:,.0f} в подушку, {:,.0f} на цель телефон»".format(amount, half, half),
        parse_mode="HTML",
    )
    await call.answer()


@router.callback_query(F.data.startswith("windfall_asis:"))
async def on_windfall_asis(call: CallbackQuery, user_id: str = "") -> None:
    pending, _token = _take_offer(call)
    if not pending:
        await call.answer(_STALE_BUTTON)
        return
    unid = pending.get("user_id") or user_id
    plan = pending["plan"]
    async with _windfall_apply_lock:
        # пока предложение висело, другое могло занять часть потолка: по устаревшему плану не пишем
        if plan["to_impulse"] > 0 and (
            await _get_impulse_windfall_bonus(unid, plan["period_start"]) + plan["to_impulse"] > _IMPULSE_WINDFALL_CAP
        ):
            text, keyboard = await _windfall_prompt(pending["amount"], call.from_user.id, unid)
            await call.message.edit_text(text, reply_markup=keyboard, parse_mode="HTML")
            await call.answer("План изменился, проверь и нажми ещё раз.", show_alert=True)
            return
        msg_text, leftover = await _apply_windfall_plan(pending["amount"], unid, plan)
    await call.message.edit_text(msg_text, parse_mode="HTML")
    if leftover >= 1:
        await _offer_to_cushion(call.message, leftover, call.from_user.id, unid,
                                "windfall_income", "остаток непредвиденного дохода", "Остаток")
    await call.answer()


@router.callback_query(F.data.startswith("windfall_skip:"))
async def on_windfall_skip(call: CallbackQuery) -> None:
    pending, _token = _take_offer(call)
    if not pending:
        await call.answer(_STALE_BUTTON)
        return
    await call.message.edit_text("✅ Доход записан, не распределяю.", parse_mode="HTML")
    await call.answer()


_WF_CUSHION_RE = re.compile(r"(\d[\d\s.,]*)\s*(?:₽|руб\w*)?\s*(?:в|на)?\s*подушк", re.I)
_WF_GOAL_RE = re.compile(r"(\d[\d\s.,]*)\s*(?:₽|руб\w*)?\s*(?:на|в)?\s*цел[ьи]\s+([\wа-яё-]+)", re.I)


def _wf_num(s: str) -> float:
    s = s.strip().replace(" ", "").replace(",", "").rstrip(".")
    try:
        return float(s)
    except ValueError:
        return 0.0


async def handle_windfall_split_text(message: Message, user_id: str = "") -> bool:
    """Gate: ждём ли мы разбивку крупного дохода (mode='split')?"""
    uid = message.from_user.id
    pending = _pkv.get(uid, _PK_WINDFALL, ttl=1800)
    if not pending or pending.get("mode") != "split":
        return False
    text = message.text or ""
    if text.strip().lower() in ("отмена", "стоп", "cancel"):
        _pkv.delete(uid, _PK_WINDFALL)
        await message.answer("❌ Отмена. Доход записан, но не распределён.")
        return True

    total = float(pending["amount"])
    unid = pending.get("user_id") or user_id
    cm = _WF_CUSHION_RE.search(text)
    gm = _WF_GOAL_RE.search(text)
    to_cushion = _wf_num(cm.group(1)) if cm else 0.0
    to_goal = _wf_num(gm.group(1)) if gm else 0.0
    goal_name = gm.group(2) if gm else ""

    if to_cushion <= 0 and to_goal <= 0:
        await message.answer(
            "🤔 Не разобрала. Формат: «{:,.0f} в подушку, {:,.0f} на цель телефон». "
            "Или «отмена».".format(total / 2, total / 2)
        )
        return True

    # двигаем только названные доли; всё остальное — кнопкой. Ожидание снимаем ДО записей: второй такой же текст
    # не должен записать их повторно.
    _pkv.delete(uid, _PK_WINDFALL)
    leftover = max(0.0, total - to_cushion - to_goal)

    from core.repos.pg_cushion_repo import _repo as _cushion_repo
    lines = []
    if to_cushion > 0:
        bal = await _cushion_repo.add_to_balance(
            unid, to_cushion, source="windfall_income", note="крупный доход — разбивка",
        )
        lines.append("→ 🛡️ Подушка +{:,.0f}₽ (баланс {:,.0f}₽)".format(to_cushion, bal))
    if to_goal > 0:
        try:
            from core.repos.pg_goals_repo import _repo as _goals_repo
            saved = await _goals_repo.add_saved(unid, goal_name, to_goal)
            if saved is not None:
                lines.append("→ 🎯 Цель «{}» +{:,.0f}₽ (накоплено {:,.0f}₽)".format(goal_name, to_goal, saved))
            else:
                leftover += to_goal
                lines.append("→ 🎯 Цель «{}» не нашла".format(goal_name))
        except Exception as e:
            logger.warning("windfall split goal deposit failed: %s", type(e).__name__)
            leftover += to_goal
            lines.append("→ 🎯 Цель «{}» не записала".format(goal_name))

    await message.answer("💰 Крупный доход {:,.0f}₽:\n{}".format(total, "\n".join(lines)),
                         parse_mode="HTML")
    if leftover >= 1:
        await _offer_to_cushion(message, leftover, uid, unid,
                                "windfall_income", "остаток после разбивки", "Остаток")
    return True


def _is_windfall_income(category: str, title: str) -> bool:
    """Доход считается «непредвиденным» (предлагаем распределить), если это НЕ
    зарплата / практика / жильё-аренда — ни по категории, ни по описанию."""
    cat = category or ""
    ttl = (title or "").lower()
    if any(x in cat for x in _WINDFALL_SKIP_CATEGORIES):
        return False
    if any(w in ttl for w in _WINDFALL_SKIP_DESC):
        return False
    return True


async def handle_windfall_income(
    message: Message, amount: float, category: str, title: str, user_id: str = "",
) -> bool:
    """Единая точка входа для непредвиденного дохода (из core/classifier): только предложение с кнопками.
    Возвращает True, если предложение показано (не зарплата/практика/жильё)."""
    amount = float(amount or 0)
    if amount <= 0 or not _is_windfall_income(category, title):
        return False
    try:
        await _send_windfall_prompt(message, amount, _asker(message), user_id)
    except Exception as e:
        logger.error("handle_windfall_income failed: %s", e, exc_info=True)
        return False
    return True
