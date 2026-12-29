"""A detached Single Cell Portal study is answered like any other.

/site/studies marks 17 of its 1,074 public studies ``detached``: the portal has
detached the study's data workspace. The flag was dropped, so SCP_get_study
returned SCP160 -- detached, cell_count 7,858, gene_count 0 -- with nothing to
distinguish it from a live study, and the tool's own "not found" message said
detached studies are not exposed by the public API, which is not what the API
does. Nine of the 17 report cell_count 0 and eleven gene_count 0, against 349
of the 1,057 attached studies with no cell count, so the counts do not stand
in for the flag either.
"""

import json

import pytest

from tooluniverse import single_cell_portal_tool as scp

pytestmark = pytest.mark.unit

STUDIES = [
    {
        "accession": "SCP1",
        "name": "Adult mouse hippocampus",
        "description": "sNuc-Seq of the adult mouse hippocampus.",
        "public": True,
        "detached": False,
        "cell_count": 1402,
        "gene_count": 26139,
    },
    {
        "accession": "SCP160",
        "name": "heart_single_cell_10X_RNA-seq",
        "description": "",
        "public": True,
        "detached": True,
        "cell_count": 7858,
        "gene_count": 0,
    },
]


class Answer:
    status_code = 200

    def json(self):
        return STUDIES

    def raise_for_status(self):
        return None


@pytest.fixture
def portal(monkeypatch):
    monkeypatch.setattr(scp.requests, "get", lambda *a, **k: Answer())

    def run(operation, **arguments):
        tool = scp.SingleCellPortalTool(
            {"name": "x", "fields": {"operation": operation}}
        )
        return tool.run(arguments)

    return run


def test_get_study_marks_a_detached_study(portal):
    """It was returned with a cell count and a URL and nothing else to say."""
    detached = portal("get_study", accession="SCP160")["data"]
    assert detached["detached"] is True
    assert detached["cell_count"] == 7858
    live = portal("get_study", accession="SCP1")["data"]
    assert live["detached"] is False


def test_a_listing_marks_them_too(portal):
    """A caller picking a study from a list needs it before fetching one."""
    rows = portal("list_studies", limit=10)["data"]
    assert {row["accession"]: row["detached"] for row in rows} == {
        "SCP1": False,
        "SCP160": True,
    }


def test_the_not_found_message_no_longer_claims_they_are_hidden(portal):
    """It said detached studies are not exposed while returning one."""
    error = portal("get_study", accession="SCP999999")["error"]
    assert "Private studies are not exposed" in error
    assert "detached studies are" in error
    assert "private or detached" not in error


def test_detached_is_declared_on_every_study_shape():
    path = scp.__file__.rsplit("/", 1)[0] + "/data/single_cell_portal_tools.json"
    for config in json.loads(open(path).read()):
        block = config["return_schema"]["oneOf"][0]
        properties = (block.get("items") or block)["properties"]
        assert "detached" in properties, config["name"]
