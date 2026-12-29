"""
AllenBrain_get_expression_datasets

Get Allen Brain Atlas expression datasets (SectionDataSets) for a gene with exact RMA row paginat...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def AllenBrain_get_expression_datasets(
    gene_acronym: str,
    product_id: Optional[int] = 1,
    num_rows: Optional[int] = 50,
    start_row: Optional[int] = 0,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> list[Any] | dict[str, Any]:
    """
    Get Allen Brain Atlas expression datasets (SectionDataSets) for a gene with exact RMA row paginat...

    Parameters
    ----------
    gene_acronym : str
        Gene symbol/acronym, matched exactly; if nothing matches exactly the search i...
    product_id : int
        Allen product id, which fixes the species as well as the assay. From Allen's ...
    num_rows : int
        Results per page (1-2000).
    start_row : int
        Zero-based RMA row offset. Continue with metadata.next_start_row.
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
            "gene_acronym": gene_acronym,
            "product_id": product_id,
            "num_rows": num_rows,
            "start_row": start_row,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "AllenBrain_get_expression_datasets",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["AllenBrain_get_expression_datasets"]
