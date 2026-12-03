"""visualize_protein_structure_pymol: config shape + clean-failure contract.

PyMOL (``pymol-open-source``) is a conda-only dependency, so in a pip-only
environment (including CI) the tool cannot render. These tests pin the two
things that must hold *without* PyMOL installed:

* the parameter schema is a correct either/or (it must not force both
  ``pdb_id`` and ``pdb_content`` at once -- the same shape bug fixed for
  ``visualize_molecule_2d``), and
* ``run()`` returns a clean, hoisted error rather than raising -- a
  ``MissingDependency`` error when PyMOL is absent and no external interpreter
  is configured, and an ``InvalidInput`` error when no structure is supplied.

The actual rendering path is exercised separately where PyMOL is installed; it
is not asserted here because CI has no PyMOL.
"""

import json
import os

import pytest

import tooluniverse.pymol_structure_tool as mod
from tooluniverse.pymol_structure_tool import PyMOLStructureTool

pytestmark = pytest.mark.unit

_CONFIG = os.path.join(
    os.path.dirname(__file__),
    "..",
    "..",
    "src",
    "tooluniverse",
    "data",
    "pymol_structure_tools.json",
)

_TINY_PDB = (
    "ATOM      1  N   ALA A   1      11.104  13.207  10.000  1.00 20.00           N\n"
    "ATOM      2  CA  ALA A   1      12.560  13.207  10.000  1.00 40.00           C\n"
    "END\n"
)


def _config():
    with open(_CONFIG) as fh:
        for tool in json.load(fh):
            if (
                isinstance(tool, dict)
                and tool.get("name") == "visualize_protein_structure_pymol"
            ):
                return tool
    raise AssertionError("visualize_protein_structure_pymol not found in config")


def test_config_is_either_or_not_both_identifiers():
    """The schema must not force both pdb_id and pdb_content at once."""
    tool = _config()
    required = tool["parameter"].get("required")
    assert not required, (
        f"pdb_id and pdb_content are alternatives; required should be empty, "
        f"got {required!r}"
    )
    assert tool["type"] == "PyMOLStructureTool"


def test_missing_pymol_returns_clean_error(monkeypatch):
    """No PyMOL and no external interpreter -> clean MissingDependency error."""
    monkeypatch.setattr(mod, "PYMOL_AVAILABLE", False)
    monkeypatch.delenv("TOOLUNIVERSE_PYMOL_PYTHON", raising=False)
    tool = PyMOLStructureTool(_config())
    result = tool.run({"pdb_content": _TINY_PDB})
    assert result["status"] == "error"
    assert result["data"]["error_type"] == "MissingDependency"


def test_no_structure_input_returns_invalid_input():
    """No pdb_id and no pdb_content -> clean InvalidInput error, no raise."""
    tool = PyMOLStructureTool(_config())
    result = tool.run({})
    assert result["status"] == "error"
    assert result["data"]["error_type"] == "InvalidInput"
