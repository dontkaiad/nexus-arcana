"""tests/test_data_export.py — выгрузка всех данных владельца и импорт в пустую базу (issue #386, ADR-0051).

База настоящая (TEST_DATABASE_URL). Для круга «выгрузить → импортировать → выгрузить» поднимается вторая, пустая база с миграциями.
Все данные вымышленные.
"""
from __future__ import annotations

import io
import json
import os
import re
import stat
import subprocess
import sys
import tarfile
from datetime import date, datetime, time, timezone
from decimal import Decimal
from urllib.parse import urlsplit, urlunsplit

import pytest
from sqlalchemy import create_engine, text

from core import data_export as de
from core.db import get_engine

OWNER, OTHER = "test-export-owner", "test-export-other"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TAG_OWN = "🧪 Своя метка экспорта"
UTC = timezone.utc


# ── посев ─────────────────────────────────────────────────────────────────────

def ins(conn, table, ret="id", **vals):
    cols = list(vals)
    marks = []
    params = {}
    for c in cols:
        v = vals[c]
        if isinstance(v, (dict, list)) and (isinstance(v, dict) or (v and isinstance(v[0], dict))):
            marks.append(f"CAST(:{c} AS jsonb)")
            params[c] = json.dumps(v, ensure_ascii=False)
        else:
            marks.append(f":{c}")
            params[c] = v
    sql = f'INSERT INTO "{table}" ({", ".join(chr(34) + c + chr(34) for c in cols)}) VALUES ({", ".join(marks)})'
    if ret:
        return conn.execute(text(sql + f' RETURNING "{ret}"'), params).scalar()
    conn.execute(text(sql), params)
    return None


@pytest.fixture(autouse=True)
def _atelier(tmp_path, monkeypatch):
    """The export asks the Atelier for its own data: a fake one here."""
    from core import atelier
    from core.atelier.api import ApiAtelier
    from tests._atelier_fake import READ, WRITE, FakeAtelier
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    atelier.set_gateway(ApiAtelier("http://atelier.test", READ, WRITE, OWNER, transport=FakeAtelier().transport))
    yield
    atelier.set_gateway(None)


def seed(conn, uid: str, tag: str) -> dict:
    """Строки во многих таблицах: ссылки, самоссылки, массивы, jsonb, числа с хвостом, время, юникод, свой тег."""
    ids = {}
    ids["me"] = ins(conn, "people", user_id=uid, name=f"Кай {tag}", is_self=True, aliases=["Кай"], aliases_norm=["кай"])
    ids["masha"] = ins(conn, "people", user_id=uid, name=f"Маша {tag}", relation="friend", about="любит чай «с мятой»",
                       birthday=date(1990, 5, 17), aliases=["Маша"], aliases_norm=["маша"])
    ids["account"] = ins(conn, "person_accounts", user_id=uid, person_id=ids["masha"], platform="tg", external_id=900000 + len(tag))
    ins(conn, "people_alias_ok", person_a=min(ids["masha"], ids["me"]), person_b=max(ids["masha"], ids["me"]), alias_key=f"k-{tag}", ret=None)
    ids["tucha"] = ins(conn, "cats", user_id=uid, name=f"Тучка {tag}", aliases=["Туча"], aliases_norm=["туча"])
    ids["weight"] = ins(conn, "cat_weights", user_id=uid, cat_id=ids["tucha"], weighed_on=date(2026, 11, 1), grams=4200)
    ids["m1"] = ins(conn, "memories", user_id=uid, fact_text=f"Любит чай с мятой {tag}\nвторая строка «ёлка» \"кавычки\"", category="🛒 Предпочтения",
                    source="manual", person_id=ids["masha"], review_status="confirmed", key_name=f"person_x_{tag}")
    ids["m2"] = ins(conn, "memories", user_id=uid, fact_text=f"Тучка спит на подоконнике {tag}", source="mcp_observation", cat_id=ids["tucha"],
                    review_status="pending")
    ids["m3"] = ins(conn, "memories", user_id=uid, fact_text="", source="mcp_observation", review_status="rejected", key_name=f"tomb_{tag}")
    ids["m4"] = ins(conn, "memories", user_id=uid, fact_text=f"Дубль {tag}", source="auto", is_archived=True, merged_into=ids["m1"],
                    review_status="confirmed")
    ins(conn, "mcp_memory_writes", user_id=uid, memory_id=ids["m1"], op="created", fact_after="x", prev={"a": 1.50, "b": [1, 2], "ключ": None})
    ins(conn, "memory_dedup_dismissed", user_id=uid, a=ids["m1"], b=ids["m2"], ret=None)
    ids["t1"] = ins(conn, "tasks", user_id=uid, title=f"Купить корм {tag}", status_id=1)
    ids["t2"] = ins(conn, "tasks", user_id=uid, title=f"Подзадача {tag}", status_id=1, parent_task_id=ids["t1"])
    ins(conn, "task_completions", task_id=ids["t1"], done_at=datetime(2026, 11, 2, 8, 30, 15, 123456, tzinfo=UTC), done_by="x")
    ins(conn, "task_overrides", task_id=ids["t1"], cycle_due=datetime(2026, 11, 3, tzinfo=UTC), new_due=datetime(2026, 11, 4, tzinfo=UTC), ret=None)
    ins(conn, "care_alerts", task_id=ids["t1"], cycle_due=datetime(2026, 11, 3, tzinfo=UTC), ret=None)
    ins(conn, "care_periods", user_id=uid, starts_on=date(2026, 10, 1), ends_on=date(2026, 10, 5))
    ids["n1"] = ins(conn, "notes", user_id=uid, title=f"Заметка про карты {tag}", date=date(2026, 11, 5))
    conn.execute(text("INSERT INTO note_tags (code) SELECT :c WHERE NOT EXISTS (SELECT 1 FROM note_tags WHERE code = :c)"), {"c": TAG_OWN})
    for code in (TAG_OWN, "💡 Идея"):
        tid = conn.execute(text("SELECT id FROM note_tags WHERE code = :c"), {"c": code}).scalar()
        if tid is None:
            tid = conn.execute(text("INSERT INTO note_tags (code) VALUES (:c) RETURNING id"), {"c": code}).scalar()
        ins(conn, "note_tag_map", note_id=ids["n1"], tag_id=tid, ret=None)
    ins(conn, "mcp_note_writes", user_id=uid, note_id=ids["n1"])
    ids["c1"] = ins(conn, "clients", user_id=uid, name=f"Игорь {tag}", person_id=ids["masha"])
    ids["w1"] = ins(conn, "works", user_id=uid, title=f"Работа {tag}", client_id=ids["c1"], status_id=1)
    ids["r1"] = ins(conn, "rituals", user_id=uid, title=f"Ритуал {tag}", client_id=ids["c1"], price=Decimal("1500.50"), paid=Decimal("500"))
    ids["r2"] = ins(conn, "rituals", user_id=uid, title=f"Ритуал без клиента {tag}", work_id=ids["w1"])
    ids["session"] = ins(conn, "sessions", user_id=uid, title=f"Расклад {tag}", client_id=ids["c1"], ritual_id=ids["r1"], subject_id=ids["m1"],
        occurred_at=date(2026, 11, 6), amount=Decimal("2000.00"), cards="Шут, Маг")
    ids["grimoire"] = ins(conn, "grimoire_entries", user_id=uid, title=f"Запись {tag}", text="текст")
    ids["list"] = ins(conn, "nexus_lists", user_id=uid, name=f"Молоко {tag}", list_type="🛒 Покупки", quantity=Decimal("2.5"))
    ids["inv"] = ins(conn, "arcana_inventory", user_id=uid, name=f"Свеча {tag}", list_type="🕯️ Расходники", quantity=Decimal("3"))
    ins(conn, "nexus_budget", user_id=uid, description=f"Корм {tag}", amount=Decimal("1234.50"), category="🐾 Коты", type_="expense", date=date(2026, 11, 7))
    ins(conn, "arcana_pnl", user_id=uid, description=f"Расклад {tag}", amount=Decimal("100.10"), category="x", type_="income", date=date(2026, 11, 7))
    ins(conn, "debts", user_id=uid, name=f"Долг {tag}", amount=Decimal("10.00"), kind="i_owe")
    ins(conn, "goals", user_id=uid, name=f"Цель {tag}", target=Decimal("100000.00"))
    ins(conn, "cushion", user_id=uid, balance=Decimal("5.25"))
    ins(conn, "cushion_transactions", user_id=uid, amount=Decimal("-3.75"), source="manual")
    ids["mt"] = ins(conn, "booking_meeting_type", user_id=uid, context="friends", slug=f"coffee-{tag}", title="Кофе")
    ids["booking"] = ins(conn, "booking", user_id=uid, context="friends", meeting_type_id=ids["mt"], start_at=datetime(2026, 12, 1, 10, tzinfo=UTC),
        end_at=datetime(2026, 12, 1, 11, tzinfo=UTC), token=f"SECRET-BOOKING-TOKEN-{tag}", requester_name="Гость", status="confirmed", source="web")
    ids["window"] = ins(conn, "booking_availability", user_id=uid, context="friends", weekday=2, start_time=time(9, 0), end_time=time(17, 30))
    ids["block"] = ins(conn, "booking_block", user_id=uid, start_at=datetime(2026, 12, 2, tzinfo=UTC), end_at=datetime(2026, 12, 3, tzinfo=UTC))
    ids["src"] = ins(conn, "obraz_sources", user_id=uid, origin="file", title="src", raw_text="raw", content_hash=f"h-{tag}", priority=1)
    ids["it"] = ins(conn, "obraz_items", user_id=uid, type="clothing", name=f"Свитер {tag}", seasons=["winter", "autumn"],
                    purchase_price=Decimal("199.90"), source_id=ids["src"])
    ids["look"] = ins(conn, "obraz_looks", user_id=uid, title=f"Образ {tag}", attrs={"w": 1.50, "tags": ["a", "б"]})
    ins(conn, "obraz_look_items", user_id=uid, look_id=ids["look"], item_id=ids["it"])
    ids["mtype"] = ins(conn, "obraz_measure_types", user_id=uid, name=f"Своя мерка {tag}", unit="см")
    seeded_type = conn.execute(text("SELECT min(id) FROM obraz_measure_types WHERE user_id IS NULL")).scalar()
    ins(conn, "body_measurements", user_id=uid, measured_on=date(2026, 11, 8), metric="waist", value=Decimal("70.5"), unit="см", type_id=seeded_type)
    ins(conn, "body_measurements", user_id=uid, measured_on=date(2026, 11, 9), metric="own", value=Decimal("12"), unit="см", type_id=ids["mtype"])
    ins(conn, "core_identity", user_id=uid, notion_id=f"n-{tag}", tg_id=770000000 + ord(tag), name="Кай", ret=None)
    return ids


def _wipe(conn, uids):
    schema = de.load_schema(conn)
    kinds = de.classify(schema)
    for name in reversed(de.insert_order(kinds, schema)):
        if kinds[name] in ("owner", "child", "mixed"):
            where = '"user_id" = :uid' if kinds[name] == "mixed" else de.scope_sql(name, kinds, schema)      # посеянные миграцией строки не трогаем
            for uid in uids:
                conn.execute(text(f'DELETE FROM "{name}" WHERE {where}'), {"uid": uid})
    conn.execute(text("DELETE FROM note_tags WHERE code = :c"), {"c": TAG_OWN})


@pytest.fixture()
def seeded():
    eng = get_engine()
    with eng.begin() as c:
        _wipe(c, (OWNER, OTHER))
        mine = seed(c, OWNER, "A")
        theirs = seed(c, OTHER, "B")
    yield mine, theirs
    with eng.begin() as c:
        _wipe(c, (OWNER, OTHER))


def export_bytes(engine, uid) -> bytes:
    buf = io.BytesIO()
    de.export_archive(engine, uid, buf)
    return buf.getvalue()


def files(blob: bytes) -> dict:
    with tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz") as t:
        return {m.name: t.extractfile(m).read() for m in t.getmembers() if m.isfile()}


# ── вторая, пустая база для импорта ───────────────────────────────────────────

@pytest.fixture(scope="module")
def scratch_url():
    base = os.environ["TEST_DATABASE_URL"]
    parts = urlsplit(base)
    name = f"exp_rt_{os.getpid()}_test"
    admin = create_engine(urlunsplit(parts._replace(path="/postgres")), isolation_level="AUTOCOMMIT")
    url = urlunsplit(parts._replace(path="/" + name))
    with admin.connect() as c:
        c.execute(text(f'DROP DATABASE IF EXISTS "{name}"'))
        c.execute(text(f'CREATE DATABASE "{name}"'))
    env = {**os.environ, "DATABASE_URL": url}
    subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=ROOT, env=env, check=True, capture_output=True)
    yield url
    with admin.connect() as c:
        c.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    admin.dispose()


@pytest.fixture()
def empty_db(scratch_url):
    eng = create_engine(scratch_url)
    with eng.begin() as c:
        _wipe(c, (OWNER, OTHER))
    yield eng
    with eng.begin() as c:
        _wipe(c, (OWNER, OTHER))
    eng.dispose()


# ── классификация таблиц ──────────────────────────────────────────────────────

def test_every_table_of_the_schema_is_classified_and_the_lists_name_real_tables():
    with get_engine().connect() as c:
        schema = de.load_schema(c)
        kinds = de.classify(schema)
    excluded = de.excluded_reasons(schema)                                   # включая *_bak, которые другие тесты и прод оставляют в базе
    assert set(kinds) | set(excluded) == set(schema)                         # ни одной таблицы вне классов
    assert not set(kinds) & set(excluded) and set(de.EXCLUDED) <= set(schema)
    owners = {n for n, k in kinds.items() if k in ("owner", "mixed")}
    assert owners == {n for n, t in schema.items() if t.has_user_id and n not in excluded}


def test_a_new_table_nobody_classified_fails_the_export_loudly(monkeypatch):
    with get_engine().connect() as c:
        schema = de.load_schema(c)
    schema["brand_new_table"] = de.Table("brand_new_table", [de.Column("id", "int8", False, False)], ["id"])
    with pytest.raises(de.ExportError, match="brand_new_table"):
        de.classify(schema)
    schema["brand_new_table"] = de.Table("brand_new_table", [de.Column("id", "int8", False, False), de.Column("user_id", "text", False, False)], ["id"])
    assert de.classify(schema)["brand_new_table"] == "owner"                 # с user_id входит сама: потерять нельзя


def test_a_column_that_looks_like_a_secret_stops_the_export():
    with get_engine().connect() as c:
        schema = de.load_schema(c)
    schema["people"].columns.append(de.Column("api_key", "text", False, False))
    with pytest.raises(de.ExportError, match="api_key"):
        de.classify(schema)


def test_no_exported_column_name_looks_like_a_secret_and_the_known_secret_is_redacted():
    with get_engine().connect() as c:
        schema = de.load_schema(c)
        kinds = de.classify(schema)
    for name in kinds:
        assert not [c.name for c in schema[name].exported_columns if de.SECRET_COLUMN.search(c.name)]
    assert [c.name for c in schema["booking"].dropped_columns] == ["token"]
    assert [c.name for c in schema["memories"].dropped_columns] == ["embedding", "fts"]


def test_insertion_order_puts_parents_before_children_and_has_no_cycle():
    with get_engine().connect() as c:
        schema = de.load_schema(c)
        kinds = de.classify(schema)
    order = de.insert_order(kinds, schema)
    pos = {n: i for i, n in enumerate(order)}
    for name in order:
        for _, dst, _ in schema[name].fks:
            if dst != name and dst in pos:
                assert pos[dst] < pos[name], (dst, name)


# ── содержимое архива ─────────────────────────────────────────────────────────

def test_archive_has_json_per_entity_a_manifest_and_a_memory_summary(seeded):
    blob = export_bytes(get_engine(), OWNER)
    f = files(blob)
    assert {"manifest.json", "memory_by_person.md"} <= set(f)
    for ent in ("memory", "people", "cats", "tasks", "works", "notes", "lists", "finance", "arcana", "booking", "atelier", "identity", "reference"):
        assert f"json/{ent}.json" in f, ent
    man = json.loads(f["manifest.json"])
    assert man["format"] == 1 and man["user_id"] == OWNER and man["alembic_revision"]
    for path in man["files"]:
        assert path in f
    for name, meta in man["tables"].items():
        ent = json.loads(f[f"json/{meta['entity']}.json"])
        assert len(ent["tables"][name]) == meta["rows"], name


def test_memory_keeps_all_statuses_with_binding_and_source_fields(seeded):
    mine, _ = seeded
    f = files(export_bytes(get_engine(), OWNER))
    rows = json.loads(f["json/memory.json"])["tables"]["memories"]
    by_status = {r["review_status"] for r in rows}
    assert by_status == {"confirmed", "pending", "rejected"}
    r1 = next(r for r in rows if r["id"] == mine["m1"])
    assert r1["person_id"] == mine["masha"] and r1["source"] == "manual" and r1["key_name"] and "\n" in r1["fact_text"]
    r2 = next(r for r in rows if r["id"] == mine["m2"])
    assert r2["cat_id"] == mine["tucha"] and r2["source"] == "mcp_observation"
    assert next(r for r in rows if r["id"] == mine["m4"])["merged_into"] == mine["m1"]
    assert "embedding" not in r1 and "fts" not in r1
    assert len(rows) == 4


def test_markdown_groups_memory_by_person_with_statuses(seeded):
    md = files(export_bytes(get_engine(), OWNER))["memory_by_person.md"].decode()
    assert "## Человек: Маша A" in md and "## Кот: Тучка A" in md
    assert "[confirmed] Любит чай с мятой A" in md and "[pending] Тучка спит на подоконнике A" in md
    assert "[rejected] (текст стёрт)" in md and "mcp_observation" in md and "архив" in md
    assert " B" not in md.replace("Дубль", "")                               # чужого владельца нет


def test_no_row_of_another_owner_and_no_secret_in_any_file(seeded):
    f = files(export_bytes(get_engine(), OWNER))
    blob = b"\n".join(f.values()).decode()
    assert OTHER not in blob and "Маша B" not in blob and "Свитер B" not in blob and "Игорь B" not in blob
    assert "SECRET-BOOKING-TOKEN" not in blob                                # токен брони не выгружается
    for path, data in f.items():
        if path.startswith("json/"):
            for name, rows in json.loads(data)["tables"].items():
                for r in rows:
                    assert r.get("user_id", OWNER) == OWNER or (name == "obraz_measure_types" and r["user_id"] is None), name
    man = json.loads(f["manifest.json"])
    assert man["tables"]["booking"]["dropped_columns"] == ["token"]


def test_children_without_user_id_follow_their_parent(seeded):
    mine, theirs = seeded
    t = json.loads(files(export_bytes(get_engine(), OWNER))["json/tasks.json"])["tables"]
    assert {r["task_id"] for r in t["task_completions"]} == {mine["t1"]} and len(t["task_overrides"]) == 1 and len(t["care_alerts"]) == 1
    a = json.loads(files(export_bytes(get_engine(), OWNER))["json/arcana.json"])["tables"]
    assert {r["id"] for r in a["rituals"]} == {mine["r1"], mine["r2"]}        # и по клиенту, и по работе
    n = json.loads(files(export_bytes(get_engine(), OWNER))["json/notes.json"])["tables"]
    assert {r["note_id"] for r in n["note_tag_map"]} == {mine["n1"]}
    assert TAG_OWN in {r["code"] for r in n["note_tags"]} and len(n["note_tags"]) == 2        # только теги, на которые есть ссылки
    at = json.loads(files(export_bytes(get_engine(), OWNER))["json/atelier.json"])["tables"]
    types = at["obraz_measure_types"]
    assert len(types) == 2 and {r["user_id"] for r in types} == {OWNER, None}                 # своя мерка и одна посеянная, на которую есть ссылка


def test_an_owner_with_no_rows_is_refused():
    with pytest.raises(de.ExportError, match="no rows"):
        export_bytes(get_engine(), "nobody-at-all-test")


def test_export_only_reads(seeded):
    eng = get_engine()
    with eng.connect() as c:
        before = c.execute(text("SELECT (SELECT count(*) FROM memories), (SELECT count(*) FROM tasks), (SELECT count(*) FROM booking)")).one()
    export_bytes(eng, OWNER)
    with eng.connect() as c:
        assert c.execute(text("SELECT (SELECT count(*) FROM memories), (SELECT count(*) FROM tasks), (SELECT count(*) FROM booking)")).one() == before


def test_the_dumps_are_exact_for_numbers_and_unicode():
    src = '{"a": [1.50, 2, 1e3, "ёлка «x»\\n"], "n": null, "b": true, "d": 12345678901234567890.123456789}'
    assert de.loads_exact(de.dumps_exact(de.loads_exact(src))) == de.loads_exact(src)
    assert de.dumps_exact(de.loads_exact("[1.50, 0.10]")) == "[1.50,0.10]"


# ── круг: выгрузить → импортировать в пустую базу → выгрузить ─────────────────

def test_round_trip_into_a_clean_database_gives_the_same_archive(seeded, empty_db):
    mine, _ = seeded
    first = export_bytes(get_engine(), OWNER)
    counts = de.import_archive(empty_db, io.BytesIO(first))
    assert counts["memories"] == 4 and counts["tasks"] == 2 and counts["rituals"] == 2
    second = export_bytes(empty_db, OWNER)
    assert de.compare_archives(io.BytesIO(first), io.BytesIO(second)) == []
    assert files(first)["memory_by_person.md"] == files(second)["memory_by_person.md"]
    with empty_db.connect() as c:                                            # id и самоссылки сохранены; токен брони новый
        assert c.execute(text("SELECT parent_task_id FROM tasks WHERE id = :i"), {"i": mine["t2"]}).scalar() == mine["t1"]
        assert c.execute(text("SELECT merged_into FROM memories WHERE id = :i"), {"i": mine["m4"]}).scalar() == mine["m1"]
        tok = c.execute(text("SELECT token FROM booking WHERE user_id = :u"), {"u": OWNER}).scalar()
        assert tok and "SECRET-BOOKING-TOKEN" not in tok and len(tok) >= 40
        assert c.execute(text("SELECT embedding IS NULL FROM memories WHERE id = :i"), {"i": mine["m1"]}).scalar() is True


def test_after_import_new_rows_get_free_ids(seeded, empty_db):
    de.import_archive(empty_db, io.BytesIO(export_bytes(get_engine(), OWNER)))
    with empty_db.begin() as c:
        for table in ("tasks", "memories", "people", "notes", "note_tags", "sessions", "clients"):
            nxt = c.execute(text(f"SELECT nextval(pg_get_serial_sequence('{table}', 'id'))")).scalar()
            top = c.execute(text(f"SELECT max(id) FROM {table}")).scalar()
            assert nxt > top, table                                              # следующий id не занят импортированной строкой
        new = c.execute(text("INSERT INTO tasks (user_id, title, status_id) VALUES (:u, 'новая', 1) RETURNING id"), {"u": OWNER}).scalar()
    assert new > 0


def test_import_refuses_a_database_that_is_not_empty(seeded, empty_db):
    blob = export_bytes(get_engine(), OWNER)
    de.import_archive(empty_db, io.BytesIO(blob))
    with pytest.raises(de.ArchiveImportError, match="not empty"):
        de.import_archive(empty_db, io.BytesIO(blob))


def test_dry_run_leaves_nothing_behind(seeded, empty_db):
    counts = de.import_archive(empty_db, io.BytesIO(export_bytes(get_engine(), OWNER)), dry_run=True)
    assert counts["memories"] == 4
    with empty_db.connect() as c:
        assert c.execute(text("SELECT count(*) FROM memories WHERE user_id = :u"), {"u": OWNER}).scalar() == 0


def test_a_failure_in_the_middle_rolls_everything_back(seeded, empty_db):
    blob = export_bytes(get_engine(), OWNER)
    f = files(blob)
    data = json.loads(f["json/works.json"])
    data["tables"]["works"][0]["client_id"] = 999999999                       # ссылка в никуда
    f["json/works.json"] = (json.dumps(data, ensure_ascii=False) + "\n").encode()
    man = json.loads(f["manifest.json"])
    import hashlib
    man["files"]["json/works.json"] = hashlib.sha256(f["json/works.json"]).hexdigest()
    f["manifest.json"] = json.dumps(man).encode()
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w:gz") as t:
        for p, b in f.items():
            i = tarfile.TarInfo(p)
            i.size = len(b)
            t.addfile(i, io.BytesIO(b))
    with pytest.raises(Exception):
        de.import_archive(empty_db, io.BytesIO(out.getvalue()))
    with empty_db.connect() as c:
        assert c.execute(text("SELECT (SELECT count(*) FROM people WHERE user_id = :u) + (SELECT count(*) FROM memories WHERE user_id = :u)"),
                         {"u": OWNER}).scalar() == 0


def test_a_damaged_archive_or_another_revision_is_refused(seeded, empty_db):
    blob = export_bytes(get_engine(), OWNER)
    f = files(blob)
    f["json/people.json"] = f["json/people.json"] + b" "
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w:gz") as t:
        for p, b in f.items():
            i = tarfile.TarInfo(p)
            i.size = len(b)
            t.addfile(i, io.BytesIO(b))
    with pytest.raises(de.ArchiveImportError, match="damaged"):
        de.import_archive(empty_db, io.BytesIO(out.getvalue()))
    f = files(blob)
    man = json.loads(f["manifest.json"])
    man["alembic_revision"] = "000000000000"
    f["manifest.json"] = json.dumps(man).encode()
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w:gz") as t:
        for p, b in f.items():
            i = tarfile.TarInfo(p)
            i.size = len(b)
            t.addfile(i, io.BytesIO(b))
    with pytest.raises(de.ArchiveImportError, match="revision"):
        de.import_archive(empty_db, io.BytesIO(out.getvalue()))


def test_the_comparison_notices_a_changed_row(seeded, empty_db):
    first = export_bytes(get_engine(), OWNER)
    de.import_archive(empty_db, io.BytesIO(first))
    with empty_db.begin() as c:
        c.execute(text("UPDATE memories SET fact_text = fact_text || '!' WHERE user_id = :u AND source = 'manual'"), {"u": OWNER})
    diffs = de.compare_archives(io.BytesIO(first), io.BytesIO(export_bytes(empty_db, OWNER)))
    assert any(d.startswith("memories: 1 row(s) differ") for d in diffs) and any("memory_by_person" in d for d in diffs)
    assert all("!" not in d for d in diffs)                                   # тексты в отчёт не попадают


# ── скрипты ───────────────────────────────────────────────────────────────────

def test_the_script_writes_a_private_file_and_refuses_the_repository(seeded, tmp_path, capsys):
    from scripts import export_all
    out = tmp_path / "a.tar.gz"
    assert export_all.main(["--user-id", OWNER, "--out", str(out), "--database-url", os.environ["TEST_DATABASE_URL"]]) == 0
    assert stat.S_IMODE(out.stat().st_mode) == 0o600 and not (tmp_path / "a.tar.gz.partial").exists()
    assert "manifest.json" in files(out.read_bytes())
    err = capsys.readouterr().err
    assert "memory=9" in err and "other=" not in err and "Маша" not in err and "Любит" not in err
    inside = os.path.join(ROOT, "should_not_exist.tar.gz")
    assert export_all.main(["--user-id", OWNER, "--out", inside, "--database-url", os.environ["TEST_DATABASE_URL"]]) == 2
    assert not os.path.exists(inside)
    assert export_all.main(["--user-id", "nobody-at-all-test", "--out", str(tmp_path / "b.tar.gz"), "--database-url", os.environ["TEST_DATABASE_URL"]]) == 1
    assert not (tmp_path / "b.tar.gz").exists() and not (tmp_path / "b.tar.gz.partial").exists()


def test_the_tg_id_resolves_through_the_identity_table(seeded, tmp_path):
    from scripts import export_all
    with get_engine().connect() as c:
        tg = c.execute(text("SELECT tg_id FROM core_identity WHERE user_id = :u"), {"u": OWNER}).scalar()
    out = tmp_path / "c.tar.gz"
    assert export_all.main(["--tg-id", str(tg), "--out", str(out), "--database-url", os.environ["TEST_DATABASE_URL"]]) == 0
    assert json.loads(files(out.read_bytes())["manifest.json"])["user_id"] == OWNER


def test_import_script_checks_the_round_trip(seeded, empty_db, scratch_url, tmp_path, capsys):
    from scripts import export_all, import_all
    out = tmp_path / "d.tar.gz"
    export_all.main(["--user-id", OWNER, "--out", str(out), "--database-url", os.environ["TEST_DATABASE_URL"]])
    capsys.readouterr()
    assert import_all.main([str(out), "--database-url", scratch_url, "--check"]) == 0
    err = capsys.readouterr().err
    assert "equals the archive" in err and "Маша" not in err
    assert import_all.main([str(out), "--database-url", scratch_url]) == 1                      # вторая попытка: база не пуста
    assert import_all.main([str(out), "--database-url", scratch_url, "--dry-run", "--check"]) == 2


def test_a_manual_backup_copy_table_is_excluded_not_a_failure():
    with get_engine().connect() as c:
        schema = de.load_schema(c)
    schema["memories_x_bak"] = de.Table("memories_x_bak", [de.Column("id", "int8", False, False), de.Column("user_id", "text", False, False)], ["id"])
    assert "memories_x_bak" not in de.classify(schema)
    assert de.excluded_reasons(schema)["memories_x_bak"] == de.BACKUP_COPY_REASON
