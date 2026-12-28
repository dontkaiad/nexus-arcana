# Tests: which ones, when

Part of [AGENTS.md](../../AGENTS.md): the rules that hold for every change are there.

### Tests: which ones, when

- **While working** run only the tests related to the change (`scripts/test.sh tests/test_x.py -q`, or `-k`): the files you touched and the callers
  found by `grep -rn "name" tests/`. A run of a few files is one process; it is fast.
- **Guards go with them.** Some tests read the sources and documents of the whole repository instead of importing a module, so
  `grep -rn "name" tests/` does not find them, and CI is where they fail. Run them together with the related tests:

  ```
  scripts/test.sh -q \
  tests/test_agent_brain.py tests/test_agent_docs.py tests/test_agent_transcript_kept.py \
  tests/test_arcana_gate_boundary.py \
  tests/test_buttons_real_message.py tests/test_categories.py tests/test_cats_boundary.py \
  tests/test_cushion_no_auto_credit.py tests/test_docker_image.py tests/test_handler_order.py \
  tests/test_layers.py tests/test_llm_backup.py tests/test_llm_retry.py \
  tests/test_memory_insert_guard.py tests/test_memory_legacy_columns_guard.py tests/test_memory_lock.py \
  tests/test_models_audit.py tests/test_money_explicit_only.py tests/test_nexus_short_records.py \
  tests/test_owner_chat.py tests/test_owner_guard.py tests/test_persistent_dbs.py \
  tests/test_react_valid_emoji.py tests/test_self_gender.py tests/test_tasks_write_guard.py \
  tests/test_temperature_audit.py tests/test_work_done_booking.py tests/test_zarya_boundary.py \
  tests/test_zarya_build_inputs.py \
  <your tests>
  ```

  A new test that walks the tree (`rglob`, `os.walk`, `git ls-files`) goes into this list.
  `tests/test_agent_transcript.py` is run too after a change of the agent, its prompt and tools, the module map or a write
  the agent reaches: it compares with a kept transcript.
- **They passed: stop.** Nothing green is run a second time, nothing extra is run «to be sure». The same holds for every sub-agent.
- **The full run is CI's job** (parallel, see below): with no green CI there is no deploy. Nobody runs everything locally, a change of a migration or of
  `tests/conftest.py` included: there run the tests of that migration or fixture, and CI shows the rest.
- **After the reviewer's remarks** run locally only the tests of what was touched by the fix; CI repeats the rest.
- **CI on `main` after a merge stays**: the Deploy workflow starts from its green run.
- A change to the frontend: [miniapp/frontend/AGENTS.md](../../miniapp/frontend/AGENTS.md).
- If a test that you ran fails and it failed before your change, say so explicitly.

How the full run is parallel (`pytest-xdist`, `-n auto --dist loadfile`: one file stays in one process): every process works in **its own database** (a copy of
the migrated one, made by the controller: `CREATE DATABASE … TEMPLATE …`) and in **its own `DATA_DIR`**. So a test must not depend on the order of files or
on rows left by another file: it cleans what it counts (a test that reads a whole table owns the whole table), and it never takes an event loop that
an earlier test left (`async def` test, not `asyncio.get_event_loop()`). A test that fails only in a parallel run is **fixed, not skipped**; a test is never
marked `skip` for speed. The clock is frozen once per process and moved back to the default instant before each test (`tests/conftest.py`).
