"""#544: the authors of quotes come back to facts the memory cleanup made. Fictional owner and facts."""
from __future__ import annotations

import pytest
from sqlalchemy import text

from core.db import get_engine
from scripts import restore_quote_authors as script

MARK, OTHER = "test-quote-authors", "test-quote-authors-other"


def run(sql, **params):
    with get_engine().begin() as c:
        result = c.execute(text(sql), params)
        return result.all() if result.returns_rows else None


@pytest.fixture(autouse=True)
def clean(monkeypatch, tmp_path):
    monkeypatch.setattr(script, "_manifest_dir", lambda: str(tmp_path))

    def wipe():
        for table in ("memory_cleanup_groups", "memories"):          # the source rows go with their facts (cascade)
            run(f"DELETE FROM {table} WHERE user_id IN (:a, :b)", a=MARK, b=OTHER)
    wipe()
    yield
    wipe()


def fact(text_, *, user=MARK, source="auto", source_row=False, **cols):
    cols = {"fact_text": text_, "key_name": text_, "category": "🐾 Коты", "user_id": user, "source": source, **cols}
    names = ", ".join(cols)
    new = run(f"INSERT INTO memories ({names}) VALUES ({', '.join(':' + n for n in cols)}) RETURNING id", **cols)[0].id
    if source_row:
        run("INSERT INTO fact_sources (fact_id, user_id, quote) VALUES (:f, :u, :q)", f=new, u=user, q=cols.get("source_quote"))
    return new


def result(text_="Тучка любит дождь", quote="дождь люблю", **cols):
    return fact(text_, source="memory_cleanup", source_quote=quote, source_row=True, **cols)


def original(into, quote="дождь люблю", author="partner", **cols):
    return fact(f"оригинал {into} {quote} {author}", source_quote=quote, quote_author=author, source_platform="tg",
                source_chat_id=5, merged_into=into, is_archived=True, **cols)


def columns(fact_id):
    return tuple(run("SELECT quote_author, source_platform, source_chat_id FROM memories WHERE id = :i", i=fact_id)[0])


def source_row(fact_id):
    return tuple(run("SELECT quote_author, platform, chat_id FROM fact_sources WHERE fact_id = :i", i=fact_id)[0])


def test_apply_writes_author_platform_and_chat_to_both_places_and_undo_takes_them_back():
    new = result()
    original(new)
    before = run("SELECT fact_text, source_quote, updated_at FROM memories WHERE id = :i", i=new)[0]
    assert script.main([]) == 0 and columns(new) == (None, None, None)                # a dry run writes nothing
    assert script.apply()["counts"]["restored"] == 1
    assert columns(new) == source_row(new) == ("partner", "tg", 5)
    assert run("SELECT fact_text, source_quote, updated_at FROM memories WHERE id = :i", i=new)[0] == before
    assert script.undo() == 1
    assert columns(new) == source_row(new) == (None, None, None)


def test_the_author_is_taken_only_from_what_the_fact_was_made_of_with_the_same_quote():
    other_quote, unrelated, foreign, two = result("а"), result("б", "снег"), result("в", "град"), result("г", "туман")
    original(other_quote, quote="совсем другая цитата")
    fact("посторонний", source_quote="снег", quote_author="kai")                     # the same words, not an original
    original(foreign, quote="град", user=OTHER)
    original(two, quote="туман", author="kai")
    original(two, quote="туман", author="partner")
    counts = script.apply()["counts"]
    assert counts == {"without_author": 4, "not_restorable": 3, "ambiguous": 1}
    assert all(columns(i) == (None, None, None) for i in (other_quote, unrelated, foreign, two))


def test_a_part_of_a_split_card_is_reached_through_the_card():
    part = result()
    source = fact("целый факт", source_quote="дождь люблю", quote_author="kai", is_archived=True)
    run("INSERT INTO memory_cleanup_groups (user_id, fact_ids, summary, category, status, undo_state) VALUES "
        "(:u, ARRAY[CAST(:s AS bigint)], 'x', 'y', 'accepted', CAST(:st AS jsonb))", u=MARK, s=source, st=f'{{"created": [{part}]}}')
    script.apply()
    assert columns(part) == ("kai", None, None)


def test_a_fact_that_already_has_an_author_is_left_alone():
    new = result(quote_author="kai")
    original(new)
    assert script.apply()["counts"] == {} and columns(new) == ("kai", None, None)


def test_an_author_that_only_the_source_row_has_still_reaches_the_fact():
    new = result()
    run("UPDATE fact_sources SET quote_author = 'partner', platform = 'tg', chat_id = 5 WHERE fact_id = :f", f=new)
    assert script.apply()["counts"]["restored"] == 1
    assert columns(new) == source_row(new) == ("partner", "tg", 5)
    script.undo()
    assert columns(new) == (None, None, None) and source_row(new) == ("partner", "tg", 5)


def test_the_read_back_tells_a_fact_that_did_not_take_the_values():
    new = result()
    original(new)
    changes = script.apply()["changes"]
    assert script.verify(changes) == (1, 0)
    run("UPDATE memories SET quote_author = 'kai' WHERE id = :i", i=new)
    assert script.verify(changes) == (0, 1)
