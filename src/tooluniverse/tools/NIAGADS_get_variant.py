"""
NIAGADS_get_variant

Get the NIAGADS record for a human variant: alleles and GRCh38 position, most severe consequence,...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def NIAGADS_get_variant(
    variant: str,
    include_all_consequences: Optional[bool] = False,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Get the NIAGADS record for a human variant: alleles and GRCh38 position, most severe consequence,...

    Parameters
    ----------
    variant : str
        rsID or GRCh38 chromosome:position:ref:alt, e.g. 'rs429358' or '19:44908684:T...
    include_all_consequences : bool
        Also return the predicted consequence for every transcript and regulatory fea...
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
            "variant": variant,
            "include_all_consequences": include_all_consequences,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "NIAGADS_get_variant",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["NIAGADS_get_variant"]
