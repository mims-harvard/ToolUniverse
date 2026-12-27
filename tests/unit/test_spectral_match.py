"""Unit tests for SpectralMatchTool: local MS/MS cosine, modified cosine and
spectral entropy similarity. Pure arithmetic, no network. Every value is
hand-derived from the defining formula."""

import json
import math
import os

import pytest

from tooluniverse.spectral_match_tool import SpectralMatchTool

pytestmark = pytest.mark.unit

DATA_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(__file__))),
    "src",
    "tooluniverse",
    "data",
)


@pytest.fixture(scope="module")
def configs():
    with open(os.path.join(DATA_DIR, "spectral_match_tools.json")) as fh:
        return {c["name"]: c for c in json.load(fh)}


def run(configs, name, op, **arguments):
    return SpectralMatchTool(configs[name]).run({"operation": op, **arguments})


# ----------------------------------------------------------------------
# Cosine
# ----------------------------------------------------------------------


def test_cosine_identical_is_one(configs):
    d = run(
        configs, "SpectralMatch_cosine", "cosine",
        spectrum1=[[100, 1.0], [150, 0.5]], spectrum2=[[100, 1.0], [150, 0.5]],
    )["data"]
    assert d["score"] == pytest.approx(1.0)
    assert d["matched_peaks"] == 2


def test_cosine_one_shared_peak(configs):
    # Only m/z 100 matches: numerator 1, denom sqrt(2*2)=2 -> 0.5.
    d = run(
        configs, "SpectralMatch_cosine", "cosine",
        spectrum1=[[100, 1], [150, 1]], spectrum2=[[100, 1], [200, 1]],
    )["data"]
    assert d["score"] == pytest.approx(0.5)
    assert d["matched_peaks"] == 1
    assert d["n_peaks_spectrum1"] == 2 and d["n_peaks_spectrum2"] == 2


def test_cosine_no_overlap_is_zero(configs):
    d = run(
        configs, "SpectralMatch_cosine", "cosine",
        spectrum1=[[100, 1], [150, 1]], spectrum2=[[110, 1], [160, 1]],
    )["data"]
    assert d["score"] == pytest.approx(0.0)
    assert d["matched_peaks"] == 0


def test_cosine_tolerance_controls_match(configs):
    # 0.03 apart: outside 0.02 default, inside a 0.05 tolerance.
    args = dict(spectrum1=[[100.00, 1]], spectrum2=[[100.03, 1]])
    assert run(configs, "SpectralMatch_cosine", "cosine", **args)["data"]["matched_peaks"] == 0
    assert (
        run(configs, "SpectralMatch_cosine", "cosine", tolerance=0.05, **args)["data"][
            "matched_peaks"
        ]
        == 1
    )


def test_cosine_sqrt_intensity_weighting(configs):
    # intensity_power=0.5 -> weights are sqrt of intensity.
    d = run(
        configs, "SpectralMatch_cosine", "cosine",
        spectrum1=[[100, 4], [150, 0]], spectrum2=[[100, 9]],
        intensity_power=0.5,
    )
    # spectrum1 has a zero-intensity peak that is dropped; one matched peak -> score 1.
    assert d["data"]["score"] == pytest.approx(1.0)


# ----------------------------------------------------------------------
# Modified cosine
# ----------------------------------------------------------------------


def test_modified_cosine_precursor_shift(configs):
    # Precursor shift -10: 110->100 and 160->150 both align after the shift.
    d = run(
        configs, "SpectralMatch_modified_cosine", "modified_cosine",
        spectrum1=[[100, 1], [150, 1]], spectrum2=[[110, 1], [160, 1]],
        precursor_mz1=300, precursor_mz2=310,
    )["data"]
    assert d["score"] == pytest.approx(1.0)
    assert d["matched_peaks"] == 2
    assert d["precursor_mass_shift"] == pytest.approx(-10.0)
    # Plain cosine on the same peaks has no overlap.
    plain = run(
        configs, "SpectralMatch_cosine", "cosine",
        spectrum1=[[100, 1], [150, 1]], spectrum2=[[110, 1], [160, 1]],
    )["data"]
    assert plain["score"] == pytest.approx(0.0)


def test_modified_cosine_requires_precursors(configs):
    r = run(
        configs, "SpectralMatch_modified_cosine", "modified_cosine",
        spectrum1=[[100, 1]], spectrum2=[[100, 1]], precursor_mz1=300,
    )
    assert r["status"] == "error"
    assert "precursor_mz2" in r["error"]


# ----------------------------------------------------------------------
# Spectral entropy similarity
# ----------------------------------------------------------------------


def test_entropy_identical_is_one(configs):
    d = run(
        configs, "SpectralMatch_entropy", "entropy",
        spectrum1=[[100, 3], [200, 1], [300, 6]], spectrum2=[[100, 3], [200, 1], [300, 6]],
    )["data"]
    assert d["score"] == pytest.approx(1.0)


def test_entropy_worked_example(configs):
    # Two 2-peak spectra sharing one peak: H1=H2=ln2; merged [0.5,0.25,0.25];
    # Hm = 1.039721; S = 1 - (2*Hm - 2*ln2)/ln4 = 0.5.
    d = run(
        configs, "SpectralMatch_entropy", "entropy",
        spectrum1=[[100, 1], [200, 1]], spectrum2=[[100, 1], [300, 1]],
    )["data"]
    assert d["entropy_spectrum1"] == pytest.approx(math.log(2), abs=1e-5)
    assert d["entropy_merged"] == pytest.approx(1.039721, abs=1e-5)
    assert d["score"] == pytest.approx(0.5, abs=1e-6)
    assert d["matched_peaks"] == 1


def test_entropy_no_overlap_low_score(configs):
    d = run(
        configs, "SpectralMatch_entropy", "entropy",
        spectrum1=[[100, 1]], spectrum2=[[200, 1]],
    )["data"]
    # Two singletons, no overlap: H1=H2=0, merged [0.5,0.5] -> Hm=ln2;
    # S = 1 - (2 ln2 - 0)/ln4 = 1 - 1 = 0.
    assert d["score"] == pytest.approx(0.0, abs=1e-9)


# ----------------------------------------------------------------------
# Errors
# ----------------------------------------------------------------------


def test_bad_inputs(configs):
    assert run(configs, "SpectralMatch_cosine", "cosine", spectrum1=[[100, 1]])["status"] == "error"
    assert (
        run(configs, "SpectralMatch_cosine", "cosine", spectrum1=[], spectrum2=[[100, 1]])["status"]
        == "error"
    )
    # A malformed peak.
    assert (
        run(configs, "SpectralMatch_cosine", "cosine", spectrum1=[[100]], spectrum2=[[100, 1]])[
            "status"
        ]
        == "error"
    )
    # All-zero-intensity spectrum.
    assert (
        run(configs, "SpectralMatch_cosine", "cosine", spectrum1=[[100, 0]], spectrum2=[[100, 1]])[
            "status"
        ]
        == "error"
    )


def test_unknown_operation(configs):
    r = SpectralMatchTool(configs["SpectralMatch_cosine"]).run({"operation": "nope"})
    assert r["status"] == "error"
    assert "available_operations" in r
