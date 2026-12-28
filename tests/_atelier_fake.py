"""A fake of the Atelier's module API (heylark-atelier docs/API.md) for tests: it checks the token and the body shape the
real one checks, and keeps a small wardrobe in memory. It does not repeat the Atelier's own rules: those are tested there."""
from __future__ import annotations

import hashlib
import json
from datetime import date, timedelta

import httpx

from core.atelier import care_day, map_piece

OWNER = "test-atelier-owner"
READ, WRITE = "r" * 32, "w" * 32
BODIES = {                                       # route → the keys it accepts (the real one refuses any other: 422)
    "/things": set(), "/similar": {"name", "type", "color"}, "/appearance/search": {"query", "limit"},
    "/appearance/fact": {"section", "fact", "trust"}, "/wardrobe/write/profile": {"section", "text", "add", "remove", "once"},
    "/wardrobe/write/item": {"name", "type", "care_notes", "notes", "expires_on", "once"},
    "/wardrobe/write/wishlist": {"name", "type", "why_this", "price", "priority"}, "/wardrobe/write/routine": {"name", "steps", "notes", "once"},
    "/wardrobe/write/undo": {"undo_id"}, "/wardrobe/write/item/bought": {"item_id", "purchased_on"},
    "/wardrobe/write/item/edit": {"item_id", "availability", "opened_on"}, "/today": {"day"}, "/plan": {"start", "days"}, "/today/act": {"item_id", "step_id", "action", "day", "key"},
    "/board/act": {"action", "item_id", "scenario", "key", "look_id", "shown"},
    "/export/photo": {"id"}, "/wardrobe/writes": {"before_id", "limit", "also_ids"},
}
READS = {"/things", "/similar", "/appearance/search", "/summary", "/map", "/export", "/export/photo", "/today", "/plan", "/board", "/wardrobe/writes"}
LABELS = {"color_type": "Цветотип", "figure": "Фигура", "wear_rules": "Правила ношения", "palette": "Палитра"}


def _ok(value, status: int = 200) -> httpx.Response:
    return httpx.Response(status, content=json.dumps(value, default=str))


def _no(status: int, code: str) -> httpx.Response:
    return httpx.Response(status, json={"detail": {"code": code}})


class FakeAtelier:
    def __init__(self):
        self.calls, self.down = [], None
        self.once = {}                          # key → the answer of the write made under it
        self.items, self.routines, self.profile = [], [], {}
        self.writes = {}                        # undo id → how to take the write back
        self.marks = set()                      # (day, item id, step id)
        self.feed, self.refuses = [], {}        # journal rows of assistants, and undo id → refusal code
        self.keeps_photos = True
        self.day = care_day.care_date(care_day.local_now(3)).isoformat()      # whose look the board gives
        self.photos, self.photo_files = [], {}     # what the export lists, and the bytes behind an id
        self.transport = httpx.MockTransport(self.handle)

    # ── what a test puts in and looks at ────────────────────────────────────
    def add_thing(self, name: str, **over) -> dict:
        row = {"id": len(self.items) + 1, "name": name, "brand": None, "type": "clothing", "color": None, "material": None,
               "areas": [], "state": "owned", "availability": None, "priority": None, **over}
        self.items.append(row)
        return row

    def add_routine(self, name: str, steps, part: str = "morning") -> int:
        self.routines.append({"id": len(self.routines) + 1, "name": name, "part": part, "steps": list(steps)})
        return self.routines[-1]["id"]

    def lines(self, section: str = "figure") -> list:
        return list(self.profile.get(section, []))

    def _record(self, undo) -> int:
        number = len(self.writes) + 1
        self.writes[number] = undo
        return number

    # ── the wire ────────────────────────────────────────────────────────────
    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix("/api/module/v1")
        self.calls.append(path)
        if self.down == "refused":
            raise httpx.ConnectError("refused", request=request)
        if self.down == "slow":
            raise httpx.ReadTimeout("slow", request=request)
        if self.down and self.down != "lost":
            return _no(int(self.down), "unavailable")
        if request.headers.get("authorization") != f"Bearer {READ if path in READS else WRITE}":
            return _no(401, "unauthorized")
        if path == "/items/photo":
            return self.photo(request)
        body = json.loads(request.content or b"{}")
        if path in BODIES and set(body) - BODIES[path]:
            return _no(422, "extra_fields")
        key = body.pop("once", None)
        answer = self.once[key] if key in self.once else self.route(path, body)
        if key:
            self.once[key] = answer
        if self.down == "lost":                 # the write is made, its answer never arrives
            raise httpx.ReadTimeout("lost", request=request)
        return answer

    def route(self, path: str, body: dict) -> httpx.Response:
        if path == "/wardrobe/writes":
            rows = sorted((r for r in self.feed if r["id"] < body.get("before_id", 2 ** 62)), key=lambda r: -r["id"])
            page = rows[:body["limit"]]
            return _ok({"writes": page, "next": page[-1]["id"] if len(rows) > len(page) else None})
        if path == "/things":
            return _ok({"items": self.items})
        if path == "/similar":
            words = str(body.get("name") or "").lower()
            return _ok({"similar": [{k: i[k] for k in ("id", "name", "state")} for i in self.items if i["name"].lower() == words]})
        if path == "/summary":
            return _ok({"domain": "atelier", "version": "1", "counts": {"total": len(self.items), "archived": 0},
                        "lines": [f"Вещей: {len(self.items)}."] + [f"{LABELS[s]}: {'; '.join(v)}" for s, v in self.profile.items() if v]})
        if path == "/appearance/search":
            facts = [{"section": s, "label": LABELS[s], "kind": "entry", "text": t, "trust": "stated"}
                     for s, v in self.profile.items() for t in v]
            return _ok({"facts": facts[:body["limit"]]})
        if path == "/map":
            return _ok({"module": "atelier", "version": "1", "available": True, "generated_at": "2026-01-01T00:00:00+00:00",
                        "lives": map_piece.LIVES, "not_here": map_piece.NOT_HERE,
                        "look": [{"code": c, "title": t} for c, t in map_piece.LOOK],
                        "add": [{"code": c, "title": t} for c, t in map_piece.ADD],
                        "shelves": [{"code": "owned", "title": "вещи", "count": len(self.items)}]})
        if path == "/board":
            return _ok(self.board())
        if path == "/board/act":
            if body["action"] == "wear" and body.get("look_id") != 1:
                return _no(409, "changed")
            if body["action"] == "bought":
                next(i for i in self.items if i["id"] == body["item_id"])["availability"] = "in_stock"
            return _ok(self.board())
        if path == "/export":
            return _ok({"module": "atelier", "tables": {"obraz_items": self.items}, "photos": self.photos})
        if path == "/export/photo":
            content = self.photo_files.get(body["id"])
            if content is None:
                return httpx.Response(404, json={"detail": {"code": "photo_missing", "message": "status_404"}})
            return httpx.Response(200, content=content, headers={"content-type": "image/png",
                                                                 "x-photo-sha256": hashlib.sha256(content).hexdigest()})
        if path == "/today":
            return _ok(self.today(body["day"]))
        if path == "/plan":
            days = [(date.fromisoformat(body["start"]) + timedelta(days=n)).isoformat() for n in range(body["days"])]
            return _ok({"generated_at": "2026-01-01T00:00:00+00:00", "days": [{"day": d, "items": self.today(d)["items"]} for d in days]})
        if path == "/today/act":
            return self.act(body)
        if path == "/appearance/fact":
            self._add_lines(body["section"], [body["fact"]])
            return _ok({"section": body["section"], "label": LABELS[body["section"]]})
        if path == "/wardrobe/write/profile":
            added = self._add_lines(body["section"], body.get("add") or [])
            for line in body.get("remove") or []:
                self.profile.get(body["section"], []).remove(line)
            return _ok({"undo_id": self._record(lambda: self._drop_lines(body["section"], added))})
        if path == "/wardrobe/write/item":
            row = self.add_thing(body["name"], type=body.get("type") or "care")
            return _ok({"id": row["id"], "undo_id": self._record(lambda: self.items.remove(row))})
        if path == "/wardrobe/write/wishlist":
            row = self.add_thing(body["name"], type=body["type"], state="wishlist", priority=body.get("priority"),
                                 why_this=body.get("why_this"), price=body.get("price"))
            return _ok({"id": row["id"], "undo_id": self._record(lambda: self.items.remove(row)), "similar": []})
        if path in ("/wardrobe/write/item/bought", "/wardrobe/write/item/edit"):
            row = next(i for i in self.items if i["id"] == body["item_id"])
            before = dict(row)
            if path.endswith("bought") and row["state"] != "wishlist":
                return _no(409, "not_wishlist")
            row.update({"state": "owned"} if path.endswith("bought") else {"availability": body["availability"]})
            return _ok({"id": row["id"], "undo_id": self._record(lambda: row.update(before))})
        if path == "/wardrobe/write/routine":
            steps = body.get("steps") or []
            if not steps or any(not s.get("text") for s in steps):
                return _no(422, "bad_steps")
            number = self.add_routine(body["name"], [s["text"] for s in steps])
            row = self.routines[-1]
            return _ok({"id": number, "undo_id": self._record(lambda: self.routines.remove(row))})
        if path == "/wardrobe/write/undo":
            number = body["undo_id"]
            if number in self.refuses:
                return _no(409, self.refuses[number])
            if number not in self.writes:
                return _no(404, "not_found")
            take_back, self.writes[number] = self.writes[number], None
            if take_back is None:
                return _ok({"status": "already_undone", "id": None})
            take_back()
            return _ok({"status": "undone", "id": None})
        return _no(404, "not_found")

    def board(self) -> dict:
        low = [i for i in self.items if i["availability"] == "running_low"]
        return {"version": "1", "look": {"day": self.day, "look": {"id": 1, "title": "Город"}, "lines": []}, "total": len(self.items),
                "attention": [{"id": i["id"], "name": i["name"], "act": "bought"} for i in low],
                "items": [{"id": i["id"], "name": i["name"]} for i in self.items]}

    def _add_lines(self, section: str, lines: list) -> list:
        kept = self.profile.setdefault(section, [])
        added = [line for line in lines if line not in kept]
        kept.extend(added)
        return added

    def _drop_lines(self, section: str, lines: list) -> None:
        for line in lines:
            if line in self.profile.get(section, []):
                self.profile[section].remove(line)

    def today(self, day: str) -> dict:
        items = []
        for r in self.routines:
            ident = f"routine-{r['id']}"
            items.append({"id": ident, "kind": "steps", "title": r["name"], "part": r["part"], "time": None,
                          "steps": [{"id": str(n), "title": t, "done": (day, ident, str(n)) in self.marks, "situational": False}
                                    for n, t in enumerate(r["steps"], 1)], "actions": ["done", "undo"], "link": "/"})
        return {"available": True, "generated_at": "2026-01-01T00:00:00+00:00", "url": "/", "items": items}

    def act(self, body: dict) -> httpx.Response:
        if body["day"] > date.today().isoformat():
            return _no(422, "bad_day")
        found = next((i for i in self.today(body["day"])["items"] if i["id"] == body["item_id"]), None)
        if not found or body["step_id"] not in [s["id"] for s in found["steps"]]:
            return _no(404, "not_found")
        mark = (body["day"], body["item_id"], body["step_id"])
        (self.marks.add if body["action"] == "done" else self.marks.discard)(mark)
        return _ok({"item": next(i for i in self.today(body["day"])["items"] if i["id"] == body["item_id"])})

    def photo(self, request: httpx.Request) -> httpx.Response:
        raw = request.read()
        start = raw.index(b"\r\n\r\n", raw.index(b'name="fields"')) + 4
        values = json.loads(raw[start:raw.index(b"\r\n--", start)])
        row = self.add_thing(values["name"], type=values.get("type"), color=values.get("color"))
        return _ok({"item": {"id": row["id"], "name": row["name"]}, "photo_stored": self.keeps_photos, "similar": []}, 201)
