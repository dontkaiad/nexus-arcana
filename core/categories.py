"""core/categories.py — один источник категорий задач, списков и денег (#539).

У категории есть ключ (не меняется), название на экране и список доменов, где она предлагается. В базе:
задачи хранят название без эмодзи (справочник `task_category`), списки и финансы — как раньше, «эмодзи слово»
(на финансовых значениях держатся отчёты и лимиты). Старые написания понимаются: эмодзи, регистр и ё/е не важны.
"""
from __future__ import annotations

import logging
import re
from collections import Counter
from dataclasses import dataclass
from typing import Iterable, Optional

logger = logging.getLogger("core.categories")

TASKS, LISTS, FINANCE = "tasks", "lists", "finance"
#: не раздел списка, а адрес: такая вещь уходит в Ателье (core/atelier/care_list.py)
ATELIER = "atelier"


@dataclass(frozen=True)
class Category:
    key: str
    name: str                          # название на экране
    emoji: str                         # часть старого хранимого значения в списках и финансах
    domains: frozenset
    data_name: str = ""                # слово в хранимом значении, если оно не совпадает с названием
    aliases: tuple = ()                # прежние названия
    task_aliases: tuple = ()           # категории, которые влились в эту только для задач
    hint: str = ""                     # подсказка классификатору задач

    @property
    def stored(self) -> str:
        """Значение, которое лежит в списках и финансах."""
        return f"{self.emoji} {self.data_name or self.name}"


def _c(key, name, emoji, domains, **kw) -> Category:
    return Category(key, name, emoji, frozenset(domains), **kw)


_ALL = (TASKS, LISTS, FINANCE)

#: порядок важен: в нём категории видит модель и выбирает владелец (для задач порядок свой, `TASK_ORDER`)
CATEGORIES: tuple = (
    _c("cats", "Коты", "🐾", _ALL, hint="корм, наполнитель, лоток, ветеринар"),
    _c("food", "Продукты", "🍜", (LISTS, FINANCE)),
    _c("home", "Дом", "🏠", _ALL, data_name="Жильё", task_aliases=("Продукты",),
       hint="уборка, стирка, ремонт, аренда, ЖКУ, продукты и бытовое домой, зарядить или настроить технику"),
    _c("cafe", "Кафе/Доставка", "🍱", (FINANCE,)),
    _c("transport", "Транспорт", "🚕", (FINANCE,)),
    _c("health", "Здоровье", "🏥", _ALL,
       hint="любой врач (терапевт, стоматолог, дерматолог, гинеколог и другие), клиника, диагностика, анализы, лекарства"),
    _c("beauty", "Бьюти", "💅", (FINANCE,)),
    _c("care", "Уход", "🧴", (ATELIER,)),
    _c("clothes", "Гардероб", "👗", (LISTS, FINANCE)),
    _c("atelier", "Ателье", "👗", (TASKS,), task_aliases=("Бьюти", "Гардероб"),
       hint="маникюр, волосы, стрижка, маски, кремы, салон, одежда и обувь, пошив, химчистка"),
    _c("subscriptions", "Подписки", "💻", (LISTS, FINANCE)),
    _c("tech", "Техника", "💻", (LISTS,)),
    _c("hobby", "Хобби и учёба", "📚", _ALL, data_name="Хобби/Учеба"),
    _c("habits", "Привычки", "🚬", (LISTS, FINANCE)),
    _c("work", "Работа", "💼", (TASKS,), hint="дела по найму и заказчикам, созвоны по работе, собеседования, резюме"),
    # her own, not the job
    _c("dev", "Проекты", "🤖", (TASKS,), aliases=("Разработка", "Боты"), hint="только свои проекты: код, баги, фичи, дизайн, идеи для них"),
    _c("brand", "Личный бренд", "📣", (TASKS,), hint="посты, тгк, соцсети"),
    _c("documents", "Документы и деньги", "📄", (TASKS,), task_aliases=("Подписки", "Зарплата"),
       hint="паспорт, справки, нотариус, госуслуги, платежи, долги, банк, налоги, отмена подписки"),
    _c("people", "Люди", "👥", (TASKS,), hint="позвонить, написать, встретиться"),
    _c("road", "Дорога и доставки", "🚕", (TASKS,), task_aliases=("Транспорт", "Кафе/Доставка"),
       hint="такси, билеты, поездки, посылки, доставка, забрать заказ"),
    _c("salary", "Зарплата", "💰", (FINANCE,)),
    _c("supplies", "Расходники", "🕯️", (LISTS, FINANCE)),
    _c("herbs", "Травы/Масла", "🌿", (LISTS,)),
    _c("cards", "Карты/Колоды", "🃏", (LISTS,)),
    _c("barter", "Бартер", "🔄", (LISTS,)),
    _c("other", "Прочее", "💳", _ALL),
)

#: список категорий дел, в этом порядке (#539)
TASK_ORDER: tuple = ("home", "cats", "atelier", "health", "work", "dev", "brand", "documents", "people", "road",
                     "hobby", "other")
#: одна на каждую часть жизни: стоят в карточке дела сразу и всегда на своих местах, остальные под «Ещё»
TASK_FRONT: tuple = ("work", "dev", "home", "health", "people")

_BY_KEY = {c.key: c for c in CATEGORIES}


def fold(raw: str) -> str:
    """Сравнимая форма: без эмодзи в начале, в нижнем регистре, ё как е."""
    s = re.sub(r"^[^\w]+", "", (raw or "").strip(), flags=re.UNICODE)
    return s.replace("️", "").strip().lower().replace("ё", "е")


_BY_WORD = {fold(w): c for c in CATEGORIES for w in (c.name, c.data_name, *c.aliases) if w}
#: то же для задач: влившиеся категории («Бьюти» → «Ателье») в списках и деньгах остаются сами собой
_BY_TASK_WORD = {fold(w): c for c in CATEGORIES if TASKS in c.domains
                 for w in (c.name, c.data_name, *c.aliases, *c.task_aliases) if w}


def get(key: str) -> Category:
    return _BY_KEY[key]


#: косметика, гигиена, волосы: разбор покупок и инвентаря отвечает этим значением
CARE = get("care").stored


def find(raw: str, domain: Optional[str] = None) -> Optional[Category]:
    """Категория по любому написанию. С `domain` — только та, что в этом домене предлагается."""
    if domain == TASKS:
        return _BY_TASK_WORD.get(fold(raw))
    cat = _BY_WORD.get(fold(raw))
    return cat if cat and (domain is None or domain in cat.domains) else None


def label(raw: str) -> str:
    """Название для экрана по любому хранимому значению; незнакомое — как есть, без эмодзи."""
    cat = find(raw)
    return cat.name if cat else re.sub(r"^[^\w]+", "", (raw or "").strip(), flags=re.UNICODE).strip()


def of(domain: str) -> list:
    if domain == TASKS:
        return [_BY_KEY[k] for k in TASK_ORDER]
    return [c for c in CATEGORIES if domain in c.domains]


def task_names() -> list:
    return [c.name for c in of(TASKS)]


def is_care(raw: Optional[str]) -> bool:
    """Вещь для Ателье, а не для списков. «Бьюти» в списках больше нет, но её помнят старые записи и открытые экраны."""
    return find(raw or "") in (get("care"), get("beauty"))


def list_values(*, care: bool = False) -> list:
    """Разделы списков; с `care` ещё и «Уход» — для того, кто разбирает слова и должен отличить косметику."""
    return [c.stored for c in CATEGORIES if LISTS in c.domains or (care and c.key == "care")]


def match_code(codes: Iterable[str], raw: str) -> Optional[str]:
    """Код справочника задач, означающий ту же категорию, что и `raw` (и со старым написанием, и с новым)."""
    codes = list(codes)
    if raw in codes:
        return raw
    wanted = fold(raw)
    for code in codes:
        if fold(code) == wanted:
            return code
    cat = find(raw, TASKS)
    if cat:
        for code in codes:
            if find(code, TASKS) is cat:
                return code
    return None


#: статьи денег, которые не категории: доходы, «Импульсивные», «Практика» и счётчики бюджета
MONEY_ONLY: tuple = ("🎲 Импульсивные", "🔮 Практика", "💼 Фриланс", "🎁 Подарок", "💵 Возврат/кэшбэк", "💱 Продажа",
                     "📦 Разовые", "🔒 Фикс")


def _one_letter_apart(a: str, b: str) -> bool:
    """Одна замена, вставка или пропуск."""
    if a == b or abs(len(a) - len(b)) > 1:
        return False
    short, long = sorted((a, b), key=len)
    i = next((n for n, ch in enumerate(short) if ch != long[n]), len(short))
    return short[i + (len(short) == len(long)):] == long[i + 1:]


def resolve(raw: str, domain: str) -> Optional[str]:
    """Значение для записи в списки или деньги: точное, потом ё/е и прежние названия, потом опечатка в одну букву.
    None — такой категории нет."""
    values = {c.stored: c for c in of(domain)}
    words = {fold(w): c.stored for c in values.values() for w in (c.name, c.data_name, *c.aliases) if w}
    if domain == FINANCE:
        values.update(dict.fromkeys(MONEY_ONLY))
        words.update({fold(v): v for v in MONEY_ONLY})
    if raw in values:
        return raw
    word = fold(raw)
    if word in words:
        return words[word]
    close = {stored for known, stored in words.items() if min(len(word), len(known)) >= 4 and _one_letter_apart(word, known)}
    return close.pop() if len(close) == 1 else None


def checked(raw: str, domain: str) -> str:
    """То, что можно записать: категория из справочника, иначе «Прочее» и счётчик. Пустое остаётся пустым."""
    if not (raw or "").strip():
        return ""
    found = resolve(raw, domain)
    if found:
        return found
    count_unknown(domain)
    return get("other").stored


# ── Канцелярия и рукоделие ────────────────────────────────────────────────────

_CRAFT_RE = re.compile(r"(?<![а-я])(?:дырокол|степлер|ручк(?:а|и|у)|ручек|блокнот|тетрад|карандаш|фломастер|"
                       r"игл(?:а|ы|у)|игол|нитк|нитки|ниток|пряж|спиц(?:а|ы))", re.IGNORECASE)


def is_craft(name: str) -> bool:
    """Канцелярия и рукоделие → «Хобби/Учеба». Только подсказка там, где категории нет или она «Прочее»."""
    return bool(_CRAFT_RE.search((name or "").replace("ё", "е")))


#: сколько раз в этом процессе пришла незнакомая категория, по доменам
unknown: Counter = Counter()


def count_unknown(domain: str) -> None:
    """Незнакомую категорию не подменяем молча: счётчик и строка в журнале. Без самого значения — это ввод владельца."""
    unknown[domain] += 1
    logger.warning("unknown category in %s, %d since start", domain, unknown[domain])


# ── Привычки ──────────────────────────────────────────────────────────────────

#: то, что копится в «Привычках» (свой лимит): сладкие напитки, энергетики, табак, алкоголь
HABIT_WORDS: tuple = (
    "энергетик", "энергос", "энерги", "adrenaline", "адреналин", "red bull", "redbull", "ред булл", "редбулл", "burn",
    "кола", "cola", "pepsi", "пепси",
    "сигареты", "сиги", "сигетки", "чапман", "chapman", "lost mary", "электронка", "одноразка", "табак", "стики", "kent", "кент", "снюс", "вейп",
    "пиво", "вино", "алкоголь",
)


#: там, где общее правило окончаний ошибается («кол» — не «кола»)
_HABIT_FORMS = {"кола": r"кол(?:а|ы|у|ой)", "сигареты": r"сигарет(?:а|ы|у|ой|ами)?", "ред булл": r"ред[ -]булл",
                "red bull": r"red[ -]bull",
                "lost mary": r"lost[ -]?mary", "электронка": r"электронк(?:а|и|у|ой)", "одноразка": r"одноразк(?:а|и|у|ой)"}


def _habit_pattern(word: str) -> str:
    if word in _HABIT_FORMS:
        return _HABIT_FORMS[word]
    if re.search(r"[а-я]", word) and word not in ("энерги", "сиги", "стики", "вино"):
        return re.escape(word) + r"(?:а|и|у|ом|ов|ами|ы)?"
    return re.escape(word)


#: выражения с теми же словами, которые привычками не являются
_NOT_HABIT_RE = re.compile(r"(?:крабов|сырн|мясн|рыбн|хлебн|кошач|собач)\w* стик\w*|стик\w* (?:для )?(?:кот|кош|собак|животн)\w*|"
                           r"цып(?:ленок|ленка|лята|лят) табака", re.IGNORECASE)
#: дефис перед словом не мешает («кока-кола», «coca-cola»)
_HABIT_RE = re.compile(r"(?<!\w)(?:" + "|".join(_habit_pattern(w) for w in HABIT_WORDS) + r")(?![\w-])",
                       re.IGNORECASE)


def habit_words_text() -> str:
    """Список для промптов: финансы, покупки и разбор фото называют одно и то же."""
    return ", ".join(HABIT_WORDS)


def is_habit(name: str) -> bool:
    return bool(_HABIT_RE.search(_NOT_HABIT_RE.sub(" ", (name or "").replace("ё", "е"))))
