"""
ChIPAtlas_get_experiments

List the ChIP-Atlas experiment IDs (SRX/ERX/DRX) recorded for one antigen (TF or histone mark) or...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def ChIPAtlas_get_experiments(
    operation: Optional[str] = "get_experiment_list",
    genome: Optional[str] = "hg38",
    antigen: Optional[str] = None,
    cell_type: Optional[str] = None,
    limit: Optional[int] = 100,
    offset: Optional[int] = 0,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    List the ChIP-Atlas experiment IDs (SRX/ERX/DRX) recorded for one antigen (TF or histone mark) or...

    Parameters
    ----------
    operation : str

    genome : str
        Genome assembly to search (default hg38).
    antigen : str
        Antigen/protein name, e.g. 'CTCF' or 'H3K4me3'. Give this or cell_type, not b...
    cell_type : str
        Cell type name as ChIP-Atlas spells it, e.g. 'K-562', 'HepG2', 'CD4'. Give th...
    limit : int
        Maximum experiments to return (default 100).
    offset : int
        Number of experiments to skip; advance by 'returned' while has_more is true.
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
            "operation": operation,
            "genome": genome,
            "antigen": antigen,
            "cell_type": cell_type,
            "limit": limit,
            "offset": offset,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "ChIPAtlas_get_experiments",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["ChIPAtlas_get_experiments"]
