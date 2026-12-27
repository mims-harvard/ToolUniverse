"""
ensembl_get_sequence

Get the DNA, cDNA, CDS or protein sequence of an Ensembl gene, transcript or protein ID. A gene I...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def ensembl_get_sequence(
    id: str,
    type_: Optional[str] = "genomic",
    species: Optional[str] = None,
    multiple_sequences: Optional[bool] = True,
    assembly: Optional[str] = "GRCh38",
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> Any:
    """
    Get the DNA, cDNA, CDS or protein sequence of an Ensembl gene, transcript or protein ID. A gene I...

    Parameters
    ----------
    id : str
        Ensembl gene, transcript or protein ID (e.g., 'ENSG00000139618', 'ENST0000038...
    type_ : str
        Sequence type: 'genomic' (genomic DNA), 'cds' (coding sequence), 'cdna' (cDNA...
    species : str
        Species name (optional, defaults to human)
    multiple_sequences : bool
        Return multiple sequences if available (e.g., all transcripts)
    assembly : str
        Human genome assembly the coordinates are given and returned in: 'GRCh38' (hg...
    stream_callback : Callable, optional
        Callback for streaming output
    use_cache : bool, default False
        Enable caching
    validate : bool, default True
        Validate parameters

    Returns
    -------
    Any
    """
    # Handle mutable defaults to avoid B006 linting error

    # Strip None values so optional parameters don't trigger schema validation errors
    _args = {
        k: v
        for k, v in {
            "id": id,
            "type": type_,
            "species": species,
            "multiple_sequences": multiple_sequences,
            "assembly": assembly,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "ensembl_get_sequence",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["ensembl_get_sequence"]
