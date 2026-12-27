"""
HPA_get_comparative_expression_by_gene_and_cellline

Compare a gene's RNA level in one cell line (any of about 1,200 in the Human Protein Atlas) with ...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def HPA_get_comparative_expression_by_gene_and_cellline(
    gene_name: str,
    cell_line: str,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Compare a gene's RNA level in one cell line (any of about 1,200 in the Human Protein Atlas) with ...

    Parameters
    ----------
    gene_name : str
        Gene symbol, synonym or Ensembl gene ID, e.g., 'TP53', 'HER2', 'ENSG000001466...
    cell_line : str
        Cell line name, e.g. 'HeLa', 'MCF7', 'A549', 'HepG2', 'Jurkat', 'HEK293'. Cas...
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
        for k, v in {"gene_name": gene_name, "cell_line": cell_line}.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "HPA_get_comparative_expression_by_gene_and_cellline",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["HPA_get_comparative_expression_by_gene_and_cellline"]
