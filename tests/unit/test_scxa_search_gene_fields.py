"""SCXA_search_gene must read the fields the /search element actually carries.

Measured live on 2026-12-12 for gene CFTR (28 hits):

    experimental_factors   null on 28/28, because the handler read
                           elem.get("experimentalFactors") -- the key the
                           /experiments endpoint uses -- while a /search
                           element names its factors `factors` (e.g.
                           ["injury"]). Every search hit reported
                           experimental_factors: null while the API answered
                           the factors.
    experiment_type        dropped, though elem["type"] carries it
                           ("Single-cell RNA-Seq mRNA baseline").
    url                    dropped, though elem["url"] is the direct link to
                           the gene's view in the experiment.

The /search element does not carry technologyType at all, so `technology`
stays null here and is disclosed as available from SCXA_list_experiments.

The fixture below mirrors a real /search element: it carries `factors`,
`type` and `url` and does NOT carry `experimentalFactors` or `technologyType`,
so against the pre-fix handler experimental_factors/experiment_type/url are
all absent or null and this test is red.
"""

import pathlib
from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.scxa_tool import SCExpressionAtlasTool

pytestmark = pytest.mark.unit

SRC = pathlib.Path(__file__).resolve().parents[2] / "src" / "tooluniverse"

# One /search result element, shaped as the live API returns it.
_SEARCH_BODY = {
    "matchingGeneId": "ENSDARG00000041107",
    "results": [
        {
            "element": {
                "experimentAccession": "E-GEOD-158851",
                "experimentDescription": "scRNA-seq of zebrafish caudal fin",
                "species": "Danio rerio",
                "numberOfAssays": 2860,
                "type": "Single-cell RNA-Seq mRNA baseline",
                "factors": ["injury"],
                "url": "http://www.ebi.ac.uk/gxa/sc/experiments/E-GEOD-158851",
                "pubMedIds": ["34732706"],
                "dois": ["10.1038/s41467-021-26422-5."],
            }
        }
    ],
}


def _resp(body):
    r = MagicMock()
    r.status_code = 200
    r.json.return_value = body
    r.raise_for_status = MagicMock()
    return r


def _tool():
    return SCExpressionAtlasTool(
        {"name": "SCXA_search_gene", "fields": {"operation": "search_gene"}}
    )


def test_search_gene_surfaces_factors_type_and_url():
    """experimental_factors/experiment_type/url come from the search element."""
    tool = _tool()
    with patch("tooluniverse.scxa_tool.requests.get") as g:
        g.return_value = _resp(_SEARCH_BODY)
        out = tool.run({"gene": "CFTR"})
    assert out["status"] == "success"
    row = out["data"][0]
    # The field null on every call before the fix.
    assert row["experimental_factors"] == ["injury"]
    # Dropped fields the /search element carried.
    assert row["experiment_type"] == "Single-cell RNA-Seq mRNA baseline"
    assert row["url"] == "http://www.ebi.ac.uk/gxa/sc/experiments/E-GEOD-158851"


def test_search_gene_reads_the_factors_key_not_experimental_factors():
    """Source anchor: the handler reads elem.get("factors"), absent on main."""
    source = (SRC / "scxa_tool.py").read_text()
    assert 'elem.get("factors")' in source
    assert 'elem.get("type")' in source
