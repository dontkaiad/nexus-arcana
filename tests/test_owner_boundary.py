"""Every route of the app, with two owners and an allowed account that has no user record.

A new route falls under these checks by itself. A route that does not sign the caller in with `current_user_id` has to be
named in OPEN with the reason; a new path parameter has to be given a record of the other owner in PARAMS.
"""
from __future__ import annotations

import re
from unittest.mock import patch

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from sqlalchemy import text

from core.config import config
from core.db import get_engine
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
    "/feed/{token}.ics": "calendar feed by a secret token of the owner",
    "/feed/nexus/{token}.ics": "calendar feed by a secret token of the owner",
    "/api/booking/request/{token}": "a guest's own request by its secret token",
    "/api/booking/tip": "a text of the booking site, no records",
    **{f"/api/booking/{p}": "guest booking: booking_principal; its owner side asks for a user record too"
       for p in ("me", "calendar", "public", "slots", "book", "meeting-types")},
    **{p: "the sitter's service token" for p in ("/api/sitter/lists", "/api/sitter/cat-care", "/api/sitter/ask", "/api/care/schedule")},
    **{p: "its own service token" for p in ("/api/care/tasks/{task_id}/done", "/api/care/tasks/{task_id}/postpone", "/api/care/period/auto")},
}
OPEN_PREFIXES = {"/api/cat-health/": "the cats app's service token"}

# path parameter → the records of the other owner that go there (keys of `seed`); empty: nothing is seeded for it, "1" goes
PARAMS: dict = {
    "person_id": ["masha"], "account_id": ["account"], "memory_id": ["m1"], "fact_id": ["m1"], "cat_id": ["tucha"],
    "client_id": ["c1"], "session_id": ["session"], "slug": ["session"], "ritual_id": ["r1"], "work_id": ["w1"],
    "task_id": ["t1"], "entry_id": ["grimoire"], "item_id": ["inv", "list", "it"], "weight_id": ["weight"],
    "booking_id": ["booking"], "token": ["booking_token"], "row_id": ["window", "block", "mt"], "look_id": ["look"], "source_id": ["src"],
    "measurement_id": [], "index": [], "group_id": [], "cluster_id": [], "proposal_id": [], "link_id": [],
    "analog_id": [], "wear_id": [], "routine_id": [], "section": [], "target_id": [], "fragment_id": [], "visit_id": [], "med_id": [],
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
            keys = PARAMS[match[1]]
            return str(ids[keys[min(turn, len(keys) - 1)]]) if keys else "1"
        out.append(re.sub(r"\{(\w+)(?::\w+)?\}", fill, path))
    return out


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
        got = mine.request(method, url, json={})
        assert MARK not in got.text, url
        assert _theirs_rows() == before, url
