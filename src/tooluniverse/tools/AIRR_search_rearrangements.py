"""
AIRR_search_rearrangements

Search annotated BCR/TCR rearrangement sequences in a public AIRR Data Commons repository. Requir...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def AIRR_search_rearrangements(
    repository: Optional[str] = None,
    repertoire_id: Optional[str] = None,
    junction_aa: Optional[str] = None,
    v_call_contains: Optional[str] = None,
    j_call_contains: Optional[str] = None,
    filters: Optional[dict[str, Any]] = None,
    size: Optional[int] = None,
    from_: Optional[int] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Search annotated BCR/TCR rearrangement sequences in a public AIRR Data Commons repository. Requir...

    Parameters
    ----------
    repository : str
        ADC repository: 'ireceptor' (default) or 'vdjserver'. Rearrangements only exi...
    repertoire_id : str
        Repertoire identifier (AIRR field repertoire_id) from AIRR_search_repertoires...
    junction_aa : str
        CDR3 junction amino acid sequence, AIRR field junction_aa (e.g. 'CASSLAPGATNE...
    v_call_contains : str
        Case-insensitive substring match against v_call (e.g. 'TRBV7', 'IGHV3').
    j_call_contains : str
        Case-insensitive substring match against j_call (e.g. 'TRBJ2').
    filters : dict[str, Any]
        Raw AIRR filters object (overrides the convenience filters above when supplied).
    size : int
        Maximum rearrangements to return (1-1000, default 10).
    from_ : int
        Zero-based offset for pagination (default 0).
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
            "repository": repository,
            "repertoire_id": repertoire_id,
            "junction_aa": junction_aa,
            "v_call_contains": v_call_contains,
            "j_call_contains": j_call_contains,
            "filters": filters,
            "size": size,
            "from": from_,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "AIRR_search_rearrangements",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["AIRR_search_rearrangements"]
