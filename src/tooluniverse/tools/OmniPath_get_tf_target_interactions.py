"""
OmniPath_get_tf_target_interactions

Get transcription factor (TF) to target gene interactions from OmniPath DoRothEA and CollecTRI re...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def OmniPath_get_tf_target_interactions(
    tf_gene: Optional[str | list[Any]] = None,
    target_gene: Optional[str | list[Any]] = None,
    confidence_level: Optional[str] = None,
    limit: Optional[int] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> list[Any] | dict[str, Any]:
    """
    Get transcription factor (TF) to target gene interactions from OmniPath DoRothEA and CollecTRI re...

    Parameters
    ----------
    tf_gene : str | list[Any]
        Transcription factor gene symbol (e.g., 'TP53', 'MYC', 'STAT3'). Mutually exc...
    target_gene : str | list[Any]
        Target gene symbol to find regulating TFs (e.g., 'CDKN1A', 'BCL2'). Mutually ...
    confidence_level : str
        DoRothEA confidence level filter: A=highest (1-2 sources), B=high (3+ sources...
    limit : int
        Return only this many, best curated first; metadata has the total. A well-stu...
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
            "tf_gene": tf_gene,
            "target_gene": target_gene,
            "confidence_level": confidence_level,
            "limit": limit,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "OmniPath_get_tf_target_interactions",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["OmniPath_get_tf_target_interactions"]
