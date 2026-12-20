"""core/memory_repeats.py — a repeat is a repeated STATEMENT, not a repeated fact (ADR-0056, #393).

Here: cutting a fact into statements (code), comparing words, and the check every new write passes (bot, MCP, import):
the same thought → no new row; the same thing with a detail or a changed value → `core/memory_write.py` acts on it; close
but not the same → written and marked «похоже на #id». Any failure of the embedding or the model → «new», the write goes on.
The run over the whole Memory is `core/memory_dedup.py`."""
from __future__ import annotations

import asyncio
import json
import logging
import re
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Dict, List, Optional, Sequence

from core import models
from core.claude_client import ask_claude
from core.memory_subjects import is_system
from core.rag import _embed
from core.repos import pg_memory_repeats_repo as repo
from core.self_dedup import polarity

logger = logging.getLogger("core.memory_repeats")

CANDIDATE = 0.72            # cosine: what the model is shown; lower than a repeat, the model decides
NEAREST = 5                 # candidates per new statement
TIMEOUT = 15.0              # seconds for the whole check: a save never waits longer

Ask = Callable[[str, str], Awaitable[str]]
Embed = Callable[[List[str]], List[List[float]]]

# ── statements and words ─────────────────────────────────────────────────────

_ABBR = re.compile(r"(?:^|[\s(])(?:т|г|гг|ул|см|им|др|пр|стр|руб|тыс|мин|сек|напр|кв|д|к|п|е)\.$", re.I)
_STARTS = re.compile(r"\s+[«\"(]?[A-ZА-ЯЁ]")
_WORD = re.compile(r"[a-zа-я]+")
_NUMBER = re.compile(r"\d+")


def split(value: str) -> List[str]:
    """Sentences and «;», outside brackets. A fact with one statement comes back as it was."""
    text_ = (value or "").strip()
    cuts, depth, start = [], 0, 0
    for i, char in enumerate(text_):
        if char in "([{«":
            depth += 1
        elif char in ")]}»":
            depth = max(0, depth - 1)
        elif depth == 0 and char == ";":
            cuts.append(text_[start:i])
            start = i + 1
        elif depth == 0 and char in ".!?…" and _STARTS.match(text_, i + 1) and not _ABBR.search(text_[:i + 1]):
            cuts.append(text_[start:i + 1])
            start = i + 1
    cuts.append(text_[start:])
    parts = [c.strip().rstrip(".;").strip() for c in cuts]
    parts = [p for p in parts if p]
    return parts if len(parts) > 1 else ([text_] if text_ else [])


def plain(value: str) -> str:
    return (value or "").lower().replace("ё", "е")


def stems(value: str) -> set:
    """The words that carry meaning, cut to four letters so that case endings do not matter."""
    return {w[:4] for w in _WORD.findall(plain(value)) if len(w) >= 3}


def numbers(value: str) -> set:
    return set(_NUMBER.findall(value or ""))


def normalized(value: str) -> str:
    return " ".join(re.findall(r"[a-zа-я0-9]+", plain(value)))


# ── the check of a new write ─────────────────────────────────────────────────

@dataclass
class Subject:
    person_id: Optional[int] = None
    cat_id: Optional[int] = None
    related_to: str = ""
    section_id: Optional[int] = None                    # neighbours of this section and facts without a section
    related_person_id: Optional[int] = None             # «о ком» a fact of the owner is
    exclude: Sequence[int] = ()                         # facts not to compare with (the fact being checked itself)


@dataclass
class Verdict:
    kind: str = "new"                                   # same | detail | changed | close | new
    fact_ids: List[int] = field(default_factory=list)   # the old facts: all matched for «same», the nearest for «close»
    text: str = ""                                      # the first old fact, for the reply to the owner
    status: str = ""                                    # its review status
    merged: str = ""                                    # «detail»: the old record with the new detail, as the model put it

    @property
    def fact_id(self) -> Optional[int]:
        return self.fact_ids[0] if self.fact_ids else None


SYSTEM = """Ты проверяешь, есть ли в памяти Кай новое утверждение. Даны пронумерованные новые утверждения и под каждым старые записи о том же субъекте с id.
Для каждого нового:
- "same" — одна из старых записей уже говорит всё, что в нём есть, пусть другими словами;
- "detail" — та же вещь, что в старой записи, но с новой деталью, которая старое не отменяет. Добавь поле "merged" — одна
  запись из старой и новой: все слова, числа и имена старой записи сохрани как есть, ничего своего не добавляй;
- "changed" — значение той же вещи изменилось (статус, возраст, место, кто с кем), старая запись больше не верна;
- "close" — запись об этом же, но ни объединить, ни заменить нельзя;
- "new" — такого в записях нет.
Ответ — только JSON без пояснений: [{"n": 1, "verdict": "same", "id": 12}]"""


async def ask_model(system: str, user: str) -> str:
    return await ask_claude(user, system=system, model=models.HAIKU_NEW, role="parse", temperature=0, max_tokens=1000,
                            strict=True, label="memory_repeats")


def parse_json(answer: str, opening: str = "{") -> Any:
    closing = {"{": "}", "[": "]"}[opening]
    try:
        return json.loads(answer[answer.index(opening):answer.rindex(closing) + 1])
    except ValueError:
        return None


async def _check(user_id: str, fact: str, subject: Subject, key: str, embed: Embed, ask: Ask) -> Verdict:
    rows = await asyncio.to_thread(repo.subject_facts, user_id, subject)
    if key and any(r.key_name == key for r in rows):
        return Verdict()                                                # the same row: the ordinary update handles it
    whole = normalized(fact)
    for r in rows:
        if whole and normalized(r.fact_text) == whole:
            return Verdict("same", [r.id], r.fact_text, r.review_status)
    parts = split(fact)
    if not rows or not parts:
        return Verdict()
    vectors = await asyncio.to_thread(embed, parts)
    if len(vectors) != len(parts):
        return Verdict()
    found = await asyncio.to_thread(repo.nearest, user_id, subject, vectors, NEAREST, CANDIDATE)
    if not any(found):
        return Verdict()
    texts = {r.id: r.fact_text for r in rows}
    statuses = {r.id: r.review_status for r in rows}
    user = "\n\n".join(
        f"{n}. {part}\n" + ("\n".join(f"   id {i}: {texts[i]}" for i in ids if i in texts) or "   (записей нет)")
        for n, (part, ids) in enumerate(zip(parts, found), 1))
    answer = parse_json(await ask(SYSTEM, user), "[")
    if not isinstance(answer, list):
        return Verdict()
    said: Dict[int, tuple] = {}
    for item in answer:
        try:
            n, verdict, fact_id = int(item["n"]) - 1, item.get("verdict"), int(item.get("id") or 0)
            merged = str(item.get("merged") or "").strip()
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
        if (not 0 <= n < len(parts) or verdict not in ("same", "detail", "changed", "close") or fact_id not in found[n]
                or fact_id not in texts):
            continue
        # code keeps what a model may miss: a negation or another number is never «the same»
        if verdict == "same" and (polarity(parts[n]) != polarity(texts[fact_id]) or numbers(parts[n]) - numbers(texts[fact_id])):
            verdict = "close"
        if verdict == "detail" and not merged:
            verdict = "close"
        said[n] = (verdict, fact_id, merged)
    if not said:
        return Verdict()
    ids = list(dict.fromkeys(said[n][1] for n in sorted(said)))
    other = [v for v in said.values() if v[0] != "same"]
    kind = "close"
    if len(said) == len(parts):
        if not other:
            kind = "same"
        elif len(other) == 1 and other[0][0] in ("detail", "changed"):       # one statement says something more
            kind, one, merged = other[0]
            return Verdict(kind, [one], texts[one], statuses[one], merged if kind == "detail" else "")
    return Verdict(kind, ids, texts[ids[0]], statuses[ids[0]])


async def check(user_id: str, fact: str, *, person_id: Optional[int] = None, cat_id: Optional[int] = None,
                related_to: str = "", category: str = "", key: str = "", section_id: Optional[int] = None,
                related_person_id: Optional[int] = None, exclude: Sequence[int] = (), embed: Optional[Embed] = None,
                ask: Optional[Ask] = None) -> Verdict:
    """What Memory already knows of a fact about to be written. Never raises; the log has the exception class only."""
    if is_system(category, key):
        return Verdict()
    embed = embed or (lambda texts: _embed(texts, input_type="document"))
    try:
        return await asyncio.wait_for(
            _check(user_id, fact, Subject(person_id, cat_id, related_to or "", section_id, related_person_id, exclude),
                   key, embed, ask or ask_model), TIMEOUT)
    except Exception as e:  # noqa: BLE001 — a failed check never loses a write
        logger.warning("repeat check failed (%s)", type(e).__name__)
        return Verdict()


async def touch(user_id: str, fact_ids: Sequence[int], *, confirm: bool, sources: Sequence[str] = ()) -> None:
    """The thought was said again: the old facts get one more mention and today's date; `confirm` — the owner said it."""
    await asyncio.to_thread(repo.touch, user_id, list(fact_ids), confirm=confirm, sources=list(sources))
