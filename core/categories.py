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


@dataclass(frozen=True)
class Category:
    key: str
    name: str                          # название на экране
    emoji: str                         # часть старого хранимого значения в списках и финансах
    domains: frozenset
    data_name: str = ""                # слово в хранимом значении, если оно не совпадает с названием
    aliases: tuple = ()                # прежние названия
    hint: str = ""                     # подсказка классификатору задач

    @property
    def stored(self) -> str:
        """Значение, которое лежит в списках и финансах."""
        return f"{self.emoji} {self.data_name or self.name}"


def _c(key, name, emoji, domains, **kw) -> Category:
    return Category(key, name, emoji, frozenset(domains), **kw)


_ALL = (TASKS, LISTS, FINANCE)

#: порядок важен: в нём категории видит модель и выбирает владелец
CATEGORIES: tuple = (
    _c("cats", "Коты", "🐾", _ALL, hint="корм, наполнитель, лоток, ветеринар"),
    _c("food", "Продукты", "🍜", _ALL, hint="еда и напитки домой"),
    _c("home", "Дом", "🏠", _ALL, data_name="Жильё", hint="уборка, стирка, ремонт, аренда, ЖКУ, бытовое"),
    _c("cafe", "Кафе/Доставка", "🍱", (TASKS, FINANCE)),
    _c("transport", "Транспорт", "🚕", (TASKS, FINANCE)),
    _c("health", "Здоровье", "🏥", _ALL, hint="врач, анализы, лекарства"),
    _c("beauty", "Бьюти", "💅", _ALL, hint="косметика, салон"),
    _c("clothes", "Гардероб", "👗", _ALL, hint="одежда, обувь, их уход"),
    _c("subscriptions", "Подписки", "💻", (LISTS, FINANCE)),
    _c("tech", "Техника", "💻", (TASKS, LISTS), hint="устройства, настройка, зарядить, починить гаджет"),
    _c("hobby", "Хобби/Учеба", "📚", _ALL),
    _c("habits", "Привычки", "🚬", (LISTS, FINANCE)),
    _c("work", "Работа", "💼", (TASKS,), hint="дела по найму и заказчикам, собеседования, резюме"),
    _c("dev", "Разработка", "🤖", (TASKS,), aliases=("Боты",), hint="свои проекты, код, баги, фичи"),
    _c("brand", "Личный бренд", "📣", (TASKS,), hint="посты, тгк, соцсети"),
    _c("documents", "Документы", "📄", (TASKS,), hint="паспорт, справки, нотариус, госуслуги"),
    _c("money", "Дела с деньгами", "🏦", (TASKS,), hint="платежи, долги, банк, налоги, отмена подписки"),
    _c("people", "Встречи и люди", "👥", (TASKS,), aliases=("Люди",), hint="позвонить, написать, встретиться"),
    _c("salary", "Зарплата", "💰", (FINANCE,)),
    _c("supplies", "Расходники", "🕯️", (LISTS, FINANCE)),
    _c("herbs", "Травы/Масла", "🌿", (LISTS,)),
    _c("cards", "Карты/Колоды", "🃏", (LISTS,)),
    _c("barter", "Бартер", "🔄", (LISTS,)),
    _c("other", "Прочее", "💳", _ALL),
)

_BY_KEY = {c.key: c for c in CATEGORIES}


def fold(raw: str) -> str:
    """Сравнимая форма: без эмодзи в начале, в нижнем регистре, ё как е."""
    s = re.sub(r"^[^\w]+", "", (raw or "").strip(), flags=re.UNICODE)
    return s.replace("️", "").strip().lower().replace("ё", "е")


_BY_WORD = {fold(w): c for c in CATEGORIES for w in (c.name, c.data_name, *c.aliases) if w}


def get(key: str) -> Category:
    return _BY_KEY[key]


def find(raw: str) -> Optional[Category]:
    return _BY_WORD.get(fold(raw))


def label(raw: str) -> str:
    """Название для экрана по любому хранимому значению; незнакомое — как есть, без эмодзи."""
    cat = find(raw)
    return cat.name if cat else re.sub(r"^[^\w]+", "", (raw or "").strip(), flags=re.UNICODE).strip()


def of(domain: str) -> list:
    return [c for c in CATEGORIES if domain in c.domains]


def task_names() -> list:
    return [c.name for c in of(TASKS)]


def list_values() -> list:
    return [c.stored for c in of(LISTS)]


def match_code(codes: Iterable[str], raw: str) -> Optional[str]:
    """Код справочника, означающий ту же категорию, что и `raw` (и со старым написанием, и с новым)."""
    codes = list(codes)
    if raw in codes:
        return raw
    cat = find(raw)
    wanted = fold(raw)
    for code in codes:
        if fold(code) == wanted or (cat and find(code) is cat):
            return code
    return None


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
    "сигареты", "сиги", "сигетки", "табак", "стики", "kent", "кент", "снюс", "вейп",
    "пиво", "вино", "алкоголь",
)


#: там, где общее правило окончаний ошибается («кол» — не «кола»)
_HABIT_FORMS = {"кола": r"кол(?:а|ы|у|ой)", "сигареты": r"сигарет(?:а|ы|у|ой|ами)?"}


def _habit_pattern(word: str) -> str:
    if word in _HABIT_FORMS:
        return _HABIT_FORMS[word]
    if re.search(r"[а-я]", word) and word not in ("энерги", "сиги", "стики", "вино"):
        return re.escape(word) + r"(?:а|и|у|ом|ов|ами|ы)?"
    return re.escape(word)


_HABIT_RE = re.compile(r"(?<![\w-])(?:" + "|".join(_habit_pattern(w) for w in HABIT_WORDS) + r")(?![\w-])",
                       re.IGNORECASE)


def habit_words_text() -> str:
    """Список для промптов: финансы, покупки и разбор фото называют одно и то же."""
    return ", ".join(HABIT_WORDS)


def is_habit(name: str) -> bool:
    return bool(_HABIT_RE.search((name or "").replace("ё", "е")))
