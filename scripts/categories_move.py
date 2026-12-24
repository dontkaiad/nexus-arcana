"""What moves to another category under core/categories.py (#539). A dry run unless --apply.

Rules only, no model: a word in the title says where the record belongs. Listed:

* every open task left in «Прочее» (or with no category), with the category its title names, or «?» if no rule fits;
* open shopping and inventory items: a habit that lies elsewhere, a household thing left in «Прочее»;
* past expenses made from the shopping list that are habits and are booked as something else.

A renamed category (Боты, Люди, Жильё) is not a move: the migration renames the dictionary row and tasks follow.

    docker exec -i nexus-bot python - < scripts/categories_move.py                    # id, from, to
    docker exec -i nexus-bot python - --titles < scripts/categories_move.py          # with names, for the owner's eyes only
    docker exec -i nexus-bot python - --apply < scripts/categories_move.py           # only after the owner's «go apply» and a dump

--apply prints every change with the old value, so it can be put back by hand. --skip table:id,… leaves rows alone,
--set table:id=key names the category of a row (the «?» ones, or to overrule a rule).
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
               r"поликлиник|больниц|диагност|узи(?![а-я])|мрт(?![а-я])|прививк|анализ|аптек|лекарств|таблетк"),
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
    return moves


def apply(conn, moves: List[Move]) -> None:
    codes = {code: cid for cid, code in conn.execute(text("SELECT id, code FROM task_category"))}
    for m in moves:
        if m.new is None:
            continue
        if m.table == "tasks":
            code = categories.match_code(codes, categories.get(m.new).name)
            if not code:
                raise SystemExit(f"no «{categories.get(m.new).name}» in task_category: run the migration first")
            conn.execute(text("UPDATE tasks SET category_id = :c, updated_at = now() WHERE id = :i"),
                         {"c": codes[code], "i": m.id})
        else:
            conn.execute(text(f"UPDATE {m.table} SET category = :c WHERE id = :i"),
                         {"c": categories.get(m.new).stored, "i": m.id})


def main(argv: Optional[list] = None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--titles", action="store_true", help="print names too (private: not for issues or PRs)")
    ap.add_argument("--skip", default="", help="table:id,table:id")
    ap.add_argument("--set", default="", dest="chosen", help="table:id=category key, for rows the rules leave open")
    args = ap.parse_args(argv)
    skip = {s.strip() for s in args.skip.split(",") if s.strip()}
    chosen = dict(pair.strip().split("=", 1) for pair in args.chosen.split(",") if pair.strip())
    with get_engine().begin() as conn:
        if not args.apply:
            conn.execute(text("SET TRANSACTION READ ONLY"))
        moves = [m._replace(new=chosen.get(f"{m.table}:{m.id}", m.new))
                 for m in plan(conn) if f"{m.table}:{m.id}" not in skip]
        for m in moves:
            row = f"{m.table}\t{m.id}\t{m.old or '—'}\t{categories.get(m.new).name if m.new else '?'}"
            print(f"{row}\t{m.title}" if args.titles else row)
        if args.apply:
            apply(conn, moves)
    decided = sum(1 for m in moves if m.new)
    print(f"{'moved' if args.apply else 'would move'}: {decided}, left to the owner: {len(moves) - decided}")


if __name__ == "__main__":
    main()
