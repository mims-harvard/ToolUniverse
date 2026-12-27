"""
L1000FWD_resolve_drug

Resolve a drug or compound name to its LINCS L1000 perturbagen (BRD) identifier(s) via the keyles...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def L1000FWD_resolve_drug(
    drug_name: str,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Resolve a drug or compound name to its LINCS L1000 perturbagen (BRD) identifier(s) via the keyles...

    Parameters
    ----------
    drug_name : str
        Drug/compound name or fragment, e.g. 'vorinostat', 'imatinib', 'trichostatin'.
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
    _args = {k: v for k, v in {"drug_name": drug_name}.items() if v is not None}
    return get_shared_client().run_one_function(
        {
            "name": "L1000FWD_resolve_drug",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["L1000FWD_resolve_drug"]
