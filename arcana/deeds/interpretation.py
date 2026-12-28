"""The interpretation of the cards (ADR-0083): what the model is given and asked. Writes nothing to the records.

The model call comes from the caller (`ask_claude`), so the caller's scope and tests hold for it."""
from __future__ import annotations

import asyncio
import logging
from typing import Callable, List, Optional, Tuple

from arcana.deeds.reading_parse import (AREA_DEFAULT, coerce_cards, normalize_area, parse_json_safe)
from arcana.repos.sessions_repo import PrevSessionSnippet

logger = logging.getLogger("arcana.deeds.interpretation")


AREA_HINT_SYSTEM = (
    "Определи area (тема вопроса) по тексту. Ответь ТОЛЬКО JSON без markdown:\n"
    '{"area": "Отношения|Финансы|Работа|Здоровье|Род|Общая ситуация или null"}\n\n'
    "Сначала проверь явные ключевые слова в самом вопросе — они ПРИОРИТЕТНЕЕ "
    "любой подсказки:\n"
    "- 'общее состояние', 'общий обзор', 'как лег ритуал', 'что вообще' "
    "→ 'Общая ситуация'\n"
    "- 'что чувствует', 'любит ли', 'отношения', 'совместность', "
    "'сойдётся ли', 'тревожит в отношениях' → 'Отношения'\n"
    "- 'секс', 'тело', 'здоровье', 'болезнь', 'самочувствие' → 'Здоровье'\n"
    "- 'работа', 'карьера', 'устроится ли', 'увольнение', 'коллеги' → 'Работа'\n"
    "- 'деньги', 'финансы', 'доход', 'долги', 'покупка' → 'Финансы'\n"
    "- 'род', 'предки', 'родовое' → 'Род'\n\n"
    "Если явного триггера НЕТ (текст сам по себе неоднозначен — 'диагностика', "
    "'что происходит', 'как дела у' и т.п.): в запросе будет ПОДСКАЗКА — "
    "недавние area той же темы (тот же человек/субъект вопроса в прошлых "
    "сессиях). Используй её как best-guess: выбери ту область из подсказки, "
    "что ближе всего звучит к вопросу. Подсказка — НЕ жёсткое правило: если "
    "текст явно противоречит ей (например подсказка 'Отношения', а вопрос "
    "прямо про деньги) — доверяй тексту, а не подсказке.\n"
    "Если ни триггера в тексте, ни применимой подсказки нет — area = null."
)


TRIPLET_SUMMARY_SYSTEM = (
    "Output as plain Russian text, 1-2 sentences (~140 знаков), no formatting, "
    "no markdown, no HTML tags, no emojis, no 'итог:' / 'вывод:'. "
    "Суть ответа на вопрос с учётом карт и дна — по делу, без воды."
)

CARD_EDIT_PARSE_SYSTEM = (
    "Пользователь правит уже сохранённый триплет таро. Определи, меняет ли правка "
    "КАРТУ расклада (а не только текст трактовки). Ответь ТОЛЬКО JSON без markdown:\n"
    '{"card_edit": true ИЛИ false, '
    '"cards": ["карта1","карта2","карта3"] ИЛИ null, '
    '"bottom_card": "карта ИЛИ null"}\n'
    "card_edit=true ТОЛЬКО при явной замене карты: «X а не Y», «первая карта Z», "
    "«там не король а королева», «дно не маг а жрица». Тогда cards — ПОЛНЫЙ новый "
    "список карт триплета (обычно 3) RU-именами с учётом замены; остальные карты "
    "оставь как в текущем наборе. bottom_card — новое дно если менялось, иначе null.\n"
    "card_edit=false если правка про ТЕКСТ трактовки (тон, «добавь про деньги», "
    "«перепиши мягче», «учти прошлый расклад») — карты НЕ трогаются, cards=null."
)

TAROT_SYSTEM = (
    "Ты — ассистент-таролог. Трактуй строго по справочнику колоды.\n\n"
    "Правила:\n"
    "1. Значения карт ЗАВИСЯТ ОТ КОЛОДЫ (см. «Колода: …» в справочнике):\n"
    "   • Уэйт (классическая) — ты знаешь канон. Раскрывай карту по её РЕАЛЬНОМУ "
    "классическому значению; справочник используй если есть. Карты НЕТ в "
    "справочнике — это НЕ мешает: раскрой классическое значение Уэйта.\n"
    "   • НЕ Уэйт (авторская: Dark Wood, Deviant Moon, Ленорман, игральные и др.) "
    "— значения СТРОГО из справочника. НЕ придумывай своё, НЕ подставляй "
    "классические значения (у этих колод свои нестандартные смыслы). Нет карты в "
    "справочнике — не выдумывай её значение.\n"
    "2. Каждая карта: Позиция → Название → значение В ЭТОЙ ПОЗИЦИИ применительно к вопросу (1-2 предложения).\n"
    "3. Если есть предыдущие расклады клиента — свяжи с ними: что изменилось, что подтвердилось, куда движется ситуация.\n"
    "4. Краткий вывод: 2-3 предложения, практическая суть. Учитывай дно колоды при формулировке общего вывода.\n"
    "5. БЕЗ поэзии, метафор, воды. Факты и структура.\n"
    "6. Привязывай значения к вопросу клиента.\n\n"
    "ВЫВОДИ ТОЛЬКО HTML с тегами <h3>, <b>, <i>, <p>. Никакого markdown "
    "(никаких **, __, ##, *, _ — никогда). Никаких других тегов "
    "(<div>, <span>, <strong>, <em>, классы, инлайн-стили — запрещены).\n\n"
    "Структура трактовки для триплета (3 карты + опциональное дно):\n"
    "<h3>Общий смысл</h3>\n"
    "<p>2-3 предложения о том, что показывает расклад в целом</p>\n"
    "<h3>🃏 [Карта 1]</h3>\n"
    "<p>Что говорит первая карта о ситуации/вопросе</p>\n"
    "<h3>🃏 [Карта 2]</h3>\n"
    "<p>Что говорит вторая карта</p>\n"
    "<h3>🃏 [Карта 3]</h3>\n"
    "<p>Что говорит третья карта</p>\n"
    "<h3>🂠 [Дно колоды]</h3>\n"
    "<p>Как дно влияет на весь расклад — это фон, скрытый фактор</p>\n\n"
    "ВАЖНО: НЕ приписывай картам «Прошлое/Настоящее/Будущее» или другие "
    "временные/позиционные значения. Триплет — это раскрытие сути ситуации "
    "тремя ракурсами, не таймлайн. Каждая карта говорит о своей грани вопроса.\n"
    "ВАЖНО: эмодзи 🃏 для всех трёх карт триплета (можешь варьировать масти, "
    "если карта явной масти: ⚔️ Мечи, 🪙 Пентакли, 🍷 Кубки, 🪄 Жезлы, иначе 🃏). "
    "🂠 строго для дна колоды.\n\n"
    "Имена карт и ключевые сущности выделяй <b>...</b>. Цитаты/акценты — <i>...</i>. "
    "Не используй <br>, разделяй блоки тегами <h3>/<p>."
)

# Режим A: Кай НАДИКТОВАЛА свою трактовку ТЕЗИСНО — её надо РАЗВЕРНУТЬ в полную
# трактовку, опираясь на РЕАЛЬНЫЕ значения карт из справочника (против выдумки),
# не сочиняя постороннего. Sonnet (не Haiku): связность + голос автора + удержать
# грань «разворачиваю, но не галлюцинирую» — narrative-задача с эмпатией, Haiku
# пересушит/переврёт (CLAUDE.md разрешает Sonnet для трактовок sessions.py).
# Регрессия — test_models_audit. Справочник колоды дописывается к этому system
# вызывающим кодом (--- СПРАВОЧНИК КАРТ ---), как в режиме B.
PERSONAL_INTERP_SYSTEM = (
    "Кай — таролог — НАДИКТОВАЛА свою трактовку расклада голосом, ТЕЗИСНО: по "
    "каждой карте короткий акцент («туз — шанс», «влюблённые — выбор»). Твоя "
    "задача — РАЗВЕРНУТЬ её тезисы в полную связную трактовку. Это ЕЁ трактовка, "
    "ты её РАСКРЫВАЕШЬ, а не сочиняешь свою.\n\n"
    "КАК разворачивать (ГЛАВНОЕ):\n"
    "1. Тезис Кай по карте = АКЦЕНТ: какую грань значения карты подсветить.\n"
    "2. Разверни акцент в связный абзац по РЕАЛЬНОМУ значению карты, в контексте "
    "вопроса и соседних карт. Источник значения ЗАВИСИТ ОТ КОЛОДЫ (см. «Колода: …» "
    "в «--- СПРАВОЧНИК КАРТ ---»):\n"
    "   • Уэйт (классическая) — ты знаешь канон: дорабатывай акцент Кай по "
    "классическому значению карты (справочник используй если есть).\n"
    "   • НЕ Уэйт (авторская: Dark Wood, Deviant Moon, Ленорман, игральные) — "
    "ТОЛЬКО значения из справочника, у этих колод свои нестандартные смыслы; НЕ "
    "подставляй классику.\n"
    "3. ЗАПРЕТ ГАЛЛЮЦИНАЦИЙ: НЕ вводи смысл, которого нет НИ в значении карты "
    "(справочник; для Уэйта — её классическое значение), НИ в акценте Кай. Акцент "
    "Кай — что именно из значения подсветить. Третьего не придумывай: ни денег, "
    "ни отношений, ни мистики, если их нет ни в карте, ни в тезисе.\n"
    "4. Если акцент Кай и справочник РАСХОДЯТСЯ — приоритет у АКЦЕНТА Кай (это её "
    "трактовка), но разворачивай через значение карты, не вводя посторонний смысл.\n"
    "5. Карты НЕТ в справочнике: для Уэйта — раскрой по КЛАССИЧЕСКОМУ значению (ты "
    "его знаешь, это НЕ мешает); для авторской колоды — разворачивай ТОЛЬКО по "
    "акценту Кай, не доизобретая (классику НЕ подставляй).\n"
    "6. Тезисы по картам → каждую карту своим заголовком и абзацем. Если Кай "
    "говорила сплошным потоком (холистически) — сохрани поток абзацами, не дроби "
    "насильно. В ОБОИХ случаях в конце — блок «Общий вывод»: синтез триплета (как "
    "карты складываются в ответ на вопрос) по значениям карт И логике Кай.\n"
    "7. ТОЧКА ЗРЕНИЯ автора неприкосновенна. Если Кай говорит от ПЕРВОГО лица "
    "(«я вижу», «я читаю», «для меня», «мне кажется») — оставляй ПЕРВОЕ ЛИЦО. "
    "НЕ заменяй «я» на имя «Кай», НЕ переписывай в третьем лице («Кай видит», "
    "«И Кай читает»). Трактовка звучит ЕЁ голосом ОТ ПЕРВОГО ЛИЦА, а не пересказом "
    "про неё.\n\n"
    "ТОН: голос Кай — эмпатичный, прямой, по делу. НЕ академический пересказ "
    "справочника, не вода, не поэзия. Сохрани её интонацию.\n\n"
    "ВЫВОДИ ТОЛЬКО HTML с тегами <h3>, <b>, <i>, <p>. Никакого markdown "
    "(никаких **, __, ##, *, _ — никогда). Других тегов нет "
    "(<div>, <span>, <strong>, <em> — запрещены).\n"
    "Структура: <h3>🃏 [Карта]</h3><p>развёрнутый абзац</p> на каждую карту "
    "(🂠 — строго для дна колоды), затем <h3>Общий вывод</h3><p>...</p>. "
    "Имена карт и сущности — <b>...</b>, акценты — <i>...</i>. Без <br>.\n\n"
    "ПРИМЕР ГРАНИ (тезис + значение справочника → развёрнутый абзац по значению):\n"
    "Вопрос: выйду ли на новую работу. Тезис Кай: «туз мечей — прорыв». "
    "Справочник: Туз Мечей — ясность, решение, прорыв через интеллект, "
    "разрубание узла.\n"
    "→ <h3>⚔️ Туз Мечей</h3><p><b>Туз Мечей</b> — это про <i>прорыв</i>, как ты и "
    "говоришь: момент ясности, когда узел разрубается одним решением. В контексте "
    "работы — не вязнешь в сомнениях, а берёшь и решаешь; путь открывается через "
    "чёткое «да».</p>\n"
    "(Развёрнуто по значению карты + акцент Кай «прорыв». НЕ добавлено постороннее "
    "— ни денег, ни отношений, ни мистики, которых нет ни в карте, ни в тезисе.)\n\n"
    "ПРИМЕР ТОЧКИ ЗРЕНИЯ (сохранить ПЕРВОЕ лицо автора):\n"
    "Вход: «я читаю это как — он сам отказался».\n"
    "→ «<i>Я читаю это как</i>: он сам отказался…» — ПЕРВОЕ лицо сохранено. "
    "НЕ «Кай читает это как…», НЕ «И Кай видит здесь…»."
)

def format_prev(snippets: List[PrevSessionSnippet]) -> str:
    """Форматирует предыдущие расклады клиента для вставки в промпт."""
    lines: List[str] = []
    for s in snippets[:5]:
        parts: List[str] = [f"📅 {s.date}: {s.question}" if s.question else f"📅 {s.date}"]
        if s.cards:
            parts.append(f"  Карты: {s.cards[:150]}")
        if s.interpretation_excerpt:
            parts.append(f"  Итог: {s.interpretation_excerpt}")
        lines.append("\n".join(parts))
    return "\n\n".join(lines)


RAG_VOICE_HEADER = "--- ПОХОЖИЕ ТВОИ ПРОШЛЫЕ ТРАКТОВКИ (стиль/тон) ---"


async def voice_block(
    cards_text: str, question: str, exclude_id: Optional[str] = None
) -> str:
    """RAG-AB интеграция A (консистентность голоса): семантический поиск ПОХОЖИХ
    прошлых трактовок ПО ВСЕМ клиентам (не история одного) → блок для system.

    Возвращает готовый блок (с ведущими \\n\\n) или '' — чисто аддитивно.
    Текущий триплет (exclude_id) и пустые трактовки исключаются. Никогда не
    бросает — RAG вторичен, трактовка работает и без него."""
    q = f"{cards_text or ''} {question or ''}".strip()
    if not q:
        return ""
    try:
        import asyncio as _aio
        from core.rag import search_triplets
        hits = await _aio.to_thread(search_triplets, q, 3, None)
    except Exception as e:
        logger.warning("rag voice retrieve failed: %s", e)
        return ""
    lines: List[str] = []
    for h in (hits or []):
        if exclude_id and str(h.get("triplet_id")) == str(exclude_id):
            continue
        excerpt = (h.get("interp_excerpt") or "").strip()
        if not excerpt:
            continue
        cards = (h.get("cards") or "").strip()
        lines.append(f"• {cards}: {excerpt}" if cards else f"• {excerpt}")
    if not lines:
        return ""
    return (
        f"\n\n{RAG_VOICE_HEADER}\n"
        "Это твои прежние трактовки похожих раскладов. Опирайся на свой "
        "устоявшийся голос, тон и манеру — но НЕ копируй формулировки дословно.\n"
        + "\n".join(lines)
    )


def with_bottom(interpretation: str, bottom: str) -> str:
    """The block of the bottom card, when the model did not give it itself."""
    if bottom and "🂠" not in interpretation:
        interpretation = (
            interpretation.rstrip()
            + f"\n\n<h3>🂠 {bottom} · фон</h3><p>Скрытый фон расклада.</p>"
        )
    return interpretation


async def area_by_theme(question: str, subject_id: int, user_id: str, *, repo, ask_claude: Callable) -> str:
    """The area of a question with no trigger of its own, hinted by the history of the theme (#190); no history, no call."""
    recent = await repo.recent_areas_for_subject(subject_id, user_id, limit=3)
    if not recent:
        return AREA_DEFAULT
    hint = ", ".join(recent)
    user_prompt = f"Вопрос: {question}\nПодсказка (недавние area этой темы): {hint}"
    try:
        raw = await ask_claude(user_prompt, system=AREA_HINT_SYSTEM, max_tokens=50, temperature=0, role="parse")
    except Exception as e:
        logger.warning("area hint reclassify failed: %s", type(e).__name__)
        return AREA_DEFAULT
    data = parse_json_safe(raw)
    if not data:
        return AREA_DEFAULT
    return normalize_area(data.get("area") or "")


async def summary(question: str, cards: str, bottom: str, interpretation: str, *, ask_claude: Callable) -> str:
    """1-2 sentences over one triplet; '' when there is nothing to say it about."""
    if not (cards or interpretation):
        return ""
    src = (
        f"Вопрос: {question}\n"
        f"Карты: {cards}\n"
        + (f"Дно: {bottom}\n" if bottom else "")
        + (f"Трактовка: {interpretation[:1500]}" if interpretation else "")
    )
    try:
        out = await ask_claude(
            src,
            system=TRIPLET_SUMMARY_SYSTEM,
            role="short_text",
            max_tokens=160,
            temperature=0.5,
        )
        from core.html_sanitize import sanitize_summary
        return sanitize_summary(out or "")
    except Exception as e:
        logger.warning("triplet_summary failed: %s", type(e).__name__)
        return ""


async def polish(authored: str, cards_text: str, bottom_card: str, question: str, cards_context: str = "", *,
                 ask_claude: Callable) -> str:
    """Mode A: her own theses unfolded by the real meanings of the cards. '' when she gave none."""
    if not authored:
        return ""
    system = PERSONAL_INTERP_SYSTEM
    if cards_context:
        system += f"\n\n--- СПРАВОЧНИК КАРТ ---\n{cards_context}"
    user_prompt = (
        f"Карты расклада: {cards_text}\n"
        + (f"Дно колоды: {bottom_card}\n" if bottom_card else "")
        + f"Вопрос: {question}\n\n"
        f"Тезисы Кай по картам (разверни по значениям карт, не сочиняй "
        f"постороннего):\n{authored}"
    )
    return await ask_claude(
        user_prompt,
        system=system,
        role="narrative",
        max_tokens=2000,
        temperature=0.5,
    )


async def card_edit(correction_text: str, cards_ru: str, bottom_ru: str, *, ask_claude: Callable) -> Optional[dict]:
    """Does a remark change a CARD? {"cards_ru", "bottom_ru"} with the whole new set, else None."""
    try:
        raw = await ask_claude(
            f"Текущие карты: {cards_ru}\n"
            + (f"Текущее дно: {bottom_ru}\n" if bottom_ru else "")
            + f"Замечание: {correction_text}",
            system=CARD_EDIT_PARSE_SYSTEM,
            role="parse",
            max_tokens=200,
            temperature=0,
        )
        data = parse_json_safe(raw) or {}
    except Exception as e:
        logger.warning("card edit parse failed: %s", type(e).__name__)
        return None
    if not data.get("card_edit"):
        return None
    new_cards = coerce_cards(data.get("cards"))
    if not new_cards:
        return None
    new_bottom = (data.get("bottom_card") or "").strip()
    return {"cards_ru": new_cards, "bottom_ru": new_bottom or bottom_ru}


async def context_of(user_id: str, client_id: Optional[str], client_name: Optional[str], data: dict,
                     figurant_facts: Optional[List[str]], *, repo) -> Tuple[str, str]:
    """(memory, previous readings) for a single reading.

    #561: a reading for a client gets the client's side only. A search of Memory would bring facts about the person (and
    about namesakes), so it runs only for the owner's own readings."""
    memory_context = ""
    try:
        from core.memory import get_memories_for_context, extract_context_keywords
        from core.repos.pg_client_links import is_self_client
        own = not client_name or (bool(client_id) and await asyncio.to_thread(is_self_client, user_id, client_id))
        keywords = extract_context_keywords(data, client_name) if own else []
        if keywords:
            memory_context = await get_memories_for_context(user_id, keywords)
    except Exception:
        pass
    # #85: the dictionary of figurants always goes (few records; code words are not caught by a search)
    if figurant_facts:
        fig_ctx = "Кодовые слова (фигуранты):\n" + "\n".join(
            f"- {f}" for f in figurant_facts
        )
        memory_context = (fig_ctx + "\n\n" + memory_context).strip()

    # #561: the client side of the linked card; the person's facts only for the owner herself
    if client_id:
        try:
            from core.repos.pg_client_links import person_context
            pctx = await asyncio.to_thread(person_context, user_id, client_id)
            if pctx:
                memory_context = (memory_context + "\n\nО клиенте:\n" + pctx).strip()
        except Exception:
            pass

    prev_context = ""
    if client_id:
        try:
            prev_snippets = await repo.prev_for_client(client_id, user_id=user_id)
            if prev_snippets:
                prev_context = format_prev(prev_snippets)
        except Exception:
            pass
    return memory_context, prev_context


async def generate(*, spread_type: Optional[str], question: str, cards_text: str, bottom_card: str, cards_context: str,
                   memory_context: str, prev_context: str, voice: Callable, ask_claude: Callable) -> str:
    """Mode B for a single reading."""
    system = TAROT_SYSTEM
    if cards_context:
        system += f"\n\n--- СПРАВОЧНИК КАРТ ---\n{cards_context}"
    if memory_context:
        system += f"\n\n--- ПАМЯТЬ ---\n{memory_context}"
    if prev_context:
        system += f"\n\n--- ПРЕДЫДУЩИЕ РАСКЛАДЫ КЛИЕНТА ---\n{prev_context}"
    system += await voice(cards_text, question)           # her past readings alike, all clients (#166)

    user_prompt = (
        f"Расклад: {spread_type or ''}\n"
        f"Вопрос: {question}\n"
        f"Карты: {cards_text}"
    )
    if bottom_card:
        user_prompt += f"\nДно колоды: {bottom_card}"
    return await ask_claude(
        user_prompt,
        system=system,
        role="narrative",
        max_tokens=2000,
        temperature=0.7,
    )


async def generate_item(*, session_name: str, spread_type: str, question: str, cards_text: str, bottom_card: str,
                        cards_context: str, prev_context: str, figurant_facts: Optional[List[str]], voice: Callable,
                        ask_claude: Callable) -> str:
    """Mode B for one question of a session."""
    system = TAROT_SYSTEM
    if cards_context:
        system += f"\n\n--- СПРАВОЧНИК КАРТ ---\n{cards_context}"
    if prev_context:
        system += f"\n\n--- ПРЕДЫДУЩИЕ РАСКЛАДЫ КЛИЕНТА ---\n{prev_context}"
    # #85: code words, so that the reading speaks of the real person and not of a metaphor
    if figurant_facts:
        system += "\n\n--- КОДОВЫЕ СЛОВА (ФИГУРАНТЫ) ---\n" + "\n".join(
            f"- {f}" for f in figurant_facts
        )
    system += await voice(cards_text, question)
    user_prompt = (
        f"Сессия: {session_name}\n"
        f"Расклад: {spread_type}\n"
        f"Вопрос: {question}\n"
        f"Карты: {cards_text}"
    )
    if bottom_card:
        user_prompt += f"\nДно колоды: {bottom_card}"
    return await ask_claude(
        user_prompt, system=system,
        role="narrative", max_tokens=2000,
        temperature=0.7,
    )


async def session_summary(session_name: str, triplets: List[dict], *, ask_claude: Callable) -> str:
    """The general line over the triplets of one sending, as the model said it."""
    triplet_block = "\n\n".join(
        f"Вопрос: {t['question']}\n"
        f"Карты: {t['cards']}\n"
        + (f"Дно: {t['bottom']}\n" if t['bottom'] else "")
        + (f"Краткое: {t['summary']}" if t['summary'] else "")
        for t in triplets
    )
    sess_prompt = (
        f"Ты — таролог Кай. На основе {len(triplets)} триплетов одной "
        f"сессии «{session_name}» напиши общий вывод 2-3 предложениями простым "
        f"русским языком. Опирайся на дно колоды каждого триплета как на фон, "
        f"и на связь между вопросами.\n\n"
        f"Output as plain Russian text, 2-3 sentences, no formatting, no markdown, "
        f"no HTML tags. Только текст вывода, ничего больше.\n\n"
        f"--- ТРИПЛЕТЫ ---\n{triplet_block}"
    )
    return await ask_claude(
        sess_prompt, max_tokens=400,
        role="narrative",
        temperature=0.5,
    )


async def from_photo(*, spread_type: str, question: str, cards_text: str, bottom_card: str, cards_context: str,
                     ask_claude: Callable) -> str:
    system = TAROT_SYSTEM
    if cards_context:
        system += f"\n\n--- СПРАВОЧНИК КАРТ ---\n{cards_context}"
    user_prompt = f"Расклад: {spread_type}\nВопрос: {question}\nКарты: {cards_text}"
    if bottom_card:
        user_prompt += f"\nДно колоды: {bottom_card}"
    return await ask_claude(
        user_prompt,
        system=system,
        role="narrative",
        max_tokens=2000,
        temperature=0.7,
    )


async def quick(text: str, *, ask_claude: Callable) -> str:
    return await ask_claude(
        f"Карты/расклад: {text}",
        system=TAROT_SYSTEM,
        role="narrative",
        max_tokens=2000,
        temperature=0.7,
    )


async def corrected(*, question: str, cards_ru: str, bottom_ru: str, current: str, remark: str, cards_context: str,
                    ask_claude: Callable) -> str:
    """A saved interpretation written anew by her remark, in the same form."""
    system = TAROT_SYSTEM
    if cards_context:
        system += f"\n\n--- СПРАВОЧНИК КАРТ ---\n{cards_context}"
    prompt = (
        "Это ПРАВКА уже сохранённой трактовки триплета по замечанию Кай. "
        "Верни ПОЛНУЮ новую трактовку в том же формате (структура и эмодзи "
        "по правилам выше), учтя замечание.\n\n"
        f"Вопрос триплета: {question}\n"
        f"Карты: {cards_ru}\n"
        + (f"Дно колоды: {bottom_ru}\n" if bottom_ru else "")
        + f"\nТекущая трактовка (контекст):\n{current}\n\n"
        f"Замечание Кай: {remark}"
    )
    return await ask_claude(
        prompt, system=system,
        role="narrative", max_tokens=2000,
        temperature=0.7,
    )
