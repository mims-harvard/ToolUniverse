"""Guard: GO_get_genes_for_term must exclude NOT-qualified annotations.

A GO annotation carries a ``qualifier`` and one of its values is ``not``,
meaning curators determined the gene does NOT have the function. The old
GOlr query did not filter on ``qualifier`` and the collapse handler did not
read it, so a gene annotated only as "NOT <term>" was returned as a gene
annotated TO the term, with nothing to say otherwise.

Measured live against golr-aux.geneontology.io for GO:0006915 (apoptotic
process), NCBITaxon:9606: 1255 annotation rows, of which 5 are NOT-qualified.
Three of those genes -- EFNA5, TGFB1 (via UniProtKB:Q13444) and ADAM15 -- had
zero positive annotations to the closure, i.e. they were listed purely on the
strength of a negated annotation. Excluding ``qualifier:"not"`` drops exactly
those 5 rows (1255 -> 1250).

The fix is a query-level filter (``fq=-qualifier:"not"``) in the endpoint, so
GOlr never returns the negated rows. This guard asserts the tool actually
sends that filter -- including when the optional ``taxon`` segment is dropped,
since the filter is a static segment and must survive that path.
"""

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.gene_ontology_tool import GeneOntologyTool

pytestmark = pytest.mark.unit
_CONFIG = (
    Path(__file__).resolve().parents[2]
    / "src/tooluniverse/data/gene_ontology_tools.json"
)

_NEGATION_FILTER = 'fq=-qualifier:"not"'


def _config():
    configs = json.loads(_CONFIG.read_text())
    return next(c for c in configs if c["name"] == "GO_get_genes_for_term")


def _mock_response():
    response = MagicMock()
    response.json.return_value = {"response": {"numFound": 0, "docs": [], "start": 0}}
    response.raise_for_status.return_value = None
    return response


def test_endpoint_declares_the_negation_filter():
    # Config anchor: absent on origin/main (grep count 0 on the parent).
    assert _NEGATION_FILTER in _config()["fields"]["endpoint"]


def test_request_excludes_negated_annotations_with_taxon():
    tool = GeneOntologyTool(_config())
    with patch(
        "tooluniverse.gene_ontology_tool.requests.get",
        return_value=_mock_response(),
    ) as mock_get:
        tool.run({"id": "GO:0006915", "taxon": "NCBITaxon:9606", "rows": 100})
    url = mock_get.call_args.args[0]
    assert _NEGATION_FILTER in url


def test_negation_filter_survives_when_taxon_is_omitted():
    # The optional taxon segment is dropped for an omitted taxon; the negation
    # filter has no placeholder and must remain.
    tool = GeneOntologyTool(_config())
    with patch(
        "tooluniverse.gene_ontology_tool.requests.get",
        return_value=_mock_response(),
    ) as mock_get:
        tool.run({"id": "GO:0006915", "rows": 100})
    url = mock_get.call_args.args[0]
    assert "{taxon}" not in url
    assert _NEGATION_FILTER in url
