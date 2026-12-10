"""Parsing a free-form Kyiv address and matching it against the YASNO address book."""

from __future__ import annotations

import re
from dataclasses import dataclass

from .yasno import House, Street, YasnoClient

# Russian/Ukrainian street type words -> prefix used by YASNO ("вул.", "пров.", ...).
STREET_KINDS = {
    "вул": "вул", "вулиця": "вул", "ул": "вул", "улица": "вул",
    "пров": "пров", "провулок": "пров", "пер": "пров", "переулок": "пров",
    "просп": "просп", "проспект": "просп", "пр-т": "просп",
    "бульв": "бульв", "бульвар": "бульв", "б-р": "бульв",
    "пл": "пл", "площа": "пл", "площадь": "пл",
    "наб": "наб", "набережна": "наб", "набережная": "наб",
}

_LATIN_TO_CYR = str.maketrans("ABCEHIKMOPTXY", "АВСЕНІКМОРТХУ")


@dataclass(frozen=True)
class ParsedAddress:
    street: str
    house: str
    kind: str | None = None


def parse_address(text: str) -> ParsedAddress | None:
    text = " ".join(text.replace("№", " ").split())
    if not text:
        return None
    if "," in text:
        street, _, house = text.rpartition(",")
    else:
        tokens = text.split(" ")
        idx = max((i for i, t in enumerate(tokens) if i > 0 and t[:1].isdigit()), default=None)
        if idx is None:
            return None
        street, house = " ".join(tokens[:idx]), " ".join(tokens[idx:])
    street, house = street.strip(" ,"), house.strip(" ,")
    kind = None
    words = street.split(" ")
    while words and words[0].lower().rstrip(".") in STREET_KINDS:
        kind = STREET_KINDS[words.pop(0).lower().rstrip(".")]
    if words and words[-1].lower().rstrip(".") in STREET_KINDS:
        kind = STREET_KINDS[words.pop().lower().rstrip(".")]
    street = " ".join(words)
    if not street or not house:
        return None
    return ParsedAddress(street, house, kind)


def normalize_house(value: str) -> str:
    value = value.upper().translate(_LATIN_TO_CYR)
    value = re.sub(r"^(БУД|ДОМ|Д)\.?\s*", "", value)
    return re.sub(r"[\s\-\"'.«»]", "", value)


def leading_number(value: str) -> str:
    m = re.match(r"\d+", normalize_house(value))
    return m.group(0) if m else ""


def street_variants(name: str) -> list[str]:
    """Rough Russian -> Ukrainian spellings so that "Старосельская" finds "Старосільська"."""
    lower = name.strip().lower()
    v2 = lower
    for ru, uk in (("ская", "ська"), ("цкая", "цька"), ("ское", "ське"), ("ый", "ий"), ("ая", "а"),
                   ("ы", "и"), ("э", "е"), ("ё", "ьо"), ("ъ", "'")):
        v2 = v2.replace(ru, uk)
    v3 = v2.replace("е", "і")
    v4 = v3.replace("и", "і")
    out: list[str] = []
    for v in (lower, v2, v3, v4):
        if v and v not in out:
            out.append(v)
    return out


def _street_core(name: str) -> str:
    words = name.lower().split(" ")
    if words and words[0].rstrip(".") in STREET_KINDS:
        words = words[1:]
    return " ".join(words)


async def find_streets(client: YasnoClient, query: str, kind: str | None = None) -> list[Street]:
    variants = street_variants(query)
    found: list[Street] = []
    for v in variants:
        found = await client.search_streets(v)
        if found:
            break
    else:
        base = variants[-1]
        for n in range(len(base) - 1, 4, -1):
            found = await client.search_streets(base[:n])
            if found:
                break
    if not found:
        return []

    exact = [s for s in found if _street_core(s.name) in variants]
    if exact:
        found = exact
    if kind and len(found) > 1:
        same_kind = [s for s in found if s.name.lower().startswith(kind)]
        found = same_kind or found
    return found


@dataclass(frozen=True)
class HouseMatch:
    exact: House | None
    candidates: list[House]


async def find_houses(client: YasnoClient, street_id: int, house: str) -> HouseMatch:
    target = normalize_house(house)
    number = leading_number(house)
    seen: dict[int, House] = {}
    for q in dict.fromkeys(filter(None, [house.strip(), number])):
        for h in await client.search_houses(street_id, q):
            seen.setdefault(h.id, h)
    houses = list(seen.values())
    exact = next((h for h in houses if normalize_house(h.name) == target), None)
    same_number = [h for h in houses if number and leading_number(h.name) == number]
    candidates = same_number or houses
    return HouseMatch(exact, candidates[:8])
