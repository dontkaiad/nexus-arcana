import asyncio, logging
from aiogram import Bot, Dispatcher, F
from aiogram.types import Message, CallbackQuery
from aiogram.client.default import DefaultBotProperties
from core.config import config
from core import failures
from core.middleware import LlmNoticeMiddleware, WhitelistMiddleware
from core.bot_notify import log_version
from core.heartbeat import start_heartbeat
from arcana.handlers.base import router
from arcana.handlers.memory import router as memory_router
from arcana.handlers.lists import router as lists_router
from arcana.handlers.sessions import router as sessions_router
from arcana.handlers.grimoire import router as grimoire_router
from arcana.handlers.delete import router as delete_router
from arcana.handlers.clients import router as clients_router
from arcana.handlers.client_photo import router as client_photo_router
from arcana.handlers.ritual_writeoff import router as ritual_writeoff_router
from arcana.handlers.finance import router as finance_router
from arcana.handlers.barter_prompt import router as barter_router
from arcana.handlers.payment import router as payment_router
from arcana.handlers.intent_resolve import router as intent_resolve_router
from arcana.handlers.work_kb import router as work_kb_router
from arcana.handlers.work_preview import router as work_preview_router
from arcana.handlers.work_report import router as work_report_router
from arcana.handlers.work_reminder_kb import router as work_reminder_kb_router
from core.subtasks_handler import make_subtasks_router

logger = logging.getLogger("arcana.bot")

_photo_pending: dict = {}  # uid → (message_id, user_id, ts)
_PHOTO_TTL = 120  # 2 минуты

# ЕДИНЫЙ движок напоминаний/дедлайнов (core/reminder_scheduler.py) — тот же, что у Nexus;
# отличия Работы — в arcana/reminder_adapter.py. Инициализируется в main() после старта APScheduler.
from arcana.reminder_adapter import arcana_reminder_flow  # noqa: E402,F401  (re-export: на него ссылаются хендлеры и тесты)


async def restore_work_reminders(periodic: bool = False) -> int:
    """Восстановить jobs Работ из PG — те же проходы 1–4, что и у Nexus
    (``restore_reminders_on_startup``), общий код: core.reminder_scheduler.

    1. будущее напоминание → планируем;  2. прошедшее → «⏰ Пропущено» (одноразовые:
    обнуляем reminder; повторяющиеся: сдвиг серии);  3. повтор без reminder → оживляем;
    4. будущий дедлайн без reminder → дедлайн-пинг (#212).

    Зовётся на старте и каждые 90 с (``periodic=True``, #210): APScheduler теряет
    jobs при рестарте, а Работы, созданные/перенесённые из Mini App или MCP (они живут
    в другом процессе и свой flow не инициализируют), в Arcana попадают только через
    этот sweep. Возвращает число (пере)планированных/отправленных."""
    return await arcana_reminder_flow.restore(periodic=periodic)


def create_dp_and_bot():
    """Создать dp + bot без запуска polling. Для тестов и main()."""
    bot = Bot(token=config.arcana.tg_token, default=DefaultBotProperties(parse_mode="HTML"))
    dp = Dispatcher()
    failures.install(dp, "arcana")      # a failed handler is never silent (#566)
    dp.message.middleware(WhitelistMiddleware(require_feature="arcana"))
    dp.callback_query.middleware(WhitelistMiddleware(require_feature="arcana"))
    dp.message.middleware(LlmNoticeMiddleware())
    dp.include_router(sessions_router)   # callbacks tarot_save/edit/cancel — ПЕРВЫМ
    dp.include_router(payment_router)    # pay_*/barter_* callbacks
    dp.include_router(intent_resolve_router)  # intent_planned/intent_done callbacks
    dp.include_router(work_kb_router)          # legacy (заглушка)
    dp.include_router(work_preview_router)    # work_save / work_cancel callbacks
    dp.include_router(work_report_router)     # wrep_*/wrep callbacks (#301)
    dp.include_router(work_reminder_kb_router)  # work_complete/reschedule/delete/wip callbacks
    from arcana.reminder_adapter import arcana_reminder_flow
    from core.follow_up import make_follow_up_router
    from core.shared_handlers import get_user_tz
    dp.include_router(make_follow_up_router(arcana_reminder_flow, get_user_tz))  # кнопки под напоминаниями (#492)
    dp.include_router(make_subtasks_router())  # task_subtask_* (общий с Nexus)
    dp.include_router(grimoire_router)   # callbacks grim_* — до base router
    dp.include_router(delete_router)     # callbacks del_confirm/del_cancel
    dp.include_router(clients_router)    # callbacks create_client
    dp.include_router(client_photo_router)   # /client_photo + client_photo_* callbacks
    dp.include_router(ritual_writeoff_router) # wo_apply / wo_edit / wo_cancel callbacks
    dp.include_router(finance_router)         # arc_pay_self callback
    dp.include_router(barter_router)          # пока без callbacks, на будущее
    dp.include_router(router)
    dp.include_router(memory_router)
    dp.include_router(lists_router)

    from aiogram.filters import Command as ArcanaCommand
    from arcana.handlers.lists import handle_list_command as arcana_list_cmd
    from arcana.handlers.works import handle_works_list as arcana_works_list
    from arcana.handlers.stats import handle_stats

    @dp.message(ArcanaCommand("list"))
    async def cmd_list(msg: Message, user_id: str = "") -> None:
        await arcana_list_cmd(msg, user_id=user_id)

    @dp.message(ArcanaCommand("works"))
    async def cmd_works(msg: Message, user_id: str = "") -> None:
        await arcana_works_list(msg, user_id)

    @dp.message(ArcanaCommand("stats"))
    async def cmd_stats(msg: Message, user_id: str = "") -> None:
        await handle_stats(msg, user_id)

    @dp.message(ArcanaCommand("finance"))
    async def cmd_finance(msg: Message, user_id: str = "") -> None:
        from arcana.handlers.finance import handle_arcana_finance
        await handle_arcana_finance(msg, user_id)

    @dp.message(ArcanaCommand("grimoire"))
    async def cmd_grimoire(msg: Message, user_id: str = "") -> None:
        from arcana.handlers.grimoire import handle_grimoire_menu
        await handle_grimoire_menu(msg, user_id)

    @dp.message(F.voice | F.audio)
    async def handle_voice(msg: Message, user_id: str = "") -> None:
        """Голосовое → Whisper → текст → base router."""
        from core import voice, voice_kept
        from core.voice import transcribe

        if msg.voice:
            file = await bot.get_file(msg.voice.file_id)
        else:
            file = await bot.get_file(msg.audio.file_id)

        file_io = await bot.download_file(file.file_path)
        content = file_io.read()

        try:
            await msg.react([{"type": "emoji", "emoji": "👀"}])
        except Exception:
            pass

        seconds = (msg.voice or msg.audio).duration or 0
        try:
            text = await transcribe(content, seconds=seconds)
        except voice.Failed:
            kept = voice_kept.keep(msg, content, user_id=user_id, seconds=seconds)
            await msg.answer("🎤 Не распознала, голосовое сохранила. Разберу сама, повторять не нужно." if kept
                             else "🎤 Не распознала и сохранить не смогла. Пришли ещё раз позже.")
            return
        if text is None:
            await msg.answer("🎤 Голосовые не настроены (OPENAI_API_KEY).")
            return
        if not text:
            await msg.answer("🎤 Не удалось распознать голосовое.")
            return
        await _voice_words(msg, text, user_id)

    async def _kept_voice(msg: Message, text: str, user_id: str) -> None:
        """A recording read later (core/voice_kept)."""
        await msg.reply("🎤 Распознала это голосовое:")
        await _voice_words(msg, text, user_id, late=True)

    dp["kept_voice"] = _kept_voice

    async def _voice_words(msg: Message, text: str, user_id: str, *, late: bool = False) -> None:
        """What is done with the words. `late`: the questions that are waiting now are not answered with an old message."""
        # Длинное голосовое → длинная расшифровка: режем на чанки <4096,
        # иначе TelegramBadRequest «message is too long» (uncaught). Эхо —
        # plain text: единый <i>…</i> не пережил бы разбиение (битый тег в
        # чанке), а расшифровка Whisper не экранирована под HTML.
        from core.tg_send import send_long
        await send_long(msg, f"🎤 «{text}»")

        # Сырой транскрипт Whisper → в ops-группу логов (инфо-событие, не error),
        # ДО парсинга. Чтобы при разборе расклада было видно, ЧТО реально услышал
        # Whisper, до того как парсер это интерпретировал (голосовые баги иначе
        # неотлаживаемы). Не бросает: notify сам no-op'ит без лог-бота в .env.
        # Длинное голосовое (режим A) превышает лимит TG-сообщения → бьём на
        # чанки <4096, иначе хвост транскрипта обрезался бы жёстким cap'ом.
        # Escape делаем ПОСЛЕ split (per-chunk), иначе можно порвать HTML-entity.
        try:
            from core.bot_notify import notify_log_group
            from core.ops_alert import format_event
            from core.tg_send import split_text
            from html import escape as _esc
            chunks = split_text(text, limit=3500)
            for _i, _ch in enumerate(chunks):
                _prefix = "транскрипт:" if _i == 0 else "…продолжение:"
                # шапка шаблона ops-группы; сам транскрипт целиком и без изменений (решение владелицы)
                await notify_log_group(
                    format_event("arcana", "🎤", "voice", f"{_prefix} {_esc(_ch)}"), config.log_thread_arcana,
                )
        except Exception as e:
            logger.warning("voice transcript log to group failed: %s", e)

        # Голос идёт мимо текстового spell-слоя: route_message пропускает уже
        # заданный _text (base.py:359), поэтому транскрипт НЕ чистился whitelist-
        # spell'ом. Прогоняем его тем же normalize_text (карты/клиенты/термины),
        # что и печатный путь — «крыльева мечей» → «Королева Мечей» ДО парсера.
        # route_message с _text уже не нормализует повторно (двойного прохода нет).
        # Сырой транскрипт ДО спелла — РЕФЕРЕНС граундинга карт. normalize_text
        # недетерминированно переписывает мисхёрд («крыльево мячей» → «король
        # жезлов») ещё до парсера; сверять карты надо с тем, что РЕАЛЬНО сказано,
        # иначе яд против яда (score 1.00 keep). Протягиваем _raw в route_message.
        _raw_transcript = text
        _card_spans: list = []
        try:
            from core.waite_cards import scan_card_spans as _scan_spans
            _card_spans = _scan_spans(text)
        except Exception as _e:
            logger.warning("scan_card_spans failed: %s", _e)
        try:
            from core.preprocess import normalize_text
            text = await normalize_text(
                text,
                user_id=user_id,
                extra_protect=_card_spans or None,
            )
        except Exception as e:
            logger.warning("voice normalize_text failed (use raw): %s", e)

        if late:
            from arcana.handlers.base import route_message
            await route_message(msg, user_id=user_id, _text=text, _raw=_raw_transcript)
            return

        # Lists pending
        from arcana.handlers.lists import handle_list_pending
        if await handle_list_pending(msg, user_id):
            return

        # Pending: режим сбора инфы о клиенте
        from arcana.pending_clients import get_pending_client
        pending_client = await get_pending_client(msg.from_user.id)
        if pending_client and pending_client.get("step") == "collecting":
            from arcana.handlers.clients import _handle_collecting
            await _handle_collecting(msg, text, pending_client, user_id)
            return

        # Pending: правка трактовки таро
        from arcana.pending_tarot import get_pending
        pending = await get_pending(msg.from_user.id)
        if pending and pending.get("awaiting_edit"):
            from arcana.handlers.base import _handle_tarot_correction
            await _handle_tarot_correction(msg, text, pending, user_id)
            return

        # Полный pipeline — передаём текст явно (msg заморожен)
        from arcana.handlers.base import route_message
        await route_message(
            msg, user_id=user_id, _text=text, _raw=_raw_transcript,
        )

    @dp.message(F.photo)
    async def handle_photo(msg: Message, user_id: str = "") -> None:
        """Фото: collecting → скрин контакта. С подписью → route_message. Без → спросить."""
        from arcana.pending_clients import get_pending_client
        pending_client = await get_pending_client(msg.from_user.id)
        if pending_client and pending_client.get("step") == "collecting":
            import base64
            f = await bot.get_file(msg.photo[-1].file_id)
            bio = await bot.download_file(f.file_path)
            image_b64 = base64.standard_b64encode(bio.read()).decode()
            from arcana.handlers.clients import handle_client_photo_input
            await handle_client_photo_input(msg, image_b64, pending_client)
            return

        if msg.caption:
            from arcana.handlers.base import route_message
            await route_message(msg, user_id=user_id, _text=msg.caption)
            return

        # Фото без подписи и без контекста — спросить что это
        uid = msg.from_user.id
        from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
        import time as _t
        # Сохраняем message_id фото для последующей обработки
        _photo_pending[uid] = (msg.message_id, user_id, _t.time())
        from core.utils import cancel_button
        kb = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="🃏 Расклад",          callback_data=f"photo_tarot:{uid}"),
            InlineKeyboardButton(text="👤 Контакт клиента",  callback_data=f"photo_client:{uid}"),
            cancel_button("❌ Отмена", f"photo_cancel:{uid}"),
        ]])
        await msg.reply("Что это за фото?", reply_markup=kb)

    @dp.message(F.contact)
    async def handle_contact(msg: Message, user_id: str = "") -> None:
        """TG контакт (share contact) → дополнить карточку если есть collecting."""
        from arcana.pending_clients import get_pending_client, update_pending_client

        pending = await get_pending_client(msg.from_user.id)
        if not pending or pending.get("step") != "collecting":
            await msg.answer("🤔 Не жду контакт. Скажи «создай клиента Имя» сначала.")
            return

        uid = msg.from_user.id
        phone = msg.contact.phone_number or ""
        tg_user_id = msg.contact.user_id
        contact_name = f"{msg.contact.first_name or ''} {msg.contact.last_name or ''}".strip()

        value = phone
        if tg_user_id:
            value = f"{phone} (TG: {tg_user_id})" if phone else f"TG: {tg_user_id}"
        label = contact_name or ""

        await update_pending_client(uid, {"contacts": [{"value": value, "label": label}]})

        from arcana.pending_clients import get_pending_client as _get
        fresh = await _get(uid) or pending

        page_id = fresh.get("page_id")
        if page_id:
            from arcana.handlers.clients import _update_notion
            if not (await _update_notion(page_id, fresh))[0]:
                from arcana.repos.clients_repo import NOT_SAVED
                await msg.answer(NOT_SAVED)
                return

        from arcana.handlers.clients import _collecting_kb, _card
        await msg.answer(
            f"📱 Контакт добавлен\n\n{_card(fresh)}\n\nДобавь ещё или нажми Готово.",
            reply_markup=_collecting_kb(uid),
            parse_mode="HTML",
        )

    @dp.callback_query(lambda c: c.data and c.data.startswith("opt_"))
    async def on_opt_callback(query: CallbackQuery, user_id: str = "") -> None:
        from nexus.handlers.notes import handle_note_callback
        await handle_note_callback(query)

    @dp.callback_query(lambda c: c.data and c.data.startswith("photo_"))
    async def on_photo_choice(query: CallbackQuery, user_id: str = "") -> None:
        import time as _t, base64
        uid = query.from_user.id
        pending = _photo_pending.pop(uid, None)

        if not pending or _t.time() - pending[2] > _PHOTO_TTL:
            await query.answer("⏰ Время истекло")
            await query.message.edit_text("⏰ Время истекло — отправь фото ещё раз.")
            return

        msg_id, notion_id, _ = pending
        action = query.data.split(":")[0]  # photo_tarot / photo_client / photo_cancel

        if action == "photo_cancel":
            await query.answer("Отменено")
            await query.message.edit_text("❌ Фото проигнорировано.")
            return

        # Скачиваем оригинальное фото по reply / forward нет — ищем в chat history
        # В aiogram нет прямого доступа к сообщению по id без хранения,
        # поэтому используем фото из сообщения с кнопками (предыдущее)
        # reply_to_message если бот ответил на фото
        photo_msg = query.message.reply_to_message
        if not photo_msg or not photo_msg.photo:
            await query.answer("❌ Не могу найти фото")
            await query.message.edit_text("⚠️ Не нашла фото. Отправь ещё раз.")
            return

        f = await bot.get_file(photo_msg.photo[-1].file_id)
        bio = await bot.download_file(f.file_path)
        image_b64 = base64.standard_b64encode(bio.read()).decode()

        if action == "photo_tarot":
            await query.answer("🃏 Распознаю расклад")
            await query.message.edit_text("🔍 Распознаю карты...")
            from arcana.handlers.sessions import handle_tarot_photo
            # Передаём управление в tarot через photo_msg (там есть photo)
            await handle_tarot_photo(photo_msg, notion_id or user_id)

        elif action == "photo_client":
            await query.answer("👤 Извлекаю контакт")
            from arcana.pending_clients import get_pending_client
            pending_client = await get_pending_client(uid)
            if not pending_client:
                await query.message.edit_text(
                    "👤 Для какого клиента этот контакт? Напиши «клиент Имя» сначала."
                )
                return
            from arcana.handlers.clients import handle_client_photo_input
            await query.message.edit_text("📸 Извлекаю контакты...")
            await handle_client_photo_input(photo_msg, image_b64, pending_client)

    return dp, bot


async def main():
    if not config.arcana.tg_token: return
    logging.basicConfig(level=logging.INFO)
    from core.log_setup import quiet_http_loggers
    quiet_http_loggers()  # токен бота в URL httpx (#268)
    from core.logging_notion import install as _install_notion_logging
    _install_notion_logging(bot_label="🌒 Arcana")
    # pending_*.db раньше лежали в корне (вне volume) и стирались деплоем:
    # переносим остатки из корня (no-op, если файла нет; существующий в data/
    # не затираем) и логируем пути.
    from core.data_paths import migrate_legacy_dbs, log_persistent_dbs
    migrate_legacy_dbs(("shared", "arcana"))
    log_persistent_dbs(("shared", "arcana"))

    dp, bot = create_dp_and_bot()

    # ── Команды в меню Telegram ──────────────────────────────────────────────
    from aiogram.types import BotCommand, MenuButtonWebApp, WebAppInfo
    try:
        await bot.set_my_commands([
            BotCommand(command="start",    description="🌒 Начало работы"),
            BotCommand(command="help",     description="📖 Справка по командам"),
            BotCommand(command="list",     description="🗒️ Списки расходников"),
            BotCommand(command="finance",  description="💰 Финансы практики"),
            BotCommand(command="stats",    description="📊 Статистика раскладов"),
            BotCommand(command="grimoire", description="📖 Гримуар"),
            BotCommand(command="tz",       description="🕐 Часовой пояс"),
        ])
        _base = config.miniapp_base_url
        await bot.set_chat_menu_button(menu_button=MenuButtonWebApp(
            text="🌒 Arcana", web_app=WebAppInfo(url=f"{_base}/arcana")
        ))
    except Exception as e:
        logger.warning("set_my_commands/menu failed: %s", e)

    # ── Ежемесячный cron-напоминалка ─────────────────────────────────────────
    try:
        from apscheduler.schedulers.asyncio import AsyncIOScheduler
        from apscheduler.triggers.cron import CronTrigger
        from arcana.handlers.stats import get_unverified_count

        scheduler = AsyncIOScheduler()

        async def monthly_unverified_reminder() -> None:
            """1-го числа каждого месяца в 12:00 — напомнить про непроверенные расклады."""
            from core.config import config as cfg
            from core.owner_chat import owner_chats
            from core.user_manager import get_user

            for tg_id in await owner_chats(cfg.allowed_ids):
                try:
                    user_data = await get_user(tg_id)
                    if not user_data:
                        continue
                    if not user_data.get("permissions", {}).get("arcana", False):
                        continue
                    notion_id = user_data.get("user_id", "")
                    count = await get_unverified_count(notion_id, older_than_days=30)
                    if count > 0:
                        await bot.send_message(
                            tg_id,
                            f"🌒 <b>Напоминание</b>\n\n"
                            f"У тебя {count} непроверенных раскладов старше 30 дней.\n"
                            f"Напиши «Анна 5 марта — сбылось» чтобы отметить результат.\n"
                            f"Или /stats для общей статистики.",
                            parse_mode="HTML",
                        )
                except Exception as e:
                    logger.warning("monthly_reminder error for %s: %s", tg_id, e)

        scheduler.add_job(
            monthly_unverified_reminder,
            CronTrigger(day=1, hour=12, minute=0),
            id="arcana_monthly_reminder",
            replace_existing=True,
        )
        # Голосовые, что не распознались сразу (#644)
        from apscheduler.triggers.interval import IntervalTrigger
        from core import voice_kept
        scheduler.add_job(
            voice_kept.retry,
            args=[bot, dp["kept_voice"]],
            kwargs={"expired": "🎤 Это голосовое так и не распознала за двое суток, запись удалила.",
                    "unheard": "🎤 В этом голосовом ничего не расслышала."},
            trigger=IntervalTrigger(seconds=voice_kept.EVERY_SEC),
            id="voice_retry",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
        scheduler.start()
        logger.info("APScheduler started — arcana monthly reminder active")
        # Инициализируем shared ReminderScheduler — теперь cb_work_remind
        # сможет ставить APScheduler-job на дедлайн напоминания работы.
        arcana_reminder_flow.init(bot, scheduler)
        logger.info("arcana_reminder_flow ready (callback_prefix=work)")
        # Периодический re-arm из PG каждые 90 с (#210) — как у Nexus: подхватывает Работы
        # из Mini App/MCP (другой процесс) и всё, что потерялось при рестарте. Стартовый
        # restore — в _on_startup (после старта polling, как у Nexus).
        from apscheduler.triggers.interval import IntervalTrigger
        scheduler.add_job(
            restore_work_reminders,
            kwargs={"periodic": True},
            trigger=IntervalTrigger(seconds=90),
            id="work_reminder_resync",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
    except ImportError:
        logger.warning("apscheduler not installed — monthly reminder disabled")

    async def _on_startup(**kwargs) -> None:
        try:
            await restore_work_reminders()  # jobs не переживают рестарт; «Пропущено» шлём уже при живом боте
        except Exception as e:
            logger.warning("restore_work_reminders failed: %s", e)
        log_version("arcana")  # без пинга в группу: деплой сообщает CI, падение сообщает host-монитор
        start_heartbeat()  # фоновый heartbeat для docker healthcheck

    dp.startup.register(_on_startup)
    await dp.start_polling(bot)

if __name__ == "__main__": asyncio.run(main())
