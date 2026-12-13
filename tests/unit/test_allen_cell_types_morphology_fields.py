"""Silent-failure guard for AllenCellTypes_search_specimens.

Measured against the live Brain-Map RMA (ApiCellTypesSpecimenDetail) the raw
specimen record carries 54 fields. Three groups the wrapper promised but did
not deliver, verified live:

1. ``csl__normalized_depth`` -- the soma's fractional cortical depth -- was read
   under the key ``csl__normalized``, which the API does not send, so
   ``soma_location.normalized`` reached the caller as ``None`` on every
   specimen that had a depth (0.25 on a human IFG cell; populated on 22 of 50
   sampled mouse cells).
2. The quantitative morphometrics of the reconstruction
   (``nr__number_bifurcations``, ``nr__number_stems``,
   ``nr__max_euclidean_distance``, ``nr__average_contraction``,
   ``nr__average_parent_daughter_ratio``) were dropped. The tool is named for
   morphology specimens and the description promised reconstruction metadata,
   yet only ``has_reconstruction`` and ``reconstruction_type`` were surfaced --
   whether a reconstruction exists, but nothing it measured.
3. ``cell_reporter_status`` (the Cre reporter labelling, populated on all 50
   sampled mouse cells) and the ``structure_parent__*`` parent region were
   dropped.

Each assertion fails against the pre-fix wrapper: ``_summarize`` read
``csl__normalized`` and never read the morphology, reporter or parent keys.
The test drives ``_summarize`` with a synthetic raw row (no network) so the
guard is deterministic.
"""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

from tooluniverse.allen_cell_types_tool import AllenCellTypesSpecimensTool

pytestmark = pytest.mark.unit

SRC = (
    Path(__file__).parent.parent.parent
    / "src/tooluniverse/allen_cell_types_tool.py"
)
CONFIG_PATH = (
    Path(__file__).parent.parent.parent
    / "src/tooluniverse/data/allen_cell_types_tools.json"
)

# A raw RMA row shaped like the live API answer, with every field this guard
# covers populated from a real mouse specimen's values.
RAW_ROW = {
    "specimen__id": 12345,
    "specimen__name": "Specimen-X",
    "donor__species": "Mus musculus",
    "cell_reporter_status": "positive",
    "structure__name": "Primary visual area, layer 2/3",
    "structure__acronym": "VISp2/3",
    "structure__id": 821,
    "structure_parent__acronym": "VISp",
    "structure_parent__id": 385,
    "csl__x": 8783.18,
    "csl__y": 974.17,
    "csl__z": 8032.79,
    "csl__normalized_depth": 0.441731995791354,
    "line_name": "Pvalb-IRES-Cre",
    "nr__reconstruction_type": "full",
    "nr__number_bifurcations": 21,
    "nr__number_stems": 2,
    "nr__max_euclidean_distance": 449.536507264805,
    "nr__average_contraction": 0.930489350833036,
    "nr__average_parent_daughter_ratio": 0.987559519473105,
}


def _summary():
    return AllenCellTypesSpecimensTool._summarize(RAW_ROW)


def _schema():
    configs = json.loads(CONFIG_PATH.read_text())
    cfg = next(c for c in configs if c["name"] == "AllenCellTypes_search_specimens")
    return json.dumps(cfg["return_schema"])


def test_soma_normalized_depth_reaches_caller():
    """Read under the right key; the old key the API never sent is gone."""
    source = SRC.read_text()
    assert 'r.get("csl__normalized_depth")' in source
    assert 'r.get("csl__normalized")' not in source
    soma = _summary()["soma_location"]
    assert soma is not None
    assert soma["normalized_depth"] == pytest.approx(0.441731995791354)


def test_morphology_metrics_reach_caller():
    """The reconstruction's measured morphometrics reach the caller."""
    source = SRC.read_text()
    for key in (
        "nr__number_bifurcations",
        "nr__number_stems",
        "nr__max_euclidean_distance",
        "nr__average_contraction",
        "nr__average_parent_daughter_ratio",
    ):
        # the quoted raw key (ruff wraps some r.get(...) across lines); these
        # nr__ keys occur nowhere else in the module.
        assert f'"{key}"' in source, f"wrapper does not read {key}"
    morph = _summary()["morphology"]
    assert morph is not None
    assert morph["number_bifurcations"] == 21
    assert morph["number_stems"] == 2
    assert morph["max_euclidean_distance"] == pytest.approx(449.536507264805)


def test_morphology_is_null_without_a_reconstruction():
    bare = AllenCellTypesSpecimensTool._summarize({"specimen__id": 1})
    assert bare["morphology"] is None


def test_cell_reporter_status_reaches_caller():
    assert 'r.get("cell_reporter_status")' in SRC.read_text()
    assert _summary()["cell_reporter_status"] == "positive"


def test_structure_parent_reaches_caller():
    source = SRC.read_text()
    assert 'r.get("structure_parent__acronym")' in source
    assert 'r.get("structure_parent__id")' in source
    s = _summary()
    assert s["structure_parent_acronym"] == "VISp"
    assert s["structure_parent_id"] == 385


def test_return_schema_declares_the_new_fields():
    """The return_schema declares every newly surfaced field."""
    schema = _schema()
    for field in (
        "cell_reporter_status",
        "normalized_depth",
        "morphology",
        "number_bifurcations",
        "structure_parent_acronym",
    ):
        assert f'"{field}"' in schema, f"return_schema does not declare {field}"
