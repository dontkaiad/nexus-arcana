"""A fake of the Atelier's module API (heylark-atelier docs/API.md) for tests: it checks the token and the body shape the
real one checks, and keeps its data through the same code the local executor uses."""
from __future__ import annotations

import asyncio
import json
from datetime import date

import httpx

from core import obraz_write
from core.atelier import AtelierRejected
from core.atelier.local import LocalAtelier
from core.repos import pg_obraz_repo as repo

OWNER = "test-atelier-owner"
READ, WRITE = "r" * 32, "w" * 32
BODIES = {                                       # route → the keys it accepts (the real one refuses any other: 422)
    "/things": set(), "/similar": {"name", "type", "color"}, "/appearance/search": {"query", "limit"},
    "/appearance/fact": {"section", "fact", "trust"}, "/wardrobe/write/profile": {"section", "text", "add", "remove", "once"},
    "/wardrobe/write/item": {"name", "type", "care_notes", "once"}, "/wardrobe/write/routine": {"name", "steps", "notes", "once"},
    "/wardrobe/write/undo": {"undo_id"}, "/today": {"day"}, "/today/act": {"item_id", "step_id", "action", "day", "key"},
}
READS = {"/things", "/similar", "/appearance/search", "/summary", "/map", "/export", "/today"}


class FakeAtelier:
    def __init__(self):
        self.calls, self.down = [], None
        self.once = {}                          # key → the answer of the write made under it
        self.local = LocalAtelier()
        self.transport = httpx.MockTransport(self.handle)

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix("/api/module/v1")
        self.calls.append(path)
        if self.down == "refused":
            raise httpx.ConnectError("refused", request=request)
        if self.down == "slow":
            raise httpx.ReadTimeout("slow", request=request)
        if self.down and self.down != "lost":
            return httpx.Response(int(self.down), json={"detail": {"code": "unavailable"}})
        if request.headers.get("authorization") != f"Bearer {READ if path in READS else WRITE}":
            return httpx.Response(401, json={"detail": {"code": "unauthorized"}})
        if path == "/items/photo":
            return self.photo(request)
        body = json.loads(request.content or b"{}")
        if path in BODIES and set(body) - BODIES[path]:
            return httpx.Response(422, json={"detail": {"code": "extra_fields"}})
        key = body.pop("once", None)
        answer = self.once[key] if key in self.once else self.route(path, body)
        if key:
            self.once[key] = answer
        if self.down == "lost":                 # the write is made, its answer never arrives
            raise httpx.ReadTimeout("lost", request=request)
        return answer

    def route(self, path: str, body: dict) -> httpx.Response:
        ok = lambda value: httpx.Response(200, content=json.dumps(value, default=str))        # noqa: E731
        if path == "/today":
            return ok(self.local.today(OWNER, date.fromisoformat(body["day"])))
        if path == "/today/act":
            try:
                return ok(self.local.today_act(OWNER, item_id=body["item_id"], step_id=body["step_id"], action=body["action"],
                                               day=date.fromisoformat(body["day"]), key=body["key"], today=date.today()))
            except AtelierRejected as e:
                return httpx.Response(404 if e.code == "not_found" else 422, json={"detail": {"code": e.code}})
        if path == "/things":
            return ok({"items": self.local.find_things(OWNER)})
        if path == "/similar":
            return ok({"similar": [{k: s[k] for k in ("id", "name", "state")} for s in self.local.similar(OWNER, body)]})
        if path == "/summary":
            data = self.local.summary(OWNER)
            card = self.local.card(OWNER)
            data["counts"].update(total=card["total"], archived=card["archived"])
            return ok(data)
        if path == "/appearance/search":
            return ok({"facts": self.local.search_appearance(OWNER, body.get("query"), body["limit"])})
        if path == "/map":
            return ok(self.local.map(OWNER))
        if path == "/export":
            return ok({"module": "atelier", "tables": {"obraz_items": repo.list_items(OWNER)}})
        if path == "/appearance/fact":
            return ok(self.local.add_appearance_fact(OWNER, body["section"], body["fact"]))
        if path == "/wardrobe/write/undo":
            res = obraz_write.undo(OWNER, body["undo_id"])
            status = {"not_found": 404, "expired": 410, "changed": 409}.get(res["outcome"])
            if status:
                return httpx.Response(status, json={"detail": {"code": res["outcome"]}})
            return ok({"status": res["outcome"], "id": res.get("ref_id")})
        if path == "/wardrobe/write/profile":
            return ok(obraz_write.change_profile(OWNER, body["section"], add=body.get("add"), remove=body.get("remove")))
        if path == "/wardrobe/write/item":
            return ok(obraz_write.add_item(OWNER, **body))
        if path == "/wardrobe/write/routine":
            steps = body.get("steps") or []
            if not 1 <= len(steps) <= 40 or any(not isinstance(s, dict) or set(s) - {"text", "item_id"} or not s.get("text")
                                                for s in steps):
                return httpx.Response(422, json={"detail": {"code": "bad_steps"}})
            return ok(obraz_write.add_routine(OWNER, **body))
        return httpx.Response(404, json={"detail": {"code": "not_found"}})

    def photo(self, request: httpx.Request) -> httpx.Response:
        """The real one stores the picture itself: so does the fake, through the local executor's code."""
        raw = request.read()

        def part(name: bytes) -> bytes:
            start = raw.index(b"\r\n\r\n", raw.index(b'name="' + name + b'"')) + 4
            return raw[start:raw.index(b"\r\n--", start)]

        values = {**json.loads(part(b"fields")), "trust": "ai_generated"}
        # the request comes from a worker thread (ApiAtelier uses asyncio.to_thread): there is no running loop here
        item, stored = asyncio.run(self.local.create_from_photo(OWNER, values, part(b"file")))
        return httpx.Response(201, json={"item": {"id": item["id"], "name": item["name"]}, "photo_stored": stored, "similar": []})
