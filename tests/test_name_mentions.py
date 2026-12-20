"""tests/test_name_mentions.py — the quote decides which namesake a fact is about (#389). All names are fictional."""
from __future__ import annotations

import pytest

from core import name_mentions as nm

CARDS = [
    nm.Card(1, "Саша Пончик", ("Пончиков", "Саня Пончик")),            # no one-word alias with the first name
    nm.Card(2, "Александр Рыжиков", ("Саша", "Рыжиков", "Александр")),
    nm.Card(3, "Игорь Тучкин", ("Игорь", "Тучкин")),
    nm.Card(4, "Маша", ("сестра Саши",)),                              # a description, not her name
]


@pytest.mark.parametrize("word,form", [("пончик", "пончика"), ("пончик", "пончиком"), ("рыжиков", "рыжикову"),
                                       ("саша", "сашу"), ("тучкин", "тучкина"), ("белый", "белого")])
def test_case_forms_of_a_name_match(word, form):
    assert nm.inflects(form, word) and not nm.inflects(word + "ский", word)


def test_pet_forms_are_one_first_name_and_a_description_is_not_one():
    assert nm.bearers("Саша", CARDS) == nm.bearers("Шура", CARDS) == nm.bearers("Саней", CARDS) == {1, 2}


def test_a_quote_names_by_a_whole_name_or_a_surname_of_one_card():
    assert set(nm.named("вчера Саня Пончик опять опоздал", CARDS)) == {1}
    assert set(nm.named("отдала книгу Рыжикову", CARDS)) == {2}
    assert nm.named("Саша и Игорь гуляли", CARDS) == {}                # first names only


@pytest.mark.parametrize("quote,bound,expected", [
    ("Саша Пончик опаздывает", 2, ("rebind", [1])),                    # the other namesake, by the whole name
    ("Саша Пончик опаздывает", 1, ("ok", [])),
    ("Саша опаздывает", 2, ("bare", [1])),
    ("он опаздывает", 2, ("unnamed", [1])),
    ("Рыжиков и Саша Пончик спорят", 2, ("ok", [])),                   # both are named
    ("Игорь злится на Пончикова", 3, ("ok", [])),                      # a third person is mentioned
    ("он злится на Пончикова", 3, ("ask", [1])),                       # not a namesake: the owner decides
    ("он злится", 3, ("ok", [])),
])
def test_what_the_quote_says_about_the_binding(quote, bound, expected):
    assert nm.check(quote, bound, CARDS) == expected


# the father and a founder share a first name; the father's card does not even have it
_FATHER = nm.Card(1, "Папа", ("папа", "отец"))
_FOUNDER = nm.Card(2, "Саша", ("Acme",))


@pytest.mark.parametrize("quote, expected", [
    ("отца зовут Саша", [1]),
    ("отец Саша живёт у моря", [1]),
    ("Саша — мой папа", [1]),
    ("Саша позвал на работу", [2]),
    ("начальник Саша уволил", [2]),
    ("Саша из Acme звонил", [2]),
    ("Саша помог отцу с переездом", [2]),
    ("друг папы Саша приехал", [2]),
])
def test_a_kin_word_next_to_a_name_means_the_relative(quote, expected):
    assert nm.candidates("Саша", quote, [2], [_FATHER, _FOUNDER]) == expected


@pytest.mark.parametrize("quote, expected", [
    ("Саша позвал на работу", [2]),
    ("отец Саша звонил", [1]),
    ("Саша звонил", [2, 1]),
])
def test_two_namesakes_where_one_is_the_father(quote, expected):
    father = nm.Card(1, "Папа", ("папа", "Саша"))
    assert nm.candidates("Саша", quote, [2], [father, _FOUNDER]) == expected
