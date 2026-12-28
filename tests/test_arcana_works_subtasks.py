"""tests/test_arcana_works_subtasks.py — /api/arcana/works отдаёт подзадачи
одним batch-запросом + Arcana-кнопка работает через общий core router.
"""
from __future__ import annotations

from datetime import date
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

import arcana.deeds.works as works_deeds
from fastapi.testclient import TestClient

from miniapp.backend.app import app
from miniapp.backend.auth import current_user_id


FAKE_TG = 700000001
FAKE_NOTION = "user-notion-id-42"


@pytest.fixture
def client():
    app.dependency_overrides[current_user_id] = lambda: FAKE_TG
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


def _pg_work(wid, title):
    from arcana.repos.works_repo import Work
    return Work(
        id=str(wid), title=title, priority="Можно потом",
        deadline_str="", category_str="", has_client=False,
        status="open", client_id=None, deadline_dt=None,
        reminder_dt=None, deadline_iso="", category="",
    )


def _mock_inv_repo(items=None):
    m = MagicMock()
    m.get_items_for_works = AsyncMock(return_value=items or [])
    return m


def test_arcana_works_payload_contains_subtasks(client):
    """После миграции Списки на PG: subtasks берутся из arcana_inventory."""
    pg_works = [_pg_work("w1", "Подготовить колоду"), _pg_work("w2", "Закупить свечи")]
    mock_repo = MagicMock()
    mock_repo.list_all = AsyncMock(return_value=pg_works)

    today = date(2026, 5, 3)
    with patch("miniapp.backend.routes.arcana_today._pg_works_repo", mock_repo), \
         patch("miniapp.backend.routes.arcana_today._arcana_inv_repo_lists",
               _mock_inv_repo([])), \
         patch("miniapp.backend.routes.arcana_today.load_clients_map",
               AsyncMock(return_value={})), \
         patch("miniapp.backend.routes.arcana_today.today_user_tz",
               AsyncMock(return_value=(today, 3))), \
         patch("miniapp.backend.routes.arcana_today.get_user_id",
               AsyncMock(return_value=FAKE_NOTION)):
        r = client.get("/api/arcana/works")

    assert r.status_code == 200, r.text
    data = r.json()
    assert data["total"] == 2
    by_id = {w["id"]: w for w in data["works"]}
    assert "subtasks" in by_id["w1"]
    assert by_id["w1"]["subtasks"] == []
    assert by_id["w2"]["subtasks"] == []


def test_arcana_works_subtasks_populated(client):
    """Когда arcana_inventory.get_items_for_works возвращает items — они видны в ответе."""
    from core.repos.pg_nexus_lists_repo import InventoryItem
    pg_works = [_pg_work("42", "Расклад")]
    sub = InventoryItem(
        id="99", name="Зажечь свечу", list_type="чеклист",
        status="not_started", works_id="42",
    )
    mock_repo = MagicMock()
    mock_repo.list_all = AsyncMock(return_value=pg_works)

    today = date(2026, 5, 3)
    with patch("miniapp.backend.routes.arcana_today._pg_works_repo", mock_repo), \
         patch("miniapp.backend.routes.arcana_today._arcana_inv_repo_lists",
               _mock_inv_repo([sub])), \
         patch("miniapp.backend.routes.arcana_today.load_clients_map",
               AsyncMock(return_value={})), \
         patch("miniapp.backend.routes.arcana_today.today_user_tz",
               AsyncMock(return_value=(today, 3))), \
         patch("miniapp.backend.routes.arcana_today.get_user_id",
               AsyncMock(return_value=FAKE_NOTION)):
        r = client.get("/api/arcana/works")

    assert r.status_code == 200, r.text
    data = r.json()
    work = data["works"][0]
    assert work["id"] == "42"
    assert len(work["subtasks"]) == 1
    assert work["subtasks"][0]["id"] == "99"
    assert work["subtasks"][0]["name"] == "Зажечь свечу"
    assert work["subtasks"][0]["done"] is False


def _works_ctx(mock_repo, today=date(2026, 5, 3), tz=3):
    from contextlib import ExitStack
    st = ExitStack()
    st.enter_context(patch("miniapp.backend.routes.arcana_today._pg_works_repo", mock_repo))
    st.enter_context(patch("miniapp.backend.routes.arcana_today._arcana_inv_repo_lists", _mock_inv_repo([])))
    st.enter_context(patch("miniapp.backend.routes.arcana_today.load_clients_map", AsyncMock(return_value={})))
    st.enter_context(patch("miniapp.backend.routes.arcana_today.today_user_tz", AsyncMock(return_value=(today, tz))))
    st.enter_context(patch("miniapp.backend.routes.arcana_today.get_user_id", AsyncMock(return_value=FAKE_NOTION)))
    return st


def _work(wid, title, *, status="open", category="", deadline_iso="", deadline_dt=None):
    from arcana.repos.works_repo import Work
    return Work(id=wid, title=title, priority="Важно", deadline_str="",
                category_str="", has_client=False, status=status, client_id=None,
                category=category, deadline_dt=deadline_dt, reminder_dt=None,
                deadline_iso=deadline_iso)


def test_arcana_works_filter_active_excludes_closed_and_overdue(client):
    """#153: filter=active — открытые не просроченные; done/archived/overdue вне."""
    from datetime import datetime, timezone
    past = datetime(2026, 4, 1, tzinfo=timezone.utc)
    all_works = [
        _work("w1", "Открытая"),
        _work("w2", "Готово", status="done"),
        _work("w3", "Отменена", status="archived"),
        _work("wover", "Просрочена", deadline_dt=past, deadline_iso=past.isoformat()),
    ]
    mock_repo = MagicMock(list_all=AsyncMock(return_value=all_works))
    with _works_ctx(mock_repo):
        data = client.get("/api/arcana/works?filter=active").json()
    assert [w["id"] for w in data["works"]] == ["w1"]
    assert data["counts"] == {"active": 1, "overdue": 1, "done": 2}


def test_arcana_works_filter_overdue(client):
    from datetime import datetime, timezone
    past = datetime(2026, 4, 1, tzinfo=timezone.utc)
    all_works = [_work("w1", "Открытая"),
                 _work("wover", "Просрочена", deadline_dt=past, deadline_iso=past.isoformat())]
    mock_repo = MagicMock(list_all=AsyncMock(return_value=all_works))
    with _works_ctx(mock_repo):
        data = client.get("/api/arcana/works?filter=overdue").json()
    assert [w["id"] for w in data["works"]] == ["wover"]
    assert data["works"][0]["is_overdue"] is True


def test_arcana_works_filter_done_shows_closed(client):
    all_works = [_work("w1", "Открытая"),
                 _work("w9", "Расклад Уле", status="done", category="🃏 Расклад"),
                 _work("w8", "Архив", status="archived")]
    mock_repo = MagicMock(list_all=AsyncMock(return_value=all_works))
    with _works_ctx(mock_repo):
        data = client.get("/api/arcana/works?filter=done").json()
    ids = {w["id"] for w in data["works"]}
    assert ids == {"w9", "w8"}


def test_arcana_works_bad_filter_falls_back_to_active(client):
    mock_repo = MagicMock(list_all=AsyncMock(return_value=[_work("w1", "X")]))
    with _works_ctx(mock_repo):
        data = client.get("/api/arcana/works?filter=nope").json()
    assert data["filter"] == "active" and [w["id"] for w in data["works"]] == ["w1"]


@pytest.mark.asyncio
async def test_subtasks_handler_full_uuid_no_scan():
    """Кнопка с PG id → pending ставится с точным task_id, db_query не вызывается."""
    from core.subtasks_handler import task_subtask_cb

    PG_ID = "59"

    call = MagicMock()
    call.from_user.id = 7
    call.data = f"task_subtask_work_{PG_ID}"
    call.message = MagicMock()
    call.message.text = "⚡ Работа создана!\n📌 Подготовить колоду\nfoo"
    call.message.edit_reply_markup = AsyncMock()
    call.message.answer = AsyncMock()
    call.answer = AsyncMock()

    captured = {}

    def fake_set(uid, data):
        captured["uid"] = uid
        captured["data"] = data

    with patch("core.list_manager.pending_set", fake_set), \
         patch("core.user_manager.get_user_id", AsyncMock(return_value="notion-u-42")), \
         patch("arcana.repos.pg_works_repo.PgWorksRepo.find_by_id",
               AsyncMock(return_value=MagicMock(title="Подготовить колоду", user_id="notion-u-42"))):
        await task_subtask_cb(call)

    assert captured.get("uid") == 7
    assert captured["data"]["action"] == "subtask_items"
    assert captured["data"]["rel_type"] == "work"
    assert captured["data"]["task_id"] == PG_ID, (
        "task_id должен быть полным PG id, а не усечённым"
    )
    assert captured["data"]["task_name"] == "Подготовить колоду"
    assert captured["data"]["bot"] == "arcana"
    assert captured["data"]["user_id"] == "notion-u-42", (
        "user_id должен быть реальным, не пустой строкой"
    )
    call.message.answer.assert_awaited_once()


@pytest.mark.asyncio
async def test_subtasks_handler_truncated_id_not_found_fails_gracefully():
    """Регрессия #109: нечисловой id не найден в db → ошибка юзеру, сирота НЕ создаётся.

    Старый код: task_id = id_prefix (усечённый) → pending_set вызывался с невалидным id.
    Новый код: task_id = None → сообщение об ошибке → return (pending_set НЕ вызывается).
    """
    from core.subtasks_handler import task_subtask_cb

    call = MagicMock()
    call.from_user.id = 7
    call.data = "task_subtask_work_abc123def456"  # не числовой PG id
    call.message = MagicMock()
    call.message.text = "⚡ Работа создана!\n📌 Колода\nfoo"
    call.message.edit_reply_markup = AsyncMock()
    call.message.answer = AsyncMock()
    call.answer = AsyncMock()

    captured = {}

    def fake_set(uid, data):
        captured["uid"] = uid
        captured["data"] = data

    # db_query возвращает пустой список — задача не найдена
    with patch("core.list_manager.pending_set", fake_set), \
         patch("core.user_manager.get_user_id", AsyncMock(return_value="u")):
        await task_subtask_cb(call)

    # pending_set НЕ должен был вызваться — сирота не создаётся
    assert "data" not in captured, (
        "pending_set не должен вызываться при неразрешённом task_id"
    )
    # Пользователь получает сообщение об ошибке
    call.message.answer.assert_awaited_once()
    error_text = call.message.answer.call_args.args[0]
    assert "Не нашла эту работу" in error_text


@pytest.mark.asyncio
async def test_work_save_attaches_subtasks_button():
    """После cb_work_save финальное сообщение содержит кнопку 📋 Подзадачи
    с правильным callback_data."""
    import arcana.handlers.work_preview as wp
    import os, tempfile
    tmp = tempfile.NamedTemporaryFile(suffix="_pw_subtasks_btn.db", delete=False).name
    if os.path.exists(tmp):
        os.remove(tmp)
    wp._PENDING_DB = tmp

    slug = wp._make_slug(7)
    wp._pending_set(7, slug, {
        "title": "Колода", "category": "✨ Ритуал",
        "priority": "Важно", "work_type": "🌟 Личная",
        "client_name": None, "client_id": None,
        "deadline": None, "reminder": None,
        "msg_id": 1, "chat_id": 100, "user_id": "u",
    })

    call = MagicMock()
    call.from_user.id = 7
    call.data = f"work_save:{slug}"
    call.message = MagicMock()
    call.message.chat.id = 100
    call.message.message_id = 1
    call.message.edit_text = AsyncMock()
    call.message.answer = AsyncMock()
    call.answer = AsyncMock()

    with patch.object(works_deeds._repo, "record", AsyncMock(return_value=("123456789", 1))), \
         patch("arcana.handlers.work_preview.get_user_tz",
               AsyncMock(return_value=3)), \
         patch("core.message_pages.save_message_page", AsyncMock()):
        await wp.cb_work_save(call)

    edit_kwargs = call.message.edit_text.call_args.kwargs
    kb = edit_kwargs.get("reply_markup")
    assert kb is not None
    flat = [b for row in kb.inline_keyboard for b in row]
    cbs = [b.callback_data for b in flat]
    subtask_cb = next((c for c in cbs if c.startswith("task_subtask_work_")), None)
    assert subtask_cb is not None
    # После фикса #109: callback_data содержит полный page_id, а не усечённый prefix
    page_id_part = subtask_cb.removeprefix("task_subtask_work_")
    assert page_id_part == "123456789", (
        f"Ожидали полный page_id в callback_data, получили: {page_id_part!r}"
    )
    assert "work_ok" in cbs


# ── Regression #110: user_id stored in pending ────────────────────────


@pytest.mark.asyncio
async def test_subtasks_handler_stores_real_user_id():
    """Регрессия #110: pending должен содержать реальный user_id, а не ''.

    Старый код: 'user_id': '' → pending.get('user_id', fallback) = ''
    (ключ существует со значением '') → 🪪 Пользователи не ставилась на чеклист-пункты.
    Новый код: get_user_id(tg_id) → реальный id → pending.get(...) or fallback = реальный id.
    """
    from core.subtasks_handler import task_subtask_cb

    PG_ID = "77"

    call = MagicMock()
    call.from_user.id = 42
    call.data = f"task_subtask_task_{PG_ID}"
    call.message = MagicMock()
    call.message.text = "⚡ Задача создана!\n📌 Отладить код\nfoo"
    call.message.edit_reply_markup = AsyncMock()
    call.message.answer = AsyncMock()
    call.answer = AsyncMock()

    captured = {}

    def fake_set(uid, data):
        captured["data"] = data

    with patch("core.list_manager.pending_set", fake_set), \
         patch("core.user_manager.get_user_id",
               AsyncMock(return_value="real-notion-page-id")), \
         patch("core.repos.pg_tasks_repo.PgTasksRepo.retrieve_page",
               AsyncMock(return_value=MagicMock(title="Отладить код", user_id="real-notion-page-id"))):
        await task_subtask_cb(call)

    assert "data" in captured, "pending_set должен был вызваться"
    stored_uid = captured["data"]["user_id"]
    assert stored_uid == "real-notion-page-id", (
        f"Ожидали реальный user_id, получили: {stored_uid!r} "
        "(пустая строка = баг #110)"
    )


def test_arcana_works_list_shows_only_a_user_set_duration(client):
    """Карточка получает длительность, заданную пользователем; авто-слот Зари (60) в ней не показываем."""
    user_w, auto_w, none_w = _pg_work("w1", "Свой"), _pg_work("w2", "Слот"), _pg_work("w3", "Без")
    user_w.duration_min, user_w.duration_source = 90, "user"
    auto_w.duration_min, auto_w.duration_source = 60, "auto"
    mock_repo = MagicMock()
    mock_repo.list_all = AsyncMock(return_value=[user_w, auto_w, none_w])
    with patch("miniapp.backend.routes.arcana_today._pg_works_repo", mock_repo), \
         patch("miniapp.backend.routes.arcana_today._arcana_inv_repo_lists", _mock_inv_repo([])), \
         patch("miniapp.backend.routes.arcana_today.load_clients_map", AsyncMock(return_value={})), \
         patch("miniapp.backend.routes.arcana_today.today_user_tz",
               AsyncMock(return_value=(date(2026, 5, 3), 3))), \
         patch("miniapp.backend.routes.arcana_today.get_user_id", AsyncMock(return_value=FAKE_NOTION)):
        data = client.get("/api/arcana/works").json()
    by_id = {w["id"]: w for w in data["works"]}
    assert (by_id["w1"]["duration_min"], by_id["w2"]["duration_min"], by_id["w3"]["duration_min"]) == (90, None, None)


# ── #693: the name comes from the record, never from the words of the message ──


async def _press(rel: str, *, owner: str, record):
    from core.subtasks_handler import task_subtask_cb
    call = MagicMock()
    call.from_user.id = 7
    call.data = f"task_subtask_{rel}_59"
    call.message.text = "Полить <фикус>\nзавтра в 19:00 · Прочее"      # the new card: no «📌» line
    call.message.edit_reply_markup = AsyncMock()
    call.message.answer = AsyncMock()
    call.answer = AsyncMock()
    stored = {}
    read = AsyncMock(return_value=record)
    with patch("core.list_manager.pending_set", lambda uid, data: stored.update(data)), \
         patch("core.user_manager.get_user_id", AsyncMock(return_value=owner)), \
         patch("core.repos.pg_tasks_repo.PgTasksRepo.retrieve_page", read), \
         patch("arcana.repos.pg_works_repo.PgWorksRepo.find_by_id", read):
        await task_subtask_cb(call)
    return stored, call.message.answer.await_args.args[0]


@pytest.mark.asyncio
@pytest.mark.parametrize("rel", ["task", "work"])
async def test_subtasks_are_named_after_the_record(rel):
    stored, said = await _press(rel, owner="u", record=MagicMock(title="Полить <фикус>", user_id="u"))
    assert stored["task_name"] == "Полить <фикус>"
    assert "«Полить &lt;фикус&gt;»" in said


@pytest.mark.asyncio
@pytest.mark.parametrize("rel,refusal", [("task", "Не нашёл это дело. Открой /tasks."),
                                         ("work", "Не нашла эту работу. Открой /works.")])
async def test_subtasks_of_a_record_that_is_not_hers_are_refused(rel, refusal):
    foreign = MagicMock(title="Чужое", user_id="other")
    for owner, record in (("u", foreign), ("", foreign), ("u", None)):
        stored, said = await _press(rel, owner=owner, record=record)
        assert stored == {} and said == refusal
