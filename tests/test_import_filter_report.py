"""#489: the read-only count of imported facts the filter would refuse. Numbers only; fictional owner and facts."""
from __future__ import annotations

from sqlalchemy import delete, insert, text

from core.db import get_engine
from core.repos.memories_table import memories
from scripts import import_filter_report as rep

MARK = "test-import-filter-report"


def _fact(fact, quote, *, source="import_claude", platform=None, status="pending", user=MARK):
    with get_engine().begin() as c:
        i = c.execute(insert(memories).values(
            fact_text=fact, key_name=f"k-{fact}", category="🛒 Предпочтения", user_id=user, source=source,
            review_status="confirmed" if status == "confirmed" else "pending", is_archived=status == "archived").returning(memories.c.id)).scalar_one()
        c.execute(text("INSERT INTO fact_sources (user_id, fact_id, quote, platform) VALUES (:u, :f, :q, :p)"),
                  {"u": user, "f": i, "q": quote, "p": platform})
    return i


def _wipe():
    with get_engine().begin() as c:
        c.execute(text("DELETE FROM fact_sources WHERE user_id = :u"), {"u": MARK})
        c.execute(delete(memories).where(memories.c.user_id == MARK))


def test_it_counts_by_group_status_and_reason_and_changes_nothing(capsys, monkeypatch):
    _wipe()
    try:
        _fact("любит зелёный чай", "люблю чай")
        _fact("ходит к гинекологу", "была у гинеколога")
        _fact("Маше 27 лет", "Маше 27 лет", source="import_chatgpt", status="confirmed")
        _fact("рисует акварелью", "рисую", source="auto", platform="tg")
        _fact("хочет умереть", "хочу умереть", source="auto", platform="tg", status="confirmed")
        _fact("любит сметану", None)                                      # no quote: counted apart
        _fact("сдала мазок", "сдала мазок", status="archived")            # archived: not counted
        _fact("любит ромашки", "люблю ромашки", source="auto")           # a bot fact: not a chat fact
        with get_engine().connect() as c:
            before = c.execute(text("SELECT count(*) FROM memories WHERE user_id = :u"), {"u": MARK}).scalar()
            data = rep.count(c, MARK)
        assert data["exports"]["pending"] == {"total": 3, "sexual": 1, "no_quote": 1}
        assert data["exports"]["confirmed"] == {"total": 1, "identity": 1}
        assert data["people_chats"]["pending"] == {"total": 1}
        assert data["people_chats"]["confirmed"] == {"total": 1, "self_harm": 1}
        assert rep.render(data)[-1] == "итого: всего 6, фильтр отсёк бы 4 (self_harm: 1, sexual: 1, identity: 1, no_quote: 1)"
        assert rep.main(["--user-id", MARK]) == 0
        out = capsys.readouterr().out
        for secret in ("гинеколог", "27", "умереть", "чай", "сметан", "акварел"):
            assert secret not in out
        assert "READ ONLY" in out
        with get_engine().connect() as c:
            assert c.execute(text("SELECT count(*) FROM memories WHERE user_id = :u"), {"u": MARK}).scalar() == before
    finally:
        _wipe()
