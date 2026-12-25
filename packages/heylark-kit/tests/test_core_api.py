"""The module's client of the core API: never raises, answers None / False when the core cannot."""
import httpx
import pytest

from heylark_kit.core_api import CoreClient


def _client(answer):
    return CoreClient("http://core.test", "token", "atelier", transport=httpx.MockTransport(answer))


async def test_owner_reads_a_sane_offset():
    client = _client(lambda r: httpx.Response(200, json={"tz_offset": 3, "city": " Город "}))
    assert await client.owner(1) == {"tz_offset": 3, "city": "Город"}


@pytest.mark.parametrize("answer", [lambda r: httpx.Response(500), lambda r: httpx.Response(200, json=[1]),
                                    lambda r: httpx.Response(200, json={"tz_offset": 99})])
async def test_a_bad_answer_is_nothing(answer):
    assert await _client(answer).owner(1) is None


async def test_an_unconfigured_core_is_not_called():
    assert await CoreClient("", "", "atelier").notify(1, "text") is False


def test_a_module_name_is_checked():
    with pytest.raises(ValueError):
        CoreClient("http://core.test", "token", "../x")
