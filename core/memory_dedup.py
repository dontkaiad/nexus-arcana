"""core/memory_dedup.py — the run that finds repeated statements in the whole Memory (ADR-0056, #393).

Facts → statements (code; the model only for compound ones) → embeddings → clusters within a subject (the model says
which neighbours say nothing beyond the seed) → topics (names by the model). The result is a PLAN, a plain dict: nothing
is written here, `scripts/memory_dedup.py --apply` stores exactly the plan that was looked at."""
from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Dict, List, Optional, Sequence, Set, Tuple

from core import memory_repeats as words
from core.memory_subjects import is_system
from core.repos import pg_memory_repeats_repo as repo
from core.self_dedup import polarity

EDGE = 0.78                 # cosine of two statements that the model is asked about
BATCH = 30                  # neighbours per question
LONG = 90                   # a longer statement with several parts goes to the model
SPLIT_BATCH = 15
TOPIC_BATCH = 40
PAIR_BATCH = 20
EMBED_BATCH = 128
CONCURRENCY = 4
NO_TOPIC = "Без темы"

Ask = Callable[[str, str, int], Awaitable[str]]          # system, user, max_tokens
Embed = Callable[[List[str]], List[List[float]]]

SYSTEM_SPLIT = """Ты разбираешь память Кай. Каждую пронумерованную запись раздели на отдельные утверждения: каждое — самостоятельная фраза о том же субъекте, только словами записи. Ничего не добавляй, не пересказывай и не теряй: числа, даты, отрицания и причины остаются при своём утверждении. Если в записи одна мысль, верни один элемент.
Ответ — только JSON без пояснений: {"1": ["...", "..."], "2": ["..."]}"""

SYSTEM_SAME = """Ты ищешь повторы в памяти Кай. Дано основное утверждение и список других о том же субъекте.
Выбери те из списка, которые не сообщают НИЧЕГО сверх основного: та же мысль другими словами или её часть. Если утверждение добавляет деталь, уточнение, другую дату или число или говорит обратное, это не повтор.
canonical — одна формулировка основной мысли, только словами этих утверждений, не длиннее основного.
Ответ — только JSON без пояснений: {"same": [номера], "canonical": "..."}"""

SYSTEM_LOSS = """Ты проверяешь, можно ли убрать запись B из памяти Кай, если остаётся запись A. Обе об одном субъекте.
Для каждой пронумерованной пары: есть ли в B хоть что-то, чего нет в A, — деталь, уточнение, причина, место, время, имя, предмет, степень («очень», «иногда»), отрицание? Синонимы и другой порядок слов — не потеря.
Сомневаешься — "lost".
Ответ — только JSON без пояснений: {"1": "covered", "2": "lost"}"""

SYSTEM_TOPIC = """Разложи пронумерованные утверждения из памяти Кай по темам. Тема — одно-три слова о том, про что утверждение. Одна тема объединяет много утверждений: если подходит уже названная, бери её дословно.
Уже названные темы: {named}
Ответ — только JSON без пояснений: {{"1": "тема", "2": "тема"}}"""

_COMPOUND = re.compile(r",|\s(?:и|а|но|также|плюс)\s|\s[—–-]\s")
_NEGATION = re.compile(r"\b(?:не|ни|без)\b")
_GLUE = {"что", "как", "или", "так", "при", "это", "еще", "тоже", "такж", "кото", "чтоб", "плюс"}


@dataclass
class Statement:
    fact_id: int
    pos: int
    text: str


def subject_key(row: Any) -> str:
    if row.person_id:
        return f"p{row.person_id}"
    if row.cat_id:
        return f"c{row.cat_id}"
    return "r" + (row.related_to or "").strip().lower()


def subject_name(row: Any) -> str:
    if row.is_self:
        return "Я"
    return row.person_name or row.cat_name or row.related_to or "без субъекта"


def is_compound(value: str) -> bool:
    return len(value) > LONG and bool(_COMPOUND.search(value))


def faithful(parts: Sequence[str], source: str) -> bool:
    """The model's parts may stand for the statement only when no word, number or negation is added or lost."""
    joined = " ".join(parts)
    before, after = words.stems(source), words.stems(joined)
    return (len(parts) > 1 and all(p.strip() for p in parts) and words.numbers(source) == words.numbers(joined)
            and after <= before and before - after <= _GLUE
            and len(_NEGATION.findall(words.plain(joined))) >= len(_NEGATION.findall(words.plain(source))))


def lost_words(value: str, kept: str) -> Set[str]:
    """The words of `value` that the text which stays does not have."""
    return words.stems(value) - words.stems(kept) - _GLUE


def canonical_of(proposed: str, seed: str, members: Sequence[str]) -> str:
    """The model's wording, or the seed's own text when the wording brings something the statements do not have, or
    drops anything of the seed: the seed is the fullest statement, and the canonical text replaces it."""
    value = (proposed or "").strip().rstrip(".")
    sources = " ".join([seed, *members])
    if (not value or words.stems(value) - words.stems(sources) or words.numbers(value) - words.numbers(sources)
            or lost_words(seed, value) or words.numbers(seed) - words.numbers(value)
            or len(value) > 1.2 * max(len(s) for s in [seed, *members]) or polarity(value) != polarity(seed)):
        return seed
    return value


async def _split_compound(pending: Dict[int, List[str]], ask: Ask, stats: Dict[str, int]) -> None:
    """Replaces, in place, the compound statements by the model's parts when they pass `faithful`."""
    todo = [(fact_id, i, value) for fact_id, parts in pending.items() for i, value in enumerate(parts) if is_compound(value)]
    stats["compound"] = len(todo)
    gate = asyncio.Semaphore(CONCURRENCY)

    async def one(chunk):
        async with gate:
            try:
                answer = await ask(SYSTEM_SPLIT, "\n".join(f"{n}. {v}" for n, (_, _, v) in enumerate(chunk, 1)), 4000)
            except Exception:  # noqa: BLE001 — these statements stay whole
                stats["failed"] += 1
                return []
        got = words.parse_json(answer)
        if not isinstance(got, dict):
            stats["failed"] += 1
            return []
        done = []
        for n, (fact_id, i, value) in enumerate(chunk, 1):
            parts = got.get(str(n))
            if isinstance(parts, list) and all(isinstance(p, str) for p in parts) and faithful(parts, value):
                done.append((fact_id, i, [p.strip().rstrip(".;") for p in parts]))
        return done

    results = await asyncio.gather(*(one(todo[s:s + SPLIT_BATCH]) for s in range(0, len(todo), SPLIT_BATCH)))
    for fact_id, i, parts in sorted((x for r in results for x in r), reverse=True):      # from the end: indexes stay true
        pending[fact_id][i:i + 1] = parts
        stats["split_by_model"] += 1


async def _cluster(statements: List[Statement], edges: Sequence[Tuple[int, int, float]], ask: Ask,
                   stats: Dict[str, int]) -> List[Tuple[int, List[int], str]]:
    """(seed, members, canonical). Every member is judged against its seed: no chains. The fullest statements go first."""
    near: Dict[int, Dict[int, float]] = {}
    for a, b, cos in edges:
        near.setdefault(a, {})[b] = cos
        near.setdefault(b, {})[a] = cos
    queue = sorted(near, key=lambda i: (-len(words.stems(statements[i].text)), -len(near[i]), i))
    free: Set[int] = set(near)
    gate = asyncio.Semaphore(CONCURRENCY)
    out: List[Tuple[int, List[int], str]] = []

    async def judge(seed: int, others: List[int]) -> Tuple[int, List[int], str]:
        members: List[int] = []
        proposed = ""
        for start in range(0, len(others), BATCH):
            chunk = others[start:start + BATCH]
            user = f"Основное: {statements[seed].text}\nДругие:\n" + "\n".join(
                f"{n}. {statements[i].text}" for n, i in enumerate(chunk, 1))
            async with gate:
                try:
                    got = words.parse_json(await ask(SYSTEM_SAME, user, 900))
                except Exception:  # noqa: BLE001 — these neighbours stay unclustered
                    got = None
            if not isinstance(got, dict):
                stats["failed"] += 1
                continue
            said = [chunk[n - 1] for n in got.get("same") or [] if isinstance(n, int) and 0 < n <= len(chunk)]
            said = [i for i in said if not words.numbers(statements[i].text) - words.numbers(statements[seed].text)]
            members.extend(i for i in said if i not in members)
            proposed = proposed or (str(got.get("canonical") or "") if said else "")
        return seed, members, proposed

    while queue:
        wave, busy = [], set()                       # seeds whose neighbourhoods do not overlap are asked together
        for seed in queue:
            around = set(near[seed]) & free
            if around and not (around | {seed}) & busy:
                wave.append((seed, sorted(around, key=lambda i: (-near[seed][i], i))))
                busy |= around | {seed}
        if not wave:
            break
        for seed, members, proposed in await asyncio.gather(*(judge(s, o) for s, o in wave)):
            free.discard(seed)
            if members:
                free -= set(members)
                out.append((seed, members, canonical_of(proposed, statements[seed].text, [statements[i].text for i in members])))
        queue = [i for i in queue if i in free]
    return out


async def _verify(statements: List[Statement], found: List[Tuple[int, List[int], str]], ask: Ask,
                  stats: Dict[str, int]) -> List[Tuple[int, List[int], str]]:
    """A second, strict question for every member whose words the canonical text does not all have: would anything be
    lost without it? No clear «covered» → the statement stays where it is."""
    doubtful = [(n, i) for n, (_, members, canonical) in enumerate(found) for i in members
                if lost_words(statements[i].text, canonical)]
    gate = asyncio.Semaphore(CONCURRENCY)

    async def one(chunk):
        user = "\n".join(f"{k}. A: {found[n][2]}\n   B: {statements[i].text}" for k, (n, i) in enumerate(chunk, 1))
        async with gate:
            try:
                got = words.parse_json(await ask(SYSTEM_LOSS, user, 900))
            except Exception:  # noqa: BLE001 — not checked means not removed
                got = None
        if not isinstance(got, dict):
            stats["failed"] += 1
            got = {}
        return [pair for k, pair in enumerate(chunk, 1) if got.get(str(k)) != "covered"]

    apart = {pair for part in await asyncio.gather(*(one(doubtful[s:s + PAIR_BATCH])
                                                     for s in range(0, len(doubtful), PAIR_BATCH))) for pair in part}
    stats["kept_apart"] = len(apart)
    out = [(seed, [i for i in members if (n, i) not in apart], canonical) for n, (seed, members, canonical) in enumerate(found)]
    return [cluster for cluster in out if cluster[1]]


async def _topics(canonicals: Sequence[str], ask: Ask, stats: Dict[str, int]) -> List[str]:
    named: List[str] = []
    out = [NO_TOPIC] * len(canonicals)
    for start in range(0, len(canonicals), TOPIC_BATCH):
        chunk = canonicals[start:start + TOPIC_BATCH]
        try:
            got = words.parse_json(await ask(SYSTEM_TOPIC.format(named=", ".join(named) or "пока нет"),
                                             "\n".join(f"{n}. {v}" for n, v in enumerate(chunk, 1)), 1500))
        except Exception:  # noqa: BLE001
            got = None
        if not isinstance(got, dict):
            stats["failed"] += 1
            continue
        for n in range(1, len(chunk) + 1):
            value = got.get(str(n))
            if isinstance(value, str) and value.strip():
                topic = value.strip()[:60]
                topic = next((t for t in named if t.lower() == topic.lower()), topic[:1].upper() + topic[1:])
                out[start + n - 1] = topic
                if topic not in named:
                    named.append(topic)
    return out


async def build_plan(user_id: str, *, ask: Ask, embed: Embed) -> Tuple[Dict[str, Any], Dict[str, int]]:
    stats = {"facts": 0, "statements": 0, "compound": 0, "split_by_model": 0, "clusters": 0, "topics": 0, "failed": 0}
    rows = [r for r in await asyncio.to_thread(repo.all_facts, user_id) if not is_system(r.category, r.key_name)]
    facts = {r.id: r for r in rows}
    stored = await asyncio.to_thread(repo.stored_statements, user_id)

    parts: Dict[int, List[Tuple[int, str]]] = {}
    fresh: Dict[int, List[str]] = {}
    for r in rows:
        old = stored.get(r.id)
        if old and repo.compose(old) == r.fact_text:
            parts[r.id] = [(s.pos, s.text) for s in old if s.removed_by is None]
        else:
            fresh[r.id] = words.split(r.fact_text)
    await _split_compound(fresh, ask, stats)
    parts.update({fact_id: list(enumerate(values)) for fact_id, values in fresh.items()})

    statements = [Statement(fact_id, pos, value) for fact_id in sorted(parts) for pos, value in parts[fact_id]]
    stats["facts"], stats["statements"] = len(rows), len(statements)
    vectors: List[List[float]] = []
    for start in range(0, len(statements), EMBED_BATCH):
        chunk = [s.text for s in statements[start:start + EMBED_BATCH]]
        got = await asyncio.to_thread(embed, chunk)
        if len(got) != len(chunk):
            raise RuntimeError("embeddings are unavailable: no plan")
        vectors.extend(got)

    pairs = await asyncio.to_thread(
        repo.similar_pairs, [(i, subject_key(facts[s.fact_id]), vectors[i]) for i, s in enumerate(statements)], EDGE)
    apart = {frozenset(p) for p in await asyncio.to_thread(repo.rejected_pairs, user_id)}
    signs = [polarity(s.text) for s in statements]
    mine = [(s.fact_id, s.text) for s in statements]
    edges = [(a, b, cos) for a, b, cos in pairs if signs[a] == signs[b] and frozenset((mine[a], mine[b])) not in apart]

    found = await _verify(statements, await _cluster(statements, edges, ask, stats), ask, stats)
    topics = await _topics([c for _, _, c in found], ask, stats)
    clusters = []
    for (seed, members, canonical), topic in zip(found, topics):
        nodes = [seed, *members]
        confirmed = [i for i in nodes if facts[statements[i].fact_id].review_status == "confirmed"] or nodes
        keeper = min(confirmed, key=lambda i: (facts[statements[i].fact_id].source != "manual",
                                               len(parts[statements[i].fact_id]), statements[i].fact_id, statements[i].pos))
        row = facts[statements[keeper].fact_id]
        clusters.append({
            "person_id": row.person_id, "cat_id": row.cat_id, "related_to": row.related_to, "about": subject_name(row),
            "topic": topic, "canonical": canonical, "keeper": [statements[keeper].fact_id, statements[keeper].pos],
            "members": [[statements[i].fact_id, statements[i].pos] for i in nodes if i != keeper]})
    stats["clusters"] = len(clusters)
    stats["topics"] = len({(c["about"], c["topic"]) for c in clusters})
    plan = {"user_id": user_id,
            "facts": {str(r.id): {"text": r.fact_text, "mark": r.mark, "status": r.review_status} for r in rows},
            "statements": [[s.fact_id, s.pos, s.text] for s in statements], "clusters": clusters}
    return plan, stats


# ── what the plan would do ───────────────────────────────────────────────────

def changes(plan: Dict[str, Any], cluster: Dict[str, Any], statements: Dict[int, Dict[int, str]]) -> List[Dict[str, Any]]:
    """The facts this cluster would change: {fact_id, before, after (None: hidden), status, keeper}."""
    keeper_fact, keeper_pos = cluster["keeper"]
    out = []
    for fact_id in dict.fromkeys([keeper_fact] + [m[0] for m in cluster["members"]]):
        removed = {pos for f, pos in cluster["members"] if f == fact_id}
        before = plan["facts"][str(fact_id)]["text"]
        left, changed = [], bool(removed)
        for pos, value in sorted(statements[fact_id].items()):
            if pos in removed:
                continue
            if fact_id == keeper_fact and pos == keeper_pos and value != cluster["canonical"]:
                value, changed = cluster["canonical"], True
            left.append(value)
        out.append({"fact_id": fact_id, "before": before, "after": ("; ".join(left) if changed else before) if left else None,
                    "status": plan["facts"][str(fact_id)]["status"], "keeper": fact_id == keeper_fact})
    return out


def _by_fact(plan: Dict[str, Any]) -> Dict[int, Dict[int, str]]:
    out: Dict[int, Dict[int, str]] = {}
    for fact_id, pos, value in plan["statements"]:
        out.setdefault(fact_id, {})[pos] = value
    return out


def summary(plan: Dict[str, Any]) -> Dict[str, Any]:
    """Numbers only: what the plan would touch and how large the clusters are."""
    statements = _by_fact(plan)
    sizes, touched, rewritten, hidden, confirmed = [], set(), set(), set(), set()
    removed: Dict[int, Set[int]] = {}
    for cluster in plan["clusters"]:
        sizes.append(1 + len(cluster["members"]))
        for fact_id, pos in cluster["members"]:
            removed.setdefault(fact_id, set()).add(pos)
        for change in changes(plan, cluster, statements):
            touched.add(change["fact_id"])
            if change["after"] != change["before"]:
                rewritten.add(change["fact_id"])
                if change["status"] == "confirmed":
                    confirmed.add(change["fact_id"])
    hidden = {fact_id for fact_id, gone in removed.items() if gone >= set(statements[fact_id])}
    buckets = {"2": sum(n == 2 for n in sizes), "3–5": sum(3 <= n <= 5 for n in sizes),
               "6–10": sum(6 <= n <= 10 for n in sizes), "11+": sum(n > 10 for n in sizes)}
    return {"facts_in_clusters": len(touched), "facts_changed": len(rewritten), "facts_hidden": len(hidden),
            "confirmed_changed": len(confirmed), "statements_removed": sum(len(v) for v in removed.values()),
            "sizes": buckets}


def top_report(plan: Dict[str, Any], limit: int = 20) -> str:
    """The largest clusters with their texts: private, for a file outside the repository."""
    statements = _by_fact(plan)
    largest = sorted(plan["clusters"], key=lambda c: (-len(c["members"]), c["canonical"]))[:limit]
    lines = [f"# Крупнейшие кластеры повторов: {len(largest)} из {len(plan['clusters'])}", ""]
    for number, cluster in enumerate(largest, 1):
        lines.append(f"## {number}. {cluster['about']} · {cluster['topic']} · утверждений: {1 + len(cluster['members'])}")
        lines.append(f"**Останется:** {cluster['canonical']}")
        lines.append("")
        for change in changes(plan, cluster, statements):
            mark = "★ " if change["keeper"] else ""
            after = "скрыт как дубль" if change["after"] is None else (
                "без изменений" if change["after"] == change["before"] else change["after"])
            lines.append(f"- {mark}#{change['fact_id']} [{change['status']}] {change['before']} → {after}")
        lines.append("")
    return "\n".join(lines)
