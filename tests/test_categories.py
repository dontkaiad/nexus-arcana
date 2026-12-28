"""#539: один источник категорий. Без вызовов модели."""
from __future__ import annotations

import re
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import text

from core import categories

ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.parametrize("raw", ["Жильё", "Жилье", "🏠 Жильё", "🏠 Жилье", "Дом", "жильё"])
def test_home_is_found_under_every_spelling(raw):
    assert categories.find(raw) is categories.get("home")
    # и в старом справочнике («Жилье» без ё), и в новом
    for codes in (["💳 Прочее", "🏠 Жилье"], ["Прочее", "Дом"]):
        assert categories.match_code(codes, raw) == codes[1]


def test_former_names_still_resolve():
    assert categories.find("🤖 Боты").name == categories.find("Разработка").name == "Проекты"
    assert categories.match_code(["Прочее", "Разработка"], "Проекты") == "Разработка"
    assert categories.find("👥 Люди").name == "Люди"
    assert categories.label("🏠 Жильё") == "Дом" and categories.label("🍔 Чего-то") == "Чего-то"


async def test_home_chore_gets_the_home_category_in_the_old_dictionary():
    """Регрессия: справочник держит «Жилье», модель отвечает «Жильё» → раньше уходило в «Прочее»."""
    from core.repos import pg_tasks_repo as repo
    old = {"💳 Прочее": 1, "🏠 Жилье": 2}
    with patch.object(repo, "_category_id", old):
        for said in ("🏠 Жильё", "Дом"):
            assert repo._match(old, said, "💳 Прочее") == 2 and repo._match_code(old, said) == "🏠 Жилье"


def test_unknown_category_is_counted_not_silently_replaced(caplog):
    from core.repos import pg_tasks_repo as repo
    codes = {"💳 Прочее": 1}
    before = categories.unknown["tasks"]
    with patch.object(repo, "_category_id", codes):
        assert repo._match(codes, "Такой нет", "💳 Прочее") == 1
    assert categories.unknown["tasks"] == before + 1
    assert "unknown category" in caplog.text and "Такой нет" not in caplog.text


async def test_classifier_answers_only_with_a_task_category():
    from core import classifier
    for answer, want in (("Жильё", "Дом"), ("боты", "Проекты"), ("Бьюти", "Ателье"), ("Гардероб", "Ателье"),
                         ("Продукты", "Дом"), ("Кафе/Доставка", "Дорога и доставки"), ("Привычки", "Прочее"),
                         ("чепуха", "Прочее")):
        with patch("core.classifier.ask_claude", AsyncMock(return_value=answer)):
            assert await classifier._haiku_task_category("что-то") == want, answer


def test_task_list_is_the_owners_twelve():
    assert categories.task_names() == [
        "Дом", "Коты", "Ателье", "Здоровье", "Работа", "Проекты", "Личный бренд", "Документы и деньги", "Люди",
        "Дорога и доставки", "Хобби и учёба", "Прочее"]
    assert set(categories.task_names()) == {c.name for c in categories.CATEGORIES if "tasks" in c.domains}


@pytest.mark.parametrize("raw,task,elsewhere", [
    ("💅 Бьюти", "Ателье", "Бьюти"), ("👗 Гардероб", "Ателье", "Гардероб"), ("🍜 Продукты", "Дом", "Продукты"),
    ("💻 Подписки", "Документы и деньги", "Подписки"), ("🚕 Транспорт", "Дорога и доставки", "Транспорт"),
    ("📚 Хобби/Учеба", "Хобби и учёба", "Хобби и учёба"),
])
def test_merged_for_tasks_stays_separate_in_lists_and_money(raw, task, elsewhere):
    assert categories.find(raw, "tasks").name == task
    assert categories.find(raw).name == elsewhere and categories.label(raw) == elsewhere
    assert categories.find(raw, "finance").stored == raw.replace("💻 Подписки", "💻 Подписки")


def test_task_prompt_and_picker_offer_no_money_only_categories():
    from core import classifier
    line = next(l for l in classifier._CATEGORY_SYSTEM.splitlines() if l.startswith("Категории: "))
    offered = [x.strip() for x in line.removeprefix("Категории: ").split(",")]
    assert offered == categories.task_names()
    assert not {"Зарплата", "Привычки", "Подписки", "Боты", "Кафе/Доставка", "Бьюти", "Гардероб", "Продукты"} & set(offered)
    for answer in re.findall(r"→ ([^\n]+)", classifier._CATEGORY_SYSTEM):
        assert answer.strip() in offered, answer


def _sources():
    for part in ("core", "nexus", "arcana", "zarya", "miniapp/backend"):
        yield from (ROOT / part).rglob("*.py")
    yield from (ROOT / "miniapp/frontend/src").rglob("*.js*")


#: «category»: "…" в промптах и коде и ответ примера «→ 🏠 Жильё»
_NAMED = (re.compile(r'''["']?category["']?\s*[:=]\s*["']([^"'{}<>|]+)["']'''),
          re.compile("→ ((?:" + "|".join(sorted({c.emoji for c in categories.CATEGORIES} | {"🧹", "💄", "🔧", "🤖", "👥"}))
                     + ")\ufe0f? [А-ЯЁ][а-яё]+(?:/[А-ЯЁ][а-яё]+)?)"))
#: значения «category», которые не из этого словаря: статьи доходов и практики, разделы памяти, служебные слова
_OTHER = {"расход", "доход", "практика", "импульсивные", "фриланс", "подарок", "возврат/кэшбэк", "продажа", "остальное",
          "лимит", "покупки", "инвентарь", "бюджет", "бюджет на жизнь", "работы", "быт", "разовые", "фикс"}


def test_no_prompt_or_screen_names_a_category_absent_from_the_source():
    bad = set()
    for path in _sources():
        if "memory" in path.name or "people" in path.name or "grimoire" in path.name.lower() or "works" in path.name:
            continue                                   # свои словари: память (#491), гримуар, работы Арканы
        src = path.read_text()
        for pattern in _NAMED:
            for value in pattern.findall(src):
                found = categories.find(value)
                former = found and categories.fold(value) in {categories.fold(a) for a in found.aliases}
                if former or (not found and re.match(r"[\U0001F300-\U0001FAFF]", value)
                              and categories.fold(value) not in _OTHER):
                    bad.add(f"{path.relative_to(ROOT)}: {value}")
    assert not bad, sorted(bad)


def test_every_task_and_list_category_has_an_icon():
    js = (ROOT / "miniapp/frontend/src/nexus/categoryIcons.js").read_text()
    keys = set(re.findall(r"'([^']+)':", js))
    missing = [c.name for c in categories.CATEGORIES if c.domains & {"tasks", "lists"} and c.name not in keys]
    assert not missing


def test_finance_values_are_unchanged():
    from core.config import FINANCE_CATEGORIES
    from core.list_manager import CATEGORY_TO_FINANCE
    assert set(CATEGORY_TO_FINANCE.values()) <= set(FINANCE_CATEGORIES)
    assert {c.stored for c in categories.of("finance")} <= set(FINANCE_CATEGORIES)


@pytest.mark.parametrize("name", ["чапман дьюти фри", "Chapman Brown", "Lost Mary 5000", "lostmary", "электронка", "две электронки", "одноразка", "кока-кола", "Coca-Cola 0,5", "пепси-кола", "ред-булл", "пачка табака", "кола", "Cola 1,5 л", "сигареты", "пачка сигарет", "энергетик", "2 банки adrenaline"])
def test_a_habit_in_shopping_is_habits_and_is_paid_as_habits(name):
    from core.lists_parser import normalize_buy_item
    from core.list_manager import CATEGORY_TO_FINANCE
    item = normalize_buy_item({"name": name, "category": "🍜 Продукты"})
    assert item["category"] == "🚬 Привычки"
    assert CATEGORY_TO_FINANCE[item["category"]] == "🚬 Привычки"


@pytest.mark.parametrize("name", ["одноразовые перчатки", "одноразовая посуда", "электронные весы", "электронная книга", "кошачьи стики", "лакомство стики коту", "крабовые стики", "стики для кота", "цыпленок табака", "цыплёнок табака", "руккола", "колода карт", "кольцо", "виноград", "шоколад", "школьная тетрадь", "кол осиновый"])
def test_words_that_only_look_like_habits(name):
    assert not categories.is_habit(name)


def test_inventory_hints_name_real_list_categories():
    from nexus.handlers.lists import _CATEGORY_HINTS
    assert set(_CATEGORY_HINTS.values()) <= set(categories.list_values(care=True))


def test_move_script_lists_and_applies_only_what_the_rules_name():
    from core.db import get_engine
    from scripts import categories_move as move
    with get_engine().begin() as c:
        c.execute(text("DELETE FROM nexus_lists WHERE user_id = 'u-cat'"))
        c.execute(text("DELETE FROM nexus_budget WHERE user_id = 'u-cat'"))
        for name, cat, status in (("кола", "🍜 Продукты", "not_started"), ("порошок", "💳 Прочее", "not_started"),
                                  ("хлеб", "🍜 Продукты", "not_started"), ("энергетик", "🍜 Продукты", "done")):
            c.execute(text("INSERT INTO nexus_lists (name, category, status, list_type, user_id) "
                           "VALUES (:n, :c, :s, 'покупки', 'u-cat')"), {"n": name, "c": cat, "s": status})
        for desc in ("энергетик", "молоко"):
            c.execute(text("INSERT INTO nexus_budget (description, amount, category, type_, user_id) "
                           "VALUES (:d, 1, '🍜 Продукты', '💸 Расход', 'u-cat')"), {"d": desc})
    try:
        with get_engine().begin() as c:
            found = {(m.table, m.title, m.new) for m in move.plan(c)}
            assert {("nexus_lists", "кола", "habits"), ("nexus_lists", "порошок", "home"),
                    ("nexus_budget", "энергетик", "habits")} <= found
            assert not {t for _, t, _ in found} & {"хлеб", "молоко"}
            move.apply(c, [m for m in move.plan(c) if m.title == "энергетик"])
            paid = c.execute(text("SELECT category FROM nexus_budget WHERE user_id='u-cat' AND description='энергетик'"))
            assert paid.scalar_one() == "🚬 Привычки"
    finally:
        with get_engine().begin() as c:
            c.execute(text("DELETE FROM nexus_lists WHERE user_id = 'u-cat'"))
            c.execute(text("DELETE FROM nexus_budget WHERE user_id = 'u-cat'"))


@pytest.mark.parametrize("title,key", [
    ("помыть плиту", "home"), ("получить справку", "documents"), ("оплатить квитанцию", "documents"),
    ("позвонить Ане", "people"), ("купить корм коту", "cats"), ("поменять воду котам", "cats"), ("постричь котов", "cats"), ("подумать о вечном", None),
    ("сходить на котельную экскурсию", None), ("записаться к дерматологу", "health"), ("гинеколог", "health"),
    ("позвонить в клинику", "health"), ("пройти диагностику", "health"), ("справка от врача", "health"),
    ("записаться на маникюр", "atelier"), ("сделать маску", "atelier"), ("покрасить волосы", "atelier"),
    ("купить крем", "atelier"), ("отдать платье на пошив", "atelier"), ("зайти в банк", "documents"),
    ("вернуть долг", "documents"), ("открыть банку", None), ("долго думать", None), ("забрать посылку", "road"),
    ("позвонить ортопеду", "health"), ("написать педиатру", "health"), ("позвонить флебологу", "health"),
    ("записаться к аллергологу", "health"), ("сходить к физиотерапевту", "health"), ("к зубному", "health"),
    ("сделать рентген", "health"), ("сдать кровь", "health"), ("купить зубную пасту", None),
])
def test_move_rules_for_tasks(title, key):
    from scripts.categories_move import _guess
    assert _guess(title) == key


def test_open_other_tasks_are_all_listed_and_the_owner_names_the_rest():
    from core.db import get_engine
    from scripts import categories_move as move
    with get_engine().begin() as c:
        status = c.execute(text("SELECT id FROM task_status WHERE code = 'Not started'")).scalar_one()
        other = c.execute(text("SELECT id FROM task_category WHERE code = 'Прочее'")).scalar_one()
        c.execute(text("DELETE FROM tasks WHERE user_id = 'u-cat'"))
        ids = [c.execute(text("INSERT INTO tasks (title, status_id, category_id, user_id) VALUES (:t, :s, :c, 'u-cat') "
                              "RETURNING id"), {"t": t, "s": status, "c": other}).scalar_one()
               for t in ("подумать о вечном", "помыть плиту")]
    try:
        with get_engine().begin() as c:
            found = {m.id: m.new for m in move.plan(c) if m.id in ids and m.table == "tasks"}
        assert found == {ids[0]: None, ids[1]: "home"}
        move.main(["--apply", "--set", f"tasks:{ids[0]}=hobby"])
        with get_engine().connect() as c:
            codes = dict(c.execute(text("SELECT t.id, k.code FROM tasks t JOIN task_category k ON k.id = t.category_id "
                                        "WHERE t.user_id = 'u-cat'")).all())
        assert codes == {ids[0]: "Хобби и учёба", ids[1]: "Дом"}
    finally:
        with get_engine().begin() as c:
            c.execute(text("DELETE FROM tasks WHERE user_id = 'u-cat'"))


def test_apply_touches_only_what_was_seen_checks_the_domain_and_can_be_undone(capsys):
    from core.db import get_engine
    from scripts import categories_move as move
    with get_engine().begin() as c:
        c.execute(text("DELETE FROM nexus_lists WHERE user_id = 'u-cat'"))
        cola, soap = [c.execute(text("INSERT INTO nexus_lists (name, category, status, list_type, user_id) VALUES "
                                     "(:n, :c, 'not_started', 'покупки', 'u-cat') RETURNING id"), {"n": n, "c": k}).scalar_one()
                      for n, k in (("кола", "🍜 Продукты"), ("порошок", "💳 Прочее"))]

    def now():
        with get_engine().connect() as c:
            return dict(c.execute(text("SELECT id, category FROM nexus_lists WHERE user_id = 'u-cat'")).all())

    try:
        with pytest.raises(SystemExit, match="is not a category of nexus_lists"):
            move.main(["--apply", "--only", f"nexus_lists:{soap}", "--set", f"nexus_lists:{soap}=atelier"])
        assert now() == {cola: "🍜 Продукты", soap: "💳 Прочее"}
        capsys.readouterr()
        move.main(["--apply", "--only", f"nexus_lists:{cola}"])
        assert now() == {cola: "🚬 Привычки", soap: "💳 Прочее"}
        undo = capsys.readouterr().out.split("--restore '")[1].split("'")[0]
        move.main(["--restore", undo])
        assert now() == {cola: "🍜 Продукты", soap: "💳 Прочее"}
    finally:
        with get_engine().begin() as c:
            c.execute(text("DELETE FROM nexus_lists WHERE user_id = 'u-cat'"))


def _migration(name):
    import importlib.util
    spec = importlib.util.spec_from_file_location("m_" + name[:12], ROOT / "alembic/versions" / name)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_downgrade_gives_merged_tasks_their_former_category(monkeypatch):
    """Миграцию гоняем в откатываемой транзакции: вниз, дела в прежних категориях, вверх, снова вниз."""
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    from core.db import get_engine
    migration, later = _migration("b1d3f5a7c9e2_task_categories.py"), _migration("e1a3c5d7f9b2_projects_category.py")
    merged = [old for old, _ in migration.MERGED] + ["🤖 Боты", "🚕 Транспорт"]

    with get_engine().connect() as c:
        outer = c.begin()
        try:
            for module in (migration, later):
                monkeypatch.setattr(module, "op", Operations(MigrationContext.configure(c)))
            category = "SELECT id FROM task_category WHERE code = :c"

            def codes():
                return dict(c.execute(text("SELECT t.title, k.code FROM tasks t JOIN task_category k "
                                           "ON k.id = t.category_id WHERE t.user_id = 'u-mig'")).all())

            later.downgrade()
            migration.downgrade()
            status = c.execute(text("SELECT id FROM task_status WHERE code = 'Not started'")).scalar_one()
            for code in merged:
                c.execute(text("INSERT INTO tasks (title, status_id, category_id, user_id) VALUES "
                               f"(:t, :s, ({category}), 'u-mig')"), {"t": code, "s": status, "c": code})
            before = codes()
            migration.upgrade()
            after = codes()
            assert after["💅 Бьюти"] == after["👗 Гардероб"] == "Ателье" and after["🍜 Продукты"] == "Дом"
            assert after["🍱 Кафе/Доставка"] == after["🚕 Транспорт"] == "Дорога и доставки"
            assert {categories.label(name) for name in after.values()} <= set(categories.task_names())
            # дело с запомненной категорией по-прежнему удаляется
            c.execute(text("DELETE FROM tasks WHERE user_id = 'u-mig' AND title = '🚬 Привычки'"))
            del before["🚬 Привычки"]
            # переложенное руками после миграции откат не трогает
            c.execute(text(f"UPDATE tasks SET category_id = ({category}) WHERE user_id = 'u-mig' AND title = :t"),
                      {"c": "Работа", "t": "💰 Зарплата"})
            migration.downgrade()
            assert codes() == {**before, "💰 Зарплата": "💳 Прочее"}
        finally:
            outer.rollback()


@pytest.mark.parametrize("both", [False, True])
def test_development_becomes_projects_and_keeps_its_tasks(monkeypatch, both):
    """Дела остаются в переименованной строке, а если «Проекты» уже есть, переезжают в неё."""
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    from core.db import get_engine
    migration = _migration("e1a3c5d7f9b2_projects_category.py")
    with get_engine().connect() as c:
        outer = c.begin()
        try:
            monkeypatch.setattr(migration, "op", Operations(MigrationContext.configure(c)))
            migration.downgrade()
            c.execute(text("INSERT INTO tasks (title, status_id, category_id, user_id) SELECT 'фича', s.id, k.id, 'u-mig' "
                           "FROM task_status s, task_category k WHERE s.code = 'Not started' AND k.code = 'Разработка'"))
            if both:
                c.execute(text("INSERT INTO task_category (code) VALUES ('Проекты')"))

            def now():
                return c.execute(text("SELECT k.code FROM tasks t JOIN task_category k ON k.id = t.category_id "
                                      "WHERE t.user_id = 'u-mig'")).scalars().all()

            migration.upgrade()
            assert now() == ["Проекты"]
            assert not c.execute(text("SELECT 1 FROM task_category WHERE code = 'Разработка'")).all()
            migration.downgrade()
            assert now() == ["Разработка"]
        finally:
            outer.rollback()


def test_the_dictionary_after_migrations_is_the_source():
    """Каждая строка справочника задач — известная категория, и каждая категория задач в нём есть."""
    from core.db import get_engine
    with get_engine().connect() as c:
        codes = {r[0] for r in c.execute(text("SELECT code FROM task_category"))}
    assert set(categories.task_names()) <= codes
    assert all(categories.find(code) and categories.label(code) == code for code in codes), codes


@pytest.mark.parametrize("said,on_card", [("🕯️ Расходники", "🕯️ Расходники"), ("🚬 Привычки", "Прочее"), ("💅 Бьюти", "Ателье")])
async def test_the_task_card_keeps_the_category_that_asks_about_practice(said, on_card):
    """Категория практики на карточке такая же, какая ляжет в базу: вопроса «для практики?» больше нет."""
    from nexus.handlers import tasks
    data = {"title": "купить благовония", "category": said, "priority": "Важно", "user_id": "u-cat"}
    message = AsyncMock()
    message.from_user.id = 990539
    with patch.object(tasks, "_do_save_task", AsyncMock()):
        await tasks.handle_task_parsed(message, data, original_text="купить благовония")
    assert data["category"] == on_card


@pytest.mark.parametrize("raw,domain,stored", [
    ("💳 Прочое", "lists", "💳 Прочее"), ("Прочое", "finance", "💳 Прочее"), ("жилье", "lists", "🏠 Жильё"),
    ("Дом", "finance", "🏠 Жильё"), ("Продукт", "lists", "🍜 Продукты"), ("📦 Разовые", "finance", "📦 Разовые"),
    ("🔒 Фикс", "finance", "🔒 Фикс"), ("💼 Фриланс", "finance", "💼 Фриланс"), ("", "lists", ""),
])
def test_what_may_be_written(raw, domain, stored):
    assert categories.checked(raw, domain) == stored


@pytest.mark.parametrize("raw,domain", [("👥 Люди", "finance"), ("Ателье", "lists"), ("Транспорт", "lists"), ("чепуха", "finance")])
def test_a_stranger_is_other_and_counted(raw, domain):
    before = categories.unknown[domain]
    assert categories.checked(raw, domain) == "💳 Прочее" and categories.unknown[domain] == before + 1


@pytest.mark.parametrize("name,said,want", [
    ("дырокол", "💳 Прочое", "📚 Хобби/Учеба"), ("блокнот", "", "📚 Хобби/Учеба"), ("нитки", "💳 Прочее", "📚 Хобби/Учеба"),
    ("иглы для шприца", "🏥 Здоровье", "🏥 Здоровье"), ("дверная ручка", "🏠 Жильё", "🏠 Жильё"), ("лампочка", "💳 Прочое", "💳 Прочее"),
])
def test_stationery_and_craft_are_hobby_only_when_nothing_better_is_said(name, said, want):
    from core.lists_parser import normalize_buy_item
    assert normalize_buy_item({"name": name, "category": said})["category"] == want


async def test_the_model_says_prochoe_and_prochee_is_written():
    """Регрессия: так в базе появилась категория «Прочое»."""
    from core import list_manager
    from core.db import get_engine
    with patch.object(list_manager, "_search_memory_for_prefs", AsyncMock(return_value="")):
        await list_manager.add_items([{"name": "лампочка", "category": "💳 Прочое"}], "🛒 Покупки", "☀️ Nexus", "u-typo")
    try:
        with get_engine().connect() as c:
            assert c.execute(text("SELECT category FROM nexus_lists WHERE user_id = 'u-typo'")).scalar_one() == "💳 Прочее"
    finally:
        with get_engine().begin() as c:
            c.execute(text("DELETE FROM nexus_lists WHERE user_id = 'u-typo'"))


async def test_money_takes_only_known_categories():
    from core.db import get_engine
    from core.repos.finance_repo import FinanceRepo
    await FinanceRepo().add(date="2026-12-01", amount=1, category="💳 Прочое", type_="💸 Расход", source="💳 Карта",
                            description="дырокол", user_id="u-typo")
    try:
        with get_engine().connect() as c:
            assert c.execute(text("SELECT category FROM nexus_budget WHERE user_id = 'u-typo'")).scalar_one() == "💳 Прочее"
    finally:
        with get_engine().begin() as c:
            c.execute(text("DELETE FROM nexus_budget WHERE user_id = 'u-typo'"))


def test_the_move_list_has_every_row_with_a_stray_category():
    from core.db import get_engine
    from scripts import categories_move as move
    with get_engine().begin() as c:
        for name, cat in (("дырокол", "💳 Прочое"), ("гвоздь", "Жилье"), ("штука", "👥 Люди"), ("свеча", "🕯️ Расходники")):
            c.execute(text("INSERT INTO nexus_lists (name, category, status, list_type, user_id) "
                           "VALUES (:n, :c, 'done', 'покупки', 'u-typo')"), {"n": name, "c": cat})
    try:
        with get_engine().connect() as c:
            found = {m.title: m.new for m in move.plan(c) if m.title in ("дырокол", "гвоздь", "штука", "свеча")}
        assert found == {"дырокол": "hobby", "гвоздь": "home", "штука": None}
    finally:
        with get_engine().begin() as c:
            c.execute(text("DELETE FROM nexus_lists WHERE user_id = 'u-typo'"))
