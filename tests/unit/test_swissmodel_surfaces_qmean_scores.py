"""Regression guard: SwissModelTool read stale QMEAN keys.

``_flatten_structure`` read ``qmean.get("qmean4_global_score")`` and
``qmean.get("qmean_z_score")``. The SWISS-MODEL Repository API renamed those
fields: a model's QMEAN block now carries ``qmean4_norm_score`` /
``qmean4_z_score`` (plus the QMEAN6 variants and the QMEANDisCo
``avg_local_score`` and 12 component scores). Reading the old names returned
None for every model that actually carried QMEAN, so the single global quality
number the class docstring promises as a "quality metric" was silently null.

Confirmed live against
https://swissmodel.expasy.org/repository/uniprot/P04637.json -- its 4
SWISS-MODEL-built models each carry a ``qmean`` block with 18 sub-scores and
``qmean4_norm_score == 0.707`` on the first, while the shipped wrapper reported
``qmean_global == None`` on all of them.

This is a MEASURED guard: the fixture is a trimmed-but-faithful QMEAN block from
that response, and each asserted value is one the API returned.
"""

from pathlib import Path

import pytest

import tooluniverse.swissmodel_tool as swissmodel_module
from tooluniverse.swissmodel_tool import SwissModelTool

pytestmark = pytest.mark.unit

_SRC = Path(swissmodel_module.__file__)

# One real QMEAN block from the P04637 response (values verbatim).
_QMEAN = {
    "qmean4_norm_score": 0.707,
    "qmean4_z_score": -1.629,
    "qmean6_norm_score": 0.755,
    "qmean6_z_score": -0.45,
    "avg_local_score": 0.685,
    "avg_local_score_error": 0.051,
    "packing_norm_score": -0.273,
    "packing_z_score": -1.668,
    "torsion_norm_score": -0.189,
    "torsion_z_score": -1.167,
}

_STRUCTURE = {
    "template": "4mzr.1.C",
    "provider": "SWISSMODEL",
    "method": "Homology",
    "coverage": 0.5,
    "qmean": _QMEAN,
}


def test_global_qmean_score_is_not_null_when_the_api_sent_it():
    """The renamed QMEAN keys reach qmean_global / qmean_z_score."""
    model = SwissModelTool._flatten_structure(_STRUCTURE)
    assert model["qmean_global"] == 0.707
    assert model["qmean_z_score"] == -1.629


def test_qmeandisco_average_local_score_is_surfaced():
    model = SwissModelTool._flatten_structure(_STRUCTURE)
    assert model["qmean_avg_local_score"] == 0.685


def test_full_qmean_block_is_passed_through():
    """No sub-score is dropped: the whole 18-field block reaches the caller."""
    model = SwissModelTool._flatten_structure(_STRUCTURE)
    assert model["qmean"] == _QMEAN
    # A component score only the full block carries.
    assert model["qmean"]["packing_z_score"] == -1.668


def test_a_model_without_qmean_reports_nothing_fabricated():
    """A PDB-provider structure has no QMEAN; the keys must not appear."""
    model = SwissModelTool._flatten_structure({"template": "x", "provider": "PDB"})
    assert "qmean_global" not in model
    assert "qmean" not in model


def test_source_no_longer_reads_the_stale_qmean_keys():
    """Source anchor: the old key names are the signature of the drop.

    Counted 2 in the parent commit (``_flatten_structure`` and the summary
    handler). If either reappears the wrapper has regained a stale read and the
    quality number goes silently null again.
    """
    src = _SRC.read_text()
    assert 'get("qmean4_global_score")' not in src
    assert "qmean4_norm_score" in src
    assert "qmean4_z_score" in src
