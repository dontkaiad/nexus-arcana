"""Reading a message about a tarot reading, and the card of what would be written (ADR-0083). Writes nothing."""
from __future__ import annotations

import html
import json
import logging
from typing import Callable, List, Optional

from core import claude_client
from core.config import config

logger = logging.getLogger("arcana.deeds.reading_parse")

PAYMENT_SOURCE_MAP = {
    "карта":     "💳 Карта",
    "наличные":  "💵 Наличные",
    "бартер":    "🔄 Бартер",
}

DECK_MAP = {
    "уэйт":         "Уэйт",
    "dark wood":    "Dark Wood",
    "дарк вуд":     "Dark Wood",
    "дарквуд":      "Dark Wood",
    "ленорман":     "Ленорман",
    "игральн":      "Игральные",
    "deviant moon": "Deviant Moon",
    "девиант мун":  "Deviant Moon",
}

AREA_VALUES = {"Отношения", "Финансы", "Работа", "Здоровье", "Род", "Общая ситуация"}
AREA_DEFAULT = "Общая ситуация"


def match_deck(text: str) -> str:
    """Нормализует название колоды: 'Уэйта'/'уэйту' → 'Уэйт' и т.п."""
    if not text:
        return ""
    low = text.strip().lower()
    for key, value in DECK_MAP.items():
        if low.startswith(key) or key in low:
            return value
    return text.strip()


def normalize_area(text: str) -> str:
    """Нормализует область к одному из AREA_VALUES. Дефолт — 'Общая ситуация'."""
    if not text:
        return AREA_DEFAULT
    low = text.strip().lower()
    for value in AREA_VALUES:
        if low == value.lower() or value.lower() in low or low in value.lower():
            return value
    return AREA_DEFAULT


PARSE_SESSION_SYSTEM = (
    "Извлеки данные о сеансе таро. Ответь ТОЛЬКО JSON без markdown.\n\n"
    "Распознавай ТРИ формата ввода:\n\n"
    "═══ ФОРМАТ C — ОДИНОЧНЫЙ ТРИПЛЕТ (single) ═══\n"
    "Одна строка/абзац, один вопрос:\n"
    "  «устроюсь ли на работу — жрица суд шут дно король кубков»\n"
    "Возврат:\n"
    '{"client_name": "имя или null", "after_ritual": true/false, '
    '"spread_type": "тип расклада", '
    '"question": "конкретный вопрос", "cards": ["карта1","карта2","карта3"] или null, '
    '"bottom_card": "карта или null", '
    '"area": "Отношения|Финансы|Работа|Здоровье|Род|Общая ситуация", '
    '"deck": "Уэйт|Dark Wood|Ленорман|Игральные|Deviant Moon или null", '
    '"amount": число, "paid": число, '
    '"payment_source": "карта|наличные|бартер или null", '
    '"interpretation": "трактовка пользователя ДОСЛОВНО ИЛИ null"}\n\n'
    "═══ ФОРМАТ A — нумерованная сессия ═══\n"
    "  {Имя}:\n"
    "  1) что думает — шут маг жрица дно король кубков\n"
    "  2) что чувствует — туз кубков двойка кубков влюблённые дно императрица\n\n"
    "═══ ФОРМАТ B — свободный, блоками ═══\n"
    "Первая строка — короткое название темы/имя (1-3 слова, без карт). "
    "Далее чередуются строки 'вопрос' / 'карты'. Пример:\n"
    "  {имя}\n"
    "  что ко мне чувствует\n"
    "  король кубков туз мечей 9 пентаклей дно 2 мечей\n"
    "  что думает обо мне\n"
    "  7 мечей 8 жезлов колесо фортуны дно 2 жезлов\n\n"
    "Эвристика B: если первая строка короткая без карт, далее чётное число строк, "
    "и каждая «нечётная» строка явно похожа на вопрос (без множества карт), "
    "а «чётная» содержит ≥3 карт или слово «дно» — это формат B.\n\n"
    "Возврат для форматов A и B (одинаковый):\n"
    '{"session_name": "название группы раскладов (см. правила ниже)", '
    '"after_ritual": true/false, '
    '"session_category": "Сфера жизни|Отношения|Работа|Финансы|Здоровье|Род|'
    'Магические воздействия|Диагностика|Кельтский крест или null", '
    '"client_name": "имя или null", '
    '"subject_name": "имя ЧЕЛОВЕКА (не темы), о котором сессия, или null '
    '(см. правило ниже)", '
    '"deck": "Уэйт|...", "amount": число, "paid": число, "payment_source": "...", '
    '"triplets": [{"question": "вопрос1", "cards": ["карта1","карта2","карта3"], '
    '"bottom_card": "карта или null", "area": "Отношения|Финансы|Работа|Здоровье|'
    'Род|Общая ситуация или null (см. правило ниже)", "spread_type": "Триплет", '
    '"interpretation": "трактовка ЭТОГО триплета ДОСЛОВНО ИЛИ null"}, ...]}\n\n'
    "═══ ПОЛЕ interpretation (КРИТИЧНО — авторская трактовка для CRM) ═══\n"
    "Различай ДВА случая и НЕ путай:\n"
    "1) ТОЛЬКО КАРТЫ — пользователь назвал имена карт + вопрос, БЕЗ пояснения "
    "что карты значат. → interpretation = null.\n"
    "   Примеры (interpretation=null):\n"
    "   - «{имя}, что чувствует — король кубков туз мечей дно двойка»\n"
    "   - «устроюсь ли на работу — жрица суд шут дно король кубков»\n"
    "   - «{имя}, что думает — шут маг жрица»\n"
    "2) КАРТЫ + ТРАКТОВКА — есть НАРРАТИВ поверх имён карт: что карта значит, "
    "к чему ведёт, совет, вывод. → interpretation = этот текст ДОСЛОВНО (слова "
    "пользователя; НЕ сочиняй, НЕ переписывай своими словами, только перенеси речь).\n"
    "   Примеры (interpretation=<текст>):\n"
    "   - «король кубков тёплый но закрыт, туз мечей режет иллюзии, дно двойка — "
    "выбор не сделан» → interpretation: «король кубков тёплый но закрыт, туз мечей "
    "режет иллюзии, дно двойка — выбор не сделан»\n"
    "   - «жрица говорит жди, не лезь сейчас, суд — ответ придёт позже» → "
    "interpretation: «жрица говорит жди, не лезь сейчас, суд — ответ придёт позже»\n"
    "СТРОГО: НЕ клади в interpretation кусок вопроса, имя клиента, оплату или "
    "болтовню/мету — ТОЛЬКО смысловую трактовку карт. Сомневаешься, трактовка это "
    "или просто вопрос — ставь null. В мульти interpretation своя у КАЖДОГО триплета.\n\n"
    "═══ ОПРЕДЕЛЕНИЕ client_name (ЧЕЙ это расклад) ═══\n"
    "client_name = имя ЗАКАЗЧИКА расклада (для кого/по чьему заказу), а НЕ субъект "
    "вопроса.\n"
    "1) Пользователь про СЕБЯ — «клиент я», «себе», «на себя», «для себя», "
    "«личный», «мне», «себе расклад», «мой расклад» → это ЛИЧНЫЙ расклад → "
    "client_name = null (НЕ имя; код сам привяжет к self-клиенту).\n"
    "2) Имя в ВОПРОСЕ — это субъект вопроса, НЕ клиент. «что чувствует {Имя}», "
    "«будем ли вместе с {Имя}» — расклад ПРО отношения с {Имя}, но клиент — тот, "
    "кто заказал. Если заказчик не назван ИЛИ сказано «я/себе» → client_name = "
    "null, ДАЖЕ ЕСЛИ в вопросах фигурируют имена.\n"
    "3) client_name заполняй ТОЛЬКО если явно назван заказчик/тот, для кого "
    "расклад: «клиентка {Имя}», «расклад для {Имя}», «{Имя} заказала».\n"
    "4) Имена в примерах ниже ({Имя}, {имя}) — ПЛЕЙСХОЛДЕРЫ формата. НЕ подставляй "
    "их в вывод, когда клиент реально не назван.\n\n"
    "ОПРЕДЕЛЕНИЕ session_name — 1-5 слов, отражает СУТЬ группы:\n"
    "- если в тексте есть и имя клиента, и тема/практика → "
    "'{Имя клиента} — {Тема}' "
    "(пр.: 'клиентка {имя} расклад после приворота' → '{Имя} — приворот'; "
    "'{имя} диагностика порчи' → '{Имя} — диагностика')\n"
    "- если только тема без имени → '{Тема}' "
    "(пр.: 'расклад на работу' → 'Работа'; 'отворот' → 'Отворот')\n"
    "- если только имя без явной темы → '{Имя}' "
    "(пр.: '{Имя}' → '{Имя}')\n"
    "Темы/практики (триггеры): приворот, отворот, привязка, печать, "
    "очищение, чистка, снятие, диагностика, родовая работа, защита.\n\n"
    "ОПРЕДЕЛЕНИЕ subject_name — имя ЧЕЛОВЕКА, о котором вопрос (субъект "
    "ситуации), в ИМЕНИТЕЛЬНОМ падеже. НЕ путай с client_name (кто заказал):\n"
    "- 'что чувствует {Имя}', 'будем ли вместе с {Имя}', '{Имя} диагностика "
    "порчи' → subject_name = '{Имя}' (приведи к именительному падежу: "
    "'с {Именем}' → '{Имя}').\n"
    "- если вопрос про самого пользователя ('моё здоровье', 'мои перспективы') "
    "или тема без конкретного человека ('работа', 'финансы') → subject_name = null.\n"
    "- если в тексте несколько разных имён (несколько субъектов) → "
    "subject_name = null (не гадай, какое имя главное).\n\n"
    "ОПРЕДЕЛЕНИЕ session_category — по НАЗВАНИЮ темы и контексту, не по числу пунктов.\n"
    "СНАЧАЛА проверяй маркеры магии и диагностики (они приоритетнее):\n"
    "- 'приворот' / 'отворот' / 'привязка' / 'печать' / 'как лег ритуал' / "
    "'после ритуала' / 'после работы' (в смысле магической работы) "
    "→ 'Магические воздействия'\n"
    "- 'диагностика' / 'что на ней лежит' / 'есть ли порча' / 'сглаз' "
    "→ 'Диагностика'\n"
    "- 'род' / 'родовое' / 'родовая работа' → 'Род'\n"
    "- 'кельтский крест' / '10 карт' → 'Кельтский крест'\n"
    "ИНАЧЕ по теме:\n"
    "- 'Работа' / 'Карьера' / 'Финансы' / 'Деньги' / 'Здоровье' "
    "→ 'Сфера жизни'\n"
    "- имя человека ({Имя}) без магических маркеров → 'Сфера жизни'\n"
    "- если непонятно — null (код подставит дефолт).\n\n"
    "ОБЯЗАТЕЛЬНО: question — конкретный вопрос клиента, короткий (3-7 слов), "
    "с именами если есть. Примеры:\n"
    "- 'что думает {Имя} обо мне' → 'Что думает {Имя}'\n"
    "- 'будем ли вместе с {Имя}' → 'Будут ли отношения с {Имя}'\n"
    "- 'триплет уэйт отношения' (без вопроса) → 'Отношения — общий расклад'\n"
    "- 'что на работе ждёт' → 'Перспективы на работе'\n"
    "- 'расклад по здоровью мамы' → 'Здоровье мамы'\n\n"
    "КРИТИЧНО: area КАЖДОГО триплета определяется ПО ЕГО конкретному вопросу, "
    "НЕ по общей теме сессии. Не ставь одинаковую area всем триплетам — "
    "анализируй каждый вопрос отдельно:\n"
    "- 'общее состояние', 'общий обзор', 'как лег ритуал', 'что вообще' "
    "→ 'Общая ситуация' (это ЯВНЫЙ триггер, не дефолт-заглушка — ставь как есть)\n"
    "- 'что чувствует', 'любит ли', 'отношения', 'совместность', "
    "'официальный статус', 'сойдётся ли', 'тревожит в отношениях', "
    "'планы по отношению к', 'страхи перед статусом', 'кто для него' "
    "→ 'Отношения'\n"
    "- 'секс', 'сексуальная жизнь', 'тело', 'здоровье', 'болезнь', "
    "'самочувствие' → 'Здоровье'\n"
    "- 'работа', 'карьера', 'устроится ли', 'увольнение', 'коллеги' "
    "→ 'Работа'\n"
    "- 'деньги', 'финансы', 'доход', 'долги', 'покупка' → 'Финансы'\n"
    "- 'род', 'предки', 'родовое' → 'Род'\n"
    "Слово/вопрос НЕ подходит НИ ПОД ОДИН из бакетов выше, ВКЛЮЧАЯ 'Общая "
    "ситуация' (расплывчатые формулировки вроде 'диагностика', 'что "
    "происходит', 'как дела у', без указания сферы) → area = null. НЕ "
    "натягивай такой вопрос на 'Общая ситуация' силой — это отдельный триггер "
    "для СВОИХ формулировок ('общее состояние' и т.п.), а не catch-all для "
    "всего непонятного. null здесь — честный сигнал неуверенности, код сам "
    "решит, чем его дополнить (историей темы или дефолтом).\n"
    "Карты в cards — массив строк (можно с числовыми именами '9 пентаклей', "
    "'2 мечей' — код их сам нормализует).\n"
    "ЗАПРЕЩЕНО ВЫДУМЫВАТЬ КАРТУ. Заноси в cards только то, что ОДНОЗНАЧНО узнал "
    "как реальную карту таро. Если слово неразборчиво/искажено (мисхёрд голоса) "
    "или не похоже однозначно на реальную карту — ты ОБЯЗАН вернуть его ДОСЛОВНО "
    "как в тексте (или null). НЕ подменяй знакомой картой, НЕ угадывай ранг и "
    "масть, НЕ «исправляй» к ближайшей. Тихая подмена чужой картой = испорченная "
    "трактовка; дословный мусор в карточке (код залогирует card_not_in_ref) "
    "пользователь увидит и поправит сам.\n"
    "  Примеры:\n"
    "  - «...король кубков, крыльева мячей, шут...» → cards: "
    "[\"король кубков\", \"крыльева мячей\", \"шут\"] "
    "(«крыльева мячей» искажено — перенеси ДОСЛОВНЫЙ фрагмент как в тексте)\n"
    "  - «...королева мечей, шут, маг...» → cards: "
    "[\"королева мечей\", \"шут\", \"маг\"] (узнаваемо — как есть)\n"
    "Колода (deck): канонические названия БЕЗ склонений — "
    "'Уэйт' (не 'Уэйта'/'Уэйту'), 'Dark Wood', 'Ленорман', 'Игральные', 'Deviant Moon'.\n"
    "Если в тексте есть упоминание 'дно', 'дно колоды', 'bottom' — "
    "выдели эту карту отдельно в поле bottom_card. Это НЕ позиция расклада, "
    "а фоновая карта, её нельзя включать в cards.\n\n"
    "═══ ПОЛЕ after_ritual (связь с ритуалом, #84) ═══\n"
    "Верни after_ritual: true, если расклад — ПРОСМОТР до/после магической "
    "работы: 'после ритуала', 'как лёг ритуал', 'спустя N дней после "
    "приворота/работы', 'заключительный просмотр', 'проверка ритуала', "
    "'перед ритуалом', 'диагностика перед работой'. Иначе after_ritual: "
    "false. Это поле — в КОРНЕ JSON (и для формата C, и для A/B), рядом с "
    "client_name."
)


def coerce_cards(value) -> str:
    """Sonnet может вернуть cards как list или str — приводим к comma-string."""
    if value is None:
        return ""
    if isinstance(value, list):
        return ", ".join(str(x).strip() for x in value if str(x).strip())
    return str(value).strip()


def canon_cards_str(cards_str: str, deck: str) -> str:
    """RU-ввод карт → каноническая EN-строка через реестр deck_cards.json.
    Невнятные имена остаются как есть."""
    if not cards_str:
        return ""
    try:
        from miniapp.backend.tarot import resolve_deck_id, find_card
        deck_id = resolve_deck_id(deck or "Уэйт")
        out: List[str] = []
        for raw in cards_str.split(","):
            raw = raw.strip()
            if not raw:
                continue
            c = find_card(deck_id, raw)
            out.append(c["en"] if c and c.get("en") else raw)
        return ", ".join(out)
    except Exception:
        return cards_str


def canon_card(card: str, deck: str) -> str:
    if not card:
        return ""
    try:
        from miniapp.backend.tarot import resolve_deck_id, find_card
        c = find_card(resolve_deck_id(deck or "Уэйт"), card.strip())
        return (c and c.get("en")) or card.strip()
    except Exception:
        return card.strip()


def parse_json_safe(raw: str) -> Optional[dict]:
    try:
        clean = raw.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
        return json.loads(clean)
    except Exception:
        return None


async def parse(text: str, *, figurant_facts: Optional[List[str]] = None, ground_ref: str = "",
                ask_claude: Optional[Callable] = None) -> Optional[dict]:
    """What the model read in a message about a reading, the cards checked against the words. None: no JSON came.
    Nothing is written; `ask_claude` is the caller's own, else the common one."""
    from core.memory import figurant_prompt_block
    ask_claude = ask_claude or claude_client.ask_claude
    raw = await ask_claude(
        text, system=PARSE_SESSION_SYSTEM + figurant_prompt_block(figurant_facts or []),
        max_tokens=4000, temperature=0, role="parse",
    )
    data = parse_json_safe(raw)
    if data is None:
        return None

    # 1a. Граундинг карт в транскрипт. Парсер мог подменить искажённое слово
    # валидной-но-ЧУЖОЙ картой («крыльева мячей» → «Король Жезлов»): промпт-
    # правило Haiku игнорит, проверка по 78 картам не ловит (чужая карта тоже
    # валидна). Сверяем каждую карту с тем, что РЕАЛЬНО в транскрипте;
    # негрундящиеся → дословный фрагмент → дальше нормализатор смапит алиасами
    # («крыльева мячей» → «Королева Мечей»). ДО split single/multi и resolve-
    # диалога → покрывает оба флоу одним вызовом, grounded data едет в pending.
    from miniapp.backend.tarot import resolve_deck_id, find_card
    _gr_deck = resolve_deck_id(data.get("deck") or "Уэйт")

    def _flat_cards(d: dict) -> List[str]:
        out = list(d.get("cards") or [])
        if d.get("bottom_card"):
            out.append(d["bottom_card"])
        for it in (d.get("triplets") or d.get("items") or []):
            if isinstance(it, dict):
                out += list(it.get("cards") or [])
                if it.get("bottom_card"):
                    out.append(it["bottom_card"])
        return out

    # Референс карт — СЫРОЙ Whisper-транскрипт (ground_ref, ДО спелла), если
    # проброшен (голос). Спелл недетерминированно переписывает мисхёрд
    # «крыльево мячей» → «король жезлов» ЕЩЁ ДО парсера → источник истины по
    # картам только сырой транскрипт. Текст без голоса: ground_ref пуст →
    # берём сам text (юзер пишет осознанно).
    _gr_ref = ground_ref or text
    _gr_before = _flat_cards(data)

    # ── Развилка по колоде ───────────────────────────────────────────────
    # Уэйт (rider-waite): жёсткий ДЕТЕРМИНИРОВАННЫЙ разбор карт из сырого
    # транскрипта (РАНГ+МАСТЬ / имя старшего → одна из 78 canonical EN), без
    # grounding-угадайки SequenceMatcher и без зависимости от спелла; выход —
    # английский («Queen of Swords»). Авторские колоды (Dark Wood, Deviant
    # Moon, Ленорман, игральные) — ПРЕЖНИЙ путь (grounding + canon RU): их у
    # find_card нет в реестре, свои нестандартные имена → не трогаем.
    if _gr_deck == "rider-waite":
        from core.waite_cards import normalize_waite_cards_in_data
        await normalize_waite_cards_in_data(data, _gr_ref)
    else:
        from core.card_grounding import ground_cards_in_data
        # resolver → каноничное имя карты или None: нужно не только «резолвится
        # ли», но и КАКАЯ карта — near-miss отличает подмену (другая карта) от
        # опечатки мисхёрда той же карты (см. card_grounding._names_other_card).
        ground_cards_in_data(
            data, _gr_ref,
            resolver=lambda s: (find_card(_gr_deck, s) or {}).get("ru") or None,
        )

        # Канонизация имён карт в правильную RU-форму ПОСЛЕ грунинга. Иначе
        # заголовок показывал сырой вывод парсера/мисхёрд. Нераспознанные
        # (find_card=None) остаются дословно — для Поправить.
        def _canon_ru(card):
            if not isinstance(card, str) or not card.strip():
                return card
            c = find_card(_gr_deck, card)
            return (c.get("ru") or card) if c else card

        if isinstance(data.get("cards"), list):
            data["cards"] = [_canon_ru(c) for c in data["cards"]]
        if data.get("bottom_card"):
            data["bottom_card"] = _canon_ru(data["bottom_card"])
        for it in (data.get("triplets") or data.get("items") or []):
            if isinstance(it, dict):
                if isinstance(it.get("cards"), list):
                    it["cards"] = [_canon_ru(c) for c in it["cards"]]
                if it.get("bottom_card"):
                    it["bottom_card"] = _canon_ru(it["bottom_card"])

    # Итог (разбор карт) → в ops-группу: видно на проде net-замену
    # карт, не лазая в docker logs. Не бросает — диагностика вторична.
    try:
        _gr_diff = [
            f"{b}→{a}" for b, a in zip(_gr_before, _flat_cards(data)) if b != a
        ]
        from core.bot_notify import notify_log_group
        from core.ops_alert import format_event
        _gr_msg = "карты: " + ("; ".join(_gr_diff) if _gr_diff else "без замен")
        await notify_log_group(
            format_event("arcana", "🔍", "grounding", html.escape(_gr_msg[:1500])), config.log_thread_arcana)
    except Exception as _e:
        logger.warning("grounding ops-log failed: %s", _e)
    return data


def several(data: dict) -> list:
    """The questions of a message that holds two or more; [] for a single reading."""
    items = data.get("triplets") or data.get("items") or []       # «items» is the older key
    return items if isinstance(items, list) and len(items) >= 2 else []


def session_fields(data: dict) -> dict:
    """What the questions of one message share."""
    session_name = (data.get("session_name") or "").strip()
    return {
        "session_name": session_name,
        "category_hint": data.get("session_category") or session_name or None,
        "subject_name": (data.get("subject_name") or "").strip(),
        "deck": match_deck(data.get("deck") or "Уэйт") or "Уэйт",
        "client_name": (data.get("client_name") or "").strip() or None,
    }


def question_fields(data: dict, item: dict, number: int) -> dict:
    """One question of a session; raw_area empty means the message named no area for it."""
    session_name = (data.get("session_name") or "").strip()
    cards_text = coerce_cards(item.get("cards"))
    return {
        "question": (item.get("question") or "").strip() or f"{session_name} · вопрос {number}",
        "cards_text": cards_text,
        "card_names": [c.strip() for c in cards_text.split(",") if c.strip()],
        "bottom_card": (item.get("bottom_card") or "").strip(),
        "raw_area": item.get("area"),
        "spread_type": item.get("spread_type") or data.get("spread_type") or "Триплет",
        "authored": (item.get("interpretation") or "").strip(),
    }


def fields(data: dict) -> dict:
    """The parsed message as the fields of one reading, the same for the bot and for a preview."""
    deck = match_deck(data.get("deck") or "") or "Уэйт"
    cards_text = coerce_cards(data.get("cards"))
    area = normalize_area(data.get("area") or "")
    source = data.get("payment_source") or None
    return {
        "deck": deck,
        "cards_text": cards_text,
        "card_names": [c.strip() for c in cards_text.split(",") if c.strip()],
        "bottom_card": (data.get("bottom_card") or "").strip(),
        "area": area,
        "question": data.get("question") or area,
        "payment_source": PAYMENT_SOURCE_MAP.get((source or "").lower(), source) if source else None,
        "amount": float(data.get("amount") or 0),
        "paid": float(data.get("paid") or 0),
    }


def card(*, question: str, deck: str, client_name: Optional[str], cards_text: str, bottom_card: str,
         category_label: str = "") -> List[str]:
    """The head lines of a reading's card."""
    lines = [f"<b>{html.escape(question or 'Расклад')}</b>"]
    lines.append(f"🃏 {html.escape(category_label)} · {html.escape(deck or 'Уэйт')}" if category_label
                 else f"🃏 {html.escape(deck or 'Уэйт')}")
    lines.append(f"👤 {html.escape(client_name)}" if client_name else "🔮 Личный")
    cards_line = ", ".join(c.strip() for c in cards_text.split(",") if c.strip())
    if cards_line:
        lines.append(f"📍 {html.escape(cards_line)}")
    if bottom_card:
        lines.append(f"🂠 {html.escape(bottom_card)}")
    return lines
