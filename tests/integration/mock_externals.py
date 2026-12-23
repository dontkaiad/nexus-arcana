"""Моки для Claude, OpenAI и бытовых функций — внешние зависимости интеграционных тестов."""
from __future__ import annotations

from unittest.mock import AsyncMock, patch
import json


def _fake_user_data(tg_id: int = 700000001) -> dict:
    """Данные пользователя как из get_user()."""
    return {
        "user_id": "test-user-notion-id",
        "name": "Кай",
        "role": "👑 Владелец",
        "permissions": {
            "nexus": True,
            "arcana": True,
            "finance": True,
        },
        "_ts": 9999999999,
    }


async def _fake_get_user(tg_id: int) -> dict:
    """Мок get_user — всегда находит пользователя."""
    return _fake_user_data(tg_id)


async def _fake_ask_claude(text_or_prompt, system=None, max_tokens=1024,
                           model=None, **kwargs):
    """Мок ask_claude — возвращает предсказуемый JSON-роутинг."""
    # Если это вызов из classify — нужно вернуть JSON с типом
    text = text_or_prompt.lower().strip() if isinstance(text_or_prompt, str) else ""

    # Задачи
    if any(w in text for w in ["задача ", "задач "]):
        return json.dumps([{
            "type": "task",
            "title": text.replace("задача ", "").strip(),
            "category": "💳 Прочее",
            "priority": "⚪ Можно потом",
            "deadline": None,
            "reminder": None,
            "repeat": "Нет"
        }])

    # Расходы
    if any(w in text for w in ["потратила", "расход"]):
        import re
        m = re.search(r"(\d+)", text)
        amt = int(m.group(1)) if m else 100
        return json.dumps([{
            "type": "expense",
            "amount": amt,
            "category": "🍜 Продукты",
            "description": text,
            "source": "💳 Карта",
        }])

    # Доходы
    if any(w in text for w in ["доход", "получила"]):
        return json.dumps([{
            "type": "income",
            "amount": 1000,
            "category": "💰 Зарплата",
            "description": text,
        }])

    # Заметки
    if "заметка" in text:
        return json.dumps([{
            "type": "note",
            "text": text,
            "tags": ["тест"],
        }])

    # Списки
    if any(w in text for w in ["купить", "купи "]):
        return json.dumps([{
            "type": "list_buy",
            "items": [{"name": text.replace("купить ", ""), "qty": "1"}],
        }])

    # Arcana-specific
    if "клиент" in text:
        return "new_client"
    if "ритуал" in text:
        return "ritual"
    if "работа" in text:
        return "work"
    if "гримуар" in text:
        return "grimoire_add"
    if "сколько" in text and "должн" in text:
        return "debt"
    if "сбыл" in text:
        return "verify"

    # Unknown
    return json.dumps([{"type": "unknown"}])


async def _fake_get_user_tz(tg_id):
    """Мок get_user_tz — UTC+3."""
    return 3


async def _fake_finance_add(*args, **kwargs):
    """Мок finance_add."""
    return "fake-finance-id"


async def _fake_work_add(*args, **kwargs):
    """Мок work_add."""
    return "fake-work-id"


def get_all_patches() -> list:
    """Вернуть список всех patch объектов для внешних зависимостей."""
    patches = [
        # User manager — критично для middleware
        patch("core.user_manager.get_user", side_effect=_fake_get_user),

        # Claude API
        patch("core.claude_client.ask_claude", side_effect=_fake_ask_claude),
        patch("core.claude_client.ask_claude_vision", new_callable=AsyncMock,
              return_value="Тестовый ответ vision"),

        patch("core.repos.finance_repo._repo.add", side_effect=_fake_finance_add),
        patch("arcana.handlers.work_preview._works_repo.create", side_effect=_fake_work_add),

        # Timezone
        patch("core.shared_handlers.get_user_tz", side_effect=_fake_get_user_tz),
    ]
    return patches
