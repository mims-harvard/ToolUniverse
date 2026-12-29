from typing import Any

from tooluniverse.pdbe_search_tool import PDBeSearchTool


class _Response:
    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict[str, Any]:
        return {
            "response": {
                "numFound": 10,
                "docs": [
                    {"pdb_id": "1abc"},
                    {"pdb_id": "2abc"},
                    {"pdb_id": "3abc"},
                    {"pdb_id": "4abc"},
                    {"pdb_id": "5abc"},
                    {"pdb_id": "6abc"},
                    {"pdb_id": "7abc"},
                ],
            }
        }


def test_pdbe_organism_search_pages_over_unique_entries(monkeypatch) -> None:
    """`start` indexes unique PDB entries, not entity-level Solr rows.

    Solr rows are read in internal pages and deduplicated by pdb_id, so the
    request the wrapper builds starts at the first unscanned row rather than at
    the caller's `start`.
    """
    captured: dict[str, Any] = {}

    def fake_get(url: str, **kwargs: Any) -> _Response:
        captured.update(kwargs)
        return _Response()

    monkeypatch.setattr("tooluniverse.pdbe_search_tool.requests.get", fake_get)
    tool = PDBeSearchTool({"fields": {"endpoint_type": "search_by_organism"}})

    result = tool.run({"organism": "Homo sapiens", "limit": 2, "start": 4})

    assert captured["params"]["start"] == 0
    assert [item["pdb_id"] for item in result["data"]] == ["5abc", "6abc"]
    assert result["metadata"]["start"] == 4
    assert result["metadata"]["limit"] == 2
    assert result["metadata"]["has_more"] is True
    assert result["metadata"]["next_start"] == 6
