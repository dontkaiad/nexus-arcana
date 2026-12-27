"""The order of Nexus handlers (#475): aiogram takes the first that fits, so a move of code between files must not reorder
them. Names only, not modules: a moved handler keeps its name and its place."""
from __future__ import annotations

import ast
import builtins
import importlib
import pathlib
import symtable

HANDLERS = pathlib.Path(__file__).resolve().parents[1] / "nexus" / "handlers"


def _order(router):
    """(router depth, event, handler name) in the order aiogram asks them."""
    out = []

    def walk(r, depth):
        for event, observer in r.observers.items():
            out.extend(f"{depth} {event} {h.callback.__name__}" for h in observer.handlers)
        for sub in r.sub_routers:
            walk(sub, depth + 1)

    walk(router, 0)
    return out


def test_the_order_of_nexus_handlers_is_pinned():
    from nexus import nexus_bot
    assert "\n".join(_order(nexus_bot.dp)) == EXPECTED.strip()


def test_every_name_taken_from_a_sister_module_of_handlers_exists():
    """A split module reaches what stayed as `finance.name` at run time only: a wrong name there fails in production, not
    at import."""
    missing = []
    for path in sorted(HANDLERS.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        sisters = {a.asname or a.name: a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)
                   and n.module == "nexus.handlers" for a in n.names}
        for n in ast.walk(tree):
            if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id in sisters:
                if not hasattr(importlib.import_module(f"nexus.handlers.{sisters[n.value.id]}"), n.attr):
                    missing.append(f"{path.name}:{n.lineno} {n.value.id}.{n.attr}")
    assert missing == []


def test_every_global_name_a_handler_module_reads_is_there():
    """A block moved to its own module without an import it needs fails only when the function runs."""
    def scopes(table):
        yield table
        for child in table.get_children():
            yield from scopes(child)

    missing = []
    for path in sorted(HANDLERS.glob("*.py")):
        name = "nexus.handlers" if path.stem == "__init__" else f"nexus.handlers.{path.stem}"
        module = importlib.import_module(name)
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source)
        bound = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)} \
            | {n.arg for n in ast.walk(tree) if isinstance(n, ast.arg)}        # a closure's name reads as global here
        for scope in scopes(symtable.symtable(source, str(path), "exec")):
            for s in scope.get_symbols():
                if s.is_referenced() and s.is_global() and not hasattr(module, s.get_name()) \
                        and not hasattr(builtins, s.get_name()) and s.get_name() not in bound:
                    missing.append(f"{path.name}: {s.get_name()}")
    assert sorted(set(missing)) == []


def test_no_function_hides_the_module_it_reads_from():
    """`tasks = await ...` in a function that also reads `tasks.helper` fails only when that line runs."""
    hidden = []
    for path in sorted(HANDLERS.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        sisters = {a.asname or a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)
                   and n.module == "nexus.handlers" for a in n.names}
        for fn in ast.walk(tree):
            if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                local = {n.id for n in ast.walk(fn) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)} \
                    | {n.arg for n in ast.walk(fn) if isinstance(n, ast.arg)}
                read = {n.value.id for n in ast.walk(fn) if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name)}
                hidden += [f"{path.name}:{fn.lineno} {x}" for x in sisters & local & read]
    assert hidden == []


EXPECTED = """
0 message cmd_start
0 message cmd_help
0 message cmd_tasks
0 message cmd_today
0 message cmd_notes
0 message cmd_memory
0 message cmd_adhd
0 message cmd_budget
0 message cmd_finance
0 message cmd_finance_stats
0 message cmd_stats
0 message set_tz
0 message cmd_care_period
0 message cmd_setmenu
0 message cmd_list
0 message cmd_rules
0 message cmd_unsorted
0 message cmd_grant
0 message handle_text
0 message handle_voice
0 message handle_photo
0 message handle_unauthorized
0 callback_query on_receipt
0 callback_query on_note_opt_callback
0 callback_query on_page_callback
0 callback_query on_arcana_choice
0 callback_query on_finance_clarify
0 callback_query on_unknown_clarify
0 error on_error
0 update _listen_update
1 callback_query task_subtask_cb
1 callback_query on_press
1 callback_query task_deadline_choice
1 callback_query task_refine_yes
1 callback_query task_refine_no
1 callback_query task_practice
1 callback_query task_personal
1 callback_query task_save
1 callback_query task_noremind
1 callback_query task_edit
1 callback_query task_undo
1 callback_query task_drop_yes
1 callback_query task_drop_no
1 callback_query task_cancel
1 callback_query task_ok_cb
1 callback_query task_complete
1 callback_query task_failed
1 callback_query task_wip
1 callback_query task_reschedule
1 callback_query task_done_select
1 callback_query cb_done_multi_toggle
1 callback_query cb_done_multi_confirm
1 callback_query cb_done_multi_cancel
1 callback_query on_task_expense
1 callback_query on_task_cross
1 callback_query on_task_cross_no
1 callback_query on_cushion_put
1 callback_query on_cushion_keep
1 callback_query on_windfall_all_cushion
1 callback_query on_windfall_close_debts
1 callback_query on_windfall_split
1 callback_query on_windfall_asis
1 callback_query on_windfall_skip
1 callback_query on_msg_hide
1 callback_query on_set_limit
1 callback_query on_stale_money_button
1 callback_query on_budget_change_strategy
1 callback_query on_budget_close
1 callback_query on_budget_accept
1 callback_query on_budget_recalc
1 callback_query on_budget_adjust
1 callback_query on_budget_payday_setup
1 callback_query on_budget_recalc_full
1 callback_query on_budget_variant_choice
1 callback_query on_budget_priority_goal
1 callback_query cb_mem_toggle
1 callback_query cb_mem_del_toggle
1 callback_query cb_mem_deactivate_selected
1 callback_query cb_mem_deactivate_all
1 callback_query cb_mem_reactivate_all
1 callback_query cb_mem_reactivate_selected
1 callback_query cb_mem_delete_selected
1 callback_query cb_mem_delete_all
1 callback_query cb_mem_cancel
1 callback_query cb_mem_auto_yes
1 callback_query cb_mem_auto_no
1 callback_query cb_memall
1 callback_query on_callback
1 callback_query _cb_mem_route
1 callback_query cb_mcp_mem_undo
1 callback_query cb_mcp_obs
1 callback_query cb_mcp_idea_undo
1 callback_query on_list_nav
1 callback_query on_list_toggle
1 callback_query on_checkout
1 callback_query on_remain_action
1 callback_query on_subtask_pick
1 callback_query on_subtask_cancel
1 callback_query on_complete_task
1 callback_query on_keep_task
1 callback_query on_list_remind
1 callback_query on_list_remind_no
1 callback_query on_list_to_inv
1 callback_query on_list_to_inv_no
1 callback_query on_skip_expiry
1 callback_query on_list_to_buy
1 callback_query on_list_cross
1 callback_query on_list_cross_no
1 callback_query on_mcp_lists_undo
1 callback_query on_button
1 callback_query on_offer
1 callback_query on_save
1 callback_query on_cancel
1 callback_query on_mcp_undo
"""
