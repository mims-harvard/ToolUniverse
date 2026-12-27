"""
CellAtlasApprox_marker_genes

Get the top marker genes that distinguish a cell type from other cell types in the same organ, fr...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def CellAtlasApprox_marker_genes(
    organism: str | int,
    organ: str,
    celltype: str,
    number: Optional[int] = None,
    measurement_type: Optional[str] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Get the top marker genes that distinguish a cell type from other cell types in the same organ, fr...

    Parameters
    ----------
    organism : str | int
        Organism short code, e.g. 'h_sapiens'. Also a common name ('human'), scientif...
    organ : str
        Organ name, e.g. 'lung'.
    celltype : str
        Cell-type name, e.g. 'fibroblast'.
    number : int
        Number of marker genes to return (default 10).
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
            "organ": organ,
            "celltype": celltype,
            "number": number,
            "measurement_type": measurement_type,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "CellAtlasApprox_marker_genes",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["CellAtlasApprox_marker_genes"]
