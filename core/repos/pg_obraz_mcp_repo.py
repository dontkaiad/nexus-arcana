"""core/repos/pg_obraz_mcp_repo.py — wardrobe changes an agent makes over the MCP write token, and their undo (#414).

Each action runs in one transaction with its journal row (`obraz_mcp_writes`): the change goes through the same validation as
the Atelier (`pg_obraz_repo`), and the row keeps what the undo puts back. What an agent may do is narrow on purpose: add a
thing to the wishlist, change a plan target or count a thing towards it, add a look, set an owned thing's condition. It never
deletes, never creates an owned thing and never pays.

#432 widens it so an agent can keep the Atelier in order while the owner talks: add an owned thing, change fields of a
thing, mark a wishlist thing bought, change a profile section, record a measurement, add a plan point, rewrite a look.
Still no deletes and no payments.

#441 adds the opposite of counting: take a counted thing out of a plan target, as a hand removal does (the link stays as
`excluded`, so a reload of the links file does not bring it back).

#443 opens the rest of the Atelier: every field of a thing, its state (archive, reject, bring back), the wear log («Надела»),
shop links, routines, and a measure type created with its first value. Still no deletes of her rows and no payments: the
undo of a creation removes only what the agent created.

#452 adds the guides and the services (masters, salons, ateliers, clinics): create one, change its fields.

The undo works only on journal rows, once, for UNDO_DAYS. It puts back exactly what was there: a new row goes, a changed
row gets its old values. A thing the agent created that has since been changed by hand is not removed (`changed`).
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Dict, List, Optional

from sqlalchemy import delete, func, insert, select, update

from core.db import get_engine
from core.repos import pg_obraz_repo as repo
from core.repos import pg_obraz_wear_repo as wear_repo
from core.repos.obraz_tables import ITEM_STATES, PROFILE_SECTIONS
from core.repos.obraz_tables import (
    obraz_item_links as item_links_t,
    obraz_items as items_t,
    obraz_measure_types as measure_types_t,
    obraz_guides as guides_t,
    obraz_routines as routines_t,
    obraz_services as services_t,
    obraz_wears as wears_t,
    body_measurements as measurements_t,
    obraz_look_items as look_items_t,
    obraz_looks as looks_t,
    obraz_mcp_writes as writes_t,
    obraz_profile as profile_t,
    obraz_target_links as links_t,
    obraz_targets as targets_t,
)

UNDO_DAYS = 7
AGENT_TRUST = "ai_generated"
_TARGET_FIELDS = ("category", "spec", "target_qty", "note", "type", "source_id", "trust", "import_key", "attrs")
_ITEM_FIELDS = ("condition", "sale_price", "sale_currency", "sale_where")
_LINK_FIELDS = ("qty", "manual", "excluded", "position")
# what an agent may change in a thing (item_edit); the journal keeps the old value of each field it changed
EDITABLE_ITEM_FIELDS = ("name", "type", "brand", "color", "color_category", "size", "material", "seasons", "places", "wear_notes", "care_notes",
                        "usage_notes", "why_this", "replace_when", "notes", "priority",
                        # #443: the rest of a thing's own fields
                        "availability", "role", "composition", "volume", "opened_on", "expires_on", "areas",
                        "usage_frequency", "routine_order", "cat_risk", "purchased_on", "purchase_price", "currency",
                        "purchase_no", "uses_per_pack")
# a field the agent may empty; the currency always has a value and the list fields empty to []
CLEARABLE_ITEM_FIELDS = tuple(f for f in EDITABLE_ITEM_FIELDS if f not in ("name", "type", "currency"))
LIST_ITEM_FIELDS = ("seasons", "places", "areas", "cat_risk")
# a change of these drops the fixed purchase rate (pg_obraz_repo.update_item); the snapshot keeps it for the undo
_RATE_FIELDS = ("purchase_rate", "purchase_rate_date")
_STATE_FIELDS = ("state", "condition", "purchased_on") + _RATE_FIELDS
_LINK_ROW_FIELDS = ("shop", "url", "price", "currency", "checked_on", "promo_until", "verdict", "verdict_reason")
_ROUTINE_FIELDS = ("name", "steps", "step_list", "periodicity", "notes", "schedule_kind", "every_n_days", "condition")
_BOUGHT_FIELDS = ("state", "condition", "purchased_on", "purchase_price", "currency", "purchase_rate",
                  "purchase_rate_date", "size", "color", "color_category")
# what an agent may change in a guide and in a service (#452); the journal keeps the old value of each field it changed
GUIDE_FIELDS = ("title", "body_md", "tags", "category", "item_id", "routine_id")
SERVICE_FIELDS = ("kind", "name", "url", "address", "price_note", "valid_until", "status", "notes")
_LOOK_FIELDS = ("title", "scenario", "seasons", "weather", "notes", "source_id", "trust")


def _plain(value: Any) -> Any:
    """For the JSONB snapshot: money as a string, so the undo puts back the exact amount; dates as ISO text."""
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, list):
        return [_plain(v) for v in value]
    return value


def _stamp(c, user_id: str, item_id: int) -> Optional[str]:
    """When the thing last changed: an undo of a creation removes the thing only if nobody changed it since."""
    at = c.execute(select(items_t.c.updated_at).where(items_t.c.id == item_id, items_t.c.user_id == user_id)).scalar()
    return at.isoformat() if at else None


def _journal(c, user_id: str, action: str, ref_id: int, before: Optional[Dict[str, Any]] = None,
             item_id: Optional[int] = None) -> int:
    return c.execute(insert(writes_t).values(
        user_id=user_id, action=action, ref_id=ref_id, item_id=item_id,
        before=None if before is None else {k: _plain(v) for k, v in before.items()},
    ).returning(writes_t.c.id)).scalar_one()


# ── actions ──────────────────────────────────────────────────────────────────

def add_wishlist(user_id: str, values: Dict[str, Any], link: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """A wanted thing, marked as the agent's (trust ai_generated), with its shop link if given. → {item, write_id}."""
    with get_engine().begin() as c:
        item = repo.create_item(user_id, {**values, "state": "wishlist", "trust": AGENT_TRUST}, conn=c)
        if link:
            repo.add_link(user_id, item["id"], {**link, "trust": AGENT_TRUST}, conn=c)
        return {"item": item, "write_id": _journal(c, user_id, "wishlist_add", item["id"])}


def change_target(user_id: str, target_id: int, values: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Quantity, spec or note of a live plan target. None when there is no such target of the owner."""
    with get_engine().begin() as c:
        before = c.execute(select(targets_t).where(targets_t.c.id == target_id, targets_t.c.user_id == user_id,
                                                   targets_t.c.removed_at.is_(None)).with_for_update()).first()
        if before is None:
            return None
        target = repo.update_target(user_id, target_id, values, conn=c)
        snapshot = {k: before._mapping[k] for k in _TARGET_FIELDS}
        return {"target": target, "write_id": _journal(c, user_id, "target_change", target_id, snapshot)}


def count_towards_target(user_id: str, target_id: int, item_id: int, qty: Optional[int] = None) -> Dict[str, Any]:
    """Count a thing towards a target as a hand link would. The undo puts back the link as it was, or removes it."""
    with get_engine().begin() as c:
        old = c.execute(select(links_t).where(links_t.c.user_id == user_id, links_t.c.target_id == target_id,
                                              links_t.c.item_id == item_id)).first()
        repo.link_target_item(user_id, target_id, item_id, qty, conn=c)
        snapshot = None if old is None else {k: old._mapping[k] for k in _LINK_FIELDS}
        target = c.execute(select(targets_t.c.category, targets_t.c.spec).where(targets_t.c.id == target_id)).one()
        name = c.execute(select(items_t.c.name).where(items_t.c.id == item_id)).scalar_one()
        return {"target": dict(target._mapping), "item_name": name,
                "write_id": _journal(c, user_id, "target_count", target_id, snapshot, item_id=item_id)}


def uncount_from_target(user_id: str, target_id: int, item_id: int) -> Dict[str, Any]:
    """Take a counted thing out of a target as a hand removal does: the link stays, marked `excluded`. Raises NotFound
    when the target is not the owner's live one or the thing is not counted there. The undo puts back the link as it was."""
    with get_engine().begin() as c:
        target = c.execute(select(targets_t.c.category, targets_t.c.spec).where(
            targets_t.c.id == target_id, targets_t.c.user_id == user_id, targets_t.c.removed_at.is_(None))).first()
        if target is None:
            raise repo.NotFound("target")
        where = (links_t.c.user_id == user_id, links_t.c.target_id == target_id, links_t.c.item_id == item_id)
        old = c.execute(select(links_t).where(*where, ~links_t.c.excluded).with_for_update()).first()
        if old is None:
            raise repo.NotFound("counted item")
        c.execute(update(links_t).where(*where).values(manual=True, excluded=True, updated_at=func.now()))
        name = c.execute(select(items_t.c.name).where(items_t.c.id == item_id)).scalar_one()
        return {"target": dict(target._mapping), "item_name": name,
                "write_id": _journal(c, user_id, "target_uncount", target_id,
                                     {k: old._mapping[k] for k in _LINK_FIELDS}, item_id=item_id)}


def add_look(user_id: str, values: Dict[str, Any], entries: List[Dict[str, Any]]) -> Dict[str, Any]:
    with get_engine().begin() as c:
        look = repo.create_look(user_id, {**values, "trust": AGENT_TRUST}, entries, conn=c)
        return {"look": look, "write_id": _journal(c, user_id, "look_add", look["id"])}


def set_condition(user_id: str, item_id: int, values: Dict[str, Any]) -> Dict[str, Any]:
    """An owned thing's condition (and, for «selling», price and place). Raises NotFound for another owner's thing and
    ValueError("not owned") for a wanted or archived one."""
    with get_engine().begin() as c:
        before = c.execute(select(items_t).where(items_t.c.id == item_id, items_t.c.user_id == user_id)
                           .with_for_update()).first()
        if before is None:
            raise repo.NotFound("item")
        if before.state != "owned":
            raise ValueError("not owned")
        item = repo.update_item(user_id, item_id, values, conn=c)
        snapshot = {k: before._mapping[k] for k in _ITEM_FIELDS}
        return {"item": item, "write_id": _journal(c, user_id, "condition_set", item_id, snapshot)}


def add_item(user_id: str, values: Dict[str, Any]) -> Dict[str, Any]:
    """A thing she already has (state owned, condition in use), marked as the agent's entry. → {item, write_id}."""
    with get_engine().begin() as c:
        item = repo.create_item(user_id, {**values, "state": "owned", "trust": AGENT_TRUST}, conn=c)
        return {"item": item, "write_id": _journal(c, user_id, "item_add", item["id"],
                                                   {"stamp": _stamp(c, user_id, item["id"])})}


def edit_item(user_id: str, item_id: int, values: Dict[str, Any]) -> Dict[str, Any]:
    """Fields of a thing in any state; a None value clears the field. The journal keeps the old value of each."""
    if not values or set(values) - set(EDITABLE_ITEM_FIELDS):
        raise ValueError("nothing to change")
    with get_engine().begin() as c:
        before = c.execute(select(items_t).where(items_t.c.id == item_id, items_t.c.user_id == user_id)
                           .with_for_update()).first()
        if before is None:
            raise repo.NotFound("item")
        item = repo.update_item(user_id, item_id, values, conn=c)
        keys = list(values) + (list(_RATE_FIELDS) if {"purchase_price", "currency", "purchased_on"} & set(values) else [])
        if "color" in values and "color_category" not in values:      # an empty category follows the new text
            keys.append("color_category")
        snapshot = {k: before._mapping[k] for k in keys}
        return {"item": item, "write_id": _journal(c, user_id, "item_edit", item_id, snapshot)}


def set_state(user_id: str, item_id: int, state: str) -> Dict[str, Any]:
    """Archive a thing, reject a wanted one, or bring one back. A wanted thing becomes owned only through `mark_bought`
    (ValueError("use bought")); the same state again is ValueError("same state")."""
    repo._choice(state, ITEM_STATES, "state")
    with get_engine().begin() as c:
        before = c.execute(select(items_t).where(items_t.c.id == item_id, items_t.c.user_id == user_id)
                           .with_for_update()).first()
        if before is None:
            raise repo.NotFound("item")
        if before.state == state:
            raise ValueError("same state")
        if before.state == "wishlist" and state == "owned":
            raise ValueError("use bought")
        item = repo.update_item(user_id, item_id, {"state": state}, conn=c)
        snapshot = {k: before._mapping[k] for k in _STATE_FIELDS}
        return {"item": item, "write_id": _journal(c, user_id, "item_state", item_id, snapshot)}


def add_wear(user_id: str, worn_on: date, today: date, *, item_id: Optional[int] = None,
             look_id: Optional[int] = None) -> Dict[str, Any]:
    """«Надела»: one owned thing, or every owned thing of a look, on `worn_on`. A day already marked stays as it was; the
    undo removes only the marks this call made. → {name, worn_on, marked, write_id}."""
    wear_repo._check_day(worn_on, today)
    with get_engine().begin() as c:
        if item_id is not None:
            item = c.execute(select(items_t.c.state, items_t.c.name).where(items_t.c.id == item_id,
                                                                          items_t.c.user_id == user_id)).first()
            if item is None:
                raise repo.NotFound("item")
            if item.state != "owned":
                raise ValueError("only an owned thing can be worn")
            ids, name, ref = [item_id], item.name, None
        else:
            look = next((row for row in repo.list_looks(user_id) if row["id"] == look_id), None)
            if look is None:
                raise repo.NotFound("look")
            ids = list(dict.fromkeys(e["item"]["id"] for e in look["entries"]
                                     if e["item"] and e["item"]["state"] == "owned"))
            if not ids:
                raise ValueError("nothing in the look to wear")
            name, ref = look["title"], look_id
        had = {r.item_id for r in c.execute(select(wears_t.c.item_id).where(
            wears_t.c.user_id == user_id, wears_t.c.worn_on == worn_on, wears_t.c.item_id.in_(ids)))}
        made = [wear_repo._mark(c, user_id, i, worn_on, look_id)["id"] for i in ids if i not in had]
        ref_id = ref if ref is not None else (made[0] if made else
                                              wear_repo._wear_row(c, user_id, item_id, worn_on)["id"])
        write_id = _journal(c, user_id, "wear_add", ref_id, {"made": made, "look": look_id is not None}, item_id=item_id)
        return {"name": name, "worn_on": worn_on, "marked": len(made), "already": len(ids) - len(made),
                "write_id": write_id}


def add_link(user_id: str, item_id: int, values: Dict[str, Any]) -> Dict[str, Any]:
    """A shop link of a thing, marked as the agent's. → {link, item_name, write_id}."""
    with get_engine().begin() as c:
        link = repo.add_link(user_id, item_id, {**values, "trust": AGENT_TRUST}, conn=c)
        name = c.execute(select(items_t.c.name).where(items_t.c.id == item_id)).scalar_one()
        return {"link": link, "item_name": name,
                "write_id": _journal(c, user_id, "link_add", link["id"], item_id=item_id)}


def change_link(user_id: str, link_id: int, values: Dict[str, Any]) -> Dict[str, Any]:
    """Shop, address, price, dates or verdict of a link; a None value clears it (not the address). NotFound for another
    owner's link."""
    vals = repo._link_values(values)
    if not vals:
        raise ValueError("nothing to change")
    if "url" in vals and not vals["url"]:
        raise ValueError("url is empty")
    with get_engine().begin() as c:
        before = c.execute(select(item_links_t).where(item_links_t.c.id == link_id, item_links_t.c.user_id == user_id)
                           .with_for_update()).first()
        if before is None:
            raise repo.NotFound("link")
        c.execute(update(item_links_t).where(item_links_t.c.id == link_id).values(**vals, updated_at=func.now()))
        name = c.execute(select(items_t.c.name).where(items_t.c.id == before.item_id)).scalar_one()
        snapshot = {k: before._mapping[k] for k in vals}
        return {"link_id": link_id, "item_name": name,
                "write_id": _journal(c, user_id, "link_change", link_id, snapshot, item_id=before.item_id)}


def add_routine(user_id: str, values: Dict[str, Any]) -> Dict[str, Any]:
    with get_engine().begin() as c:
        routine = repo.create_routine(user_id, {**values, "trust": AGENT_TRUST}, conn=c)
        return {"routine": routine, "write_id": _journal(c, user_id, "routine_add", routine["id"])}


def change_routine(user_id: str, routine_id: int, values: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Name, steps (the whole list), schedule, condition or notes of a routine. None when there is no such routine."""
    with get_engine().begin() as c:
        before = c.execute(select(routines_t).where(routines_t.c.id == routine_id, routines_t.c.user_id == user_id)
                           .with_for_update()).first()
        if before is None:
            return None
        routine = repo.update_routine(user_id, routine_id, values, conn=c)
        snapshot = {k: before._mapping[k] for k in _ROUTINE_FIELDS}
        return {"routine": routine, "write_id": _journal(c, user_id, "routine_change", routine_id, snapshot)}


def _own_refs(c, user_id: str, values: Dict[str, Any]) -> None:
    """A guide may name her thing or her routine only: NotFound for anyone else's or for none (#452)."""
    for key, table in (("item_id", items_t), ("routine_id", routines_t)):
        ref = values.get(key)
        if ref is not None and not c.execute(select(table.c.id).where(table.c.id == ref, table.c.user_id == user_id)).first():
            raise repo.NotFound(key[:-3])


def add_guide(user_id: str, values: Dict[str, Any]) -> Dict[str, Any]:
    """A guide (title, markdown text, tags, category, her thing or routine), marked as the agent's. → {guide, write_id}."""
    with get_engine().begin() as c:
        _own_refs(c, user_id, values)
        guide = repo.create_guide(user_id, {**values, "trust": AGENT_TRUST}, conn=c)
        return {"guide": guide, "write_id": _journal(c, user_id, "guide_add", guide["id"])}


def change_guide(user_id: str, guide_id: int, values: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The given fields of a guide; None (a key with None) empties an optional one. The whole guide is checked as the
    Atelier checks a new one. None when there is no such guide of the owner."""
    with get_engine().begin() as c:
        before = c.execute(select(guides_t).where(guides_t.c.id == guide_id, guides_t.c.user_id == user_id)
                           .with_for_update()).first()
        if before is None:
            return None
        _own_refs(c, user_id, values)
        merged = {**{k: before._mapping[k] for k in GUIDE_FIELDS}, **values,
                  "trust": before.trust, "source_id": before.source_id, "attrs": before.attrs}
        clean = repo.guide_values(merged)
        changed = {k: clean[k] for k in values}
        row = c.execute(update(guides_t).where(guides_t.c.id == guide_id).values(**changed, updated_at=func.now())
                        .returning(guides_t)).one()
        snapshot = {k: before._mapping[k] for k in changed}
        return {"guide": dict(row._mapping), "write_id": _journal(c, user_id, "guide_change", guide_id, snapshot)}


def add_service(user_id: str, values: Dict[str, Any]) -> Dict[str, Any]:
    """A master, salon, atelier or clinic, marked as the agent's. → {service, write_id}."""
    with get_engine().begin() as c:
        service = repo.create_service(user_id, {**values, "trust": AGENT_TRUST}, conn=c)
        return {"service": service, "write_id": _journal(c, user_id, "service_add", service["id"])}


def change_service(user_id: str, service_id: int, values: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The given fields of a service; None (a key with None) empties an optional one. None when there is no such service."""
    with get_engine().begin() as c:
        before = c.execute(select(services_t).where(services_t.c.id == service_id, services_t.c.user_id == user_id)
                           .with_for_update()).first()
        if before is None:
            return None
        merged = {**{k: before._mapping[k] for k in SERVICE_FIELDS}, **values,
                  "trust": before.trust, "source_id": before.source_id, "attrs": before.attrs}
        clean = repo.service_values(merged)
        changed = {k: clean.get(k) for k in values}
        if "status" in changed and changed["status"] is None:
            raise ValueError("status cannot be empty")
        row = c.execute(update(services_t).where(services_t.c.id == service_id).values(**changed, updated_at=func.now())
                        .returning(services_t)).one()
        snapshot = {k: before._mapping[k] for k in changed}
        return {"service": dict(row._mapping), "write_id": _journal(c, user_id, "service_change", service_id, snapshot)}


def mark_bought(user_id: str, item_id: int, values: Dict[str, Any]) -> Dict[str, Any]:
    """A wishlist thing becomes owned, as the Atelier does it: dated today unless a date is given. ValueError("not
    wishlist") for a thing that is not wanted."""
    with get_engine().begin() as c:
        before = c.execute(select(items_t).where(items_t.c.id == item_id, items_t.c.user_id == user_id)
                           .with_for_update()).first()
        if before is None:
            raise repo.NotFound("item")
        if before.state != "wishlist":
            raise ValueError("not wishlist")
        item = repo.update_item(user_id, item_id, {**values, "state": "owned"}, conn=c)
        snapshot = {k: before._mapping[k] for k in _BOUGHT_FIELDS}
        return {"item": item, "write_id": _journal(c, user_id, "item_bought", item_id, snapshot)}


def change_profile(user_id: str, section: str, *, text: Optional[str] = None, add: Optional[List[str]] = None,
                   remove: Optional[List[str]] = None) -> Dict[str, Any]:
    """One section of the style profile: entries added at the end (an entry already there is skipped), entries removed
    by their exact text, the text replaced. ValueError("no such entry") when an entry to remove is not there."""
    repo._choice(section, PROFILE_SECTIONS, "section")
    with get_engine().begin() as c:
        row = c.execute(select(profile_t).where(profile_t.c.user_id == user_id, profile_t.c.section == section)
                        .with_for_update()).first()
        old_entries = list(row.entries or []) if row else []
        entries = list(old_entries)
        for entry in remove or []:
            if entry not in entries:
                raise ValueError("no such entry")
            entries.remove(entry)
        for entry in add or []:
            if entry not in entries:
                entries.append(entry)
        vals = {"content": repo._block(text, 4000) or "" if text is not None else (row.content if row else ""),
                "entries": repo._list(entries, 100, 300)}
        if row is None:
            vals["trust"] = AGENT_TRUST
            ref = c.execute(insert(profile_t).values(user_id=user_id, section=section, **vals)
                            .returning(profile_t.c.id)).scalar_one()
            snapshot = None
        else:
            c.execute(update(profile_t).where(profile_t.c.id == row.id).values(**vals, updated_at=func.now()))
            ref, snapshot = row.id, {"content": row.content, "entries": old_entries}
        return {"id": ref, "section": section, "write_id": _journal(c, user_id, "profile_change", ref, snapshot)}


def add_measurement(user_id: str, name: str, value: Any, measured_on: date, note: Optional[str] = None,
                    unit: Optional[str] = None) -> Dict[str, Any]:
    """A value of a measure type, matched by name (case and ё ignored). A name not in the dictionary is NotFound, unless a
    unit is given: then the owner's own type is created with it (#443). A unit that differs from the dictionary's is
    ValueError. The same type and day replaces the value, as the Atelier does; the undo puts the old value back and
    removes a type it created."""
    wanted = repo._fold(" ".join(name.split()))
    with get_engine().begin() as c:
        kind = next((r for r in c.execute(repo._visible_types(user_id)) if repo._fold(r.name) == wanted), None)
        new_type = None
        if kind is None:
            if not unit:
                raise repo.NotFound("measure type")
            new_type = repo.add_measure_type(user_id, name, unit, conn=c)["id"]
            kind = c.execute(select(measure_types_t).where(measure_types_t.c.id == new_type)).one()
        elif unit and unit != kind.unit:
            raise ValueError("unit differs from the dictionary")
        number = repo._measure_value(value, kind.unit)
        m = measurements_t
        old = c.execute(select(m).where(m.c.user_id == user_id, m.c.type_id == kind.id, m.c.measured_on == measured_on)
                        .with_for_update()).first()
        vals = {"value": number, "note": repo._line(note, 300), "date_precision": "exact"}
        if old is None:
            ref = c.execute(insert(m).values(user_id=user_id, type_id=kind.id, measured_on=measured_on, **vals)
                            .returning(m.c.id)).scalar_one()
            snapshot = None if new_type is None else {"new_type": new_type}
        else:
            c.execute(update(m).where(m.c.id == old.id).values(**vals, updated_at=func.now()))
            ref = old.id
            snapshot = {"value": old.value, "note": old.note, "date_precision": old.date_precision}
        return {"name": kind.name, "unit": kind.unit, "value": number, "measurement_id": ref,
                "write_id": _journal(c, user_id, "measurement_add", ref, snapshot)}


def add_target(user_id: str, values: Dict[str, Any]) -> Dict[str, Any]:
    with get_engine().begin() as c:
        target = repo.create_target(user_id, {**values, "trust": AGENT_TRUST}, conn=c)
        return {"target": target, "write_id": _journal(c, user_id, "target_add", target["id"])}


def _look_entries(c, user_id: str, look_id: int) -> List[Dict[str, Any]]:
    rows = c.execute(select(look_items_t.c.item_id, look_items_t.c.purchase_no, look_items_t.c.free_text)
                     .where(look_items_t.c.look_id == look_id, look_items_t.c.user_id == user_id)
                     .order_by(look_items_t.c.position, look_items_t.c.id))
    return [dict(r._mapping) for r in rows]


def change_look(user_id: str, look_id: int, values: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Title, scenario, seasons, weather, notes or the whole formula (`entries`). None when there is no such look."""
    with get_engine().begin() as c:
        before = c.execute(select(looks_t).where(looks_t.c.id == look_id, looks_t.c.user_id == user_id)
                           .with_for_update()).first()
        if before is None:
            return None
        snapshot = {**{k: before._mapping[k] for k in _LOOK_FIELDS}, "entries": _look_entries(c, user_id, look_id)}
        look = repo.update_look(user_id, look_id, values, conn=c, trust=AGENT_TRUST)
        return {"look": look, "write_id": _journal(c, user_id, "look_change", look_id, snapshot)}


# ── undo ─────────────────────────────────────────────────────────────────────

def _put_back_item(c, user_id: str, row) -> str:
    before = dict(row.before)
    if before.get("sale_price") is not None:
        before["sale_price"] = Decimal(before["sale_price"])
    done = c.execute(update(items_t).where(items_t.c.id == row.ref_id, items_t.c.user_id == user_id)
                     .values(**before, updated_at=func.now())).rowcount
    return "undone" if done else "gone"


def _drop_wishlist(c, user_id: str, row) -> str:
    item = c.execute(select(items_t.c.state).where(items_t.c.id == row.ref_id, items_t.c.user_id == user_id)).first()
    if item is None:
        return "gone"
    if item.state != "wishlist":              # bought or moved by hand since: her change stays
        return "changed"
    c.execute(delete(items_t).where(items_t.c.id == row.ref_id, items_t.c.user_id == user_id))
    return "undone"


def _put_back_target(c, user_id: str, row) -> str:
    done = c.execute(update(targets_t).where(targets_t.c.id == row.ref_id, targets_t.c.user_id == user_id)
                     .values(**row.before, updated_at=func.now())).rowcount
    return "undone" if done else "gone"


def _put_back_link(c, user_id: str, row) -> str:
    where = (links_t.c.user_id == user_id, links_t.c.target_id == row.ref_id, links_t.c.item_id == row.item_id)
    if row.before is None:
        done = c.execute(delete(links_t).where(*where)).rowcount
    else:
        done = c.execute(update(links_t).where(*where).values(**row.before, updated_at=func.now())).rowcount
    return "undone" if done else "gone"


def _drop_look(c, user_id: str, row) -> str:
    done = c.execute(delete(looks_t).where(looks_t.c.id == row.ref_id, looks_t.c.user_id == user_id)).rowcount
    return "undone" if done else "gone"


def _drop_new_item(c, user_id: str, row) -> str:
    """A thing the agent added: it goes only if nobody changed it since (her own edit, a wear, a sale)."""
    if _stamp(c, user_id, row.ref_id) is None:
        return "gone"
    if (row.before or {}).get("stamp") != _stamp(c, user_id, row.ref_id):
        return "changed"
    repo.delete_item(user_id, row.ref_id, conn=c)
    return "undone"


def _item_snapshot(before: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(before)
    for key in ("purchase_price", "sale_price", "purchase_rate"):
        if out.get(key) is not None:
            out[key] = Decimal(out[key])
    for key in ("purchased_on", "purchase_rate_date", "opened_on", "expires_on"):
        if out.get(key):
            out[key] = date.fromisoformat(out[key])
    return out


def _put_back_fields(c, user_id: str, row) -> str:
    done = c.execute(update(items_t).where(items_t.c.id == row.ref_id, items_t.c.user_id == user_id)
                     .values(**_item_snapshot(row.before), updated_at=func.now())).rowcount
    return "undone" if done else "gone"


def _put_back_profile(c, user_id: str, row) -> str:
    where = (profile_t.c.id == row.ref_id, profile_t.c.user_id == user_id)
    if row.before is None:
        done = c.execute(delete(profile_t).where(*where)).rowcount
    else:
        done = c.execute(update(profile_t).where(*where).values(**row.before, updated_at=func.now())).rowcount
    return "undone" if done else "gone"


def _put_back_measurement(c, user_id: str, row) -> str:
    where = (measurements_t.c.id == row.ref_id, measurements_t.c.user_id == user_id)
    new_type = (row.before or {}).get("new_type")
    if row.before is None or new_type:
        done = c.execute(delete(measurements_t).where(*where)).rowcount
        if new_type and c.execute(select(measurements_t.c.id).where(measurements_t.c.type_id == new_type)).first() is None:
            c.execute(delete(measure_types_t).where(measure_types_t.c.id == new_type,
                                                    measure_types_t.c.user_id == user_id))
    else:
        values = {**row.before, "value": Decimal(row.before["value"])}
        done = c.execute(update(measurements_t).where(*where).values(**values, updated_at=func.now())).rowcount
    return "undone" if done else "gone"


def _drop_target(c, user_id: str, row) -> str:
    """A plan point the agent added leaves the plan as one removed by hand does: its counting goes, the row stays."""
    where = (targets_t.c.id == row.ref_id, targets_t.c.user_id == user_id, targets_t.c.removed_at.is_(None))
    if c.execute(select(targets_t.c.id).where(*where)).first() is None:
        return "gone"
    c.execute(delete(links_t).where(links_t.c.user_id == user_id, links_t.c.target_id == row.ref_id))
    c.execute(update(targets_t).where(*where).values(removed_at=func.now(), updated_at=func.now()))
    return "undone"


def _put_back_look(c, user_id: str, row) -> str:
    before = dict(row.before)
    entries = before.pop("entries", [])
    where = (looks_t.c.id == row.ref_id, looks_t.c.user_id == user_id)
    if not c.execute(update(looks_t).where(*where).values(**before, updated_at=func.now())).rowcount:
        return "gone"
    alive = {r.id for r in c.execute(select(items_t.c.id).where(
        items_t.c.user_id == user_id, items_t.c.id.in_([e["item_id"] for e in entries if e.get("item_id")])))}
    kept = [e for e in entries if not e.get("item_id") or e["item_id"] in alive or e.get("free_text")]
    repo.set_look_entries(c, user_id, row.ref_id, [{**e, "item_id": e["item_id"] if e.get("item_id") in alive else None}
                                                    for e in kept])
    return "undone"


def _drop_wears(c, user_id: str, row) -> str:
    """Only the marks this call made; a day that was marked before stays."""
    made = (row.before or {}).get("made") or []
    if made:
        c.execute(delete(wears_t).where(wears_t.c.user_id == user_id, wears_t.c.id.in_(made)))
    return "undone"


def _drop_link(c, user_id: str, row) -> str:
    done = c.execute(delete(item_links_t).where(item_links_t.c.id == row.ref_id, item_links_t.c.user_id == user_id)).rowcount
    return "undone" if done else "gone"


def _put_back_link_row(c, user_id: str, row) -> str:
    before = dict(row.before)
    if before.get("price") is not None:
        before["price"] = Decimal(before["price"])
    for key in ("checked_on", "promo_until"):
        if before.get(key):
            before[key] = date.fromisoformat(before[key])
    done = c.execute(update(item_links_t).where(item_links_t.c.id == row.ref_id, item_links_t.c.user_id == user_id)
                     .values(**before, updated_at=func.now())).rowcount
    return "undone" if done else "gone"


def _drop_routine(c, user_id: str, row) -> str:
    done = c.execute(delete(routines_t).where(routines_t.c.id == row.ref_id, routines_t.c.user_id == user_id)).rowcount
    return "undone" if done else "gone"


def _put_back_routine(c, user_id: str, row) -> str:
    done = c.execute(update(routines_t).where(routines_t.c.id == row.ref_id, routines_t.c.user_id == user_id)
                     .values(**row.before, updated_at=func.now())).rowcount
    return "undone" if done else "gone"


def _drop_guide(c, user_id: str, row) -> str:
    done = c.execute(delete(guides_t).where(guides_t.c.id == row.ref_id, guides_t.c.user_id == user_id)).rowcount
    return "undone" if done else "gone"


def _put_back_guide(c, user_id: str, row) -> str:
    done = c.execute(update(guides_t).where(guides_t.c.id == row.ref_id, guides_t.c.user_id == user_id)
                     .values(**row.before, updated_at=func.now())).rowcount
    return "undone" if done else "gone"


def _drop_service(c, user_id: str, row) -> str:
    done = c.execute(delete(services_t).where(services_t.c.id == row.ref_id, services_t.c.user_id == user_id)).rowcount
    return "undone" if done else "gone"


def _put_back_service(c, user_id: str, row) -> str:
    before = dict(row.before)
    if before.get("valid_until"):
        before["valid_until"] = date.fromisoformat(before["valid_until"])
    done = c.execute(update(services_t).where(services_t.c.id == row.ref_id, services_t.c.user_id == user_id)
                     .values(**before, updated_at=func.now())).rowcount
    return "undone" if done else "gone"


_UNDO = {"wishlist_add": _drop_wishlist, "target_change": _put_back_target, "target_count": _put_back_link,
         "target_uncount": _put_back_link,
         "look_add": _drop_look, "condition_set": _put_back_item, "item_add": _drop_new_item,
         "item_edit": _put_back_fields, "item_bought": _put_back_fields, "profile_change": _put_back_profile,
         "measurement_add": _put_back_measurement, "target_add": _drop_target, "look_change": _put_back_look,
         "item_state": _put_back_fields, "wear_add": _drop_wears, "link_add": _drop_link, "link_change": _put_back_link_row,
         "routine_add": _drop_routine, "routine_change": _put_back_routine,
         "guide_add": _drop_guide, "guide_change": _put_back_guide, "service_add": _drop_service,
         "service_change": _put_back_service}


def undo(user_id: str, write_id: int, now: Optional[datetime] = None) -> Dict[str, Any]:
    """→ {outcome, action?, ref_id?}. outcome: undone, already_undone, expired, not_found, changed (her own change since
    stays), gone (the record is no longer there; the row is closed all the same)."""
    now = now or datetime.now(timezone.utc)
    with get_engine().begin() as c:
        row = c.execute(select(writes_t).where(writes_t.c.id == write_id, writes_t.c.user_id == user_id)
                        .with_for_update()).first()
        if row is None:
            return {"outcome": "not_found"}
        out = {"action": row.action, "ref_id": row.ref_id}
        if row.undone_at is not None:
            return {"outcome": "already_undone", **out}
        if now - row.created_at > timedelta(days=UNDO_DAYS):
            return {"outcome": "expired", **out}
        outcome = _UNDO[row.action](c, user_id, row)
        if outcome != "changed":
            c.execute(update(writes_t).where(writes_t.c.id == write_id).values(undone_at=now, updated_at=func.now()))
        return {"outcome": outcome, **out}
