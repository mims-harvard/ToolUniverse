"""
gProfiler_enrichment

Perform functional enrichment analysis on a gene list using g:Profiler (g:GOSt) from the Universi...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def gProfiler_enrichment(
    gene_list: str,
    organism: Optional[str | int] = None,
    sources: Optional[str] = None,
    user_threshold: Optional[float] = 0.05,
    significance_threshold_method: Optional[str] = "g_SCS",
    no_iea: Optional[bool] = False,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> list[Any] | dict[str, Any]:
    """
    Perform functional enrichment analysis on a gene list using g:Profiler (g:GOSt) from the Universi...

    Parameters
    ----------
    gene_list : str
        Comma-separated list of gene symbols. Examples: 'TP53,BRCA1,EGFR,KRAS,PTEN' o...
    organism : str | int
        Organism identifier. Default: 'hsapiens'. Examples: 'hsapiens' (human), 'mmus...
    sources : str
        Comma-separated data sources to query. Default: 'GO:BP,GO:MF,GO:CC,KEGG,REAC,...
    user_threshold : float
        Corrected p-value cut-off; only terms at or below it are returned (default 0....
    significance_threshold_method : str
        Multiple-testing correction: 'g_SCS' (g:Profiler's own, the default and the m...
    no_iea : bool
        Exclude GO annotations whose only evidence code is IEA (inferred from electro...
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
            "gene_list": gene_list,
            "organism": organism,
            "sources": sources,
            "user_threshold": user_threshold,
            "significance_threshold_method": significance_threshold_method,
            "no_iea": no_iea,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "gProfiler_enrichment",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["gProfiler_enrichment"]
