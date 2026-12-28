# Finance

## What lives here

Spending and income, the budget plan, debts, goals, the cushion. The cash of the practice is counted apart.

## Shelves

Operations, budget lines, debts, goals, cushion.

## Where it is

- `nexus_budget`, `arcana_pnl`: `amount`, `category`, `type_`, `date`, `user_id`
- `budget_lines`: `name`, `category`, `amount`, `is_active`
- `debts`, `goals`, `cushion`, `cushion_transactions`
- Service: `nexus`, `arcana`. Reads: `core/repos/pg_finance_repo.py`, `core/budget.py`, `core/cash_register.py`. Writes: `nexus/handlers/finance.py`, `core/payment.py`.
- Hosts, server paths and how to log in are in the private file of the owner's machine, not here.

## How to look

- The agent of the bot: `money` (kind `money`: `nexus/agent/money.py`) `ledger` (kind `debts`: `nexus/agent/ledger.py`, `core/finance_ledger.py`) and `plan` (kind `budget`: `nexus/agent/plan.py`), off until switched on; the rest of money goes the old way.
- Code: `core/repos/pg_finance_repo.py`, `core/payment.py:write_payment`.

```sql
SELECT date, category, type_ FROM nexus_budget WHERE user_id = :owner ORDER BY date DESC LIMIT 20
```

## Traps

- Real amounts never go to the repo, an issue or a commit message.
- Readings and rituals keep their money in their own row (`core/payment.py`).

## Full spec (only to change the model)

[FINANCE.md](../specs/FINANCE.md), [BUDGET.md](../specs/BUDGET.md), [CUSHION.md](../specs/CUSHION.md)
