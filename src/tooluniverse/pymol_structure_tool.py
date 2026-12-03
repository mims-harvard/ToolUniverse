"""PyMOL publication-quality protein/molecule structure figure tool.

``visualize_protein_structure_3d`` produces an *interactive* py3Dmol viewer
(HTML/JS). This tool fills the complementary gap: a *static, publication-ready*
rendered image (ray-traced PNG) with the controls papers actually need —
cartoon/surface/stick representations, colouring by chain, secondary structure,
B-factor or AlphaFold pLDDT confidence, binding-site residue highlighting,
ligand display, transparent backgrounds, and optional superposition of a second
structure with the reported RMSD.

Rendering is done by PyMOL (``pymol-open-source``, Apache-2.0) in headless
library mode, so it works on servers with no display. The heavy lifting lives
in :mod:`tooluniverse._pymol_render`, which depends only on PyMOL + stdlib.

Dependency resolution (``run`` picks the first that works):

1. PyMOL importable in this interpreter → render in-process.
2. ``TOOLUNIVERSE_PYMOL_PYTHON`` set to a Python that has PyMOL → render in a
   subprocess (lets a pip-only ToolUniverse install drive a separate PyMOL
   environment).
3. Otherwise a clean error explaining how to install PyMOL.

PyMOL is not on PyPI; install with ``conda install -c conda-forge
pymol-open-source`` (or ``micromamba``/``mamba``).
"""

import json
import os
import subprocess
import sys
import tempfile
from typing import Any, Dict, Optional

import requests

from .visualization_tool import VisualizationTool
from .tool_registry import register_tool
from .utils import hoist_error

# Optional dependency probe at module load so a missing package becomes a clean
# error rather than an exception (framework optional-dependency pattern).
PYMOL_AVAILABLE = False
_IMPORT_ERROR: Optional[str] = None
try:
    import pymol2  # noqa: F401

    PYMOL_AVAILABLE = True
except Exception as exc:  # ImportError or a downstream init failure
    _IMPORT_ERROR = str(exc)

_RENDER_SCRIPT = os.path.join(os.path.dirname(__file__), "_pymol_render.py")
_INSTALL_HINT = (
    "PyMOL is required for publication-quality rendering and is not on PyPI. "
    "Install it with 'conda install -c conda-forge pymol-open-source' (or "
    "micromamba/mamba) into this environment, or point the environment variable "
    "TOOLUNIVERSE_PYMOL_PYTHON at a Python interpreter that has it."
)

_MAX_PX = 4000
_MAX_DPI = 600


@register_tool("PyMOLStructureTool")
class PyMOLStructureTool(VisualizationTool):
    """Render a publication-quality static structure figure with PyMOL."""

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        pdb_id = arguments.get("pdb_id")
        pdb_content = arguments.get("pdb_content")
        superpose_pdb_id = arguments.get("superpose_pdb_id")
        superpose_pdb_content = arguments.get("superpose_pdb_content")

        # Resolve the primary structure.
        try:
            pdb_text = self._resolve_structure(pdb_content, pdb_id)
        except ValueError as exc:
            return hoist_error(
                self.create_error_response(str(exc), "StructureFetchError")
            )
        if not pdb_text:
            return hoist_error(
                self.create_error_response(
                    "Either pdb_id or pdb_content must be provided.", "InvalidInput"
                )
            )

        # Resolve the optional superposition structure.
        superpose_text = None
        if superpose_pdb_content or superpose_pdb_id:
            try:
                superpose_text = self._resolve_structure(
                    superpose_pdb_content, superpose_pdb_id
                )
            except ValueError as exc:
                return hoist_error(
                    self.create_error_response(
                        f"superpose structure: {exc}", "StructureFetchError"
                    )
                )

        spec = {
            "pdb_text": pdb_text,
            "superpose_pdb_text": superpose_text,
            "representation": arguments.get("representation", "cartoon"),
            "color_by": arguments.get("color_by", "spectrum"),
            "color": arguments.get("color", "cyan"),
            "highlight_residues": arguments.get("highlight_residues"),
            "show_ligands": arguments.get("show_ligands", True),
            "background": arguments.get("background", "white"),
            "width": min(int(arguments.get("width", self.default_width)), _MAX_PX),
            "height": min(int(arguments.get("height", self.default_height)), _MAX_PX),
            "dpi": min(int(arguments.get("dpi", 150)), _MAX_DPI),
            "ray_trace": bool(arguments.get("ray_trace", True)),
        }

        # Render: in-process if PyMOL is here, else a configured subprocess.
        if PYMOL_AVAILABLE:
            try:
                from ._pymol_render import render

                out = render(spec)
            except Exception as exc:
                return hoist_error(
                    self.create_error_response(
                        f"PyMOL rendering failed: {exc}", "RenderError"
                    )
                )
        else:
            pymol_python = os.environ.get("TOOLUNIVERSE_PYMOL_PYTHON")
            if not pymol_python:
                return hoist_error(
                    self.create_error_response(_INSTALL_HINT, "MissingDependency")
                )
            out = self._render_subprocess(pymol_python, spec)

        if not out.get("ok"):
            return hoist_error(
                self.create_error_response(
                    out.get("error", "PyMOL rendering failed"), "RenderError"
                )
            )

        metadata = out.get("metadata", {})
        metadata["pdb_id"] = pdb_id
        if superpose_text is not None:
            metadata["superposed"] = True
            metadata["rmsd"] = out.get("rmsd")
            metadata["n_aligned_atoms"] = out.get("n_aligned_atoms")
            if out.get("align_error"):
                metadata["align_error"] = out["align_error"]

        png_b64 = out["png_base64"]
        html = (
            f'<img alt="PyMOL structure figure" '
            f'src="data:image/png;base64,{png_b64}" '
            f'style="max-width:100%;height:auto;" />'
        )
        viz_response = self.create_visualization_response(
            html_content=html,
            viz_type="protein_structure_pymol",
            data={
                "rmsd": out.get("rmsd"),
                "n_aligned_atoms": out.get("n_aligned_atoms"),
            },
            static_image=png_b64,
            metadata=metadata,
        )
        return {"status": "success", "data": viz_response}

    def _resolve_structure(
        self, content: Optional[str], pdb_id: Optional[str]
    ) -> Optional[str]:
        """Return PDB text from inline content or by fetching a PDB ID."""
        if content:
            return content
        if pdb_id:
            return self._fetch_pdb_content(pdb_id)
        return None

    def _fetch_pdb_content(self, pdb_id: str) -> str:
        """Fetch PDB coordinates from RCSB."""
        pdb_id = pdb_id.strip()
        url = f"https://files.rcsb.org/view/{pdb_id.upper()}.pdb"
        try:
            resp = requests.get(url, timeout=30)
            resp.raise_for_status()
            return resp.text
        except requests.RequestException as exc:
            raise ValueError(f"Failed to fetch PDB '{pdb_id}': {exc}")

    def _render_subprocess(
        self, pymol_python: str, spec: Dict[str, Any]
    ) -> Dict[str, Any]:
        """Render in a separate interpreter that has PyMOL installed."""
        if not os.path.exists(_RENDER_SCRIPT):
            return {"ok": False, "error": "renderer script not found"}
        with tempfile.TemporaryDirectory() as tmp:
            spec_path = os.path.join(tmp, "spec.json")
            result_path = os.path.join(tmp, "result.json")
            spec = dict(spec)
            spec["out_png"] = os.path.join(tmp, "figure.png")
            with open(spec_path, "w") as fh:
                json.dump(spec, fh)
            try:
                proc = subprocess.run(
                    [pymol_python, _RENDER_SCRIPT, spec_path, result_path],
                    cwd=tmp,
                    capture_output=True,
                    text=True,
                    timeout=300,
                )
            except subprocess.TimeoutExpired:
                return {"ok": False, "error": "PyMOL rendering timed out (300s)"}
            except OSError as exc:
                return {
                    "ok": False,
                    "error": f"could not launch TOOLUNIVERSE_PYMOL_PYTHON: {exc}",
                }
            if not os.path.exists(result_path):
                tail = (proc.stderr or proc.stdout or "")[-500:]
                return {
                    "ok": False,
                    "error": f"PyMOL subprocess produced no result. {tail}".strip(),
                }
            with open(result_path, "r") as fh:
                return json.load(fh)


# Allow ``python -m tooluniverse.pymol_structure_tool`` to behave like the
# standalone renderer when a subprocess points here instead of _pymol_render.py.
if __name__ == "__main__":  # pragma: no cover
    from ._pymol_render import _main

    raise SystemExit(_main(sys.argv))
