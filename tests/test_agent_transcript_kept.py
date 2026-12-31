"""The kept transcript of the agent (tests/test_agent_transcript.py) is not rewritten by accident.

The plan of the move (docs/specs/AGENT_ENGINE.md): the kept files are not regenerated in the pull requests that move code.
Rewriting them makes the transcript test green whatever the code does, so their content is sealed here. A deliberate change
of behaviour changes two places, the files and SEAL, and both are seen in the diff of the pull request. In a pull request
that moves the agent into `packages/` neither of them changes.
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path

KEPT = Path(__file__).parent / "agent_transcript"

SEAL = "72bf67d58db33b943ada7a9d8a61cde172d30ed0b6a93c9df0036e83d141243a"


def _seal() -> str:
    digest = hashlib.sha256()
    for path in sorted(p for p in KEPT.rglob("*") if p.is_file()):
        digest.update(path.relative_to(KEPT).as_posix().encode() + b"\0" + path.read_bytes() + b"\0")
    return digest.hexdigest()


def test_the_kept_transcript_is_the_sealed_one():
    now = _seal()
    assert now == SEAL, (
        "tests/agent_transcript was rewritten. If the behaviour of the agent is changed on purpose, read the diff of the "
        f"files and set SEAL = \"{now}\"; in a pull request that only moves code, put the files back.")


def test_ci_never_rewrites_the_transcript():
    assert not (os.environ.get("CI") and os.environ.get("AGENT_TRANSCRIPT_UPDATE"))
