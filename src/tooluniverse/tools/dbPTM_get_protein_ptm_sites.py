"""
dbPTM_get_protein_ptm_sites

Get experimentally verified post-translational modification (PTM) sites of one modification type ...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def dbPTM_get_protein_ptm_sites(
    ptm_type: str,
    uniprot_accession: Optional[str] = None,
    protein_id: Optional[str] = None,
    limit: Optional[int] = None,
    offset: Optional[int] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Get experimentally verified post-translational modification (PTM) sites of one modification type ...

    Parameters
    ----------
    ptm_type : str
        Modification type, case-insensitive, matching a value from dbPTM_list_ptm_typ...
    uniprot_accession : str
        UniProt accession to look up, e.g. 'O00429' (DNM1L), 'O96017' (CHEK2). Provid...
    protein_id : str
        dbPTM/UniProt entry name (gene_species), e.g. 'DNM1L_HUMAN', 'CHK2_HUMAN'. Al...
    limit : int
        Page size for sites. Default 100. If metadata.has_more is true, continue with...
    offset : int
        Zero-based result offset. Default 0. Use metadata.next_offset to retrieve the...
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
            "ptm_type": ptm_type,
            "uniprot_accession": uniprot_accession,
            "protein_id": protein_id,
            "limit": limit,
            "offset": offset,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "dbPTM_get_protein_ptm_sites",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["dbPTM_get_protein_ptm_sites"]
