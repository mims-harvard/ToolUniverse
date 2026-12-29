"""
OpenNeuro_search_by_modality

Search OpenNeuro neuroimaging datasets filtered by imaging modality. Returns the exact matching c...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def OpenNeuro_search_by_modality(
    modality: str,
    first: Optional[int] = 10,
    after: Optional[str] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Search OpenNeuro neuroimaging datasets filtered by imaging modality. Returns the exact matching c...

    Parameters
    ----------
    modality : str
        Imaging modality, any case: 'MRI' (includes fMRI), 'EEG', 'iEEG', 'MEG', 'PET...
    first : int
        Number of datasets to return (default 10, max 100: OpenNeuro's dataset connec...
    after : str
        Opaque continuation cursor from metadata.next_cursor.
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
        for k, v in {"modality": modality, "first": first, "after": after}.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "OpenNeuro_search_by_modality",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["OpenNeuro_search_by_modality"]
