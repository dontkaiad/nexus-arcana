"""core/memory_place.py — step 1 of the consolidation (ADR-0058 §12): which section every fact belongs to.

One fact, one section; nothing is merged or reworded here. The sections can come from saved answers of earlier runs
(free: they are compared, and facts they disagree on are shown) and from the model, a few dozen facts per call, for the
facts nobody placed. Nothing is written to Memory."""
from __future__ import annotations

import json
import itertools
import re
from collections import Counter
from datetime import date
from typing import Any, Dict, List, Optional, Sequence, Tuple

from core import memory_consolidate as cons
from core import memory_place_guide as guide
from core import memory_words

BATCH = 40                                   # facts per model call
PSEUDO = (cons.DROP_APP, cons.CARE_ITEM, cons.CARE_ROUTINE)
_RULES = cons.SYSTEM[cons.SYSTEM.index("- аллергия на еду"): cons.SYSTEM.index("Ответ — только JSON")]

SYSTEM = """Ты раскладываешь записи памяти Кай по разделам. Все записи — об одном субъекте, он назван в начале.
По одной записи — один раздел. Текст записей не меняй, ничего не объединяй и не пропускай: каждый номер ровно один раз.
Интимные и сексуальные подробности — обычные факты: раскладывай по разделам, не отклоняй.

section — один код из списка (после двоеточия — что в раздел кладут и пример):
{sections}
""" + _RULES + "\n" + guide.BORDERS + """

Составная запись: в ней несколько разных мыслей, которые лягут в РАЗНЫЕ разделы (возраст + где живёт + статус + чувства).
Её режь на 2–4 части в поле parts: text каждой части — слова самой записи, без единого нового слова и без единого
потерянного (числа, даты, имена тоже), section — раздел этой части. Все части вместе говорят всё, что сказала запись.
Каждая часть — законченное предложение с подлежащим (имя, «Кай», он, она): имя и подлежащее из записи или о ком она,
повторяй в каждой части, если без них часть повисает («которого она описывает как панка» на карточке Марка →
«Кай описывает Марка как панка»). Обрубок без подлежащего не принимается, и запись остаётся целой.
Не режь ради нарезки: список («любит груши и сливы») и одна мысль в нескольких словах — одна запись, parts не нужен.
Простую запись не режь. section самой записи — раздел, в который она легла бы целиком, если резать нельзя.

Ответ — только JSON без пояснений и markdown:
{{"placed": [{{"id": 1, "section": "..."}}, {{"id": 2, "section": "...", "parts": [{{"text": "...", "section": "..."}}]}}]}}
Поля about, whose, new_section, name, steps добавляй (к записи или к части) только когда они нужны; пустые не пиши."""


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


def against(placed: Dict[str, Any], groups: Dict[str, Any], rows: Dict[int, Any], sections: Dict[str, Any]) -> Tuple[str, Dict[str, int]]:
    """The new placement against the old runs: where it differs from the facts they agreed on (the report is private)."""
    agreed, voters = groups["agreed"], groups["voters"]
    cut = {int(i): v for i, v in placed.items() if v.get("parts")}
    failed_cut = {int(i): v["split_failed"] for i, v in placed.items() if v.get("split_failed")}
    held = {int(i): v["check"] for i, v in placed.items() if v.get("check") and not v.get("parts")}
    new = {int(i): v["section"] for i, v in placed.items() if not v.get("check") and not v.get("parts")}
    same = [i for i in agreed if new.get(i) == agreed[i]]
    differs = [i for i in agreed if i in new and new[i] != agreed[i]]
    disputed = [i for i, v in voters.items() if len(set(v.values())) > 1 and i in new]
    with_a_run = [i for i in disputed if new[i] in voters[i].values()]
    nothing = [i for i in rows if i not in new and i not in held and i not in cut]
    general = sum(1 for c in new.values() if c.endswith(".general"))
    old_general = sum(1 for v in voters.values() for c in v.values() if c.endswith(".general"))
    numbers = {"agreed": len(agreed), "same": len(same), "differs": len(differs), "disputed": len(disputed),
               "joined_a_run": len(with_a_run), "joined_none": len(disputed) - len(with_a_run), "nothing": len(nothing),
               "general_new": general, "general_old": old_general, "held": len(held),
               "cut": len(cut), "cut_parts": sum(len(v["parts"]) for v in cut.values()), "cut_failed": len(failed_cut)}
    out = ["# Новая раскладка против прежних проб", "",
           f"- согласных фактов было: {len(agreed)}; новая раскладка с ними совпала: {len(same)}, разошлась: {len(differs)}",
           f"- спорных фактов: {len(disputed)}; новый раздел совпал с каким-то из прежних ответов: {len(with_a_run)}, "
           f"ни с одним: {len(disputed) - len(with_a_run)}",
           f"- без ответа модели: {len(nothing)}; на проверку (не разложены): {len(held)}",
           f"- разрезано на части: {len(cut)} фактов → {numbers_parts(cut)} частей; нарезка не прошла проверку слов: {len(failed_cut)}",
           f"- в «общее» новая раскладка поставила {general} из {len(new)}", "",
           f"## Расходится с тем, на чём пробы сошлись: {len(differs)}"]
    for i in differs:
        out += ["", f"#{i}: {rows[i].fact_text[:200]}", f"  - пробы сошлись: {label(agreed[i], sections)}",
                f"  - теперь: {label(new[i], sections)}"]
    out += ["", f"## Спорные, где новый ответ не совпал ни с одной пробой: {len(disputed) - len(with_a_run)}"]
    for i in disputed:
        if i not in with_a_run:
            out += ["", f"#{i}: {rows[i].fact_text[:200]}"] + [f"  - {run}: {label(c, sections)}" for run, c in voters[i].items()]
            out.append(f"  - теперь: {label(new[i], sections)}")
    out += ["", f"## Разрезано: {len(cut)}"]
    for i, value in sorted(cut.items()):
        out += ["", f"#{i}: {rows[i].fact_text}"]
        for part in value["parts"]:
            where = label(part["section"], sections) if part.get("section") else f"НА ПРОВЕРКУ ({part.get('check', '')})"
            out.append(f"  → [{where}] {part['text']}")
    out += ["", f"## Нарезка не прошла проверку слов, факт остался целым: {len(failed_cut)}"]
    for i, why in sorted(failed_cut.items()):
        out += ["", f"#{i}: {rows[i].fact_text}", f"  - почему: {why}",
                f"  - раздел целиком: {label(placed[str(i)]['section'], sections) if placed[str(i)].get('section') else '—'}"]
    out += ["", f"## На проверку, пока не разложены: {len(held)}"]
    for i, why in held.items():
        shown = placed[str(i)]
        out += ["", f"#{i}: {rows[i].fact_text[:200]}", f"  - почему: {why}",
                f"  - предложено: {label(shown.get('proposed') or shown['section'], sections) if shown.get('proposed') else '—'}"]
    if nothing:
        out += ["", f"## Модель не ответила: {len(nothing)}"] + [f"  - #{i}: {rows[i].fact_text[:140]}" for i in nothing]
    return "\n".join(out) + "\n", numbers


def numbers_parts(cut: Dict[int, Any]) -> int:
    return sum(len(v["parts"]) for v in cut.values())


def kind_of(row) -> str:
    if row.cat_id:
        return cons.CAT
    return cons.PERSON if row.person_id and not row.is_self else cons.SELF


def subject_key(row) -> str:
    """The subject a fact belongs to: a person's card, a cat's card, or the owner."""
    return f"person:{row.person_id}" if kind_of(row) == cons.PERSON else f"cat:{row.cat_id}" if row.cat_id else "self"


def label(code: str, sections: Dict[str, Any]) -> str:
    s = sections.get(code)
    return f"{s.topic_name} → {s.name}" if s else code


def compare(said: Dict[int, Dict[str, str]], subjects: Dict[int, str], rows: Dict[int, Any], sections: Dict[str, Any],
            runs: Sequence[str]) -> Tuple[str, Dict[str, Any], Dict[str, Dict[str, List[int]]]]:
    """→ (the report, the numbers, groups). groups: "uncovered" | "disputed" | "all" → {kind: ids}; "agreed" → {id: section}
    of the facts two runs or more placed alike; "voters" → {id: {run: section}}. The report holds fact texts: private."""
    good: Dict[int, Dict[str, str]] = {}
    for i, row in rows.items():
        ok = valid_codes(sections, kind_of(row))
        good[i] = {run: code for run, code in said.get(i, {}).items() if code in ok}
    stats: Dict[str, Any] = {"facts": len(rows), "by_votes": {}, "agree": 0, "same_topic": 0, "different_topic": 0, "single": 0}
    per: Dict[str, Dict[str, int]] = {}
    split, agreed, uncovered, disputed, everything, agreed_map = [], {}, {}, {}, {}, {}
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
            if len(voters) > 1:
                agreed_map[i] = next(iter(codes))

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
    return "\n".join(out) + "\n", stats, {"uncovered": uncovered, "disputed": disputed, "all": everything,
                                           "agreed": agreed_map, "voters": good}


# ── the model, for what nobody placed ────────────────────────────────────────

def batches(ids: Sequence[int], size: int = BATCH) -> List[List[int]]:
    return [list(ids[i:i + size]) for i in range(0, len(ids), size)]


def prompt(kind: str, name: str, facts: Sequence[Any], sections: Dict[str, Any], today: date) -> Tuple[str, str]:
    lines = [guide.line(code, sections[code].topic_name, sections[code].name) for code in cons.open_codes(sections, kind)]
    lines += [guide.line(cons.DROP_APP, "", "")] + ([guide.line(code, "", "") for code in PSEUDO[1:]] if kind == cons.SELF else [])
    subject = {cons.SELF: "сама Кай, владелица памяти", cons.PERSON: f"человек «{name}»", cons.CAT: f"кот «{name}»"}[kind]
    user = [f"Субъект: {subject}. Сегодня {today.isoformat()}.", ""] + [f"{f.id} | {f.fact_text}" for f in facts]
    return SYSTEM.format(sections="\n".join(lines)), "\n".join(user)


_OWNER = frozenset("кай она ее её ей ею я мне меня мной мою моё мое".split())
_HE = frozenset("он его ему им ним нём нем него нему они их".split())
_MONTH = r"(?:январ|феврал|март|апрел|ма[йя]|июн|июл|август|сентябр|октябр|ноябр|декабр)\w*"
_DATE_LEAD = re.compile(
    rf"^\W*(?:(?:на|в|с|к)\s+)?(?:(?:конец|начало|середину|начале|конце|середине)\s+)?"
    rf"(?:\d{{1,2}}\.\d{{1,2}}\.\d{{2,4}}|(?:\d{{1,2}}\s+)?{_MONTH}(?:\s+\d{{4}})?|\d{{4}})\.?\s*[,:]?\s*", re.I)


def _lead(text: str) -> List[str]:
    """The first words of a fact once a date at its start and a «не» are put aside."""
    rest = _DATE_LEAD.sub("", text.strip(), count=1)
    words = re.findall(r"[\w-]+", rest.lower().replace("ё", "е"))
    return words[1:] if words[:1] == ["не"] else words


def suspect(kind: str, text: str, code: str, names: Sequence[str] = ()) -> str:
    """Why a fact placed as «my feelings about a person» may not be that; empty — nothing to check.
    The subject is read from the start of the fact, after a date: «Кай», «она / её / ей», or a verb in the feminine past
    («приняла») is the owner; «он / его / ему» or a name of a person is him. On a person's card a text with no owner
    in front is about the person, so is a bare verb in the present («любит, когда Кай обнимает его»)."""
    if code != cons.FEELINGS:
        return ""
    words = _lead(text)
    first = words[0] if words else ""
    owner = first.replace("ё", "е") in _OWNER or memory_words.feminine_past(first)
    if kind == cons.PERSON:
        return "" if owner else "на карточке человека подлежащее не Кай: факт о нём самом?"
    if owner:
        return ""
    if first in _HE or (first and names and memory_words.lemmas_of([first]) & memory_words.lemmas_of(names)):
        return "подлежащее — человек, а не Кай: факт о нём самом?"
    return ""


MAX_PARTS = 4


def split_fault(source: str, parts: Sequence[str], ignore: Sequence[str] = ()) -> str:
    """Why parts cannot stand for the fact they were cut from; empty — they say its words and no others, all of them."""
    skip = memory_words.lemmas_of(ignore)
    said = memory_words.meaningful(source)
    got = [memory_words.meaningful(part) for part in parts]
    added = list(dict.fromkeys(w for words_ in got for w in memory_words.absent(words_, said, skip)))
    lost = memory_words.absent(said, [w for words_ in got for w in words_], skip)
    return "; ".join(f"{title}: {', '.join(found[:8])}" for title, found in (("добавлено", added), ("потеряно", lost)) if found)


def _place(entry: dict, text: str, kind: str, sections: Dict[str, Any], names: Sequence[str]) -> Dict[str, Any]:
    """One placement (a fact or a part of it): the section is a real one or the fact is held with the reason."""
    ok = set(cons.open_codes(sections, kind))
    code = str(entry.get("section") or "").strip().lower()
    value = {"section": code, **{k: str(entry.get(k) or "").strip() for k in ("about", "whose", "new_section", "name")},
             "steps": [str(s) for s in entry.get("steps") or [] if s]}
    if code == cons.DROP_APP:
        pass                                           # the owner's rule: notes about the analysis document are dropped
    elif code in PSEUDO:
        value.update(section="", check=f"модель предложила не раздел памяти ({code})")
    elif code not in ok:
        value.update(section="", check=f"такого раздела нет в справочнике: «{code[:60]}»")
    elif why := suspect(kind, text, code, names):
        value.update(section="", check=why, proposed=code)
    return value


def _cut(entry: dict, text: str, kind: str, sections: Dict[str, Any], names: Sequence[str],
         ignore: Sequence[str]) -> Tuple[List[Dict[str, Any]], str]:
    """→ (the parts, ""), or ([], why the fact stays whole). Parts are checked by their words, not by the model's word."""
    raw = entry.get("parts")
    if raw is None:
        return [], ""
    if not isinstance(raw, list) or not all(isinstance(p, dict) and str(p.get("text") or "").strip() for p in raw):
        return [], "части не разобраны"
    if not 2 <= len(raw) <= MAX_PARTS:
        return [], f"частей {len(raw)}: нужно от 2 до {MAX_PARTS}"
    why = split_fault(text, [str(p["text"]) for p in raw], ignore)
    if why:
        return [], why
    stump = next((str(p["text"]).strip() for p in raw if not memory_words.has_subject(str(p["text"]))), "")
    if stump:
        return [], f"часть без подлежащего: «{stump[:80]}»"
    parts = []
    for p in raw:
        value = _place(p, str(p["text"]), kind, sections, names)
        parts.append({**value, "text": str(p["text"]).strip()})
    if any(v.get("check", "").startswith("такого раздела") for v in parts):
        return [], "часть в разделе, которого нет в справочнике"
    return parts, ""


def parse_placed(answer: str, texts: Dict[int, str], kind: str, sections: Dict[str, Any],
                 names: Sequence[str] = (), ignore: Sequence[str] = ()) -> Optional[Dict[int, Dict[str, Any]]]:
    """None — not an answer. Each asked id once. A section that is not in the reference is not a placement: the fact
    gets `check` and no section; so does one the model put outside Memory (drop / Atelier) and one that
    `suspect` doubts. A fact cut into parts keeps them (`parts`, each placed like a fact) only if their words are the words
    of the fact (`ignore`: names that may come or go); otherwise it stays whole with `split_failed`."""
    try:
        data = json.loads(answer[answer.index("{"): answer.rindex("}") + 1])
        entries = data["placed"]
        assert isinstance(entries, list)
    except (ValueError, TypeError, KeyError, AssertionError):
        return None
    free, out = set(texts), {}
    for entry in entries:
        if not isinstance(entry, dict) or entry.get("id") not in free:
            continue
        free.discard(entry["id"])
        text = texts[entry["id"]]
        parts, why = _cut(entry, text, kind, sections, names, ignore)
        value = _place(entry, text, kind, sections, names)
        if parts:
            value["parts"] = parts
        elif why:
            value["split_failed"] = why
        out[entry["id"]] = value
    return out
