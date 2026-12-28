"""#693: one record, one short message. The guard: a record card has one builder, and Nexus speaks of itself as «он»."""
from __future__ import annotations

import ast
import pathlib
import re

from core.record_card import record_card, record_kb

ROOT = pathlib.Path(__file__).resolve().parents[1]
FEMININE = re.compile(r"(?<![а-яё])(не нашла|записала|не поняла)(?![а-яё])", re.I)
OLD_HEADS = re.compile(r"Задача создана|Заметка сохранена|Запомнить это|как обычно\?", re.I)


def _strings(path: pathlib.Path):
    """String literals of a module, docstrings aside."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    holders = (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
    docs = {id(n.body[0].value) for n in ast.walk(tree)
            if isinstance(n, holders) and n.body and isinstance(n.body[0], ast.Expr)}
    for n in ast.walk(tree):
        if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docs:
            yield n.lineno, n.value


def test_the_card_says_only_what_is_set():
    assert record_card("Забрать посылки", "завтра в 19:00", "", "Дорога") == "<b>Забрать посылки</b>\nзавтра в 19:00 · Дорога"
    assert record_card("<полить>", "", None) == "<b>&lt;полить&gt;</b>"
    assert [b.text for b in record_kb("u", "e").inline_keyboard[0]] == ["↩️ Вернуть", "✏️ Изменить"]


def test_nexus_never_says_it_as_a_woman():
    """Texts Kai wrote are read by patterns and word lists: those have no capital letter and no full sentence."""
    said = []
    for path in sorted((ROOT / "nexus").rglob("*.py")):
        for line, value in _strings(path):
            found = FEMININE.search(value)
            if found and (found.group(1)[0].isupper() or len(value) > len(found.group(1)) + 3 and "\\" not in value):
                said.append(f"{path.relative_to(ROOT)}:{line} {value[:60]!r}")
    assert said == []


def test_the_removed_headings_do_not_come_back():
    assert [f"{p.relative_to(ROOT)}:{line}" for p in sorted((ROOT / "nexus").rglob("*.py"))
            for line, value in _strings(p) if OLD_HEADS.search(value)] == []


def test_tasks_notes_and_memory_of_nexus_are_built_by_one_function():
    for name in ("nexus/handlers/tasks_done.py", "nexus/handlers/notes.py", "nexus/agent/act.py", "core/memory.py"):
        assert "record_card(" in (ROOT / name).read_text(encoding="utf-8"), name
    for name in ("nexus/handlers/tasks_done.py", "nexus/handlers/tasks_create.py", "nexus/handlers/notes.py",
                 "nexus/agent/act.py"):
        own = [f"{name}:{line}" for line, value in _strings(ROOT / name) if value.startswith("<b>") and "\n" in value]
        assert own == [], own


#: вопросы и заголовки, убранные из списков, покупок, инвентаря и трат (второй PR #693)
REMOVED = re.compile(r"Срок годности\?|Напомнить купить|Добавить в инвентарь\?|Завершить задачу|Хочешь поставить лимит|"
                     r"Похоже на задачу|Чек записан|Добавлено в покупки|Осталось в списке")


def test_no_follow_up_questions_after_purchases_and_money():
    files = [*sorted((ROOT / "nexus").rglob("*.py")), ROOT / "core" / "classifier.py"]
    said = [f"{p.relative_to(ROOT)}:{line} {value[:60]!r}" for p in files
            for line, value in _strings(p) if REMOVED.search(value)]
    assert said == []


def test_lists_purchases_inventory_and_money_use_the_same_builder():
    for name in ("nexus/handlers/lists.py", "core/classifier.py", "nexus/nexus_bot.py", "nexus/agent/act.py"):
        src = (ROOT / name).read_text(encoding="utf-8")
        assert "record_card(" in src and "def record_card" not in src, name
    for name in ("nexus/handlers/lists.py", "core/classifier.py"):
        own = [f"{name}:{line}" for line, value in _strings(ROOT / name) if "₽</b>" in value and "·" in value]
        assert own == [], own
