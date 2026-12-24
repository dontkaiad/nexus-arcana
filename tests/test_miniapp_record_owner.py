"""Two owners, one database: a record of the practice is reached only by its owner; for anyone else it does not exist."""
from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from arcana.repos.clients_tables import clients
from arcana.repos.rituals_tables import rituals
from arcana.repos.sessions_tables import sessions
from arcana.repos.works_tables import works
from core.db import get_engine
from nexus.repos.tasks_tables import task_status, tasks
from miniapp.backend.app import app
from miniapp.backend.auth import current_user_id

MINE, THEIRS = "owner-check-a", "owner-check-b"
PNG = {"file": ("a.png", b"\x89PNG", "image/png")}
MODULES = ("writes", "arcana_clients", "arcana_rituals", "arcana_sessions", "arcana_today", "arcana_inventory")

# method, path, request; {client} {session} {ritual} {work} {task} are ids of the other owner's records
ROUTES = [
    ("post", "/arcana/works/{work}/done", {}),
    ("post", "/arcana/works/{work}/cancel", {}),
    ("post", "/arcana/works/{work}/postpone", {"json": {"days": 1}}),
    ("post", "/arcana/works/{work}/edit", {"json": {"title": "x"}}),
    ("post", "/arcana/works/{work}/duration", {"json": {"duration_min": 30}}),
    ("post", "/arcana/works", {"json": {"title": "x", "client_id": "{client}"}}),
    ("get", "/arcana/sessions/{session}", {}),
    ("get", "/arcana/sessions/by-slug/{session}", {}),
    ("post", "/arcana/sessions/{session}/verify", {"json": {"status": "✅ Да"}}),
    ("post", "/arcana/sessions/{session}/summarize", {}),
    ("post", "/arcana/sessions/{session}/photo", {"files": PNG}),
    ("post", "/arcana/sessions/by-slug/{session}/photo", {"files": PNG}),
    ("get", "/arcana/rituals/{ritual}", {}),
    ("post", "/arcana/rituals/{ritual}/result", {"json": {"status": "✅ Сработало"}}),
    ("post", "/arcana/rituals/{ritual}/photo", {"files": PNG}),
    ("get", "/arcana/clients/{client}", {}),
    ("post", "/arcana/clients/{client}/edit", {"json": {"notes": "x"}}),
    ("post", "/arcana/clients/{client}/object_photo", {"files": PNG}),
    ("patch", "/arcana/clients/{client}/object_photo/0", {"json": {"note": "x"}}),
    ("delete", "/arcana/clients/{client}/object_photo/0", {}),
    ("post", "/tasks/{task}/done", {}),
    ("post", "/tasks/{task}/cancel", {}),
    ("post", "/arcana/accuracy/verify", {"json": {"type": "session", "id": "{session}", "verdict": "yes"}}),
    ("post", "/arcana/accuracy/verify", {"json": {"type": "ritual", "id": "{ritual}", "verdict": "yes"}}),
]


def _snapshot(ids):
    with get_engine().connect() as conn:
        return [tuple(conn.execute(select(t).where(t.c.id == ids[k])).one())
                for k, t in (("client", clients), ("session", sessions), ("ritual", rituals), ("work", works), ("task", tasks))]


@pytest.fixture
def theirs():
    """One record of every kind that belongs to THEIRS; the ritual is theirs through its client."""
    with get_engine().begin() as conn:
        add = lambda t, **v: conn.execute(t.insert().values(**v).returning(t.c.id)).scalar_one()  # noqa: E731
        client = add(clients, name="Тучка", user_id=THEIRS)
        ids = {"client": client, "session": add(sessions, title="Рыжик", user_id=THEIRS, client_id=client),
               "ritual": add(rituals, title="Пончик", client_id=client, user_id=THEIRS),
               "work": add(works, title="Рыжик", user_id=THEIRS, client_id=client),
               "task": add(tasks, title="Пончик", user_id=THEIRS, status_id=conn.execute(select(task_status.c.id)).scalars().first())}
    yield ids
    with get_engine().begin() as conn:
        for t, k in ((works, "work"), (sessions, "session"), (rituals, "ritual"), (clients, "client"), (tasks, "task")):
            conn.execute(t.delete().where(t.c.id == ids[k]))


def _as(owner):
    app.dependency_overrides[current_user_id] = lambda: 1
    patches = [patch(f"miniapp.backend.routes.{m}.get_user_id", AsyncMock(return_value=owner)) for m in MODULES]
    for p in patches:
        p.start()
    return patches


def _fill(value, ids):
    if isinstance(value, str):
        return value.format(**ids)
    if isinstance(value, dict):
        return {k: _fill(v, ids) for k, v in value.items()}
    return value


def _call(owner, method, path, kwargs, ids):
    patches = _as(owner)
    try:
        return TestClient(app).request(method, "/api" + _fill(path, ids), **_fill(kwargs, ids))
    finally:
        for p in patches:
            p.stop()
        app.dependency_overrides.pop(current_user_id, None)


@pytest.mark.parametrize("method,path,kwargs", ROUTES)
def test_the_other_owner_gets_404_and_changes_nothing(theirs, method, path, kwargs):
    before = _snapshot(theirs)
    assert _call(MINE, method, path, kwargs, theirs).status_code == 404
    assert _snapshot(theirs) == before


@pytest.mark.parametrize("path", ["/arcana/works/{work}/cancel", "/arcana/sessions/{session}", "/arcana/rituals/{ritual}",
                                  "/arcana/clients/{client}"])
def test_the_owner_reaches_their_own(theirs, path):
    method = "post" if path.endswith("cancel") else "get"
    assert _call(THEIRS, method, path, {}, theirs).status_code == 200


def test_a_record_that_does_not_exist_is_404():
    ids = {k: 999_999_999 for k in ("client", "session", "ritual", "work", "task")}
    for method, path, kwargs in ROUTES:
        assert _call(MINE, method, path, kwargs, ids).status_code == 404, path


def test_the_ritual_list_hides_the_other_owners(theirs):
    def names(owner):
        return [r["name"] for r in _call(owner, "get", "/arcana/rituals", {}, theirs).json()["rituals"]]
    assert "Пончик" not in names(MINE)
    assert "Пончик" in names(THEIRS)


@pytest.mark.parametrize("method,path,kwargs", [
    ("get", "/arcana/sessions/by-slug/Рыжик__self", {}),
    ("get", "/arcana/sessions/by-slug/subj-1", {}),
    ("post", "/arcana/sessions/by-slug/Рыжик__self/summarize", {}),
    ("post", "/arcana/sessions/by-slug/Рыжик__self/photo", {"files": PNG}),
    ("get", "/arcana/sessions", {}),
    ("get", "/arcana/clients", {}),
    ("get", "/arcana/rituals", {}),
    ("post", "/tasks/{task}/cancel", {}),
])
def test_a_caller_without_an_identity_reaches_nothing(theirs, method, path, kwargs):
    before = _snapshot(theirs)
    assert _call("", method, path, kwargs, theirs).status_code == 404
    assert _snapshot(theirs) == before


def test_a_ritual_shows_only_the_callers_own_spreads(theirs):
    """A spread tied to a ritual is shown only to its owner; a ritual with no owner is shown to nobody."""
    with get_engine().begin() as conn:
        rid = conn.execute(rituals.insert().values(title="Тучка", user_id=MINE).returning(rituals.c.id)).scalar_one()
        conn.execute(sessions.update().where(sessions.c.id == theirs["session"]).values(ritual_id=rid))
    try:
        def linked(owner):
            return _call(owner, "get", f"/arcana/rituals/{rid}", {}, theirs).json()["linked_sessions"]
        assert linked(MINE) == []
        assert _call(THEIRS, "get", f"/arcana/rituals/{rid}", {}, theirs).status_code == 404
    finally:
        with get_engine().begin() as conn:
            conn.execute(sessions.update().where(sessions.c.id == theirs["session"]).values(ritual_id=None))
            conn.execute(rituals.delete().where(rituals.c.id == rid))
