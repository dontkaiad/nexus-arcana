"""CATS_BACKEND=api (ADR-0080): the cats live in their own app, reached over its module API (/api/module/v1).

One owner, a reading and a writing token, short timeouts, a write is never retried. When the app does not answer, the ids
and names come from a last-good snapshot kept read-only, so that a cat is still recognised in a message and named on a
task; with no snapshot either it is an error, never an empty list.
"""
from __future__ import annotations

import asyncio
import html
import json
import logging
import os
from datetime import date
from typing import Any, Dict, List, Optional

import httpx

from core import cat_health_chat
from core.cats_gate.port import CatsUnavailable
from core.data_paths import data_db_path
from core.people import aliases_norm_for, mention_candidates

logger = logging.getLogger("core.cats_gate")

TIMEOUT = 3.0
SNAPSHOT = "cats_cards.json"
PREFIX = "/api/module/v1"


def _vector(text: str, name: str) -> Optional[List[float]]:
    """A fact keeps its vector (ADR-0080): the same model and the same text as for a fact of Memory. None: no vector."""
    from core import memory_rag
    from core.rag import _embed
    said = text if not name or text.lower().startswith(name.lower() + ":") else "%s: %s" % (name, text)
    try:
        found = _embed(memory_rag._embed_text(said, name, "🐾 Коты", None), input_type="document")
    except Exception as e:  # noqa: BLE001 — the fact is written without it: word search still finds it
        logger.warning("cat fact vector failed: %s", type(e).__name__)
        return None
    return list(found[0]) if found else None


class ApiCats:
    def __init__(self, url: str, read_token: str, write_token: str, owner_user_id: str,
                 *, transport: Optional[httpx.BaseTransport] = None) -> None:
        self._url, self._read, self._write = url.rstrip("/"), read_token, write_token
        self._owner, self._transport = owner_user_id, transport

    # ── the wire ────────────────────────────────────────────────────────────
    def _call(self, method: str, path: str, *, body: Optional[Dict] = None, params: Optional[Dict] = None) -> Any:
        token = self._read if method == "GET" else self._write
        if not (self._url and token):
            raise CatsUnavailable("not_configured")
        try:
            with httpx.Client(base_url=self._url, timeout=TIMEOUT, transport=self._transport) as client:
                r = client.request(method, PREFIX + path, json=body, params=params, headers={"Authorization": "Bearer " + token})
        except httpx.ConnectError:
            raise CatsUnavailable("no_connection") from None
        except httpx.HTTPError as e:
            raise CatsUnavailable(type(e).__name__, sent=method != "GET") from None
        if r.status_code != 200:
            raise CatsUnavailable("http_%d" % r.status_code, sent=method != "GET" and r.status_code >= 500)
        try:
            return r.json()
        except ValueError:
            raise CatsUnavailable("bad_answer", sent=method != "GET") from None

    def _subjects(self, user_id: str) -> List[Dict[str, Any]]:
        if user_id != self._owner:                            # the tokens act for one owner: nobody else has cats there
            return []
        path = data_db_path(SNAPSHOT)
        try:
            found = self._call("GET", "/subjects")["subjects"]
        except CatsUnavailable:
            try:
                with open(path, encoding="utf-8") as f:
                    return json.load(f)
            except (OSError, ValueError):
                pass
            raise
        try:
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(found, f, ensure_ascii=False)
            os.replace(tmp, path)
        except OSError as e:
            logger.warning("cats snapshot not saved: %s", type(e).__name__)
        return found

    # ── the questions of the gate ───────────────────────────────────────────
    def cards(self, user_id: str, conn=None) -> List[Dict[str, Any]]:
        # subject_id 0, not None: subjects of Memory are not made for cats that live elsewhere
        return [{"id": c["id"], "name": c["name"], "status": c["status"], "subject_id": 0} for c in self._subjects(user_id)]

    def set_subject(self, conn, user_id: str, cat_id: int, subject_id: int) -> None:
        return None

    def list_cats(self, user_id: str) -> List[Dict[str, Any]]:
        return [{**c, "user_id": user_id, "aliases": list(c.get("aliases") or [])} for c in self._subjects(user_id) if c["status"] != "rejected"]

    def get_cat(self, user_id: str, cat_id: int) -> Optional[Dict[str, Any]]:
        return next(({**c, "user_id": user_id} for c in self._subjects(user_id) if c["id"] == cat_id), None)

    def cat_names(self, user_id: str) -> List[str]:
        seen: List[str] = []
        for c in self.list_cats(user_id):
            for name in [c["name"], *c["aliases"]]:
                if name and name not in seen:
                    seen.append(name)
        return seen

    def resolve_cat(self, user_id: str, mentions: List[str]) -> List[Dict[str, Any]]:
        forms = set(mention_candidates(mentions))
        if not forms:
            return []
        return [{"id": c["id"], "name": c["name"], "aliases": c["aliases"], "photo_url": c.get("photo_url")}
                for c in sorted(self.list_cats(user_id), key=lambda c: c["id"]) if forms & set(aliases_norm_for(c["name"], c["aliases"]))]

    async def sitter_passports(self, user_id: str, owner_tg: int) -> Dict[str, Any]:
        raise CatsUnavailable("served_by_the_cat_app")        # its own tables answer the sitter after the switch

    async def finish_expired_courses(self, owner_tg: int) -> int:
        return 0                                              # the app's courses are closed by their keys (core/cat_reminders)

    def wants_health(self, text: str, cat_names: List[str]) -> bool:
        return cat_health_chat.wants_health(text, cat_names)

    def health_prompt(self, health: bool) -> str:
        return cat_health_chat.prompt_block(health)

    def validate_health(self, raw: Dict[str, Any], today: date, text: str) -> Any:
        return cat_health_chat.validate(raw, today, text)

    # ── what Memory, the feed and the export ask ────────────────────────────
    def summary(self, user_id: str) -> Dict[str, Any]:
        if user_id != self._owner:
            return {"cats": [], "due": []}
        data = self._call("GET", "/summary")
        names = {c["id"]: c["name"] for c in data["cats"]}
        return {"cats": data["cats"], "due": [{**d, "cat": names.get(d["cat_id"], "")} for d in data["due"]]}

    def facts(self, user_id: str, cat_id: Optional[int] = None) -> List[Dict[str, Any]]:
        if user_id != self._owner:
            return []
        return self._call("GET", "/facts", params={"cat_id": cat_id} if cat_id is not None else None)["facts"]

    def writes(self, user_id: str, before_id: Optional[int], limit: int) -> Dict[str, Any]:
        if user_id != self._owner:
            return {"writes": [], "next": None}
        params = {"limit": limit, **({"before_id": before_id} if before_id else {})}
        return self._call("GET", "/writes", params=params)

    def undo_write(self, user_id: str, write_id: int) -> str:
        if user_id != self._owner:
            return "not_found"
        return self._call("POST", "/writes/%d/undo" % write_id)["status"]

    # ── supplies (#677): born in the cat app, shown among the purchases of Nexus ────
    def owns_supplies(self, user_id: str) -> bool:
        return user_id == self._owner

    def supplies_to_buy(self, user_id: str) -> List[Dict[str, Any]]:
        return self._call("GET", "/supplies/to-buy")["items"] if user_id == self._owner else []

    def supply_bought(self, user_id: str, supply_id: int) -> Optional[int]:
        """The id for `undo_write`; None: it was ticked off already."""
        if user_id != self._owner:
            raise CatsUnavailable("not_the_owner")
        return self._call("POST", "/supplies/%d/bought" % supply_id).get("write_id")

    def export(self, user_id: str) -> Optional[Dict[str, Any]]:
        return self._call("GET", "/export") if user_id == self._owner else None

    # ── writes ──────────────────────────────────────────────────────────────
    async def add_fact(self, user_id: str, *, text: str, cat_id: Optional[int], fact_type: str, block: str) -> Dict[str, Any]:
        if user_id != self._owner:
            raise CatsUnavailable("not_the_owner")
        name = (self.get_cat(user_id, cat_id) or {}).get("name", "") if cat_id is not None else ""
        body = {"text": text, "cat_id": cat_id, "type": fact_type, "block": block}
        vector = await asyncio.to_thread(_vector, text, name)
        if vector:
            body["embedding"] = vector
        return self._call("POST", "/facts", body=body)

    async def store_health(self, owner_tg: int, user_id: str, cat: Dict[str, Any], item: Any, today: date) -> Dict[str, Any]:
        """The same answer as cat_health_chat.store: the same message again writes nothing twice."""
        cid, name = int(cat["id"]), html.escape(cat["name"])
        if item.type == "weight":
            row = self._call("POST", "/weights", body={"cat_id": cid, "weighed_on": today.isoformat(), "grams": item.grams})
            return {"type": "weight", "cat_id": cid, "cat": cat["name"], "id": row["id"], "duplicate": False, "task_linked": False,
                    "summary_html": f"⚖️ {name}: {cat_health_chat._kg(item.grams)} кг"}
        held = self._call("GET", "/health", params={"cat_id": cid})
        if item.type == "visit":
            status = "done" if item.on < today else "planned"
            same = [v for v in held["visits"] if v["visit_on"] == item.on.isoformat() and v["kind"] == item.kind
                    and v["title"].lower() == item.title.lower() and v["status"] != "cancelled"]
            row = same[0] if same else self._call("POST", "/visits", body={
                "cat_id": cid, "title": item.title, "visit_on": item.on.isoformat(), "kind": item.kind,
                "next_due": item.next_due.isoformat() if item.next_due else None, "status": status})
            linked = status == "planned"                      # the app asks Nexus for the reminder itself
            icon = "💉" if item.kind == "vaccine" else "🩺"
            tail = ", напомню накануне в 09:00" if linked else ""
            return {"type": "visit", "cat_id": cid, "cat": cat["name"], "id": row["id"], "duplicate": bool(same), "task_linked": linked,
                    "summary_html": f"{icon} {name}: {html.escape(item.title)} {item.on:%d.%m.%Y}{tail}" + (" (уже записано)" if same else "")}
        same = [m for m in held["courses"] if m["status"] == "active" and m["name"].lower() == item.title.lower() and m["starts_on"] == item.on.isoformat()]
        row = same[0] if same else self._call("POST", "/courses", body={
            "cat_id": cid, "name": item.title, "starts_on": item.on.isoformat(), "days": item.days, "dose": item.dose, "times_per_day": item.times})
        span = f" на {item.days} дн." if item.days else ""
        return {"type": "med", "cat_id": cid, "cat": cat["name"], "id": row["id"], "duplicate": bool(same), "task_linked": True,
                "summary_html": f"💊 {name}: {html.escape(item.title)} с {item.on:%d.%m}{span}, напоминаю каждый день в 09:00" + (" (уже записано)" if same else "")}
