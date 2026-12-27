"""Guard: MSigDB_get_gene_set_members surfaces the canonical set URL.

Every MSigDB download record carries ``msigdbURL`` -- the gene-set-specific
page on the MSigDB site. The parsed tool dropped it while surfacing
``externalDetailsURL``, which is frequently empty or only a generic source
homepage rather than the set's own page. Measured live on gsea-msigdb.org:

    gene set                externalDetailsURL          msigdbURL
    HALLMARK_APOPTOSIS      []                          .../geneset/HALLMARK_APOPTOSIS
    ZNF549_TARGET_GENES     ["http://gtrd.biouml.org/"] .../geneset/ZNF549_TARGET_GENES

So a caller had no resolvable link to the set itself. The wrapper now exposes
msigdb_url from msigdbURL. The payload below is the shape MSigDB returns.
"""

from unittest.mock import patch

import pytest

from tooluniverse.msigdb_tool import MSigDBTool

pytestmark = pytest.mark.unit

_CANONICAL = "https://www.gsea-msigdb.org/gsea/msigdb/human/geneset/ZNF549_TARGET_GENES"

# Shape of MSigDB's download_geneset.jsp JSON: {name: {info}}. externalDetailsURL
# here is only a generic source homepage; msigdbURL is the set's own page.
_PAYLOAD = {
    "ZNF549_TARGET_GENES": {
        "systematicName": "M40783",
        "pmid": "30445619",
        "exactSource": "Q6P9A3",
        "geneSymbols": ["SELENOP", "TP53", "CD37"],
        "msigdbURL": _CANONICAL,
        "externalDetailsURL": ["http://gtrd.biouml.org/"],
        "collection": "C3:TFT:GTRD",
    }
}


def test_get_gene_set_members_exposes_canonical_url():
    tool = MSigDBTool(
        {"name": "MSigDB_get_gene_set_members", "fields": {"operation": "get_gene_set"}}
    )
    with patch.object(MSigDBTool, "_fetch_geneset", return_value=_PAYLOAD):
        result = tool.run({"gene_set_name": "ZNF549_TARGET_GENES", "species": "human"})

    assert result["status"] == "success"
    data = result["data"]
    assert data["msigdb_url"] == _CANONICAL, (
        "msigdb_url must carry the record's canonical msigdbURL, "
        "not be dropped in favour of externalDetailsURL"
    )
