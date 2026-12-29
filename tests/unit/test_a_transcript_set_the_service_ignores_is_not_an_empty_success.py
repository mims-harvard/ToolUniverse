"""VariantValidator_gene2transcripts sent transcript_set to the wrong URL slot.

The service's signature is
``/gene2transcripts_v2/{gene}/{limit_transcripts}/{transcript_set}/{build}``.
The config interpolated the caller's ``transcript_set`` into the
*limit_transcripts* slot and hardcoded ``all`` into the real transcript_set
slot, so two of the four declared values named a limiter the service does not
recognise and came back as an empty transcript list under ``status: success``.

Measured live against rest.variantvalidator.org for TP53 / GRCh38:

    .../TP53/mane/all/GRCh38      ->  2 transcripts
    .../TP53/refseq/all/GRCh38    ->  0   <- declared value, silently empty
    .../TP53/ensembl/all/GRCh38   ->  0   <- declared value, silently empty
    .../TP53/all/all/GRCh38       -> 53
    .../TP53/all/refseq/GRCh38    -> 26   <- what 'refseq' should have returned
    .../TP53/all/ensembl/GRCh38   -> 27   <- what 'ensembl' should have returned

So the two axes are genuinely separate: `transcript_set` is the MANE/Select
limiter and `reference_source` is the RefSeq-or-Ensembl choice. This test
pins the URL each one produces, because the defect was entirely in which path
segment a value reached -- the request, not the response, is where it lived.
"""

import json
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

CONFIG = (
    Path(__file__).resolve().parents[2]
    / "src"
    / "tooluniverse"
    / "data"
    / "variant_validator_tools.json"
)


def _tool_config():
    for entry in json.loads(CONFIG.read_text()):
        if entry["name"] == "VariantValidator_gene2transcripts":
            return entry
    raise AssertionError("VariantValidator_gene2transcripts is not in the config")


def _url(**arguments):
    from tooluniverse.base_rest_tool import BaseRESTTool

    tool = BaseRESTTool(_tool_config())
    # _build_url mutates its argument (it pops path aliases), so hand it a copy.
    return tool._build_url(dict(arguments))


def test_the_two_selection_axes_reach_their_own_url_slots():
    """`transcript_set` must land in the limiter slot and `reference_source`
    in the transcript-set slot -- never both in one."""
    url = _url(
        gene_symbol="TP53",
        transcript_set="all",
        reference_source="refseq",
        genome_build="GRCh38",
    )
    # On main this was ".../TP53/refseq/all/GRCh38" when the caller asked for
    # RefSeq, which the service answers with 0 transcripts.
    assert url.endswith("/gene2transcripts_v2/TP53/all/refseq/GRCh38"), url

    url = _url(
        gene_symbol="TP53",
        transcript_set="all",
        reference_source="ensembl",
        genome_build="GRCh38",
    )
    assert url.endswith("/gene2transcripts_v2/TP53/all/ensembl/GRCh38"), url


def test_the_mane_default_still_asks_for_the_mane_transcripts():
    """The value the variant-interpretation and ACMG skills pass must keep
    working: transcript_set='mane' is the one spelling that was correct before,
    and it has to stay correct."""
    assert _url(gene_symbol="TP53").endswith(
        "/gene2transcripts_v2/TP53/mane/all/GRCh38"
    )
    assert _url(
        gene_symbol="TP53", transcript_set="mane", genome_build="GRCh38"
    ).endswith("/gene2transcripts_v2/TP53/mane/all/GRCh38")


def test_a_reference_source_cannot_be_passed_as_a_transcript_set():
    """'refseq' and 'ensembl' named a limiter the service ignores, so they are
    refused at the input now, pointing at the parameter that does accept them.
    An enum that admits them would restore the silent empty answer."""
    properties = _tool_config()["parameter"]["properties"]

    assert properties["transcript_set"]["enum"] == [
        "mane",
        "mane_select",
        "select",
        "all",
    ]
    assert properties["reference_source"]["enum"] == ["refseq", "ensembl", "all"]
    for ignored in ("refseq", "ensembl"):
        assert ignored not in properties["transcript_set"]["enum"]
    assert "reference_source" in properties["transcript_set"]["description"]
