"""core/memory_mcp_scope.py — какие факты Памяти видны MCP-серверу (ADR-0048).

Одно место, где решается «открыта тема или нет». Результат — SQL-условие, которое `core/memory_search` подмешивает в КАЖДЫЙ
запрос (FTS, вектор, прямой по человеку/коту, слово-в-фактах) ДО отбора top-k; ничего не фильтруется после выдачи.

Темы (названия — из `core.memory.CATEGORIES`, без эмодзи):
  • открыты для любого факта: Люди, Предпочтения, Работа, Быт, Паттерн, Инсайт, Коты (в том числе здоровье кота);
  • открыты ТОЛЬКО про владельца: Здоровье, СДВГ;
  • всё остальное, пустая и неизвестная категория, служебные ключи — закрыто.
Список токена может только СУЗИТЬ встроенный (`MCP_MEMORY_READ_TOPICS`), расширить — нет.

Чей факт: по данным, а не по тексту. «Мой» = person_id указывает на карточку «Я» И (если речь о здоровье/СДВГ) в факте не
назван кто-то ещё, ИЛИ (нет person_id, нет cat_id, пустой related_to, категория не «Люди» и никто ещё не назван). «Назван кто-то
ещё» = имя/алиас другого человека владельца или слово родства/связи (мама, подруга, бывший, сосед, клиент, с падежами). Факт
на моей карточке про чужую болезнь («переживаю из-за болезни подруги») поэтому закрыт; мой факт о здоровье без других людей
виден; факты о котах не трогаются. Здоровье других людей закрыто в любой категории: у факта, который не доказанно «мой» (и не
про кота), не должно быть слов про здоровье, психику, СДВГ. Практика — закрытая тема: факт не-«моего» с её словами (таро, расклад,
ритуал рядом с «клиент» и т. п.) закрыт, даже если лежит в открытой категории; рабочий клиент без слов практики остаётся.
Сомнение — скрыть.
"""
from __future__ import annotations

import re
from functools import lru_cache
from dataclasses import dataclass
from typing import Dict, FrozenSet, Optional, Sequence, Tuple

from core.memory_subjects import SYSTEM_KEY_PREFIXES, _PRACTICE_STRICT, _PSYCH, _RULES

# Служебные ключи, которые Mini App тоже не показывает как факты (routes/memory.py берёт константу отсюда).
EXCLUDED_KEY_PREFIXES: Tuple[str, ...] = ("tz_", "city_", "impulse_windfall_", "цель_")

OPEN_ANY_NAMES: Tuple[str, ...] = ("Люди", "Предпочтения", "Работа", "Быт", "Паттерн", "Инсайт", "Коты")
OPEN_SELF_ONLY_NAMES: Tuple[str, ...] = ("Здоровье", "СДВГ")
PEOPLE_CATEGORY = "👥 Люди"


def _plain(name: str) -> str:
    """«🏥 Здоровье» → «здоровье»: только буквы и цифры, нижний регистр."""
    return re.sub(r"[^\w]+", "", name or "", flags=re.U).lower()


@lru_cache(maxsize=1)
def _full_by_plain() -> Dict[str, str]:
    """Полные названия из core.memory.CATEGORIES (импорт отложен: core.memory тянет core.memory_search, а тот — этот модуль)."""
    from core.memory import CATEGORIES
    return {_plain(c): c for c in CATEGORIES}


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

# Слова родства и связи (с падежами): в факте есть ещё кто-то, кроме владельца. Целые слова, без «друг…» как приставки:
# «другой», «другое» сюда не входят.
KINSHIP_RX_PG = (r"\y(мам[аыеу]|мамой|мамин\w*|мать|матер[иь]\w*|отец|отц[аеу]|отцом|отцов\w*|пап[аыеу]|папой|папин\w*|"
                 r"брат|брата|брату|братом|брате|братья|братьев|братьям|братьями|сестр[аыеу]|сестрой|сестёр|сестер|"
                 r"сын|сына|сыну|сыном|сыновь\w*|доч[ьи]|дочер\w*|дочк\w*|муж|мужа|мужу|мужем|муже|жен[аыуе]|женой|"
                 r"супруг\w*|бабушк\w*|дедушк\w*|дед|деда|деду|дедом|тёт\w*|тет[яеюи]\w*|дяд\w*|племянн\w*|подруг\w*|"
                 r"друг|друга|другу|другом|друге|друзья|друзей|друзьям|друзьями|друзьях|бывш\w*|сосед\w*|коллег\w*|"
                 r"начальни\w*|парн\w*|девушк\w*|ребён\w*|ребен\w*|дети|детей|детям|родител\w*|свекр\w*|тёщ\w*|тещ\w*|"
                 r"зят\w*|невестк\w*|знаком\w*|приятел\w*|клиент\w*)\y")

# Практика (тема закрыта): слова эзотерики из разметки фактов + «клиент» рядом со словом практики. Рабочий клиент без
# слов практики сюда не попадает.
_PRACTICE_CTX = r"(?:ритуал\w*|сеанс\w*|сессии|практик\w*|консультац\w*|гадани\w*)"
PRACTICE_RX_PG = _pg(_PRACTICE_STRICT.pattern + r"|клиент\w*.{0,60}" + _PRACTICE_CTX + r"|" + _PRACTICE_CTX + r".{0,60}клиент\w*")


# Имя или алиас другого человека владельца в тексте факта. Граница слова + корень + падежное окончание + граница слова: корень
# имени не совпадёт ни с серединой, ни с началом обычного слова. Правило одно для фактов с person_id и без него. Каждое слово
# имени/алиаса (имя, фамилия) не короче трёх букв; «ё» приравнена к «е» с обеих сторон; всё, кроме букв и цифр, из слова убрано.
#   на -а/-я  : корень = слово без последней буквы (у «Ира» это «ир», так что «Иры», «Ире», «Иру», «Ирой» находятся), окончания
#               падежей; притяжательные «Машина», «Машин» не берём: совпадают с обычными словами, рядом стоит слово родства;
#   на -й/-ь  : корень без последней буквы, окончания «й ь я ю е ем»;
#   на согласную и прочее: слово целиком, окончания «а у ом ем е ы ов…» необязательны (само слово тоже совпадает).
NAME_MATCH_SQL = r"""EXISTS (
            SELECT 1 FROM people o
            CROSS JOIN LATERAL unnest(array_append(o.aliases, o.name)) AS nm
            CROSS JOIN LATERAL regexp_split_to_table(translate(lower(nm), 'ё', 'е'), '\s+') AS w0
            CROSS JOIN LATERAL (SELECT regexp_replace(w0, '[^а-яa-z0-9]', '', 'g') AS w) AS cw
            WHERE o.user_id = :mc_uid AND NOT o.is_self AND o.status <> 'rejected' AND length(cw.w) >= 3
              AND translate(lower(memories.fact_text), 'ё', 'е') ~ (
                    '\y' || CASE
                      WHEN cw.w ~ '[ая]$' THEN left(cw.w, length(cw.w) - 1)
                           || '(а|я|ы|и|е|у|ю|ой|ей|ою|ею)'
                      WHEN cw.w ~ '[йь]$' THEN left(cw.w, length(cw.w) - 1) || '(й|ь|я|ю|е|ем)'
                      ELSE cw.w || '(а|у|ом|ем|е|ы|ов|ова|ову|овой|ове)?'
                    END || '\y'))"""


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
        return sorted(_full_by_plain()[_plain(n)] for n in names if _plain(n) in _full_by_plain())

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

    def match_category(self, raw: str) -> Optional[str]:
        """Имя категории от клиента («Здоровье», «🏥 Здоровье») → полное имя, если она в открытом списке; иначе None
        (закрытая, неизвестная или пустая). Для записи (ADR-0049): категорию из своих слов клиента не заводим."""
        full = _full_by_plain().get(_plain(raw)) if _plain(raw) else None
        return full if full in self.open_categories else None

    # ── SQL ───────────────────────────────────────────────────────────────────
    def sql(self, params: dict, user_id: str) -> str:
        """Условие для запроса по `memories` (таблица без алиаса). Добавляет параметры mc_*; `uid` — владелец."""
        params["mc_open"] = self.open_categories
        params["mc_any"] = self.any_categories
        params["mc_self"] = self.self_categories
        params["mc_keys"] = _KEY_LIKES
        params["mc_sens"] = SENSITIVE_RX_PG
        params["mc_kin"] = KINSHIP_RX_PG
        params["mc_prac"] = PRACTICE_RX_PG
        params["mc_uid"] = user_id or "\0"        # без владельца условие ничего не пропускает
        params["mc_people"] = PEOPLE_CATEGORY
        txt = "lower(memories.fact_text)"
        # В факте назван кто-то ещё: другой человек владельца по имени/алиасу ИЛИ слово родства/связи.
        others = f"""({txt} ~ :mc_kin OR {NAME_MATCH_SQL})"""
        # Про здоровье: категория здоровья/СДВГ или слова здоровья, психики, СДВГ.
        sens = f"(memories.category = ANY(CAST(:mc_self AS text[])) OR {txt} ~ :mc_sens)"
        mine = f"""(
            (memories.person_id IN (SELECT s.id FROM people s WHERE s.is_self AND s.user_id = :mc_uid)
             AND (memories.cat_id IS NOT NULL OR NOT ({sens} AND {others})))
            OR (memories.person_id IS NULL AND memories.cat_id IS NULL
                AND COALESCE(memories.related_to, '') = ''
                AND memories.category <> :mc_people
                AND NOT {others})
        )"""
        return f"""
        AND memories.category = ANY(CAST(:mc_open AS text[]))
        AND NOT (COALESCE(memories.key_name, '') LIKE ANY(CAST(:mc_keys AS text[])))
        AND ( {mine}
              OR ( memories.category = ANY(CAST(:mc_any AS text[]))
                   AND ( memories.cat_id IS NOT NULL
                         OR ({txt} !~ :mc_sens AND {txt} !~ :mc_prac) ) ) )
        AND ( memories.category <> ALL(CAST(:mc_self AS text[])) OR {mine} )
        """


def exc_name(e: BaseException, quiet: bool) -> str:
    """Для логов: при запросе MCP — только тип ошибки (текст SQLAlchemy-ошибки несёт параметры, то есть слова запроса)."""
    return type(e).__name__ if quiet else str(e)
