"""core/repos/obraz_tables.py — SQLAlchemy Core tables of the wardrobe / care domain (Atelier).

Mirrors Alembic migrations a6c8d0e2f457, b7d9e1f3a568, c8e0f2a4b679 and the later obraz ones. Enumerations live
here: the repo validates against them, the migration repeats them as CHECK constraints.
"""
from __future__ import annotations

from sqlalchemy import (
    BigInteger, Boolean, Column, Date, ForeignKey, Integer, MetaData, Numeric, SmallInteger, Table, Text, TIMESTAMP,
    UniqueConstraint, text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB

metadata = MetaData()

# code → Russian label (the label is also what the deterministic lookup matches for a type)
ITEM_TYPES = {
    "clothing": "одежда", "shoes": "обувь", "jewelry": "украшения", "perfume": "парфюм",
    "hygiene": "гигиена", "care": "уход", "accessory": "аксессуар",
}
ITEM_STATES = ("owned", "wishlist", "archived", "rejected")    # rejected: a candidate decided against
ITEM_ROLES = ("primary", "backup", "avoid")
ITEM_CONDITIONS = ("in_use", "repair", "discard", "keepsake", "selling")    # selling: listed for sale
ITEM_AVAILABILITY = ("in_stock", "running_low", "out")
SEASONS = ("winter", "spring", "summer", "autumn")
# where a thing is worn: code → Russian label. None set = not marked (worn anywhere). Mirrored in
# miniapp/frontend/src/atelier/logic.js PLACES
PLACES = {"city": "город", "home": "дом", "outdoor": "лес и урбекс", "gym": "зал"}
PRIORITY_MIN, PRIORITY_MAX = 1, 3          # 1 = most wanted
# of a price; nothing is converted, sums are kept apart. The first one is the default and the home currency
CURRENCIES = ("RUB", "EUR", "USD")
# offered materials; the column stays free text, so an own one can be added. Details go to `composition`
MATERIALS = ("хлопок", "джинса", "лён", "модал", "флис", "шерсть", "нейлон/рипстоп", "трикотаж",
             "натуральная кожа", "стрейч-кожа", "кожзам", "серебро", "титан", "ниобий", "сталь")
# colour category of a thing: code → (label, swatch). One standard for the palette; the free-text `color` keeps the
# shade or the pattern. In the order the picker shows them; `multi` has no single swatch. Mirrored in
# miniapp/frontend/src/atelier/logic.js COLOR_CATEGORIES; the words that map text to a code are in core/obraz_colors.py
COLOR_CATEGORIES = {
    "black": ("чёрный", "#0B0C0A"), "graphite": ("графит", "#45464A"), "grey": ("серый", "#8E8A7F"),
    "white": ("белый / кость", "#EDE7DA"), "beige": ("бежевый", "#C8B49A"), "brown": ("коричневый", "#6B4A36"),
    "khaki": ("хаки", "#A9A77C"), "olive": ("олива", "#4A4A32"), "green": ("зелёный", "#3E5A3F"),
    "mustard": ("горчичный / жёлтый", "#B8962F"), "orange": ("оранжевый", "#B8662F"), "red": ("красный", "#A8323E"),
    "burgundy": ("бордо", "#6B1A2A"), "pink": ("розовый", "#C97B8E"), "purple": ("фиолетовый", "#5A3F73"),
    "blue": ("синий", "#2E4468"), "petrol": ("петроль", "#0F7C78"), "turquoise": ("бирюзовый", "#5EE6D0"),
    "silver": ("серебро / металл", "#C9C5BF"), "gold": ("золото", "#B8964F"), "multi": ("принт / много цветов", None),
}
# the palette is of what is worn: care, hygiene and perfume keep their colour, but it is not counted
PALETTE_TYPES = ("clothing", "shoes", "accessory", "jewelry")
PROFILE_SECTIONS = ("color_type", "figure", "wear_rules", "palette")
# the same labels as the atelier screen (miniapp/frontend/src/atelier/logic.js PROFILE)
PROFILE_LABELS = {"color_type": "Цветотип", "figure": "Фигура", "wear_rules": "Правила ношения", "palette": "Палитра"}
# unit → (lowest, highest, step) accepted for a value. Wide input sanity limits, not norms; low 0 is exclusive.
MEASURE_UNITS = {"см": (0, 400, None), "мм": (0, 4000, None), "кг": (0, 700, None),
                 "EU": (1, 80, "0.5"), "размер": (0, 1000, None)}

# how much a stored fact can be relied on; the later one wins when facts are merged
TRUST_LEVELS = ("stated", "ai_generated", "needs_check")
VERDICTS = ("fits", "backup", "rejected", "unchecked")       # of a shop link or an analog
SOURCE_ORIGINS = ("notion", "gdrive", "file")
IMPORT_TARGETS = ("item", "routine", "profile", "guide", "wishlist", "measure", "look", "target", "service",
                  "unmapped")
# approved → commit → committed, or legacy when a more reliable record already stands
# excluded: deliberately left out, with a reason
IMPORT_STATUSES = ("pending", "approved", "rejected", "committed", "legacy", "excluded")
SCHEDULE_KINDS = ("daily_am", "daily_pm", "every_n_days", "weekly", "monthly", "rare")
SERVICE_KINDS = ("salon", "master", "atelier", "clinic")
SERVICE_STATUSES = ("found", "contacted", "used")
DATE_PRECISION = ("exact", "approx")


def _id() -> Column:
    return Column("id", BigInteger, primary_key=True, autoincrement=True)


def _owner() -> Column:
    return Column("user_id", Text, nullable=False)


def _stamps() -> tuple:
    return (Column("created_at", TIMESTAMP(timezone=True), nullable=False, server_default=text("now()")),
            Column("updated_at", TIMESTAMP(timezone=True), nullable=False, server_default=text("now()")))


def _texts(name: str) -> Column:
    return Column(name, ARRAY(Text), nullable=False, server_default=text("'{}'::text[]"))


def _object(name: str) -> Column:
    return Column(name, JSONB, nullable=False, server_default=text("'{}'::jsonb"))


def _source(**kw) -> Column:
    return Column("source_id", BigInteger, ForeignKey("obraz_sources.id", ondelete="RESTRICT"), **kw)


def _trust(default: str = "stated") -> Column:
    return Column("trust", Text, nullable=False, server_default=text(f"'{default}'"))


def _verdict() -> tuple:
    return (Column("verdict", Text, nullable=False, server_default=text("'unchecked'")),
            Column("verdict_reason", Text))


obraz_sources = Table(
    "obraz_sources", metadata,
    _id(), _owner(),
    Column("origin",       Text, nullable=False),
    Column("title",        Text, nullable=False),
    Column("location",     Text),                     # url or path
    Column("raw_text",     Text, nullable=False),     # the document as it was
    Column("content_hash", Text, nullable=False),
    Column("priority",     SmallInteger, nullable=False),   # 1 = current documents, 2 = old ones; lower wins
    Column("imported_at",  TIMESTAMP(timezone=True), nullable=False, server_default=text("now()")),
    *_stamps(),
    UniqueConstraint("user_id", "content_hash", name="uq_obraz_sources_hash"),
)

obraz_items = Table(
    "obraz_items", metadata,
    _id(), _owner(),
    Column("type",            Text, nullable=False),
    Column("name",            Text, nullable=False),
    Column("brand",           Text),
    Column("state",           Text, nullable=False, server_default=text("'owned'")),
    Column("condition",       Text),
    Column("color",           Text),                  # the shade or pattern, as written
    Column("color_category",  Text),                  # COLOR_CATEGORIES code
    Column("seasons",         ARRAY(Text), nullable=False, server_default=text("'{}'::text[]")),
    Column("places",          ARRAY(Text), nullable=False, server_default=text("'{}'::text[]")),   # PLACES codes
    Column("purchase_price",  Numeric(12, 2)),
    Column("currency",        Text, nullable=False, server_default=text("'RUB'")),
    Column("purchase_rate",   Numeric(14, 6)),               # rubles per unit on the purchase day
    Column("purchase_rate_date", Date),
    Column("purchased_on",    Date),
    Column("wear_notes",      Text),
    Column("care_notes",      Text),
    Column("cat_risk",        ARRAY(Text), nullable=False, server_default=text("'{}'::text[]")),
    Column("why_this",        Text),
    Column("usage_notes",     Text),
    Column("availability",    Text),
    Column("priority",        SmallInteger),
    Column("photo_public_id", Text),
    Column("notes",           Text),
    Column("composition",     Text),
    Column("volume",          Text),                  # as written, with its unit
    Column("opened_on",       Date),
    Column("expires_on",      Date),
    _texts("areas"),                                  # hair, face, body, hands …
    Column("usage_frequency", Text),
    Column("routine_order",   SmallInteger),
    Column("uses_per_pack",   SmallInteger),          # how many routine steps a pack lasts, by her estimate
    Column("purchase_no",     Integer),               # number in the shopping plan; unique per owner
    Column("size",            Text),
    Column("material",        Text),
    Column("role",            Text),
    Column("replace_when",    Text),
    Column("sale_price",      Numeric(12, 2)),        # asked for a thing being sold (condition «selling»)
    Column("sale_currency",   Text, nullable=False, server_default=text("'RUB'")),
    Column("sale_where",      Text),                  # where it is listed, as the owner names it
    _object("attrs"),
    _trust(), _source(),
    *_stamps(),
)

obraz_item_links = Table(
    "obraz_item_links", metadata,
    _id(), _owner(),
    Column("item_id",    BigInteger, ForeignKey("obraz_items.id", ondelete="CASCADE"), nullable=False),
    Column("shop",       Text),
    Column("url",        Text, nullable=False),
    Column("price",      Numeric(12, 2)),
    Column("currency",   Text, nullable=False, server_default=text("'RUB'")),
    Column("checked_on", Date),                      # date of that price
    Column("promo_until", Date),                     # the price is a promotion until this day
    *_verdict(),
    _trust(), _source(),
    *_stamps(),
)

obraz_item_analogs = Table(
    "obraz_item_analogs", metadata,
    Column("item_id",        BigInteger, ForeignKey("obraz_items.id", ondelete="CASCADE"), primary_key=True),
    Column("analog_item_id", BigInteger, ForeignKey("obraz_items.id", ondelete="CASCADE"), primary_key=True),
    _owner(),
    *_verdict(),
    Column("price",      Numeric(12, 2)),
    Column("currency",   Text, nullable=False, server_default=text("'RUB'")),
    Column("price_date", Date),
    Column("shop",       Text),
    *_stamps(),
)

obraz_routines = Table(
    "obraz_routines", metadata,
    _id(), _owner(),
    Column("name",        Text, nullable=False),
    Column("steps",       ARRAY(Text), nullable=False, server_default=text("'{}'::text[]")),
    Column("periodicity", Text),
    Column("notes",       Text),
    Column("schedule_kind", Text),
    Column("every_n_days",  Integer),
    Column("condition",     Text),
    # [{order, text, item_id?}]; `steps` above mirrors the texts for the previous code version
    Column("step_list",     JSONB, nullable=False, server_default=text("'[]'::jsonb")),
    _object("attrs"),
    _trust(), _source(),
    *_stamps(),
)

obraz_profile = Table(
    "obraz_profile", metadata,
    _id(), _owner(),
    Column("section", Text, nullable=False),
    Column("content", Text, nullable=False, server_default=text("''")),
    Column("entries", ARRAY(Text), nullable=False, server_default=text("'{}'::text[]")),
    _object("attrs"),
    _trust(), _source(),
    *_stamps(),
    UniqueConstraint("user_id", "section", name="uq_obraz_profile_section"),
)

obraz_measure_types = Table(
    "obraz_measure_types", metadata,
    _id(),
    Column("user_id",  Text),                         # NULL = common type, visible to every owner
    Column("name",     Text, nullable=False),
    Column("unit",     Text, nullable=False),
    Column("position", Integer, nullable=False, server_default=text("1000")),
    *_stamps(),
)

body_measurements = Table(
    "body_measurements", metadata,
    _id(), _owner(),
    Column("measured_on", Date, nullable=False),
    Column("type_id",     BigInteger, ForeignKey("obraz_measure_types.id", ondelete="RESTRICT")),
    Column("value",       Numeric(7, 2), nullable=False),
    Column("note",        Text),
    Column("metric",      Text),                      # replaced by type_id, kept so a rollback still works
    Column("unit",        Text),                      # same
    Column("date_precision", Text, nullable=False, server_default=text("'exact'")),
    _trust(), _source(),
    *_stamps(),
    UniqueConstraint("user_id", "measured_on", "type_id", name="uq_body_measurements_type_day"),
)

obraz_guides = Table(
    "obraz_guides", metadata,
    _id(), _owner(),
    Column("title",      Text, nullable=False),
    Column("body_md",    Text, nullable=False),
    _texts("tags"),
    Column("category",   Text),
    Column("item_id",    BigInteger, ForeignKey("obraz_items.id", ondelete="SET NULL")),
    Column("routine_id", BigInteger, ForeignKey("obraz_routines.id", ondelete="SET NULL")),
    _source(),
    _trust(),
    _texts("images"),                                 # reserved for photos
    _object("attrs"),
    *_stamps(),
)

obraz_looks = Table(
    "obraz_looks", metadata,
    _id(), _owner(),
    Column("title",    Text, nullable=False),
    Column("scenario", Text),
    _texts("seasons"),
    Column("weather",  Text),
    Column("notes",    Text),
    _object("attrs"),
    _trust(),
    _source(),
    *_stamps(),
)

# an entry is bound by item_id, by purchase_no (resolved when read) or is only free text
obraz_look_items = Table(
    "obraz_look_items", metadata,
    _id(), _owner(),
    Column("look_id",     BigInteger, ForeignKey("obraz_looks.id", ondelete="CASCADE"), nullable=False),
    Column("item_id",     BigInteger, ForeignKey("obraz_items.id", ondelete="SET NULL")),
    Column("purchase_no", Integer),
    Column("free_text",   Text),
    Column("position",    Integer, nullable=False, server_default=text("0")),
    *_stamps(),
)

# Changes an agent made over the MCP write token (#414, migration e5a7c9b1d346; more actions #432, b4d6f8a0c2e3;
# target_uncount #441, f1a3c5e7b9d2; item_state, wear_add, link_add, link_change, routine_add, routine_change #443,
# d8f0b2c4e6a9; guide_add, guide_change, service_add, service_change #452, d9e1f3a5b7c2):
# `before` is what the undo puts back, null when the change created the row. The undo works only on these rows, once,
# for 7 days.
MCP_WRITE_ACTIONS = ("wishlist_add", "target_change", "target_count", "look_add", "condition_set",
                     "item_add", "item_edit", "item_bought", "profile_change", "measurement_add", "target_add", "look_change",
                     "target_uncount", "item_state", "wear_add", "link_add", "link_change", "routine_add",
                     "routine_change", "guide_add", "guide_change", "service_add", "service_change")
obraz_mcp_writes = Table(
    "obraz_mcp_writes", metadata,
    _id(), _owner(),
    Column("action",     Text, nullable=False),
    Column("ref_id",     BigInteger, nullable=False),
    Column("item_id",    BigInteger),
    Column("before",     JSONB),
    Column("undone_at",  TIMESTAMP(timezone=True)),
    *_stamps(),
)

# The wear log: one row per thing and day, so marking twice on one day changes nothing (migration f2b4d6e8a013).
# `look_id`: the thing was marked through a whole look; the row stays if the look goes.
obraz_wears = Table(
    "obraz_wears", metadata,
    _id(), _owner(),
    Column("item_id", BigInteger, ForeignKey("obraz_items.id", ondelete="CASCADE"), nullable=False),
    Column("worn_on", Date, nullable=False),
    Column("look_id", BigInteger, ForeignKey("obraz_looks.id", ondelete="SET NULL")),
    *_stamps(),
    UniqueConstraint("user_id", "item_id", "worn_on", name="uq_obraz_wears_item_day"),
)

# a step of a care routine done on a day: the history of the care, and the count of uses of the thing the step names
obraz_care_marks = Table(
    "obraz_care_marks", metadata,
    _id(), _owner(),
    Column("routine_id", BigInteger, ForeignKey("obraz_routines.id", ondelete="CASCADE"), nullable=False),
    Column("step_order", SmallInteger, nullable=False),
    Column("item_id", BigInteger, ForeignKey("obraz_items.id", ondelete="SET NULL")),
    Column("done_on", Date, nullable=False),
    *_stamps(),
    UniqueConstraint("user_id", "routine_id", "step_order", "done_on", name="uq_obraz_care_marks_step_day"),
)

obraz_import_staging = Table(
    "obraz_import_staging", metadata,
    _id(), _owner(),
    _source(nullable=False),
    Column("source_ref",    Text),                    # section / paragraph of the document
    Column("target_type",   Text, nullable=False),
    _object("payload"),
    Column("confidence",    Numeric(4, 3)),
    _trust("needs_check"),
    Column("status",        Text, nullable=False, server_default=text("'pending'")),
    Column("notes",         Text),
    Column("fragment_hash", Text, nullable=False),
    Column("error",         Text),
    Column("result_id",     BigInteger),
    Column("legacy_of",     BigInteger),
    Column("exclude_reason", Text),
    *_stamps(),
    UniqueConstraint("source_id", "fragment_hash", name="uq_obraz_import_staging_fragment"),
)

# A point of the wardrobe plan: how many of something the owner wants. `category` is its name. `type`: the part of
# the Atelier (ITEM_TYPES), none for an old imported one. `import_key`: the name the import knows it by, frozen at
# the first change by hand; `removed_at`: removed by the owner, the import does not bring it back (b916c3e8d2f4).
obraz_targets = Table(
    "obraz_targets", metadata,
    _id(), _owner(),
    Column("category",   Text, nullable=False),
    Column("spec",       Text),
    Column("target_qty", Integer, nullable=False),
    Column("note",       Text),
    Column("type",       Text),
    Column("import_key", Text),
    Column("removed_at", TIMESTAMP(timezone=True)),
    _object("attrs"),
    _trust(),
    _source(),
    *_stamps(),
)

# What counts towards a target: its things, named one by one. Whether a thing is at hand or still to be bought
# is read from the item itself. `manual`: set by the owner in the Atelier, a reload of the links file keeps it;
# `excluded`: the owner took the thing out, the row only stops a reload from bringing it back (migration a705e46d4172).
obraz_target_links = Table(
    "obraz_target_links", metadata,
    _id(), _owner(),
    Column("target_id", BigInteger, ForeignKey("obraz_targets.id", ondelete="CASCADE"), nullable=False),
    Column("item_id",   BigInteger, ForeignKey("obraz_items.id", ondelete="CASCADE"), nullable=False),
    Column("qty",       Integer, nullable=False),
    Column("position",  Integer, nullable=False, server_default=text("0")),
    Column("manual",    Boolean, nullable=False, server_default=text("false")),
    Column("excluded",  Boolean, nullable=False, server_default=text("false")),
    *_stamps(),
    UniqueConstraint("target_id", "item_id", name="uq_obraz_target_links_pair"),
)

obraz_services = Table(
    "obraz_services", metadata,
    _id(), _owner(),
    Column("kind",        Text, nullable=False),
    Column("name",        Text, nullable=False),
    Column("url",         Text),
    Column("address",     Text),
    Column("price_note",  Text),
    Column("valid_until", Date),
    Column("status",      Text, nullable=False, server_default=text("'found'")),
    Column("notes",       Text),
    _object("attrs"),
    _trust(),
    _source(),
    *_stamps(),
)


# Central bank rates: public data without an owner, hence a metadata of its own.
shared_metadata = MetaData()

obraz_rates = Table(
    "obraz_rates", shared_metadata,
    Column("currency",   Text, primary_key=True),
    Column("on_date",    Date, primary_key=True),
    Column("rate",       Numeric(14, 6), nullable=False),
    Column("fetched_at", TIMESTAMP(timezone=True), nullable=False, server_default=text("now()")),
)
