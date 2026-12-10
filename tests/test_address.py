import asyncio

from svitlo_bot.address import (
    find_houses,
    find_streets,
    normalize_house,
    parse_address,
    street_variants,
)
from svitlo_bot.yasno import House, Street


class FakeYasno:
    streets = [Street(827, "вул. Старосільська"), Street(1246, "пров. Старосільський")]
    houses = [House(38975, "1"), House(38976, "1 Е"), House(38977, "16"), House(38978, "2")]

    def __init__(self):
        self.street_queries = []

    async def search_streets(self, query):
        self.street_queries.append(query)
        return [s for s in self.streets if query.lower() in s.name.lower()]

    async def search_houses(self, street_id, query):
        return [h for h in self.houses if h.name.startswith(query)]


def test_parse_address_variants():
    assert parse_address("Старосільська 1У") == parse_address("Старосільська, 1У")
    p = parse_address("ул. Старосельская 1 У")
    assert (p.street, p.house, p.kind) == ("Старосельская", "1 У", "вул")
    p = parse_address("вулиця 50-річчя Жовтня 5")
    assert (p.street, p.house) == ("50-річчя Жовтня", "5")
    assert parse_address("просто текст") is None


def test_normalize_house():
    assert normalize_house("1 у") == normalize_house("1-У") == "1У"
    assert normalize_house("1 E") == normalize_house("1 Е")  # latin vs cyrillic E
    assert normalize_house("буд. 12") == "12"


def test_street_variants_reach_ukrainian_spelling():
    assert "старосільська" in street_variants("Старосельская")


def test_find_street_prefers_requested_kind():
    yasno = FakeYasno()
    found = asyncio.run(find_streets(yasno, "Старосельская", "вул"))
    assert found == [Street(827, "вул. Старосільська")]
    found = asyncio.run(find_streets(yasno, "Старосільськ", None))
    assert len(found) == 2


def test_find_houses_exact_and_candidates():
    yasno = FakeYasno()
    exact = asyncio.run(find_houses(yasno, 827, "1e"))
    assert exact.exact == House(38976, "1 Е")

    missing = asyncio.run(find_houses(yasno, 827, "1У"))
    assert missing.exact is None
    assert missing.candidates == [House(38975, "1"), House(38976, "1 Е")]
