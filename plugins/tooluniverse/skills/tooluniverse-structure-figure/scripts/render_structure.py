#!/usr/bin/env python3
"""Render a publication-quality static structure figure with PyMOL.

Headless (no X display) ray-traced PNG via ``pymol2`` library mode. Depends only
on PyMOL + the Python standard library, so it runs under a PyMOL interpreter
without anything else installed.

Run it with a Python that has pymol-open-source (Apache-2.0), e.g. a conda env:

    conda install -c conda-forge pymol-open-source
    python render_structure.py --pdb-id 1CRN --out fig.png

Usage:
  # fetch from RCSB by PDB ID
  python render_structure.py --pdb-id 7CGO --out fig.png \
      --representation cartoon --color-by spectrum

  # a local PDB/mmCIF file
  python render_structure.py --pdb-file model.pdb --out fig.png

  # fetch from a PDB-format URL (e.g. an AlphaFold model) and colour by pLDDT
  python render_structure.py \
      --url https://alphafold.ebi.ac.uk/files/AF-P69905-F1-model_v6.pdb \
      --out fig.png --color-by plddt --background transparent

  # highlight a binding site and show ligands
  python render_structure.py --pdb-id 4HHB --out fig.png \
      --highlight "58+87+92" --representation cartoon_sticks

  # superpose a second structure and report the RMSD
  python render_structure.py --pdb-id 1UBQ --superpose-id 1UBI --out fig.png

On success it writes the PNG to --out and prints a one-line JSON summary
(metadata, and rmsd/n_aligned_atoms when a structure was superposed) to stdout.
"""

import argparse
import base64
import json
import sys
import urllib.request

# Reserved-word-safe object names. PyMOL treats single letters such as "b"
# (b-factor) as reserved and silently renames the object, which then breaks
# every later selection -- so the structures always get these explicit names.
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


def _fetch_url(url):
    with urllib.request.urlopen(url, timeout=30) as resp:  # noqa: S310
        return resp.read().decode("utf-8", "replace")


def _fetch_pdb(pdb_id):
    pdb_id = pdb_id.strip().upper()
    return _fetch_url(f"https://files.rcsb.org/view/{pdb_id}.pdb")


def _apply_color(cmd, color_by, color, sele):
    try:
        if color_by == "spectrum":
            if cmd.count_atoms(f"{sele} and name CA"):
                cmd.spectrum("count", "rainbow", f"{sele} and name CA")
            else:
                cmd.spectrum("count", "rainbow", sele)
        elif color_by == "bfactor":
            cmd.spectrum("b", "blue_white_red", sele)
        elif color_by == "plddt":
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
        try:
            cmd.color(color or "cyan", sele)
        except Exception:
            pass


def _apply_representation(cmd, representation, sele):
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


def _structure_stats(cmd, sele):
    n_atoms = cmd.count_atoms(sele)
    n_residues = cmd.count_atoms(f"{sele} and polymer and name CA")
    if not n_residues:
        space = {"resset": set()}
        try:
            cmd.iterate(sele, "resset.add((chain, resi))", space=space)
            n_residues = len(space["resset"])
        except Exception:
            n_residues = 0
    chains = [c for c in cmd.get_chains(sele) if c]
    ligset = {"ligs": set()}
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


def render(spec):
    """Render a figure from ``spec`` (see module docstring / CLI for keys)."""
    import pymol2

    pdb_text = spec["pdb_text"]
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
    out_png = spec["out_png"]

    result = {"ok": False}
    with pymol2.PyMOL() as p:
        cmd = p.cmd
        cmd.set("ray_trace_mode", 0)
        cmd.set("antialias", 2)
        cmd.set("ray_shadows", 0)

        cmd.read_pdbstr(pdb_text, _TARGET)
        if cmd.count_atoms(_TARGET) == 0:
            return {
                "ok": False,
                "error": (
                    "no atoms were parsed from the primary structure "
                    "(empty, non-PDB-format, or unparseable input)"
                ),
            }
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
    result["metadata"] = meta
    return result


def main(argv=None):
    ap = argparse.ArgumentParser(description="Render a structure figure with PyMOL.")
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--pdb-id", help="PDB ID to fetch from RCSB (e.g. 1CRN).")
    src.add_argument("--pdb-file", help="Path to a local .pdb/.cif file.")
    src.add_argument(
        "--url",
        help="Fetch a structure from a PDB-format URL (e.g. an AlphaFold .pdb).",
    )
    ap.add_argument("--out", required=True, help="Output PNG path.")
    ap.add_argument(
        "--representation",
        default="cartoon",
        choices=[
            "cartoon",
            "surface",
            "sticks",
            "spheres",
            "cartoon_sticks",
            "ribbon",
        ],
    )
    ap.add_argument(
        "--color-by",
        default="spectrum",
        choices=["spectrum", "chain", "bfactor", "plddt", "ss", "single"],
        help="plddt colours an AlphaFold model by its B-factor confidence (0-100).",
    )
    ap.add_argument("--color", default="cyan", help="Colour when --color-by single.")
    ap.add_argument(
        "--highlight",
        default=None,
        help="Residues to show as sticks, e.g. '45+67+89' or a range '45-60'.",
    )
    ap.add_argument(
        "--no-ligands",
        action="store_true",
        help="Do not auto-show HETATM organic ligands.",
    )
    sup = ap.add_mutually_exclusive_group()
    sup.add_argument("--superpose-id", help="Second structure (PDB ID) to align.")
    sup.add_argument("--superpose-file", help="Second structure (file) to align.")
    sup.add_argument("--superpose-url", help="Second structure (PDB-format URL) to align.")
    ap.add_argument(
        "--background", default="white", choices=["white", "black", "transparent"]
    )
    ap.add_argument("--width", type=int, default=1200)
    ap.add_argument("--height", type=int, default=900)
    ap.add_argument("--dpi", type=int, default=150)
    ap.add_argument(
        "--no-ray", action="store_true", help="Skip ray tracing (faster draft)."
    )
    ap.add_argument(
        "--emit-base64",
        action="store_true",
        help="Also print the PNG as base64 in the JSON summary.",
    )
    args = ap.parse_args(argv)

    try:
        if args.pdb_id:
            pdb_text = _fetch_pdb(args.pdb_id)
        elif args.url:
            pdb_text = _fetch_url(args.url)
        else:
            with open(args.pdb_file) as fh:
                pdb_text = fh.read()
        if not pdb_text or not pdb_text.strip():
            print(json.dumps({"ok": False, "error": "the structure source was empty"}))
            return 1
        superpose_text = None
        if args.superpose_id:
            superpose_text = _fetch_pdb(args.superpose_id)
        elif args.superpose_url:
            superpose_text = _fetch_url(args.superpose_url)
        elif args.superpose_file:
            with open(args.superpose_file) as fh:
                superpose_text = fh.read()
    except Exception as exc:
        print(json.dumps({"ok": False, "error": f"input error: {exc}"}))
        return 1

    spec = {
        "pdb_text": pdb_text,
        "superpose_pdb_text": superpose_text,
        "representation": args.representation,
        "color_by": args.color_by,
        "color": args.color,
        "highlight_residues": args.highlight,
        "show_ligands": not args.no_ligands,
        "background": args.background,
        "width": args.width,
        "height": args.height,
        "dpi": args.dpi,
        "ray_trace": not args.no_ray,
        "out_png": args.out,
    }

    try:
        out = render(spec)
    except ImportError:
        print(
            json.dumps(
                {
                    "ok": False,
                    "error": (
                        "PyMOL (pymol2) is not available in this interpreter. "
                        "Install pymol-open-source from conda-forge and run this "
                        "script with that Python."
                    ),
                }
            )
        )
        return 2
    except Exception as exc:
        print(json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"}))
        return 1

    out["out"] = args.out
    if args.emit_base64:
        try:
            with open(args.out, "rb") as fh:
                out["png_base64"] = base64.b64encode(fh.read()).decode("ascii")
        except OSError:
            pass
    print(json.dumps(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
