"""Guard: COSMIC results surface the COSMIC catalogue identifiers, the
transcript the notation is relative to, the mutation type and the supporting
PubMed citations -- not just an opaque NLM row id.

Red on origin/main: the wrapper selected nine ``ef`` fields and emitted neither
``cosmic_legacy_id`` (the COSM... id everyone cites) nor ``transcript_accession``
nor ``pubmed_ids``.
"""

import json
from pathlib import Path
from unittest.mock import patch

import jsonschema
import pytest

from tooluniverse.cosmic_tool import COSMICTool

pytestmark = pytest.mark.unit
_ROOT = Path(__file__).parents[2]

_NEW_EF_FIELDS = (
    "LegacyMutationID",
    "GenomicMutationID",
    "AccessionNumber",
    "MutationDescription",
    "HGNC_ID",
    "COSMIC_GENE_ID",
    "PubmedPMID",
)


def _config(name):
    configs = json.loads(
        (_ROOT / "src/tooluniverse/data/cosmic_tools.json").read_text()
    )
    return next(config for config in configs if config["name"] == name)


def _payload():
    # Two source records of the same V600E mutation (same NLM code, same
    # gene/cds/aa) with partially overlapping PMID lists, plus one other
    # mutation -- so PMID aggregation and de-duplication are both exercised.
    return [
        3,
        ["111", "111", "222"],
        {
            "GeneName": ["BRAF", "BRAF", "KRAS"],
            "MutationCDS": ["c.1799T>A", "c.1799T>A", "c.35G>A"],
            "MutationAA": ["p.V600E", "p.V600E", "p.G12D"],
            "PrimarySite": ["breast", "lung", "pancreas"],
            "PrimaryHistology": ["carcinoma", "carcinoma", "carcinoma"],
            "MutationGenomePosition": [
                "7:140453136-140453136",
                "7:140453136-140453136",
                "12:25398284-25398284",
            ],
            "MutationStrand": ["-", "-", "-"],
            "Fathmm": [None, None, None],
            "LegacyMutationID": ["COSM476", "COSM476", "COSM521"],
            "GenomicMutationID": [
                "COSV56056643",
                "COSV56056643",
                "COSV55497369",
            ],
            "AccessionNumber": [
                "ENST00000288602.6",
                "ENST00000288602.6",
                "ENST00000311936.8",
            ],
            "MutationDescription": [
                "Substitution - Missense",
                "Substitution - Missense",
                "Substitution - Missense",
            ],
            "HGNC_ID": ["HGNC:1097", "HGNC:1097", "HGNC:6407"],
            "COSMIC_GENE_ID": ["COSG16058", "COSG16058", "COSG6410"],
            "PubmedPMID": ["21610142; 20156809", "20156809; 25695059", "12000000"],
        },
        [],
    ]


def _run(name, arguments):
    tool = COSMICTool(_config(name))
    with patch("tooluniverse.cosmic_tool.requests.get") as request:
        request.return_value.json.return_value = _payload()
        request.return_value.raise_for_status.return_value = None
        result = tool.run(arguments)
    return result, request.call_args.kwargs["params"]


def test_cosmic_requests_the_identifier_provenance_fields():
    _, params = _run("COSMIC_search_mutations", {"terms": "BRAF", "max_results": 5})
    requested = set(params["ef"].split(","))
    missing = [f for f in _NEW_EF_FIELDS if f not in requested]
    assert not missing, f"wrapper does not request: {missing}"


@pytest.mark.parametrize(
    "name,arguments",
    [
        ("COSMIC_search_mutations", {"terms": "BRAF", "max_results": 5}),
        ("COSMIC_get_mutations_by_gene", {"gene": "BRAF", "max_results": 5}),
    ],
)
def test_cosmic_surfaces_catalogue_ids_transcript_and_citations(name, arguments):
    result, _ = _run(name, arguments)
    assert result["status"] == "success"
    v600e = result["data"]["results"][0]

    # The canonical COSMIC identifiers, not just the opaque NLM row id.
    assert v600e["mutation_id"] == "111"
    assert v600e["cosmic_legacy_id"] == "COSM476"
    assert v600e["cosmic_genomic_id"] == "COSV56056643"
    assert v600e["cosmic_gene_id"] == "COSG16058"
    assert v600e["hgnc_id"] == "HGNC:1097"

    # The transcript the CDS/protein notation is anchored to, and the type.
    assert v600e["transcript_accession"] == "ENST00000288602.6"
    assert v600e["mutation_description"] == "Substitution - Missense"

    # Provenance aggregated across both source records, de-duplicated, ordered.
    assert v600e["pubmed_ids"] == ["21610142", "20156809", "25695059"]

    jsonschema.validate(result["data"], _config(name)["return_schema"])
