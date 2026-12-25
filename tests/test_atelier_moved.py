"""Once the Atelier has moved (`ATELIER_BACKEND=api`) the old doors to its tables are shut: the data API and the write
connector answer 410 before any code of theirs runs, the old address redirects, the import script refuses. With
`local` (a rollback) nothing is shut."""
from __future__ import annotations

import re

import pytest
from fastapi.testclient import TestClient

from core.config import config
from miniapp.backend.app import app
from miniapp.backend.routes import mcp_obraz_write, obraz
from scripts import obraz_import

_NEW = "https://atelier.example.test/"


def _set(monkeypatch, backend: str) -> TestClient:
    monkeypatch.setattr(config, "atelier_backend", backend, raising=False)
    monkeypatch.setattr(config, "atelier_public_url", _NEW.rstrip("/"), raising=False)
    return TestClient(app)


def _calls(router):
    for route in router.routes:
        for method in route.methods:
            yield method, "/api" + re.sub(r"\{[^}]+\}", "1", route.path)


@pytest.mark.parametrize("router", [obraz.router, mcp_obraz_write.router], ids=["data", "connector"])
def test_every_route_is_refused(monkeypatch, router):
    client = _set(monkeypatch, "api")
    calls = list(_calls(router))
    assert any(method != "GET" for method, _ in calls)
    for method, path in calls:
        response = client.request(method, path)
        assert response.status_code == 410, (method, path, response.status_code)
        assert response.json()["detail"]["code"] == "atelier_moved"
        assert _NEW in response.json()["detail"]["message"]


@pytest.mark.parametrize("router", [obraz.router, mcp_obraz_write.router], ids=["data", "connector"])
def test_a_rollback_opens_them_again(monkeypatch, router):
    client = _set(monkeypatch, "local")
    for method, path in _calls(router):
        assert client.request(method, path).status_code != 410, (method, path)


def test_old_address(monkeypatch):
    response = _set(monkeypatch, "api").get("/atelier.html", follow_redirects=False)
    assert (response.status_code, response.headers["location"]) == (307, _NEW)
    assert _set(monkeypatch, "local").get("/atelier.html", follow_redirects=False).status_code != 307


def test_the_import_script(monkeypatch, capsys, tmp_path):
    _set(monkeypatch, "api")
    monkeypatch.setattr(obraz_import, "run", lambda *a, **kw: pytest.fail("loaded into a frozen table"))
    assert obraz_import.main([str(tmp_path), "--user-id", "u"]) == 1
    assert "frozen" in capsys.readouterr().out
