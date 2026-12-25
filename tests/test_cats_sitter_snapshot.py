"""What the sitter sees about the cats, pinned as one file (#600, stage 4 of #415): after the cats move to their own app
the same scene has to give the same answers. Invented cats; ids are replaced by names, dates by their distance from today.

To record a deliberate change: SNAPSHOT_WRITE=1 pytest tests/test_cats_sitter_snapshot.py
"""
from __future__ import annotations

import json
import os
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, insert, text

from core import care
from core.cats import cat_fact_key
from core.config import config
from core.db import get_engine
from core.repos import pg_cat_health_repo as health
from core.repos import pg_cats_repo as crepo
from core.repos.cats_tables import cats
from core.repos.lists_table import nexus_lists as nl
from core.repos.memories_table import memories
from miniapp.backend import sitter_lists_auth as gate
from miniapp.backend.app import app
from miniapp.backend.auth import current_user_id
from nexus.repos.tasks_tables import care_periods, tasks

GOLDEN = Path(__file__).parent / "snapshots" / "cats_sitter.json"
MARK = "test-cats-snapshot"
OWNER = 700000123
TOKEN = "test-only-sitter-" + "e5" * 12
TZ = 3
ZONE = timezone(timedelta(hours=TZ))


def today() -> date:
    return datetime.now(ZONE).date()


def day(n: int) -> date:
    return today() + timedelta(days=n)


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setattr(config, "sitter_lists_token", TOKEN)
    monkeypatch.setattr(config, "sitter_lists_owner_tg_id", OWNER)
    monkeypatch.setattr(config, "allowed_ids", [OWNER])
    monkeypatch.setattr(gate, "_limiter", gate.FailureLimiter())
    app.dependency_overrides.pop(current_user_id, None)
    _wipe()
    with patch("miniapp.backend.routes.sitter.get_user_id", AsyncMock(return_value=MARK)), \
         patch("miniapp.backend.routes.care.get_user_id", AsyncMock(return_value=MARK)), \
         patch("miniapp.backend.routes.care.get_user_tz", AsyncMock(return_value=TZ)), \
         patch("core.cat_health._today_tz", AsyncMock(side_effect=lambda tg: (today(), TZ))):
        yield
    _wipe()


def _wipe():
    with get_engine().begin() as c:
        for t in (tasks, care_periods, nl, memories, cats):              # health rows go with their cat
            c.execute(delete(t).where(t.c.user_id == MARK))


def _fact(cat_id, words, kind="other", block="care", **kw):
    key = cat_fact_key(cat_id, kind, words) if cat_id else f"cats_general_{len(words)}"
    with get_engine().begin() as c:
        c.execute(insert(memories).values(fact_text=words, key_name=key, category="🐾 Коты", related_to="", user_id=MARK,
                                          review_status="confirmed", cat_id=cat_id, cat_block=block, **kw))


def _scene():
    cloud, bun = crepo.create(MARK, "Тучка", ["Туча"]), crepo.create(MARK, "Пончик")
    crepo.create(MARK, "Рыжик", status="pending")                            # not confirmed: the sitter does not see it
    _fact(cloud, "Тучка пьёт только из фонтанчика", "important")
    _fact(cloud, "Тучка любит коробки", "likes", "profile")
    _fact(cloud, "Тучка скрытый факт только для владельца", "other", "owner")
    _fact(bun, "Пончик не ест курицу", "dislikes")
    _fact(None, "Лоток убирать утром и вечером")
    health.add_med(MARK, cloud, "Капли в уши", day(-2), days=10, dose="по 2 капли", times_per_day=2, note="заметка владельца")
    health.add_med(MARK, bun, "Скрытое лекарство", day(-2), days=10, sitter_hidden=True)
    shown = health.add_weight(MARK, cloud, day(-3), 4100)
    health.add_weight(MARK, cloud, day(-20), 4000)                            # closed: no flag
    health.set_weight_visible(MARK, shown["id"], True)
    health.add_visit(MARK, bun, "Прививка", day(12), kind="vaccine", clinic="клиника", sitter_visible=True)
    health.add_visit(MARK, bun, "Осмотр", day(20))
    with get_engine().begin() as c:
        def code(table, value):
            return c.execute(text(f"SELECT id FROM {table} WHERE code = :c"), {"c": value}).scalar()
        noon = datetime.combine(day(1), datetime.min.time(), ZONE).replace(hour=12)
        c.execute(insert(tasks).values(title="Поменять воду котам", user_id=MARK, for_sitter=True, care_label="вода",
                                       status_id=code("task_status", "Not started"), repeat_id=code("task_repeat", "Ежедневно"),
                                       repeat_time="12:00|every_2d", reminder=noon))
        c.execute(insert(tasks).values(title="Дело владельца", user_id=MARK, for_sitter=False,
                                       status_id=code("task_status", "Not started"), reminder=noon))
        for name, list_type, flags in (("Наполнитель", "покупки", {"for_sitter": True}),
                                       ("Подарок", "покупки", {}),
                                       ("Переноска", "инвентарь", {}),
                                       ("Сейф", "инвентарь", {"sitter_hidden": True})):
            c.execute(insert(nl).values(user_id=MARK, name=name, list_type=list_type, status="not_started", **flags))
    care.set_period(MARK, day(-1), day(30))


def _stable(value, key=""):
    """Ids → cat names, dates → days from today, so that the file holds from day to day."""
    if isinstance(value, dict):
        return {k: _stable(v, k) for k, v in value.items()}
    if key == "now":
        return "<now>"
    if key == "id" and isinstance(value, str) and value.isdigit():            # a task of the schedule
        return "task"
    if isinstance(value, list):
        return [_stable(v, key) for v in value]
    if isinstance(value, int) and not isinstance(value, bool) and key in ("id", "cat_id", "task_id"):
        with get_engine().connect() as c:
            return c.execute(text("SELECT name FROM cats WHERE id = :i"), {"i": value}).scalar() if key != "task_id" else "task"
    if isinstance(value, str):
        def shift(m):
            return f"D{(date.fromisoformat(m.group(0)) - today()).days:+d}"
        return re.sub(r"\d{4}-\d{2}-\d{2}", shift, value)
    return value


def test_the_sitter_sees_the_same(monkeypatch):
    _scene()
    client, auth = TestClient(app), {"Authorization": f"Bearer {TOKEN}"}
    def no_vector(*a, **k):                                                  # words only: no paid call
        raise RuntimeError("no embeddings in this test")
    monkeypatch.setattr("core.sitter_search._embed", no_vector)
    monkeypatch.setattr("core.sitter_expand.expand", AsyncMock(return_value=[]))
    seen = {}
    for name, res in (("cat-care", client.get("/api/sitter/cat-care", headers=auth)),
                      ("lists", client.get("/api/sitter/lists", headers=auth)),
                      ("schedule", client.get("/api/care/schedule", headers=auth)),
                      ("ask", client.post("/api/sitter/ask", headers=auth, json={"q": "фонтанчик"}))):
        assert res.status_code == 200, (name, res.text)
        seen[name] = _stable(res.json())
    text_ = json.dumps(seen, ensure_ascii=False, indent=1, sort_keys=True) + "\n"
    if os.environ.get("SNAPSHOT_WRITE"):
        GOLDEN.parent.mkdir(exist_ok=True)
        GOLDEN.write_text(text_, encoding="utf-8")
    assert text_ == GOLDEN.read_text(encoding="utf-8")
