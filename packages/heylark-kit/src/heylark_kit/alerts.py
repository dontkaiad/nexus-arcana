"""Шаблон алертов ops-группы. Только тексты: транспорт, токен лог-бота и топики остаются в приложении.

В обычный алерт не попадают данные пользователя: класс исключения, место в коде, счётчики.
"""
from __future__ import annotations

import html
import re
from typing import Dict, Tuple

# ключ → (эмодзи проекта, имя) как в heylark-infra/ops/topics.env
LABELS: Dict[str, Tuple[str, str]] = {
    "nexus": ("☀️", "nexus"),
    "arcana": ("🌒", "arcana"),
    "zarya": ("⭐", "zarya"),
    "kai-mcp": ("🔌", "kai-mcp"),
    "atelier": ("👗", "atelier"),
}
MAX_TITLE = 1000
MAX_BODY = 2000
DEPLOY_TITLE_MAX = 1200  # как MAX_TITLE в ops-notify.sh


def _cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _header(bot: str, emoji: str, word: str) -> str:
    e, name = LABELS.get(bot, LABELS["nexus"])
    return f"{emoji} <b>{e} {name}</b> · {word}"


def format_alert(bot: str, emoji: str, word: str, title: str = "", body: str = "") -> str:
    """Шапка, заголовок, курсивная строка. Заголовок и body экранируются (parse_mode HTML)."""
    msg = _header(bot, emoji, word)
    if title:
        msg += "\n" + html.escape(_cut(title, MAX_TITLE), quote=False)
    if body:
        msg += "\n<i>" + html.escape(_cut(body, MAX_BODY), quote=False) + "</i>"
    return msg


def format_deploy_ok(bot: str, subject: str, sha: str) -> str:
    """«deploy_ok» ровно как у ops-notify.sh: шапка без «·», тема коммита (если есть), sha в <code>.
    Тема сначала экранируется, потом режется, чтобы на краю не осталась половина HTML-сущности."""
    emoji, name = LABELS[bot]
    title = html.escape(subject, quote=False)
    if len(title) > DEPLOY_TITLE_MAX:
        title = re.sub(r"&[a-z#0-9]{0,6}$", "", title[:DEPLOY_TITLE_MAX]) + "…"
    lines = [f"✅ <b>{emoji} {name}</b> deployed", title, f"<code>{html.escape(sha[:7], quote=False)}</code>"]
    return "\n".join(line for line in lines if line)


def format_event(bot: str, emoji: str, word: str, html_text: str) -> str:
    """Шапка шаблона + содержимое КАК ЕСТЬ (уже HTML-безопасное, экранирует вызывающий). Для событий,
    чей текст владелица решила не менять (транскрипты, метки Claude, аудит броней)."""
    return f"{_header(bot, emoji, word)}\n{html_text}"


_CLASS_RE = re.compile(r"^([A-Za-z_][\w.]*(?:Error|Exception|Exit|Warning|Interrupt|Timeout|TimedOut|Cancelled)):")
_FRAME_RE = re.compile(r'File "[^"]*?([^/\\"]+)", line (\d+), in (\w+)')


def tb_summary(traceback_text: str) -> Tuple[str, str]:
    """(класс исключения, «файл:строка in функция») из ТЕКСТА трейсбэка. Сообщение исключения не берётся.
    Класс распознаётся только по строгому виду «…Error:» (текст пользователя вроде «Привет: мир» не пройдёт)."""
    cls = where = ""
    try:
        lines = [ln for ln in (traceback_text or "").strip().splitlines() if ln.strip()]
        if lines:
            m = _CLASS_RE.match(lines[-1].strip())
            if m:
                cls = m.group(1).rsplit(".", 1)[-1]
        frames = _FRAME_RE.findall(traceback_text or "")
        if frames:
            f, ln, fn = frames[-1]
            where = f"{f}:{ln} in {fn}"
    except Exception:  # noqa: BLE001
        pass
    return cls, where
