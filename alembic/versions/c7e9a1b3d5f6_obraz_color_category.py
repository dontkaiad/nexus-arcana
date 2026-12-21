"""obraz: the colour category of a thing (#447)

Revision ID: c7e9a1b3d5f6
Revises: b6d8f0a2c4e1

Additive: one nullable column with a CHECK against the fixed list, filled from the colour text that is there. The
free-text `color` stays as it was: it is now the shade or the pattern. The rule is frozen here as it was on the day of
the migration (the living one is core/obraz_colors.py): the first part of the text names the main colour, the last
colour word of that part is the head («тёмно-серый графит» → graphite), and two texts of the owner's own cards are
read by hand (OVERRIDES). The previous code version does not read the column.
"""
import re
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = "c7e9a1b3d5f6"
down_revision: Union[str, Sequence[str], None] = "b6d8f0a2c4e1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

CODES = ("black", "graphite", "grey", "white", "beige", "brown", "khaki", "olive", "green", "mustard", "orange", "red",
         "burgundy", "pink", "purple", "blue", "petrol", "turquoise", "silver", "gold", "multi")
SWATCHES = {"black": "0B0C0A", "graphite": "45464A", "grey": "8E8A7F", "white": "EDE7DA", "beige": "C8B49A",
            "brown": "6B4A36", "khaki": "A9A77C", "olive": "4A4A32", "green": "3E5A3F", "mustard": "B8962F",
            "orange": "B8662F", "red": "A8323E", "burgundy": "6B1A2A", "pink": "C97B8E", "purple": "5A3F73",
            "blue": "2E4468", "petrol": "0F7C78", "turquoise": "5EE6D0", "silver": "C9C5BF", "gold": "B8964F"}
CHECK = "color_category IS NULL OR color_category IN (" + ",".join(f"'{c}'" for c in CODES) + ")"

# folded text → code, where the head word would mislead: a khaki/petrol tank is a petrol one, the green-grey softshell
# is a green one
OVERRIDES = {"хаки/петроль": "petrol", "зелено-серый": "green"}
PHRASES = (
    ("khaki dim", "olive"), ("void black", "black"), ("deep black", "black"), ("темный хаки", "olive"),
    ("темно-хаки", "olive"), ("морской волны", "petrol"), ("слоновой кости", "white"),
)
STEMS = (
    ("серебр", "silver"), ("металл", "silver"), ("стальн", "silver"), ("сталь", "silver"), ("хром", "silver"),
    ("silver", "silver"), ("steel", "silver"), ("metal", "silver"),
    ("золот", "gold"), ("латун", "gold"), ("бронз", "gold"), ("gold", "gold"),
    ("графит", "graphite"), ("асфальт", "graphite"), ("антрацит", "graphite"), ("graphite", "graphite"),
    ("charcoal", "graphite"),
    ("черн", "black"), ("black", "black"), ("void", "black"),
    ("сер", "grey"), ("пепельн", "grey"), ("grey", "grey"), ("gray", "grey"), ("ash", "grey"),
    ("бел", "white"), ("молочн", "white"), ("кост", "white"), ("айвори", "white"), ("white", "white"),
    ("ivory", "white"), ("bone", "white"),
    ("беж", "beige"), ("песочн", "beige"), ("кремов", "beige"), ("нюд", "beige"), ("кэмел", "beige"),
    ("beige", "beige"), ("sand", "beige"), ("camel", "beige"), ("nude", "beige"),
    ("коричн", "brown"), ("шоколад", "brown"), ("кофейн", "brown"), ("табачн", "brown"), ("коньячн", "brown"),
    ("brown", "brown"), ("chocolate", "brown"),
    ("хаки", "khaki"), ("шалфе", "khaki"), ("khaki", "khaki"), ("sage", "khaki"),
    ("олив", "olive"), ("болотн", "olive"), ("olive", "olive"),
    ("зелен", "green"), ("изумруд", "green"), ("green", "green"),
    ("горчичн", "mustard"), ("желт", "mustard"), ("охр", "mustard"), ("mustard", "mustard"), ("yellow", "mustard"),
    ("оранж", "orange"), ("рыж", "orange"), ("терракот", "orange"), ("ржав", "orange"), ("orange", "orange"),
    ("rust", "orange"),
    ("бордо", "burgundy"), ("бордов", "burgundy"), ("винн", "burgundy"), ("марсал", "burgundy"),
    ("вишнев", "burgundy"), ("burgundy", "burgundy"), ("wine", "burgundy"), ("bordeaux", "burgundy"),
    ("красн", "red"), ("алый", "red"), ("red", "red"), ("scarlet", "red"),
    ("роз", "pink"), ("фукси", "pink"), ("pink", "pink"),
    ("фиолет", "purple"), ("сирен", "purple"), ("лилов", "purple"), ("лаванд", "purple"), ("purple", "purple"),
    ("violet", "purple"),
    ("петрол", "petrol"), ("petrol", "petrol"), ("teal", "petrol"),
    ("бирюз", "turquoise"), ("turquoise", "turquoise"), ("aqua", "turquoise"),
    ("син", "blue"), ("голуб", "blue"), ("индиго", "blue"), ("navy", "blue"), ("blue", "blue"),
    ("принт", "multi"), ("разноцвет", "multi"), ("мульти", "multi"), ("пестр", "multi"), ("камуфл", "multi"),
    ("леопард", "multi"), ("multi", "multi"), ("print", "multi"), ("camo", "multi"),
)
PARTS = re.compile(r"[/,;(]|\s+или\s+|\s+и\s+|\s+or\s+|\s+and\s+|\s+with\s+")
WORDS = re.compile(r"[\s\-–]+")
HEX = re.compile(r"^#([0-9a-f]{6})$")


def _rgb(digits: str) -> tuple:
    return tuple(int(digits[i:i + 2], 16) for i in (0, 2, 4))


def category_of(text):
    """The rule of the migration day; None when the text names no known colour."""
    folded = " ".join((text or "").lower().replace("ё", "е").split())
    if not folded:
        return None
    if folded in OVERRIDES:
        return OVERRIDES[folded]
    hex_match = HEX.match(folded)
    if hex_match:
        r, g, b = _rgb(hex_match.group(1))
        return min(SWATCHES, key=lambda code: sum((x - y) ** 2 for x, y in zip((r, g, b), _rgb(SWATCHES[code].lower()))))
    for part in PARTS.split(folded):
        part = part.strip()
        if not part:
            continue
        for phrase, code in PHRASES:
            if part == phrase or part.startswith(phrase + " ") or part.endswith(" " + phrase):
                return code
        found = None
        for word in WORDS.split(part):
            for stem, code in STEMS:
                if word.startswith(stem):
                    found = code
                    break
        if found:
            return found
    return None


def upgrade() -> None:
    op.add_column("obraz_items", sa.Column("color_category", sa.Text()))
    op.create_check_constraint("ck_obraz_items_color_category", "obraz_items", CHECK)
    conn = op.get_bind()
    items = sa.table("obraz_items", sa.column("id", sa.BigInteger), sa.column("color", sa.Text),
                     sa.column("color_category", sa.Text))
    rows = conn.execute(sa.select(items.c.id, items.c.color).where(items.c.color.is_not(None))).fetchall()
    for row in rows:
        code = category_of(row.color)
        if code:
            conn.execute(sa.update(items).where(items.c.id == row.id).values(color_category=code))


def downgrade() -> None:
    op.drop_constraint("ck_obraz_items_color_category", "obraz_items", type_="check")
    op.drop_column("obraz_items", "color_category")
