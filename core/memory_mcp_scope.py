"""core/memory_mcp_scope.py — какие факты Памяти видны MCP-серверу (ADR-0048).

Одно место, где решается «открыта тема или нет». Результат — SQL-условие, которое `core/memory_search` подмешивает в КАЖДЫЙ
запрос (FTS, вектор, прямой по человеку/коту, слово-в-фактах) ДО отбора top-k; ничего не фильтруется после выдачи.

Темы (названия — из `core.memory.CATEGORIES`, без эмодзи):
  • открыты для любого факта: Люди, Предпочтения, Работа, Быт, Паттерн, Инсайт, Коты (в том числе здоровье кота);
  • открыты ТОЛЬКО про владельца: Здоровье, СДВГ;
  • всё остальное, пустая и неизвестная категория, служебные ключи — закрыто.
Список токена может только СУЗИТЬ встроенный (`MCP_MEMORY_READ_TOPICS`), расширить — нет.

Чей факт: по данным, а не по тексту. «Мой» = person_id указывает на карточку «Я» ИЛИ (нет person_id, нет cat_id, пустой
related_to, категория не «Люди» и в тексте нет имени/алиаса ни одного другого человека владельца). Факт про другого человека
может не иметь person_id — поэтому здоровье/СДВГ без связи, но с related_to или чужим именем в тексте, скрыт. Здоровье других
людей закрыто в любой категории: у факта, который не доказанно «мой» (и не про кота), не должно быть слов про здоровье, психику,
СДВГ. Сомнение — скрыть.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Dict, FrozenSet, Optional, Sequence, Tuple

from core.memory import CATEGORIES
from core.memory_subjects import SYSTEM_KEY_PREFIXES, _PSYCH, _RULES

# Служебные ключи, которые Mini App тоже не показывает как факты (routes/memory.py берёт константу отсюда).
EXCLUDED_KEY_PREFIXES: Tuple[str, ...] = ("tz_", "city_", "impulse_windfall_", "цель_")

OPEN_ANY_NAMES: Tuple[str, ...] = ("Люди", "Предпочтения", "Работа", "Быт", "Паттерн", "Инсайт", "Коты")
OPEN_SELF_ONLY_NAMES: Tuple[str, ...] = ("Здоровье", "СДВГ")
PEOPLE_CATEGORY = "👥 Люди"


def _plain(name: str) -> str:
    """«🏥 Здоровье» → «здоровье»: только буквы и цифры, нижний регистр."""
    return re.sub(r"[^\w]+", "", name or "", flags=re.U).lower()


_FULL_BY_PLAIN: Dict[str, str] = {_plain(c): c for c in CATEGORIES}


def _pg(rx: str) -> str:
    """Python-регэксп → синтаксис PostgreSQL ARE: граница слова `\\b` там `\\y`."""
    return rx.replace(r"\b", r"\y")


# Слова про здоровье, психику и СДВГ: правила разметки из memory_subjects (один источник) + запас на сомнительное.
_RULE = dict(_RULES)
_EXTRA = (r"лечени|симптом|хронич|беремен|обострени|приступ|ремисси|рецепт|анализы|гинеколог|кардиолог|невролог|"
          r"болеет|болен|больн|умер|смерт|онколог|инсульт|инфаркт|травм|перелом|госпитал|скорая|ментал|реабилит|стационар|"
          r"ампутац|инвалид")
SENSITIVE_RX_PY = "|".join([_RULE["🏥 Здоровье"], _RULE["🦋 СДВГ"], _PSYCH.pattern, _EXTRA])
SENSITIVE_RX_PG = _pg(SENSITIVE_RX_PY)

_KEY_LIKES = [re.sub(r"([\\%_])", r"\\\1", p) + "%" for p in EXCLUDED_KEY_PREFIXES + tuple(SYSTEM_KEY_PREFIXES)]


@dataclass(frozen=True)
class TopicScope:
    any_names: FrozenSet[str]          # темы, открытые для любого факта
    self_names: FrozenSet[str]         # темы, открытые только про владельца

    # ── построение ────────────────────────────────────────────────────────────
    @classmethod
    def from_setting(cls, csv: str = "") -> "TopicScope":
        """Пусто → встроенный список целиком. Иначе пересечение: имена вне встроенного списка игнорируются (расширить нельзя);
        непустая настройка без совпадений → ни одной открытой темы."""
        want = {_plain(x) for x in (csv or "").split(",") if x.strip()}
        keep = (lambda n: True) if not want else (lambda n: _plain(n) in want)
        return cls(frozenset(n for n in OPEN_ANY_NAMES if keep(n)),
                   frozenset(n for n in OPEN_SELF_ONLY_NAMES if keep(n)))

    # ── категории ─────────────────────────────────────────────────────────────
    def full(self, names: Sequence[str]) -> list:
        return sorted(_FULL_BY_PLAIN[_plain(n)] for n in names if _plain(n) in _FULL_BY_PLAIN)

    @property
    def any_categories(self) -> list:
        return self.full(self.any_names)

    @property
    def self_categories(self) -> list:
        return self.full(self.self_names)

    @property
    def open_categories(self) -> list:
        return sorted(set(self.any_categories) | set(self.self_categories))

    @property
    def allows_people(self) -> bool:
        return PEOPLE_CATEGORY in self.any_categories

    def category_open(self, category: str) -> bool:
        return (category or "") in self.open_categories

    # ── SQL ───────────────────────────────────────────────────────────────────
    def sql(self, params: dict, user_id: str) -> str:
        """Условие для запроса по `memories` (таблица без алиаса). Добавляет параметры mc_*; `uid` — владелец."""
        params["mc_open"] = self.open_categories
        params["mc_any"] = self.any_categories
        params["mc_self"] = self.self_categories
        params["mc_keys"] = _KEY_LIKES
        params["mc_sens"] = SENSITIVE_RX_PG
        params["mc_uid"] = user_id or "\0"        # без владельца условие ничего не пропускает
        params["mc_people"] = PEOPLE_CATEGORY
        mine = """(
            memories.person_id IN (SELECT s.id FROM people s WHERE s.is_self AND s.user_id = :mc_uid)
            OR (memories.person_id IS NULL AND memories.cat_id IS NULL
                AND COALESCE(memories.related_to, '') = ''
                AND memories.category <> :mc_people
                AND NOT EXISTS (
                    SELECT 1 FROM people o, unnest(array_append(o.aliases, o.name)) AS nm
                    WHERE o.user_id = :mc_uid AND NOT o.is_self AND o.status <> 'rejected'
                      AND length(split_part(nm, ' ', 1)) >= 3
                      AND position(left(lower(split_part(nm, ' ', 1)),
                                        GREATEST(length(split_part(nm, ' ', 1)) - 1, 3))
                                   IN lower(memories.fact_text)) > 0))
        )"""
        return f"""
        AND memories.category = ANY(CAST(:mc_open AS text[]))
        AND NOT (COALESCE(memories.key_name, '') LIKE ANY(CAST(:mc_keys AS text[])))
        AND ( {mine}
              OR ( memories.category = ANY(CAST(:mc_any AS text[]))
                   AND ( memories.cat_id IS NOT NULL OR lower(memories.fact_text) !~ :mc_sens ) ) )
        AND ( memories.category <> ALL(CAST(:mc_self AS text[])) OR {mine} )
        """


def exc_name(e: BaseException, quiet: bool) -> str:
    """Для логов: при запросе MCP — только тип ошибки (текст SQLAlchemy-ошибки несёт параметры, то есть слова запроса)."""
    return type(e).__name__ if quiet else str(e)
