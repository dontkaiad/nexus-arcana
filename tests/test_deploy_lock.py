"""scripts/deploy.sh takes the lock it shares with the Atelier's deploy before it touches anything."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

SCRIPT = (Path(__file__).resolve().parent.parent / "scripts" / "deploy.sh").read_text()
BLOCK = SCRIPT[SCRIPT.index("set -euo pipefail"):SCRIPT.index("cd /home/kai")]


def _run(tmp_path, held: bool):
    flock = tmp_path / "flock"
    flock.write_text(f"#!/bin/sh\nexit {1 if held else 0}\n")
    flock.chmod(0o755)
    env = {**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}", "DEPLOY_LOCK": str(tmp_path / "lock")}
    return subprocess.run(["bash", "-c", BLOCK + "echo WENT-ON\n"], env=env, capture_output=True, text=True, timeout=30)


def test_a_free_lock_lets_the_deploy_go_on(tmp_path):
    assert "WENT-ON" in _run(tmp_path, held=False).stdout and (tmp_path / "lock").exists()


def test_a_held_lock_stops_it(tmp_path):
    done = _run(tmp_path, held=True)
    assert done.returncode != 0 and "WENT-ON" not in done.stdout and "another deploy" in done.stderr
