"""handler → repo → Table (#368): handlers and routes never reach the database past a repository.

What counts as going past it: sqlalchemy, the engine (`core.db`, `get_engine`), a table module (`*_table`, `*_tables`)
or a PG adapter (`pg_*_repo`) imported in a handler or a route. The old places are listed in KNOWN. The list only shrinks:
a new way past fails here, and so does a line of KNOWN that is no longer true."""
import ast
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]
WATCHED = ("nexus/handlers", "arcana/handlers", "zarya", "miniapp/backend/routes")


def past_the_repo(module: str, name: str) -> str | None:
    full = f"{module}.{name}" if name else module
    parts = full.split(".")
    if parts[0] == "sqlalchemy":
        return "sqlalchemy"
    if module == "core.db" or full == "core.db" or name == "get_engine":
        return "engine"
    for part in parts:
        if part.endswith(("_table", "_tables")) and part != name_of_a_function(part):
            return ".".join(parts[: parts.index(part) + 1])
        if part.startswith("pg_") and part.endswith("_repo"):
            return ".".join(parts[: parts.index(part) + 1])
    return None


def name_of_a_function(part: str) -> str | None:
    """`_ensure_tables` and alike are functions, not table modules."""
    return part if part.startswith("_") else None


def found() -> set[tuple[str, str]]:
    out = set()
    for folder in WATCHED:
        for path in sorted((ROOT / folder).rglob("*.py")):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Import):
                    pairs = [(a.name, "") for a in node.names]
                elif isinstance(node, ast.ImportFrom):
                    pairs = [(node.module or "", a.name) for a in node.names]
                else:
                    continue
                for module, name in pairs:
                    way = past_the_repo(module, name)
                    if way:
                        out.add((path.relative_to(ROOT).as_posix(), way))
    return out


KNOWN: set[tuple[str, str]] = {
    ("arcana/handlers/barter_prompt.py", "arcana.repos.pg_rituals_repo"),
    ("arcana/handlers/barter_prompt.py", "arcana.repos.pg_sessions_repo"),
    ("arcana/handlers/client_photo.py", "arcana.repos.pg_clients_repo"),
    ("arcana/handlers/client_photo.py", "arcana.repos.pg_rituals_repo"),
    ("arcana/handlers/client_photo.py", "arcana.repos.rituals_tables"),
    ("arcana/handlers/client_photo.py", "engine"),
    ("arcana/handlers/client_photo.py", "sqlalchemy"),
    ("arcana/handlers/clients.py", "arcana.repos.pg_works_repo"),
    ("arcana/handlers/intent_resolve.py", "nexus.repos.pg_tasks_repo"),
    ("arcana/handlers/lists.py", "arcana.repos.pg_works_repo"),
    ("arcana/handlers/reply_update.py", "arcana.repos.works_tables"),
    ("arcana/handlers/reply_update.py", "engine"),
    ("arcana/handlers/ritual_writeoff.py", "arcana.repos.pg_rituals_repo"),
    ("arcana/handlers/rituals.py", "arcana.repos.pg_rituals_repo"),
    ("arcana/handlers/sessions.py", "arcana.repos.pg_rituals_repo"),
    ("arcana/handlers/stats.py", "arcana.repos.pg_clients_repo"),
    ("arcana/handlers/stats.py", "arcana.repos.pg_rituals_repo"),
    ("arcana/handlers/stats.py", "arcana.repos.pg_sessions_repo"),
    ("arcana/handlers/work_preview.py", "arcana.repos.pg_works_repo"),
    ("arcana/handlers/work_preview.py", "arcana.repos.works_tables"),
    ("arcana/handlers/work_preview.py", "engine"),
    ("arcana/handlers/work_reminder_kb.py", "arcana.repos.pg_works_repo"),
    ("arcana/handlers/work_reminder_kb.py", "arcana.repos.works_tables"),
    ("arcana/handlers/work_reminder_kb.py", "engine"),
    ("arcana/handlers/work_report.py", "arcana.repos.pg_rituals_repo"),
    ("arcana/handlers/works.py", "arcana.repos.pg_works_repo"),
    ("miniapp/backend/routes/_arcana_common.py", "arcana.repos.pg_clients_repo"),
    ("miniapp/backend/routes/arcana_barter.py", "core.repos.pg_nexus_lists_repo"),
    ("miniapp/backend/routes/arcana_clients.py", "arcana.repos.pg_clients_repo"),
    ("miniapp/backend/routes/arcana_clients.py", "arcana.repos.pg_rituals_repo"),
    ("miniapp/backend/routes/arcana_clients.py", "arcana.repos.pg_sessions_repo"),
    ("miniapp/backend/routes/arcana_clients.py", "arcana.repos.pg_works_repo"),
    ("miniapp/backend/routes/arcana_debts.py", "arcana.repos.pg_clients_repo"),
    ("miniapp/backend/routes/arcana_debts.py", "arcana.repos.pg_rituals_repo"),
    ("miniapp/backend/routes/arcana_debts.py", "arcana.repos.pg_sessions_repo"),
    ("miniapp/backend/routes/arcana_debts.py", "core.repos.pg_nexus_lists_repo"),
    ("miniapp/backend/routes/arcana_inventory.py", "core.repos.pg_nexus_lists_repo"),
    ("miniapp/backend/routes/arcana_rituals.py", "arcana.repos.pg_rituals_repo"),
    ("miniapp/backend/routes/arcana_rituals.py", "arcana.repos.pg_sessions_repo"),
    ("miniapp/backend/routes/arcana_sessions.py", "arcana.repos.pg_clients_repo"),
    ("miniapp/backend/routes/arcana_sessions.py", "arcana.repos.pg_sessions_repo"),
    ("miniapp/backend/routes/arcana_today.py", "arcana.repos.pg_rituals_repo"),
    ("miniapp/backend/routes/arcana_today.py", "arcana.repos.pg_sessions_repo"),
    ("miniapp/backend/routes/arcana_today.py", "arcana.repos.pg_works_repo"),
    ("miniapp/backend/routes/arcana_today.py", "core.repos.pg_finance_repo"),
    ("miniapp/backend/routes/arcana_today.py", "core.repos.pg_nexus_lists_repo"),
    ("miniapp/backend/routes/calendar.py", "nexus.repos.pg_tasks_repo"),
    ("miniapp/backend/routes/care_write.py", "nexus.repos.pg_tasks_repo"),
    ("miniapp/backend/routes/cat_health.py", "core.repos.pg_cat_health_repo"),
    ("miniapp/backend/routes/cat_health.py", "core.repos.pg_cats_repo"),
    ("miniapp/backend/routes/categories.py", "arcana.repos.pg_grimoire_repo"),
    ("miniapp/backend/routes/categories.py", "engine"),
    ("miniapp/backend/routes/categories.py", "nexus.repos.tasks_tables"),
    ("miniapp/backend/routes/categories.py", "sqlalchemy"),
    ("miniapp/backend/routes/cats.py", "core.repos.pg_cats_repo"),
    ("miniapp/backend/routes/cats.py", "core.repos.pg_memory_repo"),
    ("miniapp/backend/routes/finance.py", "core.repos.pg_cushion_repo"),
    ("miniapp/backend/routes/finance.py", "core.repos.pg_debts_repo"),
    ("miniapp/backend/routes/finance.py", "core.repos.pg_finance_repo"),
    ("miniapp/backend/routes/finance.py", "core.repos.pg_goals_repo"),
    ("miniapp/backend/routes/finance.py", "core.repos.pg_memory_repo"),
    ("miniapp/backend/routes/lists.py", "core.repos.pg_nexus_lists_repo"),
    ("miniapp/backend/routes/lists.py", "nexus.repos.pg_tasks_repo"),
    ("miniapp/backend/routes/mcp_arcana_inventory.py", "arcana.repos.pg_clients_repo"),
    ("miniapp/backend/routes/mcp_memory.py", "core.repos.pg_people_repo"),
    ("miniapp/backend/routes/mcp_obraz_write.py", "core.repos.obraz_tables"),
    ("miniapp/backend/routes/mcp_obraz_write.py", "core.repos.pg_obraz_mcp_repo"),
    ("miniapp/backend/routes/mcp_practice.py", "arcana.repos.pg_clients_repo"),
    ("miniapp/backend/routes/mcp_practice.py", "arcana.repos.pg_works_repo"),
    ("miniapp/backend/routes/mcp_tasks.py", "nexus.repos.pg_tasks_repo"),
    ("miniapp/backend/routes/memory.py", "core.repos.pg_memory_repo"),
    ("miniapp/backend/routes/memory.py", "core.repos.pg_memory_taxonomy_repo"),
    ("miniapp/backend/routes/memory.py", "core.repos.pg_people_repo"),
    ("miniapp/backend/routes/memory.py", "engine"),
    ("miniapp/backend/routes/memory.py", "sqlalchemy"),
    ("miniapp/backend/routes/memory_import.py", "core.repos.pg_memory_cleanup_repo"),
    ("miniapp/backend/routes/memory_import.py", "core.repos.pg_memory_consolidate_repo"),
    ("miniapp/backend/routes/memory_import.py", "core.repos.pg_memory_import_repo"),
    ("miniapp/backend/routes/memory_inbox.py", "core.repos.pg_memory_consolidate_repo"),
    ("miniapp/backend/routes/memory_inbox.py", "core.repos.pg_memory_inbox_repo"),
    ("miniapp/backend/routes/memory_marks.py", "core.repos.pg_memory_marks_repo"),
    ("miniapp/backend/routes/memory_repeats.py", "core.repos.pg_memory_cleanup_repo"),
    ("miniapp/backend/routes/memory_repeats.py", "core.repos.pg_memory_repeats_repo"),
    ("miniapp/backend/routes/obraz.py", "core.repos.pg_obraz_care_repo"),
    ("miniapp/backend/routes/obraz.py", "core.repos.pg_obraz_import_repo"),
    ("miniapp/backend/routes/obraz.py", "core.repos.pg_obraz_repo"),
    ("miniapp/backend/routes/obraz.py", "core.repos.pg_obraz_wear_repo"),
    ("miniapp/backend/routes/people.py", "core.repos.pg_memory_repo"),
    ("miniapp/backend/routes/people.py", "core.repos.pg_people_repo"),
    ("miniapp/backend/routes/people.py", "sqlalchemy"),
    ("miniapp/backend/routes/shell.py", "arcana.repos.pg_clients_repo"),
    ("miniapp/backend/routes/shell.py", "arcana.repos.pg_grimoire_repo"),
    ("miniapp/backend/routes/shell.py", "arcana.repos.pg_rituals_repo"),
    ("miniapp/backend/routes/shell.py", "arcana.repos.pg_sessions_repo"),
    ("miniapp/backend/routes/shell.py", "arcana.repos.pg_works_repo"),
    ("miniapp/backend/routes/shell.py", "core.repos.pg_memory_repo"),
    ("miniapp/backend/routes/shell.py", "core.repos.pg_nexus_lists_repo"),
    ("miniapp/backend/routes/shell.py", "core.repos.pg_people_repo"),
    ("miniapp/backend/routes/shell.py", "nexus.repos.pg_notes_repo"),
    ("miniapp/backend/routes/shell.py", "nexus.repos.pg_tasks_repo"),
    ("miniapp/backend/routes/sitter.py", "core.repos.pg_sitter_lists_repo"),
    ("miniapp/backend/routes/tasks.py", "nexus.repos.pg_tasks_repo"),
    ("miniapp/backend/routes/today.py", "core.repos.pg_finance_repo"),
    ("miniapp/backend/routes/today.py", "nexus.repos.pg_tasks_repo"),
    ("miniapp/backend/routes/weather.py", "core.repos.pg_memory_repo"),
    ("miniapp/backend/routes/writes.py", "arcana.repos.pg_clients_repo"),
    ("miniapp/backend/routes/writes.py", "arcana.repos.pg_rituals_repo"),
    ("miniapp/backend/routes/writes.py", "arcana.repos.pg_sessions_repo"),
    ("miniapp/backend/routes/writes.py", "arcana.repos.pg_works_repo"),
    ("miniapp/backend/routes/writes.py", "arcana.repos.works_tables"),
    ("miniapp/backend/routes/writes.py", "core.repos.pg_cushion_repo"),
    ("miniapp/backend/routes/writes.py", "core.repos.pg_debts_repo"),
    ("miniapp/backend/routes/writes.py", "core.repos.pg_goals_repo"),
    ("miniapp/backend/routes/writes.py", "core.repos.pg_memory_repo"),
    ("miniapp/backend/routes/writes.py", "core.repos.pg_nexus_lists_repo"),
    ("miniapp/backend/routes/writes.py", "engine"),
    ("miniapp/backend/routes/writes.py", "nexus.repos.pg_tasks_repo"),
    ("nexus/handlers/finance.py", "core.repos.pg_memory_repo"),
    ("nexus/handlers/finance_budget_save.py", "core.repos.pg_cushion_repo"),
    ("nexus/handlers/finance_budget_save.py", "core.repos.pg_debts_repo"),
    ("nexus/handlers/finance_budget_save.py", "core.repos.pg_goals_repo"),
    ("nexus/handlers/finance_budget_save.py", "nexus.repos.pg_tasks_repo"),
    ("nexus/handlers/finance_money.py", "core.repos.pg_cushion_repo"),
    ("nexus/handlers/finance_money.py", "core.repos.pg_debts_repo"),
    ("nexus/handlers/finance_money.py", "core.repos.pg_goals_repo"),
    ("nexus/handlers/finance_windfall.py", "core.repos.pg_cushion_repo"),
    ("nexus/handlers/finance_windfall.py", "core.repos.pg_goals_repo"),
    ("nexus/handlers/tasks.py", "nexus.repos.pg_tasks_repo"),
    ("nexus/handlers/tasks_reminders.py", "nexus.repos.pg_tasks_repo"),
    ("nexus/handlers/tasks_done.py", "nexus.repos.pg_tasks_repo"),
    ("nexus/handlers/tasks_edit.py", "core.repos.pg_finance_repo"),
    ("nexus/handlers/tasks_edit.py", "nexus.repos.pg_tasks_repo"),
}


def test_no_new_way_past_the_repositories():
    new = sorted(found() - KNOWN)
    assert new == [], "a handler or a route goes to the database past a repository: " + str(new)


def test_the_list_of_old_places_only_shrinks():
    gone = sorted(KNOWN - found())
    assert gone == [], "no longer true, delete from KNOWN: " + str(gone)


def test_the_guard_sees_each_way():
    assert past_the_repo("sqlalchemy", "select") == "sqlalchemy"
    assert past_the_repo("core.db", "get_engine") == "engine"
    assert past_the_repo("arcana.repos.pg_sessions_repo", "get_engine") == "engine"
    assert past_the_repo("arcana.repos.works_tables", "works") == "arcana.repos.works_tables"
    assert past_the_repo("core.repos", "pg_people_repo") == "core.repos.pg_people_repo"
    assert past_the_repo("nexus.repos.tasks_repo", "_repo") is None
