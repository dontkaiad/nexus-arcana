"""core/repos/pg_obraz_import_repo.py — lossless import into Atelier: documents, staging, commit, reports.

Nothing is dropped: a document is stored whole, fragment fields without a column go to `attrs`, nothing is
truncated (a fragment that does not fit stays in staging with the reason), and nothing recorded is overwritten
without keeping the previous values.

Priority of a source: 1 = current documents, 2 = old ones; a lower number wins. Rows entered by hand count as 1.
When a fragment meets a record about the same thing:
  record is more reliable      → the fragment becomes a legacy version (status `legacy`, `legacy_of`)
  equally reliable             → legacy too; a profile section is extended instead
  fragment is more reliable    → the record takes its values, the replaced ones are kept as a legacy version
So the outcome does not depend on which document was committed first. No LLM here.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import date
from decimal import Decimal
from typing import Any, Callable, Dict, Iterable, List, Literal, Optional, Tuple, Union

from pydantic import BaseModel, ConfigDict, ValidationError
from sqlalchemy import delete, func, insert, select, update
from sqlalchemy.exc import DataError, IntegrityError

from core.db import get_engine
from core.repos import pg_obraz_repo as repo
from core.repos.obraz_tables import (
    IMPORT_STATUSES, IMPORT_TARGETS, MATERIALS, SOURCE_ORIGINS, TRUST_LEVELS, VERDICTS,
    body_measurements as measurements_t,
    obraz_guides as guides_t,
    obraz_import_staging as staging_t,
    obraz_item_links as links_t,
    obraz_items as items_t,
    obraz_look_items as look_items_t,
    obraz_looks as looks_t,
    obraz_measure_types as types_t,
    obraz_profile as profile_t,
    obraz_routines as routines_t,
    obraz_services as services_t,
    obraz_sources as sources_t,
    obraz_target_links as target_links_t,
    obraz_targets as targets_t,
)

_REPLACED = "replaced:"          # fragment_hash of a snapshot of replaced values: not a fragment of the document
_COMMIT_ORDER = ("item", "wishlist", "routine", "profile", "measure", "guide", "look", "target", "service")
# sums written in a document are not stored: they are counted from the positions (the document keeps them)
_DERIVED = ("total", "total_price", "total_cost", "всего", "итого")
_RAW_MAX = 2_000_000


def content_hash(raw_text: str) -> str:
    normal = raw_text.replace("\r\n", "\n").strip()
    return hashlib.sha256(normal.encode("utf-8")).hexdigest()


def fragment_hash(ref: Optional[str], target_type: str, payload: Dict[str, Any]) -> str:
    canonical = json.dumps([ref, target_type, payload], ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _jsonable(value: Any) -> Any:
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, dict):
        return {k: _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    return value


# ── loading a document ───────────────────────────────────────────────────────

def check_document(doc: Any) -> Dict[str, Any]:
    """Validates a whole file before anything is written. Raises ValueError with the place of the mistake."""
    if not isinstance(doc, dict) or not isinstance(doc.get("source"), dict) or not isinstance(doc.get("fragments"), list):
        raise ValueError("expected {\"source\": {...}, \"fragments\": [...]}")
    source = doc["source"]
    if source.get("origin") not in SOURCE_ORIGINS:
        raise ValueError(f"source.origin must be one of {', '.join(SOURCE_ORIGINS)}")
    title = " ".join(str(source.get("title") or "").split())
    if not title or len(title) > 300:
        raise ValueError("source.title is empty or too long")
    raw_text = source.get("raw_text")
    if not isinstance(raw_text, str) or not raw_text.strip() or len(raw_text) > _RAW_MAX:
        raise ValueError("source.raw_text must hold the whole document")
    priority = source.get("priority")
    if type(priority) is not int or not 1 <= priority <= 9:
        raise ValueError("source.priority is required: 1 = current documents, 2 = old ones")
    fragments = []
    for n, raw in enumerate(doc["fragments"]):
        where = f"fragments[{n}]"
        if not isinstance(raw, dict) or not isinstance(raw.get("payload"), dict):
            raise ValueError(f"{where}: needs target_type and a payload object")
        target = raw.get("target_type")
        if target not in IMPORT_TARGETS:
            raise ValueError(f"{where}.target_type must be one of {', '.join(IMPORT_TARGETS)}")
        trust = raw.get("trust") or "needs_check"
        if trust not in TRUST_LEVELS:
            raise ValueError(f"{where}.trust must be one of {', '.join(TRUST_LEVELS)}")
        confidence = raw.get("confidence")
        if confidence is not None and (not isinstance(confidence, (int, float)) or not 0 <= confidence <= 1):
            raise ValueError(f"{where}.confidence must be a number from 0 to 1")
        status = raw.get("status") or "pending"
        reason = " ".join(str(raw.get("exclude_reason") or "").split()) or None
        if status not in ("pending", "excluded") or (status == "excluded") != (reason is not None):
            raise ValueError(f"{where}: status is \"excluded\" together with exclude_reason, or absent")
        ref = str(raw["ref"]) if raw.get("ref") is not None else None
        notes = str(raw["notes"]) if raw.get("notes") is not None else None
        fragments.append({"source_ref": ref, "target_type": target, "payload": raw["payload"], "trust": trust,
                          "confidence": confidence, "notes": notes, "status": status, "exclude_reason": reason,
                          "fragment_hash": fragment_hash(ref, target, raw["payload"])})
    return {"origin": source["origin"], "title": title, "location": source.get("location") or None,
            "raw_text": raw_text, "priority": priority, "content_hash": content_hash(raw_text), "fragments": fragments}


def load_document(user_id: str, doc: Any) -> Dict[str, Any]:
    """Stores the document and its fragments as drafts, in one transaction. Loading the same file again adds
    nothing: the document is recognised by content_hash and every fragment by its own hash."""
    checked = check_document(doc)
    fragments = checked.pop("fragments")
    with get_engine().begin() as c:
        known = c.execute(select(sources_t.c.id, sources_t.c.priority).where(
            sources_t.c.user_id == user_id, sources_t.c.content_hash == checked["content_hash"])).first()
        if known:
            source_id, created = known.id, False
            if known.priority != checked["priority"]:
                c.execute(update(sources_t).where(sources_t.c.id == source_id)
                          .values(priority=checked["priority"], updated_at=func.now()))
        else:
            source_id, created = c.execute(insert(sources_t).values(user_id=user_id, **checked)
                                           .returning(sources_t.c.id)).scalar_one(), True
        present = {r.fragment_hash for r in c.execute(
            select(staging_t.c.fragment_hash).where(staging_t.c.source_id == source_id))}
        added = excluded = 0
        for fragment in fragments:
            if fragment["fragment_hash"] in present:
                if fragment["status"] == "excluded":           # a later run may exclude a draft nobody touched
                    excluded += c.execute(update(staging_t).where(
                        staging_t.c.source_id == source_id, staging_t.c.fragment_hash == fragment["fragment_hash"],
                        staging_t.c.status == "pending").values(
                        status="excluded", exclude_reason=fragment["exclude_reason"], updated_at=func.now())).rowcount
                continue
            present.add(fragment["fragment_hash"])
            c.execute(insert(staging_t).values(user_id=user_id, source_id=source_id, **fragment))
            added += 1
    return {"source_id": source_id, "new_source": created, "added": added, "skipped": len(fragments) - added,
            "excluded": excluded,
            "priority_changed": bool(known and known.priority != checked["priority"])}


# ── reading ──────────────────────────────────────────────────────────────────

def _source_columns():
    return [c for c in sources_t.c if c.name not in ("raw_text", "user_id")]


def list_sources(user_id: str) -> List[Dict[str, Any]]:
    with get_engine().connect() as c:
        return [dict(r._mapping) for r in c.execute(
            select(*_source_columns()).where(sources_t.c.user_id == user_id)
            .order_by(sources_t.c.priority, sources_t.c.id))]


def get_source(user_id: str, source_id: int) -> Optional[Dict[str, Any]]:
    with get_engine().connect() as c:
        r = c.execute(select(sources_t).where(sources_t.c.id == source_id, sources_t.c.user_id == user_id)).first()
    return dict(r._mapping) if r else None


def _view(row) -> Dict[str, Any]:
    return {k: v for k, v in row._mapping.items() if k not in ("user_id", "fragment_hash")}


def list_staging(user_id: str, *, source_id: Optional[int] = None, target_type: Optional[str] = None,
                 status: Optional[str] = None, limit: int = 2000) -> List[Dict[str, Any]]:
    q = select(staging_t).where(staging_t.c.user_id == user_id)
    if source_id is not None:
        q = q.where(staging_t.c.source_id == source_id)
    if target_type:
        if target_type not in IMPORT_TARGETS:
            raise ValueError("bad target type")
        q = q.where(staging_t.c.target_type == target_type)
    if status:
        if status not in IMPORT_STATUSES:
            raise ValueError("bad status")
        q = q.where(staging_t.c.status == status)
    else:
        q = q.where(staging_t.c.status != "excluded")
    q = q.order_by(staging_t.c.source_id, staging_t.c.id).limit(max(1, min(int(limit), 5000)))
    with get_engine().connect() as c:
        rows = [_view(r) for r in c.execute(q)]
        things = [r for r in rows if r["target_type"] in ("item", "wishlist") and r["status"] in ("pending", "approved")]
        items = _rows(c, items_t, user_id) if things else []
    for row in things:
        row["similar"] = _similar_to_draft(items, row["payload"] or {})
    return rows


def _similar_to_draft(items: List[Dict[str, Any]], payload: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Things already in the Atelier that look like a draft of a thing. One with the very same name is left out: the
    commit updates that one instead of adding a copy."""
    name = payload.get("name") if isinstance(payload.get("name"), str) else None
    color = payload.get("color") if isinstance(payload.get("color"), str) else None
    kind = payload.get("type") if payload.get("type") in repo.ITEM_TYPES else None
    if not name:
        return []
    return [i for i in repo.similar_in(items, name, type=kind, color=color, limit=4) if not _same(i["name"], name)][:3]


def coverage(user_id: str) -> Dict[str, Any]:
    """Per document: how many fragments were taken out of it and where they go. `unmapped` found no place."""
    sources = list_sources(user_id)
    with get_engine().connect() as c:
        rows = c.execute(select(staging_t.c.source_id, staging_t.c.target_type, staging_t.c.status, func.count())
                         .where(staging_t.c.user_id == user_id, ~staging_t.c.fragment_hash.startswith(_REPLACED))
                         .group_by(staging_t.c.source_id, staging_t.c.target_type, staging_t.c.status)).all()
    for source in sources:
        mine = [r for r in rows if r.source_id == source["id"]]
        # an excluded fragment is dealt with: it counts as taken out of the document and nowhere else
        source["fragments"] = sum(r.count for r in mine)
        source["excluded"] = sum(r.count for r in mine if r.status == "excluded")
        mine = [r for r in mine if r.status != "excluded"]
        source["by_target"] = {t: n for t in IMPORT_TARGETS if (n := sum(r.count for r in mine if r.target_type == t))}
        source["by_status"] = {s: n for s in IMPORT_STATUSES if (n := sum(r.count for r in mine if r.status == s))}
        # a rejected unmapped fragment was looked at and dismissed
        source["unmapped"] = sum(r.count for r in mine if r.target_type == "unmapped" and r.status != "rejected")
    return {"sources": sources, "fragments": sum(s["fragments"] for s in sources),
            "unmapped": sum(s["unmapped"] for s in sources)}


# ── editing drafts ───────────────────────────────────────────────────────────

_EDITABLE = ("pending", "approved", "rejected")
_CHANGEABLE = (*_EDITABLE, "excluded")        # one at a time; bulk actions leave excluded drafts alone


def update_fragment(user_id: str, fragment_id: int, values: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """A draft can be retargeted and rewritten; a committed or legacy one is history and stays."""
    with get_engine().begin() as c:
        row = c.execute(select(staging_t).where(staging_t.c.id == fragment_id, staging_t.c.user_id == user_id)
                        .with_for_update()).first()
        if row is None:
            return None
        if row.status not in _CHANGEABLE:
            raise ValueError("already committed")
        out: Dict[str, Any] = {}
        for key, value in values.items():
            if key == "target_type" and value in IMPORT_TARGETS:
                out[key] = value
            elif key == "payload" and isinstance(value, dict):
                out[key] = value
            elif key == "trust" and value in TRUST_LEVELS:
                out[key] = value
            elif key == "status" and value in _CHANGEABLE:
                out[key] = value
            elif key in ("notes", "exclude_reason"):
                out[key] = (value or "").strip() or None
            else:
                raise ValueError(f"bad {key}")
        if not out:
            raise ValueError("nothing to change")
        if out.get("status", row.status) == "excluded":
            if not out.get("exclude_reason", row.exclude_reason):
                raise ValueError("say why it is excluded")
        elif "status" in out or "exclude_reason" in out:
            out["exclude_reason"] = None
        target = out.get("target_type", row.target_type)
        if out.get("status", row.status) == "approved" and target == "unmapped":
            if out.get("status") == "approved":
                raise ValueError("choose a type first")
            out["status"] = "pending"
        if "payload" in out or "target_type" in out:
            out["error"] = None
        return _view(c.execute(update(staging_t).where(staging_t.c.id == fragment_id)
                               .values(**out, updated_at=func.now()).returning(staging_t)).one())


def set_status(user_id: str, ids: Iterable[int], status: str) -> Dict[str, int]:
    """Approve, reject or return many drafts at once. Unmapped ones cannot be approved."""
    if status not in _EDITABLE:
        raise ValueError("bad status")
    ids = list(dict.fromkeys(ids))
    if not ids or len(ids) > 5000:
        raise ValueError("pick 1 to 5000 drafts")
    q = update(staging_t).where(staging_t.c.user_id == user_id, staging_t.c.id.in_(ids),
                                staging_t.c.status.in_(_EDITABLE))
    if status == "approved":
        q = q.where(staging_t.c.target_type != "unmapped")
    with get_engine().begin() as c:
        changed = c.execute(q.values(status=status, error=None, updated_at=func.now())).rowcount
    return {"changed": changed, "skipped": len(ids) - changed}


# ── fragment payloads: typed fields, everything else is kept ─────────────────

class _Payload(BaseModel):
    model_config = ConfigDict(extra="allow", coerce_numbers_to_str=True)

    def known(self, *skip: str) -> Dict[str, Any]:
        sent = self.model_dump(exclude_unset=True, exclude={"attrs", *skip, *(self.model_extra or {})})
        return {k: v for k, v in sent.items() if v not in (None, "", [])}

    def rest(self) -> Dict[str, Any]:
        merged = repo.merge_attrs(getattr(self, "attrs", None) or {}, _jsonable(dict(self.model_extra or {})))
        return {k: v for k, v in merged.items() if k.casefold() not in _DERIVED}


_Verdict = Optional[Literal[VERDICTS]]


class _Pair(_Payload):
    name: Optional[str] = None
    purchase_no: Optional[int] = None
    verdict: _Verdict = None
    verdict_reason: Optional[str] = None
    price: Optional[float] = None
    currency: Optional[str] = None
    price_date: Optional[date] = None
    shop: Optional[str] = None


class _Link(_Payload):
    url: Optional[str] = None
    shop: Optional[str] = None
    price: Optional[float] = None
    currency: Optional[str] = None
    price_date: Optional[date] = None
    checked_on: Optional[date] = None
    promo_until: Optional[date] = None
    verdict: _Verdict = None
    verdict_reason: Optional[str] = None


class _Item(_Payload):
    name: str
    type: Optional[str] = None
    brand: Optional[str] = None
    state: Optional[str] = None
    condition: Optional[str] = None
    color: Optional[str] = None
    seasons: Optional[List[str]] = None
    purchase_price: Optional[float] = None
    currency: Optional[str] = None
    purchased_on: Optional[date] = None
    wear_notes: Optional[str] = None
    care_notes: Optional[str] = None
    cat_risk: Optional[List[str]] = None
    why_this: Optional[str] = None
    usage_notes: Optional[str] = None
    availability: Optional[str] = None
    priority: Optional[int] = None
    notes: Optional[str] = None
    composition: Optional[str] = None
    volume: Optional[str] = None
    opened_on: Optional[date] = None
    expires_on: Optional[date] = None
    areas: Optional[List[str]] = None
    usage_frequency: Optional[str] = None
    routine_order: Optional[int] = None
    purchase_no: Optional[int] = None
    size: Optional[str] = None
    material: Optional[str] = None
    role: Optional[str] = None
    replace_when: Optional[str] = None
    attrs: Optional[Dict[str, Any]] = None
    links: Optional[List[_Link]] = None
    analogs: Optional[List[_Pair]] = None


class _Step(_Payload):
    order: Optional[int] = None
    text: Optional[str] = None
    item_name: Optional[str] = None
    purchase_no: Optional[int] = None


class _Routine(_Payload):
    name: str
    steps: Optional[List[Union[str, _Step]]] = None
    schedule_kind: Optional[str] = None
    every_n_days: Optional[int] = None
    condition: Optional[str] = None
    periodicity: Optional[str] = None
    notes: Optional[str] = None
    attrs: Optional[Dict[str, Any]] = None


class _Profile(_Payload):
    section: str
    content: Optional[str] = None
    entries: Optional[List[str]] = None
    attrs: Optional[Dict[str, Any]] = None


class _Measure(_Payload):
    name: str
    value: float
    measured_on: date
    unit: Optional[str] = None
    note: Optional[str] = None
    date_precision: Optional[str] = None


class _Target(_Payload):
    category: str
    spec: Optional[str] = None
    target_qty: int
    note: Optional[str] = None
    type: Optional[str] = None
    attrs: Optional[Dict[str, Any]] = None


class _Service(_Payload):
    kind: str
    name: str
    url: Optional[str] = None
    address: Optional[str] = None
    price_note: Optional[str] = None
    valid_until: Optional[date] = None
    status: Optional[str] = None
    notes: Optional[str] = None
    attrs: Optional[Dict[str, Any]] = None


class _Guide(_Payload):
    title: str
    body_md: str
    tags: Optional[List[str]] = None
    category: Optional[str] = None
    item_name: Optional[str] = None
    routine_name: Optional[str] = None
    attrs: Optional[Dict[str, Any]] = None


class _Entry(_Payload):
    item_name: Optional[str] = None
    purchase_no: Optional[int] = None
    free_text: Optional[str] = None


class _Look(_Payload):
    title: str
    scenario: Optional[str] = None
    seasons: Optional[List[str]] = None
    weather: Optional[str] = None
    notes: Optional[str] = None
    items: Optional[List[_Entry]] = None
    attrs: Optional[Dict[str, Any]] = None


# ── commit ───────────────────────────────────────────────────────────────────

def _same(a: Optional[str], b: Optional[str]) -> bool:
    return repo._fold(" ".join((a or "").split())) == repo._fold(" ".join((b or "").split()))


def _rows(conn, table, user_id: str) -> List[Dict[str, Any]]:
    return [dict(r._mapping) for r in conn.execute(select(table).where(table.c.user_id == user_id).order_by(table.c.id))]


def _find_item(conn, user_id: str, name: Optional[str], brand: Optional[str] = None,
               purchase_no: Optional[int] = None) -> Optional[Dict[str, Any]]:
    rows = _rows(conn, items_t, user_id)
    if purchase_no is not None:
        numbered = next((r for r in rows if r["purchase_no"] == purchase_no), None)
        if numbered:
            return numbered
    # the same name under two different brands is two different things
    return next((r for r in rows if name and _same(r["name"], name)
                 and (not brand or not r["brand"] or _same(r["brand"], brand))), None)


def _rank(conn, record: Dict[str, Any]) -> int:
    """How reliable a stored record is: the priority of its document; a hand-entered record counts as current."""
    if record.get("source_id") is None:
        return 1
    return conn.execute(select(sources_t.c.priority).where(sources_t.c.id == record["source_id"])).scalar_one()


class _Context:
    def __init__(self, conn, user_id: str, row) -> None:
        self.conn, self.user_id, self.row = conn, user_id, row
        self.priority = conn.execute(select(sources_t.c.priority)
                                     .where(sources_t.c.id == row.source_id)).scalar_one()
        # old documents are never taken at their word
        self.trust = "needs_check" if self.priority > 1 else row.trust

    def provenance(self) -> Dict[str, Any]:
        return {"trust": self.trust, "source_id": self.row.source_id}

    def wins(self, record: Dict[str, Any]) -> bool:
        return self.priority < _rank(self.conn, record)

    def keep_replaced(self, record: Dict[str, Any], old: Dict[str, Any]) -> None:
        """The values a more reliable document replaced, kept as a legacy version of the record."""
        if not old:
            return
        self.conn.execute(insert(staging_t).values(
            user_id=self.user_id, source_id=record["source_id"], source_ref=None,
            target_type=self.row.target_type, payload=_jsonable(old), trust=record["trust"], status="legacy",
            legacy_of=record["id"], fragment_hash=f"{_REPLACED}{self.row.id}:{record['id']}"))


class _Legacy(Exception):
    def __init__(self, current_id: int) -> None:
        self.current_id = current_id


def _changes(ctx: _Context, record: Dict[str, Any], values: Dict[str, Any]) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """(what to write, what it replaces). Only what the new document says and differs: an absent field never
    erases a stored one."""
    changed = {k: v for k, v in values.items()
               if k not in ("attrs", "trust", "source_id") and _jsonable(record.get(k)) != _jsonable(v)}
    old = {k: record.get(k) for k in changed if record.get(k) not in (None, "", [])}
    if values.get("attrs"):
        before = record.get("attrs") or {}
        differing = {k: before[k] for k, v in values["attrs"].items() if k in before and before[k] != v}
        if differing:
            old["attrs"] = differing
        changed["attrs"] = {**before, **values["attrs"]}
    return {**changed, **ctx.provenance()}, old


def _replace(ctx: _Context, record: Dict[str, Any], values: Dict[str, Any]) -> Dict[str, Any]:
    change, old = _changes(ctx, record, values)
    ctx.keep_replaced(record, old)
    return change


def _add_links(ctx: _Context, item_id: int, links: List[_Link]) -> Tuple[List[Dict], List[Dict]]:
    """Returns (entries to keep in attrs, previous values of links this document replaced). An entry is kept
    when it has no usable url, carries more than a link holds, or differs from a link that is not outranked."""
    have = {r.url: dict(r._mapping) for r in ctx.conn.execute(select(links_t).where(links_t.c.item_id == item_id))}
    kept: List[Dict] = []
    replaced: List[Dict] = []
    for link in links:
        values = link.known("price_date")
        if link.price_date and not link.checked_on:
            values["checked_on"] = link.price_date
        url = (link.url or "").strip()
        usable = url.lower().startswith(("http://", "https://")) and not any(c.isspace() for c in url)
        entry = _jsonable(link.model_dump(exclude_unset=True))
        if not usable or link.rest():
            kept.append(entry)
        if not usable:
            continue
        values["url"] = url
        old = have.get(url)
        if old is None:
            have[url] = repo.add_link(ctx.user_id, item_id, {**values, **ctx.provenance()}, conn=ctx.conn)
            continue
        clean = repo._link_values(values)
        differs = [k for k, v in clean.items() if _jsonable(old[k]) != _jsonable(v)]
        if not differs:
            continue
        if not ctx.wins(old):
            kept.append(entry)
            continue
        replaced.append({"url": url, **{k: old[k] for k in differs}})
        ctx.conn.execute(update(links_t).where(links_t.c.id == old["id"])
                         .values(**clean, **ctx.provenance(), updated_at=func.now()))
    return kept, replaced


_MATERIAL_ALIASES = {"нейлон": "нейлон/рипстоп", "рипстоп": "нейлон/рипстоп"}


def split_material(value: Optional[str]) -> tuple:
    """A note about the material → (material, text for the composition). A note that begins with a listed
    material gives it; whatever says more than the material is kept whole in the composition. A note that
    offers a choice or only gives numbers names no material. Any other short name is an own material."""
    note = " ".join((value or "").split())
    if not note:
        return None, None
    known = {repo._fold(n): n for n in MATERIALS}
    known.update({repo._fold(k): v for k, v in _MATERIAL_ALIASES.items()})
    folded = repo._fold(note)
    if folded in known:
        return known[folded], None
    either = " или " in f" {folded} "
    start = re.sub(r"^\d+(?:[.,]\d+)?\s*%\s*", "", folded)
    if not either:
        for name in sorted(known, key=len, reverse=True):
            if re.match(rf"{re.escape(name)}(?![\w/-])", start):
                return known[name], note
    if either or re.search(r"[\d%,;]", folded):
        return None, note
    return note, None


def _with_material(values: Dict[str, Any]) -> Dict[str, Any]:
    if not values.get("material"):
        return values
    material, detail = split_material(values["material"])
    out = {k: v for k, v in values.items() if k != "material"}
    if material:
        out["material"] = material
    composition = out.get("composition")
    if detail and not composition:
        out["composition"] = detail
    elif detail and detail not in composition:
        out["composition"] = f"{composition}\n{detail}"
    return out


def _commit_item(ctx: _Context) -> int:
    data = _Item.model_validate(ctx.row.payload)
    values = _with_material(data.known("links", "analogs"))
    if ctx.row.target_type == "wishlist" and values.get("state") != "rejected":
        values["state"] = "wishlist"
    attrs = data.rest()
    existing = _find_item(ctx.conn, ctx.user_id, data.name, data.brand, data.purchase_no)
    old: Dict[str, Any] = {}
    if existing and not ctx.wins(existing):
        raise _Legacy(existing["id"])
    if existing:
        change, old = _changes(ctx, existing, {**repo._item_values(values), "attrs": attrs})
        item_id = existing["id"]
        repo.update_item(ctx.user_id, item_id, change, conn=ctx.conn)
    else:
        item_id = repo.create_item(ctx.user_id, {**values, "attrs": attrs, **ctx.provenance()}, conn=ctx.conn)["id"]
    leftover, replaced_links = _add_links(ctx, item_id, data.links or [])
    if leftover:                                   # read inside this transaction: it has the new attrs
        current = ctx.conn.execute(select(items_t.c.attrs).where(items_t.c.id == item_id)).scalar_one()
        repo.update_item(ctx.user_id, item_id,
                         {"attrs": repo.merge_attrs(current, {"links_from_import": leftover})}, conn=ctx.conn)
    if existing:
        ctx.keep_replaced(existing, {**old, **({"links": replaced_links} if replaced_links else {})})
    return item_id


def _resolve_steps(ctx: _Context, steps: List[Union[str, _Step]]) -> Tuple[List[Dict[str, Any]], List[Dict]]:
    """Returns (steps, what a step could not hold): an item named but not found, or extra keys."""
    out, kept = [], []
    for step in steps:
        if isinstance(step, str):
            out.append(step)
            continue
        item = (_find_item(ctx.conn, ctx.user_id, step.item_name, None, step.purchase_no)
                if step.item_name or step.purchase_no is not None else None)
        entry: Dict[str, Any] = {"order": step.order, "text": step.text or step.item_name or (item or {}).get("name")}
        if item:
            entry["item_id"] = item["id"]
        if step.rest() or (item is None and (step.purchase_no is not None or (step.item_name and step.text))):
            kept.append(_jsonable(step.model_dump(exclude_unset=True)))
        out.append(entry)
    return out, kept


def _commit_routine(ctx: _Context) -> int:
    data = _Routine.model_validate(ctx.row.payload)
    values = {**data.known("steps"), "attrs": data.rest()}
    if data.steps:
        values["steps"], kept = _resolve_steps(ctx, data.steps)
        if kept:
            values["attrs"] = repo.merge_attrs(values["attrs"], {"steps_from_import": kept})
    existing = next((r for r in _rows(ctx.conn, routines_t, ctx.user_id) if _same(r["name"], data.name)), None)
    if existing and not ctx.wins(existing):
        raise _Legacy(existing["id"])
    if existing:
        clean = repo._routine_values(values)
        if "step_list" in clean:
            clean["steps"] = clean.pop("step_list")
        repo.update_routine(ctx.user_id, existing["id"], _replace(ctx, repo.routine_view(existing), clean),
                            conn=ctx.conn)
        return existing["id"]
    return repo.create_routine(ctx.user_id, {**values, **ctx.provenance()}, conn=ctx.conn)["id"]


def _commit_profile(ctx: _Context) -> int:
    data = _Profile.model_validate(ctx.row.payload)
    existing = next((r for r in _rows(ctx.conn, profile_t, ctx.user_id) if r["section"] == data.section), None)
    if existing:
        rank = _rank(ctx.conn, existing)
        if ctx.priority > rank:
            raise _Legacy(existing["id"])
        if ctx.priority < rank:                      # a more reliable document starts the section anew
            ctx.keep_replaced(existing, {k: existing[k] for k in ("section", "content", "entries") if existing[k]})
            ctx.conn.execute(update(profile_t).where(profile_t.c.id == existing["id"])
                             .values(content="", entries=[], trust=ctx.trust))
    return repo.extend_profile_section(
        ctx.user_id, data.section, data.content or "", data.entries or [], attrs=data.rest(),
        trust=ctx.trust, source_id=ctx.row.source_id, conn=ctx.conn)["id"]


def _commit_measure(ctx: _Context) -> int:
    data = _Measure.model_validate(ctx.row.payload)
    m = measurements_t
    kind = next((r for r in _rows_of_types(ctx.conn, ctx.user_id) if _same(r["name"], data.name)), None)
    if kind:
        existing = ctx.conn.execute(select(m).where(
            m.c.user_id == ctx.user_id, m.c.type_id == kind["id"], m.c.measured_on == data.measured_on)).first()
        if existing is not None and float(existing.value) != data.value:
            record = dict(existing._mapping)
            if not ctx.wins(record):
                raise _Legacy(record["id"])
            ctx.keep_replaced(record, {"name": kind["name"], "value": record["value"],
                                       "measured_on": record["measured_on"], "note": record["note"]})
            ctx.conn.execute(update(m).where(m.c.id == record["id"]).values(
                value=repo._measure_value(data.value, kind["unit"]), date_precision=data.date_precision or "exact",
                **ctx.provenance(), updated_at=func.now()))
            return record["id"]
    return repo.import_measurement(
        ctx.user_id, data.name, data.measured_on, data.value, unit=data.unit, note=data.note,
        date_precision=data.date_precision or "exact",
        trust=ctx.trust, source_id=ctx.row.source_id, conn=ctx.conn)


def _rows_of_types(conn, user_id: str) -> List[Dict[str, Any]]:
    return [dict(r._mapping) for r in conn.execute(repo._visible_types(user_id).order_by(types_t.c.id))]


def _commit_guide(ctx: _Context) -> int:
    data = _Guide.model_validate(ctx.row.payload)
    attrs = data.rest()
    values = data.known("item_name", "routine_name")
    if data.item_name:
        item = _find_item(ctx.conn, ctx.user_id, data.item_name)
        if item:
            values["item_id"] = item["id"]
        else:
            attrs["item_name"] = data.item_name
    if data.routine_name:
        routine = next((r for r in _rows(ctx.conn, routines_t, ctx.user_id) if _same(r["name"], data.routine_name)), None)
        if routine:
            values["routine_id"] = routine["id"]
        else:
            attrs["routine_name"] = data.routine_name
    values["attrs"] = attrs
    existing = next((r for r in _rows(ctx.conn, guides_t, ctx.user_id) if _same(r["title"], data.title)), None)
    if existing and not ctx.wins(existing):
        raise _Legacy(existing["id"])
    if existing:
        clean = repo.guide_values({**values, "body_md": data.body_md})
        change = _replace(ctx, existing, {k: v for k, v in clean.items() if v not in (None, [], {})})
        ctx.conn.execute(update(guides_t).where(guides_t.c.id == existing["id"]).values(**change, updated_at=func.now()))
        return existing["id"]
    return repo.create_guide(ctx.user_id, {**values, **ctx.provenance()}, conn=ctx.conn)["id"]


def _look_entries(ctx: _Context, entries: List[_Entry]) -> List[Dict[str, Any]]:
    out = []
    for entry in entries:
        extra = ", ".join(f"{k}: {v}" for k, v in (entry.model_extra or {}).items())
        text = " · ".join(p for p in (entry.free_text, extra) if p) or None
        if entry.purchase_no is not None:            # resolved on reading, so the item may come later
            out.append({"purchase_no": entry.purchase_no, "free_text": text or entry.item_name})
            continue
        item = _find_item(ctx.conn, ctx.user_id, entry.item_name) if entry.item_name else None
        if item:
            out.append({"item_id": item["id"], "free_text": text})
        else:
            out.append({"free_text": " · ".join(p for p in (entry.item_name, text) if p) or None})
    return out


def _commit_look(ctx: _Context) -> int:
    data = _Look.model_validate(ctx.row.payload)
    values = {**data.known("items"), "attrs": data.rest()}
    entries = _look_entries(ctx, data.items or [])
    existing = next((r for r in _rows(ctx.conn, looks_t, ctx.user_id) if _same(r["title"], data.title)), None)
    if existing and not ctx.wins(existing):
        raise _Legacy(existing["id"])
    if existing:
        clean = repo.look_values(values)
        old_entries = [dict(r._mapping) for r in ctx.conn.execute(
            select(look_items_t.c.item_id, look_items_t.c.purchase_no, look_items_t.c.free_text)
            .where(look_items_t.c.look_id == existing["id"]).order_by(look_items_t.c.position))]
        record = {**existing, "items": old_entries}
        change = _replace(ctx, record, {**{k: v for k, v in clean.items() if v not in (None, [], {})},
                                        **({"items": entries} if entries else {})})
        change.pop("items", None)
        ctx.conn.execute(update(looks_t).where(looks_t.c.id == existing["id"]).values(**change, updated_at=func.now()))
        if entries:
            repo.set_look_entries(ctx.conn, ctx.user_id, existing["id"], entries)
        return existing["id"]
    return repo.create_look(ctx.user_id, {**values, **ctx.provenance()}, entries, conn=ctx.conn)["id"]


def _upsert(ctx: _Context, table, existing: Optional[Dict[str, Any]], values: Dict[str, Any],
            clean: Callable[[Dict[str, Any]], Dict[str, Any]], create: Callable) -> int:
    """A record without parts of its own: create it, or let a more reliable document change it."""
    if existing and not ctx.wins(existing):
        raise _Legacy(existing["id"])
    if existing:
        change = _replace(ctx, existing, {k: v for k, v in clean(values).items() if v not in (None, [], {})})
        ctx.conn.execute(update(table).where(table.c.id == existing["id"]).values(**change, updated_at=func.now()))
        return existing["id"]
    return create(ctx.user_id, {**values, **ctx.provenance()}, conn=ctx.conn)["id"]


def _commit_target(ctx: _Context) -> int:
    """A target is found by the name the import knows it by, which survives a rename by hand, else by its name.
    One the owner removed or changed by hand stays as the owner left it (legacy)."""
    data = _Target.model_validate(ctx.row.payload)
    key = repo.target_key(data.category, data.spec)
    rows = _rows(ctx.conn, targets_t, ctx.user_id)
    existing = next((r for r in rows if r["import_key"] == key), None) or next(
        (r for r in rows if repo.target_key(r["category"], r["spec"]) == key), None)
    if existing and existing["removed_at"] is not None:
        raise _Legacy(existing["id"])

    def create(user_id: str, values: Dict[str, Any], conn) -> Dict[str, Any]:
        return repo.create_target(user_id, {**values, "import_key": key}, conn=conn)

    return _upsert(ctx, targets_t, existing, {**data.known(), "attrs": data.rest()}, repo.target_values, create)


def _commit_service(ctx: _Context) -> int:
    data = _Service.model_validate(ctx.row.payload)
    values = {**data.known(), "attrs": data.rest()}
    url = (data.url or "").strip()
    if url and (not url.lower().startswith(("http://", "https://")) or any(c.isspace() for c in url)):
        values.pop("url")
        values["attrs"] = repo.merge_attrs(values["attrs"], {"url_from_import": url})
    existing = next((r for r in _rows(ctx.conn, services_t, ctx.user_id)
                     if r["kind"] == data.kind and _same(r["name"], data.name)), None)
    return _upsert(ctx, services_t, existing, values, repo.service_values, repo.create_service)


_COMMITTERS: Dict[str, Callable[[_Context], int]] = {
    "item": _commit_item, "wishlist": _commit_item, "routine": _commit_routine, "profile": _commit_profile,
    "measure": _commit_measure, "guide": _commit_guide, "look": _commit_look, "target": _commit_target,
    "service": _commit_service,
}


def _reason(error: Exception) -> str:
    if isinstance(error, ValidationError):                      # field and rule only, never the value
        return "; ".join(f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in error.errors())[:500]
    if isinstance(error, (IntegrityError, DataError)):
        return "the database refused the value"
    if isinstance(error, repo.NotFound):
        return f"{error} not found"
    return str(error)[:500]


def _commit_one(user_id: str, fragment_id: int) -> str:
    """One fragment, one transaction: the record and the new status appear together or not at all."""
    legacy: Optional[_Legacy] = None
    try:
        with get_engine().begin() as c:
            row = c.execute(select(staging_t).where(staging_t.c.id == fragment_id, staging_t.c.user_id == user_id)
                            .with_for_update()).first()
            if row is None or row.status != "approved":
                return "skipped"
            if row.target_type not in _COMMITTERS:
                raise ValueError("choose a type first")
            try:
                values = {"status": "committed", "result_id": _COMMITTERS[row.target_type](_Context(c, user_id, row))}
            except _Legacy as found:
                legacy = found
                values = {"status": "legacy", "legacy_of": found.current_id}
            c.execute(update(staging_t).where(staging_t.c.id == fragment_id)
                      .values(**values, error=None, updated_at=func.now()))
    except (ValueError, repo.NotFound, IntegrityError, DataError) as e:
        with get_engine().begin() as c:
            c.execute(update(staging_t).where(staging_t.c.id == fragment_id, staging_t.c.user_id == user_id)
                      .values(error=_reason(e), updated_at=func.now()))
        raise
    return "legacy" if legacy else "committed"


def _link_analogs(user_id: str, fragment_ids: List[int]) -> None:
    """After the whole batch, so that two items may name each other. What finds no item is kept in attrs."""
    with get_engine().connect() as c:
        rows = c.execute(select(staging_t.c.result_id, staging_t.c.payload).where(
            staging_t.c.id.in_(fragment_ids), staging_t.c.status == "committed",
            staging_t.c.target_type.in_(("item", "wishlist")))).all()
    for row in rows:
        pairs = row.payload.get("analogs") or []
        if not pairs:
            continue
        with get_engine().begin() as c:
            unresolved = []
            for raw in pairs:
                pair = _Pair.model_validate(raw)
                other = _find_item(c, user_id, pair.name, None, pair.purchase_no)
                if other is None or other["id"] == row.result_id:
                    unresolved.append(raw)
                    continue
                try:                                # a bad value is refused before anything is written
                    repo.add_analog(user_id, row.result_id, other["id"], pair.known("name", "purchase_no"), conn=c)
                except ValueError:
                    unresolved.append(raw)
                    continue
                if pair.rest():
                    unresolved.append(raw)
            if unresolved:
                attrs = c.execute(select(items_t.c.attrs).where(items_t.c.id == row.result_id)).scalar_one()
                repo.update_item(user_id, row.result_id, {
                    "attrs": repo.merge_attrs(attrs, {"analogs_from_import": unresolved})}, conn=c)


def commit(user_id: str, *, ids: Optional[List[int]] = None, source_id: Optional[int] = None) -> Dict[str, Any]:
    """Writes the approved drafts (all, or the chosen ones) into the working tables. Current documents go
    first, items before what refers to them. A failure leaves that draft approved with its reason."""
    q = (select(staging_t.c.id, staging_t.c.target_type, sources_t.c.priority)
         .select_from(staging_t.join(sources_t, staging_t.c.source_id == sources_t.c.id))
         .where(staging_t.c.user_id == user_id, staging_t.c.status == "approved"))
    if ids is not None:
        q = q.where(staging_t.c.id.in_(ids))
    if source_id is not None:
        q = q.where(staging_t.c.source_id == source_id)
    with get_engine().connect() as c:
        todo = c.execute(q).all()
    order = {t: n for n, t in enumerate(_COMMIT_ORDER)}
    todo = sorted(todo, key=lambda r: (r.priority, order.get(r.target_type, len(order)), r.id))
    result: Dict[str, Any] = {"committed": 0, "legacy": 0, "failed": []}
    done = []
    for row in todo:
        try:
            outcome = _commit_one(user_id, row.id)
        except (ValueError, repo.NotFound, IntegrityError, DataError) as e:
            result["failed"].append({"id": row.id, "error": _reason(e)})
            continue
        if outcome in result:
            result[outcome] += 1
        done.append(row.id)
    _link_analogs(user_id, done)
    return result


# ── conflicts ────────────────────────────────────────────────────────────────

_TARGET_TABLES = {"item": items_t, "wishlist": items_t, "routine": routines_t, "profile": profile_t,
                  "measure": measurements_t, "guide": guides_t, "look": looks_t, "target": targets_t,
                  "service": services_t}


def conflicts(user_id: str) -> List[Dict[str, Any]]:
    """Legacy versions next to the record they gave way to, field by field."""
    s = staging_t
    q = (select(s, sources_t.c.title.label("source_title"), sources_t.c.priority.label("source_priority"))
         .select_from(s.join(sources_t, s.c.source_id == sources_t.c.id))
         .where(s.c.user_id == user_id, s.c.status == "legacy").order_by(s.c.id.desc()))
    out = []
    with get_engine().connect() as c:
        for row in c.execute(q).all():
            table = _TARGET_TABLES[row.target_type]
            found = c.execute(select(table).where(table.c.id == row.legacy_of, table.c.user_id == user_id)).first()
            current = dict(found._mapping) if found else None
            if current and current.get("removed_at") is not None:          # a target the owner removed
                current = None
            if current and row.target_type == "routine":
                current = repo.routine_view(current)
            if current and row.target_type == "look":
                current["items"] = [dict(r._mapping) for r in c.execute(
                    select(look_items_t.c.item_id, look_items_t.c.purchase_no, look_items_t.c.free_text)
                    .where(look_items_t.c.look_id == current["id"]).order_by(look_items_t.c.position))]
            if current and row.target_type == "measure":
                current["name"] = c.execute(select(types_t.c.name).where(types_t.c.id == current["type_id"])).scalar_one()
            title = next((str(source[key]) for source in (current or {}, row.payload)
                          for key in ("name", "title", "section", "category") if source.get(key)), "—")
            fields = []
            for key, value in row.payload.items():
                here = _jsonable((current or {}).get(key))
                if key in ("name", "title", "section") and isinstance(value, str) and _same(value, str(here or "")):
                    continue
                if here != value:
                    fields.append({"field": key, "current": here, "legacy": value})
            out.append({"id": row.id, "target_type": row.target_type, "title": title, "legacy_of": row.legacy_of,
                        "source_title": row.source_title, "source_priority": row.source_priority,
                        "source_ref": row.source_ref, "exists": current is not None, "fields": fields})
    return out


# ── target links: which things count towards which wardrobe target ───────────

_LINK_KEYS = {"items", "buy", "buy_names", "note"}


def is_target_links(doc: Any) -> bool:
    return isinstance(doc, dict) and bool(doc) and all(
        isinstance(v, dict) and "items" in v for v in doc.values())


def check_target_links(doc: Any) -> List[Dict[str, Any]]:
    """{"target": {"items": [{"name", "qty"}], "buy": [purchase numbers], "buy_names": [names], "note"}}.
    An unknown key is an error: nothing from the file is dropped silently."""
    if not is_target_links(doc):
        raise ValueError('expected {"target": {"items": [...], "buy": [...]}, ...}')

    def number(value: Any) -> bool:
        return isinstance(value, int) and not isinstance(value, bool) and 0 < value <= 100_000

    def name(value: Any) -> bool:
        return isinstance(value, str) and bool(value.strip())

    checked = []
    for category, entry in doc.items():
        unknown = sorted(set(entry) - _LINK_KEYS)
        items, buy = entry.get("items"), entry.get("buy") or []
        buy_names, note = entry.get("buy_names") or [], entry.get("note")
        if unknown:
            raise ValueError(f"{category}: unknown keys {unknown}")
        if not isinstance(items, list) or not all(
                isinstance(i, dict) and name(i.get("name")) and number(i.get("qty", 1)) for i in items):
            raise ValueError(f"{category}: items must be [{{name, qty}}]")
        if not isinstance(buy, list) or not all(number(n) for n in buy):
            raise ValueError(f"{category}: buy must be a list of purchase numbers")
        if not isinstance(buy_names, list) or not all(name(n) for n in buy_names):
            raise ValueError(f"{category}: buy_names must be a list of names")
        if note is not None and not isinstance(note, str):
            raise ValueError(f"{category}: note must be text")
        checked.append({"category": category, "items": [(i["name"], i.get("qty", 1)) for i in items],
                        "buy": buy, "buy_names": buy_names, "note": note})
    return checked


def load_target_links(user_id: str, doc: Any) -> Dict[str, int]:
    """Replaces the links of the targets named in the file, except those the owner set or took out by hand in the
    Atelier (`manual`). A target the owner removed is passed over. All or nothing: every other target and every thing
    must be found, each by exactly one match; otherwise the error lists what was not and nothing changes."""
    entries = check_target_links(doc)
    with get_engine().begin() as conn:
        every_target = _rows(conn, targets_t, user_id)
        targets = [t for t in every_target if t["removed_at"] is None]
        things = _rows(conn, items_t, user_id)
        problems: List[str] = []
        planned = []

        def one(found: List[Dict[str, Any]], what: str) -> Optional[Dict[str, Any]]:
            if len(found) > 1:                      # of namesakes the owned one is meant
                found = [i for i in found if i.get("state") == "owned"] or found
            if len(found) == 1:
                return found[0]
            problems.append(f"{what}: {'not found' if not found else f'{len(found)} matches'}")
            return None

        for entry in entries:
            category = entry["category"]
            named = [t for t in targets if _same(t["category"], category)]
            if not named and any(_same(t["category"], category) for t in every_target):
                continue                            # the owner removed this target: its links go nowhere
            target = one(named, f"target «{category}»")
            if target is None:
                continue
            links = []
            for thing_name, qty in entry["items"]:
                thing = one([i for i in things if _same(i["name"], thing_name)], f"{category}: «{thing_name}»")
                if thing:
                    links.append((thing["id"], qty))
            wanted = [([i for i in things if i["purchase_no"] == n], f"purchase № {n}") for n in entry["buy"]]
            wanted += [([i for i in things if _same(i["name"], n)], f"«{n}»") for n in entry["buy_names"]]
            for found, what in wanted:
                thing = one(found, f"{category}: {what}")
                if thing:
                    links.append((thing["id"], repo.purchase_qty(thing)))
            if len({thing_id for thing_id, _ in links}) != len(links):
                problems.append(f"{category}: the same thing is named twice")
            planned.append((target, entry, links))
        if problems:
            raise ValueError("nothing was written:\n  " + "\n  ".join(problems))
        for target, entry, links in planned:
            # what the owner set or took out by hand stays as it is: the file does not override it
            by_hand = set(conn.execute(select(target_links_t.c.item_id).where(
                target_links_t.c.user_id == user_id, target_links_t.c.target_id == target["id"],
                target_links_t.c.manual)).scalars())
            conn.execute(delete(target_links_t).where(target_links_t.c.user_id == user_id,
                                                      target_links_t.c.target_id == target["id"],
                                                      ~target_links_t.c.manual))
            for position, (thing_id, qty) in enumerate(links):
                if thing_id not in by_hand:
                    conn.execute(insert(target_links_t).values(
                        user_id=user_id, target_id=target["id"], item_id=thing_id, qty=qty, position=position))
            attrs = {k: v for k, v in (target["attrs"] or {}).items() if k != "links_note"}
            if entry["note"]:
                attrs["links_note"] = entry["note"]
            conn.execute(update(targets_t).where(targets_t.c.id == target["id"]).values(attrs=attrs, updated_at=func.now()))
    return {"targets": len(planned), "links": sum(len(links) for _, _, links in planned)}
