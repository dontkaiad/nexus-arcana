"""What moves to another category under core/categories.py (#539). A dry run unless --apply.

Rules only, no model: a word in the title says where the record belongs. Listed:

* every open task left in «Прочее» (or with no category), with the category its title names, or «?» if no rule fits;
* open shopping and inventory items: a habit that lies elsewhere, a household thing left in «Прочее»;
* past expenses made from the shopping list that are habits and are booked as something else;
* every list or money row, open or closed, whose category is not in the source (a typo, a stray value).

A renamed category (Боты, Люди, Жильё) is not a move: the migration renames the dictionary row and tasks follow.

    docker exec -i nexus-bot python - < scripts/categories_move.py                    # id, from, to
    docker exec -i nexus-bot python - --titles < scripts/categories_move.py          # with names, for the owner's eyes only
    docker exec -i nexus-bot python - --apply < scripts/categories_move.py           # only after the owner's «go apply» and a dump

--apply prints every change with the old value, so it can be put back by hand. --skip table:id,… leaves rows alone,
--set table:id=key names the category of a row (the «?» ones, or to overrule a rule). --only keeps --apply to the
rows of the dry run the owner has seen. --apply ends with a --restore line that puts the old values back.
"""
from __future__ import annotations

import argparse
import re
from typing import List, NamedTuple, Optional

from sqlalchemy import text

from core import categories
from core.db import get_engine

#: (ключ категории, слова названия); порядок важен: первое подошедшее правило и решает
_TASK_RULES = (
    ("cats", r"кот(?:а|у|ы|е|ом|ов|ам|ами|ах)?(?![а-я])|кошк|котик|лоток|наполнител|ветеринар"),
    ("health", r"врач|терапевт|стоматолог|дерматолог|гинеколог|окулист|офтальмолог|невролог|эндокринолог|кардиолог|"
               r"психиатр|психотерапевт|хирург|уролог|гастроэнтеролог|ортодонт|трихолог|маммолог|лор(?![а-я])|клиник|"
               r"поликлиник|больниц|диагност|узи(?![а-я])|мрт(?![а-я])|прививк|анализ|аптек|лекарств|таблетк|"
               r"ортопед|травматолог|педиатр|флеболог|аллерголог|иммунолог|ревматолог|физиотерапевт|нефролог|пульмонолог|"
               r"проктолог|онколог|венеролог|гематолог|инфекционист|фтизиатр|сомнолог|диетолог|остеопат|психолог|"
               r"зубн(?:ому|ого)(?![а-я])|рентген|флюорограф|сдать кровь"),
    ("atelier", r"маникюр|педикюр|маск(?:а|у|и|ой)?(?![а-я])|волос|крем(?:а|у|ом|ы|ов)?(?![а-я])|пошив|пошить|сшить|"
                r"подшить|ателье|стрижк|постричь|бров|ресниц|косметолог|химчистк"),
    ("documents", r"паспорт|справк|нотариус|мфц|госуслуг|доверенност|загран|снилс|полис|заявлени|оплатить|заплатить|"
                  r"перевести (?:долг|деньги)|долг(?:а|у|ом|е|и|ов|ам|ами|ах)?(?![а-я])|налог|"
                  r"банк(?:ом|овск[а-я]*)?(?![а-я])|кредит|квитанц|отменить подписк"),
    ("home", r"убра|уборк|помыть|вымыть|постира|стирк|пропылесос|мусор|полить|посуд|бель[её]|плит[уы]|раковин|ремонт|жку|аренд"),
    ("road", r"такси|билет|посылк|доставк|пвз(?![а-я])|проездн"),
    ("people", r"позвонить|написать|встретить|поздравить"),
)
_HOME_ITEMS = r"порошок|мыло|туалетн|бумажн\w* полотен|губк|мешк\w* для мусора|лампочк|чистящ|средство для|освежител|салфетк"


class Move(NamedTuple):
    table: str
    id: int
    old: str
    new: Optional[str]               # ключ категории; None — правило не сработало, решает владелец (--set)
    title: str


def _guess(title: str) -> Optional[str]:
    low = (title or "").lower().replace("ё", "е")
    for key, pattern in _TASK_RULES:
        if re.search(r"(?<![а-я])(?:" + pattern.replace("ё", "е") + r")", low):
            return key
    return None


def plan(conn) -> List[Move]:
    moves: List[Move] = []
    other = categories.get("other")
    for r in conn.execute(text(
            "SELECT t.id, t.title, COALESCE(c.code, '') AS cat FROM tasks t "
            "JOIN task_status s ON s.id = t.status_id LEFT JOIN task_category c ON c.id = t.category_id "
            "WHERE s.code NOT IN ('Done', 'Complete', 'Archived') ORDER BY t.id")):
        if r.cat and categories.find(r.cat) is not other:
            continue
        moves.append(Move("tasks", r.id, r.cat, _guess(r.title), r.title))
    habits = categories.get("habits")
    for r in conn.execute(text(
            "SELECT id, name, category, list_type FROM nexus_lists "
            "WHERE status NOT IN ('done', 'archived') AND list_type IN ('покупки', 'инвентарь') ORDER BY id")):
        current = categories.find(r.category)
        if categories.is_habit(r.name) and current is not habits:
            moves.append(Move("nexus_lists", r.id, r.category, "habits", r.name))
        elif (not r.category or current is other) and re.search(_HOME_ITEMS, r.name.lower().replace("ё", "е")):
            moves.append(Move("nexus_lists", r.id, r.category, "home", r.name))
    for r in conn.execute(text(
            "SELECT b.id, b.description, b.category FROM nexus_budget b WHERE b.type_ LIKE '%Расход' AND EXISTS ("
            "  SELECT 1 FROM nexus_lists l WHERE l.user_id = b.user_id AND l.list_type = 'покупки' AND l.status = 'done' "
            "  AND lower(l.name) = lower(b.description)) ORDER BY b.id")):
        if categories.is_habit(r.description) and categories.find(r.category) is not habits:
            moves.append(Move("nexus_budget", r.id, r.category, "habits", r.description))
    listed = {(m.table, m.id) for m in moves}
    for table, name, domain in (("nexus_lists", "name", categories.LISTS),
                                ("nexus_budget", "description", categories.FINANCE)):
        for r in conn.execute(text(f"SELECT id, {name} AS title, category FROM {table} "
                                   "WHERE COALESCE(category, '') <> '' ORDER BY id")):
            value = categories.resolve(r.category, domain)
            if value == r.category or (table, r.id) in listed:
                continue
            cat = categories.find(value) if value else None
            new = cat.key if cat else None
            if (new in (None, "other")) and categories.is_craft(r.title):
                new = "hobby"
            moves.append(Move(table, r.id, r.category, new, r.title))
    return moves


_DOMAIN = {"tasks": categories.TASKS, "nexus_lists": categories.LISTS, "nexus_budget": categories.FINANCE}


def _check(m: Move) -> None:
    """Категория должна предлагаться там, куда её пишут: «Ателье» — только дела, «Бьюти» — списки и деньги."""
    if _DOMAIN[m.table] not in categories.get(m.new).domains:
        raise SystemExit(f"{m.table}:{m.id}: «{categories.get(m.new).name}» is not a category of {m.table}")


def _read(conn, table: str, row_id: int) -> str:
    sql = ("SELECT COALESCE(c.code, '') FROM tasks t LEFT JOIN task_category c ON c.id = t.category_id WHERE t.id = :i"
           if table == "tasks" else f"SELECT COALESCE(category, '') FROM {table} WHERE id = :i")
    return conn.execute(text(sql), {"i": row_id}).scalar_one()


def _write(conn, table: str, row_id: int, value: str) -> None:
    """`value` — то, что лежит в записи: код справочника у дел, «эмодзи слово» у списков и денег. Пусто — без категории."""
    if table == "tasks":
        code_id = None
        if value:
            code_id = conn.execute(text("SELECT id FROM task_category WHERE code = :c"), {"c": value}).scalar_one()
        conn.execute(text("UPDATE tasks SET category_id = :c, updated_at = now() WHERE id = :i"), {"c": code_id, "i": row_id})
    else:
        conn.execute(text(f"UPDATE {table} SET category = :c WHERE id = :i"), {"c": value, "i": row_id})


def apply(conn, moves: List[Move]) -> str:
    """Пишет решённые строки, перечитывает их и возвращает строку для `--restore`."""
    codes = [code for code, in conn.execute(text("SELECT code FROM task_category"))]
    back = []
    for m in moves:
        if m.new is None:
            continue
        _check(m)
        target = categories.get(m.new)
        value = categories.match_code(codes, target.name) if m.table == "tasks" else target.stored
        if not value:
            raise SystemExit(f"no «{target.name}» in task_category: run the migration first")
        back.append(f"{m.table}:{m.id}={_read(conn, m.table, m.id)}")
        _write(conn, m.table, m.id, value)
        if _read(conn, m.table, m.id) != value:
            raise SystemExit(f"{m.table}:{m.id}: the row does not hold the new value, nothing is saved")
    return ";".join(back)


def restore(conn, spec: str) -> int:
    rows = [part.split("=", 1) for part in spec.split(";") if part.strip()]
    for key, value in rows:
        table, row_id = key.strip().split(":")
        if table not in _DOMAIN:
            raise SystemExit(f"unknown table {table}")
        _write(conn, table, int(row_id), value)
    return len(rows)


def _ids(raw: str) -> set:
    return {s.strip() for s in raw.split(",") if s.strip()}


def main(argv: Optional[list] = None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--titles", action="store_true", help="print names too (private: not for issues or PRs)")
    ap.add_argument("--skip", default="", help="table:id,table:id")
    ap.add_argument("--only", default="", help="table:id,table:id: exactly the rows the owner has seen")
    ap.add_argument("--set", default="", dest="chosen", help="table:id=category key, for rows the rules leave open")
    ap.add_argument("--restore", default="", help="the line a previous --apply printed: puts the old values back")
    args = ap.parse_args(argv)
    skip, only = _ids(args.skip), _ids(args.only)
    chosen = dict(pair.strip().split("=", 1) for pair in args.chosen.split(",") if pair.strip())
    undo = ""
    with get_engine().begin() as conn:
        if args.restore:
            print(f"restored: {restore(conn, args.restore)}")
            return
        if not args.apply:
            conn.execute(text("SET TRANSACTION READ ONLY"))
        moves = [m._replace(new=chosen.get(f"{m.table}:{m.id}", m.new)) for m in plan(conn)
                 if f"{m.table}:{m.id}" not in skip and (not only or f"{m.table}:{m.id}" in only)]
        for m in moves:
            row = f"{m.table}\t{m.id}\t{m.old or '—'}\t{categories.get(m.new).name if m.new else '?'}"
            print(f"{row}\t{m.title}" if args.titles else row)
        if args.apply:
            undo = apply(conn, moves)
    decided = sum(1 for m in moves if m.new)
    print(f"{'moved' if args.apply else 'would move'}: {decided}, left to the owner: {len(moves) - decided}")
    if undo:
        print(f"to undo: --restore '{undo}'")


if __name__ == "__main__":
    main()
