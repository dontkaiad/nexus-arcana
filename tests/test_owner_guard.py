"""Every table with `user_id` is read for an owner (#367, #535).

Two rules over the whole code, found statically:
1. no filter that switches itself off: `if user_id: q = q.where(... user_id ...)` returns everybody's rows for an empty owner;
2. a function that reads or changes an owned table (query builder or raw SQL) names `user_id` somewhere. The old places
   that do not (by row id, jobs, shared dictionaries) are listed in KNOWN_UNSCOPED and KNOWN_UNSCOPED_WRITES, and the
   lists only shrink."""
import ast
import pathlib
import re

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


def owned_names() -> set[str]:
    """The SQL names of the same tables, for raw queries."""
    out = set()
    for _, tree in sources():
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and getattr(node.func, "attr", getattr(node.func, "id", "")) == "Table" and node.args \
                    and isinstance(node.args[0], ast.Constant) \
                    and any(isinstance(c, ast.Call) and c.args and isinstance(c.args[0], ast.Constant) and c.args[0].value == "user_id"
                            for c in node.args):
                out.add(node.args[0].value)
    return out


def changes_without_owner(fn, owned: set, raw) -> bool:
    """`update`/`delete` of an owned table, or raw SQL over one, in a function that never says `user_id`."""
    if "user_id" in ast.unparse(fn):
        return False
    for c in ast.walk(fn):
        if isinstance(c, ast.Constant) and isinstance(c.value, str) and raw.search(c.value):
            return True
        if not (isinstance(c, ast.Call) and getattr(c.func, "attr", getattr(c.func, "id", "")) in ("update", "delete", "_update", "_delete")):
            continue
        where = list(c.args) + ([c.func.value] if isinstance(c.func, ast.Attribute) else [])
        if any(getattr(n, "id", getattr(n, "attr", "")) in owned for a in where for n in ast.walk(a)):
            return True
    return False


def raw_sql(names: set):
    return re.compile(r"\b(?:FROM|JOIN|UPDATE|INTO)\s+(?:%s)\b" % "|".join(sorted(names)), re.I)


def unscoped_writes() -> set[str]:
    owned, raw = owned_tables(), raw_sql(owned_names())
    return {f"{name}:{fn.name}" for name, tree in sources() for fn in ast.walk(tree)
            if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)) and changes_without_owner(fn, owned, raw)}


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
    "arcana/repos/pg_clients_repo.py:_get_object_photos_sync",
    "arcana/repos/pg_clients_repo.py:_select_clients_full",
    "arcana/repos/pg_grimoire_repo.py:_select_grimoire",
    "arcana/repos/pg_rituals_repo.py:_select_rituals",
    "arcana/repos/pg_sessions_repo.py:_get_mode_category_for_client_sync",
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


KNOWN_UNSCOPED_WRITES: set[str] = {
    "arcana/repos/pg_clients_repo.py:_update_profile_sync",
    "arcana/repos/pg_rituals_repo.py:_archive_sync",
    "arcana/repos/pg_rituals_repo.py:_delete_sync",
    "arcana/repos/pg_rituals_repo.py:_mark_consumables_written_off_sync",
    "arcana/repos/pg_rituals_repo.py:_restore_sync",
    "arcana/repos/pg_rituals_repo.py:_set_props_sync",
    "arcana/repos/pg_rituals_repo.py:_set_result_sync",
    "arcana/repos/pg_rituals_repo.py:_set_work_id_sync",
    "arcana/repos/pg_rituals_repo.py:_update_photo_url_sync",
    "arcana/repos/pg_rituals_repo.py:_work_title",
    "arcana/repos/pg_sessions_repo.py:_archive_sync",
    "arcana/repos/pg_sessions_repo.py:_clear_session_summary_sync",
    "arcana/repos/pg_sessions_repo.py:_clear_theme_summary_sync",
    "arcana/repos/pg_sessions_repo.py:_set_outcome_sync",
    "arcana/repos/pg_sessions_repo.py:_set_photo_sync",
    "arcana/repos/pg_sessions_repo.py:_set_props_sync",
    "arcana/repos/pg_sessions_repo.py:_set_ritual_id_sync",
    "arcana/repos/pg_sessions_repo.py:_set_session_summary_sync",
    "arcana/repos/pg_sessions_repo.py:_set_subject_sync",
    "arcana/repos/pg_sessions_repo.py:_set_theme_summary_sync",
    "arcana/repos/pg_sessions_repo.py:_set_work_id_sync",
    "arcana/repos/pg_sessions_repo.py:_update_cards_sync",
    "arcana/repos/pg_sessions_repo.py:_update_interp_sync",
    "arcana/repos/pg_sessions_repo.py:_update_summary_sync",
    "arcana/repos/pg_works_repo.py:_clear",
    "arcana/repos/pg_works_repo.py:_mark_done_sync",
    "arcana/repos/pg_works_repo.py:_reschedule_cycle_sync",
    "arcana/repos/pg_works_repo.py:_set_deadline_sync",
    "arcana/repos/pg_works_repo.py:_set_props_sync",
    "arcana/repos/pg_works_repo.py:_set_reminder_sync",
    "arcana/repos/pg_works_repo.py:_set_repeat_fields_sync",
    "arcana/repos/pg_works_repo.py:_set_status_sync",
    "arcana/repos/pg_works_repo.py:clear_dates",
    "core/booking/linkage.py:_retime_sync",
    "core/booking/linkage.py:_retitle_sync",
    "core/booking/linkage.py:_set_block_link_sync",
    "core/booking/linkage.py:_unlink_block_sync",
    "core/booking/linkage.py:_unlink_sync",
    "core/booking/repo.py:_clear_work_sync",
    "core/booking/repo.py:_reschedule_sync",
    "core/booking/repo.py:_set_link_sync",
    "core/booking/repo.py:_set_note_sync",
    "core/booking/repo.py:_set_status_sync",
    "core/memory_look.py:_placement",
    "core/memory_search.py:_people_labels",
    "core/memory_search.py:_person_sql",
    "core/memory_shelf.py:_subject_sql",
    "core/name_mentions.py:named",
    "core/repos/pg_cats_repo.py:sync_norm",
    "core/repos/pg_cushion_repo.py:_increment_sync",
    "core/repos/pg_finance_repo.py:_ap_update_sync",
    "core/repos/pg_finance_repo.py:_nb_update_sync",
    "core/repos/pg_memory_consolidate_repo.py:_archive",
    "core/repos/pg_memory_proposals_repo.py:_restore",
    "core/repos/pg_memory_proposals_repo.py:index_rows",
    "core/repos/pg_memory_proposals_repo.py:rewrite",
    "core/repos/pg_memory_repo.py:_archive_sync",
    "core/repos/pg_memory_repo.py:_set_current_sync",
    "core/repos/pg_memory_repo.py:_update_fields_sync",
    "core/repos/pg_nexus_lists_repo.py:_ai_update_sync",
    "core/repos/pg_nexus_lists_repo.py:_nl_update_sync",
    "core/repos/pg_people_repo.py:_delete_person",
    "core/repos/pg_people_repo.py:_move_accounts",
    "core/repos/pg_people_repo.py:confirmed_facts",
    "core/repos/pg_people_repo.py:counts_for",
    "core/repos/pg_people_repo.py:list_facts",
    "core/repos/pg_people_repo.py:refresh_related",
    "core/repos/pg_people_repo.py:sync_norm",
    "nexus/repos/pg_agent_repo.py:forgotten",
    "nexus/repos/pg_inbox_repo.py:_refresh",
    "nexus/repos/pg_inbox_repo.py:claim_for_plan",
    "nexus/repos/pg_notes_repo.py:_archive_sync",
    "nexus/repos/pg_tasks_repo.py:_clear_reminder_sync",
    "nexus/repos/pg_tasks_repo.py:_set_cat_sync",
    "nexus/repos/pg_tasks_repo.py:_set_props_sync",
    "nexus/repos/pg_tasks_repo.py:_set_repeat_fields_sync",
    "nexus/repos/pg_tasks_repo.py:_set_status_sync",
}


def test_the_third_rule_sees_a_write_by_row_id():
    owned, raw = {"tasks"}, raw_sql({"tasks"})
    seen = lambda code: changes_without_owner(ast.parse(code).body[0], owned, raw)
    assert seen("def f(i):\n    c.execute(update(t.tasks).where(t.tasks.c.id == i))")
    assert seen("def f(i):\n    c.execute(tasks.delete().where(tasks.c.id == i))")
    assert seen("def f(i):\n    c.execute(text('DELETE FROM tasks WHERE id = :i'))")
    assert not seen("def f(i, user_id):\n    c.execute(update(tasks).where(tasks.c.user_id == user_id))")
    assert not seen("def f(d):\n    d.update(x=1)")


def test_no_new_change_of_an_owned_table_without_an_owner():
    assert sorted(unscoped_writes() - KNOWN_UNSCOPED_WRITES) == []


def test_the_list_of_old_writes_only_shrinks():
    assert sorted(KNOWN_UNSCOPED_WRITES - unscoped_writes()) == [], "delete these from KNOWN_UNSCOPED_WRITES"
