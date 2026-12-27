"""
RatGTEx_get_expression_summary

Summarize rat gene expression by tissue in RatGTEx v4. Returns sample counts, means, medians, qua...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def RatGTEx_get_expression_summary(
    gene_ids: list[str],
    tissue_ids: Optional[list[str]] = None,
    expression_scale: Optional[str] = "tpm",
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Summarize rat gene expression by tissue in RatGTEx v4. Returns sample counts, means, medians, qua...

    Parameters
    ----------
    gene_ids : list[str]
        Rat gene symbols or RatGTEx annotation IDs, such as Eno1.
    tissue_ids : list[str]
        RatGTEx tissue IDs, such as Liver or Brain. Omit to include all tissues.
    expression_scale : str
        Expression scale. TPM is transcripts per million. The normalized scale is use...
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
            "gene_ids": gene_ids,
            "tissue_ids": tissue_ids,
            "expression_scale": expression_scale,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "RatGTEx_get_expression_summary",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["RatGTEx_get_expression_summary"]
