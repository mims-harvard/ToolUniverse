"""
get_target_cofactor_info

Retrieve the compounds that ChEMBL, DrugBank or Pharos list as binding or acting on each protein ...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def get_target_cofactor_info(
    pdb_id: str,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Retrieve the compounds that ChEMBL, DrugBank or Pharos list as binding or acting on each protein ...

    Parameters
    ----------
    pdb_id : str
        4-character RCSB PDB ID, such as '1HSG'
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
    _args = {k: v for k, v in {"pdb_id": pdb_id}.items() if v is not None}
    return get_shared_client().run_one_function(
        {
            "name": "get_target_cofactor_info",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["get_target_cofactor_info"]
