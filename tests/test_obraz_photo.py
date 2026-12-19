"""tests/test_obraz_photo.py — photos of Atelier items (#350).

Storage is never called: Cloudinary is replaced by fakes, the database is the test one. All data is invented.
"""
from __future__ import annotations

import base64
import hashlib
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete

from core import cloudinary_client, obraz_photo
from core.db import get_engine
from core.repos import pg_obraz_repo as repo
from core.repos.obraz_tables import metadata
from miniapp.backend.app import app
from miniapp.backend.auth import current_user_id

MARK = "test-obraz-photo"
OTHER = "test-obraz-photo-other"
TG = 700000097
CLOUD = "cloudinary://key-a:secret-a@cloud-a"


@pytest.fixture(autouse=True)
def _cleanup():
    yield
    with get_engine().begin() as conn:
        for table in reversed(metadata.sorted_tables):
            conn.execute(delete(table).where(table.c.user_id.in_((MARK, OTHER))))


@pytest.fixture
def cloud(monkeypatch):
    """Configured storage whose uploads return new public ids; destroyed ids are collected."""
    monkeypatch.setenv("CLOUDINARY_URL", CLOUD)
    fake = SimpleNamespace(uploads=[], destroyed=[], answer=None)

    async def upload(source, folder, filename="upload.jpg"):
        fake.uploads.append((source, folder))
        if fake.answer is not None:
            return fake.answer
        return f"{folder}/p{len(fake.uploads)}"

    async def destroy(public_id):
        fake.destroyed.append(public_id)
        return True

    monkeypatch.setattr(cloudinary_client, "upload_private", upload)
    monkeypatch.setattr(cloudinary_client, "destroy_private", destroy)
    return fake


@pytest.fixture
def api():
    app.dependency_overrides[current_user_id] = lambda: TG
    with patch("miniapp.backend.routes.obraz.get_user_id", AsyncMock(return_value=MARK)):
        try:
            yield TestClient(app)
        finally:
            app.dependency_overrides.clear()


def _jpeg(size: int = 64) -> tuple:
    return ("photo.jpg", b"\xff\xd8" + b"0" * size, "image/jpeg")


def _new(api, **over) -> int:
    return api.post("/api/obraz/items", json={"type": "clothing", "name": "Свитер А", **over}).json()["id"]


# ── signed delivery ──────────────────────────────────────────────────────────

def test_signed_url_covers_the_transformation_and_the_id(monkeypatch):
    monkeypatch.setenv("CLOUDINARY_URL", CLOUD)
    url = cloudinary_client.signed_url("obraz/p1", "c_fill,w_10")
    digest = hashlib.sha1(b"c_fill,w_10/obraz/p1secret-a").digest()
    signature = base64.urlsafe_b64encode(digest).decode()[:8]
    assert url == f"https://res.cloudinary.com/cloud-a/image/authenticated/s--{signature}--/c_fill,w_10/obraz/p1"
    assert cloudinary_client.signed_url("obraz/p1", "c_fill,w_20") != url               # another size, another key
    assert cloudinary_client.signed_url(None) is None


def test_no_storage_no_urls(monkeypatch):
    monkeypatch.setenv("CLOUDINARY_URL", "")
    assert obraz_photo.photo_urls("obraz/p1") == {"photo_url": None, "photo_thumb": None}


def test_private_upload_is_signed_with_its_type(monkeypatch):
    monkeypatch.setenv("CLOUDINARY_URL", CLOUD)
    sent = {}

    class Client:
        def __init__(self, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def post(self, url, data=None, files=None):
            sent.update(url=url, data=data, files=files)
            return SimpleNamespace(status_code=200, json=lambda: {"public_id": "obraz/abc"})

    monkeypatch.setattr(cloudinary_client.httpx, "AsyncClient", Client)
    import asyncio
    assert asyncio.run(cloudinary_client.upload_private("https://example.invalid/a.jpg", "obraz")) == "obraz/abc"
    data = sent["data"]
    assert data["type"] == "authenticated" and data["file"] == "https://example.invalid/a.jpg" and sent["files"] is None
    signed = f"folder=obraz&timestamp={data['timestamp']}&type=authenticated"
    assert data["signature"] == hashlib.sha1((signed + "secret-a").encode()).hexdigest()
    assert "secret-a" not in json.dumps(data)


# ── the dashboard ────────────────────────────────────────────────────────────

def test_upload_replace_and_remove_a_photo(api, cloud):
    item = _new(api)
    first = api.post(f"/api/obraz/items/{item}/photo", files={"file": _jpeg()})
    assert first.status_code == 200
    assert first.json()["photo_public_id"] == "obraz/p1" and cloud.uploads[0][1] == "obraz"
    listed = api.get("/api/obraz/items").json()["items"][0]
    assert "/image/authenticated/s--" in listed["photo_url"] and listed["photo_url"].endswith("/obraz/p1")
    assert listed["photo_thumb"] != listed["photo_url"]
    assert api.get(f"/api/obraz/items/{item}").json()["photo_thumb"].endswith("/obraz/p1")

    second = api.post(f"/api/obraz/items/{item}/photo/url", json={"url": "https://example.invalid/b.jpg"})
    assert second.json()["photo_public_id"] == "obraz/p2"
    assert cloud.uploads[1][0] == "https://example.invalid/b.jpg" and cloud.destroyed == ["obraz/p1"]

    removed = api.delete(f"/api/obraz/items/{item}/photo").json()
    assert removed["photo_public_id"] is None and removed["photo_url"] is None
    assert cloud.destroyed == ["obraz/p1", "obraz/p2"]


def test_deleting_an_item_drops_its_photo(api, cloud):
    item = _new(api)
    api.post(f"/api/obraz/items/{item}/photo", files={"file": _jpeg()})
    assert api.delete(f"/api/obraz/items/{item}").status_code == 200
    assert cloud.destroyed == ["obraz/p1"]


def test_photo_errors(api, cloud):
    item = _new(api)
    path = f"/api/obraz/items/{item}/photo"
    assert api.post(path, files={"file": ("a.pdf", b"%PDF", "application/pdf")}).json()["detail"] == "only images"
    assert api.post(path, files={"file": ("a.jpg", b"", "image/jpeg")}).status_code == 422
    big = api.post(path, files={"file": _jpeg(obraz_photo.MAX_BYTES)})
    assert big.status_code == 413
    assert api.post(f"{path}/url", json={"url": "ftp://example.invalid/a.jpg"}).status_code == 422
    assert api.post(f"{path}/url", json={"url": "https://example.invalid/a b.jpg"}).status_code == 422
    cloud.answer = ""                                        # Cloudinary found no picture behind the link
    page = api.post(f"{path}/url", json={"url": "https://example.invalid/shop/page"})
    assert page.status_code == 422 and page.json()["detail"] == "no image at this link"
    assert cloud.uploads == [("https://example.invalid/shop/page", "obraz")]   # nothing uploaded for the bad ones
    assert api.post("/api/obraz/items/999999999/photo", files={"file": _jpeg()}).status_code == 404


def test_another_owners_item_gets_no_photo(api, cloud):
    theirs = repo.create_item(OTHER, {"type": "shoes", "name": "Чужие ботинки"})["id"]
    assert api.post(f"/api/obraz/items/{theirs}/photo", files={"file": _jpeg()}).status_code == 404
    assert api.delete(f"/api/obraz/items/{theirs}/photo").status_code == 404
    assert cloud.uploads == [] and repo.get_item(OTHER, theirs)["photo_public_id"] is None


def test_without_storage_the_answer_says_so(api, monkeypatch):
    monkeypatch.setenv("CLOUDINARY_URL", "")
    item = _new(api)
    answer = api.post(f"/api/obraz/items/{item}/photo", files={"file": _jpeg()})
    assert answer.status_code == 501 and answer.json()["detail"] == "photo storage is not configured"
