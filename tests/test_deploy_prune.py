"""scripts/deploy.sh — the cleanup after `docker compose up -d`: build cache (age and size limit) and unnamed images, a failure never fails the deploy.

The tail of the script is cut out and run in bash with a fake `docker` and `timeout`: nothing real is touched."""
from __future__ import annotations

import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SCRIPT = (REPO / "scripts" / "deploy.sh").read_text()
UP = SCRIPT.rindex("\ndocker compose up -d\n")          # the command itself, not the comments that mention it
TAIL = SCRIPT[UP:]


def _run(tmp: Path, prune_fails: bool):
    b = tmp / "bin"
    b.mkdir()
    log = tmp / "calls.log"
    (b / "docker").write_text(f"""#!/bin/bash
echo "$*" >> {log}
case "$*" in *prune*) {'exit 1' if prune_fails else 'exit 0'} ;; esac
""")
    (b / "timeout").write_text("#!/bin/bash\nshift\nexec \"$@\"\n")
    for f in b.iterdir():
        f.chmod(0o755)
    r = subprocess.run(["bash", "-c", "set -euo pipefail\n" + TAIL], capture_output=True, text=True,
                       env={"PATH": f"{b}:/usr/bin:/bin", "HOME": str(tmp)})
    return r, log.read_text().splitlines()


def test_the_cleanup_limits_the_cache_by_age_and_size_and_removes_unnamed_images(tmp_path):
    r, calls = _run(tmp_path, prune_fails=False)
    assert r.returncode == 0 and "deploy done" in r.stdout
    assert calls == ["compose up -d", "builder prune --force --filter until=24h",
                     "builder prune --force --max-used-space 5gb", "image prune --force"]


def test_nothing_that_can_delete_named_images_or_data_is_used():
    code = "\n".join(line for line in SCRIPT.splitlines() if not line.lstrip().startswith("#"))
    assert "--volumes" not in code and "volume prune" not in code and "system prune" not in code
    assert "image prune --force -a" not in code and "image prune -a" not in code and "--all" not in code


def test_a_failed_cleanup_does_not_fail_the_deploy(tmp_path):
    r, calls = _run(tmp_path, prune_fails=True)
    assert r.returncode == 0 and "deploy done" in r.stdout
    assert "prune skipped: build cache\n" in r.stdout and "prune skipped: build cache size" in r.stdout and "prune skipped: images" in r.stdout


def test_the_cleanup_comes_after_up_and_before_the_done_line():
    assert UP < SCRIPT.index("builder prune") < SCRIPT.index("image prune") < SCRIPT.index("deploy done")
    assert SCRIPT.rstrip().splitlines()[-1].startswith('echo "deploy done')
