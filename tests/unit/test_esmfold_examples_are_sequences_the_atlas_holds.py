"""ESMFold's declared examples were two sequences it cannot answer for.

The tool stopped folding when api.esmatlas.com/foldSequence was retired, and
now answers from the public ESM Protein Atlas, which identifies a protein by
the MD5 of the exact sequence. Both declared examples stayed as they were:
the first 50 residues of human haemoglobin alpha and the first 40 of HRAS.
A fragment has a different MD5 from the protein it was cut from, so the Atlas
holds neither, and the weekly health check of 2026-12-28 reported the family
as failing with "This sequence is not in the public ESM Protein Atlas".

Measured against the Atlas on 2026-12-28:

    MVLSPADKTNVKAAWGKVGAHAGEYGAEALERMFLSFPTTKTYFPHFDLSH        404
    MTEYKLVVVGAGGVGKSALTIQLIQNHFVDEYDPTIEDSY                   404
    the full 142-residue haemoglobin alpha chain               200
    the full 189-residue HRAS                                  200

So the examples promise an input the tool rejects, while the complete form of
the very same protein works. The fix is the sequences, not the tool.
"""

import hashlib
import json
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).parent.parent.parent
CONFIG = ROOT / "src" / "tooluniverse" / "data" / "esmfold_tools.json"

# The two fragments that were declared, by the hash the Atlas would look up.
_FRAGMENTS = {
    "MVLSPADKTNVKAAWGKVGAHAGEYGAEALERMFLSFPTTKTYFPHFDLSH",
    "MTEYKLVVVGAGGVGKSALTIQLIQNHFVDEYDPTIEDSY",
}


def _tool():
    for entry in json.loads(CONFIG.read_text(encoding="utf-8")):
        if entry["name"] == "ESMFold_predict_structure":
            return entry
    raise AssertionError("ESMFold_predict_structure is not in esmfold_tools.json")


def test_no_declared_example_is_a_fragment_the_atlas_cannot_hold():
    examples = _tool()["test_examples"]
    assert examples, "the tool declares no example at all"
    for example in examples:
        sequence = example["sequence"]
        assert sequence not in _FRAGMENTS, (
            "this sequence is a truncation of a protein the Atlas holds, and the "
            "Atlas matches on the MD5 of the exact sequence, so it answers 404"
        )
        # The two proteins that were truncated are both over 100 residues; a
        # fragment short enough to be a cut rather than a protein is the shape
        # of the defect, whichever protein it came from.
        assert len(sequence) >= 100, (
            f"{len(sequence)} residues is a fragment, and the Atlas holds "
            "proteins rather than pieces of them"
        )


def test_the_examples_are_the_proteins_the_fragments_came_from():
    """Not just any sequence: the full form of each truncated protein, so the
    example still demonstrates what it was written to demonstrate."""
    sequences = [e["sequence"] for e in _tool()["test_examples"]]
    for fragment in _FRAGMENTS:
        assert any(
            s.startswith(fragment) and len(s) > len(fragment) for s in sequences
        ), (
            f"no example extends {fragment[:20]}..., so the protein the example "
            "was about is no longer covered"
        )


def test_the_parameter_description_does_not_offer_a_fragment():
    """The description is what a caller copies, so it must not hand them an
    input the tool rejects."""
    description = _tool()["parameter"]["properties"]["sequence"]["description"]
    for fragment in _FRAGMENTS:
        assert f"'{fragment}'" not in description
    assert "fragment" in description.lower(), (
        "the description should say that a fragment does not match, since that "
        "is the one thing a caller cannot guess from the parameter's name"
    )


def test_the_atlas_is_keyed_by_the_whole_sequence():
    """What makes a fragment a miss rather than a partial hit."""
    full = next(
        s
        for s in (e["sequence"] for e in _tool()["test_examples"])
        if s.startswith("MVLSPADKTNVKAAWGKVGAHAGEYGAEALERMFLSFPTTKTYFPHFDLSH")
    )
    fragment = "MVLSPADKTNVKAAWGKVGAHAGEYGAEALERMFLSFPTTKTYFPHFDLSH"
    assert hashlib.md5(full.encode()).hexdigest() != hashlib.md5(
        fragment.encode()
    ).hexdigest()
