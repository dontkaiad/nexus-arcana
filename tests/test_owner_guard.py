"""Every table with `user_id` is read for an owner (#367, #535).

Two rules over the whole code, found statically:
1. no filter that switches itself off: `if user_id: q = q.where(... user_id ...)` returns everybody's rows for an empty owner;
2. a function that reads an owned table names `user_id` somewhere. The old places that do not (reads by row id, jobs,
   shared dictionaries) are listed in KNOWN_UNSCOPED, and the list only shrinks."""
import ast
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]
FOLDERS = ("core", "arcana", "nexus", "miniapp", "zarya")


def sources():
    for folder in FOLDERS:
        for path in sorted((ROOT / folder).rglob("*.py")):
            if "node_modules" not in path.parts:
                yield path.relative_to(ROOT).as_posix(), ast.parse(path.read_text(encoding="utf-8"))


def owned_tables() -> set[str]:
    """Names of the Table objects that have a `user_id` column."""
    out = set()
    for _, tree in sources():
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call) \
                    and getattr(node.value.func, "attr", getattr(node.value.func, "id", "")) == "Table" \
                    and any(isinstance(c, ast.Call) and c.args and isinstance(c.args[0], ast.Constant) and c.args[0].value == "user_id"
                            for c in node.value.args):
                out |= {t.id for t in node.targets if isinstance(t, ast.Name)}
    return out


def switches(tree) -> set[int]:
    """Lines of `if user_id:` blocks that add the owner filter."""
    out = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.If) and isinstance(node.test, ast.Name) and node.test.id in ("user_id", "uid", "owner"):
            for x in (x for stmt in node.body for x in ast.walk(stmt)):
                if isinstance(x, ast.Call) and getattr(x.func, "attr", "") in ("where", "append") and "user_id" in ast.unparse(x):
                    out.add(node.lineno)
    return out


def switching_filters() -> list[str]:
    return sorted(f"{name}:{line}" for name, tree in sources() for line in switches(tree))


def unscoped() -> set[str]:
    owned, out = owned_tables(), set()
    for name, tree in sources():
        for fn in ast.walk(tree):
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            text = ast.unparse(fn)
            reads = any(isinstance(c, ast.Call) and getattr(c.func, "attr", getattr(c.func, "id", "")) in ("select", "_select")
                        and any(isinstance(n, ast.Name) and n.id in owned for a in c.args for n in ast.walk(a))
                        for c in ast.walk(fn))
            if reads and "user_id" not in text:
                out.add(f"{name}:{fn.name}")
    return out


KNOWN_UNSCOPED: set[str] = {
    "arcana/repos/pg_clients_repo.py:_find_sync",
    "arcana/repos/pg_clients_repo.py:_get_object_photos_sync",
    "arcana/repos/pg_clients_repo.py:_select_clients_full",
    "arcana/repos/pg_grimoire_repo.py:_select_grimoire",
    "arcana/repos/pg_rituals_repo.py:_select_rituals",
    "arcana/repos/pg_sessions_repo.py:_get_mode_category_for_client_sync",
    "arcana/repos/pg_sessions_repo.py:_recent_areas_for_subject_sync",
    "arcana/repos/pg_sessions_repo.py:_set_props_sync",
    "arcana/repos/pg_works_repo.py:_release_auto_slot",
    "arcana/repos/pg_works_repo.py:_select_works",
    "arcana/repos/pg_works_repo.py:_set_deadline_sync",
    "arcana/repos/pg_works_repo.py:_set_props_sync",
    "core/auth_grants.py:_display_name_sync",
    "core/booking/repo.py:_get_by_link_sync",
    "core/booking/repo.py:_get_sync",
    "core/memory_search.py:_load",
    "core/repos/pg_cushion_repo.py:_increment_sync",
    "core/repos/pg_identity_repo.py:_get_all_sync",
    "core/repos/pg_identity_repo.py:_get_by_notion_id_sync",
    "core/repos/pg_identity_repo.py:_get_by_tg_id_sync",
    "core/repos/pg_memory_repo.py:_base_active_q",
    "core/repos/pg_memory_repo.py:_get_by_id_sync",
    "core/repos/pg_memory_repo.py:_update_fields_sync",
    "core/repos/pg_nexus_lists_repo.py:_ai_get_by_id_sync",
    "core/repos/pg_nexus_lists_repo.py:_ai_get_recurring_all_owners_sync",
    "core/repos/pg_nexus_lists_repo.py:_nl_get_by_id_sync",
    "core/repos/pg_nexus_lists_repo.py:_nl_get_recurring_all_owners_sync",
    "core/repos/pg_people_repo.py:_move_accounts",
    "core/repos/pg_people_repo.py:account_display_names",
    "core/repos/pg_people_repo.py:attach_accounts",
    "core/repos/pg_people_repo.py:refresh_related",
    "nexus/repos/pg_inbox_repo.py:_refresh",
    "nexus/repos/pg_inbox_repo.py:_select",
    "nexus/repos/pg_tasks_repo.py:_get_sync",
}


def test_the_tables_are_found():
    assert {"tasks", "notes", "nexus_budget", "nexus_lists", "booking"} <= owned_tables()


def test_the_first_rule_sees_a_filter_that_switches_off():
    assert switches(ast.parse("if user_id:\n    q = q.where(t.c.user_id == user_id)")) == {1}
    assert switches(ast.parse("q = q.where(t.c.user_id == require_owner(user_id))")) == set()


def test_no_owner_filter_switches_itself_off():
    assert switching_filters() == []


def test_no_new_read_of_an_owned_table_without_an_owner():
    assert sorted(unscoped() - KNOWN_UNSCOPED) == []


def test_the_list_of_old_places_only_shrinks():
    assert sorted(KNOWN_UNSCOPED - unscoped()) == [], "delete these from KNOWN_UNSCOPED"
