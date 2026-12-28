"""Dockerfile of the bots copies an explicit list: nothing the code needs may be left out, pictures go in once (#556)."""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

from core import preprocess
from miniapp.backend import tarot

REPO = Path(__file__).resolve().parent.parent
RUNTIME = (REPO / "Dockerfile").read_text(encoding="utf-8").split("AS frontend", 1)[1].split("FROM python", 1)[1]
SOURCES = [src for line in RUNTIME.splitlines() if line.startswith("COPY ") and "--from=" not in line
           for src in line.split()[1:-1]]
NOT_IN_IMAGE = {"tests", "docs", "zarya"}      # never imported by Nexus or Arcana (zarya has its own image)


def _copied(path: Path) -> bool:
    rel = path.resolve().relative_to(REPO).as_posix()
    return any(rel == s or rel.startswith(s.rstrip("/") + "/") for s in SOURCES)


def test_every_tracked_python_file_is_in_the_image():
    files = subprocess.run(["git", "ls-files", "*.py"], cwd=REPO, capture_output=True, text=True, check=True).stdout.split()
    missing = [f for f in files if f.split("/")[0] not in NOT_IN_IMAGE and not _copied(REPO / f)]
    assert missing == []


def test_the_deck_registries_read_at_run_time_are_in_the_image():
    assert _copied(tarot._DECKS_JSON) and tarot.load_decks()
    assert _copied(Path(preprocess.__file__).parent.parent / "deck_cards.json")


def test_the_whole_tree_is_not_copied_and_pictures_come_first():
    assert "." not in SOURCES
    public = RUNTIME.index("COPY miniapp/frontend/public ./miniapp/frontend/dist")
    assert public < RUNTIME.index("pip install") < RUNTIME.index("COPY --from=frontend") < RUNTIME.index("COPY core ")
    assert "RUN SKIP_PUBLIC_COPY=1 npm run build" in (REPO / "Dockerfile").read_text(encoding="utf-8")
    assert "copyPublicDir: !process.env.SKIP_PUBLIC_COPY" in (REPO / "miniapp/frontend/vite.config.js").read_text(encoding="utf-8")


@pytest.mark.parametrize("name", ["Dockerfile", "zarya/Dockerfile"])
def test_the_packages_of_this_repo_are_there_before_pip(name):
    """requirements.txt installs ./packages/…: an image that installs it has to copy them first, or the deploy fails."""
    body = (REPO / name).read_text(encoding="utf-8")
    assert "\n./packages/" in (REPO / "requirements.txt").read_text(encoding="utf-8")
    assert re.search(r"^COPY packages/? ./packages/?$", body, re.M)
    assert body.index("COPY packages") < body.index("pip install")


def test_a_commit_in_zarya_leaves_the_image_of_nexus_and_arcana():
    """No code of theirs imports Zarya, the image does not copy it, and the stamp of the image skips its commits."""
    files = subprocess.run(["git", "ls-files", "*.py"], cwd=REPO, capture_output=True, text=True, check=True).stdout.split()
    importing = re.compile(r"^\s*(?:from|import)\s+zarya\b", re.M)
    assert [f for f in files if _copied(REPO / f) and importing.search((REPO / f).read_text(encoding="utf-8"))] == []
    assert not any(s.startswith("zarya") for s in SOURCES)
    script = (REPO / "scripts" / "deploy.sh").read_text(encoding="utf-8")
    assert "GIT_SHA=$(git log -1 --format=%h -- . ':(exclude)zarya')" in script
    assert "GIT_SUBJECT=$(git log -1 --format=%s -- . ':(exclude)zarya')" in script
