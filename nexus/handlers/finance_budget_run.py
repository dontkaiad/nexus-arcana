"""The budget analysis: the model reads the answers, code computes the limits, the plan is shown.

Moved out of nexus/handlers/finance.py (#475)."""
from __future__ import annotations

import json
import re
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message
from core.budget import (
    BUDGET_TIGHT_THRESHOLD,
    CAT_HABITS as _CAT_HABITS,
    CUSHION_COMFORTABLE_RATE as _CUSHION_RATE,
    compute_limits as _compute_limits,
    load_budget_data as _load_budget_data,
    pick_debt_payment as _pick_debt_payment,
    split_life_and_habits as _split_life_and_habits,
)
from core.claude_client import ask_claude
from core.location import get_user_tz as _get_user_tz
from core.tg_send import send_long
from datetime import datetime
from nexus.handlers.finance_budget_setup import (
    BUDGET_SONNET_SYSTEM,
    _BUDGET_PARSE_PROMPT_LEGACY,
    _BUDGET_VARIABLE_CATS,
    _budget_get,
    _budget_set,
    _build_sonnet_input,
    _period_spending,
)
from nexus.handlers import finance

logger = finance.logger


# ── Sonnet Analysis ──────────────────────────────────────────────────────────

# ── Детерминированное распределение лимитов поверх разбора Sonnet ────────────
#
# Sonnet (Фаза 1) отдаёт только разбор: доходы, фикс, разовые, долги, цели.
# Все цифры лимитов считает compute_limits() здесь. Тяжёлый месяц → два вызова
# с разным total_debt_payment (вариант А — полный платёж, вариант Б —
# уменьшенный). Фаза 2 (Sonnet) пишет текст вокруг готовых чисел.

# free_after_debts ниже этого порога — priority-категории (кафе/бьюти/…) уже = 0,
# подушка не резервируется, продукты/привычки делят пополам → показываем плашку
# «жёстко». Порог = единая константа core.budget.BUDGET_TIGHT_THRESHOLD
# (_PRIORITY_FLOOR 23000 + IRON_TOTAL 2500 = 25500). НЕ хардкодить число здесь.
BUDGET_TIGHT_WARN = BUDGET_TIGHT_THRESHOLD

_BUDGET_NARRATION_FIELDS = ("summary", "habit_strategy", "relief_timeline")

BUDGET_PHASE2_SYSTEM = (
    "Ты финансовый аналитик. Пользователь — Кай, женщина с СДВГ. Женский род, "
    "тёплый тон без менторства.\n"
    "Тебе дают ГОТОВЫЙ финансовый план: лимиты по категориям уже посчитаны кодом, "
    "менять их НЕЛЬЗЯ, свои цифры не называть. Задача — короткие текстовые "
    "пояснения ВОКРУГ готовых цифр. Kent = сигареты (не имя).\n\n"
    "Верни ТОЛЬКО JSON:\n"
    '{"summary": "1 фраза ≤15 слов — суть месяца",\n'
    ' "habit_strategy": "≤15 слов — как удержать привычки в лимит (блок сигарет '
    "заранее, кола→вода, 1 энергетик вместо 2), или '' если лимит привычек комфортный\",\n"
    ' "relief_timeline": "когда станет легче / закроются долги, или \'\'",\n'
    ' "variant_a": null or {"adhd_survival_plan": "конкретный план как пережить '
    'месяц", "warning": "СДВГ-риск или null"},\n'
    ' "variant_b": null or {"creditor_script": "1 фраза что сказать кредитору"}}\n'
    "План без вариантов → variant_a/variant_b = null."
)


def _dedup_queued_debts(debts_monthly: list, queued: list) -> list:
    """Убрать из queued_debts долги, которые уже есть в debts_monthly (по имени).

    Защита от Sonnet, который иногда кладёт один долг в оба массива. Раз он попал
    в debts_monthly — там платёж ненулевой, эту версию и оставляем.
    """
    monthly_names = {str(d.get("name", "")).strip().lower()
                     for d in (debts_monthly or []) if d.get("name")}
    return [q for q in (queued or [])
            if str(q.get("name", "")).strip().lower() not in monthly_names]


def _plan_distributable(plan: dict) -> float:
    """Распределяемые = доход − фикс − already_spent + savings_from_last_period.

    Детерминированно из полей разбора; совпадает с числом в _format_plan.
    """
    income_total = float(plan.get("income_total", 0) or 0)
    fixed_total = float(plan.get("fixed_total", 0)
                        or sum(f.get("amount", 0) for f in plan.get("fixed", [])))
    already_spent = float(plan.get("already_spent", 0) or 0)
    last_savings = float(plan.get("savings_from_last_period", 0) or 0)
    base = (income_total - fixed_total) if income_total > 0 else float(plan.get("distributable", 0) or 0)
    return max(0.0, base - already_spent + last_savings)


def _limits_fields(distributable: float, debt_payment: float,
                   income_total: float = 0.0) -> dict:
    """compute_limits → поля плана: limits[], limits_total, impulse_budget,
    cushion_contribution (20% дохода в комфортный месяц, 0 в тяжёлый).

    #259: девять категорий compute_limits() схлопнуты в две — 🏠 Бюджет на
    жизнь (сумма всех дискреционных, включая бывший 🎲 Импульсивный резерв —
    он больше не отдельная строка, impulse_budget теперь всегда 0) и
    🚬 Привычки (единственная с реальным enforcement, в НЕДЕЛЮ, не в месяц —
    _HABITS_WEEKLY_DIVISOR). compute_limits() сама не меняется — агрегация
    поверх её результата, см. core.budget.split_life_and_habits."""
    res = _compute_limits(distributable, debt_payment, income_total)
    split = _split_life_and_habits(res["limits"])
    split[_CAT_HABITS] = int(round(split[_CAT_HABITS] / finance._HABITS_WEEKLY_DIVISOR))
    items = [{"category": cat, "amount": amt, "change": "new"}
             for cat, amt in split.items()]
    return {
        "limits": items,
        "limits_total": sum(i["amount"] for i in items),
        "impulse_budget": 0,
        "cushion_contribution": int(res["cushion_contribution"]),
    }


def _apply_computed_limits(plan: dict) -> None:
    """Заменить всю арифметику лимитов детерминированным compute_limits().

    Sonnet цифры лимитов НЕ отдаёт — только разбор. Здесь: выбрать первый горящий
    долг (по распарсенному дедлайну), решить тяжёлый ли месяц, посчитать лимиты
    (для тяжёлого — дважды, вариант А/Б).
    """
    distributable = _plan_distributable(plan)
    income_total = float(plan.get("income_total", 0) or 0)

    debts_monthly = list(plan.get("debts_monthly") or [])
    plan["queued_debts"] = _dedup_queued_debts(debts_monthly, plan.get("queued_debts"))
    all_debts = debts_monthly + list(plan["queued_debts"])
    total_debt_payment = _pick_debt_payment(all_debts)
    free_after = distributable - total_debt_payment
    plan["debts_monthly_total"] = int(round(total_debt_payment))
    plan["free_after_debts"] = int(round(free_after))

    # Тяжёлый месяц ⟺ месяц НЕ комфортный по той же границе, что compute_limits()
    # (free_after − IRON_TOTAL < _PRIORITY_FLOOR), И есть реальный платёж по долгу,
    # который варианту Б есть смысл уменьшать. Порог — единая BUDGET_TIGHT_THRESHOLD.
    is_tight = free_after < BUDGET_TIGHT_THRESHOLD and total_debt_payment > 0
    if is_tight:
        pay_b = plan.get("variant_b_debt_payment")
        try:
            pay_b = float(pay_b) if pay_b is not None else total_debt_payment
        except (TypeError, ValueError):
            pay_b = total_debt_payment
        pay_b = max(0.0, min(pay_b, total_debt_payment))

        plan["is_tight_month"] = True
        va = {"label": "Платить по плану",
              "debt_payment": int(round(total_debt_payment)),
              "remaining": int(round(distributable - total_debt_payment)),
              "savings": {"amount": 0, "note": ""}}
        va.update(_limits_fields(distributable, total_debt_payment, income_total))
        vb = {"label": "Пересмотреть стратегию",
              "debt_payment": int(round(pay_b)),
              "remaining": int(round(distributable - pay_b)),
              "savings": {"amount": 0, "note": ""}}
        vb.update(_limits_fields(distributable, pay_b, income_total))
        plan["variant_a"] = va
        plan["variant_b"] = vb
        plan["limits"] = None
        plan["limits_total"] = None
        plan["impulse_budget"] = None
        plan["savings"] = None
        # На верхнем уровне — взнос выбранного «по умолчанию» варианта А
        # (полная выплата долга). _format_plan покажет ветку по is_tight_month.
        plan["cushion_contribution"] = va["cushion_contribution"]
    else:
        plan["is_tight_month"] = False
        plan["variant_a"] = None
        plan["variant_b"] = None
        plan.update(_limits_fields(distributable, total_debt_payment, income_total))
        plan.setdefault("savings", {"amount": 0, "note": ""})


def _merge_budget_narration(plan: dict, narr: dict) -> None:
    """Слить текстовые поля Фазы 2 в план, не трогая цифры."""
    for f in _BUDGET_NARRATION_FIELDS:
        val = narr.get(f)
        if isinstance(val, str) and val.strip():
            plan[f] = val.strip()
    for vk in ("variant_a", "variant_b"):
        src = narr.get(vk)
        tgt = plan.get(vk)
        if isinstance(src, dict) and isinstance(tgt, dict):
            for key in ("adhd_survival_plan", "warning", "creditor_script", "relief"):
                v = src.get(key)
                if isinstance(v, str) and v.strip():
                    tgt[key] = v.strip()


async def _budget_phase2_narration(plan: dict) -> None:
    """Фаза 2: Sonnet пишет текст вокруг уже посчитанных лимитов. Мягкий фейл."""
    from core.config import config as _cfg
    try:
        raw = await ask_claude(
            json.dumps(plan, ensure_ascii=False), system=BUDGET_PHASE2_SYSTEM,
            role="analysis", max_tokens=1500, temperature=0,
        )
        if not raw or not raw.strip():
            return
        m = re.search(r'\{[\s\S]*\}', raw)
        narr = json.loads(m.group(0) if m else raw)
        if isinstance(narr, dict):
            _merge_budget_narration(plan, narr)
    except Exception as e:
        logger.warning("budget phase 2 narration failed: %s", e)


async def _run_budget_analysis(message: Message, uid: int) -> None:
    """Собрать буфер, отправить Sonnet, показать план."""
    state = _budget_get(uid) or {}
    all_text = "\n".join(state.get("buf", []))
    notion_uid = state.get("notion_uid", "")
    tz_offset = await _get_user_tz(uid)

    # Удалить старое сообщение-инструкцию и отправить "считаю" НИЖЕ чата
    old_msg_id = state.get("msg_id", 0)
    if old_msg_id:
        try:
            await message.bot.delete_message(message.chat.id, old_msg_id)
        except Exception:
            pass

    loading = await message.answer(
        "🔍 <b>Анализирую бюджет...</b>\nSonnet считает оптимальный план.",
        parse_mode="HTML",
    )
    state["msg_id"] = loading.message_id
    _budget_set(uid, state)

    # Decide: use new BUDGET_SONNET_SYSTEM with full context, or legacy prompt for setup flow
    budget_data = await _load_budget_data(notion_uid)
    has_existing_data = any(budget_data.get(k) for k in budget_data)

    plan = None
    raw = ""
    try:
        from core.config import config as _cfg
        if has_existing_data:
            # Use new Sonnet system with full context from Memory + finance DB
            sonnet_input = await _build_sonnet_input(uid, notion_uid)
            raw = await ask_claude(sonnet_input, system=BUDGET_SONNET_SYSTEM, role="analysis", max_tokens=4096, temperature=0)
        else:
            # Legacy: setup flow with user messages only.
            # already_spent/savings_from_last_period — тот же класс данных, что и
            # в полном промпте (Шаг 1.5/1.6, BUDGET_SONNET_SYSTEM), через общий
            # _period_spending() — чтобы это не разъехалось между промптами
            # (как разъехался порог 18500/15500, см. #191-класс дрейфа).
            # Лимиты Sonnet выбирает ТОЛЬКО из бюджетных переменных категорий
            # (8 шт.), не из всех 19 общих Финансов — иначе в план утекали
            # 🔮 Практика / 🕯️ Расходники (Аркана) и 💰 Зарплата / 💼 Фриланс.
            budget_cats_str = ", ".join(_BUDGET_VARIABLE_CATS)
            current_date = datetime.now(finance._user_tz(tz_offset)).strftime("%d.%m.%Y")
            try:
                spending_by_cat_legacy, _ = await _period_spending(tz_offset, notion_uid)
                already_spent_legacy = sum(spending_by_cat_legacy.values())
            except Exception as e:
                logger.warning("legacy budget prompt: already_spent lookup failed: %s", e)
                already_spent_legacy = 0
            savings_legacy = state.get("savings_from_last_period", 0) or 0
            prompt = _BUDGET_PARSE_PROMPT_LEGACY.format(
                all_messages=all_text, budget_limit_categories=budget_cats_str,
                current_date=current_date,
                already_spent=int(already_spent_legacy), savings_from_last_period=int(savings_legacy),
            )
            raw = await ask_claude(prompt, role="analysis", max_tokens=4096, temperature=0)

        if not raw or not raw.strip():
            raise ValueError("Empty response from Sonnet")
        raw = raw.strip()
        logger.info("Sonnet budget raw response length: %d chars", len(raw))
        # Извлечь JSON
        json_match = re.search(r'\{[\s\S]*\}', raw)
        if json_match:
            raw = json_match.group(0)
        plan = json.loads(raw)
    except json.JSONDecodeError as e:
        logger.error("Sonnet budget JSON parse failed: %s\nRaw (first 300): %s", e, raw[:300])
        try:
            fixed = raw.rstrip()
            open_braces = fixed.count("{") - fixed.count("}")
            open_brackets = fixed.count("[") - fixed.count("]")
            if open_braces > 0 or open_brackets > 0:
                fixed = fixed.rstrip(",\n ")
                fixed += "]" * max(0, open_brackets) + "}" * max(0, open_braces)
                plan = json.loads(fixed)
                logger.info("Sonnet budget JSON fixed by closing brackets")
        except Exception:
            pass
    except Exception as e:
        logger.error("Sonnet budget analysis failed: %s", e)

    if plan is None:
        await loading.edit_text(
            "⚠️ Не удалось получить анализ. Попробуй ещё раз.",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text="🔄 Попробовать снова", callback_data="bsetup_recalc"),
            ]]),
        )
        return

    # ── Детерминированная арифметика лимитов (Фаза 1 → код) + текст (Фаза 2) ──
    try:
        _apply_computed_limits(plan)
    except Exception:
        logger.error("_apply_computed_limits failed", exc_info=True)
    plan["cushion"] = budget_data.get("подушка")  # отдельный трекер, для _format_plan
    await _budget_phase2_narration(plan)

    state["plan"] = plan
    state["state"] = "has_plan"
    _budget_set(uid, state)

    # Показать план + кнопки выбора приоритетной цели (если есть)
    plan_text = _format_plan(plan)

    is_tight = plan.get("is_tight_month", False) and plan.get("variant_a") and plan.get("variant_b")
    free_after = plan.get("free_after_debts", 0)

    # Дефицит / мало — предупреждение, но ВСЕГДА показываем план + кнопки
    if free_after < 0:
        plan_text += "\n\n⚠️ <b>После платежей дефицит {:,}₽.</b>\n".format(abs(free_after))
        plan_text += "Можно пересмотреть стратегию долгов."
    elif 0 < free_after < BUDGET_TIGHT_WARN and not is_tight:
        plan_text += "\n\n⚠️ <b>После платежей остаётся {:,}₽ — жёстко.</b>".format(free_after)

    if is_tight:
        # Тяжёлый месяц → ВСЕГДА оба варианта, Кай сама решит
        buttons = [[
            InlineKeyboardButton(text="🅰️ Вариант А", callback_data="bsetup_variant_a"),
            InlineKeyboardButton(text="🅱️ Вариант Б", callback_data="bsetup_variant_b"),
        ], [
            InlineKeyboardButton(text="📋 Изменить стратегию", callback_data="bsetup_change_strategy"),
            InlineKeyboardButton(text="🔄 Пересчитать", callback_data="bsetup_recalc"),
        ], [
            InlineKeyboardButton(text="❌ Закрыть план", callback_data="bsetup_close"),
        ]]
    else:
        # Нормальный месяц → стандартные кнопки
        buttons = [[
            InlineKeyboardButton(text="✅ Принять", callback_data="bsetup_accept"),
            InlineKeyboardButton(text="✏️ Изменить", callback_data="bsetup_adjust"),
            InlineKeyboardButton(text="🔄 Пересчитать", callback_data="bsetup_recalc"),
        ], [
            InlineKeyboardButton(text="❌ Закрыть план", callback_data="bsetup_close"),
        ]]

    try:
        await loading.edit_text(
            plan_text, parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
        )
    except Exception:
        try:
            await message.bot.delete_message(message.chat.id, loading.message_id)
        except Exception:
            pass
        # План Sonnet может превысить 4096 (оба варианта + survival-планы) —
        # edit_text не режется, поэтому в fallback шлём чанками. Кнопки —
        # на последнее сообщение, его id и трекаем для последующих правок.
        sent = await send_long(
            message, plan_text, parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
        )
        state["msg_id"] = sent.message_id
        _budget_set(uid, state)


def _format_limits_block(limits: list, limits_total: int = 0) -> list:
    """Format limits into lines."""
    lines = []
    if not limits:
        return lines
    total = limits_total or sum(l.get("amount", 0) for l in limits)
    lines.append("<b>📊 Лимиты: {:,}₽</b>".format(total))
    # change="new" (первый расчёт) — это не new information для пользователя,
    # суффикс не пишем. Реальный пересчёт: increased→выросла, decreased→снизилась.
    _change_ru = {"increased": "выросла", "decreased": "снизилась"}
    for l in limits:
        raw_change = str(l.get("change") or "").strip().lower()
        change_ru = _change_ru.get(raw_change, "")
        change = " ({})".format(change_ru) if change_ru else ""
        amt = l.get("amount", 0)
        manual = " 🔒" if l.get("manual") else ""
        lines.append("  {} — {:,}₽{}{}".format(l.get("category", "?"), amt, change, manual))
    return lines


def _format_variant(v: dict, label: str) -> list:
    """Format a single variant (A or B) block."""
    lines = []
    lines.append("\n━━━ {} ━━━".format(label))
    remaining = v.get("remaining", 0)
    debt_pay = v.get("debt_payment", 0)
    if debt_pay:
        lines.append("📋 Платёж: {:,}₽ → остаётся {:,}₽".format(debt_pay, remaining))
    # Limits
    limits = v.get("limits", [])
    if limits:
        lines.append("")
        lines.extend(_format_limits_block(limits, v.get("limits_total", 0)))
    # Impulse
    impulse = v.get("impulse_budget", 0)
    if impulse:
        lines.append("\n🎲 Импульсивный: {:,}₽".format(impulse))
    # Savings
    savings = v.get("savings", {})
    if savings and savings.get("amount", 0) > 0:
        lines.append("💰 Подушка: {:,}₽/мес".format(savings["amount"]))
    # Warning (ADHD risk)
    if v.get("warning"):
        lines.append("\n⚠️ <b>{}</b>".format(v["warning"]))
    # ADHD survival plan
    if v.get("adhd_survival_plan"):
        lines.append("\n📋 <b>План как пережить месяц:</b>")
        lines.append("<i>{}</i>".format(v["adhd_survival_plan"]))
    # Creditor script
    if v.get("creditor_script"):
        lines.append("\n💬 <i>Сказать кредитору: «{}»</i>".format(v["creditor_script"]))
    # Relief
    if v.get("relief"):
        lines.append("\n📅 <i>{}</i>".format(v["relief"]))
    return lines


def _format_plan(plan: dict) -> str:
    """Форматирует Sonnet-план в красивое сообщение."""
    lines = ["<b>💰 Финансовый план</b>"]

    # Порядок блоков = естественный порядок чтения: доход → что уже съедено →
    # фикс → распределяемые → долги → лимиты → цели.

    # Доход
    income_total = plan.get("income_total", 0)
    if income_total:
        lines.append("\n<b>📥 Доход: {:,}₽</b>".format(income_total))
        for i in plan.get("income", []):
            lines.append("  {} — {:,}₽".format(i.get("source", "?"), i.get("amount", 0)))

    # Вычтено из распределяемых: реальные finance-траты периода + разовые
    # обязательства из этого дампа. already_spent, который вернула модель,
    # ВКЛЮЧАЕТ one_time_total (см. Шаг 1.5) — «реальные траты» = остаток.
    already_spent = plan.get("already_spent", 0) or 0
    one_time = plan.get("one_time", []) or []
    ot_total = int(plan.get("one_time_total")
                   or sum(float(o.get("amount", 0) or 0) for o in one_time))
    real_spent = int(max(0, already_spent - ot_total))

    def _one_time_lines() -> None:
        for ot in one_time:
            lines.append("  {} {} — {:,}₽".format(
                ot.get("category", "?"), ot.get("name", "?"), int(ot.get("amount", 0) or 0)))

    if real_spent > 0 and ot_total > 0:
        lines.append("\n📤 Уже потрачено (реальные траты): {:,}₽".format(real_spent))
        lines.append("📤 Разовые из этого плана: {:,}₽".format(ot_total))
        _one_time_lines()
    elif real_spent > 0:
        lines.append("\n📤 Уже потрачено (реальные траты): {:,}₽".format(real_spent))
    elif ot_total > 0:
        lines.append("\n📤 Разовые в этом периоде: {:,}₽".format(ot_total))
        _one_time_lines()

    last_savings = plan.get("savings_from_last_period", 0) or 0
    if last_savings > 0:
        lines.append("\n🛡️ Экономия с прошлого периода: +{:,}₽".format(last_savings))

    # Фикс
    fixed = plan.get("fixed", [])
    if fixed:
        fixed_total = plan.get("fixed_total", sum(f.get("amount", 0) for f in fixed))
        lines.append("\n<b>🔒 Фикс: {:,}₽</b>".format(fixed_total))
        for f in fixed:
            cat_emoji = f.get("category", "").split()[0] if f.get("category") else "📌"
            lines.append("  {} {} — {:,}₽".format(cat_emoji, f.get("name", "?"), f.get("amount", 0)))

    # Распределяемые = Доход - Фикс - already_spent + savings_from_last_period
    # (совпадает с базой лимитов/долгов ниже)
    income_total = plan.get("income_total", 0)
    fixed_total = plan.get("fixed_total", sum(f.get("amount", 0) for f in plan.get("fixed", [])))
    distributable = income_total - fixed_total if income_total > 0 else plan.get("distributable", 0)
    if distributable < 0:
        lines.append("\n⚠️ <b>Постоянные расходы ({:,}₽) превышают доход ({:,}₽). Проверь данные.</b>".format(
            fixed_total, income_total))
        return "\n".join(lines)
    distributable -= already_spent
    distributable += last_savings
    if distributable > 0:
        lines.append("\n💳 Распределяемые: <b>{:,}₽</b>".format(distributable))

    # Долги — все с пометкой стратегии
    debts_monthly = plan.get("debts_monthly", plan.get("debts", []))
    # Защита: Sonnet иногда кладёт долг и в debts_monthly, и в queued — показать один раз
    queued = _dedup_queued_debts(debts_monthly, plan.get("queued_debts", []))
    all_debts = debts_monthly + queued
    total_monthly_payments = 0
    if all_debts:
        lines.append("\n<b>📋 Долги:</b>")
        for d in debts_monthly:
            mon = d.get("monthly", 0)
            total_monthly_payments += mon
            strategy = d.get("strategy", "")
            strat_part = " ({})".format(strategy) if strategy else ""
            lines.append("  {} — {:,}₽ · платёж {:,}₽/мес{}".format(
                d.get("name", "?"), d.get("total", d.get("amount", 0)), mon, strat_part))
        for q in queued:
            strategy = q.get("strategy", "отложен")
            lines.append("  {} — {:,}₽ · {}".format(
                q.get("name", "?"), q.get("total", 0), strategy))
        if total_monthly_payments > 0:
            lines.append("💳 Всего платежей: <b>{:,}₽/мес</b>".format(total_monthly_payments))

    # Подушка — отдельный трекер (не цель). Секция после Долгов, до Целей.
    cushion = plan.get("cushion") or {}
    c_balance = cushion.get("balance", 0) or 0
    c_target = cushion.get("target") or 0
    cushion_contrib = int(plan.get("cushion_contribution", 0) or 0)
    plan_is_tight = plan.get("is_tight_month", False)
    if c_balance > 0 or c_target > 0:
        if c_target > 0:
            pct = int(round(100 * c_balance / c_target)) if c_target else 0
            lines.append("\n<b>🛡️ Подушка: {:,.0f}₽ / {:,.0f}₽ ({}%)</b>".format(
                c_balance, c_target, pct))
        else:
            lines.append("\n<b>🛡️ Подушка: {:,.0f}₽</b>".format(c_balance))
    # Динамический взнос этого периода
    if cushion_contrib > 0:
        lines.append("🛡️ Подушка: +{:,}₽ ({:.0%} дохода, комфортный месяц)".format(
            cushion_contrib, _CUSHION_RATE))
    elif plan_is_tight:
        lines.append("🛡️ Подушка: 0₽ в этом периоде — тяжёлый месяц, остаток пойдёт по факту")

    # ── ТЯЖЁЛЫЙ МЕСЯЦ: два варианта ──
    is_tight = plan.get("is_tight_month", False)
    variant_a = plan.get("variant_a")
    variant_b = plan.get("variant_b")

    if is_tight and variant_a and variant_b:
        free = plan.get("free_after_debts", 0)
        lines.append("\n⚠️ <b>После платежей остаётся {:,}₽ — тяжёлый месяц. Два варианта:</b>".format(
            max(free, 0)))
    else:
        # Свободные после долгов — только для нормального месяца
        free = plan.get("free_after_debts")
        if free is not None and free > 0:
            lines.append("\n💳 Свободных после долгов: <b>{:,}₽</b>".format(free))

    if is_tight and variant_a and variant_b:
        # ВСЕГДА показывать оба варианта — Кай сама решит
        remaining_a = variant_a.get("remaining", 0)
        if remaining_a < BUDGET_TIGHT_WARN:
            lines.extend(_format_variant(variant_a, "Вариант А: {} ⚠️ жёстко".format(
                variant_a.get("label", "Платить по плану"))))
            lines.append("\n⚠️ <i>Остаётся {:,}₽ — жёстко, но реально если готова.</i>".format(
                max(remaining_a, 0)))
        else:
            lines.extend(_format_variant(variant_a, "Вариант А: {}".format(
                variant_a.get("label", "Платить по плану"))))
        lines.extend(_format_variant(variant_b, "Вариант Б: {}".format(
            variant_b.get("label", "Рассрочка"))))
    else:
        # ── НОРМАЛЬНЫЙ МЕСЯЦ: один план ──
        # Подушка
        savings = plan.get("savings") or {}
        if savings and savings.get("amount", 0) > 0:
            lines.append("\n💰 Подушка: <b>{:,}₽/мес</b>".format(savings["amount"]))
            if savings.get("note"):
                lines.append("  <i>{}</i>".format(savings["note"]))

        # Лимиты
        limits = plan.get("limits", [])
        if limits:
            lines.append("")
            lines.extend(_format_limits_block(limits, plan.get("limits_total", 0)))

        # Импульсивный
        impulse = plan.get("impulse_budget", 0)
        if impulse:
            lines.append("\n<b>🎲 Импульсивный: {:,}₽</b>".format(impulse))
            lines.append("  <i>Резерв на превышения лимитов</i>")

    # Цели (всегда)
    goals = plan.get("goals", [])
    if goals:
        lines.append("\n<b>🎯 Цели:</b>")
        for g in goals:
            monthly = g.get("monthly", 0)
            total = g.get("total", 0)
            if monthly and monthly > 0:
                months = g.get("months", 0)
                time_str = " → {} мес".format(months) if months else ""
                lines.append("  {} — {:,}₽/мес{}".format(g.get("name", "?"), monthly, time_str))
            else:
                starts = g.get("starts_after", g.get("note", ""))
                if starts:
                    # Sonnet иногда всё равно пишет "после X" — не дублируем слово.
                    starts_str = str(starts).strip()
                    if starts_str.lower().startswith("после"):
                        lines.append("  {} — {:,}₽ · {}".format(g.get("name", "?"), total, starts_str))
                    else:
                        lines.append("  {} — {:,}₽ · после {}".format(g.get("name", "?"), total, starts_str))
                else:
                    lines.append("  {} — {:,}₽ · после закрытия долгов".format(g.get("name", "?"), total))

    # Timeline
    if plan.get("relief_timeline"):
        lines.append("\n📅 <i>{}</i>".format(plan["relief_timeline"]))

    # Summary + habits
    if plan.get("summary"):
        lines.append("\n💡 <i>{}</i>".format(plan["summary"]))
    if plan.get("habit_strategy"):
        lines.append("🚬 <i>{}</i>".format(plan["habit_strategy"]))

    return "\n".join(lines)


# ── Adjust mode ──────────────────────────────────────────────────────────────

async def _handle_adjust_text(message: Message, uid: int) -> bool:
    """Обработка текста в режиме корректировки. Добавляет в буфер."""
    text = (message.text or "").strip()
    if not text:
        return False

    # Добавить корректировку в буфер
    state = _budget_get(uid) or {}
    buf = state.get("buf", [])
    buf.append("КОРРЕКТИРОВКА: " + text)
    state["buf"] = buf
    _budget_set(uid, state)

    try:
        await message.react([{"type": "emoji", "emoji": "✍️"}])
    except Exception:
        pass

    # Убрать флаг — ждём нажатия "Пересчитать"
    return True
