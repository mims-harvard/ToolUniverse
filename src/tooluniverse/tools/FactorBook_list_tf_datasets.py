"""
FactorBook_list_tf_datasets

List the ENCODE TF ChIP-seq experiments (peak datasets) that FactorBook holds for a transcription...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def FactorBook_list_tf_datasets(
    target: str,
    operation: Optional[str] = "list_tf_datasets",
    biosample: Optional[str] = None,
    assembly: Optional[str] = None,
    limit: Optional[int] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    List the ENCODE TF ChIP-seq experiments (peak datasets) that FactorBook holds for a transcription...

    Parameters
    ----------
    operation : str
        Operation (fixed)
    target : str
        TF/factor name, e.g. CTCF
    biosample : str
        Restrict to a biosample/cell type (e.g. K562); null for all
    assembly : str
        Genome assembly: GRCh38 (default) or mm10
    limit : int
        Max datasets to return (1-200, default 25); total_datasets reports the full c...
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
            "target": target,
            "biosample": biosample,
            "assembly": assembly,
            "limit": limit,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "FactorBook_list_tf_datasets",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["FactorBook_list_tf_datasets"]
