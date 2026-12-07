"""
CellModelPassports_get_model_datafiles

List the omics data files available for a Sanger Cell Model Passports cancer cell-line or organoi...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def CellModelPassports_get_model_datafiles(
    operation: Optional[str] = None,
    model_id: Optional[str] = None,
    model_name: Optional[str] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    List the omics data files available for a Sanger Cell Model Passports cancer cell-line or organoi...

    Parameters
    ----------
    operation : str
        Operation (fixed); set from config, no need to pass.
    model_id : str
        Sanger model accession (SIDM...), e.g. 'SIDM00001'. Use this OR model_name.
    model_name : str
        Cell-line / organoid name to resolve via the API name search, e.g. 'MEC-1'. A...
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
            "operation": operation,
            "model_id": model_id,
            "model_name": model_name,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "CellModelPassports_get_model_datafiles",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["CellModelPassports_get_model_datafiles"]
