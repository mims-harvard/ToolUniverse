"""
SIGNOR_get_interactions

Get causal signaling interactions for a protein or entity from SIGNOR. Results are recoverably pa...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def SIGNOR_get_interactions(
    entity_id: Optional[str] = None,
    organism: Optional[int | str] = 9606,
    limit: Optional[int] = 50,
    offset: Optional[int] = 0,
    protein: Optional[str] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> list[Any] | dict[str, Any]:
    """
    Get causal signaling interactions for a protein or entity from SIGNOR. Results are recoverably pa...

    Parameters
    ----------
    entity_id : str
        Entity identifier - typically a UniProt accession (e.g., 'P04637' for TP53, '...
    organism : int | str
        NCBI taxonomy ID. 9606 for human, 10090 for mouse. Common name ('human'), sci...
    limit : int
        Maximum number of interactions to return.
    offset : int
        Zero-based interaction offset. Continue with metadata.next_offset.
    protein : str
        Gene symbol or protein name (alias for entity_id; prefer UniProt accession li...
    stream_callback : Callable, optional
        Callback for streaming output
    use_cache : bool, default False
        Enable caching
    validate : bool, default True
        Validate parameters

    Returns
    -------
    list[Any] | dict[str, Any]
    """
    # Handle mutable defaults to avoid B006 linting error

    # Strip None values so optional parameters don't trigger schema validation errors
    _args = {
        k: v
        for k, v in {
            "entity_id": entity_id,
            "organism": organism,
            "limit": limit,
            "offset": offset,
            "protein": protein,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "SIGNOR_get_interactions",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["SIGNOR_get_interactions"]
