"""Alliance-backed *_search_genes surface the curated gene description.

Regression: each Alliance search hit carries two distinct descriptions -- the
curated NCBI-style human summary (``geneDescription``, populated on most rows)
and the machine-generated ``automatedGeneDescription``. The shared
``_search_genes`` handler emitted only the automated one as
``automated_description`` and silently dropped the curated summary, so the
search rows lost the human-written description for most hits.

The handler backs Alliance_search_genes (search_genes), MGI_search_genes
(mgi_search) and ZFIN_search (zfin_search); every one of them must now surface
both descriptions as separate ``curated_description`` and
``automated_description`` fields.
"""

import unittest
from unittest.mock import MagicMock, patch

import pytest

pytestmark = pytest.mark.unit

CURATED = "Curated human-written summary: homozygous null mutants are lethal."
AUTOMATED = "Predicted to enable DNA binding activity; involved in repair."


def _tool(endpoint_type):
    from tooluniverse.alliance_genome_tool import AllianceGenomeTool

    return AllianceGenomeTool(
        {
            "name": f"test_{endpoint_type}",
            "type": "AllianceGenomeTool",
            "fields": {"endpoint_type": endpoint_type},
        }
    )


def _resp(results, total=None):
    r = MagicMock()
    r.status_code = 200
    r.raise_for_status.return_value = None
    payload = {"results": results}
    if total is not None:
        payload["total"] = total
    r.json.return_value = payload
    return r


class TestAllianceSearchCuratedDescription(unittest.TestCase):
    # Distinct curated vs automated text, plus a row the curator never wrote.
    ROWS = [
        {
            "category": "gene_search_result",
            "symbol": "BRCA2",
            "curie": "HGNC:1101",
            "species": "Homo sapiens",
            "geneDescription": CURATED,
            "automatedGeneDescription": AUTOMATED,
        },
        {
            "category": "gene_search_result",
            "symbol": "brca2",
            "curie": "ZFIN:ZDB-GENE-1",
            "species": "Danio rerio",
            "geneDescription": None,
            "automatedGeneDescription": AUTOMATED,
        },
    ]

    def _run(self, endpoint_type):
        tool = _tool(endpoint_type)
        with patch(
            "tooluniverse.alliance_genome_tool.requests.get",
            return_value=_resp(self.ROWS, total=2),
        ):
            return tool.run({"query": "BRCA2", "limit": 10})

    def test_curated_description_reaches_caller(self):
        for endpoint_type in ("search_genes", "mgi_search", "zfin_search"):
            with self.subTest(endpoint_type=endpoint_type):
                result = self._run(endpoint_type)
                self.assertEqual(result["status"], "success")
                rows = result["data"]
                self.assertTrue(rows, "expected at least one gene row")
                first = rows[0]
                # The curated summary must be present and kept separate from the
                # automated one.
                self.assertIn("curated_description", first)
                self.assertEqual(first["curated_description"], CURATED)
                self.assertEqual(first["automated_description"], AUTOMATED)
                self.assertNotEqual(
                    first["curated_description"], first["automated_description"]
                )
                # A row with no curated summary still carries the key as null.
                second = rows[1]
                self.assertIn("curated_description", second)
                self.assertIsNone(second["curated_description"])
                self.assertEqual(second["automated_description"], AUTOMATED)


if __name__ == "__main__":
    unittest.main()
