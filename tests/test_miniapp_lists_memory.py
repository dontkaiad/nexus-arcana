"""Mini App — списки и память.

GET/POST /api/lists (покупки/инвентарь/чеклисты, client-side type matching,
скрытие чеклистов закрытых родителей), GET/POST /api/memory (+ ADHD-профиль).

Собрано из wave2a / wave3 / wave5 / wave6 / wave8.62 при реорганизации
тестов по доменам.
"""
from __future__ import annotations

import json as _json
from datetime import date, datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from miniapp.backend import cache
from miniapp.backend.app import app
from miniapp.backend.auth import current_user_id
from core.repos.pg_tasks_repo import Task as PgTask
from core.repos.pg_memory_repo import Memory


FAKE_TG_ID = 700000001
FAKE_USER_ID = "user-notion-id-42"


@pytest.fixture(autouse=True)
def isolated_cache(tmp_path, monkeypatch):
    db_file = tmp_path / "adhd_cache.db"
    monkeypatch.setattr(cache, "_DB_PATH", str(db_file))
    cache._init_db()
    yield


@pytest.fixture
def client():
    app.dependency_overrides[current_user_id] = lambda: FAKE_TG_ID
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


def _today_date(tz: int = 3):
    return (datetime.now(timezone.utc) + timedelta(hours=tz)).date()


# ── helpers: fake Notion pages ───────────────────────────────────────────────

def _list_item(iid, name="item", *, type_="🛒 Покупки", status="Not started",
               cat=None, qty=None, note=None, expires=None, price=None,
               group="", bot=None):
    """Объединённый builder страницы 🗒️ Списки (wave2a + wave6 + wave8.62)."""
    return {
        "id": iid,
        "properties": {
            "Название": {"title": [{"plain_text": name}]},
            "Тип": {"select": {"name": type_}},
            "Статус": {"status": {"name": status}},
            "Категория": {"select": {"name": cat} if cat else None},
            "Количество": {"number": qty},
            "Цена": {"number": price},
            "Заметка": {"rich_text": [{"plain_text": note}] if note else []},
            "Срок годности": {"date": {"start": expires} if expires else None},
            "Повторяющийся": {"checkbox": False},
            "Группа": {"rich_text": [{"plain_text": group}] if group else []},
            "Бот": {"select": {"name": bot} if bot else None},
        },
    }


def _mem_pg(mid, text, cat=None, related=None, key=None):
    return Memory(id=mid, fact=text, category=cat or "", related_to=related or "", key=key or "")


def _mem(mid, text, cat=None, related=None, key=None, actual=True):
    props = {
        "Текст": {"title": [{"plain_text": text}]},
        "Актуально": {"checkbox": actual},
    }
    if cat:
        props["Категория"] = {"select": {"name": cat}}
    if related:
        props["Связь"] = {"rich_text": [{"plain_text": related}]}
    if key:
        props["Ключ"] = {"rich_text": [{"plain_text": key}]}
    return {"id": mid, "properties": props}


def _page(pid: str, *, owner: str = FAKE_USER_ID, extra: dict | None = None) -> dict:
    props = {
        "🪪 Пользователи": {"relation": [{"id": owner}]},
        "Статус": {"status": {"name": "Not started"}},
        "Задача": {"title": [{"plain_text": "Test"}]},
    }
    if extra:
        props.update(extra)
    return {"id": pid, "properties": props}


def _parent_task_pg(title, *, status="Not started",
                    user_id=FAKE_USER_ID) -> PgTask:
    return PgTask(
        id=f"parent-{title}",
        title=title,
        status=status,
        priority="🔴 Срочно",
        category="🏠 Дом",
        user_id=user_id,
    )


# ── GET /api/lists ───────────────────────────────────────────────────────────

def test_lists_buy_returns_items(client):
    from core.repos.pg_nexus_lists_repo import ListItem
    pg_items = [
        ListItem(id="l1", name="Молоко", list_type="покупки", status="not_started",
                 category="🍜 Продукты", quantity=1.0, note="безлактозное"),
        ListItem(id="l2", name="Хлеб", list_type="покупки", status="done",
                 category="🍜 Продукты"),
    ]
    with patch("miniapp.backend.routes.lists._nexus_lists_repo") as mock_repo, \
         patch("miniapp.backend.routes.lists.get_user_id",
               AsyncMock(return_value=FAKE_USER_ID)):
        mock_repo.get_summary_items = AsyncMock(return_value=pg_items)
        r = client.get("/api/lists?type=buy")

    assert r.status_code == 200, r.text
    data = r.json()
    assert data["type"] == "buy"
    assert len(data["items"]) == 2
    milk = next(i for i in data["items"] if i["name"] == "Молоко")
    assert milk["cat"]["emoji"] == "🍜"
    assert milk["qty"] == 1
    bread = next(i for i in data["items"] if i["name"] == "Хлеб")
    assert bread["done"] is True


def test_lists_inv_sorts_by_expiry(client):
    from core.repos.pg_nexus_lists_repo import ListItem
    soon = (datetime.now().date() + timedelta(days=5)).isoformat()
    later = (datetime.now().date() + timedelta(days=30)).isoformat()
    pg_items = [
        ListItem(id="a", name="Потом", list_type="инвентарь", status="not_started", expires_at=later),
        ListItem(id="b", name="Скоро", list_type="инвентарь", status="not_started", expires_at=soon),
        ListItem(id="c", name="Без срока", list_type="инвентарь", status="not_started", expires_at=""),
    ]
    with patch("miniapp.backend.routes.lists._nexus_lists_repo") as mock_repo, \
         patch("miniapp.backend.routes.lists.get_user_id",
               AsyncMock(return_value=FAKE_USER_ID)):
        mock_repo.get_summary_items = AsyncMock(return_value=pg_items)
        r = client.get("/api/lists?type=inv")

    assert r.status_code == 200
    items = r.json()["items"]
    assert [i["name"] for i in items] == ["Скоро", "Потом", "Без срока"]


def test_lists_q_filter(client):
    from core.repos.pg_nexus_lists_repo import ListItem
    pg_items = [
        ListItem(id="a", name="Молоко", list_type="покупки", status="not_started", note="3,2%"),
        ListItem(id="b", name="Хлеб", list_type="покупки", status="not_started", note="бородинский"),
        ListItem(id="c", name="Сыр", list_type="покупки", status="not_started"),
    ]
    with patch("miniapp.backend.routes.lists._nexus_lists_repo") as mock_repo, \
         patch("miniapp.backend.routes.lists.get_user_id",
               AsyncMock(return_value=FAKE_USER_ID)):
        mock_repo.get_summary_items = AsyncMock(return_value=pg_items)
        r = client.get("/api/lists?type=buy&q=мол")

    items = r.json()["items"]
    assert [i["name"] for i in items] == ["Молоко"]


def test_lists_invalid_type(client):
    r = client.get("/api/lists?type=bogus")
    assert r.status_code == 400


def test_lists_empty(client):
    with patch("miniapp.backend.routes.lists._nexus_lists_repo") as mock_repo, \
         patch("miniapp.backend.routes.lists.get_user_id",
               AsyncMock(return_value="")):
        mock_repo.get_summary_items = AsyncMock(return_value=[])
        r = client.get("/api/lists?type=check")
    assert r.status_code == 200
    body = r.json()
    assert body["type"] == "check"
    assert body["items"] == []
    # v1.2: пустой summary — все нули
    assert body.get("summary", {}).get("count_total") == 0


def test_lists_401_without_init_data():
    app.dependency_overrides.clear()
    c = TestClient(app)
    assert c.get("/api/lists").status_code == 401


def test_lists_filter_allows_empty_bot(client):
    """wave5.4→PG: чеклисты без поля Бот видны — PG не фильтрует по Бот."""
    from core.repos.pg_nexus_lists_repo import ListItem
    pg_items = [
        ListItem(id="c1", name="пункт без бота", list_type="чеклист", status="not_started"),
    ]
    with patch("miniapp.backend.routes.lists._nexus_lists_repo") as mock_repo, \
         patch("miniapp.backend.routes.lists.get_user_id",
               AsyncMock(return_value=FAKE_USER_ID)):
        mock_repo.get_summary_items = AsyncMock(return_value=pg_items)
        r = client.get("/api/lists?type=check")

    assert r.status_code == 200
    # PG не фильтрует по полю Бот — все items юзера возвращаются
    assert len(r.json()["items"]) == 1


# ── GET /api/lists — client-side type matching (wave6) ──────────────────────

def test_lists_check_loads_with_exact_emoji(client):
    """PG path: get_summary_items фильтрует по list_type на стороне БД."""
    from core.repos.pg_nexus_lists_repo import ListItem
    # Покупки-тип не возвращаются — PG уже отфильтровал по list_type="📋 Чеклист"
    pg_items = [
        ListItem(id="c1", name="купить молоко", list_type="чеклист", status="not_started"),
    ]
    with patch("miniapp.backend.routes.lists._nexus_lists_repo") as mock_repo, \
         patch("miniapp.backend.routes.lists.get_user_id",
               AsyncMock(return_value=FAKE_USER_ID)):
        mock_repo.get_summary_items = AsyncMock(return_value=pg_items)
        r = client.get("/api/lists?type=check")

    assert r.status_code == 200
    ids = [i["id"] for i in r.json()["items"]]
    assert "c1" in ids


def test_lists_check_loads_when_type_has_diff_spacing(client):
    """PG path: list_type нормализован при записи, оба пункта чеклиста видны."""
    from core.repos.pg_nexus_lists_repo import ListItem
    pg_items = [
        ListItem(id="c1", name="план дня", list_type="чеклист", status="not_started"),
        ListItem(id="c2", name="утро ритуал", list_type="чеклист", status="not_started"),
    ]
    with patch("miniapp.backend.routes.lists._nexus_lists_repo") as mock_repo, \
         patch("miniapp.backend.routes.lists.get_user_id",
               AsyncMock(return_value=FAKE_USER_ID)):
        mock_repo.get_summary_items = AsyncMock(return_value=pg_items)
        r = client.get("/api/lists?type=check")

    assert r.status_code == 200
    ids = {i["id"] for i in r.json()["items"]}
    assert ids == {"c1", "c2"}


def test_lists_inv_matches_partial_keyword(client):
    """PG path: оба инвентарных пункта возвращаются."""
    from core.repos.pg_nexus_lists_repo import ListItem
    pg_items = [
        ListItem(id="i1", name="гречка", list_type="инвентарь", status="not_started"),
        ListItem(id="i2", name="перец", list_type="инвентарь", status="not_started"),
    ]
    with patch("miniapp.backend.routes.lists._nexus_lists_repo") as mock_repo, \
         patch("miniapp.backend.routes.lists.get_user_id",
               AsyncMock(return_value=FAKE_USER_ID)):
        mock_repo.get_summary_items = AsyncMock(return_value=pg_items)
        r = client.get("/api/lists?type=inv")

    assert r.status_code == 200
    assert len(r.json()["items"]) == 2


def test_lists_archived_filtered_out(client):
    from core.repos.pg_nexus_lists_repo import ListItem
    pg_items = [
        ListItem(id="a1", name="активное", list_type="чеклист", status="not_started"),
        ListItem(id="a2", name="архив", list_type="чеклист", status="archived"),
    ]
    with patch("miniapp.backend.routes.lists._nexus_lists_repo") as mock_repo, \
         patch("miniapp.backend.routes.lists.get_user_id",
               AsyncMock(return_value=FAKE_USER_ID)):
        mock_repo.get_summary_items = AsyncMock(return_value=pg_items)
        r = client.get("/api/lists?type=check")

    ids = [i["id"] for i in r.json()["items"]]
    assert ids == ["a1"]


# ── GET /api/lists — чеклисты закрытых родителей (wave8.62) ─────────────────

def test_check_items_with_done_parent_are_hidden(client):
    """Чеклист задачи в статусе Done не должен возвращаться endpoint'ом."""
    from core.repos.pg_nexus_lists_repo import ListItem

    pg_items = [
        ListItem(id="c1", name="помыть холодильник", list_type="чеклист", status="not_started",
                 group_name="Генеральная уборка"),
        ListItem(id="c2", name="купить молоко", list_type="чеклист", status="not_started",
                 group_name="Покупки на неделю"),
        ListItem(id="c3", name="выкинуть просрочку", list_type="чеклист", status="not_started",
                 group_name="Архив прошлый год"),
    ]
    pg_tasks = [
        _parent_task_pg("Генеральная уборка", status="Done"),
        _parent_task_pg("Покупки на неделю", status="Not started"),
        _parent_task_pg("Архив прошлый год", status="Archived"),
    ]

    with patch("miniapp.backend.routes.lists._nexus_lists_repo") as mock_repo, \
         patch("miniapp.backend.routes.lists._tasks_repo.list_all",
               AsyncMock(return_value=pg_tasks)), \
         patch("miniapp.backend.routes.lists.get_user_id",
               AsyncMock(return_value=FAKE_USER_ID)), \
         patch("miniapp.backend.routes.lists.today_user_tz",
               AsyncMock(return_value=(_today_date(), 3))):
        mock_repo.get_summary_items = AsyncMock(return_value=pg_items)
        r = client.get("/api/lists?type=check")

    assert r.status_code == 200, r.text
    items = r.json()["items"]
    ids = [i["id"] for i in items]
    # c1 (parent Done) и c3 (parent Archived) спрятаны, c2 (parent Not started) виден
    assert ids == ["c2"]


def test_check_items_match_parent_case_insensitive(client):
    """wave8.62.1: title задачи и Группа айтема могут отличаться регистром/пробелами —
    parent должен всё равно приклеиться, а Done-родитель — спрятать item."""
    from core.repos.pg_nexus_lists_repo import ListItem

    pg_items = [
        ListItem(id="c-mismatch", name="помыть холодильник", list_type="чеклист",
                 status="not_started", group_name="  сделать генеральную уборку кухни  "),
    ]
    pg_tasks = [
        _parent_task_pg("Сделать Генеральную Уборку Кухни", status="Done"),
    ]

    with patch("miniapp.backend.routes.lists._nexus_lists_repo") as mock_repo, \
         patch("miniapp.backend.routes.lists._tasks_repo.list_all",
               AsyncMock(return_value=pg_tasks)), \
         patch("miniapp.backend.routes.lists.get_user_id",
               AsyncMock(return_value=FAKE_USER_ID)), \
         patch("miniapp.backend.routes.lists.today_user_tz",
               AsyncMock(return_value=(_today_date(), 3))):
        mock_repo.get_summary_items = AsyncMock(return_value=pg_items)
        r = client.get("/api/lists?type=check")

    assert r.status_code == 200
    items = r.json()["items"]
    # parent Done должен быть найден несмотря на mismatch регистра/пробелов → item скрыт
    assert items == []


def test_check_items_match_parent_without_user_relation(client):
    """PG path: _tasks_repo.list_all дёргается с user_id юзера.
    Если parent-задача найдена в PG → Done-родитель скрывает item."""
    from core.repos.pg_nexus_lists_repo import ListItem

    pg_items = [
        ListItem(id="c-orphan-parent", name="пункт", list_type="чеклист",
                 status="not_started", group_name="Уборка"),
    ]
    # В PG Done-задача матчится по title — user_id не нужен как OR-условие
    pg_tasks = [_parent_task_pg("Уборка", status="Done")]

    captured_uid = {}

    async def fake_list_all(user_id):
        captured_uid["v"] = user_id
        return pg_tasks

    with patch("miniapp.backend.routes.lists._nexus_lists_repo") as mock_repo, \
         patch("miniapp.backend.routes.lists._tasks_repo.list_all",
               side_effect=fake_list_all), \
         patch("miniapp.backend.routes.lists.get_user_id",
               AsyncMock(return_value=FAKE_USER_ID)), \
         patch("miniapp.backend.routes.lists.today_user_tz",
               AsyncMock(return_value=(_today_date(), 3))):
        mock_repo.get_summary_items = AsyncMock(return_value=pg_items)
        r = client.get("/api/lists?type=check")

    assert r.status_code == 200
    # list_all вызван с user_id
    assert captured_uid["v"] == FAKE_USER_ID
    # item с parent Done спрятан
    assert r.json()["items"] == []


def test_check_items_with_group_param_show_even_if_parent_closed(client):
    """wave8.62.2: TaskSheet закрытой задачи запрашивает /api/lists?type=check&group=<title>
    чтобы показать subtasks read-only. Фильтр closed-parent НЕ должен прятать items
    в этом случае — иначе секция Чеклист в закрытом TaskSheet всегда пустая."""
    from core.repos.pg_nexus_lists_repo import ListItem

    pg_items = [
        ListItem(id="c-done-parent-1", name="помыть холодильник", list_type="чеклист",
                 status="not_started", group_name="Уборка кухни"),
        ListItem(id="c-done-parent-2", name="выкинуть просрочку", list_type="чеклист",
                 status="not_started", group_name="Уборка кухни"),
    ]
    pg_tasks = [_parent_task_pg("Уборка кухни", status="Done")]

    with patch("miniapp.backend.routes.lists._nexus_lists_repo") as mock_repo, \
         patch("miniapp.backend.routes.lists._tasks_repo.list_all",
               AsyncMock(return_value=pg_tasks)), \
         patch("miniapp.backend.routes.lists.get_user_id",
               AsyncMock(return_value=FAKE_USER_ID)), \
         patch("miniapp.backend.routes.lists.today_user_tz",
               AsyncMock(return_value=(_today_date(), 3))):
        mock_repo.get_summary_items = AsyncMock(return_value=pg_items)
        # С group= — items должны быть видны (read-only subtasks в закрытом TaskSheet)
        r = client.get("/api/lists?type=check&group=Уборка%20кухни")

    assert r.status_code == 200
    ids = [i["id"] for i in r.json()["items"]]
    assert ids == ["c-done-parent-1", "c-done-parent-2"]


def test_check_items_group_param_matches_despite_whitespace_drift(client):
    """Regression: подзадачи прятались в шите задачи когда заголовок задачи и
    сохранённый group_name отличались регистром / лишними пробелами. group-фильтр
    должен нормализовать так же, как _attach_parent_tasks (lower + collapse spaces)."""
    from core.repos.pg_nexus_lists_repo import ListItem

    pg_items = [
        ListItem(id="g-1", name="разобрать шкаф", list_type="чеклист",
                 status="not_started", group_name="Разобрать  Гардероб"),
        ListItem(id="g-2", name="помыть обувь", list_type="чеклист",
                 status="not_started", group_name="Разобрать  Гардероб"),
    ]
    with patch("miniapp.backend.routes.lists._nexus_lists_repo") as mock_repo, \
         patch("miniapp.backend.routes.lists._tasks_repo.list_all",
               AsyncMock(return_value=[])), \
         patch("miniapp.backend.routes.lists.get_user_id",
               AsyncMock(return_value=FAKE_USER_ID)), \
         patch("miniapp.backend.routes.lists.today_user_tz",
               AsyncMock(return_value=(_today_date(), 3))):
        mock_repo.get_summary_items = AsyncMock(return_value=pg_items)
        # query: другой регистр + одинарный пробел
        r = client.get("/api/lists?type=check&group=разобрать%20гардероб")

    assert r.status_code == 200
    ids = [i["id"] for i in r.json()["items"]]
    assert ids == ["g-1", "g-2"]


# ── POST /api/lists create/done/delete ───────────────────────────────────────

def test_list_create_inv_arcana_uses_arcana_bot_label(client):
    """POST /api/lists с bot=arcana → действие практики с правильными аргументами."""
    with patch("arcana.deeds.supplies._repo.record", AsyncMock(return_value=[("list-arc", 1)])) as record, \
         patch("miniapp.backend.routes.writes.get_user_id",
               AsyncMock(return_value=FAKE_USER_ID)):
        r = client.post("/api/lists", json={
            "type": "inv",
            "name": "соль",
            "cat": "🕯️ Расходники",
            "qty": 200,
            "bot": "arcana",
        })
    assert r.status_code == 200
    assert r.json()["id"] == "list-arc"
    kwargs = record.await_args.args[1][0]
    assert kwargs["list_type"] == "📦 Инвентарь"
    assert kwargs["category"] == "🕯️ Расходники"


def test_list_create_buy(client):
    from core.repos.pg_nexus_lists_repo import ListItem
    fake_item = ListItem(id="list-id", name="Молоко", list_type="покупки", status="not_started")
    with patch("miniapp.backend.routes.writes._nexus_lists_repo") as mock_nx, \
         patch("miniapp.backend.routes.writes.get_user_id",
               AsyncMock(return_value=FAKE_USER_ID)):
        mock_nx.add_item = AsyncMock(return_value=fake_item)
        r = client.post("/api/lists", json={
            "type": "buy",
            "name": "Молоко",
            "cat": "🍜 Продукты",
        })
    assert r.status_code == 200
    assert r.json() == {"ok": True, "id": "list-id"}
    kwargs = mock_nx.add_item.await_args.kwargs
    assert kwargs["list_type"] == "🛒 Покупки"
    assert kwargs["name"] == "Молоко"


def test_list_create_invalid_type(client):
    r = client.post("/api/lists", json={"type": "bogus", "name": "x"})
    assert r.status_code == 400


def test_lists_done_endpoint_marks_status(client):
    from core.repos.pg_nexus_lists_repo import ListItem
    fake_item = ListItem(
        id="list-item-1", name="Молоко", list_type="покупки", status="not_started",
        user_id=FAKE_USER_ID,
    )
    with patch("miniapp.backend.routes.writes._nexus_lists_repo") as mock_nx, \
         patch("miniapp.backend.routes.writes._arcana_inv_repo") as mock_inv, \
         patch("miniapp.backend.routes.writes.get_user_id",
               AsyncMock(return_value=FAKE_USER_ID)):
        mock_nx.get_by_id = AsyncMock(return_value=fake_item)
        mock_nx.update_status = AsyncMock(return_value=True)
        mock_inv.get_by_id = AsyncMock(return_value=None)
        r = client.post("/api/lists/list-item-1/done")

    assert r.status_code == 200
    mock_nx.update_status.assert_awaited_once_with("list-item-1", "user-notion-id-42", "Done")


def test_list_delete_archives(client):
    from core.repos.pg_nexus_lists_repo import ListItem
    fake_item = ListItem(
        id="l-2", name="test", list_type="покупки", status="not_started",
        user_id=FAKE_USER_ID,
    )
    with patch("miniapp.backend.routes.writes._nexus_lists_repo") as mock_nx, \
         patch("miniapp.backend.routes.writes._arcana_inv_repo") as mock_inv, \
         patch("miniapp.backend.routes.writes.get_user_id",
               AsyncMock(return_value=FAKE_USER_ID)):
        mock_nx.get_by_id = AsyncMock(return_value=fake_item)
        mock_nx.update_status = AsyncMock(return_value=True)
        mock_inv.get_by_id = AsyncMock(return_value=None)
        r = client.post("/api/lists/l-2/delete")
    assert r.status_code == 200
    mock_nx.update_status.assert_awaited_once_with("l-2", "user-notion-id-42", "Archived")


# ── PATCH /api/lists/{id} (#45) ─────────────────────────────────────────────

def _patch_ctx(nx_item=None, ai_item=None):
    from contextlib import ExitStack
    st = ExitStack()
    mock_nx = st.enter_context(patch("miniapp.backend.routes.writes._nexus_lists_repo"))
    mock_inv = st.enter_context(patch("miniapp.backend.routes.writes._arcana_inv_repo"))
    st.enter_context(patch("miniapp.backend.routes.writes.get_user_id", AsyncMock(return_value=FAKE_USER_ID)))
    mock_nx.get_by_id = AsyncMock(return_value=nx_item)
    mock_nx.update = AsyncMock(return_value=True)
    mock_inv.get_by_id = AsyncMock(return_value=ai_item)
    mock_inv.update = AsyncMock(return_value=True)
    return st, mock_nx, mock_inv


def test_list_patch_purchase_fields(client):
    from core.repos.pg_nexus_lists_repo import ListItem
    it = ListItem(id="p1", name="Молоко", list_type="покупки", status="not_started", user_id=FAKE_USER_ID)
    st, mock_nx, _ = _patch_ctx(nx_item=it)
    with st:
        r = client.patch("/api/lists/p1", json={
            "name": "Молоко 3.2%", "category": "🍜 Продукты", "note": "бородинский рядом",
            "store": "Пятёрочка", "price_plan": 89, "priority": "🔴", "expires": "2026-10-01",
        })
    assert r.status_code == 200, r.text
    _, kw = mock_nx.update.await_args
    assert kw["name"] == "Молоко 3.2%" and kw["category"] == "🍜 Продукты"
    assert kw["store"] == "Пятёрочка" and kw["price_plan"] == 89.0
    assert kw["priority"] == "срочно"
    assert str(kw["expires_at"]) == "2026-10-01"


def test_list_patch_inventory_ignores_purchase_fields(client):
    from core.repos.pg_nexus_lists_repo import InventoryItem
    it = InventoryItem(id="i1", name="Соль", list_type="инвентарь", status="not_started", user_id=FAKE_USER_ID)
    st, _, mock_inv = _patch_ctx(ai_item=it)
    with st:
        r = client.patch("/api/lists/i1", json={"note": "розовая", "qty": 2, "store": "X", "priority": "🔴"})
    assert r.status_code == 200, r.text
    _, kw = mock_inv.update.await_args
    assert kw["note"] == "розовая" and kw["quantity"] == 2.0
    assert "store" not in kw and "priority" not in kw


def test_list_patch_location_for_nexus_inventory_set_and_clear(client):
    from core.repos.pg_nexus_lists_repo import ListItem
    it = ListItem(id="n1", name="Йод", list_type="инвентарь", status="not_started", user_id=FAKE_USER_ID)
    st, mock_nx, _ = _patch_ctx(nx_item=it)
    with st:
        assert client.patch("/api/lists/n1", json={"location": "  верхний ящик "}).status_code == 200
        assert mock_nx.update.await_args.kwargs["location"] == "верхний ящик"
        assert client.patch("/api/lists/n1", json={"location": "   "}).status_code == 200
        assert mock_nx.update.await_args.kwargs["location"] is None          # пусто = «не указано» (NULL)
        assert client.patch("/api/lists/n1", json={"location": "х" * 201}).status_code == 422


def test_list_patch_location_rejected_for_purchases_and_ignored_for_arcana(client):
    from core.repos.pg_nexus_lists_repo import InventoryItem, ListItem
    it = ListItem(id="p9", name="Молоко", list_type="покупки", status="not_started", user_id=FAKE_USER_ID)
    st, mock_nx, _ = _patch_ctx(nx_item=it)
    with st:
        assert client.patch("/api/lists/p9", json={"location": "полка"}).status_code == 400
    mock_nx.update.assert_not_awaited()
    ai = InventoryItem(id="a1", name="Соль", list_type="инвентарь", status="not_started", user_id=FAKE_USER_ID)
    st, _, mock_inv = _patch_ctx(ai_item=ai)
    with st:
        assert client.patch("/api/lists/a1", json={"location": "полка", "note": "x"}).status_code == 200
    assert "location" not in mock_inv.update.await_args.kwargs


def test_list_patch_barter_category_rejected_for_purchase(client):
    from core.repos.pg_nexus_lists_repo import ListItem
    it = ListItem(id="p2", name="X", list_type="покупки", status="not_started", user_id=FAKE_USER_ID)
    st, _, _ = _patch_ctx(nx_item=it)
    with st:
        r = client.patch("/api/lists/p2", json={"category": "🔄 Бартер"})
    assert r.status_code == 400


def test_list_patch_404_when_missing(client):
    st, _, _ = _patch_ctx()
    with st:
        r = client.patch("/api/lists/nope", json={"note": "x"})
    assert r.status_code == 404


def test_list_patch_empty_body_noop(client):
    from core.repos.pg_nexus_lists_repo import ListItem
    it = ListItem(id="p3", name="X", list_type="покупки", status="not_started", user_id=FAKE_USER_ID)
    st, mock_nx, _ = _patch_ctx(nx_item=it)
    with st:
        r = client.patch("/api/lists/p3", json={})
    assert r.status_code == 200 and r.json().get("unchanged") is True
    mock_nx.update.assert_not_awaited()


# ── GET /api/memory ──────────────────────────────────────────────────────────

def test_memory_excludes_budget_and_adhd_categories(client):
    mems = [
        _mem_pg("m1", "Kent = сигареты", cat="🛒 Предпочтения", key="kent"),
        _mem_pg("m2", "Работает техника 2 минут", cat="🦋 СДВГ", key="2min"),
        _mem_pg("m3", "доход: ЗП — 100000₽", cat="📥 Доход", key="income_zp"),
        _mem_pg("m4", "подруга Аня", cat="👥 Люди", key="anya"),
    ]

    with patch("miniapp.backend.routes.memory._memory_repo.find_recent",
               AsyncMock(return_value=mems)), \
         patch("miniapp.backend.routes.memory.get_user_id",
               AsyncMock(return_value=FAKE_USER_ID)):
        r = client.get("/api/memory")

    assert r.status_code == 200
    data = r.json()
    names = {i["id"] for i in data["items"]}
    assert names == {"m1"}      # m4 («👥 Люди») — в разделе «Люди», не в общем списке
    # #49: API теперь всегда возвращает канонический список категорий
    # (минус бюджетные/ADHD), даже если в данных пусто — фронт показывает
    # все табы и ставит empty state в пустые. Проверяем что обе категории
    # с реальными данными присутствуют + бюджетные/ADHD исключены.
    cats = set(data["categories"])
    assert "🛒 Предпочтения" in cats and "👥 Люди" not in cats
    # "💰 Лимит" теперь всегда в списке (спец-сгруппированный вид); остальные
    # бюджетные/ADHD — по-прежнему исключены из плоского списка.
    assert cats.isdisjoint({"🦋 СДВГ", "📥 Доход", "🔒 Постоянные", "📋 Долги", "🎯 Цели"})
    assert "💰 Лимит" in cats
    # доход:… (income_*) не протёк сырой строкой в плоский список
    assert all(i["id"] != "m3" for i in data["items"])


def test_memory_excludes_tz_and_city_system_keys(client):
    """tz_{tg_id}/city_{tg_id} (core/location.py) — внутреннее состояние бота
    для погоды/дедлайнов, не «память» юзера. Раньше утекали в общий список
    как голые "5"/"Гай" — Кай приняла их за мусор/баг."""
    mems = [
        _mem_pg("m1", "Kent = сигареты", cat="🛒 Предпочтения", key="kent"),
        _mem_pg("m2", "5", cat="🏠 Быт", key="tz_700000001"),
        _mem_pg("m3", "Гай", cat="🛒 Предпочтения", key="city_700000001"),
    ]

    with patch("miniapp.backend.routes.memory._memory_repo.find_recent",
               AsyncMock(return_value=mems)), \
         patch("miniapp.backend.routes.memory.get_user_id",
               AsyncMock(return_value=FAKE_USER_ID)):
        r = client.get("/api/memory")

    assert r.status_code == 200
    ids = {i["id"] for i in r.json()["items"]}
    assert ids == {"m1"}


def test_memory_excludes_goal_keys(client):
    """цель_{имя} хранится под категорией «💰 Лимит» (Haiku), но экран целей —
    Финансы → Цели, не Память. Не должна протекать сырой карточкой в плоский
    список (#6)."""
    mems = [
        _mem_pg("m1", "любит чай", cat="🛒 Предпочтения", key="chai"),
        _mem_pg("m2", "цель: 📱 Телефон — 100000₽ · откладываю 0₽/мес",
                cat="💰 Лимит", key="цель_телефон"),
    ]
    with patch("miniapp.backend.routes.memory._memory_repo.find_recent",
               AsyncMock(return_value=mems)), \
         patch("miniapp.backend.routes.memory.get_user_id",
               AsyncMock(return_value=FAKE_USER_ID)):
        r = client.get("/api/memory")
    assert r.status_code == 200
    assert {i["id"] for i in r.json()["items"]} == {"m1"}


def test_memory_cat_filter(client):
    mems = [
        _mem_pg("m1", "A", cat="🛒 Предпочтения"),
        _mem_pg("m2", "B", cat="👥 Люди"),
    ]

    with patch("miniapp.backend.routes.memory._memory_repo.find_recent",
               AsyncMock(return_value=mems)), \
         patch("miniapp.backend.routes.memory.get_user_id",
               AsyncMock(return_value="")):
        r = client.get("/api/memory?cat=%F0%9F%9B%92%20%D0%9F%D1%80%D0%B5%D0%B4%D0%BF%D0%BE%D1%87%D1%82%D0%B5%D0%BD%D0%B8%D1%8F")  # 🛒 Предпочтения

    assert r.status_code == 200
    items = r.json()["items"]
    assert len(items) == 1 and items[0]["id"] == "m1"
    # факты «👥 Люди» живут в разделе «Люди»: не в общем списке и не отдельным чипом
    assert "👥 Люди" not in r.json()["categories"]


# ── «💰 Лимит» — сгруппированный спец-вид ──────────────────────────────────

_LIMIT_CAT_Q = "?cat=%F0%9F%92%B0%20%D0%9B%D0%B8%D0%BC%D0%B8%D1%82"  # 💰 Лимит


def _limit_mems():
    return [
        _mem_pg("k1", "постоянно: Аренда Дача (🏠 Жильё) — 20000₽/мес", cat="💰 Лимит", key="постоянно_жильё_аренда_питер"),
        _mem_pg("k2", "постоянно: Коммуналка (🏠 Жильё) — 7000₽/мес", cat="💰 Лимит", key="постоянно_жильё_коммуналка"),
        _mem_pg("k3", "разовое: коммуналка бор — 16000₽", cat="💰 Лимит", key="разовый_коммуналка_бор"),
        _mem_pg("k4", "доход: зарплата — 100000₽/мес", cat="💰 Лимит", key="income_зарплата"),
        _mem_pg("k5", "лимит: 🍜 Продукты — 10000₽/мес", cat="💰 Лимит", key="лимит_продукты"),
        _mem_pg("k6", "лимит: 🔒 Фикс — 27000₽/мес", cat="💰 Лимит", key="лимит_фикс"),        # агрегат
        _mem_pg("k7", "лимит: 📦 Разовые — 16000₽/мес", cat="💰 Лимит", key="лимит_разовые"),   # агрегат
        _mem_pg("m1", "Kent = сигареты", cat="🛒 Предпочтения", key="kent"),
    ]


def _seed_plan():
    """Строки плана в budget_lines (#421): те же факты, что в _limit_mems(), разобранные как их разбирает писатель плана."""
    from core import budget_lines
    from core.repos import pg_budget_repo
    for m in _limit_mems():
        kind = budget_lines.kind_of_key(m.key)
        ln = budget_lines.parse_legacy(kind, m.key, m.fact) if kind else None
        if ln:
            pg_budget_repo._upsert_sync(FAKE_USER_ID, kind, ln.slug, ln.name, ln.amount, ln.category, ln.manual, True)


def test_memory_limit_category_grouped(client):
    _seed_plan()
    with patch("miniapp.backend.routes.memory._memory_repo.find_recent",
               AsyncMock(return_value=[m for m in _limit_mems() if m.category != "💰 Лимит"])), \
         patch("miniapp.backend.routes.memory.get_user_id",
               AsyncMock(return_value=FAKE_USER_ID)):
        data = client.get("/api/memory" + _LIMIT_CAT_Q).json()

    assert data["grouped"] is True
    assert data["items"] == []           # НЕ плоский список
    groups = {g["title"]: g for g in data["groups"]}
    assert set(groups) == {"🔒 Постоянные", "📦 Разовые", "📊 Лимиты категорий", "📥 Доход"}

    perm = groups["🔒 Постоянные"]["items"]
    by_name = {i["name"]: i for i in perm}
    assert by_name["Аренда Дача"]["amount"] == 20000       # читаемое имя + сумма
    assert by_name["Аренда Дача"]["emoji"] == "🏠"          # сырая строка не отдаётся
    assert groups["🔒 Постоянные"]["meta"] == "27 000 ₽"     # сумма группы

    one = groups["📦 Разовые"]["items"]
    assert one[0]["name"] == "коммуналка бор" and one[0]["amount"] == 16000
    assert "subtitle" in groups["📦 Разовые"]                # период/месяц

    disc = groups["📊 Лимиты категорий"]["items"]
    assert [i["name"] for i in disc] == ["Продукты"]         # лимит_фикс/лимит_разовые НЕ здесь
    assert all("Фикс" not in i["name"] and "Разовые" not in i["name"]
               for g in data["groups"] for i in g["items"])

    assert groups["📥 Доход"]["items"][0]["name"] == "зарплата"


def test_memory_limit_view_excludes_deactivated_budget_rows_even_with_include_inactive(client):
    """Сгруппированный «💰 Лимит» зеркалит бюджет — бюджет (core/budget.py)
    считает только is_current=True. Деактивированные (убранные из плана в
    _save_budget_plan) строки не должны просачиваться в этот вид даже при
    include_inactive=1 — тот флаг только про плоский личный список."""
    mems = [
        _mem_pg("cur", "постоянно: Аренда (🏠 Жильё) — 20000₽/мес",
                cat="💰 Лимит", key="постоянно_жильё_аренда"),
        Memory(id="dead", fact="постоянно: Старый зал — 5000₽/мес", category="💰 Лимит",
               key="постоянно_прочее_зал", is_current=False),
    ]
    with patch("miniapp.backend.routes.memory._memory_repo.find_recent",
               AsyncMock(return_value=mems)), \
         patch("miniapp.backend.routes.memory.get_user_id",
               AsyncMock(return_value=FAKE_USER_ID)):
        data = client.get("/api/memory" + _LIMIT_CAT_Q + "&include_inactive=1").json()

    names = {it["name"] for g in data["groups"] for it in g["items"]}
    assert not any("Старый зал" in n for n in names)


def test_limit_category_row_with_odd_key_never_reaches_flat_list(client):
    """Любая строка категории «💰 Лимит» — бюджет, у неё свой экран. Даже если
    ключ сгенерился нестандартно (не `лимит_…`), она не должна протекать
    карточкой в плоский список — и уж точно не с пометкой «неактуально»,
    если план её деактивировал."""
    mems = [
        _mem_pg("ok", "любит чай", cat="🛒 Предпочтения", key="chai"),
        Memory(id="odd", fact="лимит: 🍜 Продукты — 10000₽/мес", category="💰 Лимит",
               key="продукты_лимит", is_current=False),  # кривой ключ + деактивирован
    ]
    with patch("miniapp.backend.routes.memory._memory_repo.find_recent",
               AsyncMock(return_value=mems)), \
         patch("miniapp.backend.routes.memory.get_user_id",
               AsyncMock(return_value=FAKE_USER_ID)):
        r = client.get("/api/memory?include_inactive=1")
    assert {i["id"] for i in r.json()["items"]} == {"ok"}


def test_memory_limit_category_in_category_list(client):
    """«💰 Лимит» всегда присутствует в списке категорий (спец-таб)."""
    with patch("miniapp.backend.routes.memory._memory_repo.find_recent",
               AsyncMock(return_value=[_mem_pg("m1", "x", cat="🛒 Предпочтения")])), \
         patch("miniapp.backend.routes.memory.get_user_id",
               AsyncMock(return_value=FAKE_USER_ID)):
        data = client.get("/api/memory").json()

    assert "💰 Лимит" in data["categories"]
    # но сырые бюджетные строки не в плоском списке
    assert data.get("grouped") is None


def _res(mems, route="hybrid", kind=None):
    from core.memory_search import Group, Hit, Result
    hits = [Hit(memory_id=int(m.id) if str(m.id).isdigit() else 0, score=0.0, memory=m) for m in mems]
    return Result(route=route, kind=kind or ("facts" if mems else "none"), subject="unclear",
                  groups=[Group(hits=hits)] if hits else [])


def test_memory_search_uses_hybrid_search_in_ranked_order(client):
    """Mini App ?q= идёт через единый гибрид (как бот): порядок = порядок ранжирования,
    kwargs = user_id / k=20 / Haiku-реранк."""
    mems = [
        _mem_pg("m1", "ходить раз в полгода", cat="🏥 Здоровье", key="невролог"),
        _mem_pg("m2", "любит тёмный шоколад", cat="🛒 Предпочтения", related="Аня"),
        _mem_pg("m3", "не относится", cat="🏠 Быт"),
    ]
    hybrid = AsyncMock(return_value=_res([mems[1], mems[0]]))
    with patch("miniapp.backend.routes.memory._memory_repo.find_recent",
               AsyncMock(return_value=mems)), \
         patch("miniapp.backend.routes.memory.answer", hybrid), \
         patch("miniapp.backend.routes.memory.get_user_id",
               AsyncMock(return_value=FAKE_USER_ID)):
        r = client.get("/api/memory?q=шоколад")
    assert [i["id"] for i in r.json()["items"]] == ["m2", "m1"]
    kw = hybrid.await_args.kwargs
    assert kw["user_id"] == FAKE_USER_ID and kw["k"] == 20 and kw["do_rerank"] is True


def test_memory_search_empty_result(client):
    mems = [_mem_pg("m1", "что-то", cat="🏠 Быт")]
    with patch("miniapp.backend.routes.memory._memory_repo.find_recent",
               AsyncMock(return_value=mems)), \
         patch("miniapp.backend.routes.memory.answer", AsyncMock(return_value=_res([]))), \
         patch("miniapp.backend.routes.memory.get_user_id",
               AsyncMock(return_value=FAKE_USER_ID)):
        r = client.get("/api/memory?q=zzzz")
    assert r.json()["items"] == []


def test_memory_adhd_returns_records_and_uses_cache(client):
    mems = [_mem_pg("a1", "Работает техника 2 минут", cat="🦋 СДВГ")]
    sonnet = AsyncMock(return_value="Персональный профиль...")

    with patch("miniapp.backend.routes.memory._memory_repo.find_by_category",
               AsyncMock(return_value=mems)), \
         patch("miniapp.backend.routes.memory.ask_claude", sonnet), \
         patch("miniapp.backend.routes.memory.get_user_id",
               AsyncMock(return_value=FAKE_USER_ID)):
        r1 = client.get("/api/memory/adhd")
        r2 = client.get("/api/memory/adhd")

    assert r1.status_code == 200
    assert r1.json()["profile"] == "Персональный профиль..."
    # API группирует записи по типам (patterns/strategies/triggers/specifics).
    groups = r1.json()["groups"]
    assert sum(len(v) for v in groups.values()) == 1
    assert r2.json()["profile"] == "Персональный профиль..."
    # Sonnet должен быть вызван ровно один раз — второй ответ из кэша
    assert sonnet.await_count == 1


def test_memory_401_without_init_data():
    app.dependency_overrides.clear()
    c = TestClient(app)
    assert c.get("/api/memory").status_code == 401


# ── POST /api/memory ─────────────────────────────────────────────────────────

def test_memory_create(client):
    """#6: FAB зовёт общее ядро parse_and_store (Haiku-парс + запись); в чат ничего не пишет."""
    pas = AsyncMock(return_value={
        "kind": "memory", "fact": "Kent = сигареты", "category": "🛒 Предпочтения",
        "key": "kent", "memory_id": "mem-id", "was_updated": False,
        "debt_name": "", "link": "kent",
    })
    with patch("core.memory.parse_and_store", pas), \
         patch("miniapp.backend.routes.writes.notify_user", AsyncMock()) as notif, \
         patch("miniapp.backend.routes.writes.get_user_id",
               AsyncMock(return_value=FAKE_USER_ID)):
        r = client.post("/api/memory", json={"text": "Kent = сигареты", "cat": "🛒 Предпочтения"})
    assert r.status_code == 200
    assert r.json() == {"ok": True, "id": "mem-id"}
    assert pas.await_args.args[0] == "Kent = сигареты"
    notif.assert_not_awaited()


def test_memory_create_debt_goes_to_debts(client):
    pas = AsyncMock(return_value={
        "kind": "debt", "fact": "долг: 👤 Нюша — 5000₽", "category": "💰 Лимит",
        "key": "долг_нюша", "memory_id": None, "was_updated": False,
        "debt_name": "нюша", "link": "нюша",
    })
    with patch("core.memory.parse_and_store", pas), \
         patch("miniapp.backend.routes.writes.notify_user", AsyncMock()) as notif, \
         patch("miniapp.backend.routes.writes.get_user_id",
               AsyncMock(return_value=FAKE_USER_ID)):
        r = client.post("/api/memory", json={"text": "долг нюше 5000", "cat": None})
    assert r.status_code == 200 and r.json()["kind"] == "debt"
    notif.assert_not_awaited()


def test_memory_create_appearance_goes_to_the_atelier(client):
    """#352: внешность Кай → строка в профиль стиля ателье, в Память не пишется."""
    pas = AsyncMock(return_value={
        "kind": "obraz", "fact": "не носит шляпы", "category": "🛒 Предпочтения", "key": "x", "memory_id": None,
        "was_updated": False, "debt_name": "", "link": "", "obraz": {"section": "wear_rules", "label": "Правила ношения"},
    })
    with patch("core.memory.parse_and_store", pas), \
         patch("miniapp.backend.routes.writes.notify_user", AsyncMock()) as notif, \
         patch("miniapp.backend.routes.writes.get_user_id",
               AsyncMock(return_value=FAKE_USER_ID)):
        r = client.post("/api/memory", json={"text": "я не ношу шляпы", "cat": None})
    assert r.status_code == 200
    assert r.json() == {"ok": True, "id": None, "kind": "obraz", "section": "wear_rules"}
    notif.assert_not_awaited()


def test_memory_create_that_changed_an_older_fact_still_asks(client):
    """A question with buttons is not a confirmation: it goes to the chat."""
    pas = AsyncMock(return_value={
        "kind": "memory", "fact": "Тучка весит 5 кг", "old_fact": "Тучка весит 4 кг", "outcome": "replace", "proposal_id": 7,
        "category": "🐾 Коты", "key": "x", "memory_id": "mem-id", "was_updated": True, "debt_name": "", "link": "",
    })
    with patch("core.memory.parse_and_store", pas), \
         patch("miniapp.backend.routes.writes.notify_user", AsyncMock()) as notif, \
         patch("miniapp.backend.routes.writes.get_user_id", AsyncMock(return_value=FAKE_USER_ID)):
        r = client.post("/api/memory", json={"text": "Тучка весит 5 кг", "cat": None})
    assert r.status_code == 200
    assert notif.await_args.kwargs["reply_markup"]["inline_keyboard"]


# ── PATCH /api/memory/{id} — обратимая «неактуально» (#6) ───────────────────

def _owned(mem):
    """get_by_id as the repository answers it: the record only for its owner."""
    return AsyncMock(side_effect=lambda _id, *, user_id: mem if mem.user_id == user_id else None)


def test_memory_patch_toggles_is_current(client):
    mem = Memory(id="m-1", fact="была правдой", user_id=FAKE_USER_ID, is_current=True)
    with patch("miniapp.backend.routes.writes._memory_repo.get_by_id",
               _owned(mem)), \
         patch("miniapp.backend.routes.writes._memory_repo.set_current",
               AsyncMock(return_value=1)) as sc, \
         patch("miniapp.backend.routes.writes.get_user_id",
               AsyncMock(return_value=FAKE_USER_ID)):
        r = client.patch("/api/memory/m-1", json={"is_current": False})
    assert r.status_code == 200 and r.json() == {"ok": True, "is_current": False}
    sc.assert_awaited_once_with(["m-1"], False, user_id=FAKE_USER_ID)


def test_memory_patch_foreign_record_404s(client):
    mem = Memory(id="m-1", fact="чужое", user_id="someone-else", is_current=True)
    with patch("miniapp.backend.routes.writes._memory_repo.get_by_id",
               _owned(mem)), \
         patch("miniapp.backend.routes.writes.get_user_id",
               AsyncMock(return_value=FAKE_USER_ID)):
        r = client.patch("/api/memory/m-1", json={"is_current": False})
    assert r.status_code == 404


def test_memory_include_inactive_lists_deactivated(client):
    mems = [
        _mem_pg("m1", "актуальное", cat="🛒 Предпочтения"),
        Memory(id="m2", fact="неактуальное", category="🛒 Предпочтения", is_current=False),
    ]
    with patch("miniapp.backend.routes.memory._memory_repo.find_recent",
               AsyncMock(return_value=mems)) as fr, \
         patch("miniapp.backend.routes.memory.get_user_id",
               AsyncMock(return_value=FAKE_USER_ID)):
        r = client.get("/api/memory?include_inactive=1")
    assert r.status_code == 200
    by_id = {i["id"]: i for i in r.json()["items"]}
    assert by_id["m1"]["is_current"] is True
    assert by_id["m2"]["is_current"] is False
    assert fr.await_args.kwargs["is_current"] is None


def test_memory_search_structured_empty_result_carries_note(client):
    """Понятый запрос без фактов («не знаю») / неизвестное имя → пустой список + note для UI."""
    from core.memory_search import Result
    res = Result(route="unknown_person", kind="unknown_person", subject="unknown_person",
                 unknown_name="ваня")
    with patch("miniapp.backend.routes.memory._memory_repo.find_recent",
               AsyncMock(return_value=[_mem_pg("m1", "что-то", cat="🏠 Быт")])), \
         patch("miniapp.backend.routes.memory.answer", AsyncMock(return_value=res)), \
         patch("miniapp.backend.routes.memory.get_user_id",
               AsyncMock(return_value=FAKE_USER_ID)):
        r = client.get("/api/memory?q=что не любит ваня")
    body = r.json()
    assert body["items"] == [] and "ваня" in body["note"] and "Людях" in body["note"]


def test_memory_search_hybrid_hit_outside_visible_is_dropped(client):
    """Гибрид вернул запись, которой нет среди видимых (служебная категория и т.п.) —
    в выдачу не попадает."""
    visible = [_mem_pg("m1", "любит зелёный чай", cat="🛒 Предпочтения")]
    hidden = _mem_pg("hid", "служебное", cat="🏠 Быт")
    with patch("miniapp.backend.routes.memory._memory_repo.find_recent",
               AsyncMock(return_value=visible)), \
         patch("miniapp.backend.routes.memory.answer",
               AsyncMock(return_value=_res([hidden, visible[0]]))), \
         patch("miniapp.backend.routes.memory.get_user_id",
               AsyncMock(return_value=FAKE_USER_ID)):
        r = client.get("/api/memory?q=напиток")
    assert r.status_code == 200
    assert [i["id"] for i in r.json()["items"]] == ["m1"]


# ── DELETE /api/memory/{id} ──────────────────────────────────────────────────

def test_memory_delete_hard_deletes_owned_record(client):
    """Удаление зовёт репо .delete (жёсткий DELETE), не .archive —
    строка должна физически уйти из Postgres вместе с embedding/RAG."""
    mem = Memory(id="mem-1", fact="Kent = сигареты", user_id=FAKE_USER_ID)
    with patch("miniapp.backend.routes.writes._memory_repo.get_by_id",
               _owned(mem)), \
         patch("miniapp.backend.routes.writes._memory_repo.delete",
               AsyncMock(return_value=True)) as mem_delete, \
         patch("miniapp.backend.routes.writes.get_user_id",
               AsyncMock(return_value=FAKE_USER_ID)):
        r = client.delete("/api/memory/mem-1")
    assert r.status_code == 200
    assert r.json() == {"ok": True}
    mem_delete.assert_awaited_once_with("mem-1", user_id=FAKE_USER_ID)


def test_memory_delete_missing_record_404s(client):
    with patch("miniapp.backend.routes.writes._memory_repo.get_by_id",
               AsyncMock(return_value=None)), \
         patch("miniapp.backend.routes.writes.get_user_id",
               AsyncMock(return_value=FAKE_USER_ID)):
        r = client.delete("/api/memory/does-not-exist")
    assert r.status_code == 404


def test_memory_delete_other_users_record_404s_not_403():
    """Владение проверяется как у задач (_load_owned_task) — 404, не 403,
    чтобы не подтверждать существование чужой записи."""
    app.dependency_overrides[current_user_id] = lambda: FAKE_TG_ID
    other_users_mem = Memory(id="mem-2", fact="секрет другого юзера",
                              user_id="someone-elses-notion-id")
    try:
        with patch("miniapp.backend.routes.writes._memory_repo.get_by_id",
                   _owned(other_users_mem)), \
             patch("miniapp.backend.routes.writes._memory_repo.delete",
                   AsyncMock(return_value=True)) as mem_delete, \
             patch("miniapp.backend.routes.writes.get_user_id",
                   AsyncMock(return_value=FAKE_USER_ID)):
            r = TestClient(app).delete("/api/memory/mem-2")
        assert r.status_code == 404
        mem_delete.assert_not_awaited()
    finally:
        app.dependency_overrides.clear()


def test_memory_delete_401_without_init_data():
    app.dependency_overrides.clear()
    c = TestClient(app)
    assert c.delete("/api/memory/mem-1").status_code == 401


@pytest.mark.parametrize("task_id", ["2", ""])
def test_a_deleted_twin_does_not_hide_the_points_of_the_open_task(client, task_id):
    from types import SimpleNamespace
    from core.repos.pg_nexus_lists_repo import ListItem

    def task(number, status):
        return SimpleNamespace(id=number, title="Выбрать полку", status=status, deadline="", reminder="", repeat="Нет", repeat_time="",
                               category="", priority="🟡 Важно", deadline_all_day=False)
    points = [ListItem(id="c1", name="измерить стену", list_type="чеклист", status="not_started", group_name="Выбрать полку", task_id=task_id)]
    with patch("miniapp.backend.routes.lists._nexus_lists_repo") as lists_repo, patch("miniapp.backend.routes.lists._tasks_repo") as tasks_repo, \
         patch("miniapp.backend.routes.lists.today_user_tz", AsyncMock(return_value=(date(2026, 12, 28), 3))), \
         patch("miniapp.backend.routes.lists.get_user_id", AsyncMock(return_value=FAKE_USER_ID)):
        lists_repo.get_summary_items = AsyncMock(return_value=points)
        tasks_repo.list_all = AsyncMock(return_value=[task(1, "Archived"), task(2, "Not started")])      # the deleted one was touched last
        assert [i["id"] for i in client.get("/api/lists?type=check").json()["items"]] == ["c1"]
        tasks_repo.list_all = AsyncMock(return_value=[task(1, "Not started"), task(2, "Archived")])
        seen = client.get("/api/lists?type=check").json()["items"]
        assert [i["id"] for i in seen] == ([] if task_id else ["c1"])        # its own task is closed: by number it is known
