"""Guard: ProtVar_map_variant surfaces the Ensembl transcripts per isoform.

ProtVar's /mapping response carries, on every isoform, a ``transcripts`` list of
{enst, ensp, ense} -- the Ensembl transcript / protein / exon ids the variant
falls on. The wrapper's ``_extract_isoform`` selected ten other isoform fields
and dropped ``transcripts`` entirely, so a tool whose description promises
"isoform mappings" returned which protein the variant is in but not which
transcripts carry it (the join to transcript-level resources).

Measured live (P04637 R175H): the canonical isoform maps to six ENST/ENSP pairs.
This is a behavioural guard (mocked payload): on origin/main the output isoform
has no ``transcripts`` key, which is what makes it red there.
"""

import unittest
from unittest.mock import patch

import pytest

pytestmark = pytest.mark.unit

_RESPONSE = {
    "content": {
        "inputs": [
            {
                "inputStr": "P04637 R175H",
                "messages": [],
                "derivedGenomicVariants": [
                    {
                        "chromosome": "17",
                        "position": 7675088,
                        "refBase": "G",
                        "altBase": "A",
                        "genes": [
                            {
                                "geneName": "TP53",
                                "ensg": "ENSG00000141510",
                                "caddScore": 25.0,
                                "isoforms": [
                                    {
                                        "accession": "P04637",
                                        "canonical": True,
                                        "consequences": "missense",
                                        "refAA": "R",
                                        "variantAA": "H",
                                        "isoformPosition": 175,
                                        "codonChange": "cGc/cAc",
                                        "proteinName": "Cellular tumor antigen p53",
                                        "transcripts": [
                                            {
                                                "enst": "ENST00000269305.9",
                                                "ensp": "ENSP00000269305.4",
                                                "ense": "ENSE00003518480",
                                            },
                                            {
                                                "enst": "ENST00000445888.6",
                                                "ensp": "ENSP00000391478.2",
                                                "ense": "ENSE00003518480",
                                            },
                                        ],
                                    }
                                ],
                            }
                        ],
                    }
                ],
            }
        ]
    }
}


def _map_tool():
    from tooluniverse.protvar_tool import ProtVarMapTool

    return ProtVarMapTool({"name": "ProtVar_map_variant", "type": "ProtVarTool"})


class TestProtVarMapTranscripts(unittest.TestCase):
    @patch("tooluniverse.protvar_tool._get_json")
    def test_isoform_carries_transcripts(self, mock_get_json):
        mock_get_json.return_value = _RESPONSE
        out = _map_tool().run({"variant": "P04637 R175H"})
        self.assertEqual(out["status"], "success")
        isoforms = out["data"]["isoform_mappings"]
        self.assertTrue(isoforms)
        iso = isoforms[0]
        self.assertIn(
            "transcripts",
            iso,
            "isoform mapping must surface the Ensembl transcripts the variant falls on",
        )
        ensts = [t.get("enst") for t in iso["transcripts"]]
        self.assertIn("ENST00000269305.9", ensts)
        self.assertEqual(len(iso["transcripts"]), 2)


if __name__ == "__main__":
    unittest.main()
