"""
ensembl_lookup_gene

Look up a gene by Ensembl stable ID or by symbol. Returns location (GRCh38, or GRCh37/hg19 with a...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def ensembl_lookup_gene(
    gene_id: str,
    species: Optional[str] = "homo_sapiens",
    assembly: Optional[str] = "GRCh38",
    expand: Optional[bool] = False,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Look up a gene by Ensembl stable ID or by symbol. Returns location (GRCh38, or GRCh37/hg19 with a...

    Parameters
    ----------
    gene_id : str
        Ensembl gene ID or gene symbol (e.g., 'ENSG00000139618', 'BRCA1', 'WBGene0000...
    species : str
        Species name required for gene symbols (default 'homo_sapiens'). Examples: 'h...
    assembly : str
        Human genome assembly the coordinates are given and returned in: 'GRCh38' (hg...
    expand : bool
        Also return the gene's transcripts, exons and translations (about 90 KB for a...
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
            "gene_id": gene_id,
            "species": species,
            "assembly": assembly,
            "expand": expand,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "ensembl_lookup_gene",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["ensembl_lookup_gene"]
