"""Each page has its own tab icon, and the files are served without a login, the booking domain included."""
from __future__ import annotations

import pathlib
import re

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from miniapp.backend.app import SPAStaticFiles

ROOT = pathlib.Path(__file__).resolve().parents[1] / "miniapp"
PUBLIC = ROOT / "frontend" / "public"
TYPES = {".png": "image/png", ".svg": "image/svg+xml"}


def test_the_booking_page_names_its_own_icons():
    page = (ROOT / "backend" / "booking_web" / "index.html").read_text()
    links = re.findall(r'<link rel="(?:icon|apple-touch-icon)"[^>]*href="([^"]+)"', page)
    assert sorted(links) == ["/icons/zarya-32.png", "/icons/zarya-apple-180.png", "/icons/zarya.svg"]


@pytest.mark.parametrize("name", ["nexus", "arcana", "zarya"])
def test_the_icons_are_served_as_images_on_the_booking_domain_without_a_login(name):
    app = FastAPI()
    app.mount("/", SPAStaticFiles(directory=str(PUBLIC), html=True))
    client = TestClient(app, base_url="http://booking.example.org")
    for file in (f"{name}.svg", f"{name}-32.png", f"{name}-apple-180.png"):
        got = client.get(f"/icons/{file}")
        assert got.status_code == 200, file
        assert got.headers["content-type"] == TYPES[pathlib.Path(file).suffix], file
