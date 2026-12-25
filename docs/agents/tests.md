# Tests: which ones, when

Part of [AGENTS.md](../../AGENTS.md): the rules that hold for every change are there.

### Tests: which ones, when

- **While working** run only the tests related to the change (`scripts/test.sh tests/test_x.py -q`, or `-k`): the files you touched and the callers
  found by `grep -rn "name" tests/`. A run of a few files is one process; it is fast.
- **The full run is CI's job.** It runs on the pull request (parallel, see below), and with no green CI there is no merge and no deploy. A full
  local run (`scripts/test.sh` with no paths) is mandatory **only** for a change to **migrations** or to **`tests/conftest.py`** (fixtures, the clock,
  the per-process database): those change what every test stands on.
- **After the reviewer's remarks** run locally only the tests of what was touched by the fix; CI repeats the rest.
- **CI on `main` after a merge stays**: the Deploy workflow starts from its green run.
- A change only in the Atelier (`miniapp/frontend/src/atelier/`, `core/obraz*`, `core/repos/*obraz*`, `miniapp/backend/routes/obraz.py`, their tests): locally
  `scripts/test.sh tests/test_obraz_*.py tests/test_atelier_*.py -q` and `cd miniapp/frontend && npm run lint && npm test && npm run build`.
- A change to the frontend: [miniapp/frontend/AGENTS.md](../../miniapp/frontend/AGENTS.md).
- If a test that you ran fails and it failed before your change, say so explicitly.

How the full run is parallel (`pytest-xdist`, `-n auto --dist loadfile`: one file stays in one process): every process works in **its own database** (a copy of
the migrated one, made by the controller: `CREATE DATABASE … TEMPLATE …`) and in **its own `DATA_DIR`**. So a test must not depend on the order of files or
on rows left by another file: it cleans what it counts (a test that reads a whole table owns the whole table), and it never takes an event loop that
an earlier test left (`async def` test, not `asyncio.get_event_loop()`). A test that fails only in a parallel run is **fixed, not skipped**; a test is never
marked `skip` for speed. The clock is frozen once per process and moved back to the default instant before each test (`tests/conftest.py`).
