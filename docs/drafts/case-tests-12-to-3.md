# Draft: tests from 12 minutes to 3

**What happened.** The full run was one process, 8-12 minutes in CI and about 8 locally, repeated 3-5 times per task (#484).

**Why.** Besides being serial: the clock was frozen anew for each of 7000 tests, about a fifth of the whole time, and an
unmocked model call waited through retry pauses (pull request #485).

**What was chosen.** First a measurement, then `pytest-xdist`: every process has its own database and data directory, the
clock is frozen once per process, an unmocked model call fails at once.

**Rejected.** Skipping slow tests: the acceptance rule was that the number of tests does not go down.

| Number | Before | After | Source |
|---|---|---|---|
| Full run, same machine, same 7076 tests | 7:42 | 1:54-2:40 | pull request #485 |
| Full run in CI | 8-12 min | under 3 min | #484, commit `1f3195a6` |
| Tests | 7076 | 7080, none skipped | pull request #485 |
