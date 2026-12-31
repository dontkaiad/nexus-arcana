"""The places of Nexus on the map (core/module_map): tasks, purchases, inventory, notes, and her own words."""
from __future__ import annotations

from datetime import datetime
from typing import Any, List

from core import module_map
from core.asked_period import period, shown_day
from core.atelier.answer import matches
from core.module_map import Listing, Place, narrowed, query_stems

TITLE = 100


def _fold(value: str) -> str:
    return str(value or "").lower().replace("ё", "е")


def _owner(user_id: str) -> str:
    if not user_id:                      # the readers take an empty owner for «everybody»
        raise ValueError("no owner")
    return user_id


def _local(value: str, now: datetime) -> Any:
    """A stored moment on her clock; None when there is none or it cannot be read."""
    try:
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00")) if value else None
    except ValueError:
        return None
    return moment.astimezone(now.tzinfo) if moment and moment.tzinfo else moment


def _task_line(task: Any, now: datetime) -> tuple:
    """(its days, the line): the deadline and the reminder on her clock, how it repeats, and «today» or «overdue»."""
    due, ring = _local(task.deadline, now), _local(task.reminder, now)
    said, today = [], now.date()
    for word, moment, whole in (("срок", due, task.deadline_all_day), ("напоминание", ring, False)):
        if moment and not (word == "напоминание" and due == moment):
            said.append(f"{word} {shown_day(moment.date())}" + ("" if whole else f" {moment:%H:%M}"))
    if task.repeat and task.repeat != "Нет":
        said.append(f"повтор {task.repeat.lower()}")
    days = sorted({m.date() for m in (due, ring) if m})
    if due and due.date() < today:
        said.insert(0, "ПРОСРОЧЕНО")
    elif today in days:
        said.insert(0, "СЕГОДНЯ")
    return days, " · ".join([task.title[:TITLE], ", ".join(said) or "без срока"])


def _tasks(user_id: str, shelf: str, about: str, query: str) -> Any:
    from core.repos.pg_tasks_repo import _list_active_sync
    words, now = module_map.asked()
    rows = [(t, *_task_line(t, now)) for t in _list_active_sync(_owner(user_id), True)]
    rows.sort(key=lambda r: (not r[1], r[1][:1]))
    days = period(words, now.date()) or period(query, now.date())
    stems = query_stems(query)
    if not days or (stems and any(matches(t.title, stems) for t, _d, _l in rows)):       # asked about a thing, not days
        return narrowed([(t.title, line) for t, _d, line in rows], query)
    first, last = days
    late = [line for t, _d, line in rows if "ПРОСРОЧЕНО" in line] if first <= now.date() <= last else []
    inside = [line for _t, d, line in rows if line not in late and any(first <= x <= last for x in d)]
    loose = [t.title[:40] for t, d, _line in rows if not d]
    span = shown_day(first) if first == last else f"{shown_day(first)} — {shown_day(last)}"
    head = f"Дела на {span}: {len(late) + len(inside)} из {len(rows)}."
    if loose:
        head += f" Без срока ещё {len(loose)}: {'; '.join(loose)}."
    return Listing(late + inside, head)


def _notes(user_id: str, shelf: str, about: str, query: str) -> Any:
    from nexus.repos.pg_notes_repo import _list_recent_sync
    rows = _list_recent_sync(_owner(user_id), 300)
    if shelf:
        rows = [n for n in rows if _fold(shelf) in [_fold(t) for t in n.tags]]
    return narrowed([(f"{n.title} {' '.join(n.tags)}",
                      f"{str(n.date)[:10]} · {n.title[:TITLE]}" + (f" [{', '.join(n.tags)}]" if n.tags else ""))
                     for n in rows], query)


def _list(kind: str):
    def read(user_id: str, shelf: str, about: str, query: str) -> Any:
        from core import mcp_lists
        items = (mcp_lists.list_shopping if kind == "purchases" else mcp_lists.list_inventory)(_owner(user_id), limit=500)
        return narrowed([(i["name"], i["name"] + (f" ×{i['quantity']:g}" if i.get("quantity") else ""))
                         for i in items["items"]], query)

    return read


def _words(user_id: str, shelf: str, about: str, query: str) -> Any:
    """Her words as they came (inbox_thoughts): never summed up, never changed; forwarded ones are not hers."""
    from nexus.repos import pg_inbox_repo
    words = query.split()
    if not words:
        return "назови слова в query"
    return pg_inbox_repo.search_words(_owner(user_id), words)


PLACES = [
    Place("tasks", "core", "дела: сделать, позвонить (add_task)", _tasks),
    Place("purchases", "core", "что купить (add_to_list buy)", _list("purchases")),
    Place("inventory", "core", "что есть дома: техника, расходники (add_to_list have)", _list("inventory")),
    Place("notes", "core", "идеи, ссылки, неясное (add_note)", _notes),
    Place("words", "core", "её прежние слова; нужен query", _words),
]
