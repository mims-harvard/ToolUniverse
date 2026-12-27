"""
ClinicalCalc_GCS

Glasgow Coma Scale: sum of eye (1-4), verbal (1-5), and motor (1-6) responses, total 3-15. 13-15 ...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def ClinicalCalc_GCS(
    eye_response: float,
    verbal_response: float,
    motor_response: float,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Glasgow Coma Scale: sum of eye (1-4), verbal (1-5), and motor (1-6) responses, total 3-15. 13-15 ...

    Parameters
    ----------
    eye_response : float
        Eye-opening response, 1-4 (1 none, 4 spontaneous).
    verbal_response : float
        Verbal response, 1-5 (1 none, 5 oriented).
    motor_response : float
        Motor response, 1-6 (1 none, 6 obeys commands).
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
            "eye_response": eye_response,
            "verbal_response": verbal_response,
            "motor_response": motor_response,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "ClinicalCalc_GCS",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["ClinicalCalc_GCS"]
