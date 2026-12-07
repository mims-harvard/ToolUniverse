---

name: tooluniverse-structure-figure
description: "Render publication-quality static molecular structure figures with PyMOL — ray-traced PNGs of proteins and complexes with cartoon/surface/stick representations, colouring by chain, secondary structure, B-factor or AlphaFold pLDDT confidence, binding-site residue highlighting, ligand display, transparent backgrounds, and structure superposition with RMSD. Use when the user wants a paper-ready image of a structure (a PDB entry, a local PDB/mmCIF file, or an AlphaFold model), not an interactive viewer. Triggers: \"render / draw / make a figure of this structure\", \"publication-quality protein image\", \"colour by pLDDT\", \"superpose these two structures\", \"show the binding site / ligand\"."
---

# Publication-Quality Structure Figures (PyMOL)

Produce **paper-ready, ray-traced PNG** figures of molecular structures. This is
the static-image counterpart to the interactive `visualize_protein_structure_3d`
tool (py3Dmol): reach for this skill when the user wants an image to put in a
paper, slide, or report — not a browser viewer.

The rendering is done by a bundled script that drives **PyMOL**
(`pymol-open-source`) in headless library mode, so it works on servers with no
display.

## Prerequisite: PyMOL

PyMOL is **not on PyPI**; it installs from conda-forge (Apache-2.0):

```bash
conda install -c conda-forge pymol-open-source     # or micromamba / mamba
```

Run the bundled script with the Python from that environment. If PyMOL is not
available the script prints a clear JSON error instead of a crash — install it
and retry.

## Workflow

1. **Get the coordinates.**
   - A **PDB entry**: pass `--pdb-id` and the script fetches it from RCSB.
   - A **local file**: pass `--pdb-file path.pdb` (`.pdb` or `.cif`).
   - An **AlphaFold model**: call the `alphafold_get_prediction` tool with the
     UniProt accession to get the current model's PDB URL (the `pdbUrl` field; do
     not hardcode a version number — the model version changes over time), then
     pass that URL with `--url`. AlphaFold stores per-residue pLDDT confidence in
     the B-factor column, so colour it with `--color-by plddt`.

2. **Render** with the bundled script (headless, ray-traced):

```bash
python3 skills/tooluniverse-structure-figure/scripts/render_structure.py \
    --pdb-id 1CRN --out figure.png --representation cartoon --color-by spectrum
```

3. **Read the JSON summary** it prints (atom/residue/chain counts, detected
   ligands, and `rmsd`/`n_aligned_atoms` when superposing) and show the PNG.

## Options

- Input: `--pdb-id` (fetch from RCSB), `--pdb-file` (local .pdb/.cif), or `--url`
  (fetch a PDB-format URL, e.g. an AlphaFold model)
- `--representation` — `cartoon` (default), `surface`, `sticks`, `spheres`,
  `cartoon_sticks`, `ribbon`
- `--color-by` — `spectrum` (rainbow N→C, default), `chain`, `ss` (secondary
  structure), `bfactor`, `plddt` (AlphaFold confidence 0–100 from the B-factor
  column), `single` (with `--color NAME`)
- `--highlight "45+67+89"` or a range `"45-60"` — show those residues as sticks
  (e.g. a binding site)
- `--no-ligands` — do not auto-show HETATM organic ligands
- `--superpose-id PDBID` / `--superpose-file FILE` — align a second structure
  onto the first and report the RMSD
- `--background` — `white` (default), `black`, `transparent`
- `--width` / `--height` / `--dpi` — image size and resolution
- `--no-ray` — skip ray tracing for a faster draft
- `--emit-base64` — also return the PNG as base64 in the JSON (for embedding)

## Examples

```bash
# AlphaFold model coloured by pLDDT confidence, transparent background.
# Get the current model URL from alphafold_get_prediction (its pdbUrl field),
# then pass it with --url (here the HBA human model):
python3 skills/tooluniverse-structure-figure/scripts/render_structure.py \
    --url https://alphafold.ebi.ac.uk/files/AF-P69905-F1-model_v6.pdb \
    --color-by plddt --background transparent --out hba.png

# Hemoglobin: highlight a binding site and show the heme ligand
python3 skills/tooluniverse-structure-figure/scripts/render_structure.py \
    --pdb-id 4HHB --representation cartoon_sticks --highlight "58+87+92" \
    --out hemoglobin_site.png

# Superpose two structures and report the RMSD
python3 skills/tooluniverse-structure-figure/scripts/render_structure.py \
    --pdb-id 1UBQ --superpose-id 1UBI --color-by chain --out ubiquitin_overlay.png
```

## When a fixed figure is not enough

The script covers the common publication figures. For bespoke work the script's
flags cannot express — multi-panel layouts, custom orientations, labels, insets,
electrostatic surfaces — write a PyMOL script directly and run it with the same
PyMOL Python (`pymol -cq your_script.py`). The bundled
`scripts/render_structure.py` is a good starting template: it shows the headless
`pymol2.PyMOL()` session pattern, colouring, superposition, and ray-traced PNG
export.
