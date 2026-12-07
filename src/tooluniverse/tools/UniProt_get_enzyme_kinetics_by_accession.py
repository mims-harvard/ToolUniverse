"""
UniProt_get_enzyme_kinetics_by_accession

Extract curated enzyme-kinetics annotations from a specific UniProtKB entry: Michaelis constants ...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def UniProt_get_enzyme_kinetics_by_accession(
    accession: str,
    format: Optional[str] = "structured",
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> list[Any] | dict[str, Any]:
    """
    Extract curated enzyme-kinetics annotations from a specific UniProtKB entry: Michaelis constants ...

    Parameters
    ----------
    accession : str
        UniProtKB accession, e.g., P00325.
    format : str
        Output shape. 'structured' (default) returns one object per BIOPHYSICOCHEMICA...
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
        for k, v in {"accession": accession, "format": format}.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "UniProt_get_enzyme_kinetics_by_accession",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["UniProt_get_enzyme_kinetics_by_accession"]
