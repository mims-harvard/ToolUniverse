"""
JensenLabDISEASES_get_gene_diseases

JensenLab DISEASES: top diseases associated with a human gene in one evidence channel. channel='t...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def JensenLabDISEASES_get_gene_diseases(
    protein_id: str,
    channel: Optional[str] = None,
    limit: Optional[int] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    JensenLab DISEASES: top diseases associated with a human gene in one evidence channel. channel='t...

    Parameters
    ----------
    protein_id : str
        Human Ensembl protein id, e.g. 'ENSP00000269305' (TP53).
    channel : str
        Evidence channel: 'textmining' (default, PubMed-wide z-score), 'knowledge' (c...
    limit : int
        Max diseases to return (1-1000, default 10).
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
            "protein_id": protein_id,
            "channel": channel,
            "limit": limit,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "JensenLabDISEASES_get_gene_diseases",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["JensenLabDISEASES_get_gene_diseases"]
