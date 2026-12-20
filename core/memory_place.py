"""core/memory_place.py — step 1 of the consolidation (ADR-0058 §12): which section every fact belongs to.

One fact, one section; nothing is merged or reworded here. The sections can come from saved answers of earlier runs
(free: they are compared, and facts they disagree on are shown) and from the model, a few dozen facts per call, for the
facts nobody placed. Nothing is written to Memory."""
from __future__ import annotations

import json
import itertools
from collections import Counter
from datetime import date
from typing import Any, Dict, List, Optional, Sequence, Tuple

from core import memory_consolidate as cons

BATCH = 40                                   # facts per model call
PSEUDO = (cons.DROP_APP, cons.CARE_ITEM, cons.CARE_ROUTINE)
_RULES = cons.SYSTEM[cons.SYSTEM.index("section — один код"): cons.SYSTEM.index("Ответ — только JSON")]

SYSTEM = """Ты раскладываешь записи памяти Кай по разделам. Все записи — об одном субъекте, он назван в начале.
По одной записи — один раздел. Текст записей не меняй, ничего не объединяй и не пропускай: каждый номер ровно один раз.
Интимные и сексуальные подробности — обычные факты: раскладывай по разделам, не отклоняй.

""" + _RULES + """Ответ — только JSON без пояснений и markdown:
{{"placed": [{{"id": 1, "section": "...", "about": "", "whose": "", "new_section": "", "name": "", "steps": []}}]}}"""


# ── sections from saved answers ──────────────────────────────────────────────

def placements(answer: str) -> Dict[int, str]:
    """fact id → section, from an answer of either shape (`facts` of the first runs, `groups` of the later ones)."""
    try:
        data = json.loads(answer[answer.index("{"): answer.rindex("}") + 1])
    except ValueError:
        return {}
    out: Dict[int, str] = {}
    for entry in data.get("groups") or data.get("facts") or []:
        if not isinstance(entry, dict):
            continue
        section = str(entry.get("section") or "").strip().lower()
        ids = [*(entry.get("ids") or []), *(i for w in entry.get("was") or [] if isinstance(w, dict) for i in w.get("ids") or [])]
        out.update({i: section for i in ids if isinstance(i, int) and section})
    return out


def subject_of(key: str) -> str:
    """«person:153:2» → «person:153», «self:food:1» → «self:food»: one subject, however it was cut."""
    return ":".join(key.split(":")[:2])


def votes(files: Dict[str, dict]) -> Tuple[Dict[int, Dict[str, str]], Dict[int, str]]:
    """→ ({fact id: {run: section}}, {fact id: subject}). A run that was cut off says nothing."""
    said: Dict[int, Dict[str, str]] = {}
    subjects: Dict[int, str] = {}
    for run, answers in files.items():
        for key, saved in answers.items():
            for i in saved["marks"]:
                subjects.setdefault(int(i), subject_of(key))
            if saved.get("truncated"):
                continue
            for i, section in placements(saved["answer"]).items():
                said.setdefault(i, {})[run] = section
    return said, subjects


def valid_codes(sections: Dict[str, Any], kind: str) -> set:
    return set(cons.open_codes(sections, kind)) | set(PSEUDO)


def kind_of(row) -> str:
    if row.cat_id:
        return cons.CAT
    return cons.PERSON if row.person_id and not row.is_self else cons.SELF


def label(code: str, sections: Dict[str, Any]) -> str:
    s = sections.get(code)
    return f"{s.topic_name} → {s.name}" if s else code


def compare(said: Dict[int, Dict[str, str]], subjects: Dict[int, str], rows: Dict[int, Any], sections: Dict[str, Any],
            runs: Sequence[str]) -> Tuple[str, Dict[str, Any], Dict[str, Dict[str, List[int]]]]:
    """→ (the report, the numbers, {"uncovered" | "disputed" | "all": {kind: ids}}). The report holds fact texts: private."""
    good: Dict[int, Dict[str, str]] = {}
    for i, row in rows.items():
        ok = valid_codes(sections, kind_of(row))
        good[i] = {run: code for run, code in said.get(i, {}).items() if code in ok}
    stats: Dict[str, Any] = {"facts": len(rows), "by_votes": {}, "agree": 0, "same_topic": 0, "different_topic": 0, "single": 0}
    per: Dict[str, Dict[str, int]] = {}
    split, agreed, uncovered, disputed, everything = [], {}, {}, {}, {}
    confused: Counter = Counter()
    for i, row in sorted(rows.items()):
        voters = good[i]
        subject = subjects.get(i, "?")
        everything.setdefault(kind_of(row), []).append(i)
        counts = per.setdefault(subject, {"facts": 0, "0": 0, "1": 0, "2": 0, "3": 0, "agree": 0, "topic": 0, "diff": 0})
        counts["facts"] += 1
        counts[str(min(len(voters), 3))] += 1
        stats["by_votes"][len(voters)] = stats["by_votes"].get(len(voters), 0) + 1
        if not voters:
            uncovered.setdefault(kind_of(row), []).append(i)
            continue
        codes = set(voters.values())
        if len(voters) == 1:
            stats["single"] += 1
        elif len(codes) == 1:
            stats["agree"] += 1
            counts["agree"] += 1
        elif len({c.split(".")[0] for c in codes}) == 1:
            stats["same_topic"] += 1
            counts["topic"] += 1
        else:
            stats["different_topic"] += 1
            counts["diff"] += 1
        if len(codes) > 1:
            split.append(i)
            disputed.setdefault(kind_of(row), []).append(i)
            confused.update(" ↔ ".join(pair) for pair in itertools.combinations(sorted(codes), 2))
        else:
            agreed.setdefault(codes.copy().pop(), []).append(i)

    out = ["# Шаг 1: раскладка по разделам из сохранённых проб", "",
           f"Проб: {len(runs)} ({', '.join(runs)}). Фактов: {len(rows)}. Модель не вызывалась.", "",
           "| Субъект | Фактов | Ни одна проба | Одна | Две | Три | Все согласны | Расходятся внутри темы | Расходятся по темам |",
           "|---|---|---|---|---|---|---|---|---|"]
    for subject, c in sorted(per.items()):
        out.append(f"| {subject} | {c['facts']} | {c['0']} | {c['1']} | {c['2']} | {c['3']} | {c['agree']} | {c['topic']} | {c['diff']} |")
    out += ["", "«Согласны» считается только у фактов, которые разложили две пробы и больше.", "",
            f"## Ответы расходятся: {len(split)}"]
    for i in split:
        out += ["", f"#{i}: {rows[i].fact_text[:200]}"] + [f"  - {run}: {label(code, sections)}" for run, code in good[i].items()]
    out += ["", "## Что чаще путают (пары разделов)", ""] + [
        f"  - {n}: " + " ↔ ".join(label(c, sections) for c in pair.split(" ↔ ")) for pair, n in confused.most_common(15)]
    left = [i for ids in uncovered.values() for i in ids]
    out += ["", f"## Не разложил никто: {len(left)}"] + [f"  - #{i}: {rows[i].fact_text[:200]}" for i in left]
    out += ["", f"## Раздел один у всех, кто ответил: {sum(len(v) for v in agreed.values())}"]
    for code, ids in sorted(agreed.items(), key=lambda p: label(p[0], sections)):
        out += ["", f"### {label(code, sections)} ({len(ids)})"] + [f"  - #{i}: {rows[i].fact_text[:140]}" for i in ids]
    return "\n".join(out) + "\n", stats, {"uncovered": uncovered, "disputed": disputed, "all": everything}


# ── the model, for what nobody placed ────────────────────────────────────────

def batches(ids: Sequence[int], size: int = BATCH) -> List[List[int]]:
    return [list(ids[i:i + size]) for i in range(0, len(ids), size)]


def prompt(kind: str, name: str, facts: Sequence[Any], sections: Dict[str, Any], today: date) -> Tuple[str, str]:
    lines = [f"  {code} — {sections[code].topic_name} → {sections[code].name}" for code in cons.open_codes(sections, kind)]
    subject = {cons.SELF: "сама Кай, владелица памяти", cons.PERSON: f"человек «{name}»", cons.CAT: f"кот «{name}»"}[kind]
    user = [f"Субъект: {subject}. Сегодня {today.isoformat()}.", ""] + [f"{f.id} | {f.fact_text}" for f in facts]
    return SYSTEM.format(sections="\n".join(lines)), "\n".join(user)


def parse_placed(answer: str, ids: Sequence[int], kind: str, sections: Dict[str, Any]) -> Optional[Dict[int, Dict[str, Any]]]:
    """None — not an answer. Each asked id once; a section that is not open becomes «общее» of its topic, or nothing."""
    try:
        data = json.loads(answer[answer.index("{"): answer.rindex("}") + 1])
        entries = data["placed"]
        assert isinstance(entries, list)
    except (ValueError, TypeError, KeyError, AssertionError):
        return None
    ok, free, out = valid_codes(sections, kind), set(ids), {}
    for entry in entries:
        if not isinstance(entry, dict) or entry.get("id") not in free:
            continue
        code = str(entry.get("section") or "").strip().lower()
        if code not in ok:
            code = f"{code.split('.', 1)[0]}.general"
            if code not in ok:
                continue
        free.discard(entry["id"])
        out[entry["id"]] = {"section": code, **{k: str(entry.get(k) or "").strip() for k in ("about", "whose", "new_section", "name")},
                            "steps": [str(s) for s in entry.get("steps") or [] if s]}
    return out
