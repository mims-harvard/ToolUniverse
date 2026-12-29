"""
CellAtlasApprox_average_expression

Get average expression of one or more genes across cell types in Cell Atlas Approximations (atlas...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def CellAtlasApprox_average_expression(
    organism: str | int,
    features: str,
    organ: Optional[str] = None,
    celltype: Optional[str] = None,
    measurement_type: Optional[str] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Get average expression of one or more genes across cell types in Cell Atlas Approximations (atlas...

    Parameters
    ----------
    organism : str | int
        Organism short code, e.g. 'h_sapiens'. Also a common name ('human'), scientif...
    features : str
        Comma-separated gene symbols (max 50), e.g. 'INS,GCG'.
    organ : str
        Organ name; expression is returned per cell type in this organ. Mutually excl...
    celltype : str
        Cell-type name; expression is returned per organ for this cell type. Mutually...
    measurement_type : str
        Measurement modality (default 'gene_expression').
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
            "organism": organism,
            "features": features,
            "organ": organ,
            "celltype": celltype,
            "measurement_type": measurement_type,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "CellAtlasApprox_average_expression",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["CellAtlasApprox_average_expression"]
