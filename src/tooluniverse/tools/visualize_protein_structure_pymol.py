"""
visualize_protein_structure_pymol

Render a publication-quality static figure of a protein or molecular structure with PyMOL (ray-tr...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def visualize_protein_structure_pymol(
    pdb_id: Optional[str] = None,
    pdb_content: Optional[str] = None,
    representation: Optional[str] = "cartoon",
    color_by: Optional[str] = "spectrum",
    color: Optional[str] = "cyan",
    highlight_residues: Optional[str] = None,
    show_ligands: Optional[bool] = True,
    superpose_pdb_id: Optional[str] = None,
    superpose_pdb_content: Optional[str] = None,
    background: Optional[str] = "white",
    width: Optional[int] = 1200,
    height: Optional[int] = 900,
    dpi: Optional[int] = 150,
    ray_trace: Optional[bool] = True,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Render a publication-quality static figure of a protein or molecular structure with PyMOL (ray-tr...

    Parameters
    ----------
    pdb_id : str
        PDB identifier to fetch from RCSB (e.g., '1CRN', '7CGO'). Provide either pdb_...
    pdb_content : str
        Raw PDB-format coordinates as a string. Provide either pdb_id or pdb_content.
    representation : str
        Molecular representation style.
    color_by : str
        Colouring scheme. 'spectrum' = rainbow N->C; 'chain' = per-chain colours; 'bf...
    color : str
        Named PyMOL colour used when color_by='single' (e.g., 'cyan', 'marine', 'oran...
    highlight_residues : str
        Residues to highlight as sticks (e.g., a binding site), as a PyMOL resi list ...
    show_ligands : bool
        Show HETATM organic ligands as sticks.
    superpose_pdb_id : str
        Optional second structure (PDB ID) to align onto the primary structure; the R...
    superpose_pdb_content : str
        Optional second structure (raw PDB content) to align onto the primary structure.
    background : str
        Figure background.
    width : int
        Image width in pixels (max 4000).
    height : int
        Image height in pixels (max 4000).
    dpi : int
        Output DPI (max 600).
    ray_trace : bool
        Ray-trace the image for publication quality (slower). Set false for a faster ...
    stream_callback : Callable, optional
        Callback for streaming output
    use_cache : bool, default False
        Enable caching
    validate : bool, default True
        Validate parameters

    Returns
    -------
    dict[str, Any]
    """
    # Handle mutable defaults to avoid B006 linting error

    # Strip None values so optional parameters don't trigger schema validation errors
    _args = {
        k: v
        for k, v in {
            "pdb_id": pdb_id,
            "pdb_content": pdb_content,
            "representation": representation,
            "color_by": color_by,
            "color": color,
            "highlight_residues": highlight_residues,
            "show_ligands": show_ligands,
            "superpose_pdb_id": superpose_pdb_id,
            "superpose_pdb_content": superpose_pdb_content,
            "background": background,
            "width": width,
            "height": height,
            "dpi": dpi,
            "ray_trace": ray_trace,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "visualize_protein_structure_pymol",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["visualize_protein_structure_pymol"]
