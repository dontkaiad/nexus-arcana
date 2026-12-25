"""Every route of the app, with two owners and an allowed account that has no user record.

Limit: a path id with an empty list in PARAMS has no seeded record of the other owner, so for those routes the check
proves only that the call shows and changes nothing, not that a foreign id is refused.

A new route falls under these checks by itself. A route that does not sign the caller in with `current_user_id` has to be
named in OPEN with the reason; a new path parameter has to be given a record of the other owner in PARAMS.
"""
from __future__ import annotations

import re
from datetime import date
from unittest.mock import patch

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from sqlalchemy import text

from core.config import config
from core.cat_blocks import BLOCKS
from core.db import get_engine
from core.repos import pg_obraz_repo as obraz
from core.repos.pg_obraz_repo import ITEM_TYPES, MEASURE_UNITS, PROFILE_SECTIONS
from core.people import FACT_TYPES
from core.user_manager import invalidate_cache
from miniapp.backend.app import app
from miniapp.backend.auth import current_user_id
from tests.test_data_export import _wipe, seed

pytestmark = pytest.mark.real_accounts

MINE, THEIRS = "test-boundary-mine", "test-boundary-theirs"
MARK = "Ҩ"                                # every record of the other owner carries it, nothing else does
MINE_TG, NOBODY_TG = 770000000 + ord("M"), 4242424242

# routes that do not sign in an app account, and why each may stay so
OPEN = {
    "/login": "the sign-in itself",
    "/logout": "drops the cookie",
    "/health": "liveness, no data",
    "/healthz": "liveness, no data",
    "/": "the static shell of the app",
    "/atelier.html": "the old address of the Atelier: a redirect or the static shell, no data",
    "/feed/{token}.ics": "calendar feed by a secret token of the owner",
    "/feed/nexus/{token}.ics": "calendar feed by a secret token of the owner",
    "/api/booking/request/{token}": "a guest's own request by its secret token",
    "/api/booking/tip": "a text of the booking site, no records",
    **{p: "what the one who booked does with their own booking: booking_principal + booking.is_requester "
          "(tests/test_booking_requester.py)"
       for p in ("/api/booking/mine", "/api/booking/{token}/cancel", "/api/booking/request/{token}/move",
                 "/api/booking/request/{token}/note", "/api/booking/request/{token}/event.ics")},
    "/admin": "the old admin page of the booking host: booking_principal, anyone but the owner is sent to /",
    **{f"/api/booking/{p}": "guest booking: booking_principal; its owner side asks for a user record too"
       for p in ("me", "calendar", "public", "slots", "book", "meeting-types")},
    **{p: "the sitter's service token" for p in ("/api/sitter/lists", "/api/sitter/cat-care", "/api/sitter/ask", "/api/care/schedule")},
    **{p: "its own service token" for p in ("/api/care/tasks/{task_id}/done", "/api/care/tasks/{task_id}/postpone", "/api/care/period/auto")},
}
OPEN_PREFIXES = {"/api/cat-health/": "the cats app's service token",
                 "/api/modules/atelier/": "the standalone Atelier's service token (tests/test_modules_atelier.py)"}

# path parameter → the records of the other owner that go there (keys of `seed`); empty: nothing is seeded for it, "1" goes
PARAMS: dict = {
    "person_id": ["masha"], "account_id": ["account"], "memory_id": ["m1"], "fact_id": ["m1"], "cat_id": ["tucha"],
    "client_id": ["c1"], "session_id": ["session"], "slug": ["session"], "ritual_id": ["r1"], "work_id": ["w1"],
    "task_id": ["t1"], "entry_id": ["grimoire"], "item_id": ["inv", "list", "it"], "weight_id": ["weight"],
    "booking_id": ["booking"], "token": ["booking_token"], "row_id": ["window", "block", "mt"], "look_id": ["look"], "source_id": ["src"],
    "measurement_id": [], "index": [], "module": [], "group_id": [], "cluster_id": [], "proposal_id": [], "link_id": ["link"],
    "analog_id": [], "wear_id": [], "routine_id": ["routine"], "section": [], "target_id": ["target"], "fragment_id": [], "visit_id": [], "med_id": [],
}


def _calls(dependant):
    yield dependant.call
    for d in dependant.dependencies:
        yield from _calls(d)


def _routes():
    out = []
    for r in app.routes:
        if isinstance(r, APIRoute):
            for method in sorted(r.methods - {"HEAD", "OPTIONS"}):
                out.append((method, r.path, current_user_id in _calls(r.dependant)))
    return out


GATED = [(m, p) for m, p, gated in _routes() if gated]
# routes behind a service token ask for the token first; the token's owner then passes the same door
TOKEN_FIRST = {(method, r.path) for r in app.routes if isinstance(r, APIRoute) for method in r.methods
               if any(getattr(c, "__name__", "").endswith("_gate") for c in _calls(r.dependant))}


def _urls(path: str, ids: dict) -> list:
    """One address per record of the other owner that fits the path."""
    names = re.findall(r"\{(\w+)(?::\w+)?\}", path)
    turns = max([len(PARAMS[n]) for n in names] or [1]) or 1
    out = []
    for turn in range(turns):
        def fill(match):
            if match[1] == "section":
                return PROFILE_SECTIONS[0]
            if match[1] == "module":
                return "atelier"
            keys = PARAMS[match[1]]
            return str(ids[keys[min(turn, len(keys) - 1)]]) if keys else "1"
        out.append(re.sub(r"\{(\w+)(?::\w+)?\}", fill, path))
    return out


# write routes that still answer 422: (method, path) → why the owner check cannot be reached
UNFILLED: dict = {}


def _value(schema: dict, defs: dict, name: str, ids: dict):
    """A valid value for one field; an id field gets the other owner's record."""
    if "$ref" in schema:
        return _value(defs[schema["$ref"].rsplit("/", 1)[1]], defs, name, ids)
    for key in ("anyOf", "oneOf", "allOf"):
        if key in schema:
            return _value(next(s for s in schema[key] if s.get("type") != "null"), defs, name, ids)
    if "enum" in schema or "const" in schema:
        return schema.get("const", (schema.get("enum") or [None])[0])
    stem = name[:-4] if name.endswith("_ids") else name[:-3] if name.endswith("_id") else None
    kind = schema.get("type")
    if stem is not None and kind in ("string", "integer"):
        keys = PARAMS.get(f"{stem}_id") or []
        if keys:
            return ids[keys[0]]
    if kind == "object":
        return {k: _value(v, defs, k, ids) for k, v in schema.get("properties", {}).items() if k in schema.get("required", [])}
    if kind == "array":
        return [_value(schema.get("items", {}), defs, name, ids)] * max(1, schema.get("minItems", 0))
    if kind in ("integer", "number"):
        return max(1, schema.get("minimum", schema.get("exclusiveMinimum", 0) + 1))
    if kind == "boolean":
        return True
    fmt = schema.get("format")
    if fmt == "date-time" or name in ("start", "end", "starts_at", "ends_at"):
        return "2026-11-20T12:00:00+03:00"
    if fmt == "date" or name.endswith("date") or name in ("day", "from", "to"):
        return "2026-11-20"
    if "time" in name:
        return "12:00"
    return "1".ljust(schema.get("minLength", 1), "1")


# what the generator cannot guess: handlers accept only these values. A key of `seed` in brackets is the other owner's record
BODIES = {
    ("PATCH", "/api/cats/facts/{memory_id}/block"): {"block": BLOCKS[0]},
    ("PATCH", "/api/memory/{fact_id}/marks"): {"locked": True},
    ("POST", "/api/arcana/clients/{client_id}/link"): {"person_id": "[masha]"},
    ("POST", "/api/arcana/clients/{client_id}/link/birthday"): {"use": "client"},
    ("POST", "/api/booking/availability"): {"weekday": 1, "start_time": "12:00", "end_time": "13:00"},
    ("POST", "/api/finance"): {"type": "expense", "amount": 1, "cat": "1", "desc": "1"},
    ("POST", "/api/memory/import/review"): {"person_id": "[masha]", "action": "approve"},
    ("POST", "/api/obraz/import/status"): {"ids": [1], "status": "approved"},
    ("POST", "/api/obraz/items"): {"type": next(iter(ITEM_TYPES)), "name": "1"},
    ("PATCH", "/api/obraz/items/{item_id}"): {"name": "1"},
    ("POST", "/api/obraz/items/{item_id}/links"): {"url": "https://example.invalid/a"},
    ("POST", "/api/obraz/items/{item_id}/photo/url"): {"url": "https://example.invalid/a.jpg"},
    ("PATCH", "/api/obraz/links/{link_id}"): {"url": "https://example.invalid/a"},
    ("PATCH", "/api/obraz/looks/{look_id}"): {"title": "1"},
    ("POST", "/api/obraz/looks"): {"title": "1"},
    ("POST", "/api/obraz/measure-types"): {"name": "1", "unit": next(iter(MEASURE_UNITS))},
    ("POST", "/api/obraz/routines"): {"name": "1"},
    ("PATCH", "/api/obraz/routines/{routine_id}"): {"name": "1"},
    ("POST", "/api/obraz/targets"): {"category": "1", "target_qty": 1},
    ("PATCH", "/api/obraz/targets/{target_id}"): {"category": "1"},
    ("POST", "/api/people/{person_id}/accounts"): {"platform": "tg", "external_id": 1},
    ("PUT", "/api/obraz/care-marks"): {"routine_id": "[routine]", "step_order": 1},
    ("POST", "/api/people/{person_id}/facts/{fact_id}/type"): {"type": FACT_TYPES[0]},
}


def _request_body(method: str, path: str, ids: dict) -> dict:
    if path == "/api/today/modules/{module}/act":           # the id of their routine, as the item of a module names it
        return {"json": {"item_id": f"routine-{ids['routine']}", "step_id": "1", "action": "done", "day": date.today().isoformat(),
                         "key": "test-key-0001"}}
    if (method, path) in BODIES:
        return {"json": {k: ids[v[1:-1]] if isinstance(v, str) and v.startswith("[") else v for k, v in BODIES[(method, path)].items()}}
    spec = app.openapi()
    content = spec["paths"][re.sub(r":\w+\}", "}", path)][method.lower()].get("requestBody", {}).get("content", {})
    defs = spec.get("components", {}).get("schemas", {})
    if "multipart/form-data" in content:
        return {"files": {"file": ("a.jpg", b"\xff\xd8\xff\xd9", "image/jpeg")}}
    schema = content.get("application/json", {}).get("schema")
    return {"json": _value(schema, defs, "body", ids) if schema else {}}


def _theirs_rows() -> dict:
    with get_engine().connect() as conn:
        tables = conn.execute(text("SELECT table_name FROM information_schema.columns "
                                   "WHERE table_schema = 'public' AND column_name = 'user_id' ORDER BY 1")).scalars().all()
        return {t: sorted(str(tuple(r)) for r in conn.execute(text(f'SELECT * FROM "{t}" WHERE user_id = :u'), {"u": THEIRS}))
                for t in tables if t != "memory_trace"}


@pytest.fixture(scope="module")
def ids():
    with get_engine().begin() as conn:
        _wipe(conn, (MINE, THEIRS))
        seed(conn, MINE, "M")
        theirs = seed(conn, THEIRS, MARK)
        theirs["booking_token"] = f"SECRET-BOOKING-TOKEN-{MARK}"
    theirs["routine"] = obraz.create_routine(THEIRS, {"name": MARK, "steps": [MARK]})["id"]
    theirs["target"] = obraz.create_target(THEIRS, {"category": MARK, "target_qty": 1})["id"]
    theirs["link"] = obraz.add_link(THEIRS, theirs["it"], {"url": f"https://example.invalid/{MARK}"})["id"]
    invalidate_cache()
    # the other owner comes first among the allowed accounts: a route that takes «the first owner» instead of the caller shows it
    with patch.object(config, "allowed_ids", [770000000 + ord(MARK), MINE_TG]), \
         patch("miniapp.backend.routes.booking._owner_uid_cache", None):
        yield theirs
    with get_engine().begin() as conn:
        _wipe(conn, (MINE, THEIRS))
    invalidate_cache()


@pytest.fixture
def mine():
    app.dependency_overrides[current_user_id] = lambda: MINE_TG
    yield TestClient(app, raise_server_exceptions=False)
    app.dependency_overrides.pop(current_user_id, None)


@pytest.mark.parametrize("path", ["/api/booking/calendar", "/api/booking/requests?status=all", "/api/booking/history"])
def test_the_owner_side_of_booking_is_the_callers_not_the_first_owners(ids, mine, path):
    with patch("miniapp.backend.routes.booking.verify_init_data", return_value=MINE_TG):
        got = mine.get(path, headers={"X-Telegram-Init-Data": "x"})
    assert got.status_code == 200 and MARK not in got.text


def test_every_route_signs_the_caller_in_or_says_why_not():
    undecided = [p for _, p, gated in _routes()
                 if not gated and p not in OPEN and not p.startswith(tuple(OPEN_PREFIXES))]
    assert undecided == []


@pytest.mark.parametrize("method,path", GATED)
def test_an_allowed_account_without_a_user_record_is_stopped_at_the_door(method, path):
    url = re.sub(r"\{[^}]+\}", "1", path)
    with patch.object(config, "allowed_ids", [NOBODY_TG]), \
         patch("miniapp.backend.auth.verify_init_data", return_value=NOBODY_TG):
        got = TestClient(app).request(method, url, headers={"X-Telegram-Init-Data": "x"})
    assert got.status_code == 403 if (method, path) not in TOKEN_FIRST else got.status_code in (401, 403, 404, 429, 503)   # 429: the gate counts bad tokens


@pytest.mark.parametrize("method,path", [(m, p) for m, p in GATED if m == "GET"])
def test_a_read_shows_nothing_of_the_other_owner(ids, mine, method, path):
    for url in _urls(path, ids):
        for query in ("", "?type=buy", "?type=check", "?type=inv", "?q=а", "?mode=arcana", "?month=2026-11"):
            assert MARK not in mine.get(url + query).text, url + query


@pytest.mark.parametrize("method,path", [(m, p) for m, p in GATED if m != "GET"])
def test_a_write_does_not_reach_the_other_owner(ids, mine, method, path):
    before = _theirs_rows()
    for url in _urls(path, ids):
        got = mine.request(method, url, **_request_body(method, path, ids))
        assert MARK not in got.text, url
        # 422 means the handler never ran, so its owner check was not tried
        assert got.status_code != 422 or (method, path) in UNFILLED, f"{url}: {got.text[:300]}"
        assert _theirs_rows() == before, url
