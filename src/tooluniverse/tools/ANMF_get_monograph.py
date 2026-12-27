"""
ANMF_get_monograph

Retrieve gestational-age/postmenstrual-age (GA/PMA) and postnatal-age (PNA) stratified neonatal d...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def ANMF_get_monograph(
    drug: Optional[str] = None,
    query: Optional[str] = None,
    url: Optional[str] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Retrieve gestational-age/postmenstrual-age (GA/PMA) and postnatal-age (PNA) stratified neonatal d...

    Parameters
    ----------
    drug : str
        Generic neonatal medication name (e.g., 'gentamicin', 'piperacillin-tazobacta...
    query : str
        Optional section to show in full after the dose (e.g., 'Monitoring', 'Adminis...
    url : str
        Optional direct ANMF monograph PDF URL returned by ANMF_search_monographs.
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
        for k, v in {"drug": drug, "query": query, "url": url}.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "ANMF_get_monograph",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["ANMF_get_monograph"]
