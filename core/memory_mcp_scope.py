"""core/memory_mcp_scope.py — какие факты Памяти видны MCP-серверу (ADR-0048).

Два профиля: `TrustedScope` — токен kai-mcp (решение владелицы, #388: всё про неё, закрыты только служебные ключи и данные
других клиентов Arcana); `TopicScope` — узкий список тем со словарными фильтрами, оставлен для будущих агентов. Ниже описан `TopicScope`.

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

from core.memory_reserved import RESERVED_KEY_PREFIXES, SERVICE_KEY_PREFIXES, like_patterns
from core.memory_subjects import _PRACTICE_STRICT, _PSYCH, _RULES

# Служебные ключи, которые Mini App тоже не показывает как факты (routes/memory.py берёт константу отсюда).
EXCLUDED_KEY_PREFIXES: Tuple[str, ...] = RESERVED_KEY_PREFIXES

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

_KEY_LIKES = like_patterns()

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
_NAME_MATCH = r"""EXISTS (
            SELECT 1 FROM {source}
            CROSS JOIN LATERAL regexp_split_to_table(translate(lower(nm), 'ё', 'е'), '\s+') AS w0
            CROSS JOIN LATERAL (SELECT regexp_replace(w0, '[^а-яa-z0-9]', '', 'g') AS w) AS cw
            WHERE {where} AND length(cw.w) >= 3
              AND translate(lower(memories.fact_text), 'ё', 'е') ~ (
                    '\y' || CASE
                      WHEN cw.w ~ '[ая]$' THEN left(cw.w, length(cw.w) - 1)
                           || '(а|я|ы|и|е|у|ю|ой|ей|ою|ею)'
                      WHEN cw.w ~ '[йь]$' THEN left(cw.w, length(cw.w) - 1) || '(й|ь|я|ю|е|ем)'
                      ELSE cw.w || '(а|у|ом|ем|е|ы|ов|ова|ову|овой|ове)?'
                    END || '\y'))"""


def _name_match(source: str, where: str) -> str:
    """The name rule over any source of names (a FROM clause giving column `nm`). `str.replace`, not `format`: the SQL has braces."""
    return _NAME_MATCH.replace("{source}", source).replace("{where}", where)


NAME_MATCH_SQL = _name_match(
    "people o CROSS JOIN LATERAL unnest(array_append(o.aliases, o.name)) AS nm",
    "o.user_id = :mc_uid AND NOT o.is_self AND o.status <> 'rejected'")

# «Здоровье другого человека на карточке владельца»: ОДИН критерий для чтения (`TopicScope.sql` такое прячет) и для записи
# агентом с about = «я» (`names_others_health` → pending). В факте назван кто-то ещё: другой человек владельца по
# имени/алиасу ИЛИ слово родства/связи; про здоровье: категория здоровья/СДВГ или слова здоровья, психики, СДВГ.
_OTHERS_SQL = f"(lower(memories.fact_text) ~ :mc_kin OR {NAME_MATCH_SQL})"
_HEALTH_SQL = "(memories.category = ANY(CAST(:mc_self AS text[])) OR lower(memories.fact_text) ~ :mc_sens)"
_OTHERS_HEALTH_SQL = f"({_HEALTH_SQL} AND {_OTHERS_SQL})"


def _others_health_params(params: dict, user_id: str, health_categories: list) -> None:
    params["mc_self"] = health_categories
    params["mc_sens"] = SENSITIVE_RX_PG
    params["mc_kin"] = KINSHIP_RX_PG
    params["mc_uid"] = user_id or "\0"            # без владельца условие ничего не пропускает


def names_others_health(user_id: str, *, fact: str, category: str) -> bool:
    """Тот же критерий для строки, которую ещё только пишут (ADR-0049)."""
    import sqlalchemy as sa

    from core.db import get_engine
    params: dict = {"f": fact or "", "c": category or ""}
    _others_health_params(params, user_id, TopicScope.from_setting("").self_categories)
    query = f"""SELECT {_OTHERS_HEALTH_SQL} FROM (SELECT CAST(:f AS text) AS fact_text, CAST(:c AS text) AS category) AS memories"""
    with get_engine().connect() as conn:
        return bool(conn.execute(sa.text(query), params).scalar())


# How things are set up for the owner (#554): for her own agents only, whatever category the fact was filed under.
OWN_AGENTS_ONLY_SQL = ("SELECT 1 FROM memory_sections ts JOIN memory_topics tt ON tt.id = ts.topic_id "
                       "WHERE ts.id = memories.section_id AND tt.code = 'tools'")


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

    @classmethod
    def foreign(cls, opened: str = "") -> "TopicScope":
        """A foreign agent (not the owner's own, #423): by default it sees NOTHING; the owner opens topics on its token (`opened`, CSV of names),
        and only names of the built-in list count. Unlike `from_setting`, an empty value here is «nothing open», not «the whole list»."""
        want = {_plain(x) for x in (opened or "").split(",") if x.strip()}
        if not want:
            return cls(frozenset(), frozenset())
        return cls.from_setting(opened)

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

    trusted = False      # the word filters below apply (see TrustedScope)

    def category_open(self, category: str) -> bool:
        return (category or "") in self.open_categories

    def match_category(self, raw: str) -> Optional[str]:
        """Имя категории от клиента («Здоровье», «🏥 Здоровье») → полное имя, если она в открытом списке; иначе None
        (закрытая, неизвестная или пустая). Для записи (ADR-0049): категорию из своих слов клиента не заводим."""
        full = _full_by_plain().get(_plain(raw)) if _plain(raw) else None
        return full if full in self.open_categories else None

    # ── SQL ───────────────────────────────────────────────────────────────────
    def sql(self, params: dict, user_id: str) -> str:
        """Условие для запроса по `memories` (таблица без алиаса). Добавляет параметры mc_*; `uid` — владелец.
        Факт под замочком владелицы (`locked`, #423) чужому агенту не виден никогда, какая бы тема ни была открыта."""
        _others_health_params(params, user_id, self.self_categories)
        params["mc_open"] = self.open_categories
        params["mc_any"] = self.any_categories
        params["mc_keys"] = _KEY_LIKES
        params["mc_prac"] = PRACTICE_RX_PG
        params["mc_people"] = PEOPLE_CATEGORY
        txt = "lower(memories.fact_text)"
        others = _OTHERS_SQL
        mine = f"""(
            (memories.person_id IN (SELECT s.id FROM people s WHERE s.is_self AND s.user_id = :mc_uid)
             AND (memories.cat_id IS NOT NULL OR NOT {_OTHERS_HEALTH_SQL}))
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
        AND NOT memories.locked
        AND NOT EXISTS ({OWN_AGENTS_ONLY_SQL})
        """


# ── the trusted agent (owner's decision, #388) ──────────────────────────────
# kai-mcp is the owner's own agent and sees everything about her: every category, no word filters. Two things stay closed:
# service rows (zone, city, technical keys) and the data of OTHER clients of Arcana.

TRUSTED_SERVICE_PREFIXES: Tuple[str, ...] = SERVICE_KEY_PREFIXES
_TRUSTED_KEY_LIKES = like_patterns(SERVICE_KEY_PREFIXES)

# A review bucket, not a topic: readable like everything, never a category to write into.
_NOT_WRITABLE = ("❓ Проверить автора",)
_PRACTICE_CATEGORIES = ["🔮 Практика", "🎭 Фигуранты"]
CLIENT_PRACTICE_RX_PG = _pg(_PRACTICE_STRICT.pattern + r"|" + _PRACTICE_CTX)

_NOT_SELF_CLIENT = "ct.code IS DISTINCT FROM 'self'"
_CLIENT_NAME_SQL = _name_match(
    "clients o LEFT JOIN client_type ct ON ct.id = o.type_id LEFT JOIN people lp ON lp.id = o.person_id "
    "CROSS JOIN LATERAL unnest(array_append(COALESCE(lp.aliases, '{}'), o.name)) AS nm",
    f"o.user_id = :mc_uid AND {_NOT_SELF_CLIENT} AND NOT COALESCE(lp.is_self, false)")

# A row is the data of another client when BOTH hold:
#   practice: the category of the practice (or the dictionary of figurants), scope arcana, or a word of the practice;
#   a client: it is linked to the card of a non-self client, or names one (card name or alias), or says «клиент».
# A friend who is also a client stays open outside the practice.
CLIENT_DATA_SQL = f"""(
        (memories.category = ANY(CAST(:mc_prac_cats AS text[])) OR memories.scope = 'arcana'
         OR lower(memories.fact_text) ~ :mc_prac_words)
    AND (COALESCE(memories.person_id IN (
             SELECT c.person_id FROM clients c LEFT JOIN client_type ct ON ct.id = c.type_id
             WHERE c.user_id = :mc_uid AND c.person_id IS NOT NULL AND {_NOT_SELF_CLIENT}
               AND c.person_id NOT IN (SELECT s.id FROM people s WHERE s.is_self AND s.user_id = :mc_uid)), false)
         OR lower(memories.fact_text) ~ '\\yклиент'
         OR {_CLIENT_NAME_SQL})
)"""


def client_data_params(params: dict, user_id: str) -> None:
    params["mc_uid"] = user_id or "\0"
    params["mc_prac_cats"] = _PRACTICE_CATEGORIES
    params["mc_prac_words"] = CLIENT_PRACTICE_RX_PG


@lru_cache(maxsize=1)
def _all_by_plain() -> Dict[str, str]:
    """Every category the system knows: core.memory.CATEGORIES and the subject categories of chat imports."""
    from core.memory import CATEGORIES
    from core.memory_subjects import SELF_CATEGORIES
    return {_plain(c): c for c in list(CATEGORIES) + list(SELF_CATEGORIES)}


@dataclass(frozen=True)
class TrustedScope:
    """Same interface as TopicScope. `only` is None = every category (an unknown or empty one too); a token setting can
    only narrow it to the named categories."""
    only: Optional[FrozenSet[str]] = None

    trusted = True

    @classmethod
    def from_setting(cls, csv: str = "") -> "TrustedScope":
        want = {_plain(x) for x in (csv or "").split(",") if x.strip()}
        return cls(None if not want else frozenset(n for n in want if n in _all_by_plain()))

    def _allows(self, plain: str) -> bool:
        return self.only is None or plain in self.only

    @property
    def any_categories(self) -> list:
        return sorted(full for plain, full in _all_by_plain().items() if self._allows(plain))

    @property
    def self_categories(self) -> list:
        return []

    @property
    def open_categories(self) -> list:
        return self.any_categories

    @property
    def allows_people(self) -> bool:
        return self._allows(_plain(PEOPLE_CATEGORY))

    def category_open(self, category: str) -> bool:
        return self._allows(_plain(category))

    def match_category(self, raw: str) -> Optional[str]:
        """A writable category named by the client («Отношения» → «💞 Отношения»), else None."""
        full = _all_by_plain().get(_plain(raw)) if _plain(raw) else None
        if not full or full in _NOT_WRITABLE or not self._allows(_plain(raw)):
            return None
        return full

    def sql(self, params: dict, user_id: str) -> str:
        """Своему агенту открыто всё о владелице, и замочек на него не действует (решение владелицы, #423)."""
        client_data_params(params, user_id)
        params["mc_keys"] = _TRUSTED_KEY_LIKES
        cond = f"""
        AND NOT (COALESCE(memories.key_name, '') LIKE ANY(CAST(:mc_keys AS text[])))
        AND NOT {CLIENT_DATA_SQL}
        """
        if not user_id:
            cond += " AND false "                           # no owner — nothing passes
        if self.only is not None:
            params["mc_open"] = self.open_categories
            cond += " AND memories.category = ANY(CAST(:mc_open AS text[])) "
        return cond


def is_client_data(user_id: str, *, fact: str, category: str, person_id: Optional[int], scope: str = "global") -> bool:
    """The same predicate for a row that is about to be WRITTEN (ADR-0049): a write never adds another client's data."""
    import sqlalchemy as sa

    from core.db import get_engine
    params: dict = {"f": fact or "", "c": category or "", "s": scope, "p": person_id}
    client_data_params(params, user_id)
    query = f"""SELECT {CLIENT_DATA_SQL} FROM (SELECT CAST(:f AS text) AS fact_text, CAST(:c AS text) AS category,
                CAST(:s AS text) AS scope, CAST(:p AS bigint) AS person_id) AS memories"""
    with get_engine().connect() as conn:
        return bool(conn.execute(sa.text(query), params).scalar())


def exc_name(e: BaseException, quiet: bool) -> str:
    """Для логов: при запросе MCP — только тип ошибки (текст SQLAlchemy-ошибки несёт параметры, то есть слова запроса)."""
    return type(e).__name__ if quiet else str(e)
