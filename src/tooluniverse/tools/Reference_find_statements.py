"""
Reference_find_statements

Use to find how references say a medicine should be used in a patient condition (dose, limit, avo...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def Reference_find_statements(
    medicine: str,
    condition: str,
    synonyms: Optional[list[str]] = None,
    medicine_synonyms: Optional[list[str]] = None,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Use to find how references say a medicine should be used in a patient condition (dose, limit, avo...

    Parameters
    ----------
    medicine : str
        The medicine (generic name), e.g. 'acetaminophen'.
    condition : str
        The patient's condition as the question states it, e.g. 'severe hepatic impai...
    synonyms : list[str]
        Other names or reference titles under which the condition is covered, e.g. ['...
    medicine_synonyms : list[str]
        Optional alternative or brand/generic names for the medicine.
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
            "medicine": medicine,
            "condition": condition,
            "synonyms": synonyms,
            "medicine_synonyms": medicine_synonyms,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "Reference_find_statements",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["Reference_find_statements"]
