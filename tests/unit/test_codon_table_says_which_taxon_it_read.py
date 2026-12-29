"""The codon tools answered about taxid 83333 when asked about 562.

Kazusa holds no codon usage table for taxid 562 (Escherichia coli), so the
species layer rewrites it to 83333 (E. coli K-12) -- a necessary substitution,
measured here: a direct request for species 562 returns "Not found" and 83333
returns a 64-codon table. But the answer reported only
``metadata.taxid: "83333"``, with nothing saying the caller had asked about a
different taxon.

``get_optimal_codons`` also reported no sample size at all, while
``get_table`` beside it reported ``total_codons_counted``. Kazusa's tables
differ by three orders of magnitude in how much sequence they rest on -- human
40,662,582 codons against E. coli K-12's 5,122 (about fourteen genes, measured
2026-12-29) -- and a preferred codon from 5,122 codons is a weaker claim than
one from 40 million. (The preferred codon per amino acid happens to agree with
E. coli W3110's 1,372,057-codon table for all 21, so this is a disclosure gap,
not a wrong answer; the per-codon fractions differ by up to 7 points.)
"""

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.codon_usage_tool import CodonUsageTool

pytestmark = pytest.mark.unit

DATA = Path(__file__).parent.parent.parent / "src" / "tooluniverse" / "data"

# A Kazusa GCG-style report, trimmed to three amino acids.
KAZUSA = """<i>Escherichia coli K12</i>
Ala     GCG       197.00     38.46      0.00
Ala     GCA       100.00     19.52      0.00
Leu     CTG       240.00     46.10      0.00
Leu     TTA        60.00     11.50      0.00
Met     ATG       127.00     24.80      0.00
"""


def _tool(name):
    tools = json.loads((DATA / "codon_usage_tools.json").read_text(encoding="utf-8"))
    return CodonUsageTool(next(t for t in tools if t["name"] == name))


def _run(name, **arguments):
    response = MagicMock()
    response.status_code = 200
    response.text = KAZUSA
    response.raise_for_status.return_value = None
    with patch("requests.get", return_value=response) as get:
        result = _tool(name).run(arguments)
    return result, get


@pytest.mark.parametrize(
    "name", ["CodonUsage_get_table", "CodonUsage_get_optimal_codons"]
)
def test_a_species_id_answered_from_a_strain_table_says_so(name):
    result, get = _run(name, taxid=562)
    metadata = result["metadata"]
    assert get.call_args.kwargs["params"]["species"] == "83333"
    assert metadata["taxid"] == "83333"
    assert metadata["requested_taxid"] == "562"
    assert "562" in metadata["taxid_substituted"]
    assert "83333" in metadata["taxid_substituted"]


@pytest.mark.parametrize(
    "name", ["CodonUsage_get_table", "CodonUsage_get_optimal_codons"]
)
def test_asking_for_the_strain_itself_reports_no_substitution(name):
    metadata = _run(name, taxid=83333)[0]["metadata"]
    assert "requested_taxid" not in metadata
    assert "taxid_substituted" not in metadata


@pytest.mark.parametrize(
    "name", ["CodonUsage_get_table", "CodonUsage_get_optimal_codons"]
)
def test_a_common_name_resolving_to_its_taxon_is_not_a_substitution(name):
    """Resolving 'E. coli' to a taxon id is name resolution, not standing in."""
    metadata = _run(name, taxid="E. coli")[0]["metadata"]
    assert metadata["taxid"] == "83333"
    assert "taxid_substituted" not in metadata


def test_the_preferred_codons_say_how_much_sequence_they_rest_on():
    metadata = _run("CodonUsage_get_optimal_codons", taxid=83333)[0]["metadata"]
    assert metadata["total_codons_counted"] == 724


def test_the_description_names_the_substitution_and_the_sample_size():
    tools = json.loads((DATA / "codon_usage_tools.json").read_text(encoding="utf-8"))
    for config in tools:
        assert "requested_taxid" in config["description"]
        assert "total_codons_counted" in config["description"]
