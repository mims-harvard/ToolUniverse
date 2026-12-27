"""
ESMAtlas_get_structure

Fetch an ESMFold-predicted 3D structure from the ESM Protein Atlas (the successor to the ESM Meta...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def ESMAtlas_get_structure(
    mgnify_id: Optional[str] = None,
    uniprot_id: Optional[str] = None,
    sequence: Optional[str] = None,
    protein_hash: Optional[str] = None,
    format: Optional[str] = "pdb",
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Fetch an ESMFold-predicted 3D structure from the ESM Protein Atlas (the successor to the ESM Meta...

    Parameters
    ----------
    mgnify_id : str
        MGnify protein accession, MGYP followed by exactly twelve digits, e.g. 'MGYP0...
    uniprot_id : str
        UniProtKB accession or entry name, e.g. 'P69905' or 'P53_HUMAN'. Resolved to ...
    sequence : str
        The amino-acid sequence itself (FASTA header allowed). The Atlas identifies a...
    protein_hash : str
        The Atlas protein_hash directly: 32 lowercase hex characters, the MD5 of the ...
    format : str
        Structure format: 'pdb' (default) or 'mmcif'.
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
            "mgnify_id": mgnify_id,
            "uniprot_id": uniprot_id,
            "sequence": sequence,
            "protein_hash": protein_hash,
            "format": format,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "ESMAtlas_get_structure",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["ESMAtlas_get_structure"]
