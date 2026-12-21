"""tests/test_obraz_colors.py — colour categories of the Atelier (#447): the text → category rule, the migration's
frozen copy, the frontend mirror, writes and the palette. Names and things are invented."""
from __future__ import annotations

import importlib.util
import re
from pathlib import Path

import pytest
from sqlalchemy import delete

from core.db import get_engine
from core.obraz_colors import category_of
from core.repos import pg_obraz_repo as repo
from core.repos.obraz_tables import COLOR_CATEGORIES, metadata

MARK = "test-obraz-colors"
ROOT = Path(__file__).resolve().parents[1]

# colour texts as they stood on the cards on the migration day → what the rule reads
SAMPLES = {
    "чёрный": "black", "черный": "black", "Deep Black": "black", "чёрный, еле видная бордовая клетка": "black",
    "тёмно-серый графит": "graphite", "тёмно-серый графит (асфальт)": "graphite", "серый": "grey",
    "светлый хаки / шалфей": "khaki", "хаки": "khaki", "коричневый хаки": "khaki",
    "бежево-серо-коричневый": "brown", "коричневый": "brown", "бело-голубая": "blue", "бело-синий": "blue",
    "синий в полоску": "blue", "синий": "blue", "тёмно-синий": "blue", "розовый": "pink", "горчичный": "mustard",
    "зелёный": "green", "бирюзовый": "turquoise", "металл": "silver", "бордо": "burgundy",
    "бордо, узор красный (тон в тон)": "burgundy", "тёмный бордовый / винный": "burgundy",
    "глубокий петроль": "petrol", "петроль": "petrol", "петроль / серо-костяной": "petrol",
    "тёмный оливково-чёрный": "black", "тёмный хаки, олива или чёрный": "olive", "чёрный или бордо": "black",
    "Khaki dim": "olive", "#5EE6D0": "turquoise", "#101010": "black", "серебристый": "silver",
    "в крапинку": None, "": None, None: None,
}


def _migration():
    path = next((ROOT / "alembic" / "versions").glob("*_obraz_color_category.py"))
    spec = importlib.util.spec_from_file_location("obraz_color_category", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def db():
    yield
    with get_engine().begin() as conn:
        for table in reversed(metadata.sorted_tables):
            conn.execute(delete(table).where(table.c.user_id == MARK))


def make(**values):
    values.setdefault("type", "clothing")
    values.setdefault("name", "Тучка-футболка")
    return repo.create_item(MARK, values)


@pytest.mark.parametrize("text,code", list(SAMPLES.items()))
def test_text_names_its_category(text, code):
    assert category_of(text) == code


def test_migration_reads_like_the_rule_and_two_cards_by_hand():
    m = _migration()
    for text, code in SAMPLES.items():
        assert m.category_of(text) == code, text
    assert m.category_of("хаки/петроль") == "petrol" and category_of("хаки/петроль") == "khaki"
    assert m.category_of("зелёно-серый") == "green" and category_of("зелёно-серый") == "grey"
    assert m.CODES == tuple(COLOR_CATEGORIES)
    assert {c: f"#{h}" for c, h in m.SWATCHES.items()} == {c: h for c, (_, h) in COLOR_CATEGORIES.items() if h}


def test_frontend_mirrors_the_list():
    source = (ROOT / "miniapp" / "frontend" / "src" / "atelier" / "logic.js").read_text(encoding="utf-8")
    block = source.split("export const COLOR_CATEGORIES = [", 1)[1].split("];", 1)[0]
    rows = re.findall(r'\["([a-z]+)", "([^"]+)", (?:"(#[0-9A-F]{6})"|null)\]', block)
    assert [(code, label, hex_ or None) for code, label, hex_ in rows] == [
        (code, label, hex_) for code, (label, hex_) in COLOR_CATEGORIES.items()]


def test_an_empty_category_follows_the_text_a_picked_one_stays(db):
    assert make(color="тёмно-серый графит (асфальт)")["color_category"] == "graphite"
    picked = make(color="бело-синий", color_category="multi")
    assert picked["color_category"] == "multi"
    assert repo.update_item(MARK, picked["id"], {"color": "бело-синий, полоска"})["color_category"] == "multi"
    bare = make()
    assert bare["color_category"] is None
    assert repo.update_item(MARK, bare["id"], {"color": "глубокий петроль"})["color_category"] == "petrol"
    # cleared while a text stands: the text gives it back
    assert repo.update_item(MARK, bare["id"], {"color_category": None})["color_category"] == "petrol"
    assert repo.update_item(MARK, bare["id"], {"color_category": "khaki"})["color_category"] == "khaki"
    assert make(color="в крапинку")["color_category"] is None
    with pytest.raises(ValueError):
        make(color_category="фуксия")


def test_palette_counts_what_is_worn_and_still_hers(db):
    make(color="чёрный")
    make(color_category="black")
    make(color="Deep Black", type="care")                     # a lash dye: not in the palette
    make(color="хаки", condition="discard")
    make(color="бордо", condition="selling")
    make(color="петроль", state="wishlist")
    make(color="бордо", condition="repair", type="jewelry")
    make(color="в крапинку", type="shoes")
    assert repo.summary(MARK)["palette"] == [
        {"code": "black", "label": "чёрный", "hex": "#0B0C0A", "count": 2},
        {"code": "burgundy", "label": "бордо", "hex": "#6B1A2A", "count": 1},
        {"code": None, "label": "без категории", "hex": None, "count": 1},
    ]
