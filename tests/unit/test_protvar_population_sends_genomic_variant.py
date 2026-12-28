"""ProtVar_get_population sent its optional input under a name ProtVar ignores.

Measured live against https://www.ebi.ac.uk/ProtVar/api on 2026-12-28.

The tool appended ``?genomicLocation=<int>``. ProtVar's own OpenAPI spec
(/ProtVar/api/docs) declares exactly one query parameter for
GET /population/{accession}/{position}: ``genomicVariant``, a chr-pos-ref-alt
string. ProtVar drops query parameters it does not recognise without a word, so
every value -- a nonsense one included -- returned the same 100,862-byte body
(md5 9c6cdc4e1db1ca9261a3767d5dc53ef6). The only thing that changed in the
tool's answer was the input echoed back, three bytes of it.

Sent correctly it does not filter: the variants list is the same 7 entries
either way. What it populates is three top-level fields that are null/empty
without it, and which the tool discarded even when asked correctly::

    GET /population/P04637/175                       chromosome None
                                                     genomicPosition None
                                                     freqMap {}
    GET /population/P04637/175?genomicVariant=
        17-7675089-G-A                               chromosome "17"
                                                     genomicPosition 7675089
                                                     freqMap {"A": {...}, "C": {...}}
    GET /population/P04637/175?genomicVariant=
        99-1-A-C   (bogus)                           chromosome None  <- silent
                                                                         fallback

freqMap is the gnomAD allele frequency at that genomic position -- the thing a
caller of a tool named get_population is usually after.

These tests assert what goes out on the wire, not only what comes back: the
whole defect was the parameter's name, so reading the answer alone would pass
on the broken code for the wrong reason.
"""

from unittest.mock import patch

import pytest

pytestmark = pytest.mark.unit

_VARIANTS = [
    {
        "type": "VARIANT",
        "alternativeSequence": "His",
        "begin": "175",
        "end": "175",
        "wildType": "Arg",
        "consequenceType": "missense",
        "sourceType": "mixed",
        "xrefs": [],
    }
]

# Trimmed from the live reply to ?genomicVariant=17-7675089-G-A.
RECOGNIZED = {
    "accession": "P04637",
    "position": 175,
    "chromosome": "17",
    "genomicPosition": 7675089,
    "altBase": None,
    "freqMap": {
        "A": {"ac": 8, "an": 1461884, "af": 5.47239e-06},
        "C": {"ac": 3, "an": 1461882, "af": 2.05215e-06},
    },
    "variants": _VARIANTS,
}

# Trimmed from the live reply with no variant, and from the reply to a
# genomicVariant ProtVar could not place -- they are byte-identical.
UNRECOGNIZED = {
    "accession": "P04637",
    "position": 175,
    "chromosome": None,
    "genomicPosition": None,
    "altBase": None,
    "freqMap": {},
    "variants": _VARIANTS,
}


def _run(arguments, payload):
    from tooluniverse.protvar_tool import ProtVarPopulationTool

    tool = ProtVarPopulationTool({"name": "ProtVar_get_population"})
    urls = []

    def fake_get(url, timeout=30):
        urls.append(url)
        return payload

    with patch("tooluniverse.protvar_tool._get_json", side_effect=fake_get):
        return tool.run(arguments), urls


def test_the_variant_goes_out_as_genomicvariant_and_never_as_genomiclocation():
    _, urls = _run(
        {"accession": "P04637", "position": 175, "genomic_variant": "17-7675089-G-A"},
        RECOGNIZED,
    )
    assert urls == [
        "https://www.ebi.ac.uk/ProtVar/api/population/P04637/175"
        "?genomicVariant=17-7675089-G-A"
    ]
    assert "genomicLocation" not in urls[0]


def test_the_allele_frequencies_and_coordinate_reach_the_caller():
    result, _ = _run(
        {"accession": "P04637", "position": 175, "genomic_variant": "17-7675089-G-A"},
        RECOGNIZED,
    )
    assert result["status"] == "success"
    data = result["data"]
    assert data["genomic_variant"] == "17-7675089-G-A"
    assert data["chromosome"] == "17"
    assert data["genomic_position"] == 7675089
    assert data["allele_frequencies"] == {
        "A": {"ac": 8, "an": 1461884, "af": 5.47239e-06},
        "C": {"ac": 3, "an": 1461882, "af": 2.05215e-06},
    }
    assert data["genomic_variant_recognized"] is True
    assert "note" not in data


def test_a_variant_protvar_could_not_place_is_reported_not_passed_off():
    result, urls = _run(
        {"accession": "P04637", "position": 175, "genomic_variant": "99-1-A-C"},
        UNRECOGNIZED,
    )
    assert urls[0].endswith("?genomicVariant=99-1-A-C")
    data = result["data"]
    # The rows are still there, so this is not an error -- but the caller must
    # not read the empty frequency block as "no frequencies at this position".
    assert data["colocated_variants"]
    assert data["genomic_variant_recognized"] is False
    assert data["allele_frequencies"] == {}
    assert "99-1-A-C" in data["note"]
    assert "did not recognise" in data["note"]


def test_nothing_is_sent_and_nothing_is_claimed_without_a_variant():
    result, urls = _run({"accession": "P04637", "position": 175}, UNRECOGNIZED)
    assert urls == ["https://www.ebi.ac.uk/ProtVar/api/population/P04637/175"]
    data = result["data"]
    assert data["genomic_variant"] is None
    assert data["genomic_variant_recognized"] is None
    assert data["chromosome"] is None
    assert data["allele_frequencies"] == {}
    assert "note" not in data


def test_the_old_genomic_location_argument_is_ignored_out_loud():
    result, urls = _run(
        {"accession": "P04637", "position": 175, "genomic_location": 7675088},
        UNRECOGNIZED,
    )
    # It never reached ProtVar as anything it read, so it is not sent at all.
    assert urls == ["https://www.ebi.ac.uk/ProtVar/api/population/P04637/175"]
    assert "genomic_location was ignored" in result["data"]["note"]
    assert "genomic_variant" in result["data"]["note"]


def test_config_declares_the_variant_input_and_the_fields_it_unlocks():
    import json
    from pathlib import Path

    src = Path(__file__).resolve().parents[2] / "src" / "tooluniverse"
    tools = json.loads((src / "data" / "protvar_tools.json").read_text())
    cfg = next(t for t in tools if t["name"] == "ProtVar_get_population")

    params = cfg["parameter"]["properties"]
    assert "genomic_location" not in params
    assert params["genomic_variant"]["type"] == "string"
    assert "chr-pos-ref-alt" in params["genomic_variant"]["description"]

    returned = cfg["return_schema"]["properties"]
    for field in (
        "genomic_variant",
        "chromosome",
        "genomic_position",
        "allele_frequencies",
        "genomic_variant_recognized",
    ):
        assert field in returned, f"return_schema does not declare {field}"
