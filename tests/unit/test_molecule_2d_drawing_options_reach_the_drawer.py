"""visualize_molecule_2d echoed drawing options it never applied.

show_atom_numbers, show_bond_numbers and include_stereo were read from the
arguments and written straight into the answer's metadata, but the picture came
from Draw.MolToSVG / Draw.MolToImage, which take none of them: the image was
byte-identical whatever the caller asked for, while metadata said the option
had been honoured. These tests drive the real RDKit drawer and compare the
rendered bytes.
"""

import base64
import json
import unittest
from importlib.resources import files

import pytest

pytestmark = pytest.mark.unit

pytest.importorskip("rdkit")

from tooluniverse.molecule_2d_tool import Molecule2DTool  # noqa: E402

_CONFIG = {
    c["name"]: c
    for c in json.loads(
        (files("tooluniverse.data") / "molecule_2d_tools.json").read_text(
            encoding="utf-8"
        )
    )
}["visualize_molecule_2d"]

# L-alanine: one defined stereocentre, so include_stereo has something to show.
_SMILES = "C[C@H](N)C(=O)O"


def _render(**extra):
    tool = Molecule2DTool(_CONFIG)
    out = tool.run({"smiles": _SMILES, "output_format": "svg", **extra})
    assert out["status"] == "success", out
    viz = out["data"]["visualization"]
    return base64.b64decode(viz["static_image"]).decode("utf-8"), viz["metadata"]


class DrawingOptionsChangeTheImageTest(unittest.TestCase):
    def setUp(self):
        self.plain, self.plain_meta = _render()

    def test_atom_numbers_change_the_drawing(self):
        svg, meta = _render(show_atom_numbers=True)
        self.assertTrue(meta["show_atom_numbers"])
        self.assertNotEqual(svg, self.plain)

    def test_bond_numbers_change_the_drawing(self):
        svg, meta = _render(show_bond_numbers=True)
        self.assertTrue(meta["show_bond_numbers"])
        self.assertNotEqual(svg, self.plain)

    def test_dropping_stereo_changes_the_drawing(self):
        svg, meta = _render(include_stereo=False)
        self.assertFalse(meta["include_stereo"])
        self.assertNotEqual(svg, self.plain)

    def test_include_stereo_is_reported_and_defaults_to_true(self):
        self.assertTrue(self.plain_meta["include_stereo"])


class PNGStillRendersTest(unittest.TestCase):
    def test_png_output_is_a_png(self):
        tool = Molecule2DTool(_CONFIG)
        out = tool.run({"smiles": _SMILES, "output_format": "png"})
        self.assertEqual(out["status"], "success")
        image = out["data"]["visualization"]["static_image"]
        payload = image.split(",", 1)[-1]
        self.assertTrue(base64.b64decode(payload).startswith(b"\x89PNG"))


if __name__ == "__main__":
    unittest.main()
