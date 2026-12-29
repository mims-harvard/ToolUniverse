"""A bare 1 to 10 is a barycentre in JPL Horizons, not the small body of that number.

Measured against https://ssd.jpl.nasa.gov/api/horizons.api on 2026-12-28:

    COMMAND='1'       -> "Revised: April 12, 2021   Mercury   199 / 1"
    COMMAND='1;'      -> "JPL/HORIZONS   1 Ceres (A801 AA)"
    COMMAND='2000001' -> "Revised: 2019-Jan-02   1 Ceres"
    COMMAND='433'     -> "JPL/HORIZONS   433 Eros (A898 PA)"

So an asteroid number above 10 may be written bare, and 1 to 10 may not: the
tool's own description said "Ceres: '1'" and its own declared example asked for
COMMAND='1', which answers with Mercury's data and a success status. Anyone
following either got another body's mass and orbit without a word.
"""

import json
import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

CONFIG = (
    Path(__file__).resolve().parents[2]
    / "src/tooluniverse/data/jpl_horizons_tools.json"
)
# The bodies whose number collides with a barycentre or the Sun.
SMALL_BODIES = "Ceres|Pallas|Juno|Vesta|Astraea|Hebe|Iris|Flora|Metis|Hygiea"
# A number written as a NAME for such a body -- "1=Ceres", "Ceres: '1'" -- with
# the semicolon that decides what Horizons does with it. The body's own
# designation ("1 Ceres", as Horizons itself writes it) carries no mapping
# token and is not a claim about COMMAND.
NUMBER_THEN_NAME = rf"'?(\d+)(;?)'?\s*(?:=|\(|for\b|:)\s*\(?(?:{SMALL_BODIES})"
NAME_THEN_NUMBER = rf"(?:{SMALL_BODIES})[^.;]{{0,14}}?[:=]\s*'?(\d+)(;?)'?"


def _tools():
    return {t["name"]: t for t in json.loads(CONFIG.read_text())}


def _texts(node):
    """Every description and example value in a tool config."""
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "description" and isinstance(value, str):
                yield value
            else:
                yield from _texts(value)
    elif isinstance(node, list):
        for value in node:
            yield from _texts(value)


@pytest.mark.parametrize(
    "name", ["JPLHorizons_get_body_data", "JPLHorizons_lookup_object"]
)
def test_no_text_equates_a_bare_small_number_with_a_small_body(name):
    for text in _texts(_tools()[name]):
        for sentence in re.split(r"(?<=[.;])\s+", text):
            if not re.search(SMALL_BODIES, sentence):
                continue
            for pattern in (NUMBER_THEN_NAME, NAME_THEN_NUMBER):
                for number, semicolon in re.findall(pattern, sentence):
                    asks_for_the_small_body = semicolon == ";" or int(number) > 10
                    assert asks_for_the_small_body, (
                        f"{name} puts the number {number!r} beside a small "
                        "body's name, but Horizons answers a bare 1 to 10 with "
                        "a barycentre or the Sun: COMMAND='1' gives Mercury, "
                        "not 1 Ceres. Write the number with a trailing "
                        "semicolon ('1;') or the SPK ID ('2000001'). Sentence: "
                        f"{sentence!r}"
                    )


def test_the_declared_examples_ask_for_the_body_they_name():
    """An example is what a caller copies, so it must not be the ambiguous form."""
    for example in _tools()["JPLHorizons_get_body_data"]["test_examples"]:
        command = str(example["COMMAND"])
        assert not re.fullmatch(r"10|[1-9]", command), (
            f"COMMAND={command!r} is a planetary barycentre, whichever body the "
            "example means; '1' answers with Mercury. Use '1;' or '2000001'."
        )
