"""
ESMAtlas_get_sequence

Get the amino-acid sequence of an ESM Protein Atlas protein identified by UniProt accession, Atla...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def ESMAtlas_get_sequence(
    mgnify_id: Optional[str] = None,
    uniprot_id: Optional[str] = None,
    protein_hash: Optional[str] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Get the amino-acid sequence of an ESM Protein Atlas protein identified by UniProt accession, Atla...

    Parameters
    ----------
    mgnify_id : str
        MGnify protein accession, MGYP followed by exactly twelve digits, e.g. 'MGYP0...
    uniprot_id : str
        UniProtKB accession or entry name, e.g. 'P69905' or 'P53_HUMAN'. Resolved to ...
    protein_hash : str
        The Atlas protein_hash directly: 32 lowercase hex characters, the MD5 of the ...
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
            "protein_hash": protein_hash,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "ESMAtlas_get_sequence",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["ESMAtlas_get_sequence"]
