"""What is never taken from a chat export (#389). All names and facts are fictional."""
import pytest

from core.import_filters import drop_reason


@pytest.mark.parametrize("text", [
    "сдала анализы на ИППП", "лечит молочницу", "нашли ВПЧ", "ходит к гинекологу", "болят половые органы",
    "сдавала мазок на инфекции", "анализ показал инфекцию", "пьёт противозачаточные", "про секс с бывшим",
    "низкое либидо", "киста яичника", "Игорь просил её сдать анализы", "справки и анализы для мужчины",
    "сбился менструальный цикл", "сбился цикл уже неделю", "перед месячными злится", "при ПМС раздражительна", "задержка месячных",
])
def test_sexual_life_and_health_are_dropped(text):
    assert drop_reason(text, text) == "sexual"


@pytest.mark.parametrize("text", [
    "Маша родилась 3 марта", "у Игоря др 5.11", "родился в 1990 году", "Маше 27 лет", "Кай 30 лет",
    "ему уже 41 год", "27-летняя соседка", "исполнилось 30", "фамилия Пончикова", "зовут Пончик Иван Петрович",
    "паспорт 4510 123456", "СНИЛС 123-456-789 00", "номер договора 778899", "Игорь (прозвище Пончик, 23 года) рядом",
    "ему около 30 лет", "кот, предположительно 8-10 лет", "а мне в 26 лет это зачем", "живёт на Лесной, кв. 9",
])
def test_birth_dates_age_full_names_and_documents_are_dropped(text):
    assert drop_reason(text, text) == "identity"


@pytest.mark.parametrize("text", [
    "любит зелёный чай", "родилась в Казани", "в 19 лет переехала в другой город", "занимается таро 5 лет",
    "Вместе 5 лет с Игорем", "на день рождения хочет торт", "считает сексизм отвратительным", "аллергия на орехи",
    "получает паспорт на кота", "Рождество 2029 встречали у моря", "около 5 лет назад переехала",
    "сдала анализы на ферритин", "знает Игоря 12 лет", "месячные расходы на кота растут", "цикл статей про котов",
])
def test_ordinary_facts_are_kept(text):
    assert drop_reason(text, text) is None


def test_the_quote_is_checked_too_and_must_exist():
    assert drop_reason("боится врачей", "боюсь гинеколога") == "sexual"
    assert drop_reason("хочет умереть", "") == "self_harm"
    assert drop_reason("любит чай", "люблю чай", quote_found=False) == "no_quote"
    assert drop_reason("любит чай", "  ") == "no_quote"


def test_screen_keeps_what_passes_and_counts_the_rest_by_reason():
    from core.import_filters import screen, summary

    rows = [("любит чай", "люблю чай"), ("лечит молочницу", "лечу"), ("Маше 27 лет", "27"), ("любит кофе", ""), ("хочет умереть", "хочу умереть")]
    kept, dropped = screen(rows, fact=lambda r: r[0], quote=lambda r: r[1])
    assert kept == [rows[0]] and dict(dropped) == {"sexual": 1, "identity": 1, "no_quote": 1, "self_harm": 1}
    assert summary(dropped) == "4 (self_harm: 1, sexual: 1, identity: 1, no_quote: 1)"
    assert summary(screen([], fact=lambda r: r, quote=lambda r: r)[1]) == "0 (self_harm: 0, sexual: 0, identity: 0, no_quote: 0)"
