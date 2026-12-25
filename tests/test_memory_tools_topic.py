"""The topic «Инструменты и настройки» (#554): its rows, and who sees its facts. Invented facts only."""
import pytest
from sqlalchemy import text

from core.db import get_engine
from core.memory_mcp_scope import TopicScope, TrustedScope
from core.repos import pg_memory_taxonomy_repo

MARK = "test-tools-topic"


def wipe():
    with get_engine().begin() as c:
        c.execute(text("DELETE FROM memories WHERE user_id = :u"), {"u": MARK})


@pytest.fixture(autouse=True)
def clean():
    wipe()
    yield
    wipe()


def test_the_topic_is_about_the_owner_and_has_its_sections():
    mine = {code: s for code, s in pg_memory_taxonomy_repo.sections().items() if s.topic == "tools"}
    assert set(mine) == {"tools.services", "tools.setup", "tools.rules", "tools.places", "tools.general"}
    assert {s.subject for s in mine.values()} == {"self"} and mine["tools.rules"].kind == "rule"


def seen(scope) -> set:
    params: dict = {"u": MARK}
    cond = scope.sql(params, MARK)
    with get_engine().connect() as c:
        return {r[0] for r in c.execute(text(f"SELECT fact_text FROM memories WHERE user_id = :u {cond}"), params)}


def test_only_the_owners_own_agents_see_it_whatever_the_category():
    section = pg_memory_taxonomy_repo.sections()["tools.rules"].id
    with get_engine().begin() as c:
        for fact, sec in (("pull request сливается локально", section), ("любит зелёный чай", None)):
            c.execute(text("INSERT INTO memories (fact_text, category, user_id, review_status, source, section_id) "
                           "VALUES (:f, '🛒 Предпочтения', :u, 'confirmed', 'manual', :s)"), {"f": fact, "u": MARK, "s": sec})
    assert seen(TrustedScope.from_setting("")) == {"pull request сливается локально", "любит зелёный чай"}
    assert seen(TopicScope.from_setting("")) == {"любит зелёный чай"}
