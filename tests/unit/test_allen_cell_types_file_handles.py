"""An Allen Cell Types specimen row leads to the specimen's own data files.

Brain-Map gives every specimen a well-known-file id for its recorded sweeps
(``erwkf__id``) and, where one exists, for its reconstructed arbor
(``nrwkf__id``); both are fetched from
https://api.brain-map.org/api/v2/well_known_file_download/<id>, which is the
same route the record's own ``morph_thumb_path`` uses. The row reported that a
reconstruction exists and five numbers measured from it, and dropped the id
that fetches it, so an answer about a neuron's morphology could not lead to
the morphology.

Measured against ApiCellTypesSpecimenDetail, 2,000 of the 2,333 specimens:
``erwkf__id`` is on all 2,000, ``nrwkf__id`` on the 563 that have a
reconstruction_type, and id 500961530 downloads an 83,865-byte SWC. The fourth
model count, ``m__biophys``, was the only one of the API's four left out.
"""

import json

import pytest

from tooluniverse import allen_cell_types_tool as act

pytestmark = pytest.mark.unit

RECONSTRUCTED = {
    "specimen__id": 486630344,
    "specimen__name": "Sst-IRES-Cre;Ai14-177736.03.01.01",
    "donor__species": "Mus musculus",
    "structure__name": "Primary visual area, layer 5",
    "nr__reconstruction_type": "dendrite-only",
    "nr__number_bifurcations": 26,
    "nr__number_stems": 5,
    "nr__max_euclidean_distance": 310.4,
    "nr__average_contraction": 0.89,
    "nr__average_parent_daughter_ratio": 0.82,
    "nrwkf__id": 500961530,
    "erwkf__id": 491200026,
    "m__glif": 5,
    "m__biophys": 2,
    "m__biophys_perisomatic": 1,
    "m__biophys_all_active": 0,
}

NOT_RECONSTRUCTED = {
    "specimen__id": 518623704,
    "specimen__name": "Pvalb-IRES-Cre;Ai14-183431.03.02.01",
    "donor__species": "Mus musculus",
    "nr__reconstruction_type": None,
    "nrwkf__id": None,
    "erwkf__id": 567445460,
    "m__glif": 2,
    "m__biophys": 0,
    "m__biophys_perisomatic": 0,
    "m__biophys_all_active": 0,
}


class Answer:
    status_code = 200

    def json(self):
        return {
            "success": True,
            "total_rows": 2,
            "msg": [RECONSTRUCTED, NOT_RECONSTRUCTED],
        }

    def raise_for_status(self):
        return None


@pytest.fixture
def specimens(monkeypatch):
    monkeypatch.setattr(act.requests, "get", lambda *a, **k: Answer())
    tool = act.AllenCellTypesSpecimensTool(
        {"name": "AllenCellTypes_search_specimens", "fields": {}}
    )
    return lambda **arguments: tool.run(arguments)


DOWNLOAD = "https://api.brain-map.org/api/v2/well_known_file_download"


def test_a_reconstructed_cell_gives_the_id_that_fetches_the_swc(specimens):
    """has_reconstruction said one exists and nothing said where."""
    row = specimens(species="mouse")["data"][0]
    assert row["has_reconstruction"] is True
    assert row["reconstruction_file_id"] == 500961530
    assert row["reconstruction_download_url"] == f"{DOWNLOAD}/500961530"


def test_every_specimen_gives_the_id_of_its_recorded_sweeps(specimens):
    """The electrophysiology file is on all of them, reconstructed or not."""
    rows = specimens(species="mouse")["data"]
    assert [row["electrophysiology_file_id"] for row in rows] == [
        491200026,
        567445460,
    ]
    assert rows[1]["electrophysiology_download_url"] == f"{DOWNLOAD}/567445460"


def test_a_cell_without_a_reconstruction_says_null_not_a_url(specimens):
    row = specimens(species="mouse")["data"][1]
    assert row["has_reconstruction"] is False
    assert row["reconstruction_file_id"] is None
    assert row["reconstruction_download_url"] is None


def test_the_fourth_model_count_is_reported_with_the_other_three(specimens):
    row = specimens(species="mouse")["data"][0]
    assert row["model_counts"] == {
        "glif": 5,
        "biophysical": 2,
        "biophysical_perisomatic": 1,
        "biophysical_all_active": 0,
    }


def test_the_file_handles_are_declared():
    path = act.__file__.rsplit("/", 1)[0] + "/data/allen_cell_types_tools.json"
    config = json.loads(open(path).read())[0]
    items = config["return_schema"]["oneOf"][0]["items"]["properties"]
    assert {
        "reconstruction_file_id",
        "reconstruction_download_url",
        "electrophysiology_file_id",
        "electrophysiology_download_url",
    } <= set(items)
    assert "biophysical" in items["model_counts"]["properties"]
