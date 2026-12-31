"""The one way into the inbox of thoughts (#552, step B): typed text, voice, a photo caption and a forward.

It writes beside the old path and answers nothing. Off unless NEXUS_INBOX is set. The write runs in the background and a
failure of it is only logged (the class of the error, never the words), so the bot replies as before and no later.

Not a new thought: a command, a reply to a bot message, an answer to an open question of the bot (gates G1-G4, G7, G8 of
docs/specs/NEXUS_ENTRY.md). The same test is used for typed and spoken words. Only a forward (with its caption) is marked as someone
else's words; her own caption is her words.
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
from datetime import datetime, timezone
from typing import Optional

logger = logging.getLogger("nexus.inbox")

MAX_LINKS = 5
_tasks: set = set()
_rows: dict = {}             # (chat, message) → set when its row is in the database, before any page is opened


def enabled() -> bool:
    return os.environ.get("NEXUS_INBOX", "").strip().lower() in ("1", "true", "on", "yes")


def _question_open(uid: int, words: str) -> bool:
    """Reads the pending states of the gates and changes none of them."""
    from core import pending_kv
    from core.list_manager import pending_get
    from nexus.handlers import finance, tasks

    budget = finance._budget_get(uid)
    if budget and (budget.get("plan") or budget.get("state") in ("collecting", "adjusting", "awaiting_debt_strategy")):
        if not (budget.get("plan") and finance._is_other_domain_command(words)):
            return True
    windfall = pending_kv.get(uid, finance._PK_WINDFALL, ttl=1800)
    if (windfall and windfall.get("mode") == "split"):
        return True
    # only the states that take typed words (G3, G4): the ones that wait for a button leave a message to the classifier
    action = (pending_get(uid) or {}).get("action")
    if action in ("checklist_items", "subtask_items", "receipt_clarify"):
        return True
    if action in ("list_checkout", "list_checkout_split") and re.search(r"\d", words or "0"):
        return True
    return bool(tasks._pending_has(uid))


def _is_reply_to_bot(msg) -> bool:
    replied = getattr(msg, "reply_to_message", None)
    return bool(replied and replied.from_user and replied.from_user.is_bot)


def _links_of(msg, words: str, source: str) -> list:
    from core.link_preview import find_urls
    urls = find_urls(words)
    # a link hidden under a word (usual in forwards); a voice message has none
    if source != "voice":
        for e in (getattr(msg, "entities", None) or getattr(msg, "caption_entities", None) or []):
            url = getattr(e, "url", None)
            if getattr(e, "type", "") == "text_link" and url and url not in urls:
                urls.append(url)
    return urls[:MAX_LINKS]


class _Part:
    """One message on its way in. `fill` gives the words of a voice message once they are known."""

    def __init__(self, msg, user_id: str, source: str):
        self.msg, self.user_id = msg, user_id
        self.source = source
        self.foreign = bool(getattr(msg, "forward_origin", None))
        if getattr(msg, "forward_origin", None):
            self.source = "forward"
        self._last: Optional[asyncio.Task] = None

    def _spawn(self, coro_factory) -> None:
        previous = self._last
        key = (self.msg.chat.id, self.msg.message_id)
        _rows.setdefault(key, asyncio.Event())

        async def run():
            if previous is not None:
                await previous
            try:
                await coro_factory()
            except Exception as e:  # noqa: BLE001 — the inbox never breaks the reply
                logger.warning("inbox write failed (%s)", type(e).__name__)
            finally:
                _stored(key)

        self._last = asyncio.get_running_loop().create_task(run())
        _tasks.add(self._last)
        self._last.add_done_callback(_tasks.discard)

    async def _write(self, words: str, links: list) -> None:
        from nexus.repos import inbox_repo
        msg = self.msg
        sent = msg.date if isinstance(msg.date, datetime) else datetime.now(timezone.utc)
        thought = await inbox_repo.put_part(
            self.user_id, msg.chat.id, msg.message_id, sent, self.source, self.foreign, words)
        _stored((msg.chat.id, msg.message_id))
        if links and thought is not None:
            await self._open(thought, links)

    async def _open(self, thought: int, urls: list) -> None:
        """The addresses are stored first, so a restart while a page is loading loses none; then what the pages say."""
        from core import link_preview
        from nexus.repos import inbox_repo
        where = (self.user_id, self.msg.chat.id, self.msg.message_id)
        entries, to_open = [], []
        for url in urls:
            key = link_preview.link_key(url)
            seen = await inbox_repo.seen_link(self.user_id, key)
            if seen == thought or key in {e["key"] for e in entries}:
                continue
            if seen is not None:
                entries.append({"url": url, "key": key, "repeat_of": seen})
            else:
                entries.append({"url": url, "key": key})
                to_open.append(url)
        if entries:
            await inbox_repo.add_links(*where, entries)
        for url in to_open:
            await inbox_repo.add_links(*where, [(await link_preview.preview(url)).as_dict()])

    def accept(self, words: str) -> None:
        if words.startswith("/") or _question_open(self.msg.from_user.id, words):
            return
        from core import memory_secrets
        # a message with a secret leaves no address behind either, and none of its pages is opened
        links = [] if memory_secrets.find(words) else _links_of(self.msg, words, self.source)
        self._spawn(lambda: self._write(words, links))

    def hold(self) -> None:
        """A voice message takes its place before the words are known, so a text sent after it cannot overtake it."""
        if not _question_open(self.msg.from_user.id, ""):
            self._spawn(lambda: self._write("", []))

    def fill(self, words: Optional[str]) -> None:
        try:
            if words and not _question_open(self.msg.from_user.id, words):
                self.accept(words)
                return
            from nexus.repos import inbox_repo
            self._spawn(lambda: inbox_repo.drop_empty_part(self.user_id, self.msg.chat.id, self.msg.message_id))
        except Exception as e:  # noqa: BLE001
            logger.warning("inbox intake failed (%s)", type(e).__name__)


def take(msg, user_id: str, source: str, words: Optional[str] = None) -> Optional[_Part]:
    """`words` None means they are not known yet (voice). Returns None when the message is not for the inbox."""
    try:
        if not enabled() or not user_id or _is_reply_to_bot(msg):
            return None
        part = _Part(msg, user_id, source)
        if words is None:
            part.hold()
        elif words.strip():
            part.accept(words)
        return part
    except Exception as e:  # noqa: BLE001
        logger.warning("inbox intake failed (%s)", type(e).__name__)
        return None


def _stored(key: tuple) -> None:
    row = _rows.pop(key, None)
    if row is not None:
        row.set()


async def stored(chat_id: int, message_id: int) -> None:
    """Waits for the row of one message only: not for the writes of others, not for the pages."""
    row = _rows.get((chat_id, message_id))
    if row is not None:
        await row.wait()


async def drain() -> None:
    """Waits for the writes in flight; the agent calls it for every message."""
    await settled(_tasks)


async def settled(tasks: set) -> None:
    """Waits until nothing in the set is running. Finished tasks are skipped, not waited for: they leave the set by a
    callback, and on 3.12 awaiting them alone never gives the loop a turn to run it — the bot would spin at full CPU."""
    while pending := [t for t in tasks if not t.done()]:
        await asyncio.wait(pending)
