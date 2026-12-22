"""core/memory_bootstrap.py — первый вызов любого агента о Кай (ADR-0058, разд. 11, #467). Только чтение, без модели и без вектора.

Что внутри: кто она (коротко), тема «Общение» целиком, аллергии и запреты, что сейчас с работой, карта памяти (темы и
разделы с числом фактов, люди и коты с ролью).

Правило отбора одно: РАЗДЕЛ решает, что bootstrap отдаёт (`about.who`, «Общение», разделы аллергий и запретов, `work.current`),
ПРИЗНАК ФАКТА решает, что не отдаётся без вопроса (`memories.offer_unasked = false`). Слов и номеров фактов в коде нет: что
не должно уходить само, помечается у факта, а в «кто она» лежит только то, что кладут в раздел `about.who`. Прямой вопрос
(`memory_search`) видит и помеченные факты, и все остальные разделы. Условие области (`scope.sql`) стоит в каждом запросе, так
что закрытые темы не выходят и сюда. Тексты фактов в журнал не пишутся.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from core import memory_shelf as shelf

WHO_MAX_FACTS = 5
PRONOUNS = "она/её"

# Разделы, которые читаются как «аллергии и запреты»: раздел «не ест» — запрет в еде, хотя вид у него «не любит»
RESTRICTION_SECTIONS = ("food.allergies", "food.dislikes", "health.allergies")
WORK_NOW = "work.current"
WHO_SECTION = "about.who"


def _fact(f: shelf.ShelfFact) -> Dict[str, Any]:
    return {"id": f.id, "text": f.text}


def _by_section(facts: List[shelf.ShelfFact]) -> List[Dict[str, Any]]:
    out: Dict[tuple, Dict[str, Any]] = {}
    for f in facts:
        b = out.setdefault((f.topic, f.section), {"topic": f.topic, "section": f.section, "name": f.section_name, "facts": []})
        b["facts"].append(_fact(f))
    return list(out.values())


def build(user_id: str, scope, owner_name: Optional[str] = None, city: str = "") -> Dict[str, Any]:
    me = shelf.Subject("self")
    topics = ["communication", "food", "health", "work", "about"]
    facts = [f for f in shelf.fetch(user_id, me, scope, topics) if f.offer_unasked]
    comm = shelf.arrange([f for f in facts if f.topic == "communication"], ceiling=10 ** 9).facts
    restr = [f for f in facts if f"{f.topic}.{f.section}" in RESTRICTION_SECTIONS]
    restr = sorted(restr, key=lambda f: (RESTRICTION_SECTIONS.index(f"{f.topic}.{f.section}"), f.id))
    now = [f for f in facts if f"{f.topic}.{f.section}" == WORK_NOW]
    who = [f for f in facts if f"{f.topic}.{f.section}" == WHO_SECTION][:WHO_MAX_FACTS]
    return {
        "who": {"name": owner_name or "", "pronouns": PRONOUNS, "city": city or "", "facts": [_fact(f) for f in who]},
        "communication": _by_section(comm),
        "restrictions": _by_section(restr),
        "work_now": [_fact(f) for f in now],
        "map": shelf.count_map(user_id, scope),
    }
