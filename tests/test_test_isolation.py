"""tests/test_test_isolation.py — прогон не видит рабочую базу и .env (см. начало tests/conftest.py)."""
import os

import dotenv


def test_database_is_a_test_one():
    assert os.environ["DATABASE_URL"].rsplit("/", 1)[-1].endswith("_test")


def test_repo_env_file_is_not_read():
    assert dotenv.load_dotenv() is False
    assert dotenv.dotenv_values(".env") == {}
    assert os.environ["ANTHROPIC_API_KEY_TOOLS"] == ""
