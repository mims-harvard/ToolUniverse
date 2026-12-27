"""ReactomeInteractors surfaces the evidence pointer, not just a count.

Each interactor Reactome returns carries `evidences` (a COUNT of the
IntAct experimental records) together with `evidencesURL` (the IntAct query
that lists those records) and `accURL` (the interactor's resolvable UniProt
URL). The wrapper used to keep the count and drop both URLs, so a caller was
told an interaction had 122 supporting evidences but had no way to inspect or
cite a single one -- the provenance a confidence score is only as good as.

The mock mirrors the live `/details` shape (acc, alias, score, evidences,
evidencesURL, accURL), so the test asserts the mapping without the network.
"""

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.reactome_interactors_tool import ReactomeInteractorsTool

pytestmark = pytest.mark.unit


def _tool():
    return ReactomeInteractorsTool(
        {"name": "ReactomeInteractors_get_protein_interactors", "fields": {}}
    )


def _fake_get(url, params=None, **kwargs):
    resp = MagicMock()
    resp.raise_for_status = MagicMock()
    if url.endswith("/summary"):
        resp.json.return_value = {"entities": [{"acc": "P04637", "count": 1}]}
    else:
        resp.json.return_value = {
            "resource": "IntAct",
            "entities": [
                {
                    "acc": "P04637",
                    "count": 1,
                    "interactors": [
                        {
                            "acc": "Q00987",
                            "alias": "MDM2",
                            "score": 0.995,
                            "evidences": 122,
                            "evidencesURL": "https://www.ebi.ac.uk/intact/pages/interactions/interactions.xhtml?query=EBI-3892574",
                            "accURL": "http://purl.uniprot.org/uniprot/Q00987",
                        }
                    ],
                }
            ],
        }
    return resp


def test_interactor_carries_the_evidence_and_accession_urls():
    with patch("tooluniverse.reactome_interactors_tool.requests.get", _fake_get):
        out = _tool().run({"accession": "P04637"})
    row = out["data"]["interactors"][0]
    # The count is kept...
    assert row["evidences"] == 122
    # ...and now the pointer to those 122 records, and the accession URL, are too.
    assert row["evidence_url"].endswith("EBI-3892574")
    assert row["accession_url"] == "http://purl.uniprot.org/uniprot/Q00987"


def test_schema_declares_the_url_fields():
    cfg = json.loads(
        (
            Path(__file__).resolve().parents[2]
            / "src"
            / "tooluniverse"
            / "data"
            / "reactome_interactors_tools.json"
        ).read_text(encoding="utf-8")
    )
    tool = next(
        t
        for t in cfg
        if t["name"] == "ReactomeInteractors_get_protein_interactors"
    )
    item = tool["return_schema"]["oneOf"][0]["properties"]["interactors"]["items"][
        "properties"
    ]
    for name in ("evidence_url", "accession_url"):
        assert name in item, f"{name} is returned and not declared"
