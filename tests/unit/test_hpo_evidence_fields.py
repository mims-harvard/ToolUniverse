"""Guard: HPO detail tools must not drop the evidence fields the API returns.

Two silent drops, measured live against ontology.jax.org:

1. HPO_get_term (the full-record tool) dropped `publicationReferences`
   (e.g. HP:0001250 -> PMID:15816939), although the JAX term record carries it
   and the leaner HPO_search_terms already surfaces it.

2. HPO_get_disease_annotations dropped the per-phenotype `sources` (the PMIDs
   backing each frequency) and `sex` from the phenotype metadata -- every
   Marfan (OMIM:154700) phenotype carries `sources`, so the tool reported a
   frequency like "29/199" with no route back to the papers it rests on.

Restore either old projection and the matching assertion goes red.
"""

import unittest
from unittest.mock import MagicMock, patch

import pytest

pytestmark = pytest.mark.unit


def _tool(endpoint):
    from tooluniverse.hpo_tool import HPOTool

    return HPOTool({"name": "t", "type": "HPOTool", "fields": {"endpoint": endpoint}})


def _resp(payload):
    r = MagicMock()
    r.status_code = 200
    r.raise_for_status.return_value = None
    r.json.return_value = payload
    return r


# Shaped exactly like the live JAX /api/hp/terms/HP:0001250 record.
_TERM = {
    "id": "HP:0001250",
    "name": "Seizure",
    "definition": "A seizure is an intermittent abnormality ...",
    "comment": "A type of electrographic seizure ...",
    "synonyms": ["Epileptic seizure", "Seizures", "Epilepsy"],
    "descendantCount": 346,
    "xrefs": [],
    "publicationReferences": ["PMID:15816939"],
    "translations": [],
}

# Shaped like /api/network/annotation/OMIM:154700.
_DISEASE = {
    "disease": {
        "id": "OMIM:154700",
        "name": "Marfan syndrome",
        "mondoId": "MONDO:0007947",
        "description": "A disorder of the connective tissue ...",
    },
    "categories": {
        "Limbs": [
            {
                "id": "HP:0001377",
                "name": "Limited elbow extension",
                "metadata": {
                    "sex": "",
                    "onset": "",
                    "frequency": "29/199",
                    "sources": ["PMID:28050285", "PMID:33436942"],
                },
                "category": "Limbs",
            }
        ]
    },
    "genes": [{"id": "NCBIGene:2200", "name": "FBN1"}],
    "medicalActions": [],
}


class TestHPOEvidenceFields(unittest.TestCase):
    def test_get_term_surfaces_publication_references(self):
        tool = _tool("get_term")
        with patch("tooluniverse.hpo_tool.requests.get", return_value=_resp(_TERM)):
            result = tool.run({"term_id": "HP:0001250"})
        data = result["data"]
        self.assertIn(
            "publication_references",
            data,
            "HPO_get_term must expose the record's publicationReferences",
        )
        self.assertEqual(data["publication_references"], ["PMID:15816939"])

    def test_disease_annotation_surfaces_phenotype_evidence(self):
        tool = _tool("get_disease_annotations")
        with patch("tooluniverse.hpo_tool.requests.get", return_value=_resp(_DISEASE)):
            result = tool.run({"disease_id": "OMIM:154700"})
        pheno = result["data"]["categories"][0]["phenotypes"][0]
        self.assertIn(
            "sources",
            pheno,
            "phenotype rows must carry the PMIDs backing the frequency",
        )
        self.assertEqual(pheno["sources"], ["PMID:28050285", "PMID:33436942"])
        self.assertIn("sex", pheno)
        # frequency is reported alongside its evidence, not bare.
        self.assertEqual(pheno["frequency"], "29/199")


if __name__ == "__main__":
    unittest.main()
