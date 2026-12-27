"""Tests for the EBI OxO (Ontology Xref Service) cross-reference mapping tools.

Guards the latent wrapper defect: on the /search endpoint ``querySource`` is the
plain prefix string (e.g. "HP") and the human-readable query label lives at the
top level of the search result ("Seizure"). The wrapper must read the label from
the top-level ``label`` (not from ``querySource``), surface each mapping's
``sourcePrefixes``, and must not emit a phantom always-null ``source_type``.

The mocked payload below is a verbatim copy of a live
``https://www.ebi.ac.uk/spot/oxo/api/search?ids=HP:0001250`` response.
"""

from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.oxo_tool import OxOTool

pytestmark = pytest.mark.unit


# Verbatim shape of a live OxO /search response for HP:0001250.
LIVE_SEARCH_PAYLOAD = {
    "_embedded": {
        "searchResults": [
            {
                "queryId": "HP:0001250",
                "querySource": "HP",
                "curie": "HP:0001250",
                "label": "Seizure",
                "mappingResponseList": [
                    {
                        "curie": "MESH:D004827",
                        "label": "Epilepsy",
                        "sourcePrefixes": ["HP"],
                        "targetPrefix": "MESH",
                        "distance": 1,
                    },
                    {
                        "curie": "MESH:D012640",
                        "label": "Seizures",
                        "sourcePrefixes": ["HP"],
                        "targetPrefix": "MESH",
                        "distance": 1,
                    },
                ],
            }
        ]
    },
    "page": {"size": 20, "totalElements": 1, "totalPages": 1, "number": 0},
}


@pytest.fixture
def get_tool():
    return OxOTool(
        {
            "name": "OxO_get_ontology_mappings",
            "type": "OxOTool",
            "fields": {"endpoint": "get_mappings"},
        }
    )


@pytest.fixture
def search_tool():
    return OxOTool(
        {
            "name": "OxO_search_ontology_mappings",
            "type": "OxOTool",
            "fields": {"endpoint": "search_mappings"},
        }
    )


def _mock_response(payload):
    resp = MagicMock()
    resp.status_code = 200
    resp.json.return_value = payload
    resp.raise_for_status.return_value = None
    return resp


class TestGetMappingsSilentFailureGuard:
    @patch("tooluniverse.oxo_tool.requests.get")
    def test_query_label_is_non_null(self, mock_get, get_tool):
        """query_label comes from the top-level label, not querySource."""
        mock_get.return_value = _mock_response(LIVE_SEARCH_PAYLOAD)
        result = get_tool.run({"term_id": "HP:0001250", "distance": 1})
        assert result["status"] == "success"
        # The defect produced query_label is None on every call.
        assert result["data"]["query_label"] == "Seizure"

    @patch("tooluniverse.oxo_tool.requests.get")
    def test_source_prefixes_present_and_no_phantom_source_type(
        self, mock_get, get_tool
    ):
        """Each mapping surfaces sourcePrefixes and omits the phantom source_type."""
        mock_get.return_value = _mock_response(LIVE_SEARCH_PAYLOAD)
        result = get_tool.run({"term_id": "HP:0001250", "distance": 1})
        mappings = result["data"]["mappings"]
        assert len(mappings) == 2
        for m in mappings:
            assert m["source_prefixes"] == ["HP"]
            # The phantom always-null field must be gone.
            assert "source_type" not in m


class TestSearchMappingsSilentFailureGuard:
    @patch("tooluniverse.oxo_tool.requests.get")
    def test_query_label_and_source_prefixes(self, mock_get, search_tool):
        """Batch search surfaces query_label and sourcePrefixes per result."""
        mock_get.return_value = _mock_response(LIVE_SEARCH_PAYLOAD)
        result = search_tool.run({"term_ids": "HP:0001250", "distance": 1})
        assert result["status"] == "success"
        entry = result["data"]["results"][0]
        assert entry["query_label"] == "Seizure"
        assert entry["mappings_count"] == 2
        for m in entry["mappings"]:
            assert m["source_prefixes"] == ["HP"]
            assert "source_type" not in m
