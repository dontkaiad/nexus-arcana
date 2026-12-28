"""The executor over the module API of the standalone Atelier (/api/module/v1).

Its tokens act for one owner on the Atelier side, so it serves one `user_id` (ATELIER_API_OWNER_USER_ID): for anyone else
the Atelier is empty and closed for writes. Short timeouts, no retries: a repeated write could make a second record.
Nothing of a request or an answer is logged, only the path, the status and the exception type.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from datetime import date, datetime, timedelta, timezone
from typing import IO, Any, Dict, List, Optional, Tuple

import httpx

from core import module_shelf
from core.atelier import map_piece
from core.atelier.appearance import section_for
from core.atelier.port import CARD_CHANGED, CARD_MOVED, AtelierGateway, AtelierRejected, AtelierUnavailable, CardError
from core.atelier.vocab import PROFILE_LABELS

logger = logging.getLogger("atelier.api")

PREFIX = "/api/module/v1"
READ_TIMEOUT, WRITE_TIMEOUT, FILE_TIMEOUT, EXPORT_TIMEOUT = 3.0, 8.0, 30.0, 60.0
PHOTO_TIMEOUT = 120.0                  # it reads the file from the storage first, with retries
BOARD_TIMEOUT = 8.0                    # it asks for the weather on the way
_LOW = ("out", "running_low")          # time to buy again


def _steps(steps: Any, name: str) -> List[Dict[str, Any]]:
    """A card keeps steps as strings; the write route takes {text, item_id?}, 1–40 of them, each up to 300 characters."""
    out: List[Dict[str, Any]] = []
    for step in steps or []:
        raw = step if isinstance(step, dict) else {"text": step}
        words = " ".join(str(raw.get("text") or "").split())[:300]
        if words:
            out.append({"text": words, **({"item_id": raw["item_id"]} if raw.get("item_id") else {})})
    return out[:40] or [{"text": name[:300]}]          # it refuses a routine without steps: the name is the one step


class ApiAtelier(AtelierGateway):
    def __init__(self, url: str, read_token: str, write_token: str, owner_user_id: str,
                 transport: Optional[httpx.BaseTransport] = None, public_url: str = ""):
        self.url = (url or "").rstrip("/")
        self.page = (public_url or self.url).rstrip("/") + "/"      # the link a person opens; `url` may be inside docker
        self.read_token, self.write_token = read_token, write_token
        self.owner = owner_user_id
        self.transport = transport
        self._maps: Dict[str, Dict[str, Any]] = {}

    # ── the wire ────────────────────────────────────────────────────────────
    def _request(self, method: str, path: str, *, write: bool = False, timeout: Optional[float] = None, **kwargs) -> Any:
        token = self.write_token if write else self.read_token
        if not (self.url and token and self.owner):
            raise AtelierUnavailable("the Atelier API is not configured")
        try:
            with httpx.Client(base_url=self.url, transport=self.transport,
                              timeout=timeout or (WRITE_TIMEOUT if write else READ_TIMEOUT)) as client:
                response = client.request(method, PREFIX + path, headers={"Authorization": f"Bearer {token}"}, **kwargs)
        except (httpx.ConnectError, httpx.ConnectTimeout) as e:
            logger.warning("atelier %s: %s", path, type(e).__name__)
            raise AtelierUnavailable() from None
        except httpx.HTTPError as e:
            logger.warning("atelier %s: %s", path, type(e).__name__)
            raise AtelierUnavailable(sent=write) from None
        code = response.status_code
        if code < 300:
            try:
                return response.json()
            except ValueError:
                raise AtelierUnavailable(sent=write) from None
        logger.warning("atelier %s: HTTP %s", path, code)
        if not write:                     # a read that was refused (wrong address, no owner, a redirect) saw nothing either
            raise AtelierUnavailable()
        if code >= 500:
            raise AtelierUnavailable(sent=write)
        if code in (401, 403, 429):
            raise AtelierUnavailable()
        try:
            detail = response.json()["detail"]["code"]
        except (ValueError, KeyError, TypeError):
            detail = str(code)
        raise AtelierRejected(detail)

    def _mine(self, user_id: str) -> bool:
        if not self.owner:                # a forgotten setting must not look like an empty wardrobe
            logger.warning("atelier: ATELIER_API_OWNER_USER_ID is not set")
            raise AtelierUnavailable("the Atelier API is not configured")
        return bool(user_id) and user_id == self.owner

    def _must_be_mine(self, user_id: str) -> None:
        if not self._mine(user_id):
            raise AtelierRejected("not_the_owner")

    # ── read ────────────────────────────────────────────────────────────────
    def find_things(self, user_id: str) -> List[Dict[str, Any]]:
        return self._request("POST", "/things", json={})["items"] if self._mine(user_id) else []

    def owned(self, user_id: str) -> Dict[str, Any]:
        return self._shelf(user_id, "atelier_owned.json", lambda i: i["state"] == "owned")

    def to_buy(self, user_id: str) -> Dict[str, Any]:
        shelf = self._shelf(user_id, "atelier_to_buy.json", lambda i: (i["state"] == "owned" and i.get("availability") in _LOW)
                            or (i["state"] == "wishlist" and i.get("priority") == 1))
        # the screen folds a long shelf: what is gone goes first, what only runs out goes last
        return {**shelf, "items": sorted(shelf["items"], key=lambda i: (i["availability"] != "out", i["state"] == "owned"))}

    def _shelf(self, user_id: str, kept_in: str, wanted) -> Dict[str, Any]:
        """The things that `wanted` picks; from a silent Atelier the last ones, with `available: False`."""
        def read():
            return [{k: i.get(k) for k in ("id", "name", "brand", "type", "state", "availability")}
                    for i in self.find_things(user_id) if wanted(i)]
        return module_shelf.shelf(kept_in, user_id, self.page, read, AtelierUnavailable, keep=self._mine(user_id))

    def bought(self, user_id: str, item_id: int, *, wish: bool, today: date) -> int:
        self._must_be_mine(user_id)
        if wish:
            path, body = "/wardrobe/write/item/bought", {"item_id": item_id, "purchased_on": today.isoformat()}
        else:                             # a new pack of what she has is opened today
            path, body = "/wardrobe/write/item/edit", {"item_id": item_id, "availability": "in_stock", "opened_on": today.isoformat()}
        return self._request("POST", path, write=True, json=body)["undo_id"]

    def similar(self, user_id: str, item: Dict[str, Any]) -> List[Dict[str, Any]]:
        if not self._mine(user_id):
            return []
        body = {k: item.get(k) for k in ("name", "type", "color")}
        return self._request("POST", "/similar", json=body)["similar"]

    def board(self, user_id: str, day: date) -> Dict[str, Any]:
        empty = {"generated_at": None, "url": self.page, "look": None, "attention": []}
        try:
            if not self._mine(user_id):
                return {"available": True, **empty}
            res = self._request("GET", "/board", timeout=BOARD_TIMEOUT)
        except AtelierUnavailable:
            last = self._stored("atelier_board.json") or {}
            if last.get("user_id") != user_id:
                return {"available": False, **empty}
            look = last["look"]                         # a look of another day is not what to wear now
            return {"available": False, "generated_at": last["generated_at"], "url": self.page, "attention": last["attention"],
                    "look": look if look and look.get("day") == day.isoformat() else None}
        return self._board(user_id, res)

    def board_act(self, user_id: str, body: Dict[str, Any]) -> Dict[str, Any]:
        self._must_be_mine(user_id)
        return self._board(user_id, self._request("POST", "/board/act", write=True, json=body))

    def _board(self, user_id: str, res: Dict[str, Any]) -> Dict[str, Any]:
        """What Nexus shows of the answer, kept for the time the Atelier is silent. The list of things stays there."""
        kept = {"generated_at": datetime.now(timezone.utc).isoformat(), "look": res["look"], "attention": res["attention"]}
        self._store("atelier_board.json", {"user_id": user_id, **kept})
        return {"available": True, "url": self.page, **kept}

    def summary(self, user_id: str) -> Dict[str, Any]:
        self._must_be_mine(user_id)
        return self._request("GET", "/summary")

    def search_appearance(self, user_id: str, query: Optional[str], limit: int = 50) -> List[Dict[str, Any]]:
        if not self._mine(user_id):
            return []
        return self._request("POST", "/appearance/search", json={"query": query, "limit": max(1, min(limit, 50))})["facts"]

    def today(self, user_id: str, day: date) -> Dict[str, Any]:
        url = self.page
        try:
            if not self._mine(user_id):
                return {"available": True, "generated_at": None, "url": url, "items": []}
            res = self._request("POST", "/today", json={"day": day.isoformat()})
        except AtelierUnavailable:
            last = self._stored("atelier_today.json") or {}
            same = last.get("day") == day.isoformat() and last.get("user_id") == user_id
            return {"available": False, "url": url, "items": last["items"] if same else [],
                    "generated_at": last["generated_at"] if same else None}
        kept = {"user_id": user_id, "day": day.isoformat(), "items": res["items"], "generated_at": res["generated_at"]}
        self._store("atelier_today.json", kept)
        return {"available": True, "generated_at": res["generated_at"], "url": url, "items": res["items"]}

    def plan(self, user_id: str, start: date, days: int) -> Dict[str, Any]:
        try:
            if not self._mine(user_id):
                return {"available": True, "generated_at": None, "url": self.page, "days": []}
            res = self._request("POST", "/plan", json={"start": start.isoformat(), "days": days})
        except AtelierUnavailable:
            last = self._stored("atelier_plan.json") or {}
            asked = {(start + timedelta(days=n)).isoformat() for n in range(days)}
            kept = [d for d in last.get("days", []) if d["day"] in asked] if last.get("user_id") == user_id else []
            return {"available": False, "url": self.page, "days": kept, "generated_at": last["generated_at"] if kept else None}
        kept = {"user_id": user_id, "days": res["days"], "generated_at": res["generated_at"]}
        self._store("atelier_plan.json", kept)
        return {"available": True, "url": self.page, "days": res["days"], "generated_at": res["generated_at"]}

    def today_act(self, user_id: str, *, item_id: str, step_id: str, action: str, day: date, key: str,
                  today: date) -> Dict[str, Any]:
        self._must_be_mine(user_id)
        return self._request("POST", "/today/act", write=True, json={
            "item_id": item_id, "step_id": step_id, "action": action, "day": day.isoformat(), "key": key})

    def map(self, user_id: str) -> Dict[str, Any]:
        empty = {"module": "atelier", "version": "1", "available": False, "generated_at": None,
                 "lives": map_piece.LIVES, "not_here": map_piece.NOT_HERE, "shelves": [], "look": [], "add": []}
        try:
            if not self._mine(user_id):
                return empty
            piece = {**self._request("GET", "/map"), "available": True}
        except AtelierUnavailable:
            return {**(self._maps.get(user_id) or self._stored("atelier_map.json") or empty), "available": False}
        self._maps[user_id] = piece
        self._store("atelier_map.json", piece)
        return piece

    # the last answers survive a restart: the map (names and counts), the care of one day and the board, in the data volume
    def _store(self, name: str, value: Dict[str, Any]) -> None:
        module_shelf.store(name, value)

    def _stored(self, name: str) -> Optional[Dict[str, Any]]:
        return module_shelf.stored(name)

    def export_extra(self, user_id: str) -> Optional[Dict[str, Any]]:
        if not self._mine(user_id):
            return None
        return self._request("GET", "/export", timeout=EXPORT_TIMEOUT)

    def export_photo(self, user_id: str, photo_id: str, sink: IO[bytes]) -> str:
        """The original of one photo of the export into `sink` → its content type. AtelierRejected with the module's code
        when there is no such file, AtelierUnavailable when it did not answer or the bytes do not match its hash."""
        self._must_be_mine(user_id)
        if not (self.url and self.read_token):
            raise AtelierUnavailable("the Atelier API is not configured")
        sink.seek(0)
        sink.truncate()
        digest = hashlib.sha256()
        try:
            with httpx.Client(base_url=self.url, transport=self.transport, timeout=PHOTO_TIMEOUT) as client:
                with client.stream("POST", PREFIX + "/export/photo", json={"id": photo_id},
                                   headers={"Authorization": f"Bearer {self.read_token}"}) as r:
                    if r.status_code != 200:
                        r.read()
                        logger.warning("atelier /export/photo: HTTP %s", r.status_code)
                        try:
                            detail = r.json()["detail"]
                            code = str(detail.get("message") or detail["code"])
                        except (ValueError, KeyError, TypeError, AttributeError):
                            code = f"status_{r.status_code}"
                        raise AtelierRejected(code)
                    for chunk in r.iter_bytes():
                        digest.update(chunk)
                        sink.write(chunk)
                    if digest.hexdigest() != r.headers.get("x-photo-sha256"):
                        raise AtelierRejected("hash_mismatch")
                    return r.headers.get("content-type") or "application/octet-stream"
        except httpx.HTTPError as e:
            logger.warning("atelier /export/photo: %s", type(e).__name__)
            raise AtelierUnavailable() from None

    # ── write ───────────────────────────────────────────────────────────────
    def add_appearance_fact(self, user_id: str, section: str, fact: str) -> Dict[str, str]:
        self._must_be_mine(user_id)
        res = self._request("POST", "/appearance/fact", write=True,
                            json={"section": section, "fact": " ".join(fact.split()), "trust": "stated"})
        return {"section": res["section"], "label": res["label"]}

    def write_profile(self, user_id: str, section: str, *, add: Optional[List[str]] = None,
                      remove: Optional[List[str]] = None) -> None:
        self._must_be_mine(user_id)
        body = {"section": section, **({"add": add} if add else {}), **({"remove": remove} if remove else {})}
        self._request("POST", "/wardrobe/write/profile", write=True, json=body)

    async def create_from_photo(self, user_id: str, values: Dict[str, Any], content: bytes) -> Tuple[Dict[str, Any], bool]:
        self._must_be_mine(user_id)
        fields = {k: values[k] for k in ("type", "name", "brand", "color", "material", "seasons", "state")
                  if values.get(k) is not None}
        res = await asyncio.to_thread(
            self._request, "POST", "/items/photo", write=True, timeout=FILE_TIMEOUT,
            data={"fields": json.dumps(fields, ensure_ascii=False)}, files={"file": ("item.jpg", content, "image/jpeg")})
        return res["item"], res["photo_stored"]

    def add_care(self, user_id: str, name: str, *, have: bool, note: str = "", price: Optional[float] = None,
                 priority: Optional[int] = None, expires_on: str = "") -> int:
        self._must_be_mine(user_id)
        body: Dict[str, Any] = {"name": name, "type": "care"}
        if have:
            path, more = "/wardrobe/write/item", {"notes": note[:4000], "expires_on": expires_on}
        else:
            path, more = "/wardrobe/write/wishlist", {"why_this": note[:2000], "price": price, "priority": priority}
        body.update({k: v for k, v in more.items() if v})
        return self._request("POST", path, write=True, json=body)["undo_id"]

    def writes(self, user_id: str, before_id: Optional[int], limit: int) -> Dict[str, Any]:
        if not self._mine(user_id):
            return {"writes": [], "next": None}
        body = {"limit": limit, **({"before_id": before_id} if before_id else {})}
        res = self._request("POST", "/wardrobe/writes", json=body)
        return {"writes": res["writes"], "next": res["next"]}

    def undo_write(self, user_id: str, write_id: int) -> Dict[str, Any]:
        if not self._mine(user_id):
            return {"outcome": "not_found"}
        try:
            res = self._request("POST", "/wardrobe/write/undo", write=True, json={"undo_id": write_id})
        except AtelierRejected as e:
            if e.code in ("changed", "expired", "not_found"):
                return {"outcome": e.code}
            raise
        return {"outcome": res["status"], "ref_id": res.get("id")}

    def handover(self, conn, user_id: str, kind: str, final: str, data: Dict[str, Any]) -> Dict[str, Any]:
        """Through the wardrobe write routes: they return the `undo_id` the card's «Отменить» needs."""
        self._must_be_mine(user_id)
        one_line = " ".join(final.split())
        if kind == "appearance":
            path, body = "/wardrobe/write/profile", {"section": section_for(final), "add": [one_line]}
        elif kind == "item":
            path, body = "/wardrobe/write/item", {"name": data["name"][:200], "type": "care", "care_notes": one_line[:2000]}
        else:
            path, body = "/wardrobe/write/routine", {"name": data["name"][:200], "notes": one_line[:4000],
                                                     "steps": _steps(data.get("steps"), data["name"])}
        if data.get("card"):          # accepted again after a lost answer: the Atelier writes it once
            body["once"] = f"card:{data['card']}"
        return {"remote": self._request("POST", path, write=True, json=body)["undo_id"]}

    def revert_handover(self, conn, user_id: str, state: Dict[str, Any]) -> None:
        """A card accepted before the move has no `remote`: its records live in the Atelier now and the old tables are
        never written again, so that undo is closed."""
        if not state:                     # the card never went to the Atelier (merge, split, drop, …)
            return
        if "remote" not in state:
            raise CardError(CARD_MOVED)
        outcome = self.undo_write(user_id, state["remote"])["outcome"]
        if outcome not in ("undone", "already_undone", "gone"):
            raise CardError(CARD_CHANGED)
