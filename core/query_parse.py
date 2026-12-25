"""core/query_parse.py — понимание вопроса к 🧠 Памяти ДО поиска (этап 2). Без LLM, без сети.

parse(query, resolve) -> Plan: субъект (я / человек(и) / кот / неизвестное имя / неясно),
тип факта (dislikes / important / likes), intent (facts / birthday / other) и ТЕМА вопроса (ADR-0058, разд. 10:
еда, здоровье, общение, работа… по словарю ниже; модель не вызывается).

Субъект-человек определяет единственный источник правды — `pg_people_repo.resolve`
(формы имён, падежи, отказ rejected и «Я»); субъект-кот — `pg_cats_repo.resolve_cat` (тот же нормализатор,
имя и клички). Совпали и человек, и кот (или несколько) — «ambiguous»: показываем всех, не выбираем за владельца.
Заглавные буквы НЕ используются: пишут строчными.
Парсер получает `resolve` и `name_in_facts` как функции — нет жёсткой зависимости от БД, тестируется таблицей.
Маршрутизацию (прямой запрос / гибрид) делает `core.memory_search.answer`.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Sequence, Tuple

_WORD = re.compile(r"[\w\-]+", re.UNICODE)

# ── лексикон ────────────────────────────────────────────────────────────────

_NEG = {"не", "нет", "никогда", "ни"}
_LIKE_STEM = ("любит", "любишь", "люблю", "любят", "любил", "обожа", "нравит", "нравят", "нравил", "фанат",
             "предпочита")                       # любит / любишь / люблю / нравится; НЕ «любимый», «любовь»
_EAT_STEM = ("ест", "ем", "ешь", "пью", "пьет", "пьешь", "переноси", "переношу",
             "терпит", "терплю", "выносит", "выношу", "хочет", "хочу", "курит", "курю", "употребляет")
_HATE_STEM = ("ненавиж", "ненавидит", "бесит", "раздража", "достает", "противно")
_EXACT = {"ем", "ест", "ешь", "пью"}    # короткие основы — только точное слово, остальные — префикс
# «важное» — ТОЛЬКО здоровье / запреты / явное «важно»: аллергия, нельзя, противопоказано, диагнозы
_IMPORTANT_HARD = ("аллерг", "нельзя", "противопоказ", "непереносим", "болеет", "болен", "болею", "диабет",
                   "беремен", "астм", "инвалид", "здоровь")
_IMPORTANT_SOFT = ("важн", "главное", "критичн")
_NEG_WINDOW = 3          # отрицание ищем в трёх словах ПЕРЕД глаголом: «совсем не любит», «не очень любит»

_BIRTHDAY = re.compile(r"\bдр\b|день\s+рожд|д\.\s?р\.|родил(ась|ся|ись)|сколько\s+(ей|ему|ей\s+лет|лет)|"
                       r"\bвозраст|именин", re.I)

_SELF_WORDS = {"я", "мне", "меня", "мной", "мою", "мой", "моя", "мое", "мои", "моих", "моим", "себя",
               "себе", "мною"}
# глаголы 1-го лица: «не ем», «не люблю» — субъект «я» и без слова «я»
_SELF_VERBS = ("ем", "пью", "люблю", "переношу", "терплю", "выношу", "хочу", "курю", "обожаю", "ненавижу")

# слова самого вопроса — не имена
_QUERY_WORDS = {
    "что", "чего", "кто", "кого", "как", "какой", "какая", "какие", "какое", "каких", "когда", "где", "куда", "зачем",
    "почему", "сколько", "про", "о", "об", "обо", "у", "для", "к", "ко", "от", "из", "на", "в", "во", "с", "со",
    "за", "по", "и", "а", "но", "или", "ли", "бы", "же", "это", "эти", "этот", "там", "тут", "ещё", "еще", "все",
    "всё", "вообще", "именно", "помню", "знаю", "скажи", "расскажи", "напомни", "найди", "покажи", "есть", "был",
    "была", "было", "были", "будет", "ему", "ей", "его", "её", "ее", "их", "им", "ним", "ней", "него",
    "дата", "рождения", "человек", "человека", "человеку", "памяти", "память", "факты", "факт", "заметки",
    "мне", "меня", "не", "нет", "ни", "очень", "сильно", "точно", "вот",
    "др", "рождения", "родился", "родилась", "родились", "лет", "возраст", "именины",
    "придумай", "посоветуй", "предложи", "подскажи", "составь", "помоги", "выбери", "порекомендуй", "подбери",
    "приготовь", "закажи", "сделай", "надо", "нужно", "можно", "хочется",
}
_ANCHOR_BEFORE = {"про", "о", "об", "обо", "у", "для", "к", "ко", "от", "с", "со", "насчёт", "насчет"}

DISLIKES, LIKES, IMPORTANT = "dislikes", "likes", "important"

# ── тема вопроса ────────────────────────────────────────────────────────────
# Слова → тема из справочника `memory_topics` (код темы). Основы сравниваются по префиксу, короткие слова — точно.
# Названий людей в словаре нет и быть не должно: слово из словаря не считается именем («любов» нарочно нет — это имя).
TOPIC_STEMS: Dict[str, Tuple[str, ...]] = {
    "food": ("ужин", "обед", "завтрак", "перекус", "меню", "рецепт", "приготов", "блюд", "поесть", "покушать", "съесть",
             "накорм", "угости", "вегетариан", "диет", "голод", "аллерг"),
    "health": ("лекарств", "таблетк", "препарат", "диагноз", "болезн", "болею", "болеет", "болен", "врач", "доктор",
               "здоров", "лечен", "лечит", "лечусь", "симптом", "анализ", "прививк", "психиатр", "терапевт", "давлени",
               "температур", "самочувств", "витамин", "диабет", "астм", "беремен", "сплю", "спать", "бессонн", "аллерг"),
    "work": ("работ", "вакан", "зарплат", "должност", "карьер", "резюме", "собеседован", "портфолио", "фриланс",
             "увольн", "работодат", "заказчик", "навык", "умею", "умеет"),
    "tools": ("настройк", "настроено", "настроены", "аккаунт", "репозитор", "гитхаб", "github", "деплой"),
    "home": ("жиль", "жилищ", "квартир", "аренд", "съехат", "съезжат", "переезд", "переех", "сосед", "ипотек"),
    "relationships": ("отношен", "парн", "партнер", "влюбл", "свидан", "расстав", "ревнов", "секс"),
    "adhd": ("сдвг", "фокус", "концентр", "прокрастин", "внимани", "отвлека"),
    "money": ("деньг", "бюджет", "трат", "доход", "долг", "накоплен", "кредит"),
    "interests": ("хобби", "увлечен", "фильм", "сериал", "музык", "книг", "игр"),
    "appearance": ("внешн", "одежд", "одева", "волос", "макияж"),
    "practice": ("таро", "расклад", "ритуал", "практик"),
    "projects": ("проект", "бренд"),
    "about": ("биограф", "ценност"),
}
_TOPIC_EXACT = {"ем": "food", "ест": "food", "ешь": "food", "пью": "food", "пьет": "food", "пьешь": "food", "еда": "food",
                "еды": "food", "еду": "food", "еде": "food", "сон": "health", "сна": "health", "сну": "health",
                "сне": "health"}
# «как со мной общаться / говорить / работать», «правила общения» — тема «Общение»; она сильнее остальных
_COMM_RX = re.compile(r"общени|общат|общаюс|как со мной|как ко мне|как мне (?:писать|отвечать|говорить)|как писать мне")
_COMM_VERB = re.compile(r"разговарив|говорит|писат|отвечат|работат|общат")
_COMM_WITH_ME = re.compile(r"со мной|ко мне|с мной")
_HOME_RX = re.compile(r"где\s+(?:я\s+|она\s+|он\s+)?жив|с\s+кем\s+жив|снять\s+жиль")
# разделы по словам вопроса: «тема.раздел» (коды из memory_sections)
_SECTION_STEMS: Tuple[Tuple[Tuple[str, ...], Tuple[str, ...]], ...] = (
    (("лекарств", "таблетк", "препарат"), ("health.medication",)),
    (("диагноз", "болезн", "состояни"), ("health.conditions",)),
    (("врач", "доктор", "психиатр", "терапевт"), ("health.doctors",)),
    (("сплю", "спать", "бессонн"), ("health.sleep",)),
    (("аллерг",), ("food.allergies", "health.allergies")),
    (("навык", "умею", "умеет", "опыт"), ("work.skills",)),
    (("планир", "планы"), ("work.plans",)),
)
_WHO_RX = re.compile(r"\bкто\s+так(?:ой|ая|ое|ие)\b|\bкто\s+(?:это|он|она)\b")
_GIFT_STEMS = ("подар", "порадова")
_COOK_STEMS = ("приготов", "накорм", "угости")


@dataclass(frozen=True)
class TopicHint:
    topics: Tuple[str, ...] = ()       # коды тем владельца; у человека и кота переводятся в их разделы при чтении
    sections: Tuple[str, ...] = ()     # «тема.раздел», если вопрос назвал раздел
    who: bool = False                  # «кто такой X»
    gift: bool = False                 # «что подарить X»
    cook: bool = False                 # «что приготовить X»

    def __bool__(self) -> bool:
        return bool(self.topics or self.sections or self.who or self.gift or self.cook)


def _topic_word(w: str) -> bool:
    if w in _TOPIC_EXACT:
        return True
    return any(w.startswith(s) for stems in TOPIC_STEMS.values() for s in stems) or w.startswith(_GIFT_STEMS + _COOK_STEMS)


def detect_topic(query: str, words: Sequence[str]) -> TopicHint:
    """Тема вопроса по словарю, без модели. Нет ни одного слова — пустая подсказка (поиск идёт как раньше)."""
    t = " ".join(words)
    who = bool(_WHO_RX.search(t))
    gift = any(w.startswith(_GIFT_STEMS) for w in words)
    cook = any(w.startswith(_COOK_STEMS) for w in words)
    if _COMM_RX.search(t) or (_COMM_VERB.search(t) and _COMM_WITH_ME.search(t)):
        return TopicHint(topics=("communication",), who=who)
    topics: List[str] = []
    for w in words:
        code = _TOPIC_EXACT.get(w)
        if code is None:
            code = next((c for c, stems in TOPIC_STEMS.items() if any(w.startswith(s) for s in stems)), None)
        if code and code not in topics:
            topics.append(code)
        if w.startswith("аллерг"):                       # аллергия — и в Еде, и в Здоровье
            for c in ("food", "health"):
                if c not in topics:
                    topics.append(c)
    if _HOME_RX.search(t) and "home" not in topics:
        topics.append("home")
    sections: List[str] = []
    for stems, sec in _SECTION_STEMS:
        if any(w.startswith(stems) for w in words):
            sections.extend(x for x in sec if x not in sections)
    if _HOME_RX.search(t):
        sections.append("home.with_whom" if re.search(r"с\s+кем", t) else "home.where")
    if sections:                                         # раздел назван прямо: его темы важнее случайных слов («лекарства я пью»)
        topics = list(dict.fromkeys(x.split(".")[0] for x in sections))
    return TopicHint(topics=tuple(topics), sections=tuple(sections), who=who, gift=gift, cook=cook)



@dataclass
class Plan:
    subject: str                       # self | person | cat | ambiguous | unknown_person | unclear
    people: List[Dict] = field(default_factory=list)   # резолвнутые люди (dict из prepo.resolve)
    cats: List[Dict] = field(default_factory=list)     # резолвнутые коты (dict из pg_cats_repo.resolve_cat)
    unknown_name: str = ""             # для unknown_person
    types: Tuple[str, ...] = ()        # () = тип не распознан
    intent: str = "facts"              # facts | birthday
    negated: bool = False
    residual: List[str] = field(default_factory=list)  # значимые слова, не объяснённые разбором
    hint: TopicHint = field(default_factory=TopicHint)  # тема вопроса (пусто, если слов темы нет)

    @property
    def structured(self) -> bool:
        """Субъект и (тип ИЛИ ДР) ясны — можно идти прямым запросом без гибрида. У кота ДР не хранится:
        для него структура — только тип факта."""
        if not self.people:
            return self.subject in ("cat", "ambiguous") and bool(self.types)
        return self.subject in ("person", "ambiguous") and bool(self.types or self.intent == "birthday")


def tokens(text: str) -> List[str]:
    t = (text or "").lower().replace("ё", "е")
    return [w.strip("-_") for w in _WORD.findall(t) if w.strip("-_")]


def _has(stems: Sequence[str], words: Sequence[str]) -> bool:
    for w in words:
        for s in stems:
            if (w == s) if s in _EXACT else w.startswith(s):
                return True
    return False


def _negated(w: Sequence[str], i: int) -> bool:
    return any(x in _NEG for x in w[max(0, i - _NEG_WINDOW):i])


def signals(words: Sequence[str]) -> Tuple[bool, bool, bool, bool]:
    """(отрицание_в_тексте, dislikes, likes, important) по лексикону — для запроса И для текста факта.

    dislikes — «не любит / не нравится / не ест / не пьёт / не переносит», «ненавидит / бесит / раздражает»,
    «терпеть не может»; likes — «любит / обожает / нравится / фанат» БЕЗ отрицания перед глаголом;
    important — только здоровье/запрет/«важно» (аллергия, нельзя, противопоказано, диагноз, здоровье)."""
    w = [x.replace("ё", "е") for x in words]
    neg_any = any(x in _NEG for x in w)
    dis = likes = False
    for i, x in enumerate(w):
        if _has(_HATE_STEM, [x]):
            dis = True
        elif x.startswith("терпет") and any(y in _NEG for y in w[i + 1:i + 3]):
            dis = True
        elif _has(_LIKE_STEM + _EAT_STEM, [x]):
            if _negated(w, i):
                dis = True
            elif _has(_LIKE_STEM, [x]):
                likes = True               # «ест» без любви/нелюбви — не сигнал
    imp = _has(_IMPORTANT_HARD + _IMPORTANT_SOFT, w)
    return neg_any, dis, likes, imp


def detect_types(words: Sequence[str]) -> Tuple[Tuple[str, ...], bool]:
    """Типы фактов, которые просит вопрос, и есть ли в нём отрицание.
    «не любит / ненавидит / бесит / не нравится / не ест» → ТОЛЬКО dislikes; important — только по
    «аллергия / нельзя / важно / здоровье»; обе группы в одном вопросе → оба типа."""
    neg, dis, likes, imp = signals(words)
    if imp and dis:
        return (IMPORTANT, DISLIKES), neg
    if imp:
        return (IMPORTANT,), neg
    if dis:
        return (DISLIKES,), neg
    if likes:
        return (LIKES,), neg
    return (), neg


def fact_type_from_text(text: str) -> Optional[str]:
    """Тип факта ПО ТЕКСТУ, детерминированно (без LLM). None — лексикон не сработал или факт двусмыслен
    («любит чай, но не любит кофе»): тогда тип не трогаем. Приоритет как у guess_fact_type:
    important > dislikes > likes; «не любит X» никогда не likes."""
    _neg, dis, likes, imp = signals(tokens(text))
    if imp:
        return IMPORTANT
    if dis and likes:
        return None
    if dis:
        return DISLIKES
    if likes:
        return LIKES
    return None


def _is_self(words: Sequence[str]) -> bool:
    if any(w in _SELF_WORDS for w in words):
        return True
    ws = list(words)
    # «что не ем» / «не люблю»: отрицание + глагол 1-го лица
    return any(w in _SELF_VERBS for w in ws) and any(x in _NEG for x in ws)


def _known(w: str) -> bool:
    """Слово самого вопроса: вопросительное, глагол, тип факта, слово темы. Не имя и не предмет вопроса."""
    return (w in _QUERY_WORDS or w in _SELF_WORDS or w in _NEG
            or _has(_LIKE_STEM + _EAT_STEM + _HATE_STEM + _IMPORTANT_HARD + _IMPORTANT_SOFT, [w])
            or w in _SELF_VERBS or len(w) < 2 or _topic_word(w))


# глаголы и предлоги пересказа вопроса: «что говорили про переезд ради работы» — предмет тут не они
_ASK_FILLER = {"говорили", "говорил", "говорила", "говорю", "говорит", "обсуждали", "обсуждали", "писали", "писал", "писала",
               "ради", "насчет", "насчёт", "поводу", "касательно", "рассказывала", "рассказывал", "упоминала", "упоминал",
               "лучше", "хуже", "живу", "живет", "живёт", "живешь", "живёшь", "жить", "посоветовать", "подсказать", "сказать",
               "рассказать", "помнишь", "знаешь", "делать", "сделать", "нужен", "нужна", "нужно", "надо", "хочется"}


def subject_words(words: Sequence[str], hint: "TopicHint") -> List[str]:
    """О чём вопрос, кроме слов темы (#477): «переезд в Европу» → [«европу»], «придумай ужин» → []. Слова темы («переезд», «ужин»,
    «общаться»), вопросительные слова и глаголы вопроса предмета не несут: по ним полка уже прочитана."""
    comm = "communication" in hint.topics
    out: List[str] = []
    for w in words:
        if _known(w) or w in _ASK_FILLER or (comm and (_COMM_RX.search(w) or _COMM_VERB.search(w) or _COMM_WITH_ME.search(w))):
            continue
        if w not in out:
            out.append(w)
    return out


def parse(
    query: str,
    resolve: Callable[[List[str]], List[Dict]],
    name_in_facts: Optional[Callable[[str], bool]] = None,
    resolve_cats: Optional[Callable[[List[str]], List[Dict]]] = None,
) -> Plan:
    words = tokens(query)
    if not words:
        return Plan(subject="unclear")
    types, neg = detect_types(words)
    intent = "birthday" if _BIRTHDAY.search(query or "") else "facts"
    if intent == "birthday":
        types = ()

    # кандидаты в имена: всё, что не слово вопроса / глагол / тип
    cand = [w for w in words if not _known(w)]
    hint = detect_topic(query, words)

    people: List[Dict] = resolve(cand) if cand else []
    cats: List[Dict] = resolve_cats(cand) if (cand and resolve_cats) else []
    self_marked = _is_self(words)

    if (people or cats) and self_marked:
        # «что я люблю из того, что любит X» — смешанный субъект: не гадаем
        return Plan(subject="unclear", people=people, cats=cats, types=types, intent=intent, negated=neg,
                    residual=cand, hint=hint)
    if people or cats:
        # слова, не объяснённые резолвом (остаток) — информация для логов.
        # Один человек → person, один кот → cat; тёзки, кот и человек с одним именем → ambiguous (не выбираем).
        n = len(people) + len(cats)
        subject = "ambiguous" if n > 1 else ("person" if people else "cat")
        return Plan(subject=subject, people=people, cats=cats, types=types,
                    intent=intent, negated=neg, residual=[], hint=hint)
    if self_marked:
        return Plan(subject="self", types=types, intent=intent, negated=neg, residual=cand, hint=hint)

    # имя без совпадений: только при ЯКОРЕ («про X», «что любит X», «у X ...») и если слова нет в фактах
    if len(cand) == 1 and (types or intent == "birthday" or hint):
        name = cand[0]
        if _anchored(words, name) and not (name_in_facts and name_in_facts(name)):
            return Plan(subject="unknown_person", unknown_name=name, types=types, intent=intent,
                        negated=neg, residual=[], hint=hint)
    return Plan(subject="unclear", types=types, intent=intent, negated=neg, residual=cand, hint=hint)


def _anchored(words: Sequence[str], name: str) -> bool:
    """Слово стоит там, где ожидается субъект: после предлога («про X», «у X») либо как последнее /
    единственное значимое слово в «что (не) VERB X» и «что X (не) VERB»."""
    i = words.index(name)
    if i > 0 and words[i - 1] in _ANCHOR_BEFORE:
        return True
    rest = [w for w in words if w != name]
    return len(rest) >= 1 and (i == len(words) - 1 or i == 1)
