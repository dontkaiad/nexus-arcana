"""arcana/handlers/rituals.py"""
from __future__ import annotations

import json
import logging
import traceback as tb
from datetime import datetime, timezone, timedelta
from typing import Optional

from aiogram.types import InlineKeyboardMarkup, Message
from core.claude_client import ask_claude
from core.error_log import log_error
from core.repos.finance_repo import _repo as _finance_repo
from core.shared_handlers import get_user_tz
from arcana.repos.pg_rituals_repo import PgRitualsRepo as RitualsRepo
from arcana.repos.rituals_repo import goal_label, place_label
from core.arcana_gate import rituals as rituals_gate

logger = logging.getLogger("arcana.rituals")
_repo = RitualsRepo()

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


CLARIFICATION_TEXT = (
    "🤔 Расскажи подробнее, что в ритуале:\n"
    "- какие силы используешь\n"
    "- структура (свечи, заговоры, время)\n"
    "- расходники, подношения\n"
    "- где делаешь\n\n"
    "Опиши одним сообщением — добавлю к уже понятому."
)


async def handle_add_ritual(
    message: Message, text: str, user_id: str = "", *,
    forced_client_name: Optional[str] = None,
    forced_self: bool = False,
    parsed: Optional[dict] = None,
    chosen: Optional[tuple] = None,
    at: Optional[datetime] = None,
) -> bool:
    """True when the ritual is written. `parsed` and `chosen` (client id, name; name None: her own) come from the
    record that waited for «Завести клиента?»: the message is not read a second time."""
    try:
        tg_id = message.from_user.id
        tz_offset = await get_user_tz(tg_id)
        tz = timezone(timedelta(hours=tz_offset))

        if parsed is None:
            # Если есть pending clarification — мерджим старый ввод с новым.
            from arcana.pending_tarot import get_pending, save_pending, delete_pending
            pending = await get_pending(tg_id)
            accumulated_text = text
            if pending and pending.get("type") == "awaiting_ritual_clarification":
                accumulated_text = (pending.get("text") or "") + "\n" + text

            raw = await ask_claude(
                accumulated_text, system=PARSE_RITUAL_SYSTEM, max_tokens=600,
                role="parse", temperature=0,
            )
            try:
                raw = raw.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
                data = json.loads(raw)
            except Exception:
                await log_error(text, "parse_error", bot_label="🌒 Arcana", error_code="–")
                await message.answer("⚠️ Не смог разобрать ритуал. Опиши подробнее.")
                return False

            # Если Sonnet говорит «слишком короткий ввод» — спрашиваем уточнение
            # и сохраняем накопленный текст в pending.
            if data.get("needs_clarification") is True and not pending:
                await save_pending(tg_id, {
                    "type": "awaiting_ritual_clarification",
                    "text": accumulated_text,
                })
                await message.answer(CLARIFICATION_TEXT)
                return False
            # После уточнения чистим pending независимо от исхода.
            if pending and pending.get("type") == "awaiting_ritual_clarification":
                await delete_pending(tg_id)
        else:
            data, accumulated_text = parsed, text

        client_name = chosen[1] if chosen else (forced_client_name or data.get("client_name"))
        subject_name = (data.get("subject_name") or "").strip() or None
        client_id = None

        # #154 стадия 4: полная неоднозначность — нет заказчика, есть человек-
        # цель ритуала, в тексте нет self-маркера → спросить [Себе]/[Клиент].
        if not chosen and not forced_self and not forced_client_name and not client_name and subject_name:
            from arcana.handlers.intent_resolve import (
                is_self_marked, ask_ritual_self_or_client,
            )
            if not is_self_marked(accumulated_text):
                await ask_ritual_self_or_client(
                    message, accumulated_text, user_id, subject_name,
                )
                return

        if chosen:
            client_id = chosen[0]
        elif client_name:
            from core.client_resolve import is_valid_client_name
            if not is_valid_client_name(client_name):
                await message.answer("🤔 Не разобрала имя клиента — напиши ещё раз?")
                return False
            from arcana.handlers.new_client import known_or_ask
            client_id = await known_or_ask(
                message, client_name, user_id=user_id, kind="ritual",
                payload={"data": data, "text": accumulated_text},
            )
            if not client_id:
                return False
        else:
            # Личный ритуал → на self-клиента «Кай» (группировка + Работа, #154).
            from core.client_resolve import resolve_self_client
            client_id = await resolve_self_client(user_id=user_id)

        goal = data.get("goal") or None
        place = data.get("place") or None
        notes = data.get("notes") or None
        offerings_cost = float(data.get("offerings_cost") or 0)
        payment_source_raw = data.get("payment_source") or None
        payment_source = PAYMENT_SOURCE_MAP.get((payment_source_raw or "").lower(), payment_source_raw) if payment_source_raw else None
        amount = float(data.get("amount") or 0)
        paid = float(data.get("paid") or 0)

        # Контекст из памяти здесь НЕ запрашивается: результат никуда не шёл
        # (мёртвый вызов, #187), а после #184 каждый такой вызов мог жечь до
        # 3 Voyage-запросов из общего 3 RPM бюджета. Вернуть вместе с реальной
        # прокидкой в LLM-промпт, когда фича появится.

        today = (at.astimezone(tz) if at else datetime.now(tz)).strftime("%Y-%m-%d")
        saved = await rituals_gate.save(
            name=data.get("name", "Ритуал"),
            date=today,
            ritual_type="Личный" if not client_name else "Клиентский",
            consumables=data.get("consumables") or "",
            consumables_cost=float(data.get("consumables_cost") or 0),
            duration_min=float(data.get("duration_min") or 0),
            offerings=data.get("offerings") or "",
            forces=data.get("forces") or "",
            structure=data.get("structure") or "",
            amount=amount,
            paid=paid,
            client_id=client_id,
            user_id=user_id,
            goal=goal,
            place=place,
            notes=notes,
            payment_source=payment_source,
            offerings_cost=offerings_cost if offerings_cost > 0 else None,
        )
        if saved.outcome == rituals_gate.ALREADY:
            await message.answer("Такой ритуал сегодня уже записан, второй раз не пишу.")
            return True
        result = saved.ritual
        if not result:
            await message.answer("⚠️ Ошибка записи в Notion.")
            return False

        # Привязка к Работе (категория ✨ Ритуал): открытая → закрыть, нет →
        # завести задним числом и закрыть (#151 + #154 стадия 5).
        work_closed = False
        work_created = False
        try:
            if client_id:
                w_id, work_created = await rituals_gate.link_work(
                    user_id, result.id, client_id, data.get("name") or "Ритуал",
                )
                work_closed = bool(w_id)
        except Exception as e:
            logger.warning("ritual→work relation failed: %s", e)

        if amount > 0:
            await _finance_repo.add(
                date=today,
                amount=amount,
                category="🔮 Практика",
                type_="💰 Доход",
                source=payment_source or "💳 Карта",
                bot_label="🌒 Arcana",
                description=f"🕯️ {data.get('name') or 'Ритуал'}" + (f" — {client_name}" if client_name else ""),
                user_id=user_id,
            )

        debt = max(0, amount - paid)
        goal_display = goal_label(goal or "") if goal else ""
        place_display = place_label(place or "") if place else ""
        goal_place_parts = [x for x in (goal_display, place_display) if x]
        goal_place = " · ".join(goal_place_parts)

        lines = [
            "🕯️ Ритуал записан!",
            f"🔮 {data.get('name', 'Ритуал')}",
        ]
        if goal_place:
            lines.append(goal_place)
        lines.append(f"📅 {today}")
        lines.append(f"👥 {'Клиентский · ' + client_name if client_name else 'Личный'}")
        if amount:
            money = f"💰 {int(amount)}₽"
            if debt > 0:
                money += f" · ⚠️ долг {int(debt)}₽"
            lines.append(money)
        if work_closed:
            lines.append("🔮 Работа заведена и закрыта" if work_created
                         else "✅ Связанная Работа закрыта")
        lines.append("\n<i>↩️ Реплай чтобы дополнить</i>")

        # Если ритуал на 🤝 Платного клиента — сразу прикрепляем inline-оплату.
        pay_kb = None
        try:
            from core.client_resolve import client_get_type, should_skip_payment
            client_type = await client_get_type(client_id) if client_id else None
            if client_id and not should_skip_payment(client_type):
                from arcana.handlers.payment import payment_keyboard
                pay_kb = payment_keyboard(result.id, "rituals")
                lines.append(f"\n💰 Как оплатил(а) {client_name or 'клиент(а)'}?")
        except Exception:
            pay_kb = None
        if saved.write_id:
            from arcana.handlers import practice_undo
            undo_row = [practice_undo.button("ritual_undo", saved.write_id)]
            rows = list(pay_kb.inline_keyboard) if pay_kb else []
            pay_kb = InlineKeyboardMarkup(inline_keyboard=rows + [undo_row])
        bot_msg = await message.answer(
            "\n".join(lines), parse_mode="HTML", reply_markup=pay_kb,
        )

        from core.message_pages import save_message_page
        await save_message_page(
            chat_id=bot_msg.chat.id,
            message_id=bot_msg.message_id,
            page_id=result.id,
            page_type="ritual",
            bot="arcana",
        )

        # Если в ритуале указаны расходники — предложим списать из инвентаря.
        consumables = (data.get("consumables") or "").strip()
        if consumables:
            try:
                from arcana.handlers.ritual_writeoff import propose_writeoff
                await propose_writeoff(message, consumables, user_id, ritual_id=result.id)
            except Exception as e:
                logger.warning("ritual writeoff propose failed: %s", e)

        # Источник=🔄 Бартер → спрашиваем «Что в бартере?» (создаст чеклист).
        if payment_source == "🔄 Бартер":
            try:
                from arcana.handlers.barter_prompt import propose_barter_prompt
                await propose_barter_prompt(
                    message, kind="ritual", page_id=result.id,
                    group_name=data.get("name") or "Ритуал",
                )
            except Exception as e:
                logger.warning("barter prompt failed: %s", e)
        return True

    except Exception as e:
        trace = tb.format_exc()
        logger.error("handle_add_ritual error: %s", trace)
        err_str = str(e)
        if "529" in err_str:
            code, suffix = "529", "серверная ошибка Anthropic · попробуй позже"
        elif any(x in err_str for x in ("500", "502", "503")):
            code, suffix = "5xx", "серверная ошибка · попробуй позже"
        elif "timeout" in err_str.lower():
            code, suffix = "timeout", "запрос завис · попробуй ещё раз"
        elif any(x in err_str for x in ("401", "403", "404")):
            code, suffix = "4xx", "ошибка конфигурации · пусть Кай правит код"
        else:
            code, suffix = "–", "что-то сломалось · пусть Кай правит код"
        logged = await log_error(
            (message.text or "")[:200], "processing_error",
            traceback=trace, bot_label="🌒 Arcana", error_code=code
        )
        notion_status = "залогировано"
        await message.answer(f"❌ {suffix} · {notion_status}")
        return False
