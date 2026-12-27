"""arcana/handlers/works.py — Работы (= Задачи Nexus для практики)."""
from __future__ import annotations

import logging
import traceback as tb

from aiogram.types import Message
from core.claude_client import ask_claude
from core.error_log import log_error
from arcana.repos.works_repo import WorksRepo

logger = logging.getLogger("arcana.works")
_repo = WorksRepo()

PARSE_WORK_SYSTEM = (
    "Извлеки данные работы/задачи практики. Ответь ТОЛЬКО JSON без markdown:\n"
    '{"title": "что сделать", "deadline": "YYYY-MM-DD или YYYY-MM-DDTHH:MM или null", '
    '"priority": "срочно/важно/можно потом", '
    '"category": "расклад/ритуал/соцсети/расходники/обучение/прочее или null", '
    '"client_name": "имя клиента или null", '
    '"type": "личная/клиентская", '
    '"repeat": "Нет|Ежедневно|Еженедельно|Ежемесячно", '
    '"repeat_time": "HH:MM или null", '
    '"day_of_week": "Пн|Вт|Ср|Чт|Пт|Сб|Вс или null", '
    '"duration": "сырое упоминание длительности как в тексте («2 часа», «30 минут», «с 14 до 17») или null", '
    '"notes": "краткое резюме остальных деталей, до 200 символов (что использовать, '
    'для чего, на что обратить внимание), или null"}\n\n'
    "notes — ВСЁ, что не влезло в title/category/priority/client_name/deadline: "
    "расходники, карты/колоды, суммы, пожелания клиента, контекст ситуации. "
    "Не выдумывай — только то, что реально есть в сообщении. Если кроме "
    "title добавить нечего — null.\n\n"
    "Правила парсинга deadline (как в Nexus):\n"
    "- 'завтра' → дата=завтра без времени (YYYY-MM-DD)\n"
    "- 'послезавтра' → +2 дня\n"
    "- 'через N дней' → now + N дней\n"
    "- 'в пятницу/субботу/...' → ближайший этот день недели\n"
    "- 'завтра в 18' / 'в субботу в 19:30' → YYYY-MM-DDTHH:MM\n"
    "- 'к 10 мая' → 2026-05-10 (год — текущий или следующий по контексту)\n"
    "- если дедлайн НЕ упомянут — null. Не выдумывай.\n\n"
    "Правила repeat (повторяющиеся ритуалы/работы, как в Nexus):\n"
    "- 'каждый день/ежедневно/каждое утро/каждый вечер' → repeat='Ежедневно'\n"
    "- 'каждую неделю/каждый [день недели]/еженедельно' → repeat='Еженедельно'\n"
    "- 'раз в месяц/ежемесячно/каждый месяц' → repeat='Ежемесячно'\n"
    "- 'каждые N дней/раз в N дней' → repeat='Ежедневно', repeat_time='HH:MM|every_Nd'\n"
    "- иначе repeat='Нет'\n"
    "- если repeat != 'Нет': deadline=null (не ставь текущую дату!)\n"
    "- day_of_week: только при repeat='Еженедельно' (пн→'Пн', вт→'Вт', ...)\n"
    "- repeat_time: 'каждый день в 10' → '10:00'; 'каждое утро' → '09:00'; "
    "'каждый вечер' → '20:00'; время не указано → null\n\n"
    "КРИТИЧНО про duration (как в Nexus): если явно указана длительность («на 2 часа», «длительность полчаса», "
    "«с 14 до 17») — положи СЫРОЙ текст длительности в поле duration, минуты не считай (это сделает отдельный "
    "парсер). «с 14 до 17» → deadline=<день>T14:00 и duration=\"с 14 до 17\". Без явного упоминания — null; "
    "время дедлайна («завтра в 18») длительностью НЕ является.\n\n"
    "title — короткий, по-делу: «Финансовый ритуал для Нюши», «Расклад на работу Игоря».\n\n"
    "Примеры (для Haiku — следуй формату строго):\n"
    'Вход: «сделать нюше финансовый ритуал завтра в 18»\n'
    'Выход: {"title":"Финансовый ритуал для Нюши","deadline":"<завтра>T18:00",'
    '"priority":"важно","category":"ритуал","client_name":"Нюша","type":"клиентская",'
    '"repeat":"Нет","repeat_time":null,"day_of_week":null}\n\n'
    'Вход: «расклад на работу игоря к пятнице»\n'
    'Выход: {"title":"Расклад на работу Игоря","deadline":"<ближайшая пятница>",'
    '"priority":"важно","category":"расклад","client_name":"Игорь","type":"клиентская",'
    '"repeat":"Нет","repeat_time":null,"day_of_week":null}\n\n'
    'Вход: «чистка чакр себе каждое утро в 8»\n'
    'Выход: {"title":"Чистка чакр","deadline":null,'
    '"priority":"важно","category":"ритуал","client_name":null,"type":"личная",'
    '"repeat":"Ежедневно","repeat_time":"08:00","day_of_week":null}\n\n'
    'Вход: «пост в канал каждый понедельник»\n'
    'Выход: {"title":"Пост в канал","deadline":null,'
    '"priority":"можно потом","category":"соцсети","client_name":null,"type":"личная",'
    '"repeat":"Еженедельно","repeat_time":null,"day_of_week":"Пн"}\n\n'
    'Вход: «закупить свечи»\n'
    'Выход: {"title":"Закупить свечи","deadline":null,'
    '"priority":"можно потом","category":"расходники","client_name":null,"type":"личная",'
    '"repeat":"Нет","repeat_time":null,"day_of_week":null,"notes":null}\n\n'
    'Вход: «нюше ритуал на привлечение денег завтра, колода уэйта, нужны '
    'зелёные свечи и мёд, она просила без резких запахов»\n'
    'Выход: {"title":"Ритуал на привлечение денег для Нюши","deadline":"<завтра>",'
    '"priority":"важно","category":"ритуал","client_name":"Нюша","type":"клиентская",'
    '"repeat":"Нет","repeat_time":null,"day_of_week":null,'
    '"notes":"Колода Уэйта. Расходники: зелёные свечи, мёд. Пожелание клиента: без резких запахов."}'
)

WORK_CATEGORY_MAP = {
    "расклад": "🃏 Расклад",
    "ритуал": "✨ Ритуал",
    "соцсети": "📱 Соцсети",
    "расходники": "🛒 Расходники",
    "обучение": "📚 Обучение",
    "прочее": "🗂️ Прочее",
}

WORK_PRIORITY_MAP = {
    "срочно": "Срочно",
    "важно": "Важно",
    "можно потом": "Можно потом",
}

_PRIORITY_EMOJI = {
    "Срочно": "🔴",
    "Важно": "🟡",
    "Можно потом": "⚪",
}


async def handle_add_work(message: Message, text: str, user_id: str = "") -> None:
    """Точка входа создания Работы — preview-flow (паритет с Nexus tasks).

    Запись в Notion НЕ создаётся здесь; сначала Кай подтверждает превью.
    """
    from arcana.handlers.work_preview import handle_add_work_preview
    await handle_add_work_preview(message, text, user_id)


async def handle_work_done(message: Message, text: str, user_id: str = "") -> None:
    try:
        hint = (await ask_claude(
            text,
            system="Извлеки ключевые слова названия выполненной работы/задачи. Ответь ТОЛЬКО ключевыми словами, без объяснений.",
            max_tokens=50,
            role="parse",
            temperature=0,
        )).strip()

        items = await _repo.list_open(user_id)
        if not items:
            await message.answer("📋 Нет открытых работ.")
            return

        # fuzzy match по названию
        hint_lower = hint.lower()
        best = None
        best_score = 0
        for item in items:
            name = item.title.lower()
            # считаем сколько слов из hint есть в названии (#94: >2 роняло
            # 2-буквенные хинты вроде "лу"/"1С" в words=[] → всегда "не нашла")
            words = [w for w in hint_lower.split() if len(w) >= 2]
            score = sum(1 for w in words if w in name)
            if score > best_score:
                best_score = score
                best = item

        if not best or best_score == 0:
            await message.answer(f"❌ Не нашла работу по «{hint}».")
            return

        # #301: Работа категории ✨ Ритуал — не просто mark_done, а пошаговый
        # отчёт по полям таблицы rituals (иначе расходники/силы/структура
        # никогда никуда не попадают — для них в Работе нет места вообще).
        if best.category == "✨ Ритуал" and not (best.repeat and best.repeat != "Нет"):
            from arcana.handlers.work_report import start_work_report
            await start_work_report(message, best, user_id)
            return

        # Повторяющаяся Работа → следующий цикл, не закрываем (ADR-0023: repeat
        # да, стрики нет). `best` из list_open уже несёт repeat/repeat_time.
        if best.repeat and best.repeat != "Нет":
            from core.shared_handlers import get_user_tz
            from arcana.repos.pg_works_repo import PgWorksRepo
            from arcana.handlers.work_reminder_kb import _handle_recurring_work_done
            tz_offset = int(await get_user_tz(message.from_user.id))
            full = await PgWorksRepo().find_by_id(best.id)
            nxt = await _handle_recurring_work_done(
                message, best.id, full or best, best.title, tz_offset,
                tg_id=message.from_user.id,
            )
            tail = f"\n🔄 Повтор: {best.repeat.lower()} — следующий раз {nxt}" if nxt else ""
            await message.answer(f"🔥 Работа выполнена!\n🔮 {best.title}{tail}")
            return

        from arcana.work_cycle import finish_work
        ok = await finish_work(best.id)
        if ok:
            await message.answer(f"🔥 Работа выполнена!\n🔮 {best.title}")
        else:
            await message.answer("⚠️ Ошибка обновления в Notion.")

    except Exception as e:
        trace = tb.format_exc()
        logger.error("handle_work_done error: %s", trace)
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


async def handle_works_list(message: Message, user_id: str = "") -> None:
    try:
        items = await _repo.list_open(user_id)
        if not items:
            await message.answer("📋 Работ нет.")
            return

        from arcana.repos.works_repo import work_deadline_str
        from core.shared_handlers import get_user_tz
        tz_offset = int(await get_user_tz(message.from_user.id))
        groups: dict = {"Срочно": [], "Важно": [], "Можно потом": []}
        for item in items:
            client_str = " · 👤 …" if item.has_client else ""
            groups[item.priority].append(
                f"  • {item.title}{work_deadline_str(item, tz_offset)}{item.category_str}{client_str}"
            )

        lines = ["📋 <b>Работы:</b>\n"]
        for priority, emoji in _PRIORITY_EMOJI.items():
            if groups[priority]:
                lines.append(f"{emoji} <b>{priority}:</b>")
                lines.extend(groups[priority])
                lines.append("")

        await message.answer("\n".join(lines).strip())

    except Exception as e:
        trace = tb.format_exc()
        logger.error("handle_works_list error: %s", trace)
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
