"""#484: a parallel run (pytest-xdist) gives every process its own database and its own data/ folder; a serial run keeps one of each.

The two helpers are pure; the rest reads what `tests/conftest.py` set for THIS process, so it holds in both modes."""
from __future__ import annotations

import os
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

from core.data_paths import data_dir
from tests.conftest import worker_db_url

BASE = "postgresql+psycopg2://kai:test@127.0.0.1:5432/nexus_arcana_test"


def test_the_database_of_a_worker_is_a_copy_named_after_the_worker_and_still_ends_in_test():
    one, two = worker_db_url(BASE, "gw0"), worker_db_url(BASE, "gw1")
    assert urlsplit(one).path == "/nexus_arcana_gw0_test" and urlsplit(two).path == "/nexus_arcana_gw1_test"
    assert urlsplit(one)._replace(path="").geturl() == urlsplit(BASE)._replace(path="").geturl()      # same server, same credentials
    assert all(urlsplit(u).path.endswith("_test") for u in (one, two))                                # the guard of conftest still passes


def test_this_process_works_in_its_own_database():
    worker = os.environ.get("PYTEST_XDIST_WORKER")
    name = urlsplit(os.environ["DATABASE_URL"]).path
    assert name.endswith("_test")
    if worker:
        assert f"_{worker}_" in name and os.environ["TEST_DATABASE_URL"] == os.environ["DATABASE_URL"]
        assert name.count(worker) == 1                                   # the worker suffix is added once, not on every import of conftest
    else:
        assert name == urlsplit(os.environ["TEST_DATABASE_URL"]).path


def test_this_process_has_its_own_temporary_data_folder_not_the_one_of_the_repository():
    folder = Path(data_dir()).resolve()
    assert folder.is_dir() and folder != (Path(__file__).resolve().parent.parent / "data")
    assert folder.parent == Path(tempfile.gettempdir()).resolve() and folder.name.startswith("pytest-data-")
    worker = os.environ.get("PYTEST_XDIST_WORKER")
    assert (worker or "main") in folder.name


def test_the_clock_starts_every_test_at_the_same_instant():
    from datetime import datetime
    now = datetime.now()
    assert (now.year, now.month, now.day, now.hour) == (2026, 11, 18, 9) or os.environ.get("TEST_NOW") or os.environ.get("TEST_REAL_CLOCK")
