"""What is never taken from a chat export (#389). All names and facts are fictional."""
import pytest

from core.import_filters import drop_reason


@pytest.mark.parametrize("text", [
    "сдала анализы на ИППП", "лечит молочницу", "нашли ВПЧ", "ходит к гинекологу", "болят половые органы",
    "сдавала мазок на инфекции", "анализ показал инфекцию", "пьёт противозачаточные", "про секс с бывшим",
    "низкое либидо", "киста яичника", "Игорь просил её сдать анализы", "справки и анализы для мужчины",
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
    "сдала анализы на ферритин", "знает Игоря 12 лет",
])
def test_ordinary_facts_are_kept(text):
    assert drop_reason(text, text) is None


def test_the_quote_is_checked_too_and_must_exist():
    assert drop_reason("боится врачей", "боюсь гинеколога") == "sexual"
    assert drop_reason("хочет умереть", "") == "self_harm"
    assert drop_reason("любит чай", "люблю чай", quote_found=False) == "no_quote"
    assert drop_reason("любит чай", "  ") == "no_quote"
