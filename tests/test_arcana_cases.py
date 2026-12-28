"""The invented phrases of evals/arcana_cases.py stay well formed (ADR-0083). Nothing here calls a model."""
from evals.arcana_cases import CASES

OUTCOMES = {"reading", "ritual", "work", "work_done", "grimoire", "grimoire_find", "client", "client_look", "answer", "buy",
            "have", "remember", "nexus", "button", "ask"}


def test_forty_to_sixty_distinct_phrases_with_known_outcomes():
    assert 40 <= len(CASES) <= 60
    assert len({words.casefold() for words, _ in CASES}) == len(CASES)
    assert all(words.strip() and set(outcome.split("|")) <= OUTCOMES for words, outcome in CASES)
    assert OUTCOMES == {o for _, outcome in CASES for o in outcome.split("|")}
