"""
PharmGKB_get_clinical_annotations

Get clinical annotations showing gene-drug-phenotype relationships, by annotation_id for one full...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def PharmGKB_get_clinical_annotations(
    annotation_id: Optional[str] = None,
    gene_id: Optional[str] = None,
    gene: Optional[str] = None,
    gene_symbol: Optional[str] = None,
    limit: Optional[int] = None,
    offset: Optional[int] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> list[Any] | dict[str, Any]:
    """
    Get clinical annotations showing gene-drug-phenotype relationships, by annotation_id for one full...

    Parameters
    ----------
    annotation_id : str
        PharmGKB clinical annotation ID (e.g., '1447954390'). Returns one full annota...
    gene_id : str
        PharmGKB Gene Accession ID (e.g., 'PA128'). Lists every clinical annotation o...
    gene : str
        Gene symbol (e.g., 'CYP2C19'). Lists every clinical annotation on that gene.
    gene_symbol : str
        Alias for gene.
    limit : int
        For a gene listing: how many annotations to return, 1-500. Default 50. The wh...
    offset : int
        For a gene listing: how many annotations to skip. Default 0. Use metadata.nex...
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
            "annotation_id": annotation_id,
            "gene_id": gene_id,
            "gene": gene,
            "gene_symbol": gene_symbol,
            "limit": limit,
            "offset": offset,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "PharmGKB_get_clinical_annotations",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["PharmGKB_get_clinical_annotations"]
