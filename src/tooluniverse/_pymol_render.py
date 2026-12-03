"""Standalone PyMOL rendering helper for publication-quality structure figures.

This module deliberately depends only on PyMOL (``pymol2``) and the Python
standard library — never on the rest of ToolUniverse. That keeps it usable in
two ways:

1. **In-process**: ``PyMOLStructureTool`` imports :func:`render` directly when
   ``pymol2`` is importable in the running interpreter (e.g. ToolUniverse
   installed into a conda environment that also has ``pymol-open-source``).
2. **Subprocess**: when ToolUniverse runs in an interpreter *without* PyMOL
   (the common pip-only install), the tool shells out to a separate Python
   that does have it (``TOOLUNIVERSE_PYMOL_PYTHON``) and runs this file as a
   script: ``python _pymol_render.py <spec.json> <result.json>``. Because the
   script imports only ``pymol2`` and stdlib, that interpreter needs nothing
   from ToolUniverse.

PyMOL renders fully off-screen (no X display) in library mode via
``pymol2.PyMOL()``, so this works on headless servers.

``pymol-open-source`` is Apache-licensed and installable with
``conda install -c conda-forge pymol-open-source`` (or
``micromamba``/``mamba``). It is not available on PyPI.
"""

from __future__ import annotations

import base64
import json
import os
import sys
import tempfile
from typing import Any, Dict

# A reserved-word-safe set of object names. PyMOL treats single letters such as
# "b" (b-factor) as reserved and silently renames the object, which then breaks
# every later selection — so the structures always get these explicit names.
_TARGET = "target"
_MOBILE = "mobile"

_PALETTE = [
    "marine",
    "orange",
    "forest",
    "purple",
    "salmon",
    "teal",
    "yellow",
    "slate",
    "deepsalmon",
    "limegreen",
]


def _apply_color(cmd, color_by: str, color: str, sele: str) -> None:
    """Apply a colouring scheme to a selection; never raise."""
    try:
        if color_by == "spectrum":
            # Rainbow N -> C along the chain; fall back to all atoms if no CA.
            if cmd.count_atoms(f"{sele} and name CA"):
                cmd.spectrum("count", "rainbow", f"{sele} and name CA")
            else:
                cmd.spectrum("count", "rainbow", sele)
        elif color_by == "bfactor":
            cmd.spectrum("b", "blue_white_red", sele)
        elif color_by == "plddt":
            # AlphaFold stores the per-residue pLDDT confidence (0-100) in the
            # B-factor column; low = orange/red, high = blue.
            cmd.spectrum(
                "b", "red_yellow_green_cyan_blue", sele, minimum=0, maximum=100
            )
        elif color_by == "chain":
            chains = [c for c in cmd.get_chains(sele) if c]
            if chains:
                for i, ch in enumerate(chains):
                    cmd.color(_PALETTE[i % len(_PALETTE)], f"{sele} and chain {ch}")
            else:
                cmd.color("marine", sele)
        elif color_by == "ss":
            cmd.dss(sele)
            cmd.color("salmon", f"{sele} and ss H")
            cmd.color("yellow", f"{sele} and ss S")
            cmd.color("white", f"{sele} and not (ss H or ss S)")
        elif color_by == "single":
            cmd.color(color or "cyan", sele)
        else:
            cmd.spectrum("count", "rainbow", sele)
    except Exception:
        # Colouring is cosmetic: a bad scheme must not abort the whole render.
        try:
            cmd.color(color or "cyan", sele)
        except Exception:
            pass


def _apply_representation(cmd, representation: str, sele: str) -> None:
    cmd.hide("everything", sele)
    rep = representation or "cartoon"
    if rep in ("cartoon", "cartoon_sticks", "ribbon"):
        cmd.dss(sele)
    if rep == "cartoon":
        cmd.show("cartoon", sele)
    elif rep == "ribbon":
        cmd.show("ribbon", sele)
    elif rep == "surface":
        cmd.show("surface", sele)
    elif rep == "sticks":
        cmd.show("sticks", sele)
    elif rep == "spheres":
        cmd.show("spheres", sele)
    elif rep == "cartoon_sticks":
        cmd.show("cartoon", sele)
        cmd.show("sticks", sele)
    else:
        cmd.show("cartoon", sele)


def _structure_stats(cmd, sele: str) -> Dict[str, Any]:
    n_atoms = cmd.count_atoms(sele)
    n_residues = cmd.count_atoms(f"{sele} and polymer and name CA")
    if not n_residues:
        # Non-protein polymers / ligands: count residues directly.
        space: Dict[str, Any] = {"resset": set()}
        try:
            cmd.iterate(sele, "resset.add((chain, resi))", space=space)  # noqa: E501
            n_residues = len(space["resset"])
        except Exception:
            n_residues = 0
    chains = [c for c in cmd.get_chains(sele) if c]
    ligset: Dict[str, Any] = {"ligs": set()}
    try:
        cmd.iterate(f"{sele} and organic", "ligs.add(resn)", space=ligset)
    except Exception:
        pass
    return {
        "n_atoms": int(n_atoms),
        "n_residues": int(n_residues),
        "n_chains": len(chains),
        "chains": chains,
        "ligands": sorted(ligset["ligs"]),
    }


def render(spec: Dict[str, Any]) -> Dict[str, Any]:
    """Render a structure figure.

    ``spec`` keys (all optional unless noted):
      pdb_text (str, required)     primary structure as PDB text
      superpose_pdb_text (str)     second structure to align onto the first
      representation (str)         cartoon | surface | sticks | spheres |
                                   cartoon_sticks | ribbon
      color_by (str)               spectrum | chain | bfactor | plddt | ss | single
      color (str)                  named PyMOL colour used when color_by=single
      highlight_residues (str)     PyMOL resi list, e.g. "45+67+89" or "45-60"
      show_ligands (bool)          show HETATM organic ligands as sticks
      background (str)             white | black | transparent
      width, height (int)          pixels
      dpi (int)                    output DPI
      ray_trace (bool)             ray-trace (slower, publication quality)
      out_png (str)                path to write the PNG to

    Returns a dict: ``{ok, png_base64, image_format, metadata, error}`` and,
    when a second structure was superposed, ``rmsd`` and ``n_aligned_atoms``.
    """
    import pymol2

    pdb_text = spec.get("pdb_text")
    if not pdb_text:
        return {"ok": False, "error": "no structure data provided to renderer"}

    width = int(spec.get("width", 1200))
    height = int(spec.get("height", 900))
    dpi = int(spec.get("dpi", 150))
    background = spec.get("background", "white")
    ray_trace = bool(spec.get("ray_trace", True))
    representation = spec.get("representation", "cartoon")
    color_by = spec.get("color_by", "spectrum")
    color = spec.get("color", "cyan")
    highlight = spec.get("highlight_residues")
    show_ligands = bool(spec.get("show_ligands", True))
    superpose_text = spec.get("superpose_pdb_text")

    out_png = spec.get("out_png")
    _tmp = None
    if not out_png:
        _tmp = tempfile.NamedTemporaryFile(suffix=".png", delete=False)
        out_png = _tmp.name
        _tmp.close()

    result: Dict[str, Any] = {"ok": False}

    with pymol2.PyMOL() as p:
        cmd = p.cmd
        cmd.set("ray_trace_mode", 0)
        cmd.set("antialias", 2)
        cmd.set("ray_shadows", 0)

        cmd.read_pdbstr(pdb_text, _TARGET)
        _apply_representation(cmd, representation, _TARGET)
        _apply_color(cmd, color_by, color, _TARGET)

        if show_ligands and cmd.count_atoms(f"{_TARGET} and organic"):
            cmd.show("sticks", f"{_TARGET} and organic")
            try:
                cmd.util.cnc(f"{_TARGET} and organic")
            except Exception:
                pass

        if highlight:
            try:
                hsel = f"{_TARGET} and resi {highlight}"
                if cmd.count_atoms(hsel):
                    cmd.show("sticks", hsel)
                    cmd.color("hotpink", f"{hsel} and elem C")
            except Exception:
                pass

        if superpose_text:
            cmd.read_pdbstr(superpose_text, _MOBILE)
            _apply_representation(cmd, representation, _MOBILE)
            cmd.color("grey70", _MOBILE)
            try:
                aln = cmd.align(_MOBILE, _TARGET)
                result["rmsd"] = round(float(aln[0]), 4)
                result["n_aligned_atoms"] = int(aln[1])
            except Exception as exc:
                result["rmsd"] = None
                result["n_aligned_atoms"] = None
                result["align_error"] = str(exc)

        meta = _structure_stats(cmd, _TARGET)

        if background == "transparent":
            cmd.set("ray_opaque_background", 0)
            cmd.bg_color("white")
        else:
            cmd.set("ray_opaque_background", 1)
            cmd.bg_color(background if background in ("white", "black") else "white")

        cmd.orient()
        if ray_trace:
            cmd.ray(width, height)
        cmd.png(out_png, width=width, height=height, dpi=dpi, ray=0)

    if not os.path.exists(out_png) or os.path.getsize(out_png) == 0:
        return {"ok": False, "error": "PyMOL produced no image"}

    with open(out_png, "rb") as fh:
        png_b64 = base64.b64encode(fh.read()).decode("ascii")
    if _tmp is not None:
        try:
            os.unlink(out_png)
        except OSError:
            pass

    meta.update(
        {
            "width": width,
            "height": height,
            "dpi": dpi,
            "representation": representation,
            "color_by": color_by,
            "background": background,
            "ray_trace": ray_trace,
        }
    )
    result["ok"] = True
    result["png_base64"] = png_b64
    result["image_format"] = "png"
    result["metadata"] = meta
    return result


def _main(argv) -> int:
    """Subprocess entry point: read a spec JSON, write a result JSON."""
    if len(argv) < 3:
        sys.stderr.write("usage: _pymol_render.py <spec.json> <result.json>\n")
        return 2
    with open(argv[1], "r") as fh:
        spec = json.load(fh)
    try:
        out = render(spec)
    except Exception as exc:  # pragma: no cover - defensive
        out = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    with open(argv[2], "w") as fh:
        json.dump(out, fh)
    return 0


if __name__ == "__main__":
    raise SystemExit(_main(sys.argv))
