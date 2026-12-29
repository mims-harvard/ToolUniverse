"""
Dfam_search_families

Search Dfam repeat families by name prefix, clade and repeat type. With clade, the answer holds t...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def Dfam_search_families(
    name_prefix: Optional[str] = None,
    clade: Optional[str | int] = None,
    clade_relatives: Optional[str] = "ancestors",
    repeat_type: Optional[str] = None,
    limit: Optional[int] = None,
    offset: Optional[int] = 0,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> list[Any] | dict[str, Any]:
    """
    Search Dfam repeat families by name prefix, clade and repeat type. With clade, the answer holds t...

    Parameters
    ----------
    name_prefix : str
        TE family name prefix to search (e.g., 'AluS', 'L1M', 'SVA', 'MER'). Case-sen...
    clade : str | int
        Taxonomic clade: NCBI taxon id (9606 human, 40674 Mammalia), a scientific nam...
    clade_relatives : str
        Used with 'clade'. Dfam files a family under the clade it arose in: AluY unde...
    repeat_type : str
        Repeat type filter. Options: 'SINE', 'LINE', 'LTR', 'DNA', 'Satellite', 'RC',...
    limit : int
        Maximum number of results (default 20, max 1000). Values above 1000 are rejec...
    offset : int
        Zero-based result offset, mapped to Dfam's official start parameter. Continue...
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
            "name_prefix": name_prefix,
            "clade": clade,
            "clade_relatives": clade_relatives,
            "repeat_type": repeat_type,
            "limit": limit,
            "offset": offset,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "Dfam_search_families",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["Dfam_search_families"]
