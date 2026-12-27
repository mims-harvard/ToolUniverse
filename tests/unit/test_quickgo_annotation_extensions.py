"""QuickGO annotations must carry the annotation extension, both directions.

A GO annotation's `extensions` hold the relation + target that refine where or
how the annotation applies -- occurs_in a cell type, has_input a substrate,
part_of a process. A qualifier such as "acts_upstream_of GO:0008285" is
incomplete without its extension, and the wrapper already keeps the companion
`withFrom` ("inferred from") field while dropping this one.

Measured live on UniProtKB:P04637 (TP53, 2026-12-12): 12 of the first 50
annotations carry an extension, e.g. `occurs_in CL:0002254`. Before this fix
neither annotation direction returned it. This drives both builders with one
extension-bearing record and is RED against the pre-fix wrapper, where
`extensions` was absent from every row.
"""

from typing import Any

import pytest

from tooluniverse.quickgo_tool import QuickGOTool

pytestmark = pytest.mark.unit

EXTENSION = [{"connectedXrefs": [{"db": "CL", "id": "0002254", "relation": "occurs_in"}]}]


class _Response:
    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict[str, Any]:
        return {
            "numberOfHits": 1,
            "pageInfo": {"resultsPerPage": 1, "current": 1, "total": 1},
            "results": [
                {
                    "geneProductId": "UniProtKB:P04637",
                    "symbol": "TP53",
                    "goId": "GO:0008285",
                    "goName": "negative regulation of cell population proliferation",
                    "goEvidence": "ISS",
                    "evidenceCode": "ECO:0000250",
                    "qualifier": "acts_upstream_of",
                    "extensions": EXTENSION,
                }
            ],
        }


@pytest.mark.parametrize(
    ("endpoint", "arguments"),
    [
        ("annotation_gene", {"gene_product_id": "UniProtKB:P04637"}),
        ("annotation_goterm", {"go_id": "GO:0008285"}),
    ],
)
def test_annotation_endpoints_surface_the_extension(
    monkeypatch, endpoint: str, arguments: dict[str, Any]
) -> None:
    monkeypatch.setattr(
        "tooluniverse.quickgo_tool.requests.get",
        lambda url, **kw: _Response(),
    )
    tool = QuickGOTool({"fields": {"endpoint": endpoint}})

    row = tool.run(arguments)["data"][0]

    assert "extensions" in row, f"{endpoint} dropped the annotation extension"
    assert row["extensions"] == EXTENSION
